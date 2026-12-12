/* 本地状态与虚拟工作区文件：设置 / 会话 / 工作区 / 文件都留在本浏览器。
   账户由 auth.js 管理；每个账号一份独立状态，API Key 只以密文落盘。 */

import * as auth from './auth.js';

const LEGACY_KEY = 'zgent.online.state.v1';
const STATE_PREFIX = 'zgent.online.state.v1.';
const DB_NAME = 'zgent-online';
const DB_STORE = 'files';

const DEFAULT_SETTINGS = {
  provider: 'custom',
  baseUrl: 'https://api.deepseek.com/v1',
  apiKey: '',
  model: '',
  temp: 0.6,
  maxTokens: 4096,
  reviewModel: '',
  effortPass: false,
  ctxTokens: 12000,
  intentPanel: true,
  intentTimeout: 15,
  fetchProxy: '',
  searchApi: '',
  defaultPerm: 'smart',
  defaultEffort: 'medium',
  defaultMode: 'act',
  fontSize: 14
};

function uid(prefix = 'id') {
  return prefix + '_' + Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
}

function nowMs() { return Date.now(); }

function emptyState() {
  const wsId = uid('ws');
  const sId = uid('s');
  return {
    version: 1,
    settings: { ...DEFAULT_SETTINGS },
    ui: {
      mode: 'act', perm: 'smart', effort: 'medium', skill: 'auto', tab: 'intent',
      activeWs: wsId, activeSession: sId,
      accept: { text: '', review: false },
      benchOpen: false
    },
    workspaces: [{ id: wsId, name: '我的工作区', createdAt: nowMs() }],
    sessions: [{ id: sId, wsId, title: '新会话', createdAt: nowMs(), updatedAt: nowMs(), messages: [] }],
    evidence: {},
    threads: {}
  };
}

let state = null;
let saveTimer = 0;
let secretTimer = 0;
let accountId = '';
let vaultKey = null;

function stateKey() {
  return STATE_PREFIX + accountId;
}

/* 登录成功后调用：载入该账号的会话状态，并解密 API Key。 */
export async function openAccount(id, key) {
  accountId = id;
  vaultKey = key;
  state = null;
  clearTimeout(saveTimer);
  const loaded = loadState();
  try {
    const vault = await auth.loadVault(id, key);
    if (vault && typeof vault.apiKey === 'string') loaded.settings.apiKey = vault.apiKey;
  } catch (err) {
    console.warn('读取加密密钥失败', err);
  }
  return loaded;
}

export function lockAccount() {
  clearTimeout(saveTimer);
  clearTimeout(secretTimer);
  accountId = '';
  vaultKey = null;
  state = null;
}

export function currentAccountId() {
  return accountId;
}

/* 修改账户密码：成功后把内存里的保险箱密钥换成新的。 */
export async function changePassword(current, next) {
  if (!accountId) throw new Error('尚未登录');
  const key = await auth.changePassword(accountId, current, next, {
    apiKey: state?.settings?.apiKey || ''
  });
  vaultKey = key;
  return true;
}

/* 首次建号时接管旧版匿名数据，避免升级后会话丢失。 */
export function takeLegacyState() {
  try {
    const raw = localStorage.getItem(LEGACY_KEY);
    if (!raw) return null;
    localStorage.removeItem(LEGACY_KEY);
    return JSON.parse(raw);
  } catch (err) {
    console.warn('读取旧版数据失败', err);
    return null;
  }
}

export function adoptState(data) {
  if (!data || typeof data !== 'object') return null;
  const apiKey = String(data.settings?.apiKey || '');
  state = migrate({ ...emptyState(), ...data });
  state.settings.apiKey = apiKey;
  saveState(true);
  return state;
}

function scheduleSecretSave() {
  if (!accountId || !vaultKey) return;
  clearTimeout(secretTimer);
  secretTimer = setTimeout(flushSecretSave, 120);
}

function flushSecretSave() {
  if (!accountId || !vaultKey) return;
  clearTimeout(secretTimer);
  auth.saveVault(accountId, vaultKey, { apiKey: state?.settings?.apiKey || '' }).catch(err => {
    console.warn('保存加密密钥失败', err);
  });
}

export function loadState() {
  if (state) return state;
  try {
    const raw = accountId ? localStorage.getItem(stateKey()) : null;
    state = raw ? migrate(JSON.parse(raw)) : emptyState();
  } catch (err) {
    console.warn('读取本地状态失败，使用空白状态', err);
    state = emptyState();
  }
  return state;
}

