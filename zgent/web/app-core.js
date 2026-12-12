/* Zgent · 核心：状态、接口、Markdown、消息渲染、主题与提示 */
const state = {
  session: null,
  project: "",
  projects: [],
  skill: "",
  skillList: [],
  // busy/remoteRun 只是「当前会话」的派生状态；真正的运行态按会话存在 runs 里。
  busy: false,
  remoteRun: false,
  runs: new Map(),
  remoteRuns: new Set(),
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
  queues: new Map(),
  pending: new Map(),
  contextUsed: 0,
  contextBudget: 12000,
  perf: { ttft: 0, tps: 0, startedAt: 0 },
};

const $ = (id) => document.getElementById(id);

/* ------------------------------------------------- 按会话隔离的运行态
   一个会话在生成时，其他会话仍可切换、新建、发送。运行态以
   「工作区::会话」为键存放，busy 只是当前视图的派生值。 */
function runKey(projectId = state.project, sessionId = state.session) {
  return `${projectId || ""}::${sessionId || ""}`;
}

function activeRun() {
  if (!state.session) return null;
  return state.runs.get(runKey()) || null;
}

function sessionRunning(sessionId, projectId = state.project) {
  if (!sessionId) return false;
  const key = runKey(projectId, sessionId);
  return state.runs.has(key) || state.remoteRuns.has(key);
}

function projectRunning(projectId) {
  const prefix = `${projectId || ""}::`;
  for (const key of state.runs.keys()) {
    if (key.startsWith(prefix)) return true;
  }
  for (const key of state.remoteRuns) {
    if (key.startsWith(prefix)) return true;
  }
  return false;
}

/* 把当前会话的运行状态同步到输入区按钮与提示。 */
function syncBusyState() {
  state.busy = sessionRunning(state.session, state.project);
  state.remoteRun = Boolean(state.session) && state.remoteRuns.has(runKey());
  setBusy(state.busy);
}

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
    // 旧内核里 execCommand 也可能抛错或直接返回 false，两种都要如实报出去。
    let copied = false;
    try { copied = document.execCommand("copy"); } catch { /* ignore */ }
    area.remove();
    return copied;
  }
}

const TOAST_MAX = 4;

function toast(message, kind = "") {
  const host = $("toastHost");
  if (!host) return;
  // 同一条消息连着弹（连点、重复失败）时只留一条，否则会叠成一摞盖住内容。
  const last = host.lastElementChild;
  if (last && last.dataset.message === message && last.dataset.kind === kind) {
    clearTimeout(Number(last.dataset.timer));
    last.dataset.timer = String(setTimeout(() => last.remove(), 3200));
    return;
  }
  while (host.children.length >= TOAST_MAX) host.firstElementChild.remove();
  const node = document.createElement("div");
  node.className = `toast ${kind}`.trim();
  node.textContent = message;
  node.dataset.message = message;
  node.dataset.kind = kind;
  host.appendChild(node);
  node.dataset.timer = String(setTimeout(() => node.remove(), 3200));
}

/* ------------------------------------------------------------ 首屏粒子 */
/* 一片缓慢漂移的星座：节点之间靠近了就连一根发丝线，偶尔有节点吐一圈信号环。
   只在对话为空的首页跑，有消息就停掉——正文压在会动的背景上很难读。 */
const chatParticles = {
  canvas: null,
  ctx: null,
  nodes: [],
  rings: [],
  width: 0,
  height: 0,
  dpr: 1,
  raf: 0,
  running: false,
  reduced: false,
  palette: { rgb: "88, 101, 242", glow: "124, 92, 255", strength: 1 },
  pointer: { x: -9999, y: -9999, active: false },
  nextRingAt: 0,
  observer: null,
};

/* 主题色写成 "r, g, b" 三元组存在 CSS 变量里，切换主题时重读一遍即可。 */
function readParticlePalette() {
  const style = getComputedStyle(document.documentElement);
  const read = (name, fallback) => (style.getPropertyValue(name) || "").trim() || fallback;
  chatParticles.palette = {
    rgb: read("--particle-rgb", "88, 101, 242"),
    glow: read("--particle-glow-rgb", "124, 92, 255"),
    strength: Number(read("--particle-strength", "1")) || 1,
  };
}

function particleTargetCount(width, height) {
  // 面积决定密度，再夹在一个区间里：太稀看不出星座，太密会糊成一片噪点。
  return Math.max(28, Math.min(92, Math.round((width * height) / 15000)));
}

