/* 浏览器端 harness：任务契约、工具网关、审批、验收、有界修复、上下文预算、证据记忆、用量统计 */

import { streamChat, reviewOutput, ProviderError } from './provider.js';
import { ruleIntent, modelIntent } from './intent.js';

export const EFFORT = {
  low:    { steps: 4,  repairs: 0, label: '低' },
  medium: { steps: 8,  repairs: 1, label: '中' },
  high:   { steps: 14, repairs: 2, label: '高' },
  xhigh:  { steps: 20, repairs: 3, label: '极高' },
  max:    { steps: 28, repairs: 4, label: '最高' }
};

export const PERM_LABELS = {
  ask: '每次询问', smart: '智能授权', auto: '全部放行', readonly: '只读模式'
};

export function estTokens(text) {
  const s = String(text || '');
  if (!s) return 0;
  const cjk = (s.match(/[\u3000-\u303f\u3400-\u9fff\uff00-\uffef]/g) || []).length;
  return Math.ceil(cjk * 1.05 + (s.length - cjk) / 3.9);
}

const MAX_TOOL_OUT = 9000;

function clip(s, n = MAX_TOOL_OUT) {
  const t = String(s == null ? '' : s);
  return t.length > n ? t.slice(0, n) + `\n…（已截断，共 ${t.length} 字符）` : t;
}

