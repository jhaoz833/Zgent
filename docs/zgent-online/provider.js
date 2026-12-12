/* OpenAI 兼容接口客户端：流式对话、工具调用增量拼装、模型列表 */

export class ProviderError extends Error {
  constructor(message, { status = 0, detail = '', kind = 'api' } = {}) {
    super(message);
    this.name = 'ProviderError';
    this.status = status;
    this.detail = detail;
    this.kind = kind;
  }
}

export function chatEndpoint(baseUrl) {
  const b = String(baseUrl || '').trim().replace(/\/+$/, '');
  if (!b) throw new ProviderError('还没有填写 Base URL', { kind: 'config' });
  if (/\/chat\/completions$/.test(b)) return b;
  if (/\/completions$/.test(b)) return b.replace(/\/completions$/, '/chat/completions');
  return b + '/chat/completions';
}

export function modelsEndpoint(baseUrl) {
  const b = String(baseUrl || '').trim().replace(/\/+$/, '');
  if (/\/chat\/completions$/.test(b)) return b.replace(/\/chat\/completions$/, '/models');
  return b + '/models';
}

function authHeaders(apiKey) {
  const h = { 'Content-Type': 'application/json' };
  if (apiKey && apiKey.trim()) h.Authorization = 'Bearer ' + apiKey.trim();
  return h;
}

export async function listModels(settings) {
  const res = await fetch(modelsEndpoint(settings.baseUrl), {
    method: 'GET',
    headers: authHeaders(settings.apiKey),
    signal: AbortSignal.timeout(15000)
  }).catch(err => { throw new ProviderError('连接失败：' + err.message, { kind: 'network' }); });
  if (!res.ok) {
    const detail = await res.text().catch(() => '');
    throw new ProviderError(`拉取模型失败（HTTP ${res.status}）`, { status: res.status, detail });
  }
  const data = await res.json();
  return (data.data || data.models || []).map(m => (typeof m === 'string' ? m : m.id || m.name)).filter(Boolean);
}

/* ---------------- 流式对话 ---------------- */

export async function* streamChat({ settings, messages, tools, signal, maxTokens }) {
  const url = chatEndpoint(settings.baseUrl);
  if (!settings.model) throw new ProviderError('还没有选择模型', { kind: 'config' });

  const body = {
    model: settings.model,
    messages,
    stream: true,
    temperature: Number.isFinite(settings.temp) ? settings.temp : 0.6
  };
  const mt = Number(maxTokens != null ? maxTokens : settings.maxTokens);
  if (mt > 0) body.max_tokens = Math.round(mt);
  if (tools && tools.length) { body.tools = tools; body.tool_choice = 'auto'; }
  if (settings.effortPass && settings.effort && settings.effort !== 'medium') {
    body.reasoning_effort = settings.effort === 'xhigh' ? 'high' : settings.effort;
  }

  let res;
  try {
    res = await fetch(url, {
      method: 'POST',
      headers: authHeaders(settings.apiKey),
      body: JSON.stringify(body),
      signal
    });
  } catch (err) {
    if (err.name === 'AbortError') throw err;
    throw new ProviderError(
      '请求发不出去：可能是跨域（CORS）被拒、Base URL 写错或网络不可达。',
      { kind: 'network', detail: err.message }
    );
  }

  if (!res.ok) {
    const detail = await res.text().catch(() => '');
    let hint = '';
    if (res.status === 401 || res.status === 403) hint = 'API Key 无效或没有权限';
    else if (res.status === 404) hint = 'Base URL 或模型名不存在';
    else if (res.status === 429) hint = '触发限流或余额不足';
    else if (res.status >= 500) hint = '服务商内部错误';
    throw new ProviderError(`模型调用失败（HTTP ${res.status}）${hint ? '：' + hint : ''}`, { status: res.status, detail });
  }

  const ctype = res.headers.get('content-type') || '';
  if (ctype.includes('application/json') && !ctype.includes('event-stream')) {
    const data = await res.json().catch(() => null);
    if (!data) throw new ProviderError('服务返回了无法解析的 JSON');
    yield* fromCompletion(data);
    return;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  const calls = [];
  let usage = null;
  let finish = null;

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx;
    // SSE 以空行分隔事件，这里按行处理即可（每行最多一个 data:）
    while ((idx = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, idx).replace(/\r$/, '');
      buffer = buffer.slice(idx + 1);
      if (!line || line.startsWith(':') || line.startsWith('event:')) continue;
      if (!line.startsWith('data:')) continue;
      const payload = line.slice(5).trim();
      if (!payload) continue;
      if (payload === '[DONE]') { finish = finish || 'stop'; continue; }
      let chunk;
      try { chunk = JSON.parse(payload); } catch { continue; }
      if (chunk.error) {
        throw new ProviderError('服务返回错误：' + (chunk.error.message || JSON.stringify(chunk.error)), {
          detail: JSON.stringify(chunk.error)
        });
      }
      if (chunk.usage) usage = chunk.usage;
      const choice = (chunk.choices || [])[0];
      if (!choice) continue;
      const delta = choice.delta || choice.message || {};
      if (delta.reasoning_content) yield { type: 'reasoning', delta: delta.reasoning_content };
      else if (delta.reasoning) yield { type: 'reasoning', delta: delta.reasoning };
      if (delta.content) yield { type: 'text', delta: delta.content };
      if (delta.tool_calls) {
        for (const tc of delta.tool_calls) {
          const i = tc.index != null ? tc.index : calls.length;
          const cur = calls[i] || (calls[i] = { id: '', type: 'function', function: { name: '', arguments: '' } });
          if (tc.id) cur.id = tc.id;
          if (tc.function) {
            if (tc.function.name) cur.function.name += tc.function.name;
            if (tc.function.arguments) cur.function.arguments += tc.function.arguments;
          }
        }
      }
      if (choice.finish_reason) finish = choice.finish_reason;
    }
  }

  const toolCalls = calls.filter(c => c && c.function && c.function.name).map(c => ({
    id: c.id || 'call_' + Math.random().toString(36).slice(2, 9),
    type: 'function',
    function: { name: c.function.name, arguments: c.function.arguments || '{}' }
  }));
  yield { type: 'done', toolCalls, usage, finish };
}

