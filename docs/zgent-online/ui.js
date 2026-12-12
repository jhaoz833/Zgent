/* UI 接线：会话、工作区、流式渲染、六页签、审批、验收、设置 */

import * as store from './store.js';
import * as auth from './auth.js';
import { runTurn, EFFORT, PERM_LABELS, estTokens } from './harness.js';
import { listModels } from './provider.js';

const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];

const PRESETS = [
  { id: 'deepseek', name: 'DeepSeek', baseUrl: 'https://api.deepseek.com/v1', model: 'deepseek-chat', api: 'https://platform.deepseek.com' },
  { id: 'siliconflow', name: '硅基流动', baseUrl: 'https://api.siliconflow.cn/v1', model: 'Qwen/Qwen2.5-72B-Instruct' },
  { id: 'openrouter', name: 'OpenRouter', baseUrl: 'https://openrouter.ai/api/v1', model: 'openai/gpt-4o-mini' },
  { id: 'moonshot', name: 'Moonshot', baseUrl: 'https://api.moonshot.cn/v1', model: 'moonshot-v1-8k' },
  { id: 'ollama', name: 'Ollama', baseUrl: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:7b', local: true },
  { id: 'lmstudio', name: 'LM Studio', baseUrl: 'http://127.0.0.1:1234/v1', model: 'local-model', local: true },
  { id: 'custom', name: '自定义', baseUrl: '', model: '' }
];

let state = store.S();
let run = null;
const health = {};
let traceLines = [];
let appBound = false;
let authMode = 'login';
let authBusy = false;

/* ---------------- 小工具 ---------------- */

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function inline(s) {
  let t = esc(s);
  t = t.replace(/`([^`\n]+)`/g, '<code>$1</code>');
  t = t.replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>');
  t = t.replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>');
  t = t.replace(/\[([^\]\n]+)\]\(([^)\s]+)\)/g, (m, txt, url) => {
    const u = url.replace(/&amp;/g, '&');
    if (!/^(https?:\/\/|mailto:|\/|\.\/)/i.test(u)) return txt;
    return `<a href="${esc(u)}" target="_blank" rel="noreferrer noopener">${txt}</a>`;
  });
  return t;
}

function md(src) {
  const lines = String(src == null ? '' : src).replace(/\r\n?/g, '\n').split('\n');
  const out = [];
  let i = 0;
  let list = null;
  const flushList = () => { if (list) { out.push(`<${list.tag}>${list.items.join('')}</${list.tag}>`); list = null; } };
  while (i < lines.length) {
    const line = lines[i];
    if (/^```/.test(line)) {
      const lang = line.slice(3).trim();
      const buf = [];
      i++;
      while (i < lines.length && !/^```/.test(lines[i])) { buf.push(lines[i]); i++; }
      i++;
      flushList();
      out.push(`<pre><code data-lang="${esc(lang)}">${esc(buf.join('\n'))}</code></pre>`);
      continue;
    }
    if (/^\s*$/.test(line)) { flushList(); i++; continue; }
    let m;
    if ((m = line.match(/^(#{1,4})\s+(.*)$/))) {
      flushList();
      const n = m[1].length;
      out.push(`<h${n}>${inline(m[2])}</h${n}>`);
      i++; continue;
    }
    if (/^\s*(?:---+|\*\*\*+)\s*$/.test(line)) { flushList(); out.push('<hr>'); i++; continue; }
    if ((m = line.match(/^\s*&gt;\s?(.*)$/)) || (m = line.match(/^\s*>\s?(.*)$/))) {
      flushList();
      out.push(`<blockquote>${inline(m[1])}</blockquote>`);
      i++; continue;
    }
    if ((m = line.match(/^\s*[-*+]\s+(.*)$/))) {
      if (!list || list.tag !== 'ul') { flushList(); list = { tag: 'ul', items: [] }; }
      list.items.push(`<li>${inline(m[1])}</li>`);
      i++; continue;
    }
    if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) {
      if (!list || list.tag !== 'ol') { flushList(); list = { tag: 'ol', items: [] }; }
      list.items.push(`<li>${inline(m[1])}</li>`);
      i++; continue;
    }
    if (/^\|.*\|/.test(line) && i + 1 < lines.length && /^\|[\s:|-]+\|/.test(lines[i + 1])) {
      flushList();
      const cells = l => l.trim().replace(/^\||\|$/g, '').split('|').map(x => x.trim());
      const head = cells(line);
      i += 2;
      const rows = [];
      while (i < lines.length && /^\|.*\|/.test(lines[i])) { rows.push(cells(lines[i])); i++; }
      out.push('<table><thead><tr>' + head.map(c => `<th>${inline(c)}</th>`).join('') + '</tr></thead><tbody>' +
        rows.map(r => '<tr>' + r.map(c => `<td>${inline(c)}</td>`).join('') + '</tr>').join('') + '</tbody></table>');
      continue;
    }
    flushList();
    const para = [line];
    i++;
    while (i < lines.length && lines[i].trim() && !/^(#{1,4}\s|```|\s*[-*+]\s|\s*\d+[.)]\s|>|\|.*\|)/.test(lines[i])) {
      para.push(lines[i]); i++;
    }
    out.push(`<p>${inline(para.join('\n'))}</p>`);
  }
  flushList();
  return out.join('');
}

function toast(msg, kind = '') {
  const t = document.createElement('div');
  t.className = 'toast ' + kind;
  t.textContent = msg;
  $('#toasts').appendChild(t);
  setTimeout(() => { t.style.opacity = '0'; t.style.transition = 'opacity .25s'; }, 2400);
  setTimeout(() => t.remove(), 2750);
}

function fmtMs(ms) { return ms >= 1000 ? (ms / 1000).toFixed(1) + 's' : ms + 'ms'; }
function fmtNum(n) { return Number(n || 0).toLocaleString('en-US'); }

function trace(text, cls = '') {
  const ts = new Date().toLocaleTimeString('zh-CN', { hour12: false });
  traceLines.push(`<div><span class="t">${ts}</span><span class="${cls}">${esc(text)}</span></div>`);
  if (traceLines.length > 320) traceLines = traceLines.slice(-300);
  const box = $('#traceLog');
  if (box) { box.innerHTML = traceLines.join(''); box.scrollTop = box.scrollHeight; }
}

/* ---------------- 当前上下文 ---------------- */

function curSession() {
  let s = store.activeSession();
  if (!s) s = store.createSession(state.ui.activeWs);
  return s;
}
function curWs() { return store.activeWorkspace(); }

function fsAdapter() {
  const ws = curWs().id;
  return {
    list: () => store.fsList(ws),
    read: p => store.fsRead(ws, p),
    write: (p, c) => store.fsWrite(ws, p, c),
    writeDir: (p) => store.fsWrite(ws, p.replace(/\/$/, '') + '/.keep', ''),
    remove: p => store.fsRemove(ws, p)
  };
}

/* ---------------- 左栏 ---------------- */

function sessionGroup(ts) {
  const now = new Date();
  const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  if (ts >= startToday) return '今天';
  if (ts >= startToday - 86400000) return '昨天';
  if (ts >= startToday - 6 * 86400000) return '7 天内';
  return '更早';
}

