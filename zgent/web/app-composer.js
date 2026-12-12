/* Zgent · 输入区：附件、斜杠与 @ 引用、四个标准件、排队、流式对话与审批 */

/* ------------------------------------------------------------ 输入框基础 */
function resizeInput() {
  const input = $("input");
  if (!input) return;
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 220) + "px";
}

function readAcceptance() {
  const node = $("acceptInput");
  if (!node) return [];
  return node.value
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .slice(0, 20);
}

function syncAcceptCount() {
  const count = readAcceptance().length;
  const badge = $("acceptCount");
  if (badge) {
    badge.hidden = count === 0;
    badge.textContent = String(count);
  }
  const toggle = $("acceptToggle");
  if (toggle) toggle.classList.toggle("on", count > 0 || !$("acceptPanel").hidden);
  // 填了标准但没勾独立验收时，明确提示「本轮不会有逐条判定」，
  // 避免验收页一直空着被误认为功能失效。
  const verify = $("verifyToggle");
  const hint = $("acceptHint");
  if (hint) hint.hidden = !(count > 0 && verify && !verify.checked);
}

/* ---------------------------------------------------------- 四个标准件 */
function loadModePrefs(projectId) {
  const read = (name, fallback = "") => {
    try { return localStorage.getItem(modePrefKey(name, projectId)) || fallback; }
    catch (error) { return fallback; }
  };
  state.effort = read("effort");
  state.permission = read("permission");
  state.runMode = read("runMode");
  const web = read("web");
  state.web = web === "" ? null : web !== "off";
}

function modeLabel(items, value, fallback) {
  const found = (items || []).find((item) => item.value === value);
  return found ? found.label : fallback;
}

function renderPicker(menu, items, current, onPick) {
  if (!menu) return;
  const rows = (items || []).map((item) => `
    <button class="pick${item.value === current ? " on" : ""}" type="button" data-value="${escapeHtml(item.value)}"
      title="${escapeHtml(item.hint || item.label || "")}">
      <span class="pick-mark" aria-hidden="true">${item.value === current ? "✓" : ""}</span>
      <span class="pick-body">
        <span class="pick-title">${escapeHtml(item.label)}</span>
        ${item.hint ? `<span class="pick-hint">${escapeHtml(item.hint)}</span>` : ""}
      </span>
    </button>`).join("");
  menu.innerHTML = rows || `<div class="pick-empty">暂无可选项</div>`;
  menu.onclick = (event) => {
    const button = event.target.closest(".pick");
    if (!button) return;
    onPick(button.dataset.value);
    closePickers();
  };
}

function closePickers() {
  document.querySelectorAll(".picker").forEach((picker) => {
    picker.dataset.open = "false";
    const trigger = picker.querySelector(".picker-trigger");
    if (trigger) trigger.setAttribute("aria-expanded", "false");
    const menu = picker.querySelector(".picker-menu");
    if (menu) menu.hidden = true;
  });
}

function togglePicker(id) {
  const picker = $(id);
  if (!picker) return;
  const wasOpen = picker.dataset.open === "true";
  closePickers();
  if (wasOpen) return;
  picker.dataset.open = "true";
  const trigger = picker.querySelector(".picker-trigger");
  if (trigger) trigger.setAttribute("aria-expanded", "true");
  const menu = picker.querySelector(".picker-menu");
  if (menu) menu.hidden = false;
}

function setEffort(value) {
  state.effort = value;
  try { localStorage.setItem(modePrefKey("effort", state.project), value); } catch (error) { /* ignore */ }
  renderPickers();
}

function setPermission(value) {
  state.permission = value;
  try { localStorage.setItem(modePrefKey("permission", state.project), value); } catch (error) { /* ignore */ }
  renderPickers();
}

function setRunMode(value) {
  state.runMode = value;
  try { localStorage.setItem(modePrefKey("runMode", state.project), value); } catch (error) { /* ignore */ }
  renderPickers();
}

function setWeb(enabled) {
  state.web = Boolean(enabled);
  try { localStorage.setItem(modePrefKey("web", state.project), state.web ? "on" : "off"); } catch (error) { /* ignore */ }
  // 联网开关已从输入区撤掉（默认值在设置页），只留 /web 命令做临时切换，
  // 所以反馈走 toast 而不是按钮状态。
  toast(state.web ? "联网已开启" : "联网已关闭：不提供搜索与抓取工具");
}

function renderEffortSeg(efforts) {
  const box = $("mmEffort");
  if (!box) return;
  box.innerHTML = efforts.map((item) => `
    <button type="button" data-effort="${escapeHtml(item.value)}" aria-pressed="${item.value === state.effort}">${escapeHtml(item.label)}</button>`).join("");
}

function renderPickers() {
  const efforts = state.modes.efforts || [];
  const permissions = state.modes.permissions || [];
  renderEffortSeg(efforts);
  renderPicker($("permissionMenu"), permissions, state.permission, (value) => setPermission(value));
  const permissionLabel = $("permissionLabel");
  if (permissionLabel) permissionLabel.textContent = modeLabel(permissions, state.permission, "工作区内修改");
  document.querySelectorAll("#runMode button").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.mode === state.runMode));
  });
  const banner = $("modeBanner");
  if (banner) banner.hidden = state.runMode !== "plan";
  const composer = $("composer");
  if (composer) composer.dataset.mode = state.runMode;
}

async function loadModes() {
  try {
    const data = await apiGet("/api/modes");
    state.modes = {
      efforts: data.efforts || [],
      permissions: data.permissions || [],
      run_modes: data.run_modes || [],
      defaults: data.defaults || {},
    };
  } catch (error) { /* ignore */ }
  renderPickers();
}

function applyModeDefaults(defaults) {
  defaults = defaults || {};
  state.effort = state.effort || defaults.effort || "medium";
  state.permission = state.permission || defaults.permission || "smart";
  state.runMode = state.runMode || defaults.run_mode || "act";
  if (state.web === null || state.web === undefined) state.web = defaults.web !== false;
  renderPickers();
}

/* ------------------------------------------------------------------ 技能 */
function skillItems() {
  return [
    { value: "", label: "自动技能", hint: "由模型按任务内容自动挑一个能力包" },
    ...state.skillList.map((skill) => ({
      value: skill.name,
      label: skill.name,
      hint: skill.description || "",
    })),
  ];
}

