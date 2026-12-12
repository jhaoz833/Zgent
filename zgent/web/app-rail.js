/* Zgent · 左栏：工作区、任务历史、会话操作、命令面板与快捷键 */

/* ------------------------------------------------------------------ 工作区 */
function renderWorkspacePicker() {
  const active = (state.projects || []).find((project) => project.active || project.id === state.project);
  const label = $("workspaceLabel");
  if (label) label.textContent = active ? active.name : "选择工作区";
  const trigger = $("workspaceTrigger");
  if (trigger) trigger.title = active ? active.path : "选择工作区";
  const menu = $("workspaceMenu");
  if (!menu) return;
  const rows = (state.projects || []).map((project) => `
    <button class="workspace-item${project.active ? " on" : ""}" type="button"
            data-ws="${escapeHtml(project.id)}" title="${escapeHtml(project.path)}">
      <span class="workspace-check">${project.active ? "✓" : ""}</span>
      <span class="workspace-item-main">
        <span class="workspace-item-name">${escapeHtml(project.name)}</span>
        <span class="workspace-item-path">${escapeHtml(project.path)}</span>
      </span>
    </button>`).join("");
  menu.innerHTML = rows + `
    <button class="workspace-add" type="button" data-ws-add="true">＋ 添加工作区…</button>`;
}

const expandedSessionGroups = new Set();

/* 工作区分组的收起状态：按 localStorage 持久化，刷新后保持上次收起的工作区。 */
const COLLAPSE_KEY = "zgent.collapsedGroups";
function loadCollapsedGroups() {
  try {
    const list = JSON.parse(localStorage.getItem(COLLAPSE_KEY) || "[]");
    return new Set(Array.isArray(list) ? list : []);
  } catch (error) { return new Set(); }
}
const collapsedGroups = loadCollapsedGroups();

function toggleGroupCollapse(id) {
  if (!id) return;
  if (collapsedGroups.has(id)) collapsedGroups.delete(id);
  else collapsedGroups.add(id);
  try { localStorage.setItem(COLLAPSE_KEY, JSON.stringify([...collapsedGroups])); } catch (error) { /* ignore */ }
  renderProjects();
}

function historyItemHtml(item, projectId) {
  const tip = escapeHtml(item.preview || item.title);
  const current = item.id === state.session && projectId === state.project;
  const running = Boolean(item.running) || state.runs.has(runKey(projectId, item.id));
  return `<div class="history-item" data-id="${escapeHtml(item.id)}" data-project="${escapeHtml(projectId)}" data-active="${current}" data-running="${running}">
    <button class="history-open" type="button" title="${tip}">
      <span class="history-title">${escapeHtml(item.title || "新会话")}${running ? '<span class="history-run" title="正在生成"></span>' : ""}</span>
      <span class="history-meta">${item.message_count} 条 · ${formatHistoryTime(item.updated_at)}</span>
    </button>
    <div class="history-ops">
      <button type="button" data-act="rename" title="重命名" aria-label="重命名"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M11.2 2.8 13.2 4.8 5.6 12.4 2.8 13.2 3.6 10.4z"></path></svg></button>
      <button type="button" data-act="delete" title="删除" aria-label="删除"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"></path></svg></button>
    </div>
  </div>`;
}