function renderRail() {
  const sess = state.sessions.slice().sort((a, b) => b.updatedAt - a.updatedAt);
  const groups = new Map();
  for (const s of sess) {
    const label = sessionGroup(s.updatedAt || s.createdAt || 0);
    if (!groups.has(label)) groups.set(label, []);
    groups.get(label).push(s);
  }
  const html = [];
  for (const label of ['今天', '昨天', '7 天内', '更早']) {
    const items = groups.get(label) || [];
    if (!items.length) continue;
    html.push(`<div class="rail-label">${label}</div>`);
    html.push(items.map(s => {
      const on = s.id === state.ui.activeSession;
      return `<div class="item ${on ? 'on' : ''}" data-session="${s.id}" title="${esc(s.title)}">
        <span class="t">${esc(s.title || '新对话')}</span>
        <button class="x" data-del="${s.id}" title="删除会话">×</button>
      </div>`;
    }).join(''));
  }
  $('#sessionList').innerHTML = html.join('');
  updateCtxRing();
}

function updateCtxRing() {
  const budget = Number(store.settings().ctxTokens) || 12000;
  const used = state.lastPromptTokens || 0;
  const pct = Math.min(1, used / Math.max(1, budget));
  const ring = $('#ctxRing');
  if (ring) ring.style.background = `conic-gradient(var(--accent) ${pct * 360}deg, var(--bg4) 0deg)`;
  const label = $('#ctxLabel');
  if (label) label.textContent = `上下文 ${(budget / 1000).toFixed(0)}k`;
  const badge = $('#btnCtx');
  if (badge) badge.classList.toggle('full', pct > 0.85);
  const chip = $('#chipCtx');
  if (chip) chip.textContent = `上下文 ${(budget / 1000).toFixed(0)}k · ${Math.round(pct * 100)}%`;
}

/* ---------------- 输入区 ---------------- */

function syncComposer() {
  updateProviderPill();
  updateCtxRing();
}

/* ---------------- 会话渲染 ---------------- */

function renderWelcome() {
  const settings = store.settings();
  const ready = settings.baseUrl && settings.model;
  return `<div class="welcome">
    <img class="welcome-mark" src="assets/zgent-icon.svg" alt="">
    <h1>你好，有什么我能帮你的吗？</h1>
    <p class="muted">和 Zgent 说清楚任务；右侧「意图」会实时显示它理解到的方向、把握度与歧义。</p>
    <div class="cta">
      <button class="btn-primary" id="wSet">配置模型</button>
      <button class="btn-ghost" id="wTask">载入一个示例任务</button>
    </div>
    <div class="disclaim">
      浏览器里没有真实磁盘与 shell：命令执行由受限 JS 沙箱替代，联网抓取受 CORS 限制（可在设置里配代理）。
      每次模型调用都会把当前上下文发给你配置的服务商；会话与密钥只存在本机。
      ${ready ? '' : '<br><b style="color:var(--warn)">还没有配置模型。</b>'}
    </div>
  </div>`;
}

function renderInto(container, session) {
  container.innerHTML = '';
  if (!session.messages.length) {
    const w = document.createElement('div');
    w.innerHTML = renderWelcome();
    container.appendChild(w.firstElementChild);
    $('#wSet') && $('#wSet').addEventListener('click', () => openSettings('model'));
    $('#wTask') && $('#wTask').addEventListener('click', () => {
      $('#input').value = '写一份 Zgent 在线版的使用说明，包含「## 结论」「## 风险」，至少 600 字';
      $('#input').focus();
      autoGrow();
    });
    return;
  }
  for (const m of session.messages) {
    if (m.role === 'user') container.appendChild(userNode(m.content));
    else if (m.role === 'assistant') container.appendChild(assistantNode(m));
    else if (m.role === 'note') container.appendChild(noteNode(m.text, m.kind));
  }
  // 恢复右栏
  const last = [...session.messages].reverse().find(m => m.role === 'assistant' && m.meta);
  if (last) restorePanels(last.meta);
  else resetPanels();
  scrollToBottom(true);
}

function resetPanels() {
  const defaults = {
    intent: '还没有读数。<br>发送一个任务后，这里会出现意图摘要、把握度与需要澄清的歧义。',
    plan: '任务契约会在这里列出：目标、约束、步数预算、工具白名单与计划步骤。',
    tools: '工具调用会实时出现在这里，含参数摘要、耗时与返回状态。',
    verify: '验收标准会逐条核对；勾选独立验收后，不通过会触发有界修复。'
  };
  for (const [k, text] of Object.entries(defaults)) {
    const pane = $(`[data-pane="${k}"]`);
    if (pane) pane.innerHTML = `<div class="empty">${text}</div>`;
  }
  state.lastTools = [];
}

function userNode(text) {
  const div = document.createElement('div');
  div.className = 'msg user';
  div.innerHTML = `<div class="body"><div class="who">你</div><div class="bubble"></div></div>`;
  div.querySelector('.bubble').textContent = text;
  return div;
}

function noteNode(text, kind = '') {
  const div = document.createElement('div');
  div.className = 'msg';
  div.style.paddingLeft = '34px';
  div.innerHTML = `<div class="body"><div class="card ${kind === 'bad' ? 'fail' : ''}"><div class="card-b" style="font-size:12.5px;color:var(--muted)">${esc(text)}</div></div></div>`;
  return div;
}

function assistantNode(m) {
  const div = document.createElement('div');
  div.className = 'msg assistant';
  const meta = m.meta || {};
  div.innerHTML = `<div class="av"><img src="assets/zgent-icon.svg" alt=""></div>
    <div class="body">
      <div class="who">Zgent <span class="tag">在线</span></div>
      <div class="flow"></div>
    </div>`;
  const flow = div.querySelector('.flow');
  const blocks = meta.blocks && meta.blocks.length ? meta.blocks : null;
  if (blocks) {
    for (const b of blocks) {
      if (b.type === 'text') {
        if (!b.text || !b.text.trim()) continue;
        const p = document.createElement('div');
        p.className = 'prose';
        p.innerHTML = md(b.text);
        flow.appendChild(p);
      } else if (b.type === 'tool') {
        flow.appendChild(toolNode(b.item || {}, true));
      } else if (b.type === 'checks') {
        flow.appendChild(verifyCard(b.checks, b.repairs, b.maxRepairs));
      }
    }
  } else {
    const list = meta.segments && meta.segments.length ? meta.segments : [m.content || ''];
    for (const t of list) {
      if (!t || !t.trim()) continue;
      const p = document.createElement('div');
      p.className = 'prose';
      p.innerHTML = md(t);
      flow.appendChild(p);
    }
    if (meta.tools && meta.tools.length) for (const t of meta.tools) flow.appendChild(toolNode(t, true));
    if (meta.checks && meta.checks.length) flow.appendChild(verifyCard(meta.checks, meta.repairs, meta.maxRepairs));
  }
  if (meta.files && meta.files.length) flow.appendChild(filesCard(meta.files));
  const metaLine = document.createElement('div');
  metaLine.className = 'metaline';
  const parts = [];
  if (meta.elapsed) parts.push(`<span>耗时 <b>${fmtMs(meta.elapsed)}</b></span>`);
  if (meta.ttft) parts.push(`<span>首字 <b>${fmtMs(meta.ttft)}</b></span>`);
  if (meta.usage && meta.usage.calls) parts.push(`<span>${fmtNum(meta.usage.prompt + meta.usage.completion)} tok · ${meta.usage.calls} 次调用</span>`);
  if (meta.repairs) parts.push(`<span>修复 <b>${meta.repairs}</b> 次</span>`);
  if (meta.error) parts.push(`<span style="color:var(--bad)">${esc(meta.error)}</span>`);
  metaLine.innerHTML = parts.join('');
  if (parts.length) flow.appendChild(metaLine);
  return div;
}

