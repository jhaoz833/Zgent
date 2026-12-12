/* Zgent · 开场动画
   三个场景：
     first   首次打开、还没有账户      固定欢迎语，不参与每日轮换
     welcome 刚注册成功                「账户已创建」+ 当天那句
     return  老用户回来                每天只播一次，内容每天变
   已注册但处于登出状态时不播，直接给登录卡。

   设计约束：
   - 动画本身全部由 CSS 关键帧驱动，JS 只负责挂载文案和移除。任何一步失败都必须
     fail-open —— 界面该出来还是得出来，绝不能因为开场动画把启动卡住。
   - 不 await 动画来阻塞 boot()；两者并行，动画有固定时长和硬超时兜底。
   - 开启「减少动态效果」时整段跳过。 */

const INTRO_PREF_KEY = "zgent.intro";      // "off" 表示在设置里关掉了
const INTRO_DAY_KEY = "zgent.intro.day";   // "YYYY-MM-DD"，老用户每天只播一次

/* 每日轮换的文案池。语气偏轻松有梗，但别太抽象——这是个工作 Agent。 */
const INTRO_LINES = [
  "已就位，等你发话。",
  "别卷了，先把需求说清楚。",
  "你说我做，主打一个听话。",
  "今天想整点什么活？",
  "情绪稳定，随时待命。",
  "有活尽管派，我扛得住。",
  "把活交给我，你去摸鱼。",
  "别的不说，先干起来。",
  "深呼吸，然后说需求。",
  "我在，随时开工。",
  "需求来了，接住。",
  "先做出来，再谈完美。",
  "一步一步来，不慌。",
  "今天也是干活的一天。",
  "换个说法，我可能就懂了。",
  "说个大概，剩下的我来补。",
];

const INTRO_FIRST = {
  over: "",
  title: "欢迎来到 Zgent",
  sub: "先建一个本机账户，然后就能开工了。",
};

const INTRO_WELCOME_TITLE = "账户已创建";

const INTRO_SCENE_MS = { first: 2400, welcome: 2600, return: 1900 };
const INTRO_LEAVE_MS = 260;
const INTRO_HARD_CAP_MS = 4000;   // animationend 在后台标签页可能不触发，必须有硬兜底

const introState = { playing: false, timer: 0, cap: 0, finish: null };

function introToday(date) {
  const d = date || new Date();
  return `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`;
}

function introWanted() {
  try { return localStorage.getItem(INTRO_PREF_KEY) !== "off"; } catch (error) { return true; }
}

function introPlayedToday() {
  try { return localStorage.getItem(INTRO_DAY_KEY) === introToday(); } catch (error) { return false; }
}

function introMarkPlayedToday() {
  try { localStorage.setItem(INTRO_DAY_KEY, introToday()); } catch (error) { /* 存不了就算了 */ }
}

/* FNV-1a：同一用户同一天永远同一句，不同用户不同句。零网络、离线可用、不会失败。 */
function introLineIndex(date, seed) {
  const key = `${introToday(date)}:${seed || ""}`;
  let hash = 2166136261;
  for (const ch of key) {
    hash ^= ch.codePointAt(0);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0) % INTRO_LINES.length;
}

function introDailyLine(seed, date) {
  return INTRO_LINES[introLineIndex(date || new Date(), seed)];
}

function introNickname(account) {
  const email = (account && account.email) || "";
  return email.split("@")[0] || "";
}

function introGreeting(date) {
  const hour = (date || new Date()).getHours();
  if (hour < 5) return "凌晨好";
  if (hour < 11) return "早上好";
  if (hour < 14) return "中午好";
  if (hour < 18) return "下午好";
  return "晚上好";
}

function introReducedMotion() {
  try { return matchMedia("(prefers-reduced-motion: reduce)").matches; } catch (error) { return false; }
}

/* 根据认证状态决定播哪个场景；返回 null 表示不播。 */
function introSceneFor(status) {
  if (!status || !introWanted() || introReducedMotion()) return null;
  if (status.authenticated) return introPlayedToday() ? null : "return";
  return status.mode === "setup" ? "first" : null;
}

function introFill(scene, account) {
  const over = $("introOver");
  const title = $("introTitle");
  const sub = $("introSub");
  if (!over || !title || !sub) return false;
  const nick = introNickname(account);
  if (scene === "first") {
    over.textContent = INTRO_FIRST.over;
    title.textContent = INTRO_FIRST.title;
    sub.textContent = INTRO_FIRST.sub;
  } else if (scene === "welcome") {
    over.textContent = nick ? `欢迎，${nick}` : "欢迎";
    title.textContent = INTRO_WELCOME_TITLE;
    sub.textContent = introDailyLine(nick);
  } else {
    over.textContent = nick ? `${introGreeting()}，${nick}` : introGreeting();
    title.textContent = introDailyLine(nick);
    sub.textContent = "";
  }
  over.hidden = !over.textContent;
  sub.hidden = !sub.textContent;
  return true;
}

function introCleanup() {
  const state = introState;
  if (state.timer) { clearTimeout(state.timer); state.timer = 0; }
  if (state.cap) { clearTimeout(state.cap); state.cap = 0; }
  const el = $("intro");
  if (el) {
    el.removeEventListener("click", state.finish);
    el.removeEventListener("keydown", state.finish);
    el.removeEventListener("touchstart", state.finish);
  }
  state.finish = null;
  state.playing = false;
}

function dismissIntro() {
  const el = $("intro");
  introCleanup();
  if (!el) return;
  el.dataset.leaving = "true";
  setTimeout(() => {
    el.hidden = true;
    el.dataset.leaving = "false";
    el.dataset.scene = "";
  }, INTRO_LEAVE_MS);
}

/* 挂载并播放。同步挂上遮罩（不闪），返回一个 Promise，动画结束或被跳过时兑现。 */
function playIntro(scene, options) {
  const el = $("intro");
  const resolved = Promise.resolve({ played: false, skipped: false });
  if (!el || !scene) return resolved;
  // 设置里关掉了、或者系统要求减少动态效果：整段跳过，别挡着界面。
  if (!introWanted() || introReducedMotion()) return resolved;
  let ready = false;
  try { ready = introFill(scene, options && options.account); } catch (error) { ready = false; }
  if (!ready) return resolved;

  const state = introState;
  if (state.playing) introCleanup();
  state.playing = true;
  el.dataset.scene = scene;
  el.dataset.leaving = "false";
  el.hidden = false;
  if (scene === "return") introMarkPlayedToday();

  return new Promise((resolve) => {
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      dismissIntro();
      resolve({ played: true, skipped: true });
    };
    state.finish = finish;
    el.addEventListener("click", finish);
    el.addEventListener("keydown", finish);
    el.addEventListener("touchstart", finish);
    state.timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      dismissIntro();
      resolve({ played: true, skipped: false });
    }, INTRO_SCENE_MS[scene] || INTRO_SCENE_MS.return);
    state.cap = setTimeout(finish, INTRO_HARD_CAP_MS);
  });
}

/* 兜底：脚本顺序异常时别让遮罩一直盖着界面。 */
function initIntro() {
  const el = $("intro");
  if (!el) return;
  el.hidden = true;
  el.dataset.leaving = "false";
}