function renderSkills(skills) {
  state.skillList = Array.isArray(skills) ? skills : [];
  renderPicker($("skillMenu"), skillItems(), state.skill, (value) => setSkill(value));
  updateSkillLabel();
}

function setSkill(name) {
  state.skill = name || "";
  try { localStorage.setItem("zgent.skill", state.skill); } catch { /* ignore */ }
  const chip = $("activeSkill");
  if (chip) {
    chip.textContent = state.skill || "自动技能";
    chip.className = `chip${state.skill ? " live" : ""}`;
  }
  const meta = $("skillNavMeta");
  if (meta) meta.textContent = state.skill || "自动";
  updateSkillLabel();
  renderPicker($("skillMenu"), skillItems(), state.skill, (value) => setSkill(value));
}

function updateSkillLabel() {
  const label = $("skillLabel");
  if (label) label.textContent = state.skill || "自动技能";
}

/* ------------------------------------------------------------------ 附件 */
function readAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("读取文件失败"));
    reader.onload = () => {
      const result = String(reader.result || "");
      const comma = result.indexOf(",");
      resolve(comma >= 0 ? result.slice(comma + 1) : result);
    };
    reader.readAsDataURL(file);
  });
}

async function uploadFile(file) {
  const content = await readAsBase64(file);
  const { response, data } = await apiPost("/api/upload", {
    name: file.name,
    content_base64: content,
  });
  if (!response.ok) throw new Error(data.error || "上传失败");
  return data;
}

async function addFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  for (const file of files) {
    if (state.attachments.length >= 10) {
      toast("一次最多附 10 个文件", "bad");
      break;
    }
    try {
      const uploaded = await uploadFile(file);
      state.attachments.push(uploaded);
      renderAttachments();
      logTrail("attachment", `附件 ${uploaded.name}（${formatBytes(uploaded.size)}）`);
    } catch (error) {
      toast(`${file.name}：${error.message}`, "bad");
    }
  }
}

function renderAttachments() {
  const box = $("attachList");
  if (!box) return;
  box.hidden = state.attachments.length === 0;
  box.innerHTML = state.attachments.map((item, position) => `
    <span class="attach">
      <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4.2 2.6h5l3.2 3.2v7.6H4.2z"></path><path d="M9 2.8v3h3"></path></svg>
      <span class="attach-name" title="${escapeHtml(item.path)}">${escapeHtml(item.name)}</span>
      ${item.kind && item.kind !== "text" ? `<span class="attach-kind">${item.kind === "image" ? "图片" : "二进制"}</span>` : ""}
      <span class="attach-size">${formatBytes(item.size)}</span>
      <button type="button" class="attach-x" data-attach="${position}" aria-label="移除附件">×</button>
    </span>`).join("");
}

/* ------------------------------------------------------ 斜杠命令与 @ 引用 */
const SLASH_COMMANDS = [
  { name: "/plan", hint: "切到计划模式：只调研、不动手", run: () => setRunMode("plan") },
  { name: "/act", hint: "切到执行模式：可以写文件、跑命令", run: () => setRunMode("act") },
  { name: "/web", hint: "打开或关闭联网搜索", run: () => setWeb(!state.web) },
  { name: "/new", hint: "新建任务", run: () => newTask() },
  { name: "/bench", hint: "展开或收起工作台", run: () => setBenchOpen(!state.benchOpen) },
  { name: "/export", hint: "导出当前任务为 Markdown", run: () => exportSession() },
  { name: "/clear", hint: "清空输入框", run: () => { $("input").value = ""; resizeInput(); } },
];

const inlineMenu = { el: null, items: [], cursor: 0, pick: null };

function closeInlineMenu() {
  if (inlineMenu.el) inlineMenu.el.hidden = true;
  inlineMenu.el = null;
  inlineMenu.items = [];
  inlineMenu.cursor = 0;
}

function openInlineMenu(el, items, pick) {
  if (!items.length) { closeInlineMenu(); return; }
  inlineMenu.el = el;
  inlineMenu.items = items;
  inlineMenu.cursor = 0;
  inlineMenu.pick = pick;
  el.hidden = false;
  el.onclick = (event) => {
    const button = event.target.closest("[data-pos]");
    if (!button) return;
    const item = inlineMenu.items[Number(button.dataset.pos)];
    const handler = inlineMenu.pick;
    closeInlineMenu();
    if (item && handler) handler(item);
  };
  renderInlineMenu();
}

function renderInlineMenu() {
  const el = inlineMenu.el;
  if (!el) return;
  el.innerHTML = inlineMenu.items.map((item, position) => `
    <button type="button" class="menu-item${position === inlineMenu.cursor ? " on" : ""}" data-pos="${position}">
      <span class="menu-title">${escapeHtml(item.title)}</span>
      <span class="menu-hint">${escapeHtml(item.hint || "")}</span>
    </button>`).join("");
}

/* 返回 true 表示按键已被菜单吃掉。 */
function inlineMenuKey(event) {
  if (!inlineMenu.el) return false;
  if (event.key === "ArrowDown") {
    event.preventDefault();
    inlineMenu.cursor = (inlineMenu.cursor + 1) % inlineMenu.items.length;
    renderInlineMenu();
    return true;
  }
  if (event.key === "ArrowUp") {
    event.preventDefault();
    inlineMenu.cursor = (inlineMenu.cursor - 1 + inlineMenu.items.length) % inlineMenu.items.length;
    renderInlineMenu();
    return true;
  }
  if (event.key === "Enter") {
    event.preventDefault();
    const item = inlineMenu.items[inlineMenu.cursor];
    closeInlineMenu();
    if (item && inlineMenu.pick) inlineMenu.pick(item);
    return true;
  }
  if (event.key === "Escape") {
    event.preventDefault();
    closeInlineMenu();
    return true;
  }
  return false;
}

function currentToken(input) {
  const caret = input.selectionStart ?? input.value.length;
  const before = input.value.slice(0, caret);
  const match = before.match(/(?:^|\s)([@/][^\s]*)$/);
  return match ? { token: match[1], start: caret - match[1].length, caret } : null;
}

