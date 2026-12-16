/* Zgent · 启动与事件绑定 */

function renderWelcomeSteps(configured) {
  const step = document.querySelector('.welcome-step[data-step="model"]');
  const button = $("welcomeModel");
  if (!step || !button) return;
  const done = Boolean(configured);
  step.classList.toggle("is-done", done);
  button.classList.toggle("is-done", done);
  button.textContent = done ? "修改" : "去配置";
}

function setWorkspaceReady(ready) {
  state.needsWorkspace = !ready;
  const app = document.querySelector(".app");
  if (app) app.dataset.workspace = ready ? "ready" : "none";
  syncChatParticles();
  const welcome = $("workspaceWelcome");
  if (welcome) welcome.hidden = ready;
  const input = $("input");
  if (input) {
    input.disabled = !ready;
    input.placeholder = ready
      ? "问任何问题…   / 命令   @ 引用文件"
      : "请先选择一个工作文件夹";
  }
  const send = $("send");
  if (send) send.disabled = !ready;
}

/* 灵感实验室交接过来了：选好创作设计技能、把灵感预填进输入框，用户按 Enter 就发。 */
function applyLabHandoff(skills) {
  let raw = "";
  try { raw = localStorage.getItem("zgent.lab.handoff") || ""; } catch { return; }
  if (!raw) return;
  try { localStorage.removeItem("zgent.lab.handoff"); } catch { /* ignore */ }
  let item = null;
  try { item = JSON.parse(raw); } catch { return; }
  if (!item || typeof item.text !== "string" || !item.text.trim()) return;
  const input = $("input");
  if (!input) return;
  if (item.skill && (skills || []).some((skill) => skill.name === item.skill)) setSkill(item.skill);
  input.value = item.text.trim();
  resizeInput();
  input.focus();
  try { input.setSelectionRange(input.value.length, input.value.length); } catch { /* ignore */ }
  toast("已从灵感实验室带来一份灵感，按 Enter 发给 Zgent");
}

function applyBootstrap(data) {
  // 切换工作区时关掉属于旧工作区的预览，避免显示错目录的文件。
  const nextProjectId = (data.project && data.project.id) || "";
  const previewPane = $("filePreviewPane");
  if (previewPane && !previewPane.hidden && state.previewProject
      && state.previewProject !== nextProjectId) {
    closeFilePreview();
  }
  loadModePrefs(state.project);
  applyModeDefaults(data.defaults || {});
  state.projects = (data.projects && data.projects.projects) || state.projects;
  renderProjects();

  const ready = Boolean(data.project && data.project.id) && !data.needs_workspace;
  setWorkspaceReady(ready);
  renderWelcomeSteps(data.model_configured);

  const chip = $("projectChip");
  if (chip) {
    chip.textContent = (data.project && data.project.name) || "未选择工作区";
    chip.title = (data.project && data.project.path) || "请选择一个工作文件夹";
  }

  setModelLabel(data.model);
  apiGet("/api/settings").then((settings) => {
    const dot = $("modelDot");
    if (dot) {
      dot.className = `model-dot${settings.provider === "mock" || settings.provider === "offline" ? " off" : ""}`;
    }
  }).catch(() => {});

  renderSkills(data.skills || []);
  state.catalog = Array.isArray(data.tools) ? data.tools : [];
  renderCatalog();
  setTodos(data.todos || null);

  state.usage = null;
  const usageChip = $("usageChip");
  if (usageChip) usageChip.hidden = true;
  setContext(0, data.context_tokens || state.contextBudget);

  // 运行态按会话记录：别的会话在生成时，这里仍可切换、新建与发送。
  const activeKey = runKey(state.project, data.session);
  if (data.running && !state.runs.has(activeKey)) {
    state.remoteRuns.add(activeKey);
  } else if (!data.running) {
    state.remoteRuns.delete(activeKey);
  }
  syncBusyState();
  if (data.running && !state.runs.has(activeKey)) {
    toast("该会话仍在其他页面运行，可点「停止」中断", "bad");
  }

  let saved = "";
  try { saved = localStorage.getItem("zgent.skill") || ""; } catch { /* ignore */ }
  if (saved && (data.skills || []).some((skill) => skill.name === saved)) setSkill(saved);
  else setSkill("");

  if (ready) {
    rememberSession(data.session);
    renderMessages(data.messages);
    // 切回一个仍在生成的会话时，把后台运行的实时气泡挂回来。
    const running = state.runs.get(activeKey);
    if (running) mountRunBubble(running);
    setStageTitle(sessionTitleFrom(data.messages), state.busy);
    loadHistory();
  } else {
    state.session = "";
    state.history = [];
    state.sessionGroups = [];
    renderHistory();
    clearThread();
    syncBusyState();
    setStageTitle("新会话", false);
  }
  resetRunPanels();
  resetTrail();
  // 切换工作区后文件树必须跟着换，否则会显示上一个工作区的目录。
  if (state.benchOpen && state.tab === "files") loadFiles();
  if (ready) applyLabHandoff(data.skills || []);
}