function toolNode(t, done) {
  const div = document.createElement('div');
  div.className = 'tool ' + (t.ok === true ? 'ok' : t.ok === false ? 'bad' : 'run');
  const argText = (() => {
    try {
      const a = typeof t.args === 'string' ? JSON.parse(t.args) : t.args;
      if (!a) return '';
      return Object.entries(a).map(([k, v]) => `${k}=${String(typeof v === 'string' ? v : JSON.stringify(v)).replace(/\s+/g, ' ').slice(0, 60)}`).join('  ');
    } catch { return String(t.raw || '').slice(0, 70); }
  })();
  div.innerHTML = `<span class="n">${esc(t.name)}</span><span class="arg">${esc(argText)}</span>
    <span class="r">${t.ok === true ? '完成' : t.ok === false ? '失败' : '运行中'}</span>`;
  if (t.output) {
    const out = document.createElement('div');
    out.className = 'out';
    out.textContent = t.output;
    div.appendChild(out);
    div.addEventListener('click', () => div.classList.toggle('open'));
  }
  return div;
}

function verifyCard(checks, repairs, maxRepairs) {
  const pass = checks.filter(c => c.pass).length;
  const ok = pass === checks.length;
  const div = document.createElement('div');
  div.className = 'card ' + (ok ? 'deliver' : 'fail');
  div.innerHTML = `<div class="card-h">验收 · ${pass}/${checks.length} 通过
      ${repairs ? `<span class="tag">修复 ${repairs}${maxRepairs ? '/' + maxRepairs : ''}</span>` : ''}</div>
    <div class="card-b">${checks.map(c => `<div class="check ${c.pass ? 'ok' : 'bad'}">
      <span class="cbox">${c.pass ? '✓' : '✕'}</span>
      <span>${esc(c.criterion)}<span class="why">${esc(c.reason || '')}</span></span>
    </div>`).join('')}</div>`;
  return div;
}

function filesCard(files) {
  const div = document.createElement('div');
  div.className = 'card';
  div.innerHTML = `<div class="card-h">交付文件<span class="tag">${files.length}</span></div>
    <div class="card-b"><div class="files">${files.map(f => `<span class="file">${esc(f)}</span>`).join('')}</div></div>`;
  return div;
}

function scrollToBottom(force) {
  const box = $('#chatScroll');
  if (!box) return;
  const near = box.scrollHeight - box.scrollTop - box.clientHeight < 160;
  if (force || near) box.scrollTop = box.scrollHeight;
}

/* ---------------- 发送 ---------------- */

function newRun() {
  return {
    abort: new AbortController(),
    approvals: new Map(),
    tools: [],
    segments: [],
    blocks: [],
    textEl: null,
    text: '',
    reasoning: '',
    checks: null,
    repairs: 0,
    flow: null,
    container: null,
    startedAt: Date.now(),
    pendingRender: false
  };
}

function ensureRunContainer() {
  if (run.container) return run.container;
  const div = document.createElement('div');
  div.className = 'msg assistant';
  div.innerHTML = `<div class="av"><img src="assets/zgent-icon.svg" alt=""></div>
    <div class="body">
      <div class="who">Zgent <span class="tag">在线</span><span class="spin" style="margin-left:4px"></span></div>
      <div class="flow"></div>
    </div>`;
  $('#chatInner').appendChild(div);
  run.container = div;
  run.flow = div.querySelector('.flow');
  return div;
}

function appendSeg(text) {
  ensureRunContainer();
  const p = document.createElement('div');
  p.className = 'prose';
  p.innerHTML = md(text);
  run.flow.appendChild(p);
  run.segments.push(text);
  run.blocks.push({ type: 'text', text });
  scrollToBottom();
  return p;
}

function scheduleTextRender() {
  if (run.pendingRender) return;
  run.pendingRender = true;
  setTimeout(() => {
    if (!run) return;
    run.pendingRender = false;
    if (!run.text) return;
    ensureRunContainer();
    if (!run.textEl) {
      run.textEl = document.createElement('div');
      run.textEl.className = 'prose';
      run.flow.appendChild(run.textEl);
    }
    run.textEl.innerHTML = md(run.text) + '<span class="cursor"></span>';
    scrollToBottom();
  }, 70);
}

function finishTextSeg() {
  if (!run) return;
  if (run.text && run.text.trim()) {
    if (run.textEl) {
      run.textEl.innerHTML = md(run.text);
      run.segments.push(run.text);
      run.blocks.push({ type: 'text', text: run.text });
    } else {
      appendSeg(run.text);
    }
  }
  run.textEl = null;
  run.text = '';
}

function approvalNode(req) {
  const div = document.createElement('div');
  div.className = 'approval';
  let args = req.args;
  try { args = JSON.stringify(req.args, null, 2); } catch { args = String(req.args); }
  div.innerHTML = `<div class="t">需要你批准：<b>${esc(req.name)}</b> · ${esc(req.reason)}</div>
    <pre>${esc(args).slice(0, 1600)}</pre>
    <div class="btns">
      <button class="yes" data-d="once">允许一次</button>
      <button data-d="always">本轮都允许</button>
      <button class="no" data-d="deny">拒绝</button>
    </div>`;
  const finish = d => {
    div.classList.add('done');
    div.querySelectorAll('button').forEach(b => { b.disabled = true; });
    const note = document.createElement('div');
    note.className = 'hint';
    note.style.marginTop = '6px';
    note.textContent = d === 'deny' ? '已拒绝' : d === 'always' ? '已允许（本轮同工具不再询问）' : '已允许一次';
    div.appendChild(note);
    const resolve = run && run.approvals.get(req.id);
    if (run) run.approvals.delete(req.id);
    resolve && resolve(d);
  };
  div.querySelectorAll('button').forEach(b => b.addEventListener('click', () => finish(b.dataset.d)));
  return div;
}