function syncInlineMenus() {
  const input = $("input");
  const token = currentToken(input);
  if (!token) { closeInlineMenu(); return; }

  if (token.token.startsWith("/") && token.start === 0) {
    const query = token.token.toLowerCase();
    const items = SLASH_COMMANDS
      .filter((command) => command.name.startsWith(query))
      .map((command) => ({ title: command.name, hint: command.hint, command }));
    openInlineMenu($("slashMenu"), items, (item) => {
      input.value = input.value.slice(0, token.start) + input.value.slice(token.caret);
      input.value = input.value.trim();
      resizeInput();
      item.command.run();
    });
    return;
  }

  if (token.token.startsWith("@")) {
    const query = token.token.slice(1).toLowerCase();
    const items = state.files
      .filter((entry) => entry.type === "file"
        && (!query || entry.path.toLowerCase().includes(query)))
      .slice(0, 12)
      .map((entry) => ({ title: entry.path, hint: formatBytes(entry.size), path: entry.path }));
    if (!items.length) {
      if (!state.files.length) loadFiles().then(syncInlineMenus);
      closeInlineMenu();
      return;
    }
    openInlineMenu($("mentionMenu"), items, (item) => {
      input.value = `${input.value.slice(0, token.start)}@${item.path} ${input.value.slice(token.caret)}`;
      input.focus();
      resizeInput();
    });
    return;
  }

  closeInlineMenu();
}

/* ------------------------------------------------------------------ 排队 */
/* 队列按会话隔离：A 会话在生成时排的消息，不会跑到切过去的 B 会话里。 */
function queueEntry(key = runKey()) {
  let entry = state.queues.get(key);
  if (!entry) {
    entry = { project: state.project, session: state.session, items: [] };
    state.queues.set(key, entry);
  }
  return entry;
}

function currentQueue() {
  const entry = state.queues.get(runKey());
  return entry ? entry.items : [];
}

function renderQueue() {
  const box = $("queue");
  const items = $("queueItems");
  if (!box || !items) return;
  const queue = currentQueue();
  box.hidden = queue.length === 0;
  items.innerHTML = queue.map((text, position) => `
    <span class="queue-item">
      <span class="queue-text">${escapeHtml(text)}</span>
      <button type="button" class="attach-x" data-queue="${position}" aria-label="移出队列">×</button>
    </span>`).join("");
}

function enqueue(text, key = runKey()) {
  queueEntry(key).items.push(text);
  renderQueue();
  toast("正在生成，已加入本会话队列；要立即引导请按 Ctrl+Enter", "");
}

function flushQueue(key = runKey()) {
  const entry = state.queues.get(key);
  if (!entry || !entry.items.length) return;
  // 同一会话已有任务在跑时不抢跑，等它结束再来。
  if (state.runs.has(key) || state.remoteRuns.has(key)) return;
  const next = entry.items.shift();
  renderQueue();
  send(next, { project: entry.project, session: entry.session });
}

/* 运行中插话：不动当前流，投递进该会话 Agent 的收件箱，下一步生效。
   与排队不同——排队要等整轮结束，插话只等当前这一步。 */
async function steerInput() {
  const input = $("input");
  if (!input) return;
  const message = input.value.trim();
  if (!message || !state.session) return;
  // 任务刚好结束：按普通消息发送，别让引导落空。
  if (!sessionRunning(state.session, state.project)) {
    input.value = "";
    resizeInput();
    send(message);
    return;
  }
  try {
    const { response, data } = await apiPost("/api/steer", {
      session: state.session,
      text: message,
    });
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    input.value = "";
    resizeInput();
    toast("引导已提交，将在下一步生效", "good");
    logTrail("steer", `插入引导：${message.slice(0, 120)}`);
    const run = state.runs.get(runKey());
    if (run && runVisible(run) && run.wrap && run.wrap.isConnected) {
      noticeLine(run.tools, "引导已提交，等待下一步生效…");
    }
  } catch (error) {
    toast("插话失败：" + error.message, "bad");
  }
}

/* ------------------------------------------------------------------ 快捷 */
const QUICK_TASKS = [
  { label: "调研报告", prompt: "帮我调研一个主题，交叉核对来源，整理成带结论的对比表，写到工作区的 report.md" },
  { label: "写小工具", prompt: "在工作区写一个 Python 命令行小工具：读取 CSV，输出每列的缺失率与类型统计，并附使用说明和自测脚本" },
  { label: "读懂代码", prompt: "读一遍这个项目的入口与核心模块，给我一张调用关系图和一份「从哪里改起」的建议" },
  { label: "数据分析", prompt: "把这份数据先做质量检查，再给出三个可验证的结论，每条都附上支撑数字" },
  { label: "整理文档", prompt: "把下面这段内容整理成结构清晰的 Markdown 文档，保留所有事实和数字，不要添油加醋" },
  { label: "跑测试", prompt: "把项目里的测试跑一遍，失败的用例逐个定位原因并给出修复方案" },
];

function renderQuick() {
  const box = $("quick");
  if (!box) return;
  box.innerHTML = QUICK_TASKS.map((task, position) => `
    <button type="button" class="quick-chip" data-quick="${position}">${escapeHtml(task.label)}</button>`).join("");
}

/* ---------------------------------------------------------- 计划悬浮条 */
function syncDock() {
  const dock = $("todoDock");
  if (!dock) return;
  const todos = state.todos;
  if (!todos || !todos.items || !todos.items.length || dock.dataset.dismissed === "true") {
    dock.hidden = true;
    return;
  }
  dock.hidden = false;
  const current = todos.items.find((item) => item.status === "in_progress")
    || todos.items.find((item) => item.status !== "completed")
    || todos.items[todos.items.length - 1];
  const text = $("todoDockText");
  if (text) {
    text.textContent = `计划 ${todos.completed}/${todos.total}` +
      (current ? ` · ${current.content}` : "");
  }
  const fill = $("todoDockFill");
  if (fill) {
    fill.style.width = `${todos.total ? Math.round((todos.completed / todos.total) * 100) : 0}%`;
  }
}

/* ------------------------------------------------------------ 工具与审批 */
function addToolChip(container, data, registry, silent = false) {
  const chip = document.createElement("div");
  chip.className = "tool";
  chip.dataset.open = "false";
  chip.dataset.state = "running";
  chip.innerHTML = `
    <button class="tool-head" type="button" aria-expanded="false">
      <span class="tool-dot"></span>
      <span class="tool-name">${escapeHtml(data.name || "tool")}</span>
      <span class="tool-args">${escapeHtml(data.arguments || "{}")}</span>
      <span class="tool-time"></span>
      <svg class="tool-chev" viewBox="0 0 10 10" aria-hidden="true">
        <path d="M3.4 1.8L7 5l-3.6 3.2" fill="none" stroke="currentColor" stroke-width="1.4"
          stroke-linecap="round" stroke-linejoin="round"></path>
      </svg>
    </button>
    <div class="tool-body">运行中…</div>`;

  const head = chip.querySelector(".tool-head");
  head.addEventListener("click", () => {
    const open = chip.dataset.open === "true";
    chip.dataset.open = String(!open);
    head.setAttribute("aria-expanded", String(!open));
  });

  container.appendChild(chip);
  registry.set(data.id, { chip, start: performance.now() });
  if (!silent) logCall(data.id, data.name, data.arguments);
  scrollDown();
  return chip;
}

