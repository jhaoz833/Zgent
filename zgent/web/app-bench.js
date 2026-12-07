/* Zgent · 工作台：计划、工具、文件、验收、轨迹 */

function selectTab(tab) {
  state.tab = tab;
  document.querySelectorAll(".bench-tabs button").forEach((button) => {
    button.setAttribute("aria-selected", String(button.dataset.tab === tab));
  });
  document.querySelectorAll(".bench-pane").forEach((pane) => {
    pane.hidden = pane.dataset.pane !== tab;
  });
  if (tab === "files") loadFiles();
}

function setBenchOpen(open) {
  state.benchOpen = Boolean(open);
  const app = document.querySelector(".app");
  if (app) app.dataset.bench = state.benchOpen ? "open" : "closed";
  const toggle = $("benchToggle");
  if (toggle) toggle.setAttribute("aria-pressed", String(state.benchOpen));
  try { localStorage.setItem("zgent.bench", state.benchOpen ? "open" : "closed"); } catch { /* ignore */ }
  if (state.benchOpen && state.tab === "files") loadFiles();
}

/* ------------------------------------------------------------------ 计划 */
function setTodos(todos) {
  state.todos = todos && Array.isArray(todos.items) && todos.items.length ? todos : null;
  renderTodos();
}

function renderTodos() {
  const list = $("todoList");
  const empty = $("planEmpty");
  const meter = $("planMeter");
  if (!list) return;
  const todos = state.todos;
  if (!todos) {
    list.innerHTML = "";
    list.hidden = true;
    empty.hidden = false;
    meter.hidden = true;
    $("planMeta").textContent = "—";
    syncDock();
    syncBenchMeta();
    return;
  }
  list.hidden = false;
  empty.hidden = true;
  meter.hidden = false;
  meter.firstElementChild.style.width = `${todos.total ? Math.round((todos.completed / todos.total) * 100) : 0}%`;
  $("planMeta").textContent = `${todos.completed}/${todos.total} 已完成`;
  list.innerHTML = todos.items.map((item) => `
    <li class="todo ${escapeHtml(item.status)}">
      <span class="todo-mark" aria-hidden="true"></span>
      <span class="todo-text">${escapeHtml(item.content)}</span>
    </li>`).join("");
  syncDock();
  syncBenchMeta();
}

function syncBenchMeta() {
  const meta = $("benchNavMeta");
  if (!meta) return;
  const todos = state.todos;
  if (todos) {
    meta.hidden = false;
    meta.textContent = `${todos.completed}/${todos.total}`;
    return;
  }
  if (state.calls.length) {
    meta.hidden = false;
    meta.textContent = `${state.calls.length} 次`;
    return;
  }
  meta.hidden = true;
}

/* ------------------------------------------------------------------ 工具 */
function logCall(id, name, args) {
  state.calls.unshift({ id, name, args, state: "running", at: new Date() });
  renderCalls();
}

function finishCall(id, output) {
  const entry = state.calls.find((item) => item.id === id);
  if (!entry) return;
  entry.state = /^错误/.test(String(output || "")) ? "error" : "done";
  renderCalls();
}

function renderCalls() {
  const meta = $("toolMeta");
  if (meta) meta.textContent = `${state.calls.length} 次`;
  const box = $("callLog");
  if (!box) return;
  box.innerHTML = state.calls.slice(0, 40).map((call) => `
    <div class="call ${call.state}">
      <span class="call-dot"></span>
      <span class="call-name">${escapeHtml(call.name)}</span>
      <span class="call-args">${escapeHtml(String(call.args || "").slice(0, 120))}</span>
    </div>`).join("") || `<div class="pane-empty">本轮还没有工具调用。</div>`;
  syncBenchMeta();
}

function renderCatalog() {
  const meta = $("catalogMeta");
  if (meta) meta.textContent = `${state.catalog.length} 个`;
  const box = $("catalog");
  if (!box) return;
  box.innerHTML = state.catalog.map((tool) => `
    <div class="cat">
      <div class="cat-head">
        <span class="cat-name">${escapeHtml(tool.name)}</span>
        ${tool.requires_approval ? `<span class="cat-tag warn">需批准</span>` : ""}
        ${tool.side_effect && !tool.requires_approval ? `<span class="cat-tag">写工作区</span>` : ""}
      </div>
      <div class="cat-desc">${escapeHtml(tool.description)}</div>
    </div>`).join("");
}