async function send(text) {
  if (run) return;
  const goal = text.trim();
  if (!goal) return;
  const settings = store.settings();
  if (!settings.baseUrl || !settings.model) {
    openSettings('model');
    toast('先在设置里配置模型', 'err');
    return;
  }

  const s = curSession();
  const history = s.messages.filter(m => m.role === 'user' || m.role === 'assistant')
    .map(m => ({ role: m.role, content: m.content || '' }))
    .filter(m => m.content);

  $('#input').value = '';
  autoGrow();
  $('#chatInner').querySelector('.welcome') && ($('#chatInner').innerHTML = '');
  store.pushMessage(s.id, { role: 'user', content: goal });
  $('#chatInner').appendChild(userNode(goal));
  scrollToBottom(true);
  renderRail();

  run = newRun();
  toggleRunning(true);
  trace('任务开始：' + goal.slice(0, 40), 'ok');

  run = newRun();
  toggleRunning(true);
  trace('任务开始：' + goal.slice(0, 40), 'ok');

  try {
    const result = await runTurn({
      settings: { ...settings, effort: state.ui.effort },
      goal,
      effort: state.ui.effort,
      permission: state.ui.perm,
      runMode: state.ui.mode,
      skill: 'auto',
      acceptance: [],
      reviewEnabled: false,
      history,
      evidence: store.getEvidence(s.id),
      signal: run.abort.signal,
      health,
      sessionId: s.id,
      fs: fsAdapter(),
      recordEvidence: item => store.addEvidence(s.id, item),
      thread: store.getThread(s.id),
      emit: (type, payload) => handleEvent(type, payload),
      approve: req => new Promise(resolve => { run.approvals.set(req.id, resolve); })
    });

    finishTextSeg();

    const meta = {
      tools: run.tools,
      blocks: run.blocks.filter(b => b.type === 'tool' || b.type === 'checks' || (b.type === 'text' && b.text && b.text.trim())),
      segments: run.segments.filter(t => t && t.trim()),
      checks: result.checks || null,
      repairs: result.repairs || 0,
      maxRepairs: result.spec ? result.spec.maxRepairs : 0,
      contract: result.spec || null,
      usage: result.usage,
      elapsed: result.elapsed,
      ttft: run.ttft,
      files: result.files || [],
      error: result.ended === 'abort' ? '已停止' : (result.error ? result.error.message : ''),
      reading: result.reading || null
    };
    const content = meta.segments.join('\n\n') || result.text || '';
    store.pushMessage(s.id, { role: 'assistant', content, meta });
    state.lastUsage = (result.usage.prompt || 0) + (result.usage.completion || 0);
    state.lastPromptTokens = result.usage.prompt || 0;
    state.lastReading = result.reading || null;
    state.lastSpec = result.spec || null;
    store.saveState(true);
    renderRail();
    updateCtxRing();
    // 用持久化后的消息重画一次，保证气泡里的工具卡、验收卡与元信息一致
    renderInto($('#chatInner'), s);
    scrollToBottom(true);

    if (result.ended === 'abort') noteInChat('已停止本轮。可以调小任务范围或换更快的模型。', '');
    if (result.error && result.ended === 'error') noteInChat('本轮中断：' + result.error.message, 'bad');

    renderPanelsFromMeta(meta);
    refreshRailTitle();
  } catch (err) {
    finishTextSeg();
    noteInChat('出错了：' + (err.message || err), 'bad');
    trace('异常：' + err.message, 'bad');
  } finally {
    const r = run;
    run = null;
    toggleRunning(false);
    if (r) {
      r.approvals.forEach(resolve => resolve('deny'));
      r.approvals.clear();
      if (r.container) {
        const spin = r.container.querySelector('.spin');
        if (spin) spin.remove();
      }
    }
    store.saveState(true);
  }
}

function noteInChat(text, kind) {
  if (!run) {
    $('#chatInner').appendChild(noteNode(text, kind));
  } else {
    ensureRunContainer();
    run.flow.appendChild(noteNode(text, kind));
  }
  scrollToBottom();
}

/* ---------------- 事件 ---------------- */

function handleEvent(type, p) {
  switch (type) {
    case 'turn_start':
      ensureRunContainer();
      break;
    case 'contract':
      state.lastSpec = p;
      renderContract(p);
      trace(`契约：${p.steps} 步 / 修复 ${p.maxRepairs} 次 / 工具 ${p.tools.length} 个`);
      break;
    case 'intent':
      state.lastReading = p;
      renderIntent(p);
      trace(`意图[${p.source}] ${p.summary} · 把握 ${Math.round(p.confidence * 100)}%` + (p.fallback ? ` · 降级：${p.fallback}` : ''));
      break;
    case 'thread':
      store.setThread(curSession().id, { thread: p.thread, turns: p.turns });
      break;
    case 'assistant_delta':
      run.text += p.delta;
      scheduleTextRender();
      break;
    case 'reasoning_delta':
      run.reasoning += p.delta;
      break;
    case 'first_token':
      run.ttft = p.ms;
      trace(`首字 ${p.ms}ms`);
      break;
    case 'assistant_done': {
      if (run.reasoning && run.reasoning.trim()) {
        ensureRunContainer();
        const d = document.createElement('details');
        d.className = 'think';
        d.innerHTML = `<summary>思考过程 · ${run.reasoning.length} 字符</summary><div class="body">${esc(run.reasoning)}</div>`;
        run.flow.appendChild(d);
      }
      finishTextSeg();
      run.reasoning = '';
      trace(`模型输出 ${p.text.length} 字符 · ${p.ms}ms · 工具调用 ${p.toolCalls}`);
      break;
    }
    case 'tool_call': {
      ensureRunContainer();
      const node = toolNode({ name: p.name, ok: null, raw: p.raw }, false);
      node.dataset.id = p.id;
      run.flow.appendChild(node);
      const item = { id: p.id, name: p.name, raw: p.raw, ok: null };
      run.tools.push(item);
      run.blocks.push({ type: 'tool', item });
      scrollToBottom();
      break;
    }
    case 'tool_run': {
      const node = run.flow.querySelector(`[data-id="${p.id}"]`);
      if (node) { node.className = 'tool run'; node.querySelector('.r').textContent = '运行中'; }
      break;
    }
    case 'tool_result': {
      const item = run.tools.find(t => t.id === p.id);
      if (item) { item.ok = p.ok; item.output = p.output; item.ms = p.ms; item.args = p.args; }
      const node = run.flow.querySelector(`[data-id="${p.id}"]`);
      if (node) node.replaceWith(toolNode({ ...p }, true));
      trace(`工具 ${p.ok ? '完成' : '失败'} · ${p.ms}ms`, p.ok ? '' : 'warn');
      renderTools();
      break;
    }
    case 'approval_request':
    case 'approval': {
      ensureRunContainer();
      run.flow.appendChild(approvalNode(p));
      scrollToBottom();
      break;
    }
    case 'usage':
      state.lastUsage = (p.prompt || 0) + (p.completion || 0);
      state.lastPromptTokens = p.prompt || 0;
      {
        const usageText = $('#usageText');
        if (usageText) usageText.textContent = `本轮 ${fmtNum(state.lastUsage)} tok`;
      }
      updateCtxRing();
      break;
    case 'context':
      toast(`上下文超预算，已压缩：${fmtNum(p.before)} → ${fmtNum(p.after)} tok`);
      trace(`上下文压缩 ${p.before} → ${p.after}`, 'warn');
      break;
    case 'notice':
      noteInChat(p.text, p.kind);
      break;
    case 'verify_start':
      trace(`开始独立验收：${p.count} 条标准`);
      break;
    case 'verify': {
      run.checks = p.checks;
      if (p.checks && p.checks.length) {
        ensureRunContainer();
        const card = verifyCard(p.checks, p.repairs, (state.lastSpec && state.lastSpec.maxRepairs) || 0);
        run.flow.appendChild(card);
        run.blocks.push({ type: 'checks', checks: p.checks, repairs: p.repairs, maxRepairs: (state.lastSpec && state.lastSpec.maxRepairs) || 0 });
        renderVerify(p.checks, p.repairs);
        const pass = p.checks.filter(c => c.pass).length;
        trace(`验收 ${pass}/${p.checks.length} 通过`, pass === p.checks.length ? 'ok' : 'bad');
      } else {
        renderVerify([], 0, p.skipped);
        trace('验收：' + (p.skipped || '未触发'), 'warn');
      }
      scrollToBottom();
      break;
    }
    case 'repair':
      noteInChat(`验收未通过，第 ${p.attempt}/${p.max} 次有界修复：${p.failed.slice(0, 3).join('；')}`, '');
      trace(`有界修复 #${p.attempt}`, 'warn');
      break;
    case 'verify_failed':
      noteInChat('修复次数已用完，仍未通过验收。可以调整验收标准，或提高推理档位后重试。', 'bad');
      break;
    case 'file_written':
      break;
    case 'done':
      state.lastSpec = p.spec;
      if (p.reading) state.lastReading = p.reading;
      break;
    case 'error':
      trace('错误：' + p.message, 'bad');
      if (!p.aborted) noteInChat(p.message + (p.detail ? '\n' + String(p.detail).slice(0, 500) : ''), 'bad');
      else noteInChat('已停止本轮。', '');
      break;
    default:
      break;
  }
}

