/* Zgent · 核心：状态、接口、Markdown、消息渲染、主题与提示 */
const state = {
  session: null,
  project: "",
  projects: [],
  skill: "",
  skillList: [],
  busy: false,
  remoteRun: false,
  controller: null,
  history: [],
  sessionGroups: [],
  messages: [],
  tab: "intent",
  benchOpen: false,
  railCollapsed: false,
  todos: null,
  intent: null,
  intentRule: null,
  calls: [],
  checks: [],
  trail: [],
  catalog: [],
  files: [],
  filesTruncated: false,
  selectedFile: "",
  previewProject: "",
  agentRoot: "",
  needsWorkspace: true,
  usage: null,
  modes: { efforts: [], permissions: [], run_modes: [], defaults: {} },
  effort: "medium",
  permission: "smart",
  runMode: "act",
  web: true,
  attachments: [],
  queue: [],
  pending: new Map(),
  contextUsed: 0,
  contextBudget: 12000,
  perf: { ttft: 0, tps: 0, startedAt: 0 },
};

const $ = (id) => document.getElementById(id);

/* ------------------------------------------------------- api 与工作区寻址 */
const PROJECT_KEY = "zgent.project";

function sessionKey(projectId) {
  return `zgent.session.${projectId || "default"}`;
}

function modePrefKey(name, projectId) {
  return `zgent.${name}.${projectId || "default"}`;
}

function apiUrl(path, params = {}, projectId = state.project) {
  const url = new URL(path, location.origin);
  if (projectId) url.searchParams.set("project", projectId);
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") url.searchParams.set(key, value);
  });
  return url.pathname + url.search;
}

async function apiGet(path, params) {
  const response = await fetch(apiUrl(path, params));
  return response.json();
}

async function apiPost(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ project: state.project, ...(body || {}) }),
  });
  let data = {};
  try { data = await response.json(); } catch (error) { data = {}; }
  return { response, data };
}

function settingsUrl(extra) {
  const url = new URL("/settings", location.origin);
  if (state.project) url.searchParams.set("project", state.project);
  if (extra) url.searchParams.set(extra.key, extra.value);
  return url.pathname + url.search;
}

/* ------------------------------------------------------------------ helpers */
function escapeHtml(text) {
  return String(text ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function thread() {
  return $("thread");
}

function scrollDown(force = false) {
  const box = $("messages");
  if (!box) return;
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 160;
  if (force || nearBottom) box.scrollTop = box.scrollHeight;
  const button = $("scrollBottom");
  if (button) button.hidden = nearBottom;
}

function formatBytes(size) {
  if (!size) return "";
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1048576).toFixed(1)} MB`;
}

function formatTokens(value) {
  const number = Number(value || 0);
  if (number >= 1000000) return `${(number / 1000000).toFixed(1)}M`;
  if (number >= 1000) return `${(number / 1000).toFixed(number >= 10000 ? 0 : 1)}k`;
  return String(Math.round(number));
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    try { document.execCommand("copy"); } catch { /* ignore */ }
    area.remove();
    return false;
  }
}

function toast(message, kind = "") {
  const node = document.createElement("div");
  node.className = `toast ${kind}`.trim();
  node.textContent = message;
  $("toastHost").appendChild(node);
  setTimeout(() => node.remove(), 3200);
}

/* ------------------------------------------------------------- markdown */
function inlineMd(text) {
  const codes = [];
  let out = String(text).replace(/`([^`\n]+)`/g, (_, code) => {
    codes.push(code);
    return `\u0000${codes.length - 1}\u0000`;
  });
  out = escapeHtml(out);
  out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/(^|[\s（(：:，,。])__([^_]+)__(?=$|[\s）)，,。；;：:！!？?])/g, "$1<strong>$2</strong>");
  out = out.replace(/(^|[\s（(：:，,。])\*([^*\n]+)\*(?=$|[\s）)，,。；;：:！!？?])/g, "$1<em>$2</em>");
  out = out.replace(/~~([^~]+)~~/g, "<del>$1</del>");
  out = out.replace(/\u0000(\d+)\u0000/g, (_, index) => `<code>${escapeHtml(codes[Number(index)])}</code>`);
  return out;
}

function codeBlock(body, lang) {
  return `<div class="code-block">
    <div class="code-head"><span>${escapeHtml(lang || "text")}</span>
      <button type="button" data-copy-code>复制</button></div>
    <pre><code>${escapeHtml(body)}</code></pre>
  </div>`;
}

function splitRow(line) {
  let text = line.trim();
  if (text.startsWith("|")) text = text.slice(1);
  if (text.endsWith("|")) text = text.slice(0, -1);
  return text.split("|").map((cell) => cell.trim());
}