async function boot() {
  const app = document.querySelector(".app");
  try {
    await loadModes();

    let storedProject = "";
    let remembered = "";
    try {
      storedProject = localStorage.getItem(PROJECT_KEY) || "";
      remembered = localStorage.getItem(sessionKey(storedProject)) || "";
    } catch (error) { /* ignore */ }

    const params = {};
    if (storedProject) params.project = storedProject;
    if (remembered) params.session = remembered;
    const response = await fetch(apiUrl("/api/bootstrap", params, storedProject));
    const data = await response.json();
    state.project = (data.project && data.project.id) || "";
    try { localStorage.setItem(PROJECT_KEY, state.project); } catch (error) { /* ignore */ }
    applyBootstrap(data);
    if (app) app.dataset.boot = "ready";
  } catch (error) {
    if (app) app.dataset.boot = "error";
    setModelLabel("连接失败");
    const dot = $("modelDot");
    if (dot) dot.className = "model-dot err";
    const box = document.createElement("div");
    box.className = "error-box";
    const text = document.createElement("p");
    text.textContent = "无法连接后端：" + error.message;
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "btn";
    retry.textContent = "重试连接";
    retry.addEventListener("click", () => {
      box.remove();
      boot();
    });
    box.append(text, retry);
    thread().appendChild(box);
    syncThreadEmpty();
  }
}

/* ------------------------------------------------------------ 输入与发送 */
$("input").addEventListener("input", () => {
  resizeInput();
  syncInlineMenus();
});

$("input").addEventListener("keydown", (event) => {
  if (event.isComposing) return;
  if (inlineMenuKey(event)) return;
  // 运行中：Ctrl+Enter 插话引导（Enter 仍是排队，保持原语义）。
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter" && state.busy) {
    event.preventDefault();
    steerInput();
    return;
  }
  if (event.key !== "Enter" || event.shiftKey) return;
  event.preventDefault();
  $("composer").requestSubmit();
});

$("input").addEventListener("paste", (event) => {
  const files = event.clipboardData?.files;
  if (files && files.length) {
    event.preventDefault();
    addFiles(files);
  }
});

$("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = $("input");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  resizeInput();
  closeInlineMenu();
  send(text);
});

$("send").addEventListener("click", (event) => {
  if (state.busy) {
    event.preventDefault();
    stop();
  }
});

/* ------------------------------------------------------------ 全局快捷键 */
document.addEventListener("keydown", (event) => {
  const ctrl = event.ctrlKey || event.metaKey;

  if (ctrl && event.key.toLowerCase() === "k") {
    event.preventDefault();
    if (paletteIsOpen()) closePalette(); else openPalette();
    return;
  }
  if (ctrl && event.key.toLowerCase() === "b") {
    event.preventDefault();
    setBenchOpen(!state.benchOpen);
    return;
  }
  if (ctrl && event.key === "/") {
    event.preventDefault();
    const modal = $("shortcuts");
    if (modal && !modal.hidden) closeShortcuts(); else openShortcuts();
    return;
  }
  if (ctrl && event.key === ",") {
    event.preventDefault();
    openSettingsModal();
    return;
  }
  if (event.altKey && event.key.toLowerCase() === "n") {
    event.preventDefault();
    newTask();
    return;
  }

  if (event.key === "Escape") {
    if (userPopoverOpen()) { setUserPopover(false); return; }
    const previewPane = $("filePreviewPane");
    if (previewPane && !previewPane.hidden) { closeFilePreview(); return; }
    const settingsModal = $("settingsModal");
    if (settingsModal && !settingsModal.hidden) { closeSettingsModal(); return; }
    const workspaceModal = $("workspaceModal");
    if (workspaceModal && !workspaceModal.hidden) { closeWorkspaceDialog(); return; }
    if (paletteIsOpen()) { closePalette(); return; }
    const modal = $("shortcuts");
    if (modal && !modal.hidden) { closeShortcuts(); return; }
    if (modelMenuOpen) { closeModelMenu(); return; }
    if (document.querySelector('.picker[data-open="true"]')) { closePickers(); return; }
    // 窄屏工作台是浮层：Esc 先收浮层，再轮到下面的操作——
    // 否则想关面板时会把一条待审批顺手拒掉。
    if (state.benchOpen && window.matchMedia("(max-width: 1180px)").matches) { setBenchOpen(false); return; }
    if (state.pending.size) {
      const card = pendingApprovalCard();
      if (card) resolveApproval(card, false);
      return;
    }
    if (state.busy) { event.preventDefault(); stop(); }
  }
});

document.addEventListener("keydown", (event) => {
  if (!state.pending.size) return;
  const target = event.target;
  const editing = target && (target.tagName === "TEXTAREA" || target.tagName === "INPUT" || target.isContentEditable);
  if (editing || event.key !== "Enter") return;
  const card = pendingApprovalCard();
  if (!card) return;
  event.preventDefault();
  resolveApproval(card, true);
});