function renderProjects() {
  const box = $("projectList");
  if (!box) return;
  renderWorkspacePicker();
  if (!state.projects.length) {
    box.innerHTML = `<div class="rail-empty">还没有工作区，点右上角 + 选择一个文件夹。</div>`;
    return;
  }
  const query = ($("historySearch")?.value || "").trim().toLowerCase();
  box.innerHTML = state.projects.map((project) => {
    const group = (state.sessionGroups || []).find((row) => row.id === project.id) || { sessions: [] };
    const all = group.sessions || [];
    // 搜索时也允许直接命中工作区名，命中后展示该工作区的全部会话。
    const matched = !query || project.name.toLowerCase().includes(query)
      ? all
      : all.filter((item) => `${item.title} ${item.preview}`.toLowerCase().includes(query));
    const expanded = expandedSessionGroups.has(project.id) || Boolean(query);
    // 搜索时强制展开，保证命中的会话可见；收起状态只在无搜索词时生效。
    const collapsed = !query && collapsedGroups.has(project.id);
    const visible = expanded ? matched : matched.slice(0, 5);
    const hidden = matched.length - visible.length;
    const sessions = visible.map((item) => historyItemHtml(item, project.id)).join("");
    const empty = matched.length
      ? ""
      : `<div class="project-empty">${query ? "没有匹配的会话" : "暂无会话"}</div>`;
    const more = hidden > 0
      ? `<button class="project-more" type="button" data-act="more-sessions" data-id="${escapeHtml(project.id)}">显示更多 ${hidden} 个</button>`
      : "";
    const toggleLabel = collapsed ? "展开会话列表" : "收起会话列表";
    return `<div class="project-group" data-id="${escapeHtml(project.id)}">
      <div class="project${project.active ? " active" : ""}${project.missing ? " missing" : ""}" data-id="${escapeHtml(project.id)}">
        <button class="project-toggle${collapsed ? " collapsed" : ""}" type="button" data-act="toggle-group"
                title="${toggleLabel}" aria-label="${toggleLabel}" aria-expanded="${!collapsed}">
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 4l4 4-4 4"></path></svg>
        </button>
        <button class="project-open" type="button" title="${escapeHtml(project.path)}">
          <span class="project-icon" aria-hidden="true">▤</span>
          <span class="project-meta">
            <span class="project-name">${escapeHtml(project.name)}</span>
            <span class="project-path">${escapeHtml(project.path)}</span>
          </span>
        </button>
        <div class="project-actions">
          <button class="project-remove" type="button" data-act="new-session" title="在此工作区新建会话" aria-label="新建会话">
            <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 3.6v8.8M3.6 8h8.8"></path></svg>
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
          <button class="project-remove" type="button" data-act="remove" title="从列表移除" aria-label="移除工作区">
            <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"></path></svg>
          </button>
        </div>
      </div>
      ${collapsed ? "" : `<div class="project-sessions">${sessions}${empty}${more}</div>`}
    </div>`;
  }).join("");
  if (state.historyError) {
    box.insertAdjacentHTML("beforeend", `<div class="rail-empty">会话读取失败，点刷新重试。</div>`);
  }
}

async function activateProject(id) {
  if (!id || id === state.project) return;
  try {
    const { response, data } = await apiPost("/api/projects/activate", { id });
    if (!response.ok) throw new Error(data.error || "切换失败");
    state.projects = data.projects || state.projects;
    state.project = (data.project && data.project.id) || id;
    try { localStorage.setItem(PROJECT_KEY, state.project); } catch (error) { /* ignore */ }
    await loadProject();
  } catch (error) {
    toast("切换工作区失败：" + error.message, "bad");
  }
}

async function loadProject() {
  const params = {};
  let remembered = "";
  try { remembered = localStorage.getItem(sessionKey(state.project)) || ""; } catch (error) { /* ignore */ }
  if (remembered) params.session = remembered;
  const data = await apiGet("/api/bootstrap", params);
  state.project = (data.project && data.project.id) || "";
  try { localStorage.setItem(PROJECT_KEY, state.project); } catch (error) { /* ignore */ }
  applyBootstrap(data);
}

/* 添加工作区：应用内目录浏览器（不依赖系统对话框），系统选择器只作兜底。
   浏览器拿不到本地绝对路径，所以目录列表由本地服务 /api/fs/dirs 提供。 */
let wsPendingNew = false;
let wsCurrentPath = "";

async function addWorkspace(startNewTask = false) {
  wsPendingNew = Boolean(startNewTask);
  $("workspaceModal").hidden = false;
  setWsNote("");
  let remembered = "";
  try { remembered = localStorage.getItem("zgent-ws-path") || ""; } catch (error) { /* ignore */ }
  const active = (state.projects || []).find((project) => project.active) || {};
  const ok = remembered || active.path
    ? await loadWorkspaceDir(remembered || active.path)
    : false;
  if (!ok) await loadWorkspaceDir("");           // 记住的路径失效时回到盘符列表
  if (!wsCurrentPath) {
    const home = $("wsNative").dataset.home;
    if (home) await loadWorkspaceDir(home);      // 默认从主目录开始浏览
  }
  $("wsPath").focus();
  $("wsPath").select();
}

function closeWorkspaceDialog() {
  $("workspaceModal").hidden = true;
  wsPendingNew = false;
  setWsNote("");
}

function setWsNote(message) {
  const note = $("wsNote");
  note.textContent = message || "";
  note.hidden = !message;
}

function renderWsQuick(roots) {
  $("wsQuick").innerHTML = (roots || []).map((root) => `
    <button type="button" data-ws-root="${escapeHtml(root.path)}" title="${escapeHtml(root.path)}">${escapeHtml(root.name)}</button>`).join("");
}