function finishTool(entry, output) {
  const { chip, start } = entry;
  const elapsed = (performance.now() - start) / 1000;
  const text = output || "(空)";
  chip.dataset.state = /^error|失败|错误/i.test(text.slice(0, 40)) ? "error" : "done";
  chip.querySelector(".tool-body").textContent = text;
  chip.querySelector(".tool-time").textContent = elapsed >= 0.1 ? `${elapsed.toFixed(1)}s` : "";
}

function addApprovalCard(container, data) {
  const card = document.createElement("div");
  card.className = "approval";
  card.dataset.id = data.id;
  card.innerHTML = `
    <div class="approval-head">
      <span class="approval-badge">需要批准</span>
      <span class="approval-name">${escapeHtml(data.name)}</span>
    </div>
    <pre class="approval-args">${escapeHtml(data.arguments || "{}")}</pre>
    <div class="approval-actions">
      <button type="button" class="btn primary" data-approve="true">批准执行 <kbd>Enter</kbd></button>
      <button type="button" class="btn ghost" data-approve="false">拒绝 <kbd>Esc</kbd></button>
    </div>`;
  container.appendChild(card);
  state.pending.set(data.id, card);
  scrollDown();
  selectTab("tools");
  return card;
}

async function resolveApproval(card, approved) {
  if (!card || card.dataset.done === "true") return;
  card.dataset.done = "true";
  const buttons = [...card.querySelectorAll("button")];
  buttons.forEach((button) => { button.disabled = true; });
  try {
    const { response, data } = await apiPost(
      `/api/approvals/${encodeURIComponent(card.dataset.id)}`, { approved }
    );
    // 审批可能已经超时或随任务一起被收口：必须把失败显式还给用户，
    // 否则按钮永久禁用，卡片看起来就像「点了没反应」。
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  } catch (error) {
    card.dataset.done = "false";
    buttons.forEach((button) => { button.disabled = false; });
    toast("审批提交失败：" + error.message, "bad");
  }
}

function markApproval(card, approved, reason = "") {
  if (!card) return;
  state.pending.delete(card.dataset.id);
  card.dataset.state = approved ? "approved" : "denied";
  const closed = approved ? "已批准"
    : reason === "timeout" ? "已超时"
    : reason === "cancelled" ? "已取消"
    : "已拒绝";
  const badge = card.querySelector(".approval-badge");
  if (badge) badge.textContent = closed;
  const result = approved ? "已批准"
    : reason === "timeout" ? "等待超时，已自动拒绝"
    : reason === "cancelled" ? "任务已停止，审批作废"
    : "已拒绝，未执行";
  card.querySelector(".approval-actions").innerHTML =
    `<span class="approval-result">${result}</span>`;
}

function pendingApprovalCard() {
  // 只响应当前页面里可见的审批卡：后台会话的待批准项切回去再处理。
  for (const card of state.pending.values()) {
    if (document.contains(card)) return card;
  }
  return null;
}

/* -------------------------------------------------------------- 事件处理 */
function ensureReasoning(wrap) {
  let box = wrap.querySelector(".reasoning");
  if (box) return box;
  box = document.createElement("details");
  box.className = "reasoning";
  box.innerHTML = `
    <summary>
      <svg class="reasoning-chev" viewBox="0 0 10 10" aria-hidden="true"><path d="M3.4 1.8L7 5l-3.6 3.2" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"></path></svg>
      <span class="reasoning-label">思考过程</span>
      <span class="reasoning-time"></span>
    </summary>
    <div class="reasoning-body"></div>`;
  const body = wrap.querySelector(".body");
  wrap.insertBefore(box, body);
  return box;
}

function noticeLine(container, text) {
  const line = document.createElement("div");
  line.className = "notice";
  line.textContent = text;
  container.appendChild(line);
  scrollDown();
  return line;
}