/* ------------------------------------------------------------ 左栏与入口 */
function userPopoverOpen() {
  const pop = $("userPopover");
  return Boolean(pop) && !pop.hidden;
}

function setUserPopover(open) {
  const pop = $("userPopover");
  if (pop) pop.hidden = !open;
  const entry = $("userEntry");
  if (entry) entry.setAttribute("aria-expanded", String(open));
}

function settingsFrameUrl(extra) {
  const url = new URL(settingsUrl(extra), location.origin);
  url.searchParams.set("embed", "1");
  return url.pathname + url.search;
}

function openSettingsModal(options = {}) {
  setUserPopover(false);
  if (modelMenuOpen) closeModelMenu();
  const extra = options.preset ? { key: "preset", value: options.preset } : null;
  const suffix = options.section === "model" ? "#model-panel" : "";
  const frame = $("settingsFrame");
  // 等设置页自己切到嵌入布局后再显示，避免闪一下完整页面。
  frame.style.visibility = "hidden";
  frame.onload = () => { frame.style.visibility = "visible"; };
  frame.src = settingsFrameUrl(extra) + suffix;
  $("settingsSave").disabled = true;
  $("settingsModal").hidden = false;
}

function closeSettingsModal() {
  $("settingsModal").hidden = true;
}

$("newTask").addEventListener("click", newTask);
$("userEntry").addEventListener("click", (event) => {
  event.stopPropagation();
  setUserPopover(!userPopoverOpen());
});
$("userSettings").addEventListener("click", () => openSettingsModal());
$("settingsClose").addEventListener("click", closeSettingsModal);
$("settingsSave").addEventListener("click", () => {
  $("settingsSave").disabled = true;
  const frame = $("settingsFrame");
  try { frame.contentWindow.postMessage({ type: "zgent-save-settings" }, "*"); } catch (error) { /* ignore */ }
});
$("settingsModal").addEventListener("click", (event) => {
  if (event.target === $("settingsModal")) closeSettingsModal();
});
$("userPopover").addEventListener("click", (event) => {
  if (event.target.closest(".user-pop-item")) setUserPopover(false);
});
document.addEventListener("pointerdown", (event) => {
  if (!event.target.closest("#railFoot")) setUserPopover(false);
});
$("mmSettings").addEventListener("click", (event) => {
  event.preventDefault();
  openSettingsModal({ section: "model" });
});
$("skillNav").addEventListener("click", (event) => {
  event.stopPropagation();
  togglePicker("skillPicker");
  $("composer").scrollIntoView({ block: "nearest" });
});
$("benchNav").addEventListener("click", () => setBenchOpen(!state.benchOpen));
$("railCollapse").addEventListener("click", () => setRailCollapsed(!state.railCollapsed));
$("railSearch").addEventListener("click", openPalette);
$("shortcutsToggle").addEventListener("click", openShortcuts);
$("shortcutsClose").addEventListener("click", closeShortcuts);
$("exportSession").addEventListener("click", exportSession);

$("projectAdd").addEventListener("click", () => addWorkspace(false));
$("welcomeChoose").addEventListener("click", () => addWorkspace(true));
$("welcomeModel").addEventListener("click", () => openSettingsModal({ section: "model" }));
$("wsClose").addEventListener("click", closeWorkspaceDialog);
$("wsCancel").addEventListener("click", closeWorkspaceDialog);
$("wsGo").addEventListener("click", () => loadWorkspaceDir($("wsPath").value));
$("wsPath").addEventListener("keydown", (event) => {
  if (event.key !== "Enter") return;
  event.preventDefault();
  loadWorkspaceDir($("wsPath").value);
});
$("wsUp").addEventListener("click", () => {
  const target = $("wsUp").dataset.target;
  if (target) loadWorkspaceDir(target);
});
$("wsQuick").addEventListener("click", (event) => {
  const button = event.target.closest("[data-ws-root]");
  if (button) loadWorkspaceDir(button.dataset.wsRoot);
});
$("wsList").addEventListener("click", (event) => {
  const row = event.target.closest("[data-ws-dir]");
  if (row) loadWorkspaceDir(row.dataset.wsDir);
});
$("wsConfirm").addEventListener("click", confirmWorkspace);
$("wsNative").addEventListener("click", nativeWorkspacePick);
$("workspaceModal").addEventListener("click", (event) => {
  if (event.target === $("workspaceModal")) closeWorkspaceDialog();
});
$("projectList").addEventListener("click", (event) => {
  // 会话项嵌套在工作区分组里，优先处理。
  const sessionItem = event.target.closest(".history-item");
  if (sessionItem) {
    const operation = event.target.closest("[data-act]");
    if (operation) {
      event.stopPropagation();
      if (operation.dataset.act === "rename") {
        startRename(sessionItem, sessionItem.dataset.id, sessionItem.dataset.project);
      } else {
        deleteSession(sessionItem.dataset.id, sessionItem.dataset.project);
      }
      return;
    }
    if (event.target.closest(".history-rename")) return;
    openSession(sessionItem.dataset.id, sessionItem.dataset.project);
    return;
  }
  const more = event.target.closest('[data-act="more-sessions"]');
  if (more) {
    expandedSessionGroups.add(more.dataset.id);
    renderProjects();
    return;
  }
  if (event.target.closest(".project-rename")) return;
  const row = event.target.closest(".project");
  if (!row) return;
  const id = row.dataset.id;
  const act = event.target.closest("[data-act]")?.dataset.act;
  if (act === "toggle-group") { event.stopPropagation(); toggleGroupCollapse(id); return; }
  if (act === "new-session") { event.stopPropagation(); newSessionInWorkspace(id); return; }
  if (act === "rename") { event.stopPropagation(); startProjectRename(row, id); return; }
  if (act === "relocate") { event.stopPropagation(); relocateProject(id); return; }
  if (act === "purge") { event.stopPropagation(); purgeProject(id); return; }
  if (act === "remove") { event.stopPropagation(); removeProject(id); return; }
  // 动作按钮区域（含空隙）不触发整行折叠。
  if (event.target.closest(".project-actions")) return;
  // 整行点击 = 收起 / 展开会话列表；切换工作区请点会话项或底部工作区菜单。
  toggleGroupCollapse(id);
});

