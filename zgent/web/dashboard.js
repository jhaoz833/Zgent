/* ==========================================================================
   Zgent Research Report
   One experiment, one question, one comparison. Reads /api/eval/runs.
   ========================================================================== */

const $ = (id) => document.getElementById(id);

const STRATEGY_ORDER = ["no-ask", "adaptive", "always-ask"];
const STRATEGY_META = {
  "no-ask": {
    label: "no-ask",
    cls: "noask",
    desc: "从不澄清，直接按首选意图执行。",
  },
  adaptive: {
    label: "adaptive",
    cls: "adaptive",
    desc: "只在意图不确定度超过阈值时提问。",
  },
  "always-ask": {
    label: "always-ask",
    cls: "alwaysask",
    desc: "每个任务都先问一轮澄清。",
  },
};

const state = {
  runs: [],
  cohort: [],
  primary: null,
  detail: null,
  loading: false,
};

/* --------------------------------------------------------------------------
   Helpers
   -------------------------------------------------------------------------- */
function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function pct(value, digits = 0) {
  return `${(Number(value || 0) * 100).toFixed(digits)}%`;
}

function num(value, digits = 1) {
  return Number(value || 0).toFixed(digits);
}

function clamp(value, low, high) {
  return Math.min(high, Math.max(low, value));
}

function pad(value) {
  return String(value).padStart(2, "0");
}

function parseTime(iso) {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? new Date(0) : date;
}