function seedParticles() {
  const { width, height, nodes } = chatParticles;
  const want = particleTargetCount(width, height);
  while (nodes.length < want) {
    nodes.push({
      x: Math.random() * width,
      y: Math.random() * height,
      vx: (Math.random() - 0.5) * 0.26,
      vy: (Math.random() - 0.5) * 0.26,
      r: 0.9 + Math.random() * 1.6,
      a: 0.28 + Math.random() * 0.5,
      phase: Math.random() * Math.PI * 2,
      big: Math.random() < 0.13,
    });
  }
  if (nodes.length > want) nodes.length = want;
}

function resizeParticles() {
  const p = chatParticles;
  if (!p.canvas) return;
  const box = p.canvas.getBoundingClientRect();
  const width = Math.round(box.width);
  const height = Math.round(box.height);
  if (!width || !height) return;
  // 高分屏按物理像素画，否则线条和圆点会糊。
  p.dpr = Math.min(window.devicePixelRatio || 1, 2);
  p.width = width;
  p.height = height;
  p.canvas.width = Math.round(width * p.dpr);
  p.canvas.height = Math.round(height * p.dpr);
  p.ctx.setTransform(p.dpr, 0, 0, p.dpr, 0, 0);
  seedParticles();
}

function stepParticles() {
  const p = chatParticles;
  const { width, height, nodes, rings, pointer } = p;
  for (const node of nodes) {
    node.x += node.vx;
    node.y += node.vy;
    if (node.x < -24) node.x = width + 24; else if (node.x > width + 24) node.x = -24;
    if (node.y < -24) node.y = height + 24; else if (node.y > height + 24) node.y = -24;
    // 指针靠近时轻轻吸过去：让背景对「有人在用」这件事有反应。
    if (pointer.active) {
      const dx = pointer.x - node.x;
      const dy = pointer.y - node.y;
      const distSq = dx * dx + dy * dy;
      if (distSq < 40000 && distSq > 1) {
        const dist = Math.sqrt(distSq);
        const pull = (1 - dist / 200) * 0.16;
        node.x += (dx / dist) * pull;
        node.y += (dy / dist) * pull;
      }
    }
  }
  for (let i = rings.length - 1; i >= 0; i--) {
    rings[i].r += 0.72;
    if (rings[i].r >= rings[i].max) rings.splice(i, 1);
  }
}