$("historyRefresh").addEventListener("click", loadHistory);
$("historySearch").addEventListener("input", renderHistory);
$("historyToggle").addEventListener("click", () => {
  const app = document.querySelector(".app");
  setRailMode(app.dataset.rail === "drawer" ? "expanded" : "drawer");
});
$("historyBackdrop").addEventListener("click", () => setRailMode("expanded"));

window.addEventListener("resize", () => {
  const app = document.querySelector(".app");
  if (window.innerWidth > 900 && app.dataset.rail === "drawer") setRailMode("expanded");
});

/* ------------------------------------------------------------ 输入区标准件 */
$("workspaceTrigger").addEventListener("click", (event) => {
  event.stopPropagation();
  togglePicker("workspacePicker");
});
$("workspaceMenu").addEventListener("click", (event) => {
  const add = event.target.closest("[data-ws-add]");
  if (add) { closePickers(); addWorkspace(false); return; }
  const item = event.target.closest("[data-ws]");
  if (!item) return;
  closePickers();
  activateProject(item.dataset.ws);
});
$("skillTrigger").addEventListener("click", (event) => {
  event.stopPropagation();
  togglePicker("skillPicker");
});
$("permissionTrigger").addEventListener("click", (event) => {
  event.stopPropagation();
  togglePicker("permissionPicker");
});
$("runMode").addEventListener("click", (event) => {
  const button = event.target.closest("[data-mode]");
  if (button) setRunMode(button.dataset.mode);
});
// 推理档位现在是模型菜单里的一行分段开关，不再占输入区一个下拉。
$("mmEffort").addEventListener("click", (event) => {
  const button = event.target.closest("[data-effort]");
  if (button) setEffort(button.dataset.effort);
});
document.addEventListener("pointerdown", (event) => {
  if (!event.target.closest(".picker")) closePickers();
});

$("acceptToggle").addEventListener("click", () => {
  const panel = $("acceptPanel");
  panel.hidden = !panel.hidden;
  $("acceptToggle").setAttribute("aria-expanded", String(!panel.hidden));
  syncAcceptCount();
  if (!panel.hidden) $("acceptInput").focus();
});
$("acceptInput").addEventListener("input", syncAcceptCount);
$("verifyToggle").addEventListener("change", syncAcceptCount);

/* 左下角上下文徽标：点开就地改预算 */
$("ctxMeter").addEventListener("click", (event) => {
  event.stopPropagation();
  toggleCtxPop();
});
$("ctxPresets").addEventListener("click", (event) => {
  const button = event.target.closest("[data-ctx]");
  if (!button) return;
  const input = $("ctxInput");
  if (input) input.value = button.dataset.ctx;
  document.querySelectorAll("#ctxPresets button").forEach((item) => {
    item.setAttribute("aria-pressed", String(item === button));
  });
});
$("ctxInput").addEventListener("input", () => {
  const value = Number($("ctxInput").value);
  document.querySelectorAll("#ctxPresets button").forEach((item) => {
    item.setAttribute("aria-pressed", String(Number(item.dataset.ctx) === value));
  });
});
$("ctxPopSave").addEventListener("click", saveCtxBudget);
// 澄清选项：填进输入框而不是直接发送——让用户还能补一句自己的话。
$("intentOptions").addEventListener("click", (event) => {
  const button = event.target.closest("[data-intent-option]");
  if (!button) return;
  const input = $("input");
  if (!input) return;
  input.value = button.dataset.intentOption;
  input.focus();
  resizeInput();
});
document.addEventListener("pointerdown", (event) => {
  const pop = $("ctxPop");
  if (!pop || pop.hidden) return;
  if (pop.contains(event.target) || event.target.closest("#ctxMeter")) return;
  toggleCtxPop(false);
});

