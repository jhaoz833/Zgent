/* 意图读数：规则版零成本先出，模型版随后覆盖；失败时必须可见 */

import { streamChat } from './provider.js';

export const KIND_LABELS = {
  modify: '修改代码/文件',
  research: '调研与对比',
  write: '写作与整理',
  learn: '学习原理',
  explain: '解释概念',
  explore: '探索现状',
  verify: '验证与验收',
  chat: '闲聊',
  general: '通用任务'
};

const RULES = [
  { kind: 'modify', re: /修复|修一下|改一下|改成|改为|重构|加一个|加个|新增|删掉|删除|调整|替换|升级|接入|实现|改.*样式|改.*按钮|跑通测试|补.*测试/g },
  { kind: 'verify', re: /验证|验收|跑测试|自测|检查是否|确认.*通过|复核/g },
  { kind: 'research', re: /调研|对比|综述|盘点|竞品|市场|资料整理|方案比较|横向比较/g },
  { kind: 'write', re: /写一份|写个|起草|润色|改写|扩写|总结成|整理成.*文档|生成.*报告/g },
  { kind: 'learn', re: /学习|入门|怎么学|教我|带我|零基础|教程|从哪开始/g },
  { kind: 'explain', re: /解释|什么是|是什么|原理|为什么|怎么理解|区别|含义/g },
  { kind: 'explore', re: /摸清|探索|看看这个|了解这个项目|陌生|结构怎么样|盘点现状/g },
  { kind: 'chat', re: /^(你好|您好|hi|hello|在吗|谢谢|好的|嗯)/i }
];

function countHits(text, re) {
  re.lastIndex = 0;
  let n = 0;
  while (re.exec(text)) { n++; if (n > 6) break; }
  return n;
}

