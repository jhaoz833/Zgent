/* Zgent · 左栏：项目、任务历史、会话操作、命令面板与快捷键 */

/* ------------------------------------------------------------------ 项目 */
function renderProjects() {
  const box = $("projectList");
  if (!box) return;
  if (!state.projects.length) {
    box.innerHTML = `<div class="rail-empty">还没有项目，点右上角 + 添加一个目录。</div>`;
    return;
  }
  box.innerHTML = state.projects.map((project) => `
    <div class="project${project.active ? " active" : ""}${project.missing ? " missing" : ""}" data-id="${escapeHtml(project.id)}">
      <button class="project-open" type="button" title="${escapeHtml(project.path)}">
        <span class="project-icon" aria-hidden="true">▤</span>
        <span class="project-meta">
          <span class="project-name">${escapeHtml(project.name)}</span>
          <span class="project-path">${escapeHtml(project.path)}</span>
        </span>
      </button>
      <button class="project-remove" type="button" data-act="rename" title="重命名" aria-label="重命名">
        <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M11.2 2.8 13.2 4.8 5.6 12.4 2.8 13.2 3.6 10.4z"></path></svg>
      </button>
      <button class="project-remove" type="button" data-act="relocate" title="重新定位" aria-label="重新定位">
        <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.5 8h9M8.5 4l4 4-4 4"></path></svg>
      </button>
      <button class="project-remove" type="button" data-act="purge" title="清理运行时数据" aria-label="清理运行时数据">
        <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 4.5h9M6 4.5V3.2h4v1.3M4.8 4.5l.6 8.2h5.2l.6-8.2"></path></svg>
      </button>
      <button class="project-remove" type="button" data-act="remove" title="从列表移除" aria-label="移除项目">
        <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"></path></svg>
      </button>
    </div>`).join("");
}

async function activateProject(id) {
  if (!id || id === state.project) return;
  if (state.busy) { toast("请先停止当前生成，再切换项目", "bad"); return; }
  try {
    const { response, data } = await apiPost("/api/projects/activate", { id });
    if (!response.ok) throw new Error(data.error || "切换失败");
    state.projects = data.projects || state.projects;
    state.project = (data.project && data.project.id) || id;
    try { localStorage.setItem(PROJECT_KEY, state.project); } catch (error) { /* ignore */ }
    await loadProject();
  } catch (error) {
    toast("切换项目失败：" + error.message, "bad");
  }
}

async function loadProject() {
  const params = {};
  let remembered = "";
  try { remembered = localStorage.getItem(sessionKey(state.project)) || ""; } catch (error) { /* ignore */ }
  if (remembered) params.session = remembered;
  const data = await apiGet("/api/bootstrap", params);
  // 清理掉最后一个项目后，服务端会回退到启动目录；这里同步当前项目 id。
  if (!state.project && data.project && data.project.id) {
    state.project = data.project.id;
    try { localStorage.setItem(PROJECT_KEY, state.project); } catch (error) { /* ignore */ }
  }
  applyBootstrap(data);
}

async function addProject() {
  const mode = state.projectAddMode === "attach" ? "attach" : "create";
  let payload;
  if (mode === "create") {
    const parent = $("projectParent").value.trim();
    const name = $("projectName").value.trim();
    if (!parent || !name) { toast("请填写父目录与项目名称", "bad"); return; }
    payload = { mode: "create", parent, name };
  } else {
    const path = $("projectPath").value.trim();
    if (!path) { toast("请填写项目目录", "bad"); return; }
    payload = { mode: "attach", path };
  }
  try {
    const { response, data } = await apiPost("/api/projects", payload);
    if (!response.ok) throw new Error(data.error || "添加项目失败");
    state.projects = data.projects || state.projects;
    renderProjects();
    $("projectAddPanel").hidden = true;
    $("projectParent").value = "";
    $("projectName").value = "";
    $("projectPath").value = "";
    const id = (data.project && data.project.id) || "";
    if (id && id !== state.project) await activateProject(id);
    else toast("项目已添加", "good");
  } catch (error) {
    toast("添加项目失败：" + error.message, "bad");
  }
}