/* ------------------------------------------------------------------ 验收 */
function pushChecks(data) {
  state.checks.unshift({
    passed: Boolean(data.passed),
    stage: data.stage || "final",
    items: data.checks || [],
    at: new Date(),
  });
  renderChecks();
}

function renderChecks() {
  const empty = $("checksEmpty");
  const list = $("checkList");
  if (!list) return;
  if (!state.checks.length) {
    list.innerHTML = "";
    empty.hidden = false;
    $("checksMeta").textContent = "—";
    return;
  }
  empty.hidden = true;
  const latest = state.checks[0];
  $("checksMeta").textContent = latest.passed ? "最近一次通过" : "最近一次未通过";
  list.innerHTML = state.checks.slice(0, 8).map((round) => `
    <div class="check-round ${round.passed ? "ok" : "bad"}">
      <div class="check-round-head">
        <span>${round.passed ? "通过" : "未通过"}</span>
        <span class="check-time">${round.at.toLocaleTimeString()}</span>
      </div>
      ${round.items.map((item) => `
        <div class="check-item">
          <span class="check-mark">${item.passed ? "✓" : "✕"}</span>
          <span class="check-name">${escapeHtml(item.name)}</span>
          <span class="check-detail">${escapeHtml(item.detail || "")}</span>
        </div>`).join("")}
    </div>`).join("");
}

function resetRunPanels() {
  state.calls = [];
  state.checks = [];
  renderCalls();
  renderChecks();
}

/* ------------------------------------------------------------------ 轨迹 */
function renderTrail() {
  const list = $("trailList");
  const empty = $("trailEmpty");
  const meta = $("trailMeta");
  if (!list) return;
  if (meta) meta.textContent = `${state.trail.length} 条`;
  if (!state.trail.length) {
    list.innerHTML = "";
    if (empty) empty.hidden = false;
    return;
  }
  if (empty) empty.hidden = true;
  list.innerHTML = state.trail.slice(-200).map((item) => `
    <div class="trail ${escapeHtml(item.kind)}">
      <span class="trail-dot"></span>
      <span class="trail-time">${item.at.toLocaleTimeString()}</span>
      <span class="trail-text">${escapeHtml(item.text)}</span>
      ${item.extra ? `<span class="trail-extra">${escapeHtml(String(item.extra).slice(0, 160))}</span>` : ""}
    </div>`).join("");
}

/* ------------------------------------------------------------------ 文件 */
async function loadFiles() {
  try {
    const data = await apiGet("/api/files");
    state.files = Array.isArray(data.entries) ? data.entries : [];
    state.agentRoot = data.root || "";
    renderFiles();
  } catch (error) {
    const box = $("fileTree");
    if (box) box.innerHTML = `<div class="pane-empty">读取工作区失败：${escapeHtml(error.message)}</div>`;
  }
}

function renderFiles() {
  const root = $("fileRoot");
  if (root) root.textContent = state.agentRoot || "—";
  const box = $("fileTree");
  if (!box) return;
  if (!state.files.length) {
    box.innerHTML = `<div class="pane-empty">工作区还是空的。让 Zgent 写文件或跑命令后，这里会列出产出。</div>`;
    return;
  }
  box.innerHTML = state.files.map((entry) => {
    const depth = entry.path.split("/").length - 1;
    const name = entry.path.split("/").pop();
    return `<button type="button" class="file ${entry.type}" data-path="${escapeHtml(entry.path)}"
      style="padding-left:${10 + depth * 12}px" ${entry.type === "dir" ? "disabled" : ""}>
      <span class="file-icon">${entry.type === "dir" ? "▸" : "·"}</span>
      <span class="file-name">${escapeHtml(name)}</span>
      ${entry.type === "file" ? `<span class="file-size">${formatBytes(entry.size)}</span>` : ""}
    </button>`;
  }).join("");
}

async function previewFile(path) {
  try {
    const response = await fetch(apiUrl("/api/file", { path }));
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "读取失败");
    $("previewName").textContent = data.path + (data.truncated ? "（已截断）" : "");
    $("previewBody").textContent = data.content;
    $("filePreview").hidden = false;
  } catch (error) {
    toast("预览失败：" + error.message, "bad");
  }
}