/* ------------------------------------------------------------------ 附件 */
$("attachBtn").addEventListener("click", () => $("attachInput").click());
$("attachInput").addEventListener("change", (event) => {
  addFiles(event.target.files);
  event.target.value = "";
});
$("attachList").addEventListener("click", (event) => {
  const button = event.target.closest("[data-attach]");
  if (!button) return;
  state.attachments.splice(Number(button.dataset.attach), 1);
  renderAttachments();
});
$("queueItems").addEventListener("click", (event) => {
  const button = event.target.closest("[data-queue]");
  if (!button) return;
  currentQueue().splice(Number(button.dataset.queue), 1);
  renderQueue();
});

document.addEventListener("dragover", (event) => {
  if (!event.dataTransfer?.types?.includes("Files")) return;
  event.preventDefault();
  $("composer").dataset.drag = "true";
});
document.addEventListener("dragleave", (event) => {
  if (event.relatedTarget) return;
  $("composer").dataset.drag = "false";
});
document.addEventListener("drop", (event) => {
  if (!event.dataTransfer?.files?.length) return;
  event.preventDefault();
  $("composer").dataset.drag = "false";
  addFiles(event.dataTransfer.files);
});

/* ---------------------------------------------------------- 快捷与悬浮条 */
$("quick").addEventListener("click", (event) => {
  const button = event.target.closest("[data-quick]");
  if (!button) return;
  const task = QUICK_TASKS[Number(button.dataset.quick)];
  if (!task) return;
  const input = $("input");
  input.value = task.prompt;
  input.focus();
  resizeInput();
});
$("todoDockOpen").addEventListener("click", () => {
  setBenchOpen(true);
  selectTab("plan");
});
$("todoDockClose").addEventListener("click", () => {
  $("todoDock").dataset.dismissed = "true";
  $("todoDock").hidden = true;
});
$("scrollBottom").addEventListener("click", () => scrollDown(true));

/* ------------------------------------------------------------------ 面板 */
$("thread").addEventListener("click", async (event) => {
  const approve = event.target.closest("[data-approve]");
  if (approve) {
    const card = approve.closest(".approval");
    if (card) resolveApproval(card, approve.dataset.approve === "true");
    return;
  }
  const button = event.target.closest("[data-copy-code]");
  if (!button) return;
  const block = button.closest(".code-block");
  const code = block?.querySelector("code")?.textContent || "";
  await copyText(code);
  button.textContent = "已复制";
  setTimeout(() => { button.textContent = "复制"; }, 1200);
});

bindBenchTabs();
$("benchToggle").addEventListener("click", () => setBenchOpen(!state.benchOpen));
$("benchClose").addEventListener("click", () => setBenchOpen(false));

/* 拖动分隔条调整工作台宽度，宽度记在 localStorage */
const BENCH_MIN_WIDTH = 300;

function benchWidthLimit() {
  return Math.max(BENCH_MIN_WIDTH, Math.min(900, Math.round(window.innerWidth * 0.62)));
}

function applyBenchWidth(width) {
  const app = document.querySelector(".app");
  const value = Math.round(Math.max(BENCH_MIN_WIDTH, Math.min(benchWidthLimit(), Number(width) || 0)));
  if (app) app.style.setProperty("--bench-w", `${value}px`);
  const pane = $("filePreviewPane");
  if (pane && !pane.hidden && pane.style.flex) {
    applyPreviewWidth(pane.getBoundingClientRect().width);
  }
  return value;
}

function resetBenchWidth() {
  const app = document.querySelector(".app");
  if (app) app.style.removeProperty("--bench-w");
  try { localStorage.removeItem("zgent.benchWidth"); } catch (error) { /* ignore */ }
}

try {
  const savedBench = Number(localStorage.getItem("zgent.benchWidth") || 0);
  if (savedBench > 0) applyBenchWidth(savedBench);
} catch (error) { /* ignore */ }

let benchDrag = null;

function finishBenchDrag() {
  if (!benchDrag) return;
  document.body.classList.remove("col-resizing");
  try { localStorage.setItem("zgent.benchWidth", String(benchDrag.width)); } catch (error) { /* ignore */ }
  benchDrag = null;
}