async function removeProject(id) {
  try {
    const response = await fetch(`/api/projects/${encodeURIComponent(id)}`, { method: "DELETE" });
    const data = await response.json();
    if (!response.ok) { toast(data.error || "移除失败", "bad"); return; }
    state.projects = data.projects || [];
    if (state.project === id) {
      state.project = data.active || (state.projects[0] && state.projects[0].id) || "";
      try { localStorage.setItem(PROJECT_KEY, state.project); } catch (error) { /* ignore */ }
      await loadProject();
    } else {
      renderProjects();
    }
    toast("已从列表移除（项目文件未动）", "good");
  } catch (error) {
    toast("移除失败：" + error.message, "bad");
  }
}

async function renameProject(id, name) {
  try {
    const response = await fetch(`/api/projects/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "重命名失败");
    state.projects = data.projects || state.projects;
    renderProjects();
    if (id === state.project) {
      const chip = $("projectChip");
      if (chip && data.project) {
        chip.textContent = data.project.name || "";
        chip.title = data.project.path || "";
      }
    }
    toast("项目已重命名", "good");
  } catch (error) {
    toast("重命名失败：" + error.message, "bad");
    renderProjects();
  }
}

async function relocateProject(id) {
  if (state.busy) { toast("请先停止当前生成，再重新定位项目", "bad"); return; }
  const current = (state.projects || []).find((project) => project.id === id);
  const next = window.prompt("新的项目目录", current ? current.path : "");
  if (!next || !next.trim()) return;
  try {
    const response = await fetch(`/api/projects/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: next.trim() }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "重新定位失败");
    state.projects = data.projects || state.projects;
    renderProjects();
    if (id === state.project) {
      // relocate 会重算项目 id：前端跟着换成新 id，否则下次刷新就找不到项目。
      const newId = (data.project && data.project.id) || id;
      state.project = newId;
      try { localStorage.setItem(PROJECT_KEY, newId); } catch (error) { /* ignore */ }
      await loadProject();
    }
    toast("项目已重新定位", "good");
  } catch (error) {
    toast("重新定位失败：" + error.message, "bad");
  }
}

async function purgeProject(id) {
  if (state.busy) { toast("请先停止当前生成，再清理运行时数据", "bad"); return; }
  if (!window.confirm("只删除该项目的 .zgent 运行时数据，项目源码不会动。继续？")) return;
  try {
    const response = await fetch(`/api/projects/${encodeURIComponent(id)}?purge=1`, { method: "DELETE" });
    const data = await response.json();
    if (!response.ok) { toast(data.error || "清理失败", "bad"); return; }
    state.projects = data.projects || [];
    renderProjects();
    if (id === state.project) {
      const next = data.active || (state.projects[0] && state.projects[0].id) || "";
      state.project = next;
      try { localStorage.setItem(PROJECT_KEY, next); } catch (error) { /* ignore */ }
      await loadProject();
    }
    toast("运行时数据已清理（项目源码未动）", "good");
  } catch (error) {
    toast("清理失败：" + error.message, "bad");
  }
}

function startProjectRename(row, id) {
  const nameNode = row.querySelector(".project-name");
  if (!nameNode) return;
  const original = nameNode.textContent;
  const input = document.createElement("input");
  input.className = "project-input project-rename";
  input.value = original;
  nameNode.replaceWith(input);
  input.focus();
  input.select();
  let done = false;
  const finish = async (save) => {
    if (done) return;
    done = true;
    const value = input.value.trim();
    if (save && value && value !== original) await renameProject(id, value);
    else renderProjects();
  };
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); finish(true); }
    if (event.key === "Escape") { event.preventDefault(); finish(false); }
  });
  input.addEventListener("blur", () => finish(true));
}

/* -------------------------------------------------------------- 历史任务 */
function formatHistoryTime(seconds) {
  const date = new Date(Number(seconds || 0) * 1000);
  if (Number.isNaN(date.getTime())) return "";
  const now = new Date();
  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");
  return date.toDateString() === now.toDateString()
    ? `${hh}:${mm}`
    : `${date.getMonth() + 1}-${date.getDate()} ${hh}:${mm}`;
}

