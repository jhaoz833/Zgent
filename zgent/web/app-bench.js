/* ==========================================================================
   Zgent · 工作台：计划、工具、文件、验收、轨迹
   ========================================================================== */

function selectTab(tab) {
  state.tab = tab;
  document.querySelectorAll(".bench-tabs button").forEach((button) => {
    const active = button.dataset.tab === tab;
    button.setAttribute("aria-selected", String(active));
    // roving tabindex：整组页签只占一个 Tab 站位，组内用方向键移动。
    button.tabIndex = active ? 0 : -1;
  });
  document.querySelectorAll(".bench-pane").forEach((pane) => {
    pane.hidden = pane.dataset.pane !== tab;
  });
  if (tab === "files") loadFiles();
}

/* 方向键 / Home / End 在页签组内移动并直接激活，行为和原生 tablist 一致。 */
function bindBenchTabs() {
  const tabs = [...document.querySelectorAll(".bench-tabs button")];
  if (!tabs.length) return;
  tabs.forEach((button, index) => {
    button.addEventListener("click", () => selectTab(button.dataset.tab));
    button.addEventListener("keydown", (event) => {
      let next = null;
      if (event.key === "ArrowRight" || event.key === "ArrowDown") next = (index + 1) % tabs.length;
      else if (event.key === "ArrowLeft" || event.key === "ArrowUp") next = (index - 1 + tabs.length) % tabs.length;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = tabs.length - 1;
      if (next === null) return;
      event.preventDefault();
      selectTab(tabs[next].dataset.tab);
      tabs[next].focus();
    });
  });
  const scrim = $("benchScrim");
  if (scrim) scrim.addEventListener("click", () => setBenchOpen(false));
}

function setBenchOpen(open) {
  const wasOpen = Boolean(state.benchOpen);
  state.benchOpen = Boolean(open);
  const app = document.querySelector(".app");
  if (app) app.dataset.bench = state.benchOpen ? "open" : "closed";
  const toggle = $("benchToggle");
  if (toggle) toggle.setAttribute("aria-pressed", String(state.benchOpen));
  try { localStorage.setItem("zgent.bench", state.benchOpen ? "open" : "closed"); } catch { /* ignore */ }
  if (state.benchOpen && state.tab === "files") loadFiles();
  // 窄屏下面板是浮层，收起后把焦点还给打开它的按钮，否则焦点会留在被隐藏的元素里。
  // 只在「由开转关」时做：启动时直接 setBenchOpen(false) 不该抢走页面焦点。
  if (wasOpen && !state.benchOpen && window.matchMedia("(max-width: 1180px)").matches) toggle?.focus();
}