function renderWsList(data) {
  const rows = [];
  if (data.parent) {
    rows.push(`<button class="ws-row" type="button" data-ws-dir="${escapeHtml(data.parent)}" title="${escapeHtml(data.parent)}">
      <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 12.6V3.4M3.8 7.6 8 3.4l4.2 4.2"></path></svg>
      <span class="ws-row-name">上一级</span>
    </button>`);
  }
  for (const entry of data.entries || []) {
    rows.push(`<button class="ws-row" type="button" data-ws-dir="${escapeHtml(entry.path)}" title="${escapeHtml(entry.path)}">
      <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.6 4.4h4l1.4 1.8h5.4v6.4H2.6z"></path></svg>
      <span class="ws-row-name">${escapeHtml(entry.name)}</span>
    </button>`);
  }
  if (!rows.length) rows.push(`<div class="ws-empty">这里没有子文件夹，可直接选择当前文件夹</div>`);
  if (data.truncated) rows.push(`<div class="ws-empty">文件夹太多，仅显示前 500 个</div>`);
  $("wsList").innerHTML = rows.join("");
}

async function loadWorkspaceDir(path) {
  setWsNote("");
  let data = {};
  try {
    const response = await fetch(apiUrl("/api/fs/dirs", path ? { path } : {}));
    data = await response.json();
    if (!response.ok) {
      setWsNote(data.error || "无法读取这个文件夹");
      return false;
    }
  } catch (error) {
    setWsNote("读取文件夹失败：" + error.message);
    return false;
  }
  wsCurrentPath = data.path || "";
  $("wsPath").value = wsCurrentPath;
  $("wsConfirm").disabled = !wsCurrentPath;
  $("wsUp").disabled = !data.parent;
  $("wsUp").dataset.target = data.parent || "";
  $("wsNative").dataset.home = data.home || "";
  renderWsQuick(data.roots);
  renderWsList(data);
  if (wsCurrentPath) {
    try { localStorage.setItem("zgent-ws-path", wsCurrentPath); } catch (error) { /* ignore */ }
  }
  return true;
}

async function confirmWorkspace() {
  if (!wsCurrentPath) return;
  const path = wsCurrentPath;
  const wantsNew = wsPendingNew;
  $("wsConfirm").disabled = true;
  try {
    const { response, data } = await apiPost("/api/projects", { mode: "attach", path });
    if (!response.ok) {
      setWsNote(data.error || "添加工作区失败");
      $("wsConfirm").disabled = false;
      return;
    }
    const project = data.project || {};
    closeWorkspaceDialog();
    state.projects = data.projects || state.projects;
    renderProjects();
    const id = project.id || "";
    if (!id) return;
    if (id === state.project) await loadProject();
    else await activateProject(id);
    if (wantsNew && state.project === id) await createNewSession();
    toast("已添加工作区：" + (project.name || path), "good");
  } catch (error) {
    setWsNote("添加工作区失败：" + error.message);
    $("wsConfirm").disabled = false;
  }
}

async function nativeWorkspacePick() {
  const button = $("wsNative");
  setWsNote("");
  button.disabled = true;
  try {
    const { response, data } = await apiPost("/api/dialog/directory");
    if (!response.ok) {
      setWsNote(data.error || "系统选择器不可用，请直接输入或点选文件夹");
      return;
    }
    if (!data.path) return;  // 用户取消
    if (await loadWorkspaceDir(data.path)) await confirmWorkspace();
  } catch (error) {
    setWsNote("系统选择器失败：" + error.message);
  } finally {
    button.disabled = false;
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
    toast("已从列表移除（文件夹未动）", "good");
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
    toast("工作区已重命名", "good");
  } catch (error) {
    toast("重命名失败：" + error.message, "bad");
    renderProjects();
  }
}

async function relocateProject(id) {
  if (projectRunning(id)) { toast("该工作区还有会话在生成，请先停止", "bad"); return; }
  const current = (state.projects || []).find((project) => project.id === id);
  const next = window.prompt("新的工作区文件夹", current ? current.path : "");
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
      // relocate 会重算工作区 id：前端跟着换成新 id，否则下次刷新就找不到工作区。
      const newId = (data.project && data.project.id) || id;
      state.project = newId;
      try { localStorage.setItem(PROJECT_KEY, newId); } catch (error) { /* ignore */ }
      await loadProject();
    }
    toast("工作区已重新定位", "good");
  } catch (error) {
    toast("重新定位失败：" + error.message, "bad");
  }
}

async function purgeProject(id) {
  if (projectRunning(id)) { toast("该工作区还有会话在生成，请先停止", "bad"); return; }
  if (!window.confirm("只删除该工作区的 .zgent 运行时数据，文件夹内容不会动。继续？")) return;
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
    toast("运行时数据已清理（文件夹内容未动）", "good");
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
  // 会话已经嵌套在工作区分组里，重绘左栏即可。
  renderProjects();
}