function toggleRunning(on) {
  $('#btnSend').disabled = on;
  $('#btnStop').hidden = !on;
  $('#input').disabled = on;
}

/* ---------------- 右栏 ---------------- */

function renderIntent(reading) {
  const pane = $('[data-pane="intent"]');
  if (!reading) {
    pane.innerHTML = '<div class="empty">还没有读数。</div>';
    return;
  }
  const pct = Math.round((reading.confidence || 0) * 100);
  const dims = (reading.dims || []).map(d => `<div class="dim ${d.p < 0.5 ? 'low' : ''}">
      <span>${esc(d.label)}</span><span class="bar"><i style="width:${Math.round(d.p * 100)}%"></i></span>
      <span class="v">${Math.round(d.p * 100)}%</span></div>`).join('');
  const fallback = reading.fallback ? `<div class="hintbar">模型版分析不可用，当前为规则推断：${esc(reading.fallback)}</div>` : '';
  const cmp = reading.source === 'model' && reading.ruleSummary
    ? `<div class="cmp">规则版读到「${esc(reading.ruleKind)}」，摘要「${esc(reading.ruleSummary)}」（${Math.round((reading.ruleConfidence || 0) * 100)}%），与模型版${reading.ruleSummary === reading.summary ? '一致' : '不同'}。</div>`
    : '';
  const clarify = reading.clarify && reading.clarify.q ? `<div class="ask">
      <div class="q">${esc(reading.clarify.q)}</div>
      <div class="opts">${(reading.clarify.options || []).map(o => `<button class="opt" data-fill="${esc(o)}">${esc(o)}</button>`).join('')}</div>
    </div>` : '';
  pane.innerHTML = `
    <div class="intent-main">${esc(reading.summary || '—')}</div>
    <div class="intent-sub">${esc(reading.kindLabel || '')} · 把握 ${pct}%
      <span class="badge-soft ${reading.source === 'model' ? 'model' : 'rule'}">${reading.source === 'model' ? '模型版' : '规则版'}</span>
      ${reading.ms ? `<span class="badge-soft">${(reading.ms / 1000).toFixed(1)}s</span>` : ''}
    </div>
    ${reading.thread ? `<div class="thread"><b>会话主线</b>${esc(reading.thread)}${reading.threadTurns ? `（贯穿 ${reading.threadTurns} 轮）` : ''}</div>` : ''}
    ${dims}
    ${(reading.signals && reading.signals.length) ? `<h4>判断依据</h4><div class="files">${reading.signals.map(x => `<span class="file" style="cursor:default">${esc(x)}</span>`).join('')}</div>` : ''}
    ${reading.unresolved && reading.unresolved.length ? `<h4>还没定下来</h4><div class="empty">${reading.unresolved.map(x => '· ' + esc(x)).join('<br>')}</div>` : ''}
    ${clarify}
    ${cmp}
    ${fallback}`;
  pane.querySelectorAll('[data-fill]').forEach(b => b.addEventListener('click', () => {
    $('#input').value = b.dataset.fill;
    autoGrow();
    $('#input').focus();
    b.parentElement.querySelectorAll('.opt').forEach(x => x.classList.remove('picked'));
    b.classList.add('picked');
  }));
}

function renderContract(spec) {
  if (!spec) return;
  const pane = $('[data-pane="plan"]');
  if (!pane) return;
  const steps = (spec.acceptance || []).map((c, i) => `<div class="check"><span class="cbox">${i + 1}</span><span>${esc(c)}</span></div>`).join('');
  pane.innerHTML = `
    <h4>任务契约</h4>
    <div class="kv"><span>目标</span><span style="font-family:var(--sans);font-size:11.5px">${esc(spec.goal.slice(0, 120))}</span></div>
    <div class="kv"><span>模式</span><span>${spec.runMode === 'plan' ? '计划（只读）' : '执行'}</span></div>
    <div class="kv"><span>权限</span><span>${esc(PERM_LABELS[spec.permission] || spec.permission)}</span></div>
    <div class="kv"><span>推理档位</span><span>${esc(spec.effortLabel || spec.effort)}</span></div>
    <div class="kv"><span>步数预算</span><span>${spec.steps}</span></div>
    <div class="kv"><span>修复上限</span><span>${spec.maxRepairs}</span></div>
    <div class="kv"><span>独立验收</span><span>${spec.reviewEnabled ? '开' : '关'}</span></div>
    <h4>工具白名单</h4>
    <div class="files">${spec.tools.map(t => `<span class="file" style="cursor:default">${esc(t)}</span>`).join('')}</div>
    <h4>验收标准</h4>
    ${steps || '<div class="empty">没有设置验收标准：本轮不会触发逐条判定。</div>'}
    <h4>计划</h4>
    <div id="planSteps" class="empty">等模型开始调用工具后，这里按顺序显示步骤。</div>`;
  renderTools();
}

function renderTools() {
  const pane = $('[data-pane="tools"]');
  if (!pane) return;
  const tools = run ? run.tools : (state.lastTools || []);
  if (!tools.length) {
    pane.innerHTML = '<div class="empty">还没有工具调用。写文件、算数、抓网页都会记在这里。</div>';
    return;
  }
  pane.innerHTML = tools.map(t => `<div class="kv" style="align-items:flex-start">
      <span style="font-family:var(--mono);font-size:11px">${esc(t.name)}</span>
      <span style="font-family:var(--sans);font-size:11px;color:${t.ok === false ? 'var(--bad)' : t.ok ? 'var(--muted)' : 'var(--faint)'}">
        ${t.ok === true ? '完成' : t.ok === false ? '失败' : '运行中'}${t.ms ? ' · ' + t.ms + 'ms' : ''}</span>
    </div>`).join('');
  const plan = $('#planSteps');
  if (plan) {
    plan.className = '';
    plan.innerHTML = tools.map((t, i) => `<div class="plan-step ${t.ok === true ? 'done' : t.ok === false ? '' : 'run'}">
      <i>${t.ok === true ? '✓' : t.ok === false ? '!' : i + 1}</i><span>${esc(t.name)}</span></div>`).join('');
  }
}