/* ------------------------------------------------------------------ 意图 */
function renderIntent(data) {
  const payload = data || {};
  const reading = payload.reading || {};
  const status = payload.status || "ready";
  const analyzing = status === "analyzing";
  state.intent = { status, ...reading };
  // 规则版读数留一份：模型版回来之后要对照，让用户看到两级推断的分歧。
  if (analyzing) state.intentRule = reading;

  const meta = $("intentMeta");
  const latency = Number(reading.latency_ms || 0);
  const sourceLabel = reading.source_label || "意图推断";
  if (meta) {
    meta.textContent = analyzing
      ? "分析中…"
      : status === "steer" ? `${sourceLabel} · 待下一轮校准`
      : latency ? `${sourceLabel} · ${latency}ms` : sourceLabel;
  }

  const line = $("intentLine");
  if (line) {
    line.textContent = reading.summary
      || (analyzing ? "正在读这句话的意图…" : "还没有识别出明确意图");
  }

  const confidence = Math.max(0, Math.min(1, Number(reading.confidence || 0)));
  const fill = $("intentConfFill");
  if (fill) fill.style.width = `${Math.round(confidence * 100)}%`;
  const confValue = $("intentConfValue");
  if (confValue) {
    confValue.textContent = reading.summary ? `${Math.round(confidence * 100)}%` : "—";
  }

  const dims = $("intentDims");
  if (dims) {
    const items = Array.isArray(reading.dimensions) ? reading.dimensions : [];
    dims.innerHTML = items.map((item) => {
      const conf = Math.max(0, Math.min(1, Number(item.confidence || 0)));
      // 把握低于一半的维度在面板上标成待定，颜色与「已定」区分开。
      const pending = conf < 0.5;
      return `<div class="intent-dim${pending ? " pending" : ""}" title="不确定度 ${Math.round(100 - conf * 100)}%">
        <div class="intent-dim-head">
          <span class="intent-dim-label">${escapeHtml(item.label || item.name || "")}</span>
          <span class="intent-dim-value">${escapeHtml(item.value || "—")}</span>
        </div>
        <span class="intent-dim-bar"><i style="width:${Math.round(conf * 100)}%"></i></span>
      </div>`;
    }).join("");
  }

  // 主线：跨轮累积的那件事。单轮意图会变，主线不该每轮重写。
  const thread = String(reading.thread || "").trim();
  const threadBlock = $("intentThreadBlock");
  if (threadBlock) threadBlock.hidden = !thread;
  const threadLine = $("intentThreadLine");
  if (threadLine) threadLine.textContent = thread;
  const threadMeta = $("intentThreadMeta");
  if (threadMeta) {
    threadMeta.textContent = reading.thread_turns ? `贯穿 ${reading.thread_turns} 轮` : "";
  }

  // 规则版 ↔ 模型版对照：模型版精简后只有一两个维度，这一行让两级推断的
  // 分歧可见——分歧本身就是「这句话值得再问一句」的信号。
  const compare = $("intentCompare");
  if (compare) {
    const ruleDims = (state.intentRule?.dimensions || []);
    const ruleKind = ruleDims.find((item) => item.name === "change_kind");
    const modelKind = (reading.dimensions || []).find((item) => item.name === "change_kind");
    if (status === "ready" && !analyzing && ruleKind && modelKind) {
      const same = ruleKind.value === modelKind.value;
      const ruleConf = Math.round(Number(ruleKind.confidence || 0) * 100);
      compare.hidden = false;
      compare.textContent = `规则版读到「${ruleKind.value}」${ruleConf}%，${same ? "与模型一致" : "与模型不同"}`;
    } else {
      compare.hidden = true;
    }
  }

  const gaps = Array.isArray(reading.ambiguities) ? reading.ambiguities : [];
  const gapsBlock = $("intentGapsBlock");
  if (gapsBlock) gapsBlock.hidden = !gaps.length;
  const gapsList = $("intentGaps");
  if (gapsList) gapsList.innerHTML = gaps.map((item) => `<li>${escapeHtml(item)}</li>`).join("");

  const ask = String(reading.clarify || "").trim();
  const optionList = Array.isArray(reading.options) ? reading.options : [];
  const askBlock = $("intentAskBlock");
  if (askBlock) askBlock.hidden = !ask && !optionList.length;
  const askText = $("intentAskText");
  if (askText) askText.textContent = ask;
  // 澄清选项：点一下把它填进输入框，用户还能改——不是直接发送。
  const optionBox = $("intentOptions");
  if (optionBox) {
    optionBox.hidden = !optionList.length;
    optionBox.innerHTML = optionList.map((item) =>
      `<button type="button" data-intent-option="${escapeHtml(item)}">${escapeHtml(item)}</button>`).join("");
  }
  const askReason = $("intentAskReason");
  if (askReason) askReason.textContent = String(reading.clarify_reason || "").trim();

  const fallback = String(reading.fallback || payload.fallback || "").trim();
  const note = $("intentNote");
  if (note) {
    note.hidden = !fallback;
    note.textContent = fallback ? `模型版分析不可用，当前为规则推断：${fallback}` : "";
  }
}