function renderHistory() {
  const box = $("historyList");
  if (!box) return;
  const query = $("historySearch").value.trim().toLowerCase();
  const items = state.history.filter((item) =>
    !query || `${item.title} ${item.preview}`.toLowerCase().includes(query));
  if (!items.length) {
    box.innerHTML = `<div class="rail-empty">${query
      ? "没有匹配的任务"
      : "还没有任务。发一条消息后会自动保存。"}</div>`;
    return;
  }
  box.innerHTML = items.slice(0, 60).map((item) => {
    const tip = escapeHtml(item.preview || item.title);
    return `<div class="history-item" data-id="${escapeHtml(item.id)}" data-active="${item.id === state.session}">
      <button class="history-open" type="button" title="${tip}">
        <span class="history-title">${escapeHtml(item.title)}</span>
        <span class="history-meta">${item.message_count} 条 · ${formatHistoryTime(item.updated_at)}</span>
      </button>
      <div class="history-ops">
        <button type="button" data-act="rename" title="重命名" aria-label="重命名"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M11.2 2.8 13.2 4.8 5.6 12.4 2.8 13.2 3.6 10.4z"></path></svg></button>
        <button type="button" data-act="delete" title="删除" aria-label="删除"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"></path></svg></button>
      </div>
    </div>`;
  }).join("");
}

async function loadHistory() {
  try {
    const data = await apiGet("/api/sessions");
    state.history = Array.isArray(data.sessions) ? data.sessions : [];
    renderHistory();
  } catch (error) {
    const box = $("historyList");
    if (box) box.innerHTML = `<div class="rail-empty">任务列表读取失败</div>`;
  }
}

function rememberSession(id) {
  state.session = id;
  try { localStorage.setItem(sessionKey(state.project), id); } catch (error) { /* ignore */ }
  renderHistory();
}

function setRailMode(mode) {
  const app = document.querySelector(".app");
  if (app) app.dataset.rail = mode;
  const backdrop = $("historyBackdrop");
  if (backdrop) backdrop.dataset.open = mode === "drawer" ? "true" : "false";
}

function closeHistoryDrawer() {
  const app = document.querySelector(".app");
  if (app && app.dataset.rail === "drawer") setRailMode("expanded");
}

function setRailCollapsed(collapsed) {
  state.railCollapsed = collapsed;
  const app = document.querySelector(".app");
  if (app) app.dataset.rail = collapsed ? "collapsed" : "expanded";
  try { localStorage.setItem("zgent.rail", collapsed ? "collapsed" : "expanded"); } catch (error) { /* ignore */ }
}

async function openSession(id) {
  if (state.busy) { toast("请先停止当前生成", "bad"); return; }
  if (id === state.session) { closeHistoryDrawer(); return; }
  try {
    const response = await fetch(apiUrl(`/api/sessions/${encodeURIComponent(id)}`));
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "读取失败");
    rememberSession(id);
    renderMessages(data.messages);
    resetRunPanels();
    setTodos(data.todos || null);
    setStageTitle(sessionTitleFrom(data.messages));
    closeHistoryDrawer();
  } catch (error) {
    toast("打开任务失败：" + error.message, "bad");
  }
}

function sessionTitleFrom(messages) {
  const first = (messages || []).find((item) => item.role === "user");
  if (!first) return "新任务";
  const text = String(first.content || "").replace(/\s+/g, " ").trim();
  return text.slice(0, 40) || "新任务";
}

function startRename(node, id) {
  const titleNode = node.querySelector(".history-title");
  if (!titleNode) return;
  const original = titleNode.textContent;
  const input = document.createElement("input");
  input.className = "history-rename";
  input.value = original;
  titleNode.replaceWith(input);
  input.focus();
  input.select();
  let done = false;
  const finish = async (save) => {
    if (done) return;
    done = true;
    const value = input.value.trim();
    if (save && value && value !== original) {
      try {
        const { response } = await apiPost(`/api/sessions/${encodeURIComponent(id)}/title`, { title: value });
        if (!response.ok) throw new Error("保存失败");
        if (id === state.session) setStageTitle(value);
        await loadHistory();
      } catch (error) {
        toast(error.message, "bad");
        renderHistory();
      }
    } else {
      renderHistory();
    }
  };
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); finish(true); }
    if (event.key === "Escape") { event.preventDefault(); finish(false); }
  });
  input.addEventListener("blur", () => finish(true));
}

async function deleteSession(id) {
  if (state.busy) { toast("请先停止当前生成", "bad"); return; }
  if (!window.confirm("删除这条任务？此操作不可撤销。")) return;
  try {
    const { response, data } = await apiPost(`/api/sessions/${encodeURIComponent(id)}/delete`);
    if (!response.ok) throw new Error(data.error || "删除失败");
    if (id === state.session) {
      const fresh = await apiPost("/api/session");
      rememberSession(fresh.data.session);
      clearThread();
      resetRunPanels();
      setTodos(null);
      setStageTitle("新任务");
    }
    await loadHistory();
    toast("已删除任务", "good");
  } catch (error) {
    toast(error.message, "bad");
  }
}