function renderVerify(checks, repairs, skipped) {
  const pane = $('[data-pane="verify"]');
  if (!pane) return;
  if (!checks || !checks.length) {
    pane.innerHTML = `<div class="empty">${esc(skipped || '本轮没有触发验收。')}</div>`;
    return;
  }
  const pass = checks.filter(c => c.pass).length;
  pane.innerHTML = `<h4>逐条判定 · ${pass}/${checks.length} 通过${repairs ? ` · 修复 ${repairs} 次` : ''}</h4>
    ${checks.map(c => `<div class="check ${c.pass ? 'ok' : 'bad'}">
      <span class="cbox">${c.pass ? '✓' : '✕'}</span>
      <span>${esc(c.criterion)}<span class="why">${esc(c.reason || '')}${c.source ? ' · ' + (c.source === 'rule' ? '确定性' : c.source === 'reviewer' ? '独立验收' : '仅提示词') : ''}</span></span>
    </div>`).join('')}`;
}

function restorePanels(meta) {
  state.lastTools = meta.tools || [];
  if (meta.reading) renderIntent(meta.reading);
  if (meta.contract) renderContract(meta.contract);
  if (meta.tools && meta.tools.length) renderTools();
  if (meta.checks) renderVerify(meta.checks, meta.repairs);
}
function renderPanelsFromMeta(meta) {
  if (meta.contract) renderContract(meta.contract);
  state.lastTools = meta.tools || [];
  renderTools();
  if (meta.checks) renderVerify(meta.checks, meta.repairs, meta.checks.length ? '' : '本轮没有触发验收。');
}

/* ---------------- 设置 ---------------- */

function renderPresets() {
  const s = store.settings();
  const cur = PRESETS.find(p => p.baseUrl && s.baseUrl && p.baseUrl.replace(/\/$/, '') === s.baseUrl.replace(/\/$/, '')) ||
    PRESETS.find(p => p.id === s.provider) || PRESETS.find(p => p.id === 'custom');
  $('#presets').innerHTML = PRESETS.map(p => `<button type="button" data-preset="${p.id}" class="${p.id === cur.id ? 'on' : ''}">${esc(p.name)}</button>`).join('');
  $('#presets').querySelectorAll('[data-preset]').forEach(b => b.addEventListener('click', () => {
    const p = PRESETS.find(x => x.id === b.dataset.preset);
    $('#presets').querySelectorAll('button').forEach(x => x.classList.remove('on'));
    b.classList.add('on');
    if (p.baseUrl) { $('#setBaseUrl').value = p.baseUrl; $('#setModel').value = p.model; }
    $('#corsHint').hidden = !p.local;
    state._presetId = p.id;
  }));
}

function switchSettingsTab(tab) {
  $$('#setTabs button').forEach(b => b.classList.toggle('on', b.dataset.settab === tab));
  $$('.set-pane').forEach(p => p.classList.toggle('on', p.dataset.setpane === tab));
}

function applyFontSize() {
  const size = Math.max(12, Math.min(20, Number(store.settings().fontSize) || 14));
  document.documentElement.style.setProperty('--chat-font', size + 'px');
}

function applyModeDefaults() {
  const s = store.settings();
  state.ui.perm = s.defaultPerm || state.ui.perm || 'smart';
  state.ui.effort = s.defaultEffort || state.ui.effort || 'medium';
  state.ui.mode = s.defaultMode || state.ui.mode || 'act';
  applyFontSize();
}

function fillSettings() {
  const s = store.settings();
  $('#setBaseUrl').value = s.baseUrl || '';
  $('#setApiKey').value = s.apiKey || '';
  $('#setModel').value = s.model || '';
  $('#setTemp').value = s.temp;
  $('#setMaxTokens').value = s.maxTokens;
  $('#setReviewModel').value = s.reviewModel || '';
  $('#setEffortPass').checked = !!s.effortPass;
  $('#setCtx').value = s.ctxTokens;
  $('#setIntentTimeout').value = s.intentTimeout;
  $('#setIntentPanel').checked = s.intentPanel !== false;
  $('#setFetchProxy').value = s.fetchProxy || '';
  $('#setSearchApi').value = s.searchApi || '';
  $('#setDefaultPerm').value = s.defaultPerm || 'smart';
  $('#setDefaultEffort').value = s.defaultEffort || 'medium';
  $('#setDefaultMode').value = s.defaultMode || 'act';
  $('#setFontSize').value = s.fontSize || 14;
  $('#setAccountEmail').textContent = $('#userEmail').textContent || '—';
  $('#setAccountAvatar').textContent = $('#userAvatar').textContent || 'Z';
  state._presetId = s.provider || 'custom';
  renderPresets();
  $('#corsHint').hidden = !(s.baseUrl || '').includes('127.0.0.1') && !(s.baseUrl || '').includes('localhost');
}

function openSettings(tab = 'account') {
  fillSettings();
  switchSettingsTab(tab);
  $('#passwordForm').hidden = true;
  $('#settingsModal').hidden = false;
  syncScrim();
}

function closeSettings() {
  $('#settingsModal').hidden = true;
  syncScrim();
}

function readSettings() {
  return {
    provider: state._presetId || 'custom',
    baseUrl: $('#setBaseUrl').value.trim(),
    apiKey: $('#setApiKey').value.trim(),
    model: $('#setModel').value.trim(),
    temp: Math.max(0, Math.min(2, Number($('#setTemp').value) || 0.6)),
    maxTokens: Math.max(0, Number($('#setMaxTokens').value) || 0),
    reviewModel: $('#setReviewModel').value.trim(),
    effortPass: $('#setEffortPass').checked,
    ctxTokens: Math.max(2000, Number($('#setCtx').value) || 12000),
    intentTimeout: Math.max(3, Number($('#setIntentTimeout').value) || 15),
    intentPanel: $('#setIntentPanel').checked,
    fetchProxy: $('#setFetchProxy').value.trim(),
    searchApi: $('#setSearchApi').value.trim(),
    defaultPerm: $('#setDefaultPerm').value,
    defaultEffort: $('#setDefaultEffort').value,
    defaultMode: $('#setDefaultMode').value,
    fontSize: Math.max(12, Math.min(20, Number($('#setFontSize').value) || 14))
  };
}

function saveSettings() {
  const next = readSettings();
  if (next.baseUrl && !/^https?:\/\//i.test(next.baseUrl)) {
    toast('Base URL 需要以 http:// 或 https:// 开头', 'err');
    return;
  }
  Object.assign(store.settings(), next);
  store.saveState(true);
  applyModeDefaults();
  closeSettings();
  syncComposer();
  updateProviderPill();
  refreshWelcomeIfEmpty();
  toast('设置已保存', 'ok');
}

/* ---------------- 账户与连接测试 ---------------- */

