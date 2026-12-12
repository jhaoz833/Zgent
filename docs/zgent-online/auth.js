/* 本地账户：密码派生密钥，API Key 只以密文存在这台浏览器。
   账号与桌面端一致是「本机账户」：换浏览器/清缓存无法恢复，也不做跨设备同步。 */

const ACCOUNTS_KEY = 'zgent.online.accounts.v1';
const VAULT_PREFIX = 'zgent.online.vault.';
const ITERATIONS = 210000;
const CHECK_TEXT = 'zgent-account-v1';

const textEncoder = new TextEncoder();
const textDecoder = new TextDecoder();

function toB64(bytes) {
  let out = '';
  for (const b of new Uint8Array(bytes)) out += String.fromCharCode(b);
  return btoa(out);
}

function fromB64(str) {
  const raw = atob(str || '');
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

function cryptoReady() {
  return typeof crypto !== 'undefined' && crypto.subtle && typeof crypto.subtle.deriveKey === 'function';
}

function requireCrypto() {
  if (!cryptoReady()) {
    throw new Error('当前环境不支持本地加密，请用 https 或 localhost 打开本页');
  }
}

function readStore() {
  try {
    const raw = localStorage.getItem(ACCOUNTS_KEY);
    const data = raw ? JSON.parse(raw) : null;
    if (data && Array.isArray(data.accounts)) return data;
  } catch (err) {
    console.warn('读取本地账户失败', err);
  }
  return { accounts: [], lastEmail: '' };
}

function writeStore(data) {
  localStorage.setItem(ACCOUNTS_KEY, JSON.stringify(data));
}

function normalizeEmail(email) {
  return String(email || '').trim().toLowerCase();
}

async function deriveKey(password, salt) {
  const base = await crypto.subtle.importKey(
    'raw', textEncoder.encode(password), 'PBKDF2', false, ['deriveKey']
  );
  return crypto.subtle.deriveKey(
    { name: 'PBKDF2', salt, iterations: ITERATIONS, hash: 'SHA-256' },
    base,
    { name: 'AES-GCM', length: 256 },
    false,
    ['encrypt', 'decrypt']
  );
}

async function seal(key, text) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const cipher = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, textEncoder.encode(text));
  return { iv: toB64(iv), data: toB64(cipher) };
}

async function open(key, blob) {
  const iv = fromB64(blob.iv);
  const plain = await crypto.subtle.decrypt({ name: 'AES-GCM', iv }, key, fromB64(blob.data));
  return textDecoder.decode(plain);
}

export function accounts() {
  return readStore().accounts;
}

export function hasAccounts() {
  return accounts().length > 0;
}

export function lastEmail() {
  return readStore().lastEmail || '';
}

export function validate(email, password) {
  const mail = normalizeEmail(email);
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(mail)) return '请输入有效的邮箱地址';
  if (String(password || '').length < 8) return '密码至少 8 位';
  return '';
}

export async function register(email, password) {
  requireCrypto();
  const problem = validate(email, password);
  if (problem) throw new Error(problem);
  const mail = normalizeEmail(email);
  const data = readStore();
  if (data.accounts.some(item => item.email === mail)) {
    throw new Error('这个邮箱已经注册，请直接登录');
  }
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const key = await deriveKey(password, salt);
  const verifier = await seal(key, CHECK_TEXT);
  const account = {
    id: 'acc_' + Date.now().toString(36) + Math.random().toString(36).slice(2, 7),
    email: mail,
    salt: toB64(salt),
    verifier,
    createdAt: Date.now()
  };
  data.accounts.push(account);
  data.lastEmail = mail;
  writeStore(data);
  return { id: account.id, email: mail, key };
}

export async function login(email, password) {
  requireCrypto();
  const mail = normalizeEmail(email);
  const data = readStore();
  const account = data.accounts.find(item => item.email === mail);
  if (!account) throw new Error('没有找到这个邮箱，请先创建账户');
  const key = await deriveKey(String(password || ''), fromB64(account.salt));
  let check = '';
  try {
    check = await open(key, account.verifier);
  } catch (err) {
    throw new Error('邮箱或密码不正确');
  }
  if (check !== CHECK_TEXT) throw new Error('邮箱或密码不正确');
  data.lastEmail = mail;
  writeStore(data);
  return { id: account.id, email: mail, key };
}

/* 修改密码：先用旧密码解出账户，再用新密码生成新盐、新验证块，
   最后用新密钥重加密保险箱，调用方需要把新密钥接回去。 */
export async function changePassword(accountId, current, next, secrets) {
  requireCrypto();
  if (String(next || '').length < 8) throw new Error('新密码至少 8 位');
  const data = readStore();
  const account = data.accounts.find(item => item.id === accountId);
  if (!account) throw new Error('账户不存在');
  const oldKey = await deriveKey(String(current || ''), fromB64(account.salt));
  let check = '';
  try {
    check = await open(oldKey, account.verifier);
  } catch (err) {
    throw new Error('当前密码不正确');
  }
  if (check !== CHECK_TEXT) throw new Error('当前密码不正确');
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const key = await deriveKey(String(next), salt);
  account.salt = toB64(salt);
  account.verifier = await seal(key, CHECK_TEXT);
  writeStore(data);
  await saveVault(accountId, key, secrets || {});
  return key;
}

export async function saveVault(accountId, key, payload) {
  if (!accountId || !key) return;
  const blob = await seal(key, JSON.stringify(payload || {}));
  localStorage.setItem(VAULT_PREFIX + accountId, JSON.stringify(blob));
}

export async function loadVault(accountId, key) {
  if (!accountId || !key) return {};
  const raw = localStorage.getItem(VAULT_PREFIX + accountId);
  if (!raw) return {};
  try {
    const blob = JSON.parse(raw);
    return JSON.parse(await open(key, blob));
  } catch (err) {
    console.warn('解密本地密钥失败', err);
    return {};
  }
}

export function dropVault(accountId) {
  if (accountId) localStorage.removeItem(VAULT_PREFIX + accountId);
}
