/* Zgent · 启动与事件绑定 */

function applyBootstrap(data) {
  loadModePrefs(state.project);
  applyModeDefaults(data.defaults || {});
  state.projects = (data.projects && data.projects.projects) || state.projects;
  renderProjects();

  const chip = $("projectChip");
  if (chip) {
    chip.textContent = (data.project && data.project.name) || "未选择项目";
    chip.title = (data.project && data.project.path) || "";
  }

  rememberSession(data.session);
  setModelLabel(data.model);
  apiGet("/api/settings").then((settings) => {
    const dot = $("modelDot");
    if (dot) {
      dot.className = `model-dot${settings.provider === "mock" || settings.provider === "offline" ? " off" : ""}`;
    }
  }).catch(() => {});

  const root = data.work_root || data.agent_root || data.workspace || "";
  state.workRoot = root;
  const label = $("workspaceLabel");
  if (label) {
    label.textContent = root;
    label.title = data.work_in_project ? `在项目里工作：${root}` : root;
  }
  const workChip = $("workChip");
  if (workChip) {
    workChip.textContent = data.work_in_project ? "项目内" : "沙箱";
    workChip.title = data.work_in_project
      ? `Agent 直接在项目目录里工作：${root}`
      : `产出只写沙箱：${root}`;
  }

  renderSkills(data.skills || []);
  state.catalog = Array.isArray(data.tools) ? data.tools : [];
  renderCatalog();
  setTodos(data.todos || null);

  state.usage = null;
  const usageChip = $("usageChip");
  if (usageChip) usageChip.hidden = true;
  setContext(0, data.context_tokens || state.contextBudget);

  if (data.running) {
    state.remoteRun = true;
    state.busy = true;
    setBusy(true);
    toast("本任务仍有任务在运行，点「停止」可中断", "bad");
  } else {
    state.remoteRun = false;
    state.busy = false;
    setBusy(false);
  }

  let saved = "";
  try { saved = localStorage.getItem("zgent.skill") || ""; } catch { /* ignore */ }
  if (saved && (data.skills || []).some((skill) => skill.name === saved)) setSkill(saved);
  else setSkill("");

  renderMessages(data.messages);
  setStageTitle(sessionTitleFrom(data.messages), state.busy);
  resetRunPanels();
  resetTrail();
  loadHistory();
}