async function newTask() {
  if (state.busy) { toast("请先停止当前生成", "bad"); return; }
  try {
    const { response, data } = await apiPost("/api/session");
    if (!response.ok) throw new Error(data.error || "新建失败");
    rememberSession(data.session);
    clearThread();
    resetRunPanels();
    setTodos(null);
    setStageTitle("新任务");
    $("input").focus();
    loadHistory();
  } catch (error) {
    toast("新建任务失败：" + error.message, "bad");
  }
}

function exportSession() {
  if (!state.session) { toast("还没有可导出的任务", "bad"); return; }
  const link = document.createElement("a");
  link.href = apiUrl(`/api/sessions/${encodeURIComponent(state.session)}/export`);
  link.download = "";
  document.body.appendChild(link);
  link.click();
  link.remove();
}

/* ------------------------------------------------- 截断、分叉、重新生成 */
async function truncateSession(keep) {
  const { response, data } = await apiPost(
    `/api/sessions/${encodeURIComponent(state.session)}/truncate`, { keep });
  if (!response.ok) throw new Error(data.error || "截断失败");
  renderMessages(data.messages);
  return data;
}

async function forkFrom(record) {
  if (state.busy) { toast("请先停止当前生成", "bad"); return; }
  const start = Number(record.index);
  const end = Number(record.end);
  const keep = (Number.isFinite(end) ? end : start) + 1;
  if (!Number.isFinite(start)) { toast("这条消息还没落盘，稍后再试", "bad"); return; }
  try {
    const { response, data } = await apiPost(
      `/api/sessions/${encodeURIComponent(state.session)}/fork`, { keep });
    if (!response.ok) throw new Error(data.error || "分支失败");
    rememberSession(data.session);
    renderMessages(data.messages);
    resetRunPanels();
    setTodos(null);
    setStageTitle(sessionTitleFrom(data.messages));
    loadHistory();
    toast("已在新任务里分支，原任务保持不动", "good");
  } catch (error) {
    toast("分支失败：" + error.message, "bad");
  }
}

async function regenerate(record) {
  if (state.busy) { toast("请先停止当前生成", "bad"); return; }
  const index = Number(record.index);
  if (!Number.isFinite(index)) { toast("这条回复还没落盘，稍后再试", "bad"); return; }
  const source = lastUserMessageBefore(index);
  if (!source) { toast("找不到对应的提问，无法重新生成", "bad"); return; }
  const text = source.content;
  try {
    // 连提问一起截掉，再重发一次：否则会话里会出现两条连续的用户消息。
    await truncateSession(Number(source.index));
    send(text);
  } catch (error) {
    toast("重新生成失败：" + error.message, "bad");
  }
}

function startEdit(record) {
  if (state.busy) { toast("请先停止当前生成", "bad"); return; }
  const index = Number(record.index);
  if (!Number.isFinite(index)) { toast("这条消息还没落盘，稍后再试", "bad"); return; }
  const body = record.wrap.querySelector(".body");
  if (!body || record.wrap.dataset.editing === "true") return;
  record.wrap.dataset.editing = "true";

  const editor = document.createElement("div");
  editor.className = "msg-editor";
  const area = document.createElement("textarea");
  area.value = record.content;
  area.rows = Math.min(12, Math.max(2, record.content.split("\n").length));
  const row = document.createElement("div");
  row.className = "msg-editor-row";
  const save = document.createElement("button");
  save.type = "button";
  save.className = "btn primary";
  save.textContent = "保存并重发";
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = "btn ghost";
  cancel.textContent = "取消";
  row.append(save, cancel);
  editor.append(area, row);

  body.hidden = true;
  record.wrap.insertBefore(editor, body);
  area.focus();
  area.setSelectionRange(area.value.length, area.value.length);

  const close = () => {
    editor.remove();
    body.hidden = false;
    delete record.wrap.dataset.editing;
  };
  cancel.addEventListener("click", close);
  save.addEventListener("click", async () => {
    const text = area.value.trim();
    if (!text) { toast("内容不能为空", "bad"); return; }
    close();
    try {
      await truncateSession(index);
      send(text);
    } catch (error) {
      toast("重发失败：" + error.message, "bad");
    }
  });
}