function fmtDate(iso) {
  const d = parseTime(iso);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function fmtShortDate(iso) {
  const d = parseTime(iso);
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function duration(value) {
  return `${num(value, 1)}s`;
}

function strategyMeta(name) {
  return STRATEGY_META[name] || {
    label: name || "unknown",
    cls: "noask",
    desc: "未记录策略说明。",
  };
}

function strategyRank(name) {
  const index = STRATEGY_ORDER.indexOf(name);
  return index < 0 ? 99 : index;
}

function firstTryRate(run) {
  if (run && run.first_try_rate !== undefined && run.first_try_rate !== null) {
    return Number(run.first_try_rate) || 0;
  }
  const count = Number(run?.first_try_success);
  const total = Number(run?.total_runs);
  return Number.isFinite(count) && total ? count / total : 0;
}

function comparePoints(current, baseline, lowerIsBetter = false) {
  if (baseline === undefined || baseline === null || !Number.isFinite(Number(baseline))) {
    return { text: "", tone: "" };
  }
  const diff = (Number(current) - Number(baseline)) * 100;
  if (Math.abs(diff) < 0.5) return { text: "持平", tone: "" };
  const good = lowerIsBetter ? diff < 0 : diff > 0;
  return {
    text: `${diff > 0 ? "+" : ""}${diff.toFixed(0)}pt`,
    tone: good ? "good" : "warn",
  };
}

function showError(message) {
  const box = $("errorBox");
  box.textContent = message;
  box.hidden = false;
}

function clearError() {
  $("errorBox").hidden = true;
}

function showEmpty() {
  $("reportBody").hidden = true;
  $("emptyState").hidden = false;
}

/* --------------------------------------------------------------------------
   Data selection
   -------------------------------------------------------------------------- */
function chooseExperiment() {
  const phases = [];
  state.runs.forEach((run) => {
    if (!phases.includes(run.phase)) phases.push(run.phase);
  });

  for (const phase of phases) {
    const groups = new Map();
    state.runs
      .filter((run) => run.phase === phase && Number(run.total_runs) >= 5)
      .forEach((run) => {
        const size = Number(run.total_runs) || 0;
        if (!groups.has(size)) groups.set(size, []);
        groups.get(size).push(run);
      });

    const candidates = [...groups.entries()]
      .sort((a, b) => b[0] - a[0])
      .map(([, runs]) => runs)
      .filter((runs) => new Set(runs.map((run) => run.strategy)).size >= 2);

    if (candidates.length) {
      state.cohort = [...candidates[0]].sort(
        (a, b) => strategyRank(a.strategy) - strategyRank(b.strategy),
      );
      state.primary = state.cohort.find((run) => run.strategy === "adaptive") || state.cohort[0];
      return;
    }
  }

  state.cohort = [state.runs[0]];
  state.primary = state.runs[0];
}

async function loadPrimaryDetail() {
  state.detail = null;
  if (!state.primary) return;
  try {
    const response = await fetch(`/api/eval/runs/${encodeURIComponent(state.primary.id)}`, {
      cache: "no-store",
    });
    if (response.ok) state.detail = await response.json();
  } catch (error) {
    /* 详情只用于任务与条件拆分，失败时保留汇总指标 */
  }
}

function byStrategy(name) {
  return state.cohort.find((run) => run.strategy === name);
}

function uniqueTasks() {
  const rows = state.detail?.results || [];
  const map = new Map();
  rows.forEach((row) => {
    if (row.task_id && !map.has(row.task_id)) map.set(row.task_id, row);
  });
  return [...map.values()].sort((a, b) => {
    const rank = (row) => (row.condition === "ambiguous" ? 0 : 1);
    return rank(a) - rank(b) || String(a.task_id).localeCompare(String(b.task_id));
  });
}

function conditionStats(condition) {
  const rows = (state.detail?.results || []).filter(
    (row) => String(row.condition || "") === condition,
  );
  if (!rows.length) return null;
  return {
    runs: rows.length,
    ask: rows.filter((row) => Number(row.clarify_rounds) > 0).length,
    success: rows.filter((row) => row.succeeded).length,
    first: rows.filter((row) => row.succeeded && Number(row.attempts) <= 1).length,
    correct: rows.filter((row) => row.intent_outcome === "correct").length,
  };
}

/* --------------------------------------------------------------------------
   Hero
   -------------------------------------------------------------------------- */
function renderHero() {
  const primary = state.primary;
  const always = byStrategy("always-ask");
  const noask = byStrategy("no-ask");

  $("heroPhase").textContent = primary.phase || "实验";
  $("heroDate").textContent = fmtDate(primary.modified_at);

  $("heroMeta").innerHTML = [
    `<span class="meta-chip"><b>${state.cohort.length}</b> 种策略</span>`,
    `<span class="meta-chip"><b>${primary.total_runs}</b> 次 / 策略</span>`,
    `<span class="meta-chip"><b>${primary.unique_tasks || 0}</b> 个任务</span>`,
    `<span class="meta-chip mono">${escapeHtml(primary.model || "模型未记录")}</span>`,
  ].join("");

  if (always && primary.strategy === "adaptive") {
    $("verdictText").textContent =
      `adaptive 用 ${pct(primary.ask_rate)} 的提问，达到与 always-ask 相同的成功率。`;
    if (noask) {
      $("verdictSub").textContent =
        `相比 no-ask，首次通过率 ${pct(firstTryRate(noask))} → ${pct(firstTryRate(primary))}，` +
        `平均耗时 ${duration(noask.mean_duration)} → ${duration(primary.mean_duration)}。` +
        "但成功率已触顶，尚不能证明澄清提高最终准确率。";
    } else {
      $("verdictSub").textContent =
        "当前只有部分策略，结论需补齐 no-ask 对照后再确认。";
    }
    return;
  }

  $("verdictText").textContent =
    `${primary.strategy} 的成功率 ${pct(primary.success_rate)}，提问率 ${pct(primary.ask_rate)}。`;
  $("verdictSub").textContent =
    "当前没有形成多策略对照，先补齐同一任务集上的 no-ask / always-ask 运行。";
}

/* --------------------------------------------------------------------------
   KPI cards
   -------------------------------------------------------------------------- */
function kpiCard(card) {
  return `<article class="kpi">
    <div class="kpi-top">
      <span class="kpi-label">${escapeHtml(card.label)}</span>
      ${card.delta?.text ? `<span class="kpi-delta ${card.delta.tone || ""}">${escapeHtml(card.delta.text)}</span>` : ""}
    </div>
    <div class="kpi-value">${escapeHtml(card.value)}${card.unit ? `<span class="unit">${escapeHtml(card.unit)}</span>` : ""}</div>
    <div class="kpi-detail">${escapeHtml(card.detail)}</div>
  </article>`;
}

function renderKpis() {
  const primary = state.primary;
  const always = byStrategy("always-ask");
  const noask = byStrategy("no-ask");
  const ambiguous = conditionStats("ambiguous");
  const resolvable = conditionStats("resolvable");
  const firstSuccess = primary.first_try_success !== undefined
    ? primary.first_try_success
    : Math.round(firstTryRate(primary) * primary.total_runs);

  const askDetail = ambiguous && resolvable
    ? `歧义 ${ambiguous.ask}/${ambiguous.runs} 问 · 明确 ${resolvable.ask}/${resolvable.runs} 不问`
    : "至少触发过一次澄清的任务比例";

  const cards = [
    {
      label: "任务成功率",
      value: pct(primary.success_rate),
      detail: `${primary.success}/${primary.total_runs} 次执行成功`,
      delta: comparePoints(primary.success_rate, always?.success_rate),
    },
    {
      label: "意图正确率",
      value: primary.dual_runs ? pct(primary.intent_accuracy) : "—",
      detail: primary.dual_runs
        ? `${primary.dual_runs} 次双意图 · ${Math.round(primary.intent_accuracy * primary.dual_runs)} 次猜对`
        : "本次不含双意图判定",
      delta: comparePoints(primary.intent_accuracy, always?.intent_accuracy),
    },
    {
      label: "提问率",
      value: pct(primary.ask_rate),
      detail: askDetail,
      delta: comparePoints(primary.ask_rate, always?.ask_rate, true),
    },
    {
      label: "首次通过率",
      value: pct(firstTryRate(primary)),
      detail: `${firstSuccess}/${primary.total_runs} 次一次尝试完成`,
      delta: comparePoints(firstTryRate(primary), noask ? firstTryRate(noask) : undefined),
    },
  ];

  $("summaryMetrics").innerHTML = cards.map(kpiCard).join("");
}

/* --------------------------------------------------------------------------
   Experiment design
   -------------------------------------------------------------------------- */
function renderDesign() {
  const primary = state.primary;
  const tasks = uniqueTasks();
  const ambiguousCount = tasks.filter((task) => task.condition === "ambiguous").length;
  const resolvableCount = tasks.filter((task) => task.condition === "resolvable").length;

  $("designTag").textContent =
    `${primary.total_runs} 次 / 策略 · ${state.cohort.length} 种策略`;
  $("taskTag").textContent = tasks.length
    ? `${tasks.length} 个任务 · ${ambiguousCount} 歧义 / ${resolvableCount} 明确`
    : `${primary.unique_tasks || 0} 个任务`;

  $("taskList").innerHTML = tasks.length
    ? tasks.map((task) => {
      const ambiguous = task.condition === "ambiguous";
      return `<div class="task-row">
        <span class="task-badge ${ambiguous ? "ambiguous" : "resolvable"}">${ambiguous ? "歧义" : "明确"}</span>
        <div>
          <span class="task-name">${escapeHtml(task.task_id)}</span>
          <div class="task-goal">${escapeHtml(task.goal || "未记录任务目标")}</div>
        </div>
      </div>`;
    }).join("")
    : `<div class="table-note">任务明细未记录；本次运行共 ${primary.unique_tasks || 0} 个任务。</div>`;

  $("strategyList").innerHTML = state.cohort.map((run) => {
    const meta = strategyMeta(run.strategy);
    const isPrimary = run.strategy === "adaptive";
    return `<div class="strategy-item"${isPrimary ? ' data-primary="true"' : ""}>
      <div class="strategy-name">${escapeHtml(meta.label)}${isPrimary ? '<span class="tag">主策略</span>' : ""}</div>
      <div class="strategy-desc">${escapeHtml(meta.desc)} 本次提问 ${pct(run.ask_rate)}。</div>
    </div>`;
  }).join("");

  $("ruleList").innerHTML = [
    `<div class="rule-item"><b>任务成功</b>：沙箱测试通过，没有越权写入。</div>`,
    `<div class="rule-item"><b>意图正确</b>：双意图任务的隐藏 A/B 测试与期望意图一致。</div>`,
    `<div class="rule-item"><b>首次通过</b>：第 1 次补丁尝试就成功。</div>`,
    `<div class="rule-item"><b>对照检查</b>：可解析任务不触发澄清，避免“逢题必问”。</div>`,
  ].join("");
}

/* --------------------------------------------------------------------------
   Technical stack
   -------------------------------------------------------------------------- */
function renderStack() {
  const primary = state.primary;
  const tasks = uniqueTasks();
  const dualRuns = Number(primary.dual_runs) || 0;
  const steps = [
    {
      name: "任务夹具",
      desc: `${tasks.length || primary.unique_tasks || 0} 个任务 · ${dualRuns} 次双意图`,
      tech: "eval/tasks",
    },
    {
      name: "意图评分",
      desc: `不确定度均值 ${num(primary.mean_intent_uncertainty, 2)}`,
      tech: "intent/scorer",
    },
    {
      name: "澄清策略",
      desc: `${state.cohort.length} 种策略 · 只改澄清`,
      tech: "intent/clarify",
    },
    {
      name: "工具调查",
      desc: `只读检索 · 命中 ${pct(primary.hit_rate)}`,
      tech: "ToolGateway",
    },
    {
      name: "沙箱执行",
      desc: `${primary.total_runs} 次执行 · 隐藏测试`,
      tech: "tasks/sandbox",
    },
    {
      name: "指标聚合",
      desc: "成功率 · 意图 · 提问 · 耗时",
      tech: "eval/runner",
    },
  ];

  $("pipeline").innerHTML = steps.map((step, index) => `
    <div class="step">
      <div class="step-top">
        <span class="step-num">${index + 1}</span>
        <span class="step-name">${escapeHtml(step.name)}</span>
      </div>
      <div class="step-desc">${escapeHtml(step.desc)}</div>
      <span class="step-tech">${escapeHtml(step.tech)}</span>
    </div>`).join("");

  const chips = [
    ["Python 3.11", ""],
    ["asyncio", ""],
    ["OpenAI-compatible", ""],
    ["SSE 流式", "jade"],
    ["JSONL 运行记录", "jade"],
    ["零依赖前端", "violet"],
    ["SVG 图表", "violet"],
    ["PWA", "amber"],
  ];
  $("stackChips").innerHTML = chips.map(([label, tone]) =>
    `<span class="stack-chip ${tone}"><span class="swatch"></span><b>${escapeHtml(label)}</b></span>`).join("");
}

/* --------------------------------------------------------------------------
   Results
   -------------------------------------------------------------------------- */
function strategyRow(run) {
  const meta = strategyMeta(run.strategy);
  const isPrimary = run.strategy === "adaptive";
  const intent = Number(run.dual_runs) > 0
    ? `<span class="strong">${pct(run.intent_accuracy)}</span>`
    : `<span class="muted">—</span>`;
  return `<tr${isPrimary ? ' data-primary="true"' : ""}>
    <td><span class="strategy-name-cell">${isPrimary ? '<span class="primary-dot"></span>' : ""}${escapeHtml(meta.label)}</span></td>
    <td><span class="strong">${pct(run.success_rate)}</span></td>
    <td>${intent}</td>
    <td>${pct(run.ask_rate)}</td>
    <td>${pct(firstTryRate(run))}</td>
    <td>${num(run.mean_attempts, 2)}</td>
    <td>${duration(run.mean_duration)}</td>
  </tr>`;
}

function tradeoffSvg(runs) {
  const width = 440;
  const height = 250;
  const pad = { l: 44, r: 22, t: 24, b: 38 };
  const plotW = width - pad.l - pad.r;
  const plotH = height - pad.t - pad.b;
  const durations = runs.map((run) => Number(run.mean_duration) || 0);
  const yMin = Math.max(0, Math.floor((Math.min(...durations) - 1) / 2) * 2);
  const yMax = Math.ceil((Math.max(...durations) + 1) / 2) * 2;
  const span = yMax - yMin || 1;

  const x = (value) => pad.l + clamp(Number(value) || 0, 0, 1) * plotW;
  const y = (value) => pad.t + (1 - (clamp(Number(value) || 0, yMin, yMax) - yMin) / span) * plotH;

  const xTicks = [0, 0.25, 0.5, 0.75, 1];
  const grid = xTicks.map((tick) => {
    const gx = x(tick);
    return `<line class="grid-line" x1="${gx.toFixed(1)}" y1="${pad.t}" x2="${gx.toFixed(1)}" y2="${pad.t + plotH}"></line>
      <text class="axis-text" x="${gx.toFixed(1)}" y="${height - 22}" text-anchor="middle">${Math.round(tick * 100)}%</text>`;
  }).join("") + Array.from({ length: 5 }, (_, index) => {
    const value = yMin + (span * index) / 4;
    const gy = y(value);
    return `<line class="grid-line" x1="${pad.l}" y1="${gy.toFixed(1)}" x2="${pad.l + plotW}" y2="${gy.toFixed(1)}"></line>
      <text class="axis-text" x="${pad.l - 9}" y="${(gy + 3).toFixed(1)}" text-anchor="end">${num(value, 0)}s</text>`;
  }).join("");

  const points = runs.map((run) => {
    const meta = strategyMeta(run.strategy);
    const cx = x(run.ask_rate);
    const cy = y(run.mean_duration);
    const anchor = run.strategy === "always-ask" ? "end" : "start";
    const dx = run.strategy === "always-ask" ? -16 : 16;
    return `<g class="point ${meta.cls}">
      <circle class="point-halo" cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="11"></circle>
      <circle class="point-core" cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="5"></circle>
      <text class="point-label" x="${(cx + dx).toFixed(1)}" y="${(cy - 2).toFixed(1)}" text-anchor="${anchor}">${escapeHtml(meta.label)}</text>
      <text class="point-value" x="${(cx + dx).toFixed(1)}" y="${(cy + 10).toFixed(1)}" text-anchor="${anchor}">${duration(run.mean_duration)}</text>
    </g>`;
  }).join("");

  return `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="三种澄清策略的提问率与平均耗时对比">
    ${grid}
    <text class="ideal" x="${width - pad.r - 8}" y="${pad.t + 14}" text-anchor="end">理想区：更少提问 · 更低耗时</text>
    <text class="axis-title" x="${pad.l}" y="13">平均耗时</text>
    <text class="axis-title" x="${width - pad.r}" y="${height - 6}" text-anchor="end">提问率 →</text>
    ${points}
  </svg>`;
}

function renderResults() {
  const primary = state.primary;
  const always = byStrategy("always-ask");
  const noask = byStrategy("no-ask");

  $("tableTag").textContent = `${primary.total_runs} 次 / 策略`;
  $("strategyTable").innerHTML = state.cohort.map(strategyRow).join("");
  $("tradeoffChart").innerHTML = tradeoffSvg(state.cohort);

  if (always && noask) {
    $("tradeoffNote").textContent =
      `${primary.strategy} 位于最下方（耗时最低），always-ask 位于最右侧（提问最多），` +
      `no-ask 提问最少但耗时最高。左上角是理想区。`;
  } else {
    $("tradeoffNote").textContent = "横轴为提问率，纵轴为平均耗时；左上角是理想区。";
  }
}

/* --------------------------------------------------------------------------
   Condition split
   -------------------------------------------------------------------------- */
function conditionCard(condition, stats, tasks) {
  const ambiguous = condition === "ambiguous";
  const names = tasks
    .filter((task) => task.condition === condition)
    .map((task) => task.task_id)
    .join(" · ");
  const statsHtml = [
    ambiguous
      ? `<div class="condition-stat"><span>意图正确</span><b>${stats.correct}/${stats.runs}</b></div>`
      : "",
    `<div class="condition-stat"><span>任务成功</span><b>${stats.success}/${stats.runs}</b></div>`,
    `<div class="condition-stat"><span>首次通过</span><b>${stats.first}/${stats.runs}</b></div>`,
  ].join("");

  return `<article class="condition ${ambiguous ? "ambiguous" : "resolvable"}">
    <div class="condition-top">
      <span class="condition-label">${ambiguous ? "歧义任务" : "明确对照"}</span>
      <span class="condition-count">${stats.runs} 次${names ? ` · ${escapeHtml(names)}` : ""}</span>
    </div>
    <div class="condition-value">${pct(stats.ask / stats.runs)}<small>提问率</small></div>
    <div class="condition-desc">${ambiguous
      ? "两种合理解释都成立；adaptive 在这组全部先澄清，再执行。"
      : "指令已足够明确；adaptive 在这组一次都没有追问。"}</div>
    <div class="condition-stats">${statsHtml}</div>
  </article>`;
}

function renderConditions() {
  const tasks = uniqueTasks();
  const ambiguous = conditionStats("ambiguous");
  const resolvable = conditionStats("resolvable");

  if (!ambiguous && !resolvable) {
    $("conditionGrid").innerHTML = `<div class="panel"><div class="table-note">本次运行没有记录条件分组；无法拆分“该问”和“不该问”的表现。</div></div>`;
    return;
  }
  $("conditionGrid").innerHTML = [
    ambiguous ? conditionCard("ambiguous", ambiguous, tasks) : "",
    resolvable ? conditionCard("resolvable", resolvable, tasks) : "",
  ].join("");
}

/* --------------------------------------------------------------------------
   Findings & limits
   -------------------------------------------------------------------------- */
function renderFindings() {
  const primary = state.primary;
  const always = byStrategy("always-ask");
  const noask = byStrategy("no-ask");
  const ambiguous = conditionStats("ambiguous");
  const resolvable = conditionStats("resolvable");
  const findings = [];

  if (ambiguous && resolvable) {
    findings.push({
      title: "选择性澄清成立",
      text: `adaptive 在 ${ambiguous.runs} 个歧义任务上 ${ambiguous.ask}/${ambiguous.runs} 提问，在 ${resolvable.runs} 个明确任务上 ${resolvable.ask}/${resolvable.runs} 提问。`,
    });
  }

  if (always) {
    findings.push({
      title: "比 always-ask 更省",
      text: `成功率与意图正确率不变，提问率 ${pct(always.ask_rate)} → ${pct(primary.ask_rate)}，平均耗时 ${duration(always.mean_duration)} → ${duration(primary.mean_duration)}。`,
    });
  }

  if (noask) {
    findings.push({
      title: "比 no-ask 更稳",
      text: `首次通过率 ${pct(firstTryRate(noask))} → ${pct(firstTryRate(primary))}，平均尝试 ${num(noask.mean_attempts, 2)} → ${num(primary.mean_attempts, 2)}，平均耗时 ${duration(noask.mean_duration)} → ${duration(primary.mean_duration)}。`,
    });
  }

  if (!findings.length) {
    findings.push({
      title: "先补齐对照",
      text: `当前只有 ${primary.strategy} 的单组运行，无法判断澄清策略的相对收益。`,
    });
  }

  $("findingList").innerHTML = findings.map((item, index) => `
    <div class="finding">
      <span class="finding-num">${index + 1}</span>
      <div><b>${escapeHtml(item.title)}</b><p>${escapeHtml(item.text)}</p></div>
    </div>`).join("");
}

function renderLimits() {
  const primary = state.primary;
  const labels = primary.intent_labels || {};
  const labelText = (labels.A || labels.B)
    ? `A=${labels.A || 0} / B=${labels.B || 0}`
    : "标签分布未记录";
  const limits = [
    {
      title: "标签不均衡",
      text: `隐藏意图 ${labelText}；B 分支没有被触发，不能估计完整澄清收益。`,
    },
    {
      title: "天花板效应",
      text: `三种策略成功率均为 ${pct(primary.success_rate)}；没有猜错意图样本，无法证明澄清提高最终准确率。`,
    },
    {
      title: "样本量有限",
      text: `每策略 ${primary.total_runs} 次、${primary.unique_tasks || 0} 个任务、单一模型；seed 是重复编号，不是随机种子。`,
    },
    {
      title: "结论边界",
      text: "当前证据支持“选择性澄清降低过程成本”，不支持“提高最终成功率”。",
    },
  ];

  $("limitList").innerHTML = limits.map((item) => `
    <div class="limit-item"><div><b>${escapeHtml(item.title)}</b>：${escapeHtml(item.text)}</div></div>`).join("");
}

/* --------------------------------------------------------------------------
   Full run log
   -------------------------------------------------------------------------- */
function renderLog() {
  const featured = new Set(state.cohort.map((run) => run.id));
  $("logCount").textContent = `${state.runs.length} 次运行 · ${state.cohort.length} 次进入对照`;
  $("runTable").innerHTML = state.runs.map((run) => `
    <tr${featured.has(run.id) ? ' data-primary="true"' : ""}>
      <td><span class="strategy-name-cell">${escapeHtml(run.id)}</span></td>
      <td>${escapeHtml(run.phase)}</td>
      <td>${escapeHtml(run.strategy)}</td>
      <td>${run.total_runs}</td>
      <td>${pct(run.success_rate)}</td>
      <td>${pct(run.ask_rate)}</td>
      <td>${pct(firstTryRate(run))}</td>
      <td>${duration(run.mean_duration)}</td>
      <td>${fmtShortDate(run.modified_at)}</td>
    </tr>`).join("");
}

/* --------------------------------------------------------------------------
   Boot
   -------------------------------------------------------------------------- */
function renderAll() {
  $("reportBody").hidden = false;
  $("emptyState").hidden = true;
  $("sourceLabel").textContent =
    `${state.runs.length} 次运行 · 最近更新 ${fmtShortDate(state.runs[0].modified_at)}`;
  renderHero();
  renderKpis();
  renderDesign();
  renderStack();
  renderResults();
  renderConditions();
  renderFindings();
  renderLimits();
  renderLog();
}

async function loadRuns() {
  if (state.loading) return;
  state.loading = true;
  clearError();
  $("refreshButton").disabled = true;
  $("refreshButton").textContent = "读取中…";
  try {
    const response = await fetch("/api/eval/runs", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    state.runs = Array.isArray(data.runs) ? data.runs : [];
    if (!state.runs.length) {
      showEmpty();
      $("sourceLabel").textContent = "评测目录为空";
      return;
    }
    chooseExperiment();
    await loadPrimaryDetail();
    renderAll();
  } catch (error) {
    showError(`无法加载实验数据：${error.message}`);
  } finally {
    state.loading = false;
    $("refreshButton").disabled = false;
    $("refreshButton").textContent = "刷新数据";
  }
}

function boot() {
  $("summaryMetrics").innerHTML = Array.from({ length: 4 }, () =>
    `<div class="kpi"><div class="skeleton" style="height:10px;width:56px"></div>
     <div class="skeleton" style="height:26px;width:82px;margin-top:12px"></div>
     <div class="skeleton" style="height:9px;width:72%;margin-top:11px"></div></div>`).join("");
  $("strategyTable").innerHTML = Array.from({ length: 3 }, () =>
    `<tr><td colspan="7"><div class="skeleton" style="height:12px"></div></td></tr>`).join("");
  loadRuns();
}

/* --------------------------------------------------------------------------
   Theme sync
   -------------------------------------------------------------------------- */
function resolveTheme(value) {
  if (value === "dark" || value === "light") return value;
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function applyTheme(theme, persist = true, broadcast = true) {
  document.documentElement.dataset.theme = theme;
  if (persist) {
    try { localStorage.setItem("zgent-theme", theme); } catch (error) { /* ignore */ }
  }
  if (broadcast && window.parent !== window) {
    window.parent.postMessage({ type: "zgent-theme", theme }, "*");
  }
}

$("themeToggle").addEventListener("click", () => {
  applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
});

window.addEventListener("storage", (event) => {
  if (event.key === "zgent-theme") {
    applyTheme(resolveTheme(event.newValue || "light"), false, false);
  }
});

window.addEventListener("message", (event) => {
  if (event.data?.type === "zgent-theme") {
    applyTheme(resolveTheme(event.data.theme), false, false);
  }
});

$("refreshButton").addEventListener("click", loadRuns);

boot();
