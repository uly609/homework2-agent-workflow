(() => {
  const $ = (id) => document.getElementById(id);
  let scenarios = {};
  let currentRun = null;
  let activeTab = 'reviews';

  const AGENTS = [
    ['review_agent', '1. ReviewAgent'],
    ['fix_agent', '2. FixAgent'],
    ['verify_agent', '3. VerifyAgent'],
    ['report_agent', '4. ReportAgent'],
  ];

  function esc(s) {
    return String(s ?? '').replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  }

  function renderStepper(statuses = {}) {
    $('stepper').innerHTML = AGENTS.map(([key, label]) => {
      const st = statuses[key] || 'pending';
      return `<div class="step"><div class="name">${label}</div><span class="badge ${esc(st)}">${esc(st)}</span></div>`;
    }).join('');
  }

  function renderTab() {
    if (!currentRun) return;
    const el = $('tabContent');
    if (activeTab === 'reviews') {
      const runs = currentRun.review_runs || [];
      el.innerHTML = runs.map((r, i) => {
        const items = (r.issues || []).map((iss) =>
          `<div class="issue ${esc(iss.severity)}"><strong>[${esc(iss.severity)}] ${esc(iss.rule_id)}</strong> (L${iss.line || '?'})：${esc(iss.message)}<div style="color:#94a3b8;margin-top:4px;">建议：${esc(iss.suggestion)}</div></div>`
        ).join('') || '<div style="color:#86efac;font-size:13px;">✓ 本轮未发现静态问题</div>';
        return `<div style="margin-bottom:12px;"><div style="font-weight:700;margin-bottom:6px;">第 ${i + 1} 轮审查（${(r.issues || []).length} 项）</div>${items}</div>`;
      }).join('');
    } else if (activeTab === 'diff') {
      const text = currentRun.pending_patch?.diff || (currentRun.patches?.length
        ? `--- before.py\n+++ after.py\n\n[原始]\n${currentRun.original_code}\n\n[修复后]\n${currentRun.final_code}`
        : '本轮未应用自动补丁（可能已跳过、被人工拒绝或因测试失败自动回滚）。');
      el.innerHTML = `<pre>${esc(text)}</pre>`;
    } else if (activeTab === 'tests') {
      const runs = currentRun.test_runs || [];
      el.innerHTML = runs.length
        ? runs.map((t, i) => `<div style="margin-bottom:10px;"><div><strong>#${i + 1} [${esc(t.phase)}]</strong> · <span class="badge ${t.ok ? 'passed' : 'failed'}">${t.executed ? (t.ok ? 'PASS' : 'FAIL') : 'SKIPPED'}</span> (${t.duration_ms}ms)</div><pre>${esc((t.stdout || '') + '\n' + (t.stderr || ''))}</pre></div>`).join('')
        : '<pre>暂无测试回执。</pre>';
    } else if (activeTab === 'messages') {
      const lines = (currentRun.messages || []).map((m) =>
        `${m.sequence}. [${m.sender} -> ${m.recipient}] ${m.kind} ${JSON.stringify(m.payload)}`
      ).join('\n');
      el.innerHTML = `<pre>${esc(lines)}</pre>`;
    } else if (activeTab === 'manifest') {
      const m = currentRun.manifest;
      el.innerHTML = `<pre>${esc(m ? JSON.stringify(m, null, 2) : '运行多文件项目（顶部绿色按钮）可查看每文件 SHA-256 校验清单。')}</pre>`;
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
    renderStepper(run.node_statuses || {});
    const awaiting = run.status === 'awaiting_approval' && run.pending_patch;
    $('approvalBox').style.display = awaiting ? 'block' : 'none';
    if (awaiting) $('pendingDiff').textContent = run.pending_patch.diff || '';
    $('btnExportMd').disabled = !run.report_markdown;
    $('btnExportJson').disabled = false;
    renderTab();
  }

  async function refreshRuns() {
    const res = await fetch('/api/runs');
    const data = await res.json();
    $('runsList').innerHTML = (data.runs || []).slice(0, 8).map((r) =>
      `<div class="run-item" data-id="${esc(r.workflow_id)}"><span><strong>${esc(r.workflow_id)}</strong> · ${esc(r.approval_policy)} · 剩余 ${r.remaining_issues} 项</span><span class="badge ${r.status === 'awaiting_approval' ? 'awaiting_approval' : (r.verification_passed ? 'passed' : 'failed')}">${esc(r.status)}</span></div>`
    ).join('') || '<div style="color:#94a3b8;font-size:12px;">暂无历史记录</div>';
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
    renderStepper();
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
        currentRun = {
          ...data,
          node_statuses: {
            review_agent: 'passed',
            fix_agent: data.rolled_back ? 'rolled_back' : (data.patches?.length ? 'passed' : 'skipped'),
            verify_agent: data.parallel_gates?.dynamic_gate?.ok ? 'passed' : 'failed',
            report_agent: 'passed',
          },
          review_runs: [],
          messages: [],
        };
        renderStepper(currentRun.node_statuses);
        $('approvalBox').style.display = 'none';
        $('btnExportMd').disabled = false;
        $('btnExportJson').disabled = false;
        activeTab = 'report';
        document.querySelectorAll('.tab-btn').forEach((b) => b.classList.toggle('active', b.dataset.tab === 'report'));
        renderTab();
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
    btn.addEventListener('click', () => {
      document.querySelectorAll('.tab-btn').forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      activeTab = btn.dataset.tab;
      renderTab();
    });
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