function hasPathLike(text) {
  return /(?:^|[\s（(])(?:[\w.-]+\/)+[\w.-]+|[\w-]+\.(?:py|js|ts|tsx|jsx|html|css|md|json|ya?ml|txt|csv|go|rs|java|cpp|c|h)\b/i.test(text);
}

function hasFileTarget(text) {
  return hasPathLike(text) || /这个文件|那个文件|该文件|登录页|首页|按钮|接口|样式|模块/.test(text);
}

function clamp(n) { return Math.max(0, Math.min(1, n)); }

export function ruleIntent(goal, prevThread) {
  const text = String(goal || '').trim();
  let best = { kind: 'general', score: 0 };
  for (const r of RULES) {
    const hits = countHits(text, r.re);
    if (!hits) continue;
    // 「改」类关键词权重更高：一个明确的动作词胜过泛化的名词
    const weight = r.kind === 'modify' ? 1.15 : r.kind === 'chat' ? 1.3 : 1;
    const score = hits * weight;
    if (score > best.score) best = { kind: r.kind, score };
  }
  if (text.length <= 3 && best.kind === 'general') best = { kind: 'chat', score: 1 };

  const kind = best.kind;
  let dims = [];
  let unresolved = [];
  let confidence = 0;
  const signals = [];
  const winRule = RULES.find(r => r.kind === kind);
  if (winRule) {
    winRule.re.lastIndex = 0;
    let mm;
    while ((mm = winRule.re.exec(text)) && signals.length < 4) {
      const w = mm[0].trim();
      if (w && !signals.includes(w)) signals.push(w);
    }
  }

  if (kind === 'modify') {
    const target = hasFileTarget(text);
    const verify = /测试|验收|自测|跑一遍|确保.*通过/.test(text);
    const scope = hasPathLike(text) || /单文件|一个文件|这个文件/.test(text);
    dims = [
      { label: '改动类型', p: 0.86 },
      { label: '目标定位', p: target ? (hasPathLike(text) ? 0.8 : 0.62) : 0.3 },
      { label: '期望行为', p: /改|加|删|替换|调整/.test(text) ? 0.7 : 0.45 },
      { label: '验证方式', p: verify ? 0.78 : 0.28 },
      { label: '改动范围', p: scope ? 0.76 : 0.42 },
      { label: '证据充分度', p: 0.45 }
    ];
    unresolved = dims.filter(d => d.p < 0.5).map(d => d.label);
    confidence = dims.slice(0, 3).reduce((a, d) => a + d.p, 0) / 3;
  } else {
    const p = kind === 'chat' ? 0.8 : kind === 'general' ? 0.35 : 0.72;
    dims = [{ label: '任务类型', p }];
    confidence = p;
  }

  const summary = (() => {
    if (kind === 'modify') {
      const t = hasPathLike(text) ? (text.match(/(?:[\w.-]+\/)+[\w.-]+|[\w-]+\.(?:py|js|ts|html|css|md|json)\b/) || [])[0] : '';
      return t ? `修改 ${t}` : '修改现有实现';
    }
    if (kind === 'research') return '做一次调研与对比';
    if (kind === 'write') return '产出一份文档';
    if (kind === 'learn') return '学习某个主题';
    if (kind === 'explain') return '解释一个概念';
    if (kind === 'explore') return '先摸清现状';
    if (kind === 'verify') return '做验证与核对';
    if (kind === 'chat') return '闲聊';
    return '还没有识别出明确意图';
  })();

  let clarify = null;
  if (kind === 'modify' && unresolved.length) {
    const opts = [];
    if (unresolved.includes('目标定位')) opts.push('我先告诉你具体改哪个文件', '让你先在工作区里找到该改的地方');
    if (unresolved.includes('验证方式')) opts.push('需要跑测试确认没坏', '只要改完能看就行');
    if (opts.length >= 2) {
      clarify = { q: '这句话里有两处可以理解成不同意思，你要的是哪种？', options: opts.slice(0, 4) };
    }
  } else if (kind === 'general' && text.length < 9) {
    clarify = {
      q: '你是想让我给操作步骤，还是想直接拿到能用的结果？',
      options: ['先给步骤说明，我自己动手', '直接做出结果，我只要验收']
    };
  }

  return {
    source: 'rule',
    kind,
    kindLabel: KIND_LABELS[kind] || kind,
    summary,
    confidence: clamp(confidence),
    dims,
    unresolved,
    clarify,
    signals,
    thread: prevThread || summary,
    threadTurns: prevThread ? 0 : 1,
    fallback: null,
    ms: 0
  };
}

/* 模型版：一次短调用，串行执行，输出压到 ~40 token */
const PROMPT = `判读用户这句话的真实意图，只输出 JSON：
{"summary":"12字内","kind":"modify|research|write|learn|explain|explore|verify|chat|general","confidence":0到1,"thread":"15字内会话主线","ask":"需要澄清时给一句二选一问题，否则空串","options":["选项A","选项B"]}
规则：顺着已有主线写，只有话题真转向才改写；不要问“哪个模块/什么框架”这类为干活收集的信息。
示例：{"summary":"改登录按钮样式","kind":"modify","confidence":0.8,"thread":"登录页样式调整","ask":"","options":[]}`;

export async function modelIntent({ goal, history, thread, settings, signal, health }) {
  const t0 = performance.now();
  const messages = [];
  let sys = PROMPT;
  if (thread) sys += `\n已有主线：${thread}`;
  messages.push({ role: 'system', content: sys });
  const hist = (history || []).filter(m => m.role === 'user' || m.role === 'assistant').slice(-4);
  for (const m of hist) messages.push({ role: m.role, content: String(m.content || '').slice(0, 400) });
  messages.push({ role: 'user', content: goal.slice(0, 800) });

  const budget = (health && health.timeout) || Number(settings.intentTimeout) || 15;
  const local = new AbortController();
  const onAbort = () => local.abort();
  if (signal) signal.addEventListener('abort', onAbort, { once: true });
  const timer = setTimeout(() => local.abort(), budget * 1000);

  let text = '';
  try {
    for await (const ev of streamChat({
      settings, messages, signal: local.signal,
      maxTokens: 220
    })) {
      if (ev.type === 'text') text += ev.delta;
    }
  } catch (err) {
    if (health) health.timeouts = (health.timeouts || 0) + 1;
    const timedOut = err.name === 'AbortError' || /abort/i.test(err.message || '');
    if (health) {
      if (health.timeouts >= 3) health.timeout = 4;
      else if (health.timeouts >= 1) health.timeout = Math.min(budget, 8);
    }
    throw new Error(timedOut ? `意图分析超时（${budget}s）` : ('意图分析失败：' + err.message));
  } finally {
    clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onAbort);
  }

  const s = text.indexOf('{');
  const e = text.lastIndexOf('}');
  if (s < 0 || e <= s) {
    if (health) health.badJson = (health.badJson || 0) + 1;
    throw new Error('意图分析返回了非 JSON 内容');
  }
  let obj;
  try { obj = JSON.parse(text.slice(s, e + 1)); } catch {
    if (health) health.badJson = (health.badJson || 0) + 1;
    throw new Error('意图分析 JSON 解析失败');
  }
  if (health) { health.timeouts = 0; health.timeout = Number(settings.intentTimeout) || 15; }

  const kind = KIND_LABELS[obj.kind] ? obj.kind : 'general';
  const conf = clamp(Number(obj.confidence) || 0.6);
  const summary = String(obj.summary || '').slice(0, 24) || '（模型未给摘要）';
  const opts = Array.isArray(obj.options) ? obj.options.filter(x => typeof x === 'string').slice(0, 4) : [];
  const ask = String(obj.ask || '').trim();
  return {
    source: 'model',
    kind,
    kindLabel: KIND_LABELS[kind],
    summary,
    confidence: conf,
    dims: [{ label: '任务类型', p: conf }],
    unresolved: [],
    clarify: ask ? { q: ask, options: opts } : null,
    thread: String(obj.thread || '').slice(0, 24) || thread || summary,
    threadTurns: 0,
    fallback: null,
    ms: Math.round(performance.now() - t0)
  };
}

export function mergeReading(rule, model) {
  if (!model) return { ...rule, fallback: rule.fallback };
  return { ...model, ruleSummary: rule.summary, ruleKind: rule.kindLabel, ruleConfidence: rule.confidence };
}
