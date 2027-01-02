(() => {
  const $ = (id) => document.getElementById(id);
  let scenarios = {};
  let currentRun = null;
  let activeTab = 'reviews';

  function esc(s) {
    return String(s ?? '').replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  }

  function renderDiffHtml(diffText) {
    if (!diffText || !diffText.trim()) {
      return '<div class="diff-line" style="color:#64748b;padding:10px;">本轮未应用自动补丁（可能已跳过、被人工拒绝或因测试失败自动回滚）。</div>';
    }
    return diffText.split('\n').map((line) => {
      let cls = 'diff-line';
      if (line.startsWith('+') && !line.startsWith('+++')) cls += ' diff-add';
      else if (line.startsWith('-') && !line.startsWith('---')) cls += ' diff-del';
      else if (line.startsWith('@@') || line.startsWith('---') || line.startsWith('+++')) cls += ' diff-hunk';
      return `<div class="${cls}">${esc(line)}</div>`;
    }).join('');
  }

  function renderGraph(run) {
    const st = (run && run.node_statuses) || {};
    const reviewSt = st.review_agent || 'pending';
    // 复审轮没有新补丁时节点会记为 skipped，已应用过补丁则仍显示通过。
    const fixSt = st.fix_agent === 'skipped' && run?.patches?.length ? 'passed' : (st.fix_agent || 'pending');
    const verifySt = st.verify_agent || 'pending';
    const reportSt = st.report_agent || 'pending';
    const isManual = (run?.config?.approval_policy === 'manual') || run?.status === 'awaiting_approval';
    const approvalSt = run?.status === 'awaiting_approval'
      ? 'awaiting_approval'
      : (run?.approval_history?.length ? (run.approval_history[0].approved ? 'passed' : 'skipped') : (isManual ? 'pending' : 'skipped'));
    const rolledBack = fixSt === 'rolled_back' || Boolean(run?.rolled_back);
    const isMulti = run?.mode === 'multi_file';
    const waiting = run?.status === 'awaiting_approval';
    const statusText = {
      pending: '待运行', running: '运行中', passed: '通过', failed: '失败',
      skipped: '跳过', awaiting_approval: '等待审批', rolled_back: '已回滚', baseline: '基线通过',
    };

    const nodes = [
      { id: 'review', x: 16, y: 58, w: 120, h: 56, title: '1. ReviewAgent', sub: 'AST 静态审查', status: reviewSt, tab: 'reviews' },
      { id: 'fix', x: 166, y: 58, w: 118, h: 56, title: '2. FixAgent', sub: '受限补丁+护栏', status: fixSt, tab: 'diff' },
      { id: 'gate', x: 314, y: 58, w: 112, h: 56, title: '人工审批门', sub: isManual ? 'manual 门禁' : 'auto 直通', status: approvalSt, tab: 'diff' },
      { id: 'verify_s', x: 458, y: 18, w: 126, h: 50, title: '3a. 静态复核', sub: 'AST 门禁', status: waiting || verifySt === 'pending' ? 'pending' : rolledBack && !isMulti ? 'skipped' : (run?.final_issue_count === 0 || (run?.review_runs?.length > 1 && run.review_runs.at(-1).issues.length === 0) ? 'passed' : verifySt), tab: 'reviews' },
      { id: 'verify_d', x: 458, y: 102, w: 126, h: 50, title: '3b. VerifyAgent', sub: isMulti ? 'unittest 并行' : '隔离子进程单测', status: verifySt, label: waiting && verifySt === 'passed' ? 'baseline' : verifySt, tab: 'tests' },
      { id: 'report', x: 614, y: 58, w: 112, h: 56, title: '4. ReportAgent', sub: '报告 & SHA-256', status: reportSt, tab: 'report' },
    ];

    const edgeClass = (cond, kind = 'active') => (cond ? `wf-edge ${kind}` : 'wf-edge');
    const svg = `
      <defs>
        <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 1 L 10 5 L 0 9 z" fill="#94a3b8" />
        </marker>
        <marker id="arr-ok" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 1 L 10 5 L 0 9 z" fill="#16a34a" />
        </marker>
        <marker id="arr-rb" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 1 L 10 5 L 0 9 z" fill="#dc2626" />
        </marker>
      </defs>
      <path d="M 136 86 L 166 86" class="${edgeClass(reviewSt === 'passed')}" marker-end="url(#${reviewSt === 'passed' ? 'arr-ok' : 'arr'})" />
      <path d="M 284 86 L 314 86" class="${edgeClass(fixSt === 'passed' || fixSt === 'awaiting_approval')}" marker-end="url(#${fixSt === 'passed' ? 'arr-ok' : 'arr'})" />
      <path d="M 426 76 L 458 44" class="${edgeClass(verifySt === 'passed' || verifySt === 'failed')}" marker-end="url(#arr)" />
      <path d="M 426 96 L 458 126" class="${edgeClass(verifySt === 'passed' || verifySt === 'failed')}" marker-end="url(#arr)" />
      <path d="M 584 44 L 614 76" class="${edgeClass(reportSt === 'passed')}" marker-end="url(#${reportSt === 'passed' ? 'arr-ok' : 'arr'})" />
      <path d="M 584 126 L 614 96" class="${edgeClass(reportSt === 'passed')}" marker-end="url(#${reportSt === 'passed' ? 'arr-ok' : 'arr'})" />
      <path d="M 520 152 C 520 184, 225 184, 225 114" class="${edgeClass(rolledBack, 'rollback')}" marker-end="url(#${rolledBack ? 'arr-rb' : 'arr'})" />
      <text x="330" y="182" class="wf-edge-label">${rolledBack ? '单测失败 -> 原子回滚 & 写入经验' : '失败自动回滚保护路径'}</text>
      ${nodes.map((n) => `
        <g class="wf-node ${esc(n.status)}" data-tab="${esc(n.tab)}" transform="translate(${n.x},${n.y})">
          <rect width="${n.w}" height="${n.h}" />
          <text x="10" y="18" class="title">${esc(n.title)}</text>
          <text x="10" y="32" class="sub">${esc(n.sub)}</text>
          <text x="10" y="45" class="sub">${esc(statusText[n.label || n.status] || n.status)}</text>
        </g>
      `).join('')}
    `;
    const el = $('workflowGraph');
    el.innerHTML = svg;
    el.querySelectorAll('.wf-node').forEach((g) => {
      g.addEventListener('click', () => switchTab(g.dataset.tab));
    });

    const badge = $('runStatusBadge');
    if (!run) {
      badge.className = 'badge pending';
      badge.textContent = '未运行';
      $('graphMeta').textContent = '等待执行';
    } else {
      const cls = run.status === 'awaiting_approval' ? 'awaiting_approval' : (run.verification_passed ? 'passed' : 'failed');
      badge.className = `badge ${cls}`;
      badge.textContent = `${run.status}${run.verification_passed ? ' · 全绿' : ''}`;
      $('graphMeta').textContent = `运行 ID: ${run.workflow_id} · 补丁 ${run.patches?.length || 0} 项`;
    }
  }

  function switchTab(tabName) {
    activeTab = tabName;
    document.querySelectorAll('.tab-btn').forEach((b) => b.classList.toggle('active', b.dataset.tab === tabName));
    renderTab();
  }

  function renderTab() {
    if (!currentRun) return;
    const el = $('tabContent');
    if (activeTab === 'reviews') {
      const runs = currentRun.review_runs || [];
      if (!runs.length && currentRun.parallel_gates?.static_gate) {
        const sg = currentRun.parallel_gates.static_gate;
        el.innerHTML = `<pre>多文件静态复核：剩余 ${sg.total_issues} 项问题，语法错误 ${sg.syntax_errors.length} 项。</pre>`;
        return;
      }
      el.innerHTML = runs.map((r, i) => {
        const items = (r.issues || []).map((iss) =>
          `<div class="issue ${esc(iss.severity)}"><strong>[${esc(iss.severity)}] ${esc(iss.rule_id)}</strong> (L${iss.line || '?'})：${esc(iss.message)}<div style="color:#64748b;margin-top:4px;">建议：${esc(iss.suggestion)}</div></div>`
        ).join('') || '<div style="color:#16a34a;font-size:13px;">本轮未发现静态问题。</div>';
        return `<div style="margin-bottom:12px;"><div style="font-weight:700;margin-bottom:6px;font-size:13px;">第 ${i + 1} 轮审查（${(r.issues || []).length} 项）</div>${items}</div>`;
      }).join('');
    } else if (activeTab === 'diff') {
      let diffText = currentRun.pending_patch?.diff || '';
      if (!diffText && currentRun.diffs) {
        diffText = Object.values(currentRun.diffs).join('\n');
      }
      if (!diffText && currentRun.patches?.length) {
        const p = currentRun.patches[0];
        diffText = p.diff || `--- before.py\n+++ after.py\n${(p.before || '').split('\n').map((l) => '-' + l).join('\n')}\n${(p.after || '').split('\n').map((l) => '+' + l).join('\n')}`;
      }
      el.innerHTML = `<div class="diff-box">${renderDiffHtml(diffText)}</div>`;
    } else if (activeTab === 'tests') {
      const runs = currentRun.test_runs || (currentRun.parallel_gates?.dynamic_gate ? [currentRun.parallel_gates.dynamic_gate] : []);
      el.innerHTML = runs.length
        ? runs.map((t, i) => `<div style="margin-bottom:10px;"><div style="margin-bottom:4px;font-size:13px;"><strong>#${i + 1} [${esc(t.phase || t.gate)}]</strong> · <span class="badge ${t.ok ? 'passed' : 'failed'}">${t.executed ? (t.ok ? 'PASS' : 'FAIL') : 'SKIPPED'}</span> (${t.duration_ms}ms)</div><pre>${esc(((t.stdout || '') + '\n' + (t.stderr || '')).trim())}</pre></div>`).join('')
        : '<pre>暂无测试回执。</pre>';
    } else if (activeTab === 'messages') {
      const lines = (currentRun.messages || []).map((m) =>
        `${m.sequence}. [${m.sender} -> ${m.recipient}] ${m.kind} ${JSON.stringify(m.payload)}`
      ).join('\n') || '多文件批处理模式未生成单文件逐条消息。';
      el.innerHTML = `<pre>${esc(lines)}</pre>`;
    } else if (activeTab === 'manifest') {
      const m = currentRun.manifest;
      el.innerHTML = `<pre>${esc(m ? JSON.stringify(m, null, 2) : '点击顶部「运行多文件项目 (mini_ledger)」生成每文件 SHA-256 校验清单。')}</pre>`;
    } else if (activeTab === 'lessons') {
      fetch('/api/lessons').then((r) => r.json()).then((d) => {
        el.innerHTML = `<pre>${esc(JSON.stringify(d, null, 2))}</pre>`;
      });
    } else if (activeTab === 'report') {
      el.innerHTML = `<pre>${esc(currentRun.report_markdown || '等待工作流完成后生成报告。')}</pre>`;
    }
  }

  function renderRun(run) {
    currentRun = run;
    renderGraph(run);
    const awaiting = run.status === 'awaiting_approval' && run.pending_patch;
    $('approvalBox').style.display = awaiting ? 'block' : 'none';
    if (awaiting) $('pendingDiff').innerHTML = renderDiffHtml(run.pending_patch.diff || '');
    $('btnExportMd').disabled = !run.report_markdown;
    $('btnExportJson').disabled = false;
    renderTab();
  }

  async function refreshRuns() {
    const res = await fetch('/api/runs');
    const data = await res.json();
    $('runsList').innerHTML = (data.runs || []).slice(0, 8).map((r) =>
      `<div class="run-item" data-id="${esc(r.workflow_id)}"><span><strong>${esc(r.workflow_id)}</strong> · ${esc(r.approval_policy)} · 剩余 ${r.remaining_issues} 项</span><span class="badge ${r.status === 'awaiting_approval' ? 'awaiting_approval' : (r.verification_passed ? 'passed' : 'failed')}">${esc(r.status)}</span></div>`
    ).join('') || '<div style="color:#64748b;font-size:12px;">暂无历史记录</div>';
    $('runsList').querySelectorAll('.run-item').forEach((item) => {
      item.addEventListener('click', async () => {
        const r = await fetch(`/api/runs/${encodeURIComponent(item.dataset.id)}`);
        if (r.ok) renderRun(await r.json());
      });
    });
  }

  function applyScenario(key) {
    const sc = scenarios[key];
    if (!sc) return;
    $('codeInput').value = sc.code;
    $('testInput').value = sc.test_code || '';
    $('approvalPolicy').value = sc.approval_policy || 'auto';
  }

  async function init() {
    renderGraph(null);
    const res = await fetch('/api/scenarios');
    const data = await res.json();
    scenarios = data.scenarios || {};
    $('scenarioSelect').innerHTML = Object.entries(scenarios)
      .map(([k, v]) => `<option value="${esc(k)}">${esc(v.title)}</option>`).join('');
    applyScenario(Object.keys(scenarios)[0]);
    await refreshRuns();
  }

  $('btnLoadScenario').addEventListener('click', () => applyScenario($('scenarioSelect').value));
  $('btnMultiFileDemo').addEventListener('click', async () => {
    $('btnMultiFileDemo').disabled = true;
    try {
      const res = await fetch('/api/workspace-demo', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ respect_lessons: true }),
      });
      const data = await res.json();
      if (!res.ok) alert(data.error || '运行失败');
      else {
        renderRun({
          ...data,
          node_statuses: {
            review_agent: 'passed',
            fix_agent: data.rolled_back ? 'rolled_back' : (data.patches?.length ? 'passed' : 'skipped'),
            verify_agent: data.parallel_gates?.dynamic_gate?.ok ? 'passed' : 'failed',
            report_agent: 'passed',
          },
          review_runs: [],
          messages: [],
        });
        switchTab('report');
      }
    } finally {
      $('btnMultiFileDemo').disabled = false;
    }
  });

  $('btnRun').addEventListener('click', async () => {
    $('btnRun').disabled = true;
    try {
      const res = await fetch('/api/runs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          code: $('codeInput').value,
          test_code: $('testInput').value,
          approval_policy: $('approvalPolicy').value,
          max_rounds: Number($('maxRounds').value || 2),
        }),
      });
      const data = await res.json();
      if (!res.ok) alert(data.error || '运行失败');
      else { renderRun(data); await refreshRuns(); }
    } finally {
      $('btnRun').disabled = false;
    }
  });

  async function sendDecision(approved) {
    if (!currentRun) return;
    const res = await fetch(`/api/runs/${encodeURIComponent(currentRun.workflow_id)}/decision`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approved, feedback: $('approvalFeedback').value }),
    });
    const data = await res.json();
    if (!res.ok) alert(data.error || '审批提交失败');
    else { $('approvalFeedback').value = ''; renderRun(data); await refreshRuns(); }
  }

  $('btnApprove').addEventListener('click', () => sendDecision(true));
  $('btnReject').addEventListener('click', () => sendDecision(false));

  document.querySelectorAll('.tab-btn').forEach((btn) => {
    btn.addEventListener('click', () => switchTab(btn.dataset.tab));
  });

  function downloadFile(name, content, mime) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([content], { type: mime }));
    a.download = name;
    a.click();
  }

  $('btnExportMd').addEventListener('click', () => {
    if (currentRun?.report_markdown) downloadFile(`${currentRun.workflow_id}.md`, currentRun.report_markdown, 'text/markdown');
  });
  $('btnExportJson').addEventListener('click', () => {
    if (currentRun) downloadFile(`${currentRun.workflow_id}.json`, JSON.stringify(currentRun, null, 2), 'application/json');
  });

  init();
})();