function safePath(p) {
  const raw = String(p || '').replace(/\\/g, '/').trim();
  const path = raw.replace(/^\.?\//, '').replace(/\/+/g, '/');
  if (!path) throw new Error('路径不能为空');
  if (path.startsWith('/') || path.includes('../') || /^[a-zA-Z]:/.test(path)) {
    throw new Error('路径越界：只能在工作区根目录内操作');
  }
  if (path === '.zgent' || path.startsWith('.zgent/')) {
    throw new Error('.zgent 状态目录是写保护的');
  }
  return path;
}

/* ---------------- 工具 ---------------- */

export function buildTools({ runMode, permission }) {
  const readonly = permission === 'readonly' || runMode === 'plan';
  const read = [
    {
      name: 'list_dir',
      risk: 'read',
      description: '列出工作区某个目录下的文件。path 为空或 "/" 表示根目录。',
      parameters: { type: 'object', properties: { path: { type: 'string', description: '目录路径，留空表示根目录' } } }
    },
    {
      name: 'read_file',
      risk: 'read',
      description: '读取工作区里一个文本文件的内容。读不到就如实说读不到，不要编造内容。',
      parameters: { type: 'object', properties: { path: { type: 'string' } }, required: ['path'] }
    },
    {
      name: 'calc',
      risk: 'compute',
      description: '计算一个算术表达式，支持 + - * / % 与括号。用于把数字算准。',
      parameters: {
        type: 'object',
        properties: { expression: { type: 'string', description: '例如 (12*38+7)/3' } },
        required: ['expression']
      }
    }
  ];
  if (readonly) return read;
  return read.concat([
    {
      name: 'write_file',
      risk: 'write',
      description: '把完整内容写入工作区文件；目录不存在会自动创建，已有文件会被整体覆盖。交付文档必须真的写进文件。',
      parameters: {
        type: 'object',
        properties: { path: { type: 'string' }, content: { type: 'string' } },
        required: ['path', 'content']
      }
    },
    {
      name: 'make_dir',
      risk: 'write',
      description: '创建一个目录（虚拟工作区里以空目录占位）。',
      parameters: { type: 'object', properties: { path: { type: 'string' } }, required: ['path'] }
    },
    {
      name: 'delete_file',
      risk: 'delete',
      description: '删除工作区里的一个文件。破坏性操作，只在任务明确要求时使用。',
      parameters: { type: 'object', properties: { path: { type: 'string' } }, required: ['path'] }
    },
    {
      name: 'js_eval',
      risk: 'exec',
      description: '在无网络的浏览器沙箱里运行一段 JavaScript 并返回结果，用来验证算法或做数据变换。不能访问 DOM 与网络。',
      parameters: { type: 'object', properties: { code: { type: 'string' } }, required: ['code'] }
    }
  ]).concat([
    {
      name: 'web_fetch',
      risk: 'net',
      description: '抓取一个网页并转成纯文本。受浏览器跨域限制，失败时如实说明，不要编造网页内容。',
      parameters: { type: 'object', properties: { url: { type: 'string' } }, required: ['url'] }
    },
    {
      name: 'web_search',
      risk: 'net',
      description: '联网搜索。需要用户在设置里配置搜索端点（SearXNG JSON），否则会失败——失败就说明没搜到。',
      parameters: { type: 'object', properties: { query: { type: 'string' } }, required: ['query'] }
    }
  ]);
}

export function toolSchemas(tools) {
  return tools.map(t => ({ type: 'function', function: { name: t.name, description: t.description, parameters: t.parameters } }));
}

function parseArgs(raw) {
  if (raw == null || raw === '') return {};
  if (typeof raw === 'object') return raw;
  try { return JSON.parse(raw); } catch { throw new Error('工具参数不是合法 JSON：' + String(raw).slice(0, 120)); }
}

async function runTool(name, args, { settings, fs, signal, emit }) {
  const t0 = performance.now();
  const done = (output, ok = true) => ({ ok, output: clip(output), ms: Math.round(performance.now() - t0) });
  try {
    if (name === 'list_dir') {
      const p = args.path ? safePath(args.path) : '';
      const files = await fs.list();
      const rows = files
        .filter(f => !f.path.endsWith('/.keep'))
        .filter(f => (p ? f.path.startsWith(p.replace(/\/$/, '') + '/') : true))
        .map(f => `${f.path}  ${f.size} B`);
      const dirs = new Set();
      for (const f of files) {
        const parts = f.path.split('/');
        for (let i = 1; i < parts.length; i++) {
          const d = parts.slice(0, i).join('/');
          if (p ? d.startsWith(p + '/') : true) dirs.add(d);
        }
      }
      const body = [...[...dirs].sort().map(d => d + '/'), ...rows.sort()].join('\n');
      return done(body || '（目录为空）');
    }
    if (name === 'read_file') {
      const p = safePath(args.path);
      const content = await fs.read(p);
      if (content == null) return done(`文件不存在：${p}。先 list_dir 看实际有哪些文件。`, false);
      return done(content);
    }
    if (name === 'write_file') {
      const p = safePath(args.path);
      if (typeof args.content !== 'string') return done('content 必须是字符串', false);
      await fs.write(p, args.content);
      emit && emit('file_written', { path: p, size: args.content.length });
      return done(`已写入 ${p}（${args.content.length} 字符）`);
    }
    if (name === 'make_dir') {
      const p = safePath(args.path);
      await fs.writeDir(p);
      return done(`已创建目录 ${p}`);
    }
    if (name === 'delete_file') {
      const p = safePath(args.path);
      const exists = await fs.read(p);
      if (exists == null) return done(`文件不存在：${p}`, false);
      await fs.remove(p);
      return done(`已删除 ${p}`);
    }
    if (name === 'calc') {
      const expr = String(args.expression || '').trim();
      if (!/^[\d\s+\-*/%().,]{1,200}$/.test(expr)) return done('只支持数字与 + - * / % 与括号', false);
      const fn = new Function(`"use strict";return (${expr});`);
      const val = fn();
      if (!Number.isFinite(val)) return done('计算结果不是有限数：' + String(val), false);
      return done(`${expr} = ${val}`);
    }
    if (name === 'js_eval') {
      const out = await evalInWorker(String(args.code || ''), 5000, signal);
      return done(out);
    }
    if (name === 'web_fetch') {
      const url = String(args.url || '');
      if (!/^https?:\/\//i.test(url)) return done('只支持 http/https 链接', false);
      const target = settings.fetchProxy ? settings.fetchProxy.replace(/\/$/, '') + '/' + url : url;
      let res;
      try {
        res = await fetch(target, { signal, headers: {} });
      } catch (err) {
        return done(`抓取失败：${err.message}。多半是该站点不允许浏览器跨域读取；可在设置里配置抓取代理前缀。`, false);
      }
      if (!res.ok) return done(`抓取失败：HTTP ${res.status}`, false);
      const ctype = res.headers.get('content-type') || '';
      let body = await res.text();
      if (/html/i.test(ctype)) body = body
        .replace(/<script[\s\S]*?<\/script>/gi, ' ')
        .replace(/<style[\s\S]*?<\/style>/gi, ' ')
        .replace(/<[^>]+>/g, ' ')
        .replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
        .replace(/\s{2,}/g, ' ');
      return done(body.slice(0, 12000));
    }
    if (name === 'web_search') {
      const q = String(args.query || '').trim();
      if (!q) return done('query 不能为空', false);
      if (!settings.searchApi) {
        return done('没有配置搜索端点：联网搜索需要用户在设置里填 SearXNG JSON 端点。请如实告诉用户没搜到，不要编造结果。', false);
      }
      const u = new URL(settings.searchApi);
      u.searchParams.set('q', q);
      u.searchParams.set('format', 'json');
      let res;
      try { res = await fetch(u.toString(), { signal }); }
      catch (err) { return done('搜索请求失败：' + err.message, false); }
      if (!res.ok) return done(`搜索失败：HTTP ${res.status}`, false);
      const data = await res.json().catch(() => null);
      if (!data || !Array.isArray(data.results)) return done('搜索端点没有返回 results 数组', false);
      const rows = data.results.slice(0, 6).map((r, i) =>
        `${i + 1}. ${r.title || ''}\n   ${r.url || ''}\n   ${(r.content || '').slice(0, 240)}`);
      return done(rows.join('\n\n') || '没有结果');
    }
    return done('未知工具：' + name, false);
  } catch (err) {
    return done(err.message || String(err), false);
  }
}

function evalInWorker(code, timeoutMs, signal) {
  return new Promise(resolve => {
    const src = `
      self.fetch = undefined; self.XMLHttpRequest = undefined; self.importScripts = undefined;
      const logs = [];
      self.console = { log: (...a) => logs.push(a.map(x => { try { return typeof x === 'string' ? x : JSON.stringify(x); } catch { return String(x); } }).join(' ')),
                       warn: (...a) => logs.push('[warn] ' + a.join(' ')), error: (...a) => logs.push('[err] ' + a.join(' ')) };
      self.onmessage = async (e) => {
        try {
          const fn = new Function('"use strict";return (async()=>{' + e.data.code + '})()');
          const val = await fn();
          let out = val === undefined ? '' : (typeof val === 'string' ? val : JSON.stringify(val));
          self.postMessage({ ok: true, out: (logs.join('\\n') + (out ? '\\n' + out : '')).trim() });
        } catch (err) { self.postMessage({ ok: false, out: (logs.join('\\n') + '\\n' + (err && err.message || err)).trim() }); }
      };`;
    const blob = new Blob([src], { type: 'text/javascript' });
    const worker = new Worker(URL.createObjectURL(blob));
    let settled = false;
    const finish = (ok, out) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try { worker.terminate(); } catch {}
      resolve((ok ? '' : '沙箱报错：') + (out || '（无输出）'));
    };
    const timer = setTimeout(() => finish(false, `执行超时（${timeoutMs / 1000}s）`), timeoutMs);
    worker.onmessage = e => finish(e.data.ok, e.data.out);
    worker.onerror = e => finish(false, e.message || 'worker error');
    if (signal) signal.addEventListener('abort', () => finish(false, '已中断'), { once: true });
    worker.postMessage({ code });
  });
}

/* ---------------- 上下文预算 ---------------- */

export function compressMessages(messages, budget) {
  const size = arr => arr.reduce((a, m) => a + estTokens(m.content) + estTokens(JSON.stringify(m.tool_calls || '')), 0);
  const before = size(messages);
  if (before <= budget) return { messages, before, after: before, compressed: false };

  let work = messages.map(m => ({ ...m }));
  const sys = work[0];

  // 1) 裁旧工具输出：保留最近 3 条原文
  const toolIdx = work.map((m, i) => (m.role === 'tool' ? i : -1)).filter(i => i >= 0);
  const keep = new Set(toolIdx.slice(-3));
  for (const i of toolIdx) {
    if (keep.has(i)) continue;
    if (String(work[i].content || '').length > 200) {
      work[i].content = '[较早的工具输出已压缩] ' + String(work[i].content).slice(0, 160);
    }
  }

  // 2) 丢最老轮次，把要点并进系统提示
  if (size(work) > budget) {
    const dropped = [];
    while (work.length > 8 && size(work) > budget) {
      dropped.push(work.splice(1, 1)[0]);
    }
    const brief = dropped
      .filter(m => m.role === 'user' || m.role === 'assistant')
      .map(m => String(m.content || '').replace(/\s+/g, ' ').slice(0, 90)).filter(Boolean).slice(-6).join(' / ');
    if (brief) sys.content += `\n\n[上下文压缩] 更早的轮次已省略，要点：${brief}`;
  }

  // 3) 逐条截断最长的消息，直到进入预算
  let guard = 0;
  while (size(work) > budget && guard++ < 60) {
    let idx = -1, max = 0;
    for (let i = 1; i < work.length; i++) {
      const s = estTokens(work[i].content);
      if (s > max) { max = s; idx = i; }
    }
    if (idx < 0 || max < 120) break;
    const keepTokens = Math.max(90, Math.floor(max * 0.55));
    const chars = Math.max(180, Math.floor(keepTokens * 2.2));
    work[idx].content = String(work[idx].content).slice(0, chars) + '\n…（已压缩）';
  }

  // 4) 仍超预算时硬丢中间轮次，保证能继续跑
  while (size(work) > budget && work.length > 3) work.splice(1, 1);

  return { messages: work, before, after: size(work), compressed: true };
}

/* ---------------- 系统提示 ---------------- */

const SKILL_PROMPTS = {
  code: '当前技能：编码。先只读调查再动手，改动尽量小；交付前说明改了什么、怎么验证。',
  research: '当前技能：调研。多源检索并交叉核对，每个结论尽量给出来源；不得编造链接或数据，找不到就说找不到。',
  tutor: '当前技能：学习。先判断用户水平，再决定从哪一层讲；用一个可操作的小例子收尾。',
  writer: '当前技能：写作。结构先行、逐段打磨；按验收标准控制篇幅与章节。',
  explore: '当前技能：探索。先摸清现状与边界，再给可选路径与取舍，不急着改东西。',
  play: '当前技能：陪玩。把任务拆成可玩的小步骤，每一步都有可见反馈。'
};

function pickSkill(goal, skill) {
  if (skill && skill !== 'auto') return skill;
  if (/修复|改|重构|测试|代码|bug/i.test(goal)) return 'code';
  if (/调研|对比|报告|研究/.test(goal)) return 'research';
  if (/学习|教我|入门/.test(goal)) return 'tutor';
  if (/写|文档|润色/.test(goal)) return 'writer';
  return '';
}

function systemPrompt({ spec, skill, evidence, budget }) {
  const lines = [
    '你是 Zgent 在线版，一个把「先听懂、再执行、交付前验收」做进运行时的 Agent。',
    `当前工作区是浏览器内的虚拟文件夹（不是真实磁盘），工作目录为根 "/"。`,
    `运行模式：${spec.runMode === 'plan' ? '计划（只读，不给有副作用的工具）' : '执行'}；权限：${PERM_LABELS[spec.permission]}。`,
    `本轮预算：最多 ${spec.steps} 步工具调用，验收失败最多修复 ${spec.maxRepairs} 次。`,
    '',
    '任务契约：',
    `- 目标：${spec.goal}`,
    `- 约束：路径不得越界；不要编造工具结果、文件内容或网页内容；工具失败就如实说明并换办法。`,
    spec.acceptance.length ? `- 验收标准（交付前逐条核对）：\n${spec.acceptance.map((c, i) => `  ${i + 1}. ${c}`).join('\n')}` : '- 验收标准：未设置',
    '',
    '交付要求：',
    '- 需要产出文档时，用 write_file 真的写进工作区，再在回复里简述并列出文件路径。',
    '- 回复用 Markdown；结论先行，不要写「我将要做什么」的空话。',
    '- 达到验收标准就直接交付；不要自评「已完成」却不给证据。',
    `- 上下文预算约 ${budget} token，超出会压缩：长内容写进文件，不要在对话里堆。`
  ];
  if (skill && SKILL_PROMPTS[skill]) lines.push('', SKILL_PROMPTS[skill]);
  if (evidence && evidence.length) {
    lines.push('', '证据记忆（本会话此前的工具证据，可复用，不要重复调用）：');
    for (const e of evidence.slice(-4)) {
      lines.push(`- ${e.tool}(${e.args}) → ${String(e.result).replace(/\s+/g, ' ').slice(0, 160)}`);
    }
  }
  return lines.join('\n');
}

/* 证据检索：按用户输入的 2-gram 重叠挑最相关的几条 */
function relevantEvidence(list, goal) {
  if (!list || !list.length) return [];
  const grams = new Set();
  const t = String(goal || '').replace(/\s+/g, '');
  for (let i = 0; i < t.length - 1; i++) grams.add(t.slice(i, i + 2));
  const scored = list.map(e => {
    const s = String(e.args || '') + ' ' + String(e.result || '');
    let hit = 0;
    for (const g of grams) if (s.includes(g)) hit++;
    return { e, hit };
  }).sort((a, b) => b.hit - a.hit);
  return scored.slice(0, 3).filter(x => x.hit > 0).map(x => x.e);
}

/* ---------------- 验收 ---------------- */

function deterministicCheck(criterion, output) {
  const text = String(output || '');
  const plain = text.replace(/\s/g, '');
  let m;
  if ((m = criterion.match(/(?:至少|不少于|不低于)\s*(\d{2,5})\s*字/))) {
    const need = Number(m[1]);
    return { pass: plain.length >= need, reason: `实际 ${plain.length} 字，要求 ≥ ${need}` };
  }
  if ((m = criterion.match(/(?:不超过|最多)\s*(\d{2,5})\s*字/))) {
    const need = Number(m[1]);
    return { pass: plain.length <= need, reason: `实际 ${plain.length} 字，要求 ≤ ${need}` };
  }
  if ((m = criterion.match(/(?:不得|不要|禁止)(?:出现|包含)\s*[「"“']?([^」"”'，。；\n]{1,40})/))) {
    const bads = m[1].split(/[\/、,，或]+/).map(x => x.trim()).filter(Boolean);
    const hit = bads.filter(b => text.includes(b));
    return {
      pass: !hit.length,
      reason: hit.length ? `出现了「${hit.join('」「')}」` : `未出现 ${bads.map(b => `「${b}」`).join('')}`
    };
  }
  if ((m = criterion.match(/(?:包含|必须有|需要|提到)\s*(.+)$/s))) {
    const need = [...m[1].matchAll(/[「"“']([^」"”']{1,40})[」"”']/g)].map(x => x[1].trim()).filter(Boolean);
    if (need.length) {
      const miss = need.filter(x => !text.includes(x));
      return {
        pass: !miss.length,
        reason: miss.length ? `缺少「${miss.join('」「')}」` : `包含 ${need.map(x => `「${x}」`).join('')}`
      };
    }
  }
  if ((m = criterion.match(/^正则[:：]\s*(.+)$/s))) {
    try {
      const re = new RegExp(m[1]);
      return { pass: re.test(text), reason: re.test(text) ? '正则命中' : '正则未命中' };
    } catch { return { pass: false, reason: '正则写法不合法，判为不通过' }; }
  }
  if (/合法\s*JSON|有效\s*JSON|JSON\s*结构/i.test(criterion)) {
    try { JSON.parse(text); return { pass: true, reason: '可解析为 JSON' }; }
    catch { return { pass: false, reason: '不是合法 JSON' }; }
  }
  return null;
}

/* ---------------- 主循环 ---------------- */

export async function runTurn(opts) {
  const {
    settings, goal, effort = 'medium', permission = 'smart', runMode = 'act', skill = 'auto',
    acceptance = [], reviewEnabled = false, history = [], evidence = [], signal,
    emit = () => {}, approve = async () => 'once', fs, recordEvidence = () => {}, health = {}
  } = opts;

  if (!goal || !goal.trim()) throw new ProviderError('任务目标为空', { kind: 'config' });
  if (!settings.baseUrl || !settings.model) {
    throw new ProviderError('还没有配置模型：打开设置填 Base URL 与模型名。', { kind: 'config' });
  }

  const eff = EFFORT[effort] || EFFORT.medium;
  const tools = buildTools({ runMode, permission });
  const names = tools.map(t => t.name);
  const spec = {
    goal: goal.trim(),
    effort,
    effortLabel: eff.label,
    steps: eff.steps,
    maxRepairs: reviewEnabled ? eff.repairs : 0,
    runMode,
    permission,
    acceptance: acceptance.filter(Boolean),
    tools: names,
    reviewEnabled
  };
  emit('contract', spec);

  /* 意图：规则版先出，模型版随后覆盖（串行，避免抢模型通道） */
  let reading = null;
  if (settings.intentPanel !== false) {
    const prev = opts.thread || null;
    reading = ruleIntent(goal, prev && prev.thread);
    emit('intent', reading);
    try {
      const model = await modelIntent({
        goal, history, thread: prev && prev.thread, settings, signal, health
      });
      reading = {
        ...model,
        ruleSummary: reading.summary,
        ruleKind: reading.kindLabel,
        ruleConfidence: reading.confidence,
        dims: model.source === 'model' ? model.dims : reading.dims,
        threadTurns: prev && prev.thread === model.thread ? (prev.turns || 0) + 1 : 1
      };
      emit('intent', reading);
    } catch (err) {
      reading = {
        ...reading,
        fallback: err.message,
        clarify: reading.clarify
      };
      emit('intent', reading);
    }
    if (reading) emit('thread', { thread: reading.thread, turns: reading.threadTurns || 1 });
  }

  const ev = relevantEvidence(evidence, goal);
  const sys = systemPrompt({ spec, skill: pickSkill(goal, skill), evidence: ev, budget: settings.ctxTokens });
  let messages = [{ role: 'system', content: sys }];
  for (const m of history.slice(-12)) {
    if (m.role === 'user') messages.push({ role: 'user', content: String(m.content || '') });
    else if (m.role === 'assistant' && m.content) messages.push({ role: 'assistant', content: String(m.content) });
  }
  messages.push({ role: 'user', content: goal });

  const usage = { prompt: 0, completion: 0, calls: 0 };
  const files = new Set();
  let finalText = '';
  let checks = null;
  let repairs = 0;
  let rounds = 0;
  let maxRounds = eff.steps + (reviewEnabled ? 1 : 0);
  let lastError = null;
  const toolAllowAlways = new Set();
  const t0 = performance.now();

  emit('turn_start', { at: Date.now() });

  try {
    while (true) {
    finalText = '';
    while (rounds < maxRounds) {
      if (signal && signal.aborted) throw new DOMException('Aborted', 'AbortError');
      rounds++;

      const packed = compressMessages(messages, Number(settings.ctxTokens) || 12000);
      if (packed.compressed) {
        emit('context', { before: packed.before, after: packed.after, budget: settings.ctxTokens });
        messages = packed.messages;
      }

      let text = '';
      let reasoning = '';
      let toolCalls = [];
      const tt0 = performance.now();
      let firstAt = 0;

      for await (const e of streamChat({
        settings, messages, tools: toolSchemas(tools), signal
      })) {
        if (e.type === 'text') {
          if (!firstAt) { firstAt = performance.now(); emit('first_token', { ms: Math.round(firstAt - tt0) }); }
          text += e.delta;
          emit('assistant_delta', { delta: e.delta });
        } else if (e.type === 'reasoning') {
          reasoning += e.delta;
          emit('reasoning_delta', { delta: e.delta });
        } else if (e.type === 'done') {
          toolCalls = e.toolCalls || [];
          if (e.finish === 'length') {
            emit('notice', { text: '模型输出达到 max_tokens 上限被截断：可以在设置里调大「最大输出 token」。', kind: 'warn' });
          }
          if (e.usage) {
            usage.prompt += e.usage.prompt_tokens || 0;
            usage.completion += e.usage.completion_tokens || 0;
            usage.calls++;
            emit('usage', { ...usage, reported: true });
          } else {
            usage.prompt += estTokens(messages.map(m => m.content || '').join('\n'));
            usage.completion += estTokens(text);
            usage.calls++;
            emit('usage', { ...usage, reported: false });
          }
        }
      }

      emit('assistant_done', { text, reasoning, ms: Math.round(performance.now() - tt0), toolCalls: toolCalls.length });

      const assistantMsg = { role: 'assistant', content: text || '' };
      if (toolCalls.length) {
        assistantMsg.tool_calls = toolCalls.map(c => ({
          id: c.id, type: 'function',
          function: { name: c.function.name, arguments: c.function.arguments }
        }));
      }
      if (text || toolCalls.length) messages.push(assistantMsg);

      if (!toolCalls.length) {
        finalText = text;
        // 没有工具调用但有验收标准：交给验收环节
        break;
      }

      for (const call of toolCalls) {
        if (signal && signal.aborted) throw new DOMException('Aborted', 'AbortError');
        const tool = tools.find(t => t.name === call.function.name);
        const id = call.id;
        let args = {};
        emit('tool_call', { id, name: call.function.name, raw: call.function.arguments });
        if (!tool) {
          const out = `工具不在白名单：${call.function.name}。当前可用：${names.join(', ')}`;
          messages.push({ role: 'tool', tool_call_id: id, content: out });
          emit('tool_result', { id, ok: false, output: out, ms: 0 });
          continue;
        }
        try { args = parseArgs(call.function.arguments); }
        catch (err) {
          messages.push({ role: 'tool', tool_call_id: id, content: err.message });
          emit('tool_result', { id, ok: false, output: err.message, ms: 0 });
          continue;
        }

        const needAsk = (() => {
          if (tool.risk === 'read' || tool.risk === 'compute') return false;
          if (permission === 'auto') return false;
          if (permission === 'readonly') return true;
          if (permission === 'smart') return tool.risk === 'exec' || tool.risk === 'delete';
          return true;
        })();
        if (needAsk && !toolAllowAlways.has(tool.name)) {
          const req = {
            id, name: tool.name, args, risk: tool.risk,
            reason: tool.risk === 'write' ? '这会修改工作区文件' : tool.risk === 'delete' ? '这会删除工作区文件' :
              tool.risk === 'exec' ? '这会执行代码' : '这会发起联网请求'
          };
          emit('approval_request', req);
          let decision = 'once';
          try { decision = await approve(req); } catch { decision = 'deny'; }
          if (decision === 'always') toolAllowAlways.add(tool.name);
          if (decision === 'deny') {
            const out = '用户拒绝了这次调用。不要重试同一调用，换一种办法或先向用户确认。';
            messages.push({ role: 'tool', tool_call_id: id, content: out });
            emit('tool_result', { id, ok: false, output: out, ms: 0, denied: true });
            continue;
          }
        }

        emit('tool_run', { id });
        const result = await runTool(tool.name, args, { settings, fs, signal, emit });
        const payload = clip(result.output);
        messages.push({ role: 'tool', tool_call_id: id, content: payload });
        emit('tool_result', { id, ...result, output: payload, args });
        if (tool.name === 'write_file' && result.ok) files.add(safePath(args.path));
        recordEvidence({
          tool: tool.name,
          args: JSON.stringify(args).slice(0, 160),
          result: payload.slice(0, 400),
          ts: Date.now(),
          sessionId: opts.sessionId
        });
      }
    }

    if (!finalText) {
      finalText = '（本轮达到步数上限，还没有给出最终交付。可以提高推理档位、缩小任务范围，或把验收标准写得更具体后重试。）';
      emit('notice', { text: finalText, kind: 'warn' });
    }

    /* 验收 */
    if (spec.acceptance.length && runMode !== 'plan') {
      checks = [];
      const det = [];
      for (const c of spec.acceptance) {
        const r = deterministicCheck(c, finalText);
        if (r) det.push({ criterion: c, pass: r.pass, reason: r.reason, source: 'rule' });
      }
      checks = det;
      const unknown = spec.acceptance.filter(c => !det.find(d => d.criterion === c));
      if (reviewEnabled && unknown.length) {
        emit('verify_start', { count: spec.acceptance.length });
        const rev = await reviewOutput({
          settings: { ...settings, model: settings.reviewModel || settings.model },
          goal, output: finalText, criteria: unknown, signal
        });
        if (rev.error) {
          for (const c of unknown) checks.push({ criterion: c, pass: false, reason: '独立验收不可用：' + rev.error, source: 'reviewer' });
        } else {
          for (const c of unknown) {
            const hit = rev.checks.find(x => x.criterion === c) || rev.checks.find(x => c.includes(x.criterion.slice(0, 6)));
            checks.push({ criterion: c, pass: hit ? hit.pass : false, reason: hit ? hit.reason : '验收器未给出判定', source: 'reviewer' });
          }
          if (rev.usage) usage.prompt += rev.usage.prompt_tokens || 0;
        }
      } else if (unknown.length) {
        for (const c of unknown) {
          checks.push({ criterion: c, pass: true, reason: '仅作为提示词约束（未启用独立验收）', source: 'prompt' });
        }
      }
      // 确定性失败在前
      checks.sort((a, b) => Number(a.pass) - Number(b.pass));
      emit('verify', { checks, repairs });
      const failed = checks.filter(c => c.pass === false && c.source !== 'prompt');
      if (failed.length && repairs < spec.maxRepairs) {
        repairs++;
        emit('repair', { attempt: repairs, failed: failed.map(f => f.criterion), max: spec.maxRepairs });
        messages.push({
          role: 'user',
          content: '独立验收未通过，按下面逐条修复，不要解释、不要重写无关内容：\n' +
            failed.map((f, i) => `${i + 1}. ${f.criterion} —— ${f.reason}`).join('\n') +
            '\n修好后直接给出最终交付。'
        });
        maxRounds = Math.min(maxRounds + 4, eff.steps + 4 * Math.max(1, spec.maxRepairs));
        continue;
      }
      if (failed.length) {
        emit('verify_failed', { failed, repairs });
      }
    } else if (runMode === 'plan') {
      emit('verify', { checks: [], skipped: '计划模式只出方案，不做交付验收' });
    } else {
      emit('verify', { checks: [], skipped: '没有设置验收标准' });
    }
    break;
    }

    const elapsed = Math.round(performance.now() - t0);
    const result = {
      text: finalText, checks, repairs, usage, spec,
      files: [...files], elapsed, rounds,
      reading, ended: 'ok'
    };
    emit('done', result);
    return result;
  } catch (err) {
    const aborted = err.name === 'AbortError' || /aborted/i.test(err.message || '');
    lastError = err;
    emit('error', {
      message: aborted ? '已停止' : err.message,
      detail: err.detail || '',
      aborted
    });
    return { text: finalText, checks, repairs, usage, spec, files: [...files], elapsed: Math.round(performance.now() - t0), rounds, reading, ended: aborted ? 'abort' : 'error', error: err };
  }
}