function migrate(s) {
  s.settings = { ...DEFAULT_SETTINGS, ...(s.settings || {}) };
  s.ui = { ...emptyState().ui, ...(s.ui || {}) };
  s.workspaces = Array.isArray(s.workspaces) && s.workspaces.length ? s.workspaces : emptyState().workspaces;
  s.sessions = Array.isArray(s.sessions) && s.sessions.length ? s.sessions : [];
  s.evidence = s.evidence || {};
  s.threads = s.threads || {};
  // 会话必须挂在现存工作区上
  const wsIds = new Set(s.workspaces.map(w => w.id));
  s.sessions = s.sessions.filter(x => wsIds.has(x.wsId));
  if (!s.sessions.length) {
    const sId = uid('s');
    s.sessions.push({ id: sId, wsId: s.workspaces[0].id, title: '新会话', createdAt: nowMs(), updatedAt: nowMs(), messages: [] });
    s.ui.activeSession = sId;
  }
  if (!s.sessions.some(x => x.id === s.ui.activeSession)) s.ui.activeSession = s.sessions[0].id;
  if (!wsIds.has(s.ui.activeWs)) s.ui.activeWs = s.workspaces[0].id;
  return s;
}

export function saveState(immediate = false) {
  if (!state || !accountId) return;
  const write = () => {
    // 落盘的永远是「无密钥」快照：API Key 只进加密保险箱。
    const snapshot = { ...state, settings: { ...state.settings, apiKey: '' } };
    try {
      localStorage.setItem(stateKey(), JSON.stringify(snapshot));
    } catch (err) {
      // 超配额时裁剪最旧会话再试一次
      try {
        state.sessions.sort((a, b) => b.updatedAt - a.updatedAt);
        state.sessions = state.sessions.slice(0, 24);
        for (const s of state.sessions) s.messages = s.messages.slice(-240);
        localStorage.setItem(stateKey(), JSON.stringify(snapshot));
      } catch (e2) {
        console.warn('保存失败：localStorage 配额不足', e2);
      }
    }
    scheduleSecretSave();
  };
  if (immediate) { clearTimeout(saveTimer); write(); flushSecretSave(); return; }
  clearTimeout(saveTimer);
  saveTimer = setTimeout(write, 220);
}

export function S() { return loadState(); }
export function settings() { return loadState().settings; }
export function ui() { return loadState().ui; }

export function getSession(id) {
  return loadState().sessions.find(s => s.id === id) || null;
}
export function activeSession() {
  return getSession(loadState().ui.activeSession);
}
export function activeWorkspace() {
  const st = loadState();
  return st.workspaces.find(w => w.id === st.ui.activeWs) || st.workspaces[0];
}

export function createSession(wsId) {
  const st = loadState();
  const ws = wsId || st.ui.activeWs;
  const s = { id: uid('s'), wsId: ws, title: '新会话', createdAt: nowMs(), updatedAt: nowMs(), messages: [] };
  st.sessions.unshift(s);
  st.ui.activeSession = s.id;
  st.ui.activeWs = ws;
  saveState(true);
  return s;
}

export function deleteSession(id) {
  const st = loadState();
  st.sessions = st.sessions.filter(s => s.id !== id);
  delete st.evidence[id];
  delete st.threads[id];
  if (!st.sessions.length) {
    createSession(st.ui.activeWs);
  } else if (st.ui.activeSession === id) {
    st.ui.activeSession = st.sessions[0].id;
  }
  saveState(true);
}

export function renameSession(id, title) {
  const s = getSession(id);
  if (!s) return;
  s.title = title || '新会话';
  saveState();
}

export function createWorkspace(name) {
  const st = loadState();
  const w = { id: uid('ws'), name: (name || '未命名工作区').trim() || '未命名工作区', createdAt: nowMs() };
  st.workspaces.push(w);
  st.ui.activeWs = w.id;
  saveState(true);
  return w;
}

export function renameWorkspace(id, name) {
  const st = loadState();
  const w = st.workspaces.find(x => x.id === id);
  if (w) { w.name = name; saveState(); }
}

export function deleteWorkspace(id) {
  const st = loadState();
  if (st.workspaces.length <= 1) return false;
  st.workspaces = st.workspaces.filter(w => w.id !== id);
  st.sessions = st.sessions.filter(s => s.wsId !== id);
  if (st.ui.activeWs === id) st.ui.activeWs = st.workspaces[0].id;
  if (!st.sessions.some(s => s.id === st.ui.activeSession)) {
    const first = st.sessions[0] || createSession(st.ui.activeWs);
    st.ui.activeSession = first.id;
  }
  saveState(true);
  fsRemoveWorkspace(id).catch(() => {});
  return true;
}