async function* fromCompletion(data) {
  const choice = (data.choices || [])[0] || {};
  const msg = choice.message || {};
  if (msg.reasoning_content) yield { type: 'reasoning', delta: msg.reasoning_content };
  if (msg.content) yield { type: 'text', delta: msg.content };
  const toolCalls = (msg.tool_calls || []).map((c, i) => ({
    id: c.id || 'call_' + i,
    type: 'function',
    function: { name: c.function && c.function.name, arguments: (c.function && c.function.arguments) || '{}' }
  })).filter(c => c.function.name);
  yield { type: 'done', toolCalls, usage: data.usage || null, finish: choice.finish_reason };
}

/* 独立验收调用：一次无工具调用，只按验收标准判定 */
export async function reviewOutput({ settings, goal, output, criteria, signal }) {
  const prompt = [
    '你是独立验收器。只依据下面的验收标准逐条判定候选交付是否通过。',
    '不要补充新标准，不要因为文风或长度偏好扣分；判断不了就判不通过并说明缺什么。',
    '只输出 JSON：{"checks":[{"criterion":"原文","pass":true,"reason":"不超过40字的依据"}]}',
    '',
    '任务目标：' + goal,
    '验收标准：',
    criteria.map((c, i) => `${i + 1}. ${c}`).join('\n'),
    '',
    '候选交付：',
    output.slice(0, 12000)
  ].join('\n');

  const messages = [
    { role: 'system', content: '你是严格的独立验收器，只按给定标准判定，输出 JSON。' },
    { role: 'user', content: prompt }
  ];
  let text = '';
  let usage = null;
  for await (const ev of streamChat({ settings, messages, signal, maxTokens: 900 })) {
    if (ev.type === 'text') text += ev.delta;
    if (ev.type === 'done') usage = ev.usage;
  }
  const start = text.indexOf('{');
  const end = text.lastIndexOf('}');
  let parsed = null;
  if (start >= 0 && end > start) {
    try { parsed = JSON.parse(text.slice(start, end + 1)); } catch { parsed = null; }
  }
  if (!parsed || !Array.isArray(parsed.checks)) {
    return { checks: [], usage, source: 'reviewer', error: '验收模型没有返回合法 JSON' };
  }
  return {
    checks: parsed.checks.map((c, i) => ({
      criterion: String(c.criterion || criteria[i] || ''),
      pass: !!c.pass,
      reason: String(c.reason || '').slice(0, 120)
    })),
    usage,
    source: 'reviewer'
  };
}