$("benchResizer").addEventListener("pointerdown", (event) => {
  event.preventDefault();
  benchDrag = { startX: event.clientX, startWidth: $("bench").getBoundingClientRect().width };
  benchDrag.width = Math.round(benchDrag.startWidth);
  $("benchResizer").setPointerCapture(event.pointerId);
  document.body.classList.add("col-resizing");
});
$("benchResizer").addEventListener("pointermove", (event) => {
  if (!benchDrag) return;
  const width = benchDrag.startWidth + (benchDrag.startX - event.clientX);
  benchDrag.width = applyBenchWidth(width);
});
$("benchResizer").addEventListener("pointerup", finishBenchDrag);
$("benchResizer").addEventListener("pointercancel", finishBenchDrag);
$("benchResizer").addEventListener("dblclick", resetBenchWidth);
$("benchResizer").addEventListener("keydown", (event) => {
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
  event.preventDefault();
  const delta = event.key === "ArrowLeft" ? 16 : -16;
  const width = applyBenchWidth($("bench").getBoundingClientRect().width + delta);
  try { localStorage.setItem("zgent.benchWidth", String(width)); } catch (error) { /* ignore */ }
});
window.addEventListener("resize", () => {
  if (state.benchOpen) applyBenchWidth($("bench").getBoundingClientRect().width);
});
$("filesRefresh").addEventListener("click", loadFiles);
$("filesCollapse").addEventListener("click", () => {
  expandedDirs.clear();
  renderFiles();
});
$("previewClose").addEventListener("click", closeFilePreview);
$("previewCopy").addEventListener("click", copyPreview);
$("previewMarkdown").addEventListener("click", () => {
  previewMarkdownRendered = !previewMarkdownRendered;
  if (previewData) renderPreview(previewData);
});
$("previewWrap").addEventListener("click", () => {
  previewWrapEnabled = !previewWrapEnabled;
  applyPreviewWrap();
});

/* 拖动分隔条调整预览宽度（左拖变宽，右拖变窄） */
let previewDrag = null;

function finishPreviewDrag() {
  if (!previewDrag) return;
  document.body.classList.remove("col-resizing");
  try { localStorage.setItem("zgent.previewWidth", String(previewDrag.width)); } catch (error) { /* ignore */ }
  previewDrag = null;
}

$("previewResizer").addEventListener("pointerdown", (event) => {
  const pane = $("filePreviewPane");
  if (!pane || pane.hidden) return;
  event.preventDefault();
  previewDrag = { startX: event.clientX, startWidth: pane.getBoundingClientRect().width };
  previewDrag.width = Math.round(previewDrag.startWidth);
  $("previewResizer").setPointerCapture(event.pointerId);
  document.body.classList.add("col-resizing");
});
$("previewResizer").addEventListener("pointermove", (event) => {
  if (!previewDrag) return;
  const width = previewDrag.startWidth + (previewDrag.startX - event.clientX);
  previewDrag.width = applyPreviewWidth(width);
});
$("previewResizer").addEventListener("pointerup", finishPreviewDrag);
$("previewResizer").addEventListener("pointercancel", finishPreviewDrag);
$("previewResizer").addEventListener("dblclick", resetPreviewWidth);
$("previewResizer").addEventListener("keydown", (event) => {
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
  event.preventDefault();
  const pane = $("filePreviewPane");
  if (!pane || pane.hidden) return;
  const delta = event.key === "ArrowLeft" ? 16 : -16;
  const width = applyPreviewWidth(pane.getBoundingClientRect().width + delta);
  try { localStorage.setItem("zgent.previewWidth", String(width)); } catch (error) { /* ignore */ }
});
window.addEventListener("resize", () => {
  const pane = $("filePreviewPane");
  if (pane && !pane.hidden && pane.style.flex) {
    applyPreviewWidth(pane.getBoundingClientRect().width);
  }
});
$("fileTree").addEventListener("click", (event) => {
  const button = event.target.closest(".file");
  if (!button) return;
  if (button.dataset.type === "dir") toggleFileDir(button.dataset.path);
  else previewFile(button.dataset.path);
});

/* ---------------------------------------------------------------- 命令面板 */
$("paletteInput").addEventListener("input", () => {
  paletteCursor = 0;
  renderPalette();
});
$("paletteInput").addEventListener("keydown", (event) => {
  if (event.key === "ArrowDown") {
    event.preventDefault();
    paletteCursor = (paletteCursor + 1) % Math.max(1, paletteItems.length);
    renderPalette();
    return;
  }
  if (event.key === "ArrowUp") {
    event.preventDefault();
    paletteCursor = (paletteCursor - 1 + Math.max(1, paletteItems.length)) % Math.max(1, paletteItems.length);
    renderPalette();
    return;
  }
  if (event.key === "Enter") {
    event.preventDefault();
    runPaletteItem(paletteCursor);
  }
});
$("paletteList").addEventListener("click", (event) => {
  const button = event.target.closest("[data-pos]");
  if (button) runPaletteItem(Number(button.dataset.pos));
});
$("palette").addEventListener("click", (event) => {
  if (event.target === $("palette")) closePalette();
});
$("shortcuts").addEventListener("click", (event) => {
  if (event.target === $("shortcuts")) closeShortcuts();
});