function pwHint(text, bad = false) {
  const box = $('#pwHint');
  box.textContent = text;
  box.hidden = !text;
  box.classList.toggle('bad', bad);
}

function showPasswordForm(show) {
  $('#passwordForm').hidden = !show;
  pwHint('');
  if (show) $('#pwCurrent').focus();
}

async function savePassword() {
  const current = $('#pwCurrent').value;
  const next = $('#pwNext').value;
  const confirm = $('#pwConfirm').value;
  if (next.length < 8) { pwHint('新密码至少 8 位', true); return; }
  if (next !== confirm) { pwHint('两次输入的新密码不一致', true); return; }
  const btn = $('#btnPwSave');
  btn.disabled = true;
  btn.textContent = '保存中…';
  try {
    await store.changePassword(current, next);
    $('#pwCurrent').value = '';
    $('#pwNext').value = '';
    $('#pwConfirm').value = '';
    showPasswordForm(false);
    toast('密码已更新，API Key 已用新密钥重新加密', 'ok');
  } catch (err) {
    pwHint(err.message || String(err), true);
  } finally {
    btn.disabled = false;
    btn.textContent = '保存新密码';
  }
}

async function testConnection() {
  const tmp = readSettings();
  const out = $('#testResult');
  if (!tmp.baseUrl) { out.textContent = '先填 Base URL'; return; }
  out.textContent = '测试中…';
  try {
    const models = await listModels(tmp);
    out.textContent = models.length
      ? `连接成功 · ${models.length} 个模型：${models.slice(0, 6).join('、')}`
      : '连接成功，但服务没有返回模型列表';
    if (!tmp.model && models.length) $('#setModel').value = models[0];
  } catch (err) {
    out.textContent = '连接失败：' + (err.message || err) + '（也可能是 CORS 限制）';
  }
}

function updateProviderPill() {  const s = store.settings();
  const dot = $('#providerDot');
  const text = $('#providerText');
  if (!dot || !text) return;
  dot.className = 'dot';
  if (!s.baseUrl || !s.model) { text.textContent = '未配置模型'; return; }
  let host = s.baseUrl;
  try { host = new URL(s.baseUrl).host; } catch {}
  text.textContent = `${s.model} · ${host}`;
  dot.classList.add('ok');
}

async function fetchModels() {
  const tmp = readSettings();
  if (!tmp.baseUrl) { toast('先填 Base URL', 'err'); return; }
  const btn = $('#btnFetchModels');
  btn.disabled = true;
  btn.textContent = '…';
  try {
    const models = await listModels(tmp);
    models.sort();
    $('#modelList').innerHTML = models.map(m => `<option value="${esc(m)}">`).join('');
    if (!tmp.model && models.length) $('#setModel').value = models[0];
    toast(`拿到 ${models.length} 个模型`, 'ok');
  } catch (err) {
    toast(err.message + '（也可能是 CORS 限制）', 'err');
  } finally {
    btn.disabled = false;
    btn.textContent = '拉取';
  }
}

function clearConversation() {
  const s = curSession();
  if (!s.messages.length) { toast('当前对话还是空的'); return; }
  if (!confirm('清空当前对话的消息？')) return;
  s.messages = [];
  s.title = '新对话';
  store.saveState(true);
  renderRail();
  renderSession(true);
  refreshWelcomeIfEmpty();
}

function refreshWelcomeIfEmpty() {
  const sess = curSession();
  if (!sess.messages.length) {
    const inner = $('#chatInner');
    inner.innerHTML = '';
    const w = document.createElement('div');
    w.innerHTML = renderWelcome();
    inner.appendChild(w.firstElementChild);
    $('#wSet') && $('#wSet').addEventListener('click', () => openSettings('model'));
    $('#wTask') && $('#wTask').addEventListener('click', () => {
      $('#input').value = '写一份 Zgent 在线版的使用说明，包含「## 结论」「## 风险」，至少 600 字';
      autoGrow();
      $('#input').focus();
    });
  }
}

/* ---------------- 导出 / 导入 ---------------- */

function exportSession() {
  const s = curSession();
  const lines = [`# ${s.title}`, '', `> 导出时间：${new Date().toLocaleString('zh-CN')} · Zgent 在线版`, ''];
  for (const m of s.messages) {
    if (m.role === 'user') lines.push('## 你', '', m.content, '');
    else if (m.role === 'assistant') {
      lines.push('## Zgent', '', m.content || '', '');
      if (m.meta && m.meta.checks && m.meta.checks.length) {
        lines.push('**验收**', '', ...m.meta.checks.map(c => `- ${c.pass ? '[x]' : '[ ]'} ${c.criterion} —— ${c.reason || ''}`), '');
      }
    }
  }
  downloadText(`${s.title.replace(/[\\/:*?"<>|]/g, '_') || 'zgent-会话'}.md`, lines.join('\n'));
}

function downloadText(name, text) {
  const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 3000);
}

function exportAll() {
  downloadText('zgent-online-backup.json', store.exportAll());
}

function importAllFile(file) {
  const reader = new FileReader();
  reader.onload = () => {
    try {
      store.importAll(String(reader.result));
      state = store.S();
      location.reload();
    } catch (err) { toast('导入失败：' + err.message, 'err'); }
  };
  reader.readAsText(file);
}

async function wipeAll() {
  if (!confirm('清空这台浏览器里的全部 Zgent 数据？会话、虚拟工作区文件与设置都会删除，且无法撤销。')) return;
  await store.wipeAll();
  location.reload();
}

/* ---------------- 绑定 ---------------- */

function autoGrow() {
  const t = $('#input');
  t.style.height = 'auto';
  t.style.height = Math.min(180, Math.max(46, t.scrollHeight)) + 'px';
}

function syncScrim() {
  const modal = !$('#settingsModal').hidden;
  const drawer = document.body.classList.contains('rail-open') || document.body.classList.contains('side-open');
  $('#scrim').hidden = !(modal || drawer);
}

function switchTab(tab) {
  state.ui.tab = tab;
  store.saveState();
  $$('#tabs button[data-tab]').forEach(b => b.setAttribute('aria-selected', String(b.dataset.tab === tab)));
  $$('.pane').forEach(p => p.classList.toggle('on', p.dataset.pane === tab));
}