function handleEvent(event, context) {
  const data = event.data || {};
  // 后台会话的事件只进它自己的气泡，不污染当前正在看的会话面板。
  const visible = typeof context.visible === "function" ? context.visible() : true;
  const log = (kind, text, extra) => {
    if (visible) logTrail(kind, text, extra);
  };
  if (event.type === "turn_start") {
    if (visible) setPerf({ ttft: 0, tps: 0 });
    log("turn", "开始本轮");
    return;
  }
  if (event.type === "intent") {
    if (visible) renderIntent(data);
    const reading = data.reading || {};
    if (visible && data.status === "ready" && reading.summary) {
      log("intent", `意图：${reading.summary}`);
    }
    return;
  }
  if (event.type === "turn_end") {
    if (!visible) return;
    const usage = data.usage || {};
    const seconds = state.perf.startedAt ? (performance.now() - state.perf.startedAt) / 1000 : 0;
    const completion = Number(usage.completion_tokens || 0);
    setPerf({ tps: seconds > 0.4 && completion ? completion / seconds : 0 });
    log("turn", `本轮结束${completion ? `，输出约 ${completion} token` : ""}`);
    return;
  }
  if (event.type === "reasoning_delta") {
    context.reasoning(data.text || "");
    return;
  }
  if (event.type === "text_delta") {
    context.append(data.text || "");
    return;
  }
  if (event.type === "tool_call") {
    addToolChip(context.tools, data, context.registry, !visible);
    log("tool", `调用 ${data.name || "tool"}`, data.arguments || "");
    return;
  }
  if (event.type === "tool_result") {
    const entry = context.registry.get(data.id);
    if (entry) finishTool(entry, data.output);
    if (visible) finishCall(data.id, data.output);
    log("result", `${data.name || "工具"} 返回`, String(data.output || "").slice(0, 400));
    scrollDown();
    return;
  }
  if (event.type === "steer_applied") {
    noticeLine(context.tools, `已插入引导：${String(data.text || "").slice(0, 120)}`);
    log("steer", "引导已生效");
    return;
  }
  if (event.type === "approval_required") {
    // 审批卡挂在本次运行的工具容器里：先确保气泡真的在文档上，
    // 否则卡片会生成在一个脱离 DOM 的 div 里——界面看不到、键盘也响应不了，
    // 只能等服务器超时，表现就是「卡死」。
    if (visible) mountRunBubble(context.run);
    context.approvals.set(data.id, addApprovalCard(context.tools, data));
    if (visible) {
      selectTab("tools");
    } else {
      toast("另一个会话需要你批准工具调用，切回去处理", "bad");
    }
    log("approval", `等待批准：${data.name || ""}`);
    return;
  }
  if (event.type === "approval_resolved") {
    markApproval(context.approvals.get(data.id), Boolean(data.approved), data.reason || "");
    log("approval", data.approved ? "已批准" : "已拒绝");
    return;
  }
  if (event.type === "todo_updated") {
    if (visible) {
      setTodos(data);
      selectTab("plan");
    }
    log("plan", `计划更新：${data.completed || 0}/${data.total || 0}`);
    return;
  }
  if (event.type === "workspace_changed") {
    if (visible && state.tab === "files") loadFiles();
    log("workspace", "工作区有改动");
    return;
  }
  if (event.type === "skill_selected") {
    noticeLine(context.tools, `自动选择能力包：${data.name || ""}（${Number(data.score || 0).toFixed(2)}）`);
    log("skill", `自动选择 ${data.name || ""}`);
    return;
  }
  if (event.type === "verification") {
    if (visible) pushChecks(data);
    const failed = (data.checks || []).filter((item) => !item.passed);
    noticeLine(context.tools, data.passed
      ? "验收通过"
      : `验收未通过${failed.length ? `：${failed.map((item) => item.name).join("、")}` : ""}`);
    log("verify", data.passed ? "验收通过" : "验收未通过");
    return;
  }
  if (event.type === "repair_started") {
    noticeLine(context.tools, `开始修复 ${data.attempt || 0}/${data.max_repairs || 0}`);
    log("repair", `修复 ${data.attempt || 0}/${data.max_repairs || 0}`);
    return;
  }
  if (event.type === "usage") {
    if (visible) setUsage(data);
    return;
  }
  if (event.type === "context_compacted") {
    const dropped = Number(data.dropped_messages || 0);
    const kept = Number(data.kept_tokens || 0);
    const reason = data.reason === "provider_context_error" ? "（模型报上下文超限，重试前压缩）" : "";
    noticeLine(context.tools, dropped
      ? `上下文已压缩${reason}：丢弃 ${dropped} 条早期历史，保留约 ${kept} token`
      : `上下文已压缩${reason}：旧工具输出已裁剪，保留约 ${kept} token`);
    log("context", "上下文已压缩");
    return;
  }
  if (event.type === "run_truncated") {
    if (context.run) context.run.truncated = true;
    log("error", "输出被截断，可点「继续生成」接着写");
    return;
  }
  if (event.type === "error") {
    if (context.run) context.run.failed = true;
    const box = document.createElement("div");
    box.className = "error-box";
    box.textContent = data.message || "未知错误";
    context.tools.appendChild(box);
    log("error", data.message || "未知错误");
    scrollDown();
    return;
  }
  if (event.type === "run_cancelled") {
    noticeLine(context.tools, "已停止本轮任务。");
    log("turn", "本轮被取消");
    return;
  }
  if (event.type === "notice") {
    noticeLine(context.tools, data.message || "");
    log("notice", data.message || "");
  }
}

/* ------------------------------------------------------------------ 发送 */
function setBusy(busy) {
  const button = $("send");
  if (button) {
    button.classList.toggle("stop", busy);
    button.type = busy ? "button" : "submit";
    button.setAttribute("aria-label", busy ? "停止生成" : "发送");
    button.innerHTML = busy
      ? '<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="4.8" y="4.8" width="6.4" height="6.4" rx="1.4"></rect></svg>'
      : '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 13V3.6M4.2 7.2 8 3.4l3.8 3.8"></path></svg>';
  }
  const dot = $("stageDot");
  if (dot) dot.dataset.state = busy ? "busy" : "idle";
  const hint = $("composerHint");
  if (hint) {
    hint.innerHTML = busy
      ? "<kbd>Esc</kbd> 停止 · Enter 排队 · <kbd>Ctrl</kbd>+<kbd>Enter</kbd> 插话引导"
      : "<kbd>Enter</kbd> 发送 · <kbd>Shift</kbd>+<kbd>Enter</kbd> 换行 · <kbd>/</kbd> 命令";
  }
  const composer = $("composer");
  if (composer) composer.dataset.busy = busy ? "true" : "false";
}

/* 后台会话的实时气泡：切走再切回时复用同一个工具容器，
   已经出现的工具卡片与审批卡不会丢。 */
function runVisible(run) {
  return run.project === state.project && run.session === state.session;
}

function mountRunBubble(run) {
  if (!runVisible(run)) return null;
  if (run.wrap && run.wrap.isConnected) return run.wrap;

  const wrap = document.createElement("article");
  wrap.className = "msg assistant";
  wrap.dataset.run = run.key;

  const meta = document.createElement("div");
  meta.className = "msg-meta";
  meta.innerHTML = `<span class="who">Zgent</span><span class="status">${run.done ? "" : "生成中…"}</span>`;
  const status = meta.querySelector(".status");

  const body = document.createElement("div");
  body.className = run.done ? "body prose" : "body streaming prose";
  const textNode = document.createElement("span");
  textNode.textContent = run.raw;
  body.appendChild(textNode);
  if (!run.done) {
    const caret = document.createElement("span");
    caret.className = "caret";
    body.appendChild(caret);
    run.caret = caret;
  }

  if (!run.actions) {
    run.actions = document.createElement("div");
    run.actions.className = "msg-actions";
  }

  wrap.append(meta, run.tools, body, run.actions);
  if (run.reasoningRaw) {
    const box = ensureReasoning(wrap);
    box.querySelector(".reasoning-body").textContent = run.reasoningRaw;
  }
  thread().appendChild(wrap);
  run.wrap = wrap;
  run.body = body;
  run.textNode = textNode;
  run.status = status;

  if (!run.record) {
    run.record = { role: "assistant", content: run.raw, index: null, end: null, raw: run.raw, wrap };
  }
  if (!state.messages.includes(run.record)) state.messages.push(run.record);
  run.record.wrap = wrap;
  syncThreadEmpty();
  scrollDown(true);
  return wrap;
}