function drawParticles(now) {
  const p = chatParticles;
  const { ctx, width, height, nodes, rings, palette } = p;
  ctx.clearRect(0, 0, width, height);

  // 连线按透明度分 5 档批量描边：一条 stroke 画几百条线，比逐条设样式快一个量级。
  const linkDist = Math.min(150, Math.max(96, width / 9));
  const buckets = [[], [], [], [], []];
  for (let i = 0; i < nodes.length; i++) {
    const a = nodes[i];
    for (let j = i + 1; j < nodes.length; j++) {
      const b = nodes[j];
      const dx = a.x - b.x;
      const dy = a.y - b.y;
      const distSq = dx * dx + dy * dy;
      if (distSq > linkDist * linkDist) continue;
      const level = Math.min(4, Math.floor((1 - Math.sqrt(distSq) / linkDist) * 5));
      buckets[level].push(a.x, a.y, b.x, b.y);
    }
  }
  const alphas = [0.05, 0.09, 0.14, 0.2, 0.27];
  ctx.lineWidth = 1;
  for (let level = 0; level < buckets.length; level++) {
    const segments = buckets[level];
    if (!segments.length) continue;
    ctx.strokeStyle = `rgba(${palette.rgb}, ${(alphas[level] * palette.strength).toFixed(3)})`;
    ctx.beginPath();
    for (let i = 0; i < segments.length; i += 4) {
      ctx.moveTo(segments[i], segments[i + 1]);
      ctx.lineTo(segments[i + 2], segments[i + 3]);
    }
    ctx.stroke();
  }

  // 信号环
  for (const ring of rings) {
    const life = 1 - ring.r / ring.max;
    ctx.strokeStyle = `rgba(${palette.glow}, ${(life * 0.42 * palette.strength).toFixed(3)})`;
    ctx.beginPath();
    ctx.arc(ring.x, ring.y, ring.r, 0, Math.PI * 2);
    ctx.stroke();
  }

  // 节点：大节点额外带一圈辉光
  for (const node of nodes) {
    const twinkle = 0.72 + 0.28 * Math.sin(now / 880 + node.phase);
    const alpha = node.a * twinkle * palette.strength;
    if (node.big) {
      const radius = node.r * 6.5;
      const glow = ctx.createRadialGradient(node.x, node.y, 0, node.x, node.y, radius);
      glow.addColorStop(0, `rgba(${palette.glow}, ${(alpha * 0.5).toFixed(3)})`);
      glow.addColorStop(1, `rgba(${palette.glow}, 0)`);
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(node.x, node.y, radius, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.fillStyle = `rgba(${palette.rgb}, ${alpha.toFixed(3)})`;
    ctx.beginPath();
    ctx.arc(node.x, node.y, node.r, 0, Math.PI * 2);
    ctx.fill();
  }
}

function tickParticles(now) {
  const p = chatParticles;
  if (!p.running) return;
  // 隔几秒让一个随机大节点吐一圈信号环
  if (now >= p.nextRingAt) {
    const hosts = p.nodes.filter((node) => node.big);
    if (hosts.length) {
      const host = hosts[Math.floor(Math.random() * hosts.length)];
      p.rings.push({ x: host.x, y: host.y, r: 2, max: 42 + Math.random() * 44 });
    }
    p.nextRingAt = now + 1800 + Math.random() * 2200;
  }
  stepParticles();
  drawParticles(now);
  p.raf = requestAnimationFrame(tickParticles);
}

function startChatParticles() {
  const p = chatParticles;
  if (!p.canvas || p.running) return;
  readParticlePalette();
  resizeParticles();
  p.running = true;
  p.nextRingAt = performance.now() + 1200;
  if (p.reduced) {
    // 开了「减少动态效果」：只画一帧静止的，不启动动画循环。
    drawParticles(performance.now());
    return;
  }
  p.raf = requestAnimationFrame(tickParticles);
}

function stopChatParticles() {
  const p = chatParticles;
  if (p.raf) cancelAnimationFrame(p.raf);
  p.raf = 0;
  p.running = false;
  p.rings = [];
  if (p.ctx) p.ctx.clearRect(0, 0, p.width, p.height);
}

/* 有消息 / 没选工作区 / 登录卡挡住时都该停掉，别在看不见的地方空烧 CPU。 */
function syncChatParticles() {
  const p = chatParticles;
  if (!p.canvas) return;
  const app = document.querySelector(".app");
  const gate = $("authGate");
  const wanted = Boolean(app)
    && app.dataset.empty === "true"
    && app.dataset.workspace !== "none"
    && Boolean(gate && gate.hidden);
  if (wanted && !p.running) startChatParticles();
  else if (!wanted && p.running) stopChatParticles();
}

function initChatParticles() {
  const p = chatParticles;
  p.canvas = $("chatParticles");
  if (!p.canvas) return;
  p.ctx = p.canvas.getContext("2d");
  if (!p.ctx) { p.canvas = null; return; }
  p.reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  if (typeof ResizeObserver === "function") {
    p.observer = new ResizeObserver(() => {
      if (!p.running) return;
      resizeParticles();
      if (p.reduced) drawParticles(performance.now());
    });
    p.observer.observe(p.canvas);
  }

  window.matchMedia("(prefers-reduced-motion: reduce)").addEventListener("change", (event) => {
    p.reduced = event.matches;
    if (!p.running) return;
    stopChatParticles();
    startChatParticles();
  });

  // 切主题只影响取色，重读一遍即可，不用重启循环。
  new MutationObserver(() => {
    if (!p.running) return;
    readParticlePalette();
    if (p.reduced) drawParticles(performance.now());
  }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  // 标签页切到后台时停掉，回来再续上。
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      if (p.raf) cancelAnimationFrame(p.raf);
      p.raf = 0;
    } else if (p.running && !p.reduced && !p.raf) {
      p.raf = requestAnimationFrame(tickParticles);
    }
  });

  // 指针位置只记最近一次，粒子自己算引力。
  const track = (event) => {
    const box = p.canvas.getBoundingClientRect();
    p.pointer.x = event.clientX - box.left;
    p.pointer.y = event.clientY - box.top;
    p.pointer.active = true;
  };
  window.addEventListener("pointermove", track, { passive: true });
  window.addEventListener("pointerleave", () => { p.pointer.active = false; });

  syncChatParticles();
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
      html.push(`<${tag}>${items.map((item) => {
        // 任务清单是 Agent 输出的常见形态，渲染成真正的勾选框而不是吞掉方括号。
        const task = ordered ? null : /^\[([ xX])\]\s+([\s\S]*)$/.exec(item);
        if (task) {
          const done = task[1].toLowerCase() === "x";
          return `<li class="task${done ? " done" : ""}"><span class="task-box" aria-hidden="true"></span>${inlineMd(task[2])}</li>`;
        }
        return `<li>${inlineMd(item)}</li>`;
      }).join("")}</${tag}>`);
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
  syncChatParticles();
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