/* 把后端最新的消息位置对齐到本地记录：重新生成与分支都按这个位置算。
   一轮里可能有多条助手消息，按「用户 / 助手组」对齐，不按单条消息对齐。 */
async function syncMessageIndexes() {
  if (!state.session) return;
  try {
    const response = await fetch(apiUrl(`/api/sessions/${encodeURIComponent(state.session)}`));
    const data = await response.json();
    const list = Array.isArray(data.messages) ? data.messages : [];
    const groups = groupMessages(list);
    if (groups.length !== state.messages.length) return;
    if (!groups.every((group, position) => group.role === state.messages[position].role)) return;
    state.messages.forEach((record, position) => {
      record.index = groups[position].index;
      record.end = groups[position].end;
      record.wrap.dataset.index = String(record.index);
      record.wrap.dataset.end = String(record.end);
      const actions = record.wrap.querySelector(".msg-actions");
      if (actions) {
        actions.innerHTML = "";
        actions.dataset.ready = "false";
        fillMessageActions(actions, record);
      }
    });
  } catch (error) { /* 位置对不上时保留现有按钮，不影响使用 */ }
}

/* -------------------------------------------------------------- 命令面板 */
const COMMANDS = [
  { id: "new", title: "新建任务", hint: "Alt N", run: () => newTask() },
  { id: "plan", title: "切到计划模式", hint: "只调研、不动手", run: () => setRunMode("plan") },
  { id: "act", title: "切到执行模式", hint: "可以写文件、跑命令", run: () => setRunMode("act") },
  { id: "bench", title: "展开 / 收起工作台", hint: "Ctrl B", run: () => setBenchOpen(!state.benchOpen) },
  { id: "web", title: "联网搜索开关", hint: () => (state.web ? "当前：开" : "当前：关"), run: () => setWeb(!state.web) },
  { id: "export", title: "导出当前任务为 Markdown", hint: "", run: () => exportSession() },
  { id: "theme", title: "切换深色 / 浅色", hint: "", run: () => applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark") },
  { id: "settings", title: "打开设置", hint: "模型与运行参数", run: () => { window.location.href = settingsUrl(); } },
];

let paletteItems = [];
let paletteCursor = 0;

function openPalette() {
  const palette = $("palette");
  if (!palette) return;
  palette.hidden = false;
  const input = $("paletteInput");
  input.value = "";
  paletteCursor = 0;
  renderPalette();
  input.focus();
}

function closePalette() {
  const palette = $("palette");
  if (palette) palette.hidden = true;
}

function paletteIsOpen() {
  const palette = $("palette");
  return Boolean(palette) && !palette.hidden;
}

function renderPalette() {
  const query = $("paletteInput").value.trim().toLowerCase();
  const commands = COMMANDS
    .map((command) => ({
      kind: "command",
      title: command.title,
      hint: typeof command.hint === "function" ? command.hint() : command.hint,
      run: command.run,
    }))
    .filter((item) => !query || `${item.title} ${item.hint}`.toLowerCase().includes(query));

  const sessions = state.history
    .filter((item) => !query || `${item.title} ${item.preview}`.toLowerCase().includes(query))
    .slice(0, 12)
    .map((item) => ({
      kind: "session",
      title: item.title,
      hint: `${item.message_count} 条 · ${formatHistoryTime(item.updated_at)}`,
      run: () => openSession(item.id),
    }));

  paletteItems = [...commands, ...sessions];
  if (paletteCursor >= paletteItems.length) paletteCursor = 0;

  const list = $("paletteList");
  if (!paletteItems.length) {
    list.innerHTML = `<div class="palette-empty">没有匹配的命令或任务</div>`;
    return;
  }
  list.innerHTML = paletteItems.map((item, position) => `
    <button type="button" class="palette-item${position === paletteCursor ? " on" : ""}" data-pos="${position}">
      <span class="palette-kind">${item.kind === "command" ? "命令" : "任务"}</span>
      <span class="palette-title">${escapeHtml(item.title)}</span>
      <span class="palette-hint">${escapeHtml(item.hint || "")}</span>
    </button>`).join("");
}

function runPaletteItem(position) {
  const item = paletteItems[position];
  closePalette();
  if (item) item.run();
}

/* ---------------------------------------------------------- 快捷键速查 */
function openShortcuts() {
  const modal = $("shortcuts");
  if (modal) modal.hidden = false;
}

function closeShortcuts() {
  const modal = $("shortcuts");
  if (modal) modal.hidden = true;
}