function finalizeRun(run, aborted = false, failed = false) {
  run.done = true;
  if (run.caret) {
    run.caret.remove();
    run.caret = null;
  }
  if (!run.wrap || !run.wrap.isConnected) {
    // 后台结束：内容已由服务端落盘，回到该会话时 bootstrap 会给出完整消息。
    if (run.record) {
      run.record.content = run.raw;
      run.record.raw = run.raw;
    }
    return;
  }
  if (run.body) {
    run.body.classList.remove("streaming");
    run.body.classList.add("prose");
    if (run.raw) {
      run.body.innerHTML = renderMarkdown(run.raw);
      if (aborted) {
        const flag = document.createElement("span");
        flag.className = "stopped";
        flag.textContent = "已停止生成";
        run.body.appendChild(flag);
      }
    } else if (aborted) {
      run.body.innerHTML = `<span class="stopped">已停止生成</span>`;
    } else {
      run.body.innerHTML = `<span style="color:var(--ink-4)">（本轮没有文本输出）</span>`;
    }
  }
  if (run.status) {
    run.status.remove();
    run.status = null;
  }
  const reasoningBox = run.wrap.querySelector(".reasoning");
  if (reasoningBox && run.reasoningStartedAt) {
    const seconds = (performance.now() - run.reasoningStartedAt) / 1000;
    const label = reasoningBox.querySelector(".reasoning-time");
    if (label) label.textContent = `已思考 ${seconds.toFixed(1)} 秒`;
  }
  if (run.actions) {
    run.actions.innerHTML = "";
    run.actions.dataset.ready = "false";
    const record = run.record || {
      role: "assistant", content: run.raw, index: null, raw: run.raw, wrap: run.wrap,
    };
    record.content = run.raw;
    record.raw = run.raw;
    record.wrap = run.wrap;
    run.record = record;
    run.wrap.dataset.raw = run.raw;
    fillMessageActions(run.actions, record);
    if (run.rejected) {
      // 服务端还没落盘，原样重发即可；气泡已经在，不用再画一条用户消息。
      run.actions.appendChild(actionButton("重试", "重新发送这条消息", () => {
        send(run.prompt, { project: run.project, session: run.session }, {
          resend: true,
          attachments: run.attachments,
        });
      }));
    } else if (aborted || failed || run.truncated) {
      run.actions.appendChild(actionButton("继续生成", "从中断处继续", () => {
        send("继续刚才中断的输出，从停下的地方接着写，不要重复已经写过的内容。", {
          project: run.project,
          session: run.session,
        });
      }));
    }
  }
  scrollDown();
}

/* options.resend：这条消息的气泡已经画过了（重试场景），别再画一遍。
   options.attachments：重试时沿用上一轮已经上传好的附件，不必重新选。 */
async function send(text, target = null, options = {}) {
  const message = String(text || "").trim();
  if (!message) return;
  const projectId = (target && target.project) || state.project;
  const sessionId = (target && target.session) || state.session;
  if (!sessionId) { toast("请先新建一个会话", "bad"); return; }
  const key = runKey(projectId, sessionId);
  const visible = projectId === state.project && sessionId === state.session;

  // 同一会话本地正在生成 -> 排队；其他页面正在生成 -> 不排死队，直接说明原因。
  if (state.runs.has(key)) { enqueue(message, key); return; }
  if (state.remoteRuns.has(key)) {
    toast("该会话正在其他页面生成，请等它结束或点「停止」", "bad");
    return;
  }
  if (visible) closeInlineMenu();

  const attachments = options.attachments
    ? options.attachments.slice()
    : (visible ? state.attachments.slice() : []);
  if (visible) {
    if (!options.attachments) {
      state.attachments = [];
      renderAttachments();
    }
    if (!options.resend) addMessage("user", message);
    if (state.messages.filter((item) => item.role === "user").length === 1) {
      setStageTitle(sessionTitleFrom([{ role: "user", content: message }]));
    }
    resetRunPanels();
    // 轨迹不清空：它是这段对话的时间线，每轮清空就断片了。
    // 轮次边界由 turn_start 写下的「开始本轮」标记，切会话时才清。
    resetIntent();
  }

  const acceptance = visible ? readAcceptance() : [];
  const verify = visible && $("verifyToggle").checked && acceptance.length > 0;

  const tools = document.createElement("div");
  tools.className = "tools";
  const run = {
    key,
    project: projectId,
    session: sessionId,
    prompt: message,
    attachments,
    raw: "",
    reasoningRaw: "",
    reasoningStartedAt: 0,
    tools,
    actions: null,
    record: null,
    wrap: null,
    body: null,
    textNode: null,
    status: null,
    caret: null,
    done: false,
    failed: false,
    // rejected：请求根本没被服务端接受（网络断开、4xx/5xx），服务端一行都没落盘。
    // 这种情况下「继续生成」是句胡话——没有「刚才的输出」可接，只有原样重发才对。
    rejected: false,
    truncated: false,
    controller: new AbortController(),
  };
  state.runs.set(key, run);
  renderProjects();
  if (visible) {
    mountRunBubble(run);
    syncBusyState();
  }
  if (visible) state.perf = { ttft: 0, tps: 0, startedAt: performance.now() };

  let raw = "";
  const registry = new Map();
  const approvals = new Map();
  const context = {
    tools,
    registry,
    approvals,
    run,
    visible: () => runVisible(run),
    append(delta) {
      if (!delta) return;
      if (visible && !state.perf.ttft) setPerf({ ttft: performance.now() - state.perf.startedAt });
      raw += delta;
      run.raw = raw;
      if (!runVisible(run)) return;
      const wrap = mountRunBubble(run);
      if (!wrap) return;
      run.textNode.textContent = raw;
      if (run.status) run.status.remove();
      scrollDown();
    },
    reasoning(delta) {
      if (!delta) return;
      run.reasoningRaw += delta;
      if (!runVisible(run)) return;
      if (!run.reasoningStartedAt) {
        run.reasoningStartedAt = performance.now();
        logTrail("reasoning", "开始思考");
      }
      const wrap = mountRunBubble(run);
      if (!wrap) return;
      const box = ensureReasoning(wrap);
      box.querySelector(".reasoning-body").textContent = run.reasoningRaw;
      if (run.status) run.status.textContent = "思考中…";
      scrollDown();
    },
  };

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        project: projectId,
        text: message,
        session: sessionId,
        skill: state.skill,
        acceptance,
        verify,
        effort: state.effort,
        permission: state.permission,
        run_mode: state.runMode,
        web: state.web,
        attachments,
      }),
      signal: run.controller.signal,
    });
    if (!response.ok || !response.body) {
      let detail = "";
      try {
        const data = await response.json();
        detail = data.error || "";
      } catch (error) { /* 非 JSON 错误页 */ }
      throw new Error(detail || ("HTTP " + response.status));
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
      let index;
      while ((index = buffer.indexOf("\n\n")) >= 0) {
        const chunk = buffer.slice(0, index);
        buffer = buffer.slice(index + 2);
        if (!chunk.startsWith("data:")) continue;
        const payload = chunk.slice(5).trim();
        if (!payload) continue;
        try {
          handleEvent(JSON.parse(payload), context);
        } catch (error) {
          console.warn("bad event", payload);
        }
      }
    }
  } catch (error) {
    if (error.name === "AbortError") {
      run.aborted = true;
    } else {
      run.failed = true;
      run.rejected = true;
      const box = document.createElement("div");
      box.className = "error-box";
      box.textContent = "请求失败：" + error.message;
      tools.appendChild(box);
      if (runVisible(run)) logTrail("error", "请求失败：" + error.message);
    }
  } finally {
    finalizeRun(run, Boolean(run.aborted), Boolean(run.failed));
    // 流结束时还没答复的审批（停止 / 断流）：卡片要收口成「已取消」，
    // 不能留在界面上当一张点不动的僵尸卡。只动这一轮自己的卡片。
    for (const [id, card] of approvals) {
      if (state.pending.has(id)) markApproval(card, false, "cancelled");
    }
    state.runs.delete(key);
    if (runVisible(run)) syncBusyState();
    loadHistory();
    if (runVisible(run)) await syncMessageIndexes();
    flushQueue(key);
  }
}

