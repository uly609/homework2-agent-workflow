from __future__ import annotations

import ast
import re
from collections.abc import Callable
from typing import Any

from app.code_agent.schemas import CodeIssue, ToolResult


ToolFunction = Callable[[dict[str, Any]], ToolResult]

_SECRET_NAME_RE = re.compile(r"(?:^|_)(?:password|passwd|pwd|secret|api_key|apikey|access_token|auth_token|private_key)(?:$|_)", re.I)
_PLACEHOLDER_SECRET_VALUES = {"", "your-key", "your-api-key", "changeme", "placeholder", "example", "test", "none", "null"}
_SUBPROCESS_FUNCS = {"run", "Popen", "call", "check_call", "check_output"}


class ToolRegistry:
    """Allowlisted tools used by the homework Agent."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolFunction] = {}

    def register(self, name: str, tool: ToolFunction) -> None:
        if not name or name.startswith("_"):
            raise ValueError("tool name must be public")
        self._tools[name] = tool

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._tools))

    def call(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(
                tool_name=name,
                success=False,
                error_code="TOOL_NOT_REGISTERED",
                error_message=f"Tool is not registered: {name}",
            )
        try:
            return tool(arguments)
        except (SyntaxError, TypeError, ValueError) as exc:
            return ToolResult(
                tool_name=name,
                success=False,
                error_code="TOOL_INPUT_INVALID",
                error_message=str(exc),
            )


def _cyclomatic_complexity(node: ast.AST) -> int:
    complexity = 1
    for child in ast.walk(node):
        if isinstance(child, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.AsyncWith, ast.IfExp)):
            complexity += 1
        elif isinstance(child, ast.BoolOp):
            complexity += max(0, len(child.values) - 1)
        elif isinstance(child, ast.comprehension):
            complexity += 1 + len(child.ifs)
    return complexity


def _collect_used_names(tree: ast.AST) -> set[str]:
    used: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            used.add(node.id)
        elif isinstance(node, ast.Attribute):
            root = node
            while isinstance(root, ast.Attribute):
                root = root.value
            if isinstance(root, ast.Name):
                used.add(root.id)
    return used


def read_source(arguments: dict[str, Any]) -> ToolResult:
    """Return source text from the request without executing it."""

    code = arguments.get("code")
    if not isinstance(code, str) or not code.strip():
        return ToolResult(
            tool_name="read_source",
            success=False,
            error_code="SOURCE_EMPTY",
            error_message="code must be a non-empty string",
        )
    return ToolResult(
        tool_name="read_source",
        success=True,
        data={"code": code, "line_count": len(code.splitlines())},
    )


def summarize_structure(arguments: dict[str, Any]) -> ToolResult:
    """Extract AST structural summary (functions, classes, imports, complexity) without executing code."""

    code = arguments.get("code")
    if not isinstance(code, str) or not code.strip():
        raise ValueError("code must be a non-empty string")

    lines = code.splitlines()
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return ToolResult(
            tool_name="summarize_structure",
            success=True,
            data={
                "syntax_valid": False,
                "syntax_error_line": exc.lineno,
                "line_count": len(lines),
                "functions": [],
                "classes": [],
                "imports": [],
            },
        )

    functions: list[dict[str, Any]] = []
    classes: list[dict[str, Any]] = []
    imports: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end_lineno = getattr(node, "end_lineno", node.lineno) or node.lineno
            functions.append(
                {
                    "name": node.name,
                    "line": node.lineno,
                    "length": max(1, end_lineno - node.lineno + 1),
                    "arg_count": len(node.args.args) + len(node.args.kwonlyargs),
                    "complexity": _cyclomatic_complexity(node),
                    "has_docstring": ast.get_docstring(node) is not None,
                }
            )
        elif isinstance(node, ast.ClassDef):
            methods = [item.name for item in node.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))]
            classes.append({"name": node.name, "line": node.lineno, "methods": methods})
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)

    functions.sort(key=lambda item: item["line"])
    classes.sort(key=lambda item: item["line"])
    max_complexity = max((item["complexity"] for item in functions), default=0)

    return ToolResult(
        tool_name="summarize_structure",
        success=True,
        data={
            "syntax_valid": True,
            "line_count": len(lines),
            "function_count": len(functions),
            "class_count": len(classes),
            "import_count": len(imports),
            "max_complexity": max_complexity,
            "functions": functions,
            "classes": classes,
            "imports": sorted(set(imports)),
        },
    )


def _collect_with_managed_calls(tree: ast.AST) -> set[int]:
    managed: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if isinstance(item.context_expr, ast.Call):
                    managed.add(id(item.context_expr))
    return managed


def analyze_python(arguments: dict[str, Any]) -> ToolResult:
    """Perform deterministic AST checks (PY001-PY014) unified with Homework 1."""

    code = arguments.get("code")
    if not isinstance(code, str) or not code.strip():
        raise ValueError("code must be a non-empty string")

    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        issue = CodeIssue(
            rule_id="PY001",
            severity="error",
            line=exc.lineno,
            message=f"语法错误：{exc.msg}",
            suggestion="先修复语法错误，再运行测试或继续重构。",
        )
        return ToolResult(
            tool_name="analyze_python",
            success=True,
            data={"issues": [issue.model_dump(mode="json")], "syntax_valid": False},
        )

    issues: list[CodeIssue] = []
    used_names = _collect_used_names(tree)
    with_managed_calls = _collect_with_managed_calls(tree)

    for node in ast.walk(tree):
        # PY002: bare except; PY014: typed except with silent pass
        if isinstance(node, ast.ExceptHandler):
            if node.type is None:
                issues.append(
                    CodeIssue(
                        rule_id="PY002",
                        severity="warning",
                        line=node.lineno,
                        message="捕获了所有异常（裸 except），可能吞掉 KeyboardInterrupt/SystemExit 或掩盖真实故障。",
                        suggestion="捕获具体异常类型（如 ValueError 或 Exception），并保留结构化日志或错误码。",
                    )
                )
            elif len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                issues.append(
                    CodeIssue(
                        rule_id="PY014",
                        severity="info",
                        line=node.lineno,
                        message="异常处理块仅执行 pass，可能静默吞掉运行期故障。",
                        suggestion="至少记录结构化日志、计数器或明确注释忽略原因。",
                    )
                )

        # PY005: literal division by zero
        if (
            isinstance(node, ast.BinOp)
            and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod))
            and isinstance(node.right, ast.Constant)
            and node.right.value == 0
            and not (
                isinstance(node.op, ast.Mod)
                and isinstance(node.left, (ast.Constant, ast.JoinedStr))
                and isinstance(getattr(node.left, "value", ""), (str, bytes))
            )
        ):
            issues.append(
                CodeIssue(
                    rule_id="PY005",
                    severity="error",
                    line=node.lineno,
                    message="除数为零，数值运算将触发异常。",
                    suggestion="检查分母，先处理零值分支。",
                )
            )

        # PY006: assert on non-empty tuple
        if (
            isinstance(node, ast.Assert)
            and isinstance(node.test, ast.Tuple)
            and node.test.elts
            and any(not isinstance(x, ast.Starred) for x in node.test.elts)
        ):
            issues.append(
                CodeIssue(
                    rule_id="PY006",
                    severity="warning",
                    line=node.lineno,
                    message="assert 检查的是非空元组，条件始终为真。",
                    suggestion="去掉元组外层括号，使用 assert 条件, 提示信息。",
                )
            )

        # PY007: is / is not with literals; PY012: == / != with None
        if isinstance(node, ast.Compare):
            if any(
                isinstance(op, (ast.Is, ast.IsNot))
                and any(
                    isinstance(x, ast.Constant)
                    and type(x.value) in (int, float, str, bytes, complex)
                    for x in (left, right)
                )
                for op, left, right in zip(node.ops, [node.left, *node.comparators], node.comparators)
            ):
                issues.append(
                    CodeIssue(
                        rule_id="PY007",
                        severity="warning",
                        line=node.lineno,
                        message="使用对象身份比较数值或字符串字面量，结果可能不符合预期。",
                        suggestion="比较值请用 == 或 !=，比较 None 时保留 is。",
                    )
                )
            if any(
                isinstance(op, (ast.Eq, ast.NotEq))
                and any(isinstance(x, ast.Constant) and x.value is None for x in (left, right))
                for op, left, right in zip(node.ops, [node.left, *node.comparators], node.comparators)
            ):
                issues.append(
                    CodeIssue(
                        rule_id="PY012",
                        severity="warning",
                        line=node.lineno,
                        message="使用 == 或 != 与 None 比较，在自定义 __eq__ 对象上可能产生歧义。",
                        suggestion="请改用 is None 或 is not None。",
                    )
                )

        # PY003 & PY008: function checks
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for default in [*node.args.defaults, *node.args.kw_defaults]:
                if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                    issues.append(
                        CodeIssue(
                            rule_id="PY003",
                            severity="warning",
                            line=node.lineno,
                            message=f"函数 `{node.name}` 使用了可变对象作为默认参数，跨调用会共享状态。",
                            suggestion="将默认值改为 None，并在函数体内初始化新的列表、字典或集合。",
                        )
                    )
            complexity = _cyclomatic_complexity(node)
            end_lineno = getattr(node, "end_lineno", node.lineno) or node.lineno
            func_len = max(1, end_lineno - node.lineno + 1)
            if complexity >= 8 or func_len > 45:
                issues.append(
                    CodeIssue(
                        rule_id="PY008",
                        severity="info",
                        line=node.lineno,
                        message=f"函数 `{node.name}` 圈复杂度为 {complexity}（长度 {func_len} 行），维护与测试成本偏高。",
                        suggestion="将分支逻辑拆分为职责单一的小函数，并为关键分支补充单元测试。",
                    )
                )

        # PY004 & PY009: dangerous dynamic execution / shell / pickle
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "eval":
                issues.append(
                    CodeIssue(
                        rule_id="PY004",
                        severity="error",
                        line=node.lineno,
                        message="动态执行 eval() 会引入任意代码注入风险。",
                        suggestion="使用 ast.literal_eval、显式解析器或白名单映射替代 eval。",
                    )
                )
            elif isinstance(node.func, ast.Name) and node.func.id == "exec":
                issues.append(
                    CodeIssue(
                        rule_id="PY009",
                        severity="error",
                        line=node.lineno,
                        message="动态执行 exec() 会引入严重代码注入风险。",
                        suggestion="移除 exec()，改用显式函数分发或受控配置表。",
                    )
                )
            elif isinstance(node.func, ast.Name) and node.func.id == "open" and id(node) not in with_managed_calls:
                issues.append(
                    CodeIssue(
                        rule_id="PY013",
                        severity="warning",
                        line=node.lineno,
                        message="调用 open() 未使用 with 上下文管理器，异常时可能造成文件句柄泄漏。",
                        suggestion="改用 `with open(...) as f:` 确保文件句柄自动关闭。",
                    )
                )
            elif isinstance(node.func, ast.Attribute):
                attr = node.func.attr
                owner = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
                if owner == "subprocess" and attr in _SUBPROCESS_FUNCS:
                    shell_true = any(
                        kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                        for kw in node.keywords
                    )
                    if shell_true:
                        issues.append(
                            CodeIssue(
                                rule_id="PY009",
                                severity="error",
                                line=node.lineno,
                                message=f"subprocess.{attr}(..., shell=True) 存在命令注入风险。",
                                suggestion="改用参数列表传参并设置 shell=False。",
                            )
                        )
                elif owner == "pickle" and attr in {"load", "loads"}:
                    issues.append(
                        CodeIssue(
                            rule_id="PY009",
                            severity="error",
                            line=node.lineno,
                            message=f"pickle.{attr}() 反序列化不可信数据可执行任意代码。",
                            suggestion="改用 JSON 等安全序列化格式，或仅对签名校验通过的数据反序列化。",
                        )
                    )
                elif owner == "os" and attr == "system":
                    issues.append(
                        CodeIssue(
                            rule_id="PY009",
                            severity="error",
                            line=node.lineno,
                            message="os.system() 通过 shell 执行命令，存在命令注入风险。",
                            suggestion="改用 subprocess.run([...], shell=False, check=True)。",
                        )
                    )

        # PY010: hardcoded secret literal
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            val = node.value.value.strip()
            if val and val.lower() not in _PLACEHOLDER_SECRET_VALUES and len(val) >= 6:
                for target in node.targets:
                    if isinstance(target, ast.Name) and _SECRET_NAME_RE.search(target.id):
                        issues.append(
                            CodeIssue(
                                rule_id="PY010",
                                severity="warning",
                                line=node.lineno,
                                message=f"疑似在代码中硬编码敏感凭据 `{target.id}`。",
                                suggestion="改为通过环境变量（os.getenv）或密钥管理服务注入凭据，禁止硬编码入库。",
                            )
                        )

    # PY011: unused top-level imports
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                bound = alias.asname or alias.name.split(".")[0]
                if bound not in used_names:
                    issues.append(
                        CodeIssue(
                            rule_id="PY011",
                            severity="warning",
                            line=stmt.lineno,
                            message=f"导入的模块 `{bound}` 未在代码中使用。",
                            suggestion=f"移除未使用的导入 `{alias.name}` 以保持代码整洁。",
                        )
                    )
        elif isinstance(stmt, ast.ImportFrom):
            if stmt.module == "__future__":
                continue
            for alias in stmt.names:
                if alias.name == "*":
                    continue
                bound = alias.asname or alias.name
                if bound not in used_names:
                    issues.append(
                        CodeIssue(
                            rule_id="PY011",
                            severity="warning",
                            line=stmt.lineno,
                            message=f"导入的符号 `{bound}` 未在代码中使用。",
                            suggestion=f"移除未使用的导入 `{bound}`。",
                        )
                    )

    severity_rank = {"error": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda item: (severity_rank[item.severity], item.line or 0, item.rule_id))

    return ToolResult(
        tool_name="analyze_python",
        success=True,
        data={
            "issues": [issue.model_dump(mode="json") for issue in issues],
            "syntax_valid": True,
            "line_count": len(code.splitlines()),
        },
    )


def build_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register("read_source", read_source)
    registry.register("summarize_structure", summarize_structure)
    registry.register("analyze_python", analyze_python)
    return registry