/* ------------------------------------------------------------------ 主题 */
$("themeToggle").addEventListener("click", () => {
  applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
});
window.addEventListener("storage", (event) => {
  if (event.key === "zgent-theme") {
    applyTheme(resolveTheme(event.newValue || "system"), false);
  }
  if (event.key === "zgent-font-size") {
    applyChatFontSize(event.newValue);
  }
  if (event.key === "zgent-settings-rev") {
    Promise.all([
      apiGet("/api/bootstrap"),
      apiGet("/api/settings").catch(() => ({})),
    ]).then(([data, settings]) => {
      setModelLabel(data.model, settings.provider, data.workspace);
    }).catch(() => {});
  }
});
window.addEventListener("message", (event) => {
  if (event.data?.type === "zgent-theme") {
    applyTheme(resolveTheme(event.data.theme), false);
  }
  if (event.data?.type === "zgent-close-settings") {
    closeSettingsModal();
  }
  if (event.data?.type === "zgent-settings-dirty") {
    $("settingsSave").disabled = !event.data.dirty;
  }
  if (event.data?.type === "zgent-logged-out") {
    closeSettingsModal();
    location.reload();
  }
  if (event.data?.type === "zgent-update-state") {
    const phase = event.data.phase;
    if (phase === "available") showUpdateBadge("新版");
    else if (phase === "ready") showUpdateBadge("可安装");
    else if (phase === "idle" || phase === "error") clearUpdateBadge();
  }
});
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
  let choice;
  try { choice = localStorage.getItem("zgent-theme") || "system"; } catch (error) { choice = "system"; }
  if (choice === "system") applyTheme(resolveTheme("system"), true);
});

/* ---------------------------------------------------------------- 本地账户 */
let appBooted = false;

function renderAccount() {
  const account = state.account;
  if (!account) return;
  const email = account.email || "";
  if ($("userName")) $("userName").textContent = email || "本地用户";
  if ($("userSub")) $("userSub").textContent = "本地账户";
  if ($("userAvatar")) $("userAvatar").textContent = (email[0] || "Z").toUpperCase();
}

function setAuthError(message) {
  const box = $("authError");
  if (!box) return;
  box.textContent = message || "";
  box.hidden = !message;
}

/* 登录卡拆成「准备」和「呈现」两步：首次打开时要先播开场动画，
   动画期间表单不能露出来，焦点也不能落在遮罩底下。 */
function prepareAuthGate(mode) {
  const gate = $("authGate");
  if (!gate) return;
  // 登录卡盖住了整个界面，别让左栏骨架在它背后一直闪。
  const app = document.querySelector(".app");
  if (app) app.dataset.boot = "ready";
  gate.dataset.mode = mode;
  const shell = $("authShell");
  if (shell) shell.dataset.mode = mode;
  const setup = mode === "setup";
  $("authTitle").textContent = setup ? "创建本地账户" : "登录 Zgent";
  $("authSub").textContent = setup
    ? "第一步：创建账户。只保存在这台电脑上，不会上传。"
    : "使用本机账户继续。";
  $("authConfirmRow").hidden = !setup;
  $("authPassword").autocomplete = setup ? "new-password" : "current-password";
  $("authSubmit").textContent = setup ? "创建并进入" : "登录";
  $("authFootText").textContent = setup
    ? "密码只保存为加盐哈希，无法找回，请妥善保管。"
    : "账户只保存在这台电脑上，按 Windows 用户隔离。";
  $("authResetRow").hidden = setup;
  setAuthError("");
}

function revealAuthGate() {
  const gate = $("authGate");
  if (!gate) return;
  gate.hidden = false;
  syncChatParticles();
  $("authEmail").focus();
}

function showAuthGate(mode) {
  prepareAuthGate(mode);
  revealAuthGate();
}

async function initAuth() {  try {
    const status = await apiGet("/api/auth/status");
    state.account = status.account || null;
    if (status.authenticated) {
      renderAccount();
      return status;
    }
    return status;
  } catch (error) {
    // 后端不可达时照常进入 boot，让原有的「连接失败」提示显示出来。
    return null;
  }
}

async function submitAuth(event) {
  event.preventDefault();
  const setup = $("authGate").dataset.mode === "setup";
  const email = $("authEmail").value.trim();
  const password = $("authPassword").value;
  if (!email) { setAuthError("请输入邮箱"); $("authEmail").focus(); return; }
  if (password.length < 8) { setAuthError("密码至少 8 位"); $("authPassword").focus(); return; }
  if (setup && password !== $("authConfirm").value) {
    setAuthError("两次输入的密码不一致");
    $("authConfirm").focus();
    return;
  }
  const button = $("authSubmit");
  button.disabled = true;
  button.textContent = setup ? "创建中…" : "登录中…";
  setAuthError("");
  try {
    const response = await fetch(setup ? "/api/auth/register" : "/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "操作失败");
    state.account = data.account || { email };
    // 注册成功先挂上遮罩再收登录卡，否则中间会闪一屏骨架。
    const intro = setup ? playIntro("welcome", { account: state.account }) : null;
    $("authGate").hidden = true;
    $("authPassword").value = "";
    $("authConfirm").value = "";
    syncChatParticles();
    renderAccount();
    if (!appBooted) {
      appBooted = true;
      await boot();
    }
    if (intro) await intro;
  } catch (error) {
    setAuthError(error.message);
  } finally {
    button.disabled = false;
    button.textContent = setup ? "创建并进入" : "登录";
  }
}

async function resetLocalAccount() {
  if (!confirm("重置本地账户会清除登录信息（不会删除工作区和会话文件），确定继续？")) return;
  if (!confirm("再次确认：重置后需要重新创建账户。")) return;
  try {
    const response = await fetch("/api/auth/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm: "reset" }),
    });
    if (!response.ok) {
      const data = await response.json();
      throw new Error(data.error || "重置失败");
    }
    location.reload();
  } catch (error) {
    setAuthError(error.message);
  }
}