function bind() {
  $('#input').addEventListener('input', autoGrow);
  $('#input').addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      send($('#input').value);
    }
  });
  $('#btnSend').addEventListener('click', () => send($('#input').value));
  $('#btnStop').addEventListener('click', () => {
    if (run) { run.abort.abort(); toast('已请求停止'); }
  });

  $('#sessionList').addEventListener('click', e => {
    const del = e.target.closest('[data-del]');
    if (del) {
      e.stopPropagation();
      const s = store.getSession(del.dataset.del);
      if (s && confirm(`删除会话「${s.title}」？`)) {
        store.deleteSession(del.dataset.del);
        state = store.S();
        renderRail();
        renderSession(true);
      }
      return;
    }
    const item = e.target.closest('[data-session]');
    if (!item) return;
    state.ui.activeSession = item.dataset.session;
    const sess = store.getSession(item.dataset.session);
    if (sess) state.ui.activeWs = sess.wsId;
    store.saveState();
    renderRail();
    renderSession(true);
  });

  $('#sessionList').addEventListener('dblclick', e => {
    const item = e.target.closest('[data-session]');
    if (!item) return;
    const s = store.getSession(item.dataset.session);
    if (!s) return;
    const name = prompt('重命名会话', s.title);
    if (name == null) return;
    store.renameSession(s.id, name.trim());
    renderRail();
  });

  $('#btnNewChat').addEventListener('click', () => {
    store.createSession(state.ui.activeWs);
    state = store.S();
    renderRail();
    renderSession(true);
    refreshWelcomeIfEmpty();
    $('#input').focus();
  });

  const userPop = $('#userPop');
  $('#btnUserMenu').addEventListener('click', e => {
    e.stopPropagation();
    userPop.hidden = !userPop.hidden;
  });
  document.addEventListener('click', e => {
    if (userPop.hidden) return;
    if (e.target.closest('#railUser') || e.target.closest('#userPop')) return;
    userPop.hidden = true;
  });
  userPop.addEventListener('click', e => {
    const btn = e.target.closest('[data-user]');
    if (!btn) return;
    userPop.hidden = true;
    if (btn.dataset.user === 'settings') openSettings();
    else if (btn.dataset.user === 'clear') clearConversation();
    else if (btn.dataset.user === 'export') exportSession();
    else if (btn.dataset.user === 'logout') logoutAccount();
  });

  $('#providerPill').addEventListener('click', () => openSettings('model'));
  $('#setTabs').addEventListener('click', e => {
    const btn = e.target.closest('[data-settab]');
    if (btn) switchSettingsTab(btn.dataset.settab);
  });
  $('#btnChangePassword').addEventListener('click', () => showPasswordForm(true));
  $('#btnPwCancel').addEventListener('click', () => showPasswordForm(false));
  $('#btnPwSave').addEventListener('click', savePassword);
  $('#btnLogout').addEventListener('click', logoutAccount);
  $('#btnTestConn').addEventListener('click', testConnection);
  $('#btnSettingsClose').addEventListener('click', closeSettings);
  $('#btnSaveSettings').addEventListener('click', saveSettings);
  $('#btnShowKey').addEventListener('click', () => {
    const i = $('#setApiKey');
    i.type = i.type === 'password' ? 'text' : 'password';
    $('#btnShowKey').textContent = i.type === 'password' ? '显示' : '隐藏';
  });
  $('#btnFetchModels').addEventListener('click', fetchModels);
  $('#btnExportAll').addEventListener('click', exportAll);
  $('#btnImportAll').addEventListener('click', () => $('#importFile').click());
  $('#importFile').addEventListener('change', e => e.target.files[0] && importAllFile(e.target.files[0]));
  $('#btnWipe').addEventListener('click', wipeAll);

  $('#scrim').addEventListener('click', () => {
    document.body.classList.remove('rail-open', 'side-open');
    $('#settingsModal').hidden = true;
    syncScrim();
  });

  $('#btnRail').addEventListener('click', () => {
    document.body.classList.toggle('rail-open');
    document.body.classList.remove('side-open');
    syncScrim();
  });
  $('#btnIntent').addEventListener('click', () => {
    document.body.classList.toggle('side-open');
    document.body.classList.remove('rail-open');
    syncScrim();
  });
  $('#btnSideClose').addEventListener('click', () => {
    document.body.classList.remove('side-open');
    syncScrim();
  });

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      if (!$('#settingsModal').hidden) { closeSettings(); return; }
      document.body.classList.remove('rail-open', 'side-open');
    }
    if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
      e.preventDefault();
      $('#input').focus();
    }
  });
}

function renderSession(reset) {
  const sess = curSession();
  const inner = $('#chatInner');
  renderInto(inner, sess);
  if (reset) traceLines = traceLines.slice(0, 0);
  syncComposer();
  updateProviderPill();
}

function refreshRailTitle() {
  const s = curSession();
  const item = $('#sessionList').querySelector(`[data-session="${s.id}"] .t`);
  if (item) item.textContent = s.title;
}

/* ---------------- 本地账户 ---------------- */

function setAuthMode(mode) {
  authMode = mode;
  const register = mode === 'register';
  $('#authTitle').textContent = register ? '创建本地账户' : '登录';
  $('#authSub').textContent = register
    ? '账号只存在这台浏览器；API Key 会用你的密码派生密钥加密保存。'
    : '输入邮箱和密码，解锁这台浏览器里的账号与加密密钥。';
  $('#authConfirmRow').hidden = !register;
  $('#authConfirm').required = register;
  $('#authPassword').autocomplete = register ? 'new-password' : 'current-password';
  $('#authSubmit').textContent = register ? '创建并进入' : '登录';
  $('#authSwitch').textContent = register ? '已有账号？直接登录' : '还没有账号？创建账户';
  $('#authError').hidden = true;
}

function authError(message) {
  const box = $('#authError');
  box.textContent = message;
  box.hidden = false;
}

async function submitAuth(event) {
  event.preventDefault();
  if (authBusy) return;
  const email = $('#authEmail').value.trim();
  const password = $('#authPassword').value;
  const confirm = $('#authConfirm').value;
  const problem = auth.validate(email, password);
  if (problem) { authError(problem); return; }
  if (authMode === 'register' && confirm !== password) {
    authError('两次输入的密码不一致');
    return;
  }
  authBusy = true;
  $('#authSubmit').disabled = true;
  $('#authSubmit').textContent = authMode === 'register' ? '创建中…' : '登录中…';
  try {
    const account = authMode === 'register'
      ? await auth.register(email, password)
      : await auth.login(email, password);
    await store.openAccount(account.id, account.key);
    if (authMode === 'register') {
      const legacy = store.takeLegacyState();
      if (legacy) store.adoptState(legacy);
    }
    enterApp(account);
  } catch (err) {
    authError(err.message || String(err));
    $('#authSubmit').disabled = false;
    $('#authSubmit').textContent = authMode === 'register' ? '创建并进入' : '登录';
  } finally {
    authBusy = false;
  }
}

function enterApp(account) {
  $('#auth').hidden = true;
  document.body.classList.remove('locked');
  $('#userEmail').textContent = account.email;
  $('#userAvatar').textContent = (account.email[0] || 'z').toUpperCase();
  state = store.S();
  applyModeDefaults();
  if (!appBound) {
    appBound = true;
    bind();
    $('#chatScroll').addEventListener('scroll', () => {}, { passive: true });
  }
  renderRail();
  renderSession(true);
  switchTab('intent');
  updateProviderPill();
  syncComposer();
  $('#input').focus();
  if (!store.settings().baseUrl || !store.settings().model) {
    toast('先在设置里配置模型，然后开始对话', '');
  }
}

function logoutAccount() {
  store.lockAccount();
  location.reload();
}

function initAuth() {
  const list = auth.accounts();
  setAuthMode(list.length ? 'login' : 'register');
  if (list.length) $('#authEmail').value = auth.lastEmail();
  $('#auth').hidden = false;
  document.body.classList.add('locked');
  $('#authForm').addEventListener('submit', submitAuth);
  $('#authSwitch').addEventListener('click', () => {
    setAuthMode(authMode === 'login' ? 'register' : 'login');
  });
}

initAuth();