async function loadHistory() {
  try {
    const data = await apiGet("/api/sessions/all");
    const groups = Array.isArray(data.groups) ? data.groups : [];
    state.sessionGroups = groups;
    state.history = groups.flatMap((group) =>
      (group.sessions || []).map((item) => ({ ...item, project: group.id, projectName: group.name })));
    // 服务端已经不再运行的远端会话，别一直留在「运行中」。
    const runningKeys = new Set();
    groups.forEach((group) => {
      (group.sessions || []).forEach((item) => {
        if (item.running) runningKeys.add(runKey(group.id, item.id));
      });
    });
    for (const key of [...state.remoteRuns]) {
      if (!runningKeys.has(key) && !state.runs.has(key)) state.remoteRuns.delete(key);
    }
    state.historyError = false;
  } catch (error) {
    state.historyError = true;
  }
  renderProjects();
  syncBusyState();
}

function rememberSession(id) {
  state.session = id;
  try { localStorage.setItem(sessionKey(state.project), id); } catch (error) { /* ignore */ }
  renderHistory();
  syncBusyState();
  renderQueue();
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

async function openSession(id, projectId = state.project) {
  if (id === state.session && projectId === state.project) { closeHistoryDrawer(); return; }
  try {
    // 会话可能属于别的工作区：先切换活动工作区，再按该工作区取会话。
    if (projectId && projectId !== state.project) {
      const activated = await apiPost("/api/projects/activate", { id: projectId });
      if (!activated.response.ok) {
        throw new Error(activated.data.error || "切换工作区失败");
      }
      state.projects = activated.data.projects || state.projects;
      state.project = projectId;
      try { localStorage.setItem(PROJECT_KEY, state.project); } catch (error) { /* ignore */ }
    }
    const response = await fetch(apiUrl("/api/bootstrap", { session: id }, projectId));
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "读取失败");
    applyBootstrap(data);
    closeHistoryDrawer();
  } catch (error) {
    toast("打开会话失败：" + error.message, "bad");
  }
}

function sessionTitleFrom(messages) {
  const first = (messages || []).find((item) => item.role === "user");
  if (!first) return "新会话";
  const text = String(first.content || "").replace(/\s+/g, " ").trim();
  return text.slice(0, 40) || "新会话";
}

function startRename(node, id, projectId = state.project) {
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
        const { response } = await apiPost(
          `/api/sessions/${encodeURIComponent(id)}/title`,
          { project: projectId, title: value }
        );
        if (!response.ok) throw new Error("保存失败");
        if (id === state.session && projectId === state.project) setStageTitle(value);
        await loadHistory();
      } catch (error) {
        toast(error.message, "bad");
        renderProjects();
      }
    } else {
      renderProjects();
    }
  };
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); finish(true); }
    if (event.key === "Escape") { event.preventDefault(); finish(false); }
  });
  input.addEventListener("blur", () => finish(true));
}

async function deleteSession(id, projectId = state.project) {
  if (sessionRunning(id, projectId)) { toast("这个会话还在生成，请先停止", "bad"); return; }
  if (!window.confirm("删除这条会话？此操作不可撤销。")) return;
  try {
    const { response, data } = await apiPost(
      `/api/sessions/${encodeURIComponent(id)}/delete`,
      { project: projectId }
    );
    if (!response.ok) throw new Error(data.error || "删除失败");
    if (id === state.session && projectId === state.project) {
      const fresh = await apiPost("/api/session");
      rememberSession(fresh.data.session);
      clearThread();
      resetRunPanels();
      setTodos(null);
      setStageTitle("新会话");
    }
    await loadHistory();
    toast("已删除会话", "good");
  } catch (error) {
    toast(error.message, "bad");
  }
}

async function createNewSession() {
  try {
    const { response, data } = await apiPost("/api/session");
    if (!response.ok) throw new Error(data.error || "新建失败");
    rememberSession(data.session);
    clearThread();
    resetRunPanels();
    setTodos(null);
    setStageTitle("新会话");
    $("input").focus();
    loadHistory();
  } catch (error) {
    toast("新建会话失败：" + error.message, "bad");
  }
}

async function newSessionInWorkspace(id) {
  if (id !== state.project) {
    await activateProject(id);
    if (state.project !== id) return;
  }
  await createNewSession();
}

async function newTask() {
  if (state.needsWorkspace) {
    await addWorkspace(true);
    return;
  }
  await createNewSession();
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
  if (sessionRunning(state.session)) { toast("这个会话还在生成，请先停止", "bad"); return; }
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
    toast("已在新会话里分支，原会话保持不动", "good");
  } catch (error) {
    toast("分支失败：" + error.message, "bad");
  }
}

async function regenerate(record) {
  if (sessionRunning(state.session)) { toast("这个会话还在生成，请先停止", "bad"); return; }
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
  if (sessionRunning(state.session)) { toast("这个会话还在生成，请先停止", "bad"); return; }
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
  { id: "settings", title: "打开设置", hint: "账户 / 通用 / 模型", run: () => openSettingsModal() },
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
      run: () => openSession(item.id, item.project),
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