export function pushMessage(sessionId, msg) {
  const s = getSession(sessionId);
  if (!s) return null;
  const m = { id: uid('m'), ts: nowMs(), ...msg };
  s.messages.push(m);
  s.updatedAt = nowMs();
  if (s.title === '新会话' && msg.role === 'user' && msg.content) {
    s.title = msg.content.replace(/\s+/g, ' ').slice(0, 26) || '新会话';
  }
  saveState();
  return m;
}

export function updateMessage(sessionId, msgId, patch) {
  const s = getSession(sessionId);
  if (!s) return;
  const m = s.messages.find(x => x.id === msgId);
  if (m) Object.assign(m, patch);
  saveState();
}

export function getEvidence(sessionId) {
  const st = loadState();
  return st.evidence[sessionId] || [];
}
export function addEvidence(sessionId, item) {
  const st = loadState();
  const arr = st.evidence[sessionId] || (st.evidence[sessionId] = []);
  arr.push(item);
  if (arr.length > 160) arr.splice(0, arr.length - 160);
  saveState();
}
export function getThread(sessionId) {
  return loadState().threads[sessionId] || null;
}
export function setThread(sessionId, thread) {
  loadState().threads[sessionId] = thread;
  saveState();
}

/* ---------------- 虚拟工作区文件（IndexedDB） ---------------- */

let dbPromise = null;
const memFS = new Map();

function openDB() {
  if (dbPromise) return dbPromise;
  dbPromise = new Promise(resolve => {
    if (typeof indexedDB === 'undefined') { resolve(null); return; }
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(DB_STORE)) db.createObjectStore(DB_STORE, { keyPath: 'key' });
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => resolve(null);
  });
  return dbPromise;
}

async function tx(mode, fn) {
  const db = await openDB();
  if (!db) return null;
  return new Promise((resolve, reject) => {
    const t = db.transaction(DB_STORE, mode);
    const store = t.objectStore(DB_STORE);
    let out;
    try { out = fn(store); } catch (e) { reject(e); return; }
    t.oncomplete = () => resolve(out && out.result !== undefined ? out.result : out);
    t.onerror = () => reject(t.error);
  });
}

const fkey = (ws, path) => ws + '::' + path;

export async function fsList(wsId) {
  const db = await openDB();
  if (!db) return [...memFS.values()].filter(f => f.wsId === wsId);
  const all = await tx('readonly', st => st.getAll());
  return (all || []).filter(f => f.wsId === wsId);
}

export async function fsRead(wsId, path) {
  const db = await openDB();
  if (!db) {
    const f = memFS.get(fkey(wsId, path));
    return f ? f.content : null;
  }
  const rec = await tx('readonly', st => st.get(fkey(wsId, path)));
  return rec ? rec.content : null;
}

export async function fsWrite(wsId, path, content) {
  const rec = { key: fkey(wsId, path), wsId, path, content, updatedAt: nowMs(), size: content.length };
  const db = await openDB();
  if (!db) { memFS.set(rec.key, rec); return rec; }
  await tx('readwrite', st => st.put(rec));
  return rec;
}

export async function fsRemove(wsId, path) {
  const db = await openDB();
  if (!db) { memFS.delete(fkey(wsId, path)); return; }
  await tx('readwrite', st => st.delete(fkey(wsId, path)));
}

export async function fsRemoveWorkspace(wsId) {
  const files = await fsList(wsId);
  const db = await openDB();
  if (!db) { files.forEach(f => memFS.delete(f.key)); return; }
  await tx('readwrite', st => { files.forEach(f => st.delete(f.key)); });
}

/* ---------------- 导入 / 导出 ---------------- */

export function exportAll() {
  const safe = { ...loadState(), settings: { ...loadState().settings, apiKey: '' } };
  return JSON.stringify({ ...safe, exportedAt: new Date().toISOString() }, null, 2);
}

export function importAll(text) {
  const data = JSON.parse(text);
  if (!data || !Array.isArray(data.sessions) || !Array.isArray(data.workspaces)) {
    throw new Error('文件格式不对：缺少 sessions / workspaces');
  }
  const apiKey = state?.settings?.apiKey || '';
  state = migrate(data);
  state.settings.apiKey = apiKey;
  saveState(true);
  return state;
}

export async function wipeAll() {
  try {
    const db = await openDB();
    if (db) await tx('readwrite', st => st.clear());
  } catch (err) { console.warn('清空文件失败', err); }
  memFS.clear();
  if (accountId) {
    localStorage.removeItem(stateKey());
    auth.dropVault(accountId);
  }
  state = null;
  const fresh = loadState();
  saveState(true);
  return fresh;
}

export { uid, DEFAULT_SETTINGS };