function resetIntent() {
  state.intent = null;
  state.intentRule = null;
  const compare = $("intentCompare");
  if (compare) compare.hidden = true;
  const threadBlock = $("intentThreadBlock");
  if (threadBlock) threadBlock.hidden = true;
  const meta = $("intentMeta");
  if (meta) meta.textContent = "待输入";
  const line = $("intentLine");
  if (line) line.textContent = "发一条消息，这里会显示此刻认为你想做什么。";
  const fill = $("intentConfFill");
  if (fill) fill.style.width = "0%";
  const confValue = $("intentConfValue");
  if (confValue) confValue.textContent = "—";
  const dims = $("intentDims");
  if (dims) dims.innerHTML = "";
  const gapsBlock = $("intentGapsBlock");
  if (gapsBlock) gapsBlock.hidden = true;
  const askBlock = $("intentAskBlock");
  if (askBlock) askBlock.hidden = true;
  const note = $("intentNote");
  if (note) note.hidden = true;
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
const expandedDirs = new Set();
const PREVIEW_LINE_LIMIT = 2000;
let previewWrapEnabled = false;
let previewCopyText = "";

function buildFileTree(entries) {
  const root = { name: "", path: "", type: "dir", size: 0, children: new Map() };
  for (const entry of entries) {
    const parts = String(entry.path || "").split("/").filter(Boolean);
    if (!parts.length) continue;
    let node = root;
    for (let index = 0; index < parts.length; index += 1) {
      const name = parts[index];
      const leaf = index === parts.length - 1;
      if (!node.children.has(name)) {
        node.children.set(name, {
          name,
          path: parts.slice(0, index + 1).join("/"),
          type: leaf ? entry.type : "dir",
          size: leaf ? Number(entry.size || 0) : 0,
          children: new Map(),
        });
      }
      node = node.children.get(name);
      if (leaf) {
        node.type = entry.type;
        node.size = Number(entry.size || 0);
      }
    }
  }
  return root;
}

function renderFileNodes(node, depth) {
  const children = [...node.children.values()].sort((a, b) => {
    if (a.type !== b.type) return a.type === "dir" ? -1 : 1;
    return a.name.localeCompare(b.name, "zh-Hans-CN", { sensitivity: "base", numeric: true });
  });
  return children.map((child) => {
    const pad = 10 + depth * 14;
    if (child.type === "dir") {
      const open = expandedDirs.has(child.path);
      const inner = open ? renderFileNodes(child, depth + 1) : "";
      return `<button type="button" class="file dir${open ? " open" : ""}" data-path="${escapeHtml(child.path)}" data-type="dir" style="padding-left:${pad}px" title="${escapeHtml(child.path)}">
        <span class="file-caret" aria-hidden="true">▸</span>
        <span class="file-name">${escapeHtml(child.name)}</span>
      </button>${inner}`;
    }
    const active = state.selectedFile === child.path;
    return `<button type="button" class="file${active ? " on" : ""}" data-path="${escapeHtml(child.path)}" data-type="file" style="padding-left:${pad}px" title="${escapeHtml(child.path)} · ${formatBytes(child.size)}">
      <span class="file-caret ghost" aria-hidden="true"></span>
      <span class="file-name">${escapeHtml(child.name)}</span>
    </button>`;
  }).join("");
}

async function loadFiles() {
  try {
    const data = await apiGet("/api/files");
    state.files = Array.isArray(data.entries) ? data.entries : [];
    state.agentRoot = data.root || "";
    state.filesTruncated = Boolean(data.truncated);
    renderFiles();
  } catch (error) {
    const box = $("fileTree");
    if (box) box.innerHTML = `<div class="pane-empty">读取工作区失败：${escapeHtml(error.message)}</div>`;
  }
}

function renderFiles() {
  const root = $("fileRoot");
  if (root) root.textContent = state.agentRoot || "—";
  const meta = $("filesMeta");
  if (meta) {
    meta.textContent = state.files.length
      ? `${state.files.length} 项${state.filesTruncated ? " · 已截断" : ""}`
      : "";
  }
  const collapse = $("filesCollapse");
  if (collapse) collapse.hidden = expandedDirs.size === 0;
  const box = $("fileTree");
  if (!box) return;
  if (!state.files.length) {
    box.innerHTML = `<div class="pane-empty">工作区还是空的。让 Zgent 写文件或跑命令后，这里会列出产出。</div>`;
    return;
  }
  box.innerHTML = renderFileNodes(buildFileTree(state.files), 0);
}

function toggleFileDir(path) {
  if (expandedDirs.has(path)) expandedDirs.delete(path);
  else expandedDirs.add(path);
  renderFiles();
}

function fileLanguage(path) {
  const ext = String(path || "").split(".").pop().toLowerCase();
  return {
    py: "python", js: "javascript", mjs: "javascript", cjs: "javascript",
    ts: "typescript", tsx: "typescript", jsx: "javascript",
    json: "json", md: "markdown", html: "html", htm: "html",
    css: "css", scss: "css", less: "css", xml: "xml",
    sh: "bash", bash: "bash", zsh: "bash", ps1: "bash",
    yml: "yaml", yaml: "yaml", toml: "toml", ini: "ini", conf: "ini", env: "ini",
    c: "c", h: "c", cpp: "cpp", hpp: "cpp", java: "java", go: "go", rs: "rust",
    sql: "sql", vue: "html",
  }[ext] || "text";
}

const CODE_KEYWORDS = new Set((
  "and as assert async await break case catch class const continue def default delete do elif else " +
  "enum except export extends false finally for from function if import in int interface is lambda let " +
  "new none not null or pass print private protected public raise return self static struct super switch " +
  "this throw true try type typeof var void while with yield"
).split(" "));

function highlightLine(line, language) {
  if (!line) return "";
  if (language === "text" || language === "markdown") return escapeHtml(line);
  const hashComment = ["python", "bash", "yaml", "toml", "ini"].includes(language);
  const commentPart = hashComment ? "#[^\\n]*" : "//[^\\n]*|/\\*.*?\\*/";
  const pattern = new RegExp(
    `${commentPart}|"(?:[^"\\\\]|\\\\.)*"|'(?:[^'\\\\]|\\\\.)*'|\`(?:[^\`\\\\]|\\\\.)*\`|` +
    "\\b\\d+(?:\\.\\d+)?\\b|\\b[A-Za-z_$][\\w$]*\\b",
    "g"
  );
  let html = "";
  let last = 0;
  for (const match of line.matchAll(pattern)) {
    const token = match[0];
    html += escapeHtml(line.slice(last, match.index));
    let cls = "";
    if (token.startsWith("//") || token.startsWith("/*") || token.startsWith("#")) cls = "tok-com";
    else if ("\"'`".includes(token[0])) cls = "tok-str";
    else if (/^\d/.test(token)) cls = "tok-num";
    else if (CODE_KEYWORDS.has(token.toLowerCase())) cls = "tok-kw";
    html += cls ? `<span class="${cls}">${escapeHtml(token)}</span>` : escapeHtml(token);
    last = match.index + token.length;
  }
  return html + escapeHtml(line.slice(last));
}

function setPreviewNote(text) {
  const note = $("previewNote");
  if (!note) return;
  note.textContent = text || "";
  note.hidden = !text;
}

function applyPreviewWrap() {
  const body = $("previewBody");
  if (!body) return;
  body.classList.toggle("wrap", previewWrapEnabled);
  const button = $("previewWrap");
  if (button) button.setAttribute("aria-pressed", String(previewWrapEnabled));
}

let previewAutoClosedBench = false;

const PREVIEW_MIN_WIDTH = 280;
const PREVIEW_CHAT_RESERVE = 320;

function previewWidthLimit() {
  const rail = document.querySelector(".rail");
  const bench = $("bench");
  const railWidth = rail ? rail.getBoundingClientRect().width : 268;
  const benchWidth = state.benchOpen && bench ? bench.getBoundingClientRect().width : 0;
  const available = Math.max(360, window.innerWidth - railWidth - benchWidth);
  return Math.max(PREVIEW_MIN_WIDTH, Math.min(900, available - PREVIEW_CHAT_RESERVE));
}

function applyPreviewWidth(width) {
  const pane = $("filePreviewPane");
  if (!pane) return PREVIEW_MIN_WIDTH;
  const value = Math.round(Math.max(PREVIEW_MIN_WIDTH, Math.min(previewWidthLimit(), Number(width) || 0)));
  pane.style.flex = `0 0 ${value}px`;
  return value;
}

function resetPreviewWidth() {
  const pane = $("filePreviewPane");
  if (pane) pane.style.flex = "";
  try { localStorage.removeItem("zgent.previewWidth"); } catch (error) { /* ignore */ }
}

function openPreviewPane() {
  const pane = $("filePreviewPane");
  if (!pane) return;
  const stage = document.querySelector(".stage");
  // 工作台与预览同时展开会把对话挤得太窄：空间不够时先收起工作台，关闭预览时再恢复。
  if (state.benchOpen && stage && stage.clientWidth < 1080) {
    previewAutoClosedBench = true;
    setBenchOpen(false);
  }
  pane.hidden = false;
  let saved = 0;
  try { saved = Number(localStorage.getItem("zgent.previewWidth") || 0); } catch (error) { /* ignore */ }
  if (saved > 0) applyPreviewWidth(saved);
  const app = document.querySelector(".app");
  if (app) app.dataset.preview = "open";
}

function closeFilePreview() {
  const pane = $("filePreviewPane");
  if (pane) pane.hidden = true;
  const app = document.querySelector(".app");
  if (app) app.dataset.preview = "closed";
  if (previewAutoClosedBench) {
    previewAutoClosedBench = false;
    setBenchOpen(true);
  }
}

let previewData = null;
let previewMarkdownRendered = true;

/* 预览面板用的精简 Markdown。故意和 app-core.js 的 renderMarkdown 分开：
   两份都叫 renderMarkdown 时后加载的 app-bench.js 会覆盖前一份，
   对话消息就会退回这套不支持表格 / 分割线 / 代码块头的渲染器。 */
function renderPreviewMarkdown(text) {
  const lines = String(text || "").replace(/^\uFEFF/, "").split("\n");
  const out = [];
  let inCode = false;
  let list = "";
  const closeList = () => {
    if (list) {
      out.push(`</${list}>`);
      list = "";
    }
  };
  const inline = (raw) => escapeHtml(raw)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noreferrer">$1</a>');
  for (const line of lines) {
    if (/^```/.test(line)) {
      if (inCode) {
        out.push("</code></pre>");
        inCode = false;
      } else {
        closeList();
        out.push("<pre><code>");
        inCode = true;
      }
      continue;
    }
    if (inCode) {
      out.push(`${escapeHtml(line)}\n`);
      continue;
    }
    if (!line.trim()) {
      closeList();
      continue;
    }
    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      closeList();
      const level = heading[1].length;
      out.push(`<h${level}>${inline(heading[2])}</h${level}>`);
      continue;
    }
    const quote = line.match(/^>\s?(.*)$/);
    if (quote) {
      closeList();
      out.push(`<blockquote>${inline(quote[1])}</blockquote>`);
      continue;
    }
    const unordered = line.match(/^\s*[-*]\s+(.*)$/);
    if (unordered) {
      if (list !== "ul") {
        closeList();
        out.push("<ul>");
        list = "ul";
      }
      out.push(`<li>${inline(unordered[1])}</li>`);
      continue;
    }
    const ordered = line.match(/^\s*\d+\.\s+(.*)$/);
    if (ordered) {
      if (list !== "ol") {
        closeList();
        out.push("<ol>");
        list = "ol";
      }
      out.push(`<li>${inline(ordered[1])}</li>`);
      continue;
    }
    closeList();
    out.push(`<p>${inline(line)}</p>`);
  }
  closeList();
  if (inCode) out.push("</code></pre>");
  return `<div class="preview-markdown">${out.join("")}</div>`;
}

function renderPreview(data) {
  const name = data.path || "";
  $("previewName").textContent = name;
  const meta = [];
  if (data.size != null) meta.push(formatBytes(data.size));
  if (data.modified_at) meta.push(new Date(data.modified_at * 1000).toLocaleString());
  $("previewMeta").textContent = meta.join(" · ");
  applyPreviewWrap();
  previewCopyText = "";
  $("previewCopy").disabled = data.kind !== "text";
  const markdownToggle = $("previewMarkdown");
  if (markdownToggle) markdownToggle.hidden = true;
  if (data.kind === "image") {
    $("previewBody").innerHTML = `<div class="preview-image-wrap"><img src="${data.data_url}" alt="${escapeHtml(name)}"></div>`;
    setPreviewNote("");
    return;
  }
  if (data.kind === "pdf") {
    $("previewBody").innerHTML = `<iframe class="preview-pdf" src="${data.data_url}" title="${escapeHtml(name)}"></iframe>`;
    setPreviewNote("PDF 由浏览器内置阅读器显示");
    return;
  }
  if (data.kind === "binary") {
    $("previewBody").innerHTML = `<div class="pane-empty">${escapeHtml(data.message || "这个文件暂不支持预览")}</div>`;
    setPreviewNote("");
    return;
  }
  const language = fileLanguage(name);
  const lines = String(data.content || "").split("\n");
  const isMarkdown = language === "markdown";
  if (!previewData || previewData.path !== data.path) previewMarkdownRendered = true;
  previewData = data;
  const toggle = $("previewMarkdown");
  if (toggle) {
    toggle.hidden = !isMarkdown;
    toggle.textContent = previewMarkdownRendered ? "源码" : "预览";
    toggle.setAttribute("aria-pressed", String(previewMarkdownRendered));
  }
  previewCopyText = String(data.content || "");
  $("previewMeta").textContent = [...meta, `${lines.length} 行`].join(" · ");
  if (isMarkdown && previewMarkdownRendered) {
    $("previewBody").innerHTML = renderPreviewMarkdown(data.content);
    setPreviewNote(data.truncated ? "文件较大，仅预览前 256 KB" : "");
    return;
  }
  const shown = lines.slice(0, PREVIEW_LINE_LIMIT);
  $("previewBody").innerHTML = shown.map((line, index) =>
    `<div class="code-line"><span class="code-no">${index + 1}</span><span class="code-text">${highlightLine(line, language)}</span></div>`
  ).join("");
  const notes = [];
  if (data.truncated) notes.push("文件较大，仅预览前 256 KB");
  if (lines.length > PREVIEW_LINE_LIMIT) notes.push(`仅渲染前 ${PREVIEW_LINE_LIMIT} 行`);
  setPreviewNote(notes.join("；"));
}

async function previewFile(path) {
  state.selectedFile = path;
  state.previewProject = state.project;
  renderFiles();
  openPreviewPane();
  $("previewName").textContent = path;
  $("previewMeta").textContent = "读取中…";
  $("previewCopy").disabled = true;
  setPreviewNote("");
  $("previewBody").innerHTML = `<div class="pane-empty">读取中…</div>`;
  $("previewBody").scrollTop = 0;
  try {
    const response = await fetch(apiUrl("/api/file", { path }));
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "读取失败");
    renderPreview(data);
  } catch (error) {
    $("previewMeta").textContent = "";
    $("previewBody").innerHTML = `<div class="pane-empty">预览失败：${escapeHtml(error.message)}</div>`;
  }
}

async function copyPreview() {
  if (!previewCopyText) return;
  try {
    await navigator.clipboard.writeText(previewCopyText);
    toast("已复制文件内容", "good");
  } catch (error) {
    toast("复制失败：" + error.message, "bad");
  }
}