async function boot() {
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
    state.project = (data.project && data.project.id) || storedProject || "";
    try { localStorage.setItem(PROJECT_KEY, state.project); } catch (error) { /* ignore */ }
    applyBootstrap(data);
  } catch (error) {
    setModelLabel("连接失败");
    const dot = $("modelDot");
    if (dot) dot.className = "model-dot err";
    const box = document.createElement("div");
    box.className = "error-box";
    box.textContent = "无法连接后端：" + error.message;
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
  if (event.altKey && event.key.toLowerCase() === "n") {
    event.preventDefault();
    newTask();
    return;
  }

  if (event.key === "Escape") {
    if (paletteIsOpen()) { closePalette(); return; }
    const modal = $("shortcuts");
    if (modal && !modal.hidden) { closeShortcuts(); return; }
    if (modelMenuOpen) { closeModelMenu(); return; }
    if (document.querySelector('.picker[data-open="true"]')) { closePickers(); return; }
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
$("newTask").addEventListener("click", newTask);
$("userEntry").addEventListener("click", () => { window.location.href = settingsUrl(); });
$("settingsNav").addEventListener("click", () => { window.location.href = settingsUrl(); });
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

$("projectAdd").addEventListener("click", () => {
  const panel = $("projectAddPanel");
  panel.hidden = !panel.hidden;
  if (!panel.hidden) {
    if (state.projectAddMode === "attach") $("projectPath").focus();
    else $("projectParent").focus();
  }
});
$("projectAddCancel").addEventListener("click", () => { $("projectAddPanel").hidden = true; });
$("projectAddOk").addEventListener("click", addProject);
$("projectAddMode").addEventListener("click", (event) => {
  const button = event.target.closest("[data-add-mode]");
  if (!button) return;
  state.projectAddMode = button.dataset.addMode;
  document.querySelectorAll("#projectAddMode [data-add-mode]").forEach((item) => {
    item.setAttribute("aria-pressed", String(item === button));
  });
  const creating = state.projectAddMode !== "attach";
  $("projectCreateFields").hidden = !creating;
  $("projectPath").hidden = creating;
  (creating ? $("projectParent") : $("projectPath")).focus();
});
$("projectPath").addEventListener("keydown", (event) => {
  if (event.key === "Enter") { event.preventDefault(); addProject(); }
});
$("projectParent").addEventListener("keydown", (event) => {
  if (event.key === "Enter") { event.preventDefault(); addProject(); }
});
$("projectName").addEventListener("keydown", (event) => {
  if (event.key === "Enter") { event.preventDefault(); addProject(); }
});
$("projectList").addEventListener("click", (event) => {
  if (event.target.closest(".project-rename")) return;
  const row = event.target.closest(".project");
  if (!row) return;
  const id = row.dataset.id;
  const act = event.target.closest("[data-act]")?.dataset.act;
  if (act === "rename") { event.stopPropagation(); startProjectRename(row, id); return; }
  if (act === "relocate") { event.stopPropagation(); relocateProject(id); return; }
  if (act === "purge") { event.stopPropagation(); purgeProject(id); return; }
  if (act === "remove") { event.stopPropagation(); removeProject(id); return; }
  activateProject(id);
});

$("historyRefresh").addEventListener("click", loadHistory);
$("historySearch").addEventListener("input", renderHistory);
$("historyToggle").addEventListener("click", () => {
  const app = document.querySelector(".app");
  setRailMode(app.dataset.rail === "drawer" ? "expanded" : "drawer");
});
$("historyBackdrop").addEventListener("click", () => setRailMode("expanded"));
$("historyList").addEventListener("click", (event) => {
  const item = event.target.closest(".history-item");
  if (!item) return;
  const operation = event.target.closest("[data-act]");
  if (operation) {
    event.stopPropagation();
    if (operation.dataset.act === "rename") startRename(item, item.dataset.id);
    else deleteSession(item.dataset.id);
    return;
  }
  if (event.target.closest(".history-rename")) return;
  openSession(item.dataset.id);
});

window.addEventListener("resize", () => {
  const app = document.querySelector(".app");
  if (window.innerWidth > 900 && app.dataset.rail === "drawer") setRailMode("expanded");
});

/* ------------------------------------------------------------ 输入区标准件 */
$("skillTrigger").addEventListener("click", (event) => {
  event.stopPropagation();
  togglePicker("skillPicker");
});
$("effortTrigger").addEventListener("click", (event) => {
  event.stopPropagation();
  togglePicker("effortPicker");
});
$("permissionTrigger").addEventListener("click", (event) => {
  event.stopPropagation();
  togglePicker("permissionPicker");
});
$("runMode").addEventListener("click", (event) => {
  const button = event.target.closest("[data-mode]");
  if (button) setRunMode(button.dataset.mode);
});
$("webToggle").addEventListener("click", () => setWeb(!state.web));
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
  state.queue.splice(Number(button.dataset.queue), 1);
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

document.querySelector(".bench-tabs").addEventListener("click", (event) => {
  const button = event.target.closest("[data-tab]");
  if (button) selectTab(button.dataset.tab);
});
$("benchToggle").addEventListener("click", () => setBenchOpen(!state.benchOpen));
$("benchClose").addEventListener("click", () => setBenchOpen(false));
$("filesRefresh").addEventListener("click", loadFiles);
$("previewClose").addEventListener("click", () => { $("filePreview").hidden = true; });
$("fileTree").addEventListener("click", (event) => {
  const button = event.target.closest(".file");
  if (button && !button.disabled) previewFile(button.dataset.path);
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
});
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
  let choice;
  try { choice = localStorage.getItem("zgent-theme") || "system"; } catch (error) { choice = "system"; }
  if (choice === "system") applyTheme(resolveTheme("system"), true);
});

/* ------------------------------------------------------------------ 启动 */
bindModelSwitch();
renderQuick();
renderAttachments();
renderQueue();
selectTab("plan");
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
boot();