function isTableSep(line) {
  return /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(line || "");
}

function renderMarkdown(source) {
  const lines = String(source ?? "").replace(/\r\n?/g, "\n").split("\n");
  const html = [];
  let i = 0;

  const startsBlock = (line, index) =>
    /^\s*```/.test(line) ||
    /^\s*(#{1,6})\s+/.test(line) ||
    /^\s*>\s?/.test(line) ||
    /^\s*[-*+]\s+/.test(line) ||
    /^\s*\d+[.)]\s+/.test(line) ||
    /^\s*([-*_])\1{2,}\s*$/.test(line) ||
    (line.includes("|") && isTableSep(lines[index + 1]));

  while (i < lines.length) {
    const line = lines[i];

    const fence = line.match(/^\s*```(.*)$/);
    if (fence) {
      const lang = fence[1].trim();
      const buffer = [];
      i += 1;
      while (i < lines.length && !/^\s*```/.test(lines[i])) { buffer.push(lines[i]); i += 1; }
      i += 1;
      html.push(codeBlock(buffer.join("\n"), lang));
      continue;
    }

    if (!line.trim()) { i += 1; continue; }

    if (/^\s*([-*_])\1{2,}\s*$/.test(line)) { html.push("<hr>"); i += 1; continue; }

    const heading = line.match(/^\s*(#{1,6})\s+(.*)$/);
    if (heading) {
      const level = Math.min(heading[1].length, 4);
      html.push(`<h${level}>${inlineMd(heading[2].trim())}</h${level}>`);
      i += 1;
      continue;
    }

    if (/^\s*>\s?/.test(line)) {
      const buffer = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        buffer.push(lines[i].replace(/^\s*>\s?/, ""));
        i += 1;
      }
      html.push(`<blockquote>${renderMarkdown(buffer.join("\n"))}</blockquote>`);
      continue;
    }

    if (line.includes("|") && isTableSep(lines[i + 1])) {
      const head = splitRow(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        rows.push(splitRow(lines[i]));
        i += 1;
      }
      html.push(`<div class="table-scroll"><table><thead><tr>${
        head.map((cell) => `<th>${inlineMd(cell)}</th>`).join("")
      }</tr></thead><tbody>${
        rows.map((row) => `<tr>${row.map((cell) => `<td>${inlineMd(cell)}</td>`).join("")}</tr>`).join("")
      }</tbody></table></div>`);
      continue;
    }

    if (/^\s*[-*+]\s+/.test(line) || /^\s*\d+[.)]\s+/.test(line)) {
      const ordered = /^\s*\d+[.)]\s+/.test(line);
      const pattern = ordered ? /^\s*\d+[.)]\s+(.*)$/ : /^\s*[-*+]\s+(.*)$/;
      const items = [];
      while (i < lines.length) {
        const match = lines[i].match(pattern);
        if (match) { items.push(match[1]); i += 1; continue; }
        if (items.length && /^\s{2,}\S/.test(lines[i]) && !startsBlock(lines[i], i)) {
          items[items.length - 1] += " " + lines[i].trim();
          i += 1;
          continue;
        }
        break;
      }
      const tag = ordered ? "ol" : "ul";
      html.push(`<${tag}>${items.map((item) => `<li>${inlineMd(item)}</li>`).join("")}</${tag}>`);
      continue;
    }

    const paragraph = [];
    while (i < lines.length && lines[i].trim() && !startsBlock(lines[i], i)) {
      paragraph.push(lines[i]);
      i += 1;
    }
    if (paragraph.length) html.push(`<p>${paragraph.map(inlineMd).join("<br>")}</p>`);
    else i += 1;
  }

  return html.join("");
}

/* ------------------------------------------------------------- 空态与标题 */
function setEmptyState(empty) {
  const app = document.querySelector(".app");
  if (app) app.dataset.empty = empty ? "true" : "false";
}

function setStageTitle(title, running = false) {
  const node = $("viewTitle");
  if (node) node.textContent = title || "新会话";
  const dot = $("stageDot");
  if (dot) dot.dataset.state = running ? "busy" : "idle";
}

function syncThreadEmpty() {
  setEmptyState(!thread().children.length);
}

/* ------------------------------------------------------------- 消息渲染 */
function quoteIntoInput(text) {
  const snippet = String(text || "").trim().split("\n").slice(0, 4).join("\n").slice(0, 400);
  if (!snippet) return;
  const quoted = snippet.split("\n").map((line) => `> ${line}`).join("\n");
  const input = $("input");
  input.value = input.value ? `${input.value}\n${quoted}\n` : `${quoted}\n`;
  input.focus();
  resizeInput();
}

function actionButton(label, title, handler) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "icon-btn";
  button.textContent = label;
  button.title = title;
  button.addEventListener("click", handler);
  return button;
}

/* 每条消息底部一行操作：复制、引用，助手消息多一个「重新生成」，
   用户消息多一个「编辑重发」，两者都能在新对话里分支。 */
function fillMessageActions(actions, record) {
  if (!actions || actions.dataset.ready === "true") return;
  actions.dataset.ready = "true";
  const getText = () => record.raw || record.content || "";
  const flash = (button, text) => {
    const original = button.textContent;
    button.textContent = text;
    setTimeout(() => { button.textContent = original; }, 1200);
  };

  actions.appendChild(actionButton("复制", "复制原文", async (event) => {
    const button = event.currentTarget;
    await copyText(getText());
    flash(button, "已复制");
  }));
  actions.appendChild(actionButton("引用", "引用到输入框", () => quoteIntoInput(getText())));

  if (record.role === "assistant") {
    actions.appendChild(actionButton("重新生成", "丢掉这条回复及之后的内容，重新生成", () => {
      regenerate(record);
    }));
  } else {
    actions.appendChild(actionButton("编辑重发", "改写这条消息并重新发送", () => {
      startEdit(record);
    }));
  }

  if (record.index !== undefined && record.index !== null) {
    actions.appendChild(actionButton("分支", "从这里开一个新对话，原对话保持不动", () => {
      forkFrom(record);
    }));
  }
}

function addMessage(role, content, index, end) {
  const wrap = document.createElement("article");
  wrap.className = `msg ${role}`;
  if (index !== undefined && index !== null) wrap.dataset.index = String(index);
  if (end !== undefined && end !== null) wrap.dataset.end = String(end);

  const record = { role, content, index, end, raw: content, wrap };
  state.messages.push(record);

  if (role === "assistant") {
    const meta = document.createElement("div");
    meta.className = "msg-meta";
    meta.innerHTML = `<span class="who">Zgent</span>`;
    wrap.appendChild(meta);
  }

  const body = document.createElement("div");
  body.className = role === "assistant" ? "body prose" : "body";
  if (role === "assistant") body.innerHTML = renderMarkdown(content);
  else body.textContent = content;
  wrap.appendChild(body);

  const actions = document.createElement("div");
  actions.className = "msg-actions";
  fillMessageActions(actions, record);
  wrap.appendChild(actions);

  wrap.dataset.raw = content;
  thread().appendChild(wrap);
  syncThreadEmpty();
  scrollDown(true);
  return record;
}

function clearThread() {
  thread().innerHTML = "";
  state.messages = [];
  syncThreadEmpty();
}

/* 一轮可能落盘多条助手消息（工具调用 + 终稿），前端把它们合成一个气泡；
   索引成组记录：start 用于重新生成，end 用于分支。 */
function groupMessages(messages) {
  const groups = [];
  (messages || []).forEach((message) => {
    const last = groups[groups.length - 1];
    if (message.role === "assistant" && last && last.role === "assistant") {
      last.content += message.content ? `${last.content ? "\n\n" : ""}${message.content}` : "";
      last.end = message.index;
      return;
    }
    groups.push({
      role: message.role,
      content: message.content,
      index: message.index,
      end: message.index,
    });
  });
  return groups;
}

function renderMessages(messages) {
  clearThread();
  groupMessages(messages).forEach((group) => {
    addMessage(group.role, group.content, group.index, group.end);
  });
  if (!thread().children.length) setEmptyState(true);
  scrollDown(true);
}

function lastUserMessageBefore(index) {
  const target = Number(index);
  for (let i = state.messages.length - 1; i >= 0; i -= 1) {
    const item = state.messages[i];
    if (item.role === "user" && (Number.isNaN(target) || Number(item.index) < target)) return item;
  }
  return null;
}

/* ------------------------------------------------------------------ 轨迹 */
function logTrail(kind, text, extra) {
  state.trail.push({ kind, text: String(text || ""), extra: extra || "", at: new Date() });
  if (state.trail.length > 400) state.trail.shift();
  renderTrail();
}

function resetTrail() {
  state.trail = [];
  renderTrail();
}

/* ------------------------------------------------- 上下文、用量与速度 */
function setContext(used, budget) {
  state.contextUsed = Number(used || 0);
  if (budget) state.contextBudget = Number(budget);
  const fill = $("ctxFill");
  const text = $("ctxText");
  const meter = $("ctxMeter");
  if (!fill || !text || !meter) return;
  const limit = Number(state.contextBudget || 0);
  const percent = limit ? Math.min(100, Math.round((state.contextUsed / limit) * 100)) : 0;
  fill.style.width = `${percent}%`;
  fill.dataset.level = percent >= 90 ? "hot" : percent >= 70 ? "warm" : "ok";
  text.textContent = `${formatTokens(state.contextUsed)}/${formatTokens(limit)}`;
  meter.title = `上下文占用 ${percent}%：约 ${state.contextUsed} / ${limit} token（本地估算）\n预算可在「设置 → 运行参数 → 上下文预算」调整`;
  const arc = $("ctxArc");
  if (arc) {
    const circumference = 2 * Math.PI * 8;
    arc.style.strokeDasharray = `${(circumference * percent) / 100} ${circumference}`;
    arc.dataset.level = fill.dataset.level;
  }
}

const CTX_PRESETS = [6144, 12288, 24576, 32768, 65536, 131072];

/* 上下文预算的就地调整：点左下角徽标展开，改完直接存进项目设置，
   不必为改一个数字跳到设置页再跳回来。 */
function syncCtxPop() {
  const box = $("ctxPresets");
  if (!box) return;
  const current = Number(state.contextBudget || 0);
  box.innerHTML = CTX_PRESETS.map((value) => `
    <button type="button" data-ctx="${value}" aria-pressed="${value === current}">${formatTokens(value)}</button>`).join("");
  const now = $("ctxPopNow");
  if (now) {
    const percent = current ? Math.min(100, Math.round((state.contextUsed / current) * 100)) : 0;
    now.textContent = `${formatTokens(state.contextUsed)} / ${formatTokens(current)} · ${percent}%`;
  }
  const input = $("ctxInput");
  if (input) input.value = current || "";
  const note = $("ctxPopNote");
  if (note) note.textContent = "预算不是模型窗口上限：设太小会频繁压缩历史，设太大会请求超限。";
}

function toggleCtxPop(open) {
  const pop = $("ctxPop");
  if (!pop) return;
  const next = open === undefined ? pop.hidden : Boolean(open);
  pop.hidden = !next;
  if (next) syncCtxPop();
}

async function saveCtxBudget() {
  const value = Math.round(Number($("ctxInput")?.value));
  if (!Number.isFinite(value) || value < 512 || value > 1000000) {
    toast("预算需要在 512–1000000 之间", "bad");
    return;
  }
  const { response, data } = await apiPost("/api/settings", { context_tokens: value });
  if (!response.ok) {
    toast(data?.error || "保存失败", "bad");
    return;
  }
  setContext(state.contextUsed, value);
  toggleCtxPop(false);
  toast(`上下文预算已设为 ${formatTokens(value)}`);
}

function setPerf(patch) {
  state.perf = { ...state.perf, ...patch };
  const node = $("ctxPerf");
  if (!node) return;
  const parts = [];
  if (state.perf.ttft) parts.push(`首字 ${(state.perf.ttft / 1000).toFixed(1)}s`);
  if (state.perf.tps) parts.push(`${Math.round(state.perf.tps)} tok/s`);
  node.textContent = parts.join(" · ");
  node.title = parts.join(" · ");
}

function setUsage(data) {
  if (!data) return;
  state.usage = data;
  const chip = $("usageChip");
  if (chip) {
    const total = Number(data.total_tokens || 0);
    if (!total) {
      chip.hidden = true;
    } else {
      const mark = data.estimated ? "≈" : "";
      chip.hidden = false;
      chip.textContent = `${mark}${total.toLocaleString()} token`;
      chip.title =
        `本会话累计用量：输入 ${Number(data.prompt_tokens || 0).toLocaleString()} / ` +
        `输出 ${Number(data.completion_tokens || 0).toLocaleString()}` +
        (data.estimated ? "（服务未回报用量，按本地估算）" : "");
    }
  }
  if (data.context_tokens !== undefined) {
    setContext(data.context_tokens, data.context_budget);
  }
}

/* ------------------------------------------------------------------ 主题 */
function resolveTheme(value) {
  if (value === "dark" || value === "light") return value;
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function applyTheme(theme, persist = true) {
  document.documentElement.dataset.theme = theme;
  if (persist) {
    try { localStorage.setItem("zgent-theme", theme); } catch (error) { /* storage unavailable */ }
  }
}

function applyChatFontSize(size) {
  const value = Math.max(12, Math.min(24, Number(size) || 15));
  document.documentElement.style.setProperty("--chat-font-size", `${value}px`);
}