$("authForm").addEventListener("submit", submitAuth);
$("authReset").addEventListener("click", resetLocalAccount);
$("userLogout").addEventListener("click", async () => {
  setUserPopover(false);
  try {
    await fetch("/api/auth/logout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
  } catch (error) { /* 网络失败也回登录页 */ }
  location.reload();
});

/* ------------------------------------------------------------------ 启动 */
bindModelSwitch();
initChatParticles();
renderQuick();
renderAttachments();
renderQueue();
// 起始页签跟 index.html 里 aria-selected="true" 的那个保持一致，
// 否则首屏会闪一下再跳到别处，读屏软件也会先报一个不存在的选中项。
selectTab("intent");
try { applyChatFontSize(localStorage.getItem("zgent-font-size") || 15); } catch (error) { applyChatFontSize(15); }
try {
  const savedRail = localStorage.getItem("zgent.rail");
  setRailCollapsed(savedRail === "collapsed");
  const savedBench = localStorage.getItem("zgent.bench");
  setBenchOpen(savedBench === "open" && window.innerWidth > 1180);
} catch (error) {
  setBenchOpen(false);
}
renderCalls();
renderChecks();
renderTrail();
syncAcceptCount();
resizeInput();

/* 更新提醒：左下角账户入口打一个圆点，「设置」菜单项挂「新版」徽标。
   入口本身很隐蔽，不标出来用户不会想到去设置页点「检查更新」。 */
const UPDATE_AUTO_KEY = "zgent.update.autocheck";

function showUpdateBadge(label) {
  const dot = $("updateDot");
  if (dot) dot.hidden = false;
  const badge = $("updateBadge");
  if (badge) {
    badge.hidden = false;
    if (label) badge.textContent = label;
  }
}

function clearUpdateBadge() {
  const dot = $("updateDot");
  if (dot) dot.hidden = true;
  const badge = $("updateBadge");
  if (badge) badge.hidden = true;
}

function applyUpdateState(data) {
  if (!data || !data.supported) {
    clearUpdateBadge();
    return;
  }
  const state = data.state || {};
  if (state.phase === "available" && state.available && state.available.version) {
    showUpdateBadge("新版");
    toast(`发现新版本 ${state.available.version}，可在 设置 → 高级 更新`, "good");
  } else if (state.phase === "ready") {
    showUpdateBadge("可安装");
    toast("新版本已下载，重启并更新即可完成安装", "good");
  } else if (!["checking", "downloading", "applying"].includes(state.phase)) {
    clearUpdateBadge();
  }
}

/* 启动后静默查一次：只拉清单、不下载。关掉开关就只在手动点「检查更新」时联网。 */
async function autoCheckUpdate() {
  try {
    if (localStorage.getItem(UPDATE_AUTO_KEY) === "off") return;
    const status = await apiGet("/api/update/status");
    if (!status || !status.supported) return;
    if (!status.config || !status.config.manifest_url) return;
    const phase = (status.state && status.state.phase) || "idle";
    if (phase !== "idle" && phase !== "error") {
      applyUpdateState(status);
      return;
    }
    await apiPost("/api/update/check", {});
    for (let attempt = 0; attempt < 10; attempt += 1) {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      const data = await apiGet("/api/update/status");
      if (!data || !data.state) return;
      if (data.state.phase === "checking") continue;
      applyUpdateState(data);
      return;
    }
  } catch (error) { /* 静默检查失败不打扰用户，下次启动再说 */ }
}

function checkUpdateNotice() {
  setTimeout(async () => {
    try {
      const data = await apiGet("/api/update/status");
      if (!data || !data.supported) return;
      applyUpdateState(data);
      const phase = (data.state && data.state.phase) || "idle";
      if (phase === "idle" || phase === "error") await autoCheckUpdate();
    } catch (error) { /* ignore */ }
  }, 6000);
}

(async function start() {
  initIntro();
  const status = await initAuth();
  if (!status) {
    // 后端不可达：照常进 boot，让原有的「连接失败」提示显示出来。
    appBooted = true;
    await boot();
    checkUpdateNotice();
    return;
  }
  if (status.authenticated) {
    // 开场动画和 boot() 并行跑：动画有固定时长，不会把首屏拖慢。
    const intro = playIntro(introSceneFor(status), { account: status.account });
    appBooted = true;
    await boot();
    await intro;
    checkUpdateNotice();
    return;
  }
  const mode = status.mode || "login";
  const scene = introSceneFor(status);
  if (scene) {
    // 首次打开：先播动画，播完再把注册卡放出来，焦点落在邮箱框。
    prepareAuthGate(mode);
    await playIntro(scene);
  }
  showAuthGate(mode);
})();