async function stop() {
  const run = activeRun();
  const sessionId = state.session;
  if (run) run.controller.abort();
  if (sessionId) {
    try {
      await apiPost("/api/cancel", { session: sessionId, project: state.project });
    } catch (error) { /* 后端没在跑也没关系 */ }
  }
  const key = runKey();
  if (state.remoteRuns.has(key)) {
    state.remoteRuns.delete(key);
    syncBusyState();
  }
}

/* ------------------------------------------------------------------ 模型 */
const RECENT_KEY = "zgent.recent-models";
let modelData = null;
let modelMenuOpen = false;

function setModelLabel(model, provider = "", workspace = "") {
  const label = model || "未配置";
  const node = $("modelLabel");
  if (node) node.textContent = label;
  const trigger = $("modelTrigger");
  if (trigger) trigger.title = `当前模型：${label}${workspace ? ` · ${workspace}` : ""}\n点击切换`;
  const dot = $("modelDot");
  if (dot) dot.className = `model-dot${provider === "mock" || provider === "offline" ? " off" : ""}`;
  const current = $("mmCurrent");
  if (current) current.textContent = `当前 · ${label}`;
}

function readRecent() {
  try {
    const value = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
    return Array.isArray(value) ? value.slice(0, 8) : [];
  } catch (error) {
    return [];
  }
}

function rememberModel(entry) {
  if (!entry?.model) return;
  const list = readRecent().filter((item) =>
    !(item.model === entry.model && item.base_url === entry.base_url));
  list.unshift({ ...entry, at: Date.now() });
  try { localStorage.setItem(RECENT_KEY, JSON.stringify(list.slice(0, 8))); } catch (error) { /* ignore */ }
}

function shortHost(baseUrl) {
  try { return new URL(baseUrl).host; } catch (error) { return baseUrl || ""; }
}

function sameUrl(left, right) {
  return String(left || "").replace(/\/+$/, "") === String(right || "").replace(/\/+$/, "");
}

function modelRow({ title, subtitle, tag, current, kind, value, extra }) {
  const payload = escapeHtml(JSON.stringify({ kind, value, extra }));
  return `<button class="mm-item" type="button" data-model="${payload}" aria-current="${current ? "true" : "false"}">
    <span class="mm-mark">${current ? "✓" : ""}</span>
    <span class="mm-body"><span class="mm-title">${escapeHtml(title)}</span><span class="mm-sub">${escapeHtml(subtitle || "")}</span></span>
    ${tag ? `<span class="mm-tag">${escapeHtml(tag)}</span>` : ""}
  </button>`;
}

function renderModelList() {
  if (!modelData?.settings) return;
  const { settings, test } = modelData;
  const query = $("mmSearch").value.trim().toLowerCase();
  const currentModel = settings.model || "";
  const host = shortHost(settings.base_url);
  const models = test.ok && Array.isArray(test.models) ? test.models : [];
  const rows = [];

  if (models.length) {
    const matched = models.filter((name) => String(name).toLowerCase().includes(query));
    if (matched.length) {
      rows.push(`<div class="mm-group">当前服务 · ${escapeHtml(host || settings.provider)}</div>`);
      matched.forEach((name) => rows.push(modelRow({
        title: name, subtitle: `${settings.provider} · ${host}`, tag: "模型",
        current: name === currentModel, kind: "model", value: name,
      })));
    }
  }

  const recent = readRecent().filter((item) =>
    (!item.base_url || sameUrl(item.base_url, settings.base_url))
    && String(item.model || "").toLowerCase().includes(query));
  if (recent.length) {
    rows.push(`<div class="mm-group">最近使用</div>`);
    recent.forEach((item) => rows.push(modelRow({
      title: item.model, subtitle: shortHost(item.base_url) || item.provider || "同当前服务",
      tag: "最近", current: item.model === currentModel, kind: "recent", value: item.model, extra: item,
    })));
  }

  const presets = (settings.presets || []).filter((preset) => {
    const text = `${preset.name} ${preset.id} ${preset.model} ${preset.note}`.toLowerCase();
    return !query || text.includes(query);
  });
  if (presets.length) {
    rows.push(`<div class="mm-group">切换服务</div>`);
    presets.forEach((preset) => rows.push(modelRow({
      title: preset.name, subtitle: preset.model || preset.note, tag: preset.group,
      current: preset.provider === settings.provider
        && sameUrl(preset.base_url, settings.base_url)
        && preset.model === currentModel,
      kind: "preset", value: preset.id, extra: preset,
    })));
  }

  const exact = models.some((name) => String(name).toLowerCase() === query)
    || recent.some((item) => String(item.model || "").toLowerCase() === query);
  if (query && !exact) {
    const custom = $("mmSearch").value.trim();
    rows.push(`<div class="mm-group">自定义</div>`);
    rows.push(modelRow({
      title: custom, subtitle: `在当前服务 ${host || ""} 使用这个模型名`, tag: "使用",
      kind: "custom", value: custom,
    }));
  }

  if (!rows.length) rows.push(`<div class="mm-empty">没有匹配的模型，去「全部设置」里手动填写。</div>`);
  $("mmList").innerHTML = rows.join("");
}

function openModelMenu() {
  const menu = $("modelMenu");
  if (!menu) return;
  menu.hidden = false;
  modelMenuOpen = true;
  $("mmSettings").href = settingsUrl();
  $("modelTrigger").setAttribute("aria-expanded", "true");
  $("mmStatus").textContent = "正在读取配置…";
  $("mmList").innerHTML = `<div class="mm-loading">正在读取配置…</div>`;
  $("mmSearch").value = "";

  apiGet("/api/settings").then((settings) => {
    modelData = { settings, test: { ok: false, models: [] } };
    renderModelList();
    $("mmStatus").textContent = "正在拉取模型列表…";
    return apiPost("/api/settings/test").then(({ data }) => data);
  }).then((test) => {
    if (!modelData) return;
    modelData.test = test && test.ok ? test : { ok: false, models: [] };
    renderModelList();
    $("mmStatus").textContent = modelData.test.models.length
      ? `服务响应 ${test.latency_ms ?? 0} ms`
      : (test?.error ? "服务暂不可用，可切换预设" : "切换后立即生效");
  }).catch((error) => {
    $("mmList").innerHTML = `<div class="mm-empty">读取配置失败：${escapeHtml(error.message)}</div>`;
    $("mmStatus").textContent = "请检查服务";
  });
  setTimeout(() => $("mmSearch").focus(), 0);
}

function closeModelMenu() {
  const menu = $("modelMenu");
  if (menu) menu.hidden = true;
  modelMenuOpen = false;
  const trigger = $("modelTrigger");
  if (trigger) trigger.setAttribute("aria-expanded", "false");
}

/* 预设里写的是示例模型名（例如 local-model），直接套用会把真实 ID 覆盖掉。
   切换到任何 OpenAI 兼容服务前先探测 /models，优先用服务实际提供的模型。 */
async function discoverModel(candidate) {
  try {
    const { data } = await apiPost("/api/settings/test", candidate);
    const models = data.ok && Array.isArray(data.models) ? data.models : [];
    if (!models.length) return { model: "", models: [], error: data.error || "" };
    const preferred = candidate.model && models.find(
      (name) => String(name) === candidate.model
      || String(name).split("/").pop() === String(candidate.model).split("/").pop()
    );
    return { model: preferred || models[0], models, error: "" };
  } catch (error) {
    return { model: "", models: [], error: error.message };
  }
}

async function applyModelChoice(raw) {
  let choice;
  try { choice = JSON.parse(raw); } catch (error) { return; }
  const settings = modelData?.settings || {};
  const preset = choice.kind === "preset" ? (choice.extra || {}) : null;
  let payload;
  let label;
  let discovered = null;

  if (preset) {
    label = preset.name;
    if (preset.provider === "mock" || preset.provider === "offline") {
      payload = { provider: preset.provider, model: "mock" };
    } else if (/^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])/i.test(preset.base_url || "")) {
      payload = {
        provider: "openai", base_url: preset.base_url,
        model: preset.model, api_key: preset.api_key || "local",
      };
      discovered = await discoverModel(payload);
      if (discovered.model) payload.model = discovered.model;
    } else if (settings.api_key_set && sameUrl(settings.base_url, preset.base_url)) {
      payload = { provider: "openai", base_url: preset.base_url, model: preset.model };
      discovered = await discoverModel(payload);
      if (discovered.model) payload.model = discovered.model;
    } else {
      toast(`${preset.name} 需要单独填 API Key，已打开设置`, "bad");
      closeModelMenu();
      setTimeout(() => {
        openSettingsModal({ preset: preset.id });
      }, 500);
      return;
    }
    if (discovered && !discovered.model) {
      toast(`没能从 ${preset.name} 读到模型列表，请在设置里手动填写模型名`, "bad");
      closeModelMenu();
      setTimeout(() => {
        openSettingsModal({ preset: preset.id });
      }, 500);
      return;
    }
  } else {
    payload = { model: choice.value };
    label = choice.value;
  }

  const button = Array.from($("mmList").querySelectorAll("[data-model]"))
    .find((node) => node.dataset.model === raw);
  if (button) button.disabled = true;
  $("mmStatus").textContent = `正在切换到 ${label}…`;
  try {
    const { response, data } = await apiPost("/api/settings", payload);
    if (!response.ok || !data.saved) throw new Error(data.error || "切换失败");
    setModelLabel(data.model, data.provider, data.workspace);
    rememberModel({ model: data.model, base_url: data.base_url, provider: data.provider });
    try { localStorage.setItem("zgent-settings-rev", String(Date.now())); } catch (error) { /* ignore */ }
    const note = discovered && discovered.model !== preset?.model
      ? "（自动识别服务模型）" : "";
    toast(`已切换到 ${data.model}${note}`, "good");
    closeModelMenu();
  } catch (error) {
    $("mmStatus").textContent = error.message;
    toast(error.message, "bad");
    if (button) button.disabled = false;
  }
}

function bindModelSwitch() {
  const trigger = $("modelTrigger");
  if (!trigger) return;
  trigger.addEventListener("click", (event) => {
    event.stopPropagation();
    if (modelMenuOpen) closeModelMenu(); else openModelMenu();
  });
  $("mmClose").addEventListener("click", closeModelMenu);
  $("mmSearch").addEventListener("input", renderModelList);
  $("mmList").addEventListener("click", (event) => {
    const row = event.target.closest("[data-model]");
    if (row && !row.disabled) applyModelChoice(row.dataset.model);
  });
  document.addEventListener("pointerdown", (event) => {
    if (modelMenuOpen && !$("modelSwitch").contains(event.target)) closeModelMenu();
  });
}
