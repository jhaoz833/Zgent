/* Z·LAB 灵感实验室 —— 浮岛式玩法的 Zgent 适配层。
   职责：渲染玩法 / 原型展台 / 灵感账本；把灵感交给 Zgent（localStorage 交接后回工作台）；
   三个玩法：银河漫游（lab-galaxy.js）、星海垂钓（时机小游戏）、流星许愿。 */
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };
  var HANDOFF_KEY = "zgent.lab.handoff";
  var PROJECT_KEY = "zgent.project";
  var FISH_KEY = "zlab.fishing.v1";

  var state = {
    project: "",
    workspace: null,
    needsWorkspace: true,
    inspirations: [],
    prototypes: [],
    loaded: false,
    currentPlanet: null
  };

  var SOURCES = {
    galaxy: { label: "银河漫游", icon: "✦", cls: "src-galaxy" },
    fishing: { label: "星海垂钓", icon: "≈", cls: "src-fishing" },
    meteor: { label: "流星许愿", icon: "☄", cls: "src-meteor" },
    note: { label: "手记", icon: "✎", cls: "src-note" },
    agent: { label: "Agent", icon: "◈", cls: "src-note" },
    fudao: { label: "浮岛改编", icon: "↗", cls: "src-fudao" }
  };

  var NEW_PROTO_PROMPT =
    "在灵感实验室的「原型展台」上新建一个实验：先看看工作区 lab/ 目录里已经有哪些作品，" +
    "再做一个新的单文件网页原型（零外部依赖、打开就能玩），写到 lab/<英文短横线名字>.html，" +
    "写好 <title> 和 <meta name=\"description\">。题材你定，但要是 Z 世代会觉得好玩的东西。做完告诉我怎么玩。";

  /* ------------------------------------------------------------ 基础工具 */
  function readLocal(key) {
    try { return localStorage.getItem(key) || ""; } catch (e) { return ""; }
  }
  function writeLocal(key, value) {
    try { localStorage.setItem(key, value); } catch (e) { /* ignore */ }
  }
  function withProject(path) {
    if (!state.project) return path;
    return path + (path.indexOf("?") >= 0 ? "&" : "?") + "project=" + encodeURIComponent(state.project);
  }
  function api(path, options) {
    var opts = Object.assign({ credentials: "same-origin", headers: { "Content-Type": "application/json" } }, options || {});
    return fetch(path, opts).then(function (res) {
      return res.json().catch(function () { return null; }).then(function (data) {
        if (!res.ok) {
          var err = new Error((data && data.error) || "请求失败（" + res.status + "）");
          err.status = res.status;
          throw err;
        }
        return data || {};
      });
    });
  }
  function fmtTime(value) {
    var text = String(value || "");
    if (text.length >= 16) return text.slice(5, 16).replace("T", " ");
    return text;
  }
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }
  function clamp(v, lo, hi) { return v < lo ? lo : v > hi ? hi : v; }
  function mulberry32(seed) {
    var a = seed >>> 0;
    return function () {
      a |= 0; a = (a + 0x6d2b79f5) | 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  var toastTimer = 0;
  function toast(message, tone) {
    var node = $("labToast");
    node.textContent = message;
    node.dataset.tone = tone || "";
    node.hidden = false;
    requestAnimationFrame(function () { node.dataset.show = "true"; });
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      node.dataset.show = "false";
      setTimeout(function () { node.hidden = true; }, 300);
    }, 2600);
  }

  function showAuthWall() { $("labAuth").hidden = false; }

  /* ------------------------------------------------------------ 背景星空 */
  function initBackdrop() {
    var canvas = $("labStars");
    var ctx = canvas.getContext("2d");
    var W = 0, H = 0, DPR = 1, stars = [], meteors = [], t = 0, last = 0, nextMeteor = 3;

    function resize() {
      W = window.innerWidth;
      H = window.innerHeight;
      DPR = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(W * DPR);
      canvas.height = Math.round(H * DPR);
      ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
      var rnd = mulberry32(20261215);
      var count = Math.round(clamp((W * H) / 11000, 90, 260));
      stars = [];
      for (var i = 0; i < count; i++) {
        var tone = rnd();
        stars.push({
          x: rnd() * W, y: rnd() * H,
          r: 0.35 + rnd() * 1.15,
          a: 0.2 + rnd() * 0.55,
          p: rnd() * Math.PI * 2,
          tw: 0.4 + rnd() * 1.5,
          c: tone > 0.84 ? "245,217,160" : tone > 0.6 ? "179,157,255" : "226,232,255"
        });
      }
    }

    function spawnBgMeteor() {
      var fromX = W * (0.45 + Math.random() * 0.55);
      var fromY = Math.random() * H * 0.35;
      var ang = -0.62 + Math.random() * 0.18;
      var sp = 380 + Math.random() * 260;
      meteors.push({ x: fromX, y: fromY, vx: Math.cos(ang) * sp * -1, vy: Math.sin(ang) * sp, len: 0.22 + Math.random() * 0.1, life: 0, max: 0.9 + Math.random() * 0.5 });
    }

    function frame(now) {
      requestAnimationFrame(frame);
      var dt = Math.min(0.05, (now - last) / 1000 || 0);
      last = now;
      t += dt;
      ctx.clearRect(0, 0, W, H);
      for (var i = 0; i < stars.length; i++) {
        var s = stars[i];
        var tw = 0.6 + 0.4 * Math.sin(t * s.tw + s.p);
        ctx.fillStyle = "rgba(" + s.c + "," + (s.a * tw).toFixed(3) + ")";
        ctx.beginPath();
        ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2);
        ctx.fill();
      }
      if (t > nextMeteor) {
        spawnBgMeteor();
        nextMeteor = t + 4 + Math.random() * 6;
      }
      for (var m = meteors.length - 1; m >= 0; m--) {
        var mt = meteors[m];
        mt.life += dt;
        if (mt.life > mt.max) { meteors.splice(m, 1); continue; }
        mt.x += mt.vx * dt;
        mt.y += mt.vy * dt;
        var alpha = Math.sin(Math.min(1, mt.life / mt.max) * Math.PI) * 0.7;
        var tx = mt.x - mt.vx * mt.len;
        var ty = mt.y - mt.vy * mt.len;
        var g = ctx.createLinearGradient(mt.x, mt.y, tx, ty);
        g.addColorStop(0, "rgba(255,246,220," + alpha.toFixed(3) + ")");
        g.addColorStop(1, "rgba(255,246,220,0)");
        ctx.strokeStyle = g;
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        ctx.moveTo(mt.x, mt.y);
        ctx.lineTo(tx, ty);
        ctx.stroke();
      }
    }

    resize();
    window.addEventListener("resize", resize);
    requestAnimationFrame(frame);
  }

  /* ------------------------------------------------------------ 数据加载与渲染 */
  function renderWorkspaceChip() {
    var chip = $("labWsChip");
    if (state.workspace) {
      chip.dataset.empty = "false";
      $("labWsName").textContent = state.workspace.name;
      chip.title = "当前工作区：" + state.workspace.path;
    } else {
      chip.dataset.empty = "true";
      $("labWsName").textContent = "未选择工作区";
      chip.title = "回工作台选择一个文件夹";
    }
    $("labNotice").hidden = !state.needsWorkspace;
  }

  function updateStats() {
    $("statInsp").textContent = String(state.inspirations.length);
    $("statProto").textContent = String(state.prototypes.length);
    $("ledgerCount").textContent = state.inspirations.length + " 份";
    $("protoCount").textContent = state.prototypes.length + " 个原型";
  }

  function renderPrototypes() {
    var grid = $("protoGrid");
    grid.textContent = "";
    if (!state.prototypes.length) {
      var box = el("div", "proto-empty");
      var slots = el("div", "proto-slots");
      for (var i = 0; i < 3; i++) slots.appendChild(el("i", "", "✦"));
      box.appendChild(slots);
      box.appendChild(el("b", "", "展台还是空的"));
      box.appendChild(el("p", "", "把一条灵感交给 Zgent，它会按创作设计技能包，在工作区 lab/ 里搭出第一座可以打开就玩的小岛。"));
      var cta = el("button", "btn btn-gold", "让 Zgent 建一个实验 →");
      cta.type = "button";
      cta.addEventListener("click", function () { handoff(NEW_PROTO_PROMPT, "creative-lab"); });
      box.appendChild(cta);
      grid.appendChild(box);
      return;
    }
    state.prototypes.forEach(function (proto) {
      var card = el("article", "proto-card");
      card.appendChild(el("p", "proto-kicker", "✦ LAB PROTOTYPE"));
      card.appendChild(el("h3", "proto-title", proto.title || proto.name));
      card.appendChild(el("p", "proto-desc", proto.desc || "这个原型还没有写说明，点开直接玩。"));
      if (proto.origin && proto.origin.slug) {
        var origin = el("p", "proto-origin", "↗ 改编自浮岛《" + (proto.origin.title || proto.origin.slug) + "》" + (proto.origin.author ? " · @" + proto.origin.author : ""));
        card.appendChild(origin);
      }
      var meta = el("div", "proto-meta");
      meta.appendChild(el("span", "", proto.path + " · " + fmtTime(proto.updated_at)));
      card.appendChild(meta);
      var actions = el("div", "proto-actions");
      var play = el("button", "proto-play", "玩 →");
      play.type = "button";
      play.addEventListener("click", function () { openPlayer(proto); });
      actions.appendChild(play);
      var publish = el("button", "proto-play proto-export", "上架浮岛 ↗");
      publish.type = "button";
      publish.title = "导出上岛包（fudao.play/1）：自动校验 + manifest + 封面 + 验收回执";
      publish.addEventListener("click", function () { openExport(proto); });
      actions.appendChild(publish);
      card.appendChild(actions);
      grid.appendChild(card);
    });
    var addCard = el("article", "proto-card proto-add");
    addCard.appendChild(el("p", "proto-kicker", "✦ NEW SLOT"));
    addCard.appendChild(el("h3", "proto-title", "再建一个实验"));
    addCard.appendChild(el("p", "proto-desc", "把下一条灵感交给 Zgent，它会在这个目录里多写一个能玩的单文件原型。"));
    var addBtn = el("button", "proto-play", "交给 Zgent →");
    addBtn.type = "button";
    addBtn.addEventListener("click", function () { handoff(NEW_PROTO_PROMPT, "creative-lab"); });
    addCard.appendChild(addBtn);
    grid.appendChild(addCard);
  }

  function renderLedger() {
    var list = $("ledgerList");
    list.textContent = "";
    if (!state.inspirations.length) {
      var empty = el("div", "ledger-empty");
      empty.appendChild(el("span", "le-mark", "✦"));
      empty.appendChild(el("b", "", "账本还是空的"));
      empty.appendChild(el("span", "", "玩一局银河漫游、星海垂钓或流星许愿，或在左边随手记一条——灵感会按工作区存进 .zgent/lab/inspirations.json。"));
      list.appendChild(empty);
      return;
    }
    state.inspirations.forEach(function (insp) {
      var card = el("article", "insp");
      card.appendChild(el("p", "insp-text", insp.text));
      var foot = el("div", "insp-foot");
      var src = SOURCES[insp.source] || SOURCES.note;
      var srcChip = el("span", "insp-src " + src.cls, src.icon + " " + (insp.module || src.label));
      foot.appendChild(srcChip);
      if (insp.meta && insp.meta.domain) foot.appendChild(el("span", "insp-domain", insp.meta.domain));
      if (insp.meta && insp.meta.planet && insp.module.indexOf(insp.meta.planet) < 0) foot.appendChild(el("span", "insp-domain", insp.meta.planet));
      foot.appendChild(el("time", "insp-time", fmtTime(insp.at)));
      card.appendChild(foot);

      var actions = el("div", "insp-actions");
      var make = el("button", "mini primary", insp.source === "fudao" ? "交给 Zgent 改编 →" : "交给 Zgent 做原型 →");
      make.type = "button";
      make.addEventListener("click", function () { handoff(makePrompt(insp), "creative-lab"); });
      var play = el("button", "mini", "陪我玩");
      play.type = "button";
      play.addEventListener("click", function () { handoff(playPrompt(insp), "play"); });
      var del = el("button", "mini danger", "移除");
      del.type = "button";
      del.addEventListener("click", function () { removeInspiration(insp.id); });
      actions.appendChild(make);
      actions.appendChild(play);
      actions.appendChild(del);
      card.appendChild(actions);
      list.appendChild(card);
    });
  }

  function renderWishRecent() {
    var box = $("wishRecent");
    box.textContent = "";
    var wishes = state.inspirations.filter(function (item) { return item.source === "meteor"; }).slice(0, 3);
    if (!wishes.length) {
      box.appendChild(el("p", "wish-recent-empty", "还没有愿望飞过——写下第一条，它会出现在这里。"));
      return;
    }
    wishes.forEach(function (wish) {
      var row = el("div", "wish-recent-item");
      row.appendChild(el("span", "wr-star", "✦"));
      row.appendChild(el("span", "", wish.text));
      box.appendChild(row);
    });
  }

  function renderAll() {
    renderWorkspaceChip();
    updateStats();
    renderPrototypes();
    renderLedger();
    renderWishRecent();
  }

  function loadLab(options) {
    return api(withProject("/api/lab/state")).then(function (data) {
      state.needsWorkspace = !!data.needs_workspace;
      state.workspace = data.workspace || null;
      state.inspirations = data.inspirations || [];
      state.prototypes = data.prototypes || [];
      state.loaded = true;
      if (data.workspace && data.workspace.id) {
        state.project = data.workspace.id;
        writeLocal(PROJECT_KEY, state.project);
      }
      $("labAuth").hidden = true;
      renderAll();
      maybeAutoImport();
    }).catch(function (err) {
      if (err.status === 401) { showAuthWall(); return; }
      if (!options || !options.silent) toast(err.message || "实验室读取失败", "bad");
    });
  }

  /* ------------------------------------------------------------ 灵感入册 / 交接 */
  function keepInspiration(payload) {
    if (state.needsWorkspace || !state.workspace) {
      toast("先回工作台选一个工作区，灵感才有地方入册", "bad");
      return Promise.resolve(null);
    }
    var body = Object.assign({ project: state.project }, payload);
    return api("/api/lab/inspirations", { method: "POST", body: JSON.stringify(body) }).then(function (data) {
      state.inspirations = data.inspirations || [];
      updateStats();
      renderLedger();
      renderWishRecent();
      return data.inspiration || null;
    }).catch(function (err) {
      if (err.status === 401) showAuthWall();
      toast(err.message || "入册失败", "bad");
      return null;
    });
  }

  function removeInspiration(id) {
    api(withProject("/api/lab/inspirations/" + encodeURIComponent(id)), { method: "DELETE" }).then(function (data) {
      state.inspirations = data.inspirations || [];
      updateStats();
      renderLedger();
      renderWishRecent();
      toast("已从账本移除");
    }).catch(function (err) {
      if (err.status === 401) showAuthWall();
      toast(err.message || "移除失败", "bad");
    });
  }

  function handoff(text, skill) {
    writeLocal(HANDOFF_KEY, JSON.stringify({ text: text, skill: skill || "", at: Date.now() }));
    window.location.href = "/";
  }

  function makePrompt(insp) {
    var src = SOURCES[insp.source] || SOURCES.note;
    if (insp.source === "fudao" && insp.meta && insp.meta.file) {
      return [
        "我在浮岛灵感实验室导入了岛民作品《" + (insp.meta.title || insp.meta.play) + "》（@" + (insp.meta.author || "岛民") + "），已经从浮岛存到 lab/" + insp.meta.file + "。",
        "先读一遍这个原型现在的玩法，别重写；再按我的想法把它改编成一个我自己的版本：",
        "要求：保持单文件、零外部依赖、打开就能玩；改完把 <title> 和 <meta name=\"description\"> 同步更新，再用三句话告诉我改了什么、怎么玩。"
      ].join("\n");
    }
    var lines = [
      "把我在灵感实验室里采到的这份灵感，做成一个可以玩的单文件网页原型。",
      "",
      "灵感：" + insp.text
    ];
    if (insp.meta && insp.meta.planet) {
      lines.push("来自：银河漫游 · " + insp.meta.planet + (insp.meta.domain ? "（" + insp.meta.domain + "）" : ""));
    } else {
      lines.push("来源：" + (insp.module || src.label));
    }
    lines.push("");
    lines.push("要求：写到 lab/ 目录下的 lab/<英文短横线名字>.html，单文件零外部依赖，打开就能玩；写好 <title> 和 <meta name=\"description\">，完成后用三句话告诉我怎么玩。");
    return lines.join("\n");
  }

  function playPrompt(insp) {
    return "我在灵感实验室记下了这份灵感：「" + insp.text + "」。陪我围绕它玩一轮——你来定玩法，直接开始，别说教。";
  }

  /* ------------------------------------------------------------ 阶段一：银河漫游 */
  var galaxy = null;
  var GALAXY_SPEEDS = [0.5, 1, 2, 4];
  var galaxySpeedIdx = 1;

  function updateGalaxyOffset() {
    if (!galaxy) return;
    if (window.innerWidth >= 900) {
      galaxy.setViewOffset(-Math.min(180, window.innerWidth * 0.12), 0);
    } else {
      galaxy.setViewOffset(0, -Math.round(window.innerHeight * 0.16));
    }
  }

  function updateGalaxyChipActive(index) {
    var chips = $("galaxyChips").querySelectorAll(".gp-chip");
    for (var i = 0; i < chips.length; i++) {
      chips[i].dataset.active = i === index ? "true" : "false";
    }
  }

  function renderGalaxyChips() {
    var box = $("galaxyChips");
    box.textContent = "";
    galaxy.planets.forEach(function (planet, index) {
      var chip = el("button", "gp-chip");
      chip.type = "button";
      chip.style.setProperty("--tone", planet.color);
      chip.appendChild(el("i"));
      chip.appendChild(document.createTextNode(planet.name));
      chip.addEventListener("click", function () { galaxy.select(index); });
      box.appendChild(chip);
    });
  }

  function handleGalaxySelect(planet) {
    state.currentPlanet = planet || null;
    var detail = $("galaxyDetail");
    var empty = $("galaxyPanelEmpty");
    if (!planet) {
      detail.hidden = true;
      empty.hidden = false;
      updateGalaxyChipActive(-1);
      return;
    }
    detail.hidden = false;
    empty.hidden = true;
    $("gpEn").textContent = planet.en;
    $("gpName").textContent = planet.name;
    $("gpType").textContent = planet.type + " · " + planet.en;
    $("gpDesc").textContent = planet.desc;
    $("gpDomain").textContent = planet.domain;
    $("gpSeed").textContent = planet.seed;
    var keep = $("gpKeep");
    keep.disabled = false;
    keep.textContent = "✦ 灵感入册";
    updateGalaxyChipActive(galaxy ? galaxy.planets.indexOf(planet) : -1);
  }

  function ensureGalaxy() {
    if (galaxy) return galaxy;
    if (!window.ZLabGalaxy) { toast("银河漫游模块没有加载成功", "bad"); return null; }
    galaxy = window.ZLabGalaxy.create($("galaxyCanvas"), { onSelect: handleGalaxySelect });
    renderGalaxyChips();
    updateGalaxyOffset();
    return galaxy;
  }

  function bindGalaxyControls() {
    $("gpKeep").addEventListener("click", function () {
      var planet = state.currentPlanet;
      if (!planet) return;
      var btn = $("gpKeep");
      btn.disabled = true;
      keepInspiration({
        text: planet.seed,
        source: "galaxy",
        module: "银河漫游",
        meta: { planet: planet.name, domain: planet.domain }
      }).then(function (rec) {
        btn.disabled = false;
        if (rec) {
          btn.textContent = "已入册 ✓";
          toast("「" + planet.name + "」的灵感已入册");
        }
      });
    });
    $("gpMake").addEventListener("click", function () {
      var planet = state.currentPlanet;
      if (!planet) return;
      handoff(
        "围绕「" + planet.name + " · " + planet.domain + "」这份灵感：" + planet.seed +
        "\n\n把它做成一个可以玩的单文件网页原型，写到 lab/<英文短横线名字>.html，零外部依赖，写好 title 和 description，完成后告诉我怎么玩。",
        "creative-lab"
      );
    });
    $("galaxySpeed").addEventListener("click", function () {
      galaxySpeedIdx = (galaxySpeedIdx + 1) % GALAXY_SPEEDS.length;
      $("galaxySpeed").textContent = "速度 " + GALAXY_SPEEDS[galaxySpeedIdx] + "×";
      if (galaxy) galaxy.setSpeed(GALAXY_SPEEDS[galaxySpeedIdx]);
    });
    $("galaxyReset").addEventListener("click", function () {
      if (galaxy) galaxy.resetView();
    });
  }

  function stopGalaxy() {
    if (galaxy) galaxy.stop();
  }

  /* ------------------------------------------------------------ 阶段二：星海垂钓 */
  var FISH = [
    {
      id: "star-sprat", name: "星屑小鱼", en: "STAR SPRAT", rarity: "common", weight: 52,
      color: "#cfd8ff", desc: "成群游过舷边，像一把撒进海里的盐。",
      seed: "用 100 粒最小的元素（点、字、帧）拼出一个完整画面。"
    },
    {
      id: "moon-slip", name: "月光滑鱼", en: "MOON SLIP", rarity: "common", weight: 30,
      color: "#9fb6ff", desc: "只在月光落在水面时出现，手一碰就滑走。",
      seed: "只画光与影，不画物体：让观众自己认出那是什么。"
    },
    {
      id: "wish-koi", name: "许愿锦鲤", en: "WISH KOI", rarity: "rare", weight: 9,
      color: "#f5d9a0", desc: "把愿望说给它听，它会替你带到星海深处。",
      seed: "把一句愿望做成一张可以转发的海报，只能用一个颜色。"
    },
    {
      id: "meteor-ray", name: "流星鳐", en: "METEOR RAY", rarity: "rare", weight: 3,
      color: "#b39dff", desc: "流星雨夜的访客，翅膀上还带着没烧完的光。",
      seed: "设计一个 15 秒内必须玩完、但让人想再玩一次的小互动。"
    },
    {
      id: "lantern-fish", name: "深海灯笼", en: "LANTERN FISH", rarity: "rare", weight: 5,
      color: "#7fe3d4", desc: "提着一盏小灯，在夜里为迷路的岛照明。",
      seed: "为一个看不见的东西设计一盏会呼吸的灯。"
    },
    {
      id: "island-whale", name: "岛心鲸", en: "ISLAND WHALE", rarity: "legendary", weight: 1,
      color: "#6f8dff", desc: "传说每座浮岛的心脏，都是一条沉睡的鲸。",
      seed: "做一座只有一个人的小岛：给它世界规则，不写使用说明。"
    }
  ];
  var RARITY = { common: "常见", rare: "稀有", legendary: "传说" };
  var fishState = { caught: {}, total: 0 };
  var fishMode = "idle";
  var fishRaf = 0, fishAmbRaf = 0;
  var fishStart = 0, fishZoneStart = 0.45, fishZoneFrac = 0.3, fishSpeed = 0.62;
  var fishPending = null;
  var fishPhase = 0;

  function loadFishState() {
    try {
      var raw = JSON.parse(readLocal(FISH_KEY) || "{}");
      var caught = {};
      if (raw && typeof raw.caught === "object" && raw.caught) {
        Object.keys(raw.caught).forEach(function (key) {
          var n = Number(raw.caught[key]);
          if (n > 0) caught[key] = Math.floor(n);
        });
      }
      fishState = { caught: caught, total: Math.max(0, Number(raw && raw.total) || 0) };
    } catch (e) {
      fishState = { caught: {}, total: 0 };
    }
  }
  function saveFishState() { writeLocal(FISH_KEY, JSON.stringify(fishState)); }

  function caughtSpecies() {
    return FISH.filter(function (f) { return fishState.caught[f.id] > 0; }).length;
  }

  function renderFishDex() {
    var box = $("fishDex");
    box.textContent = "";
    FISH.forEach(function (fish) {
      var count = fishState.caught[fish.id] || 0;
      var chip = el("span", "dex-chip");
      chip.dataset.caught = count > 0 ? "true" : "false";
      chip.dataset.rarity = fish.rarity;
      var dot = el("i");
      dot.style.background = count > 0 ? fish.color : "currentColor";
      chip.appendChild(dot);
      chip.appendChild(document.createTextNode(count > 0 ? fish.name : "？？？"));
      if (count > 0) chip.appendChild(el("b", "", "×" + count));
      box.appendChild(chip);
    });
    $("fishDexMeta").textContent = "图鉴 " + caughtSpecies() + " / " + FISH.length;
  }

  function pickFish() {
    var totalWeight = 0;
    FISH.forEach(function (f) { totalWeight += f.weight; });
    var roll = Math.random() * totalWeight;
    for (var i = 0; i < FISH.length; i++) {
      roll -= FISH[i].weight;
      if (roll <= 0) return FISH[i];
    }
    return FISH[0];
  }

  function fishResetUi() {
    fishMode = "idle";
    fishPending = null;
    $("fishResult").hidden = true;
    $("fishTrack").hidden = true;
    $("fishReel").hidden = true;
    $("fishCast").hidden = false;
    $("fishCast").textContent = "抛出鱼竿";
    $("fishMsg").textContent = "夜色刚好，抛一竿吧";
  }

  function fishCast() {
    if (fishMode !== "idle") return;
    fishMode = "casting";
    fishPending = null;
    fishZoneFrac = Math.max(0.15, 0.3 - Math.min(fishState.total, 24) * 0.006);
    fishZoneStart = 0.1 + Math.random() * (0.9 - fishZoneFrac - 0.1);
    fishSpeed = 0.62 + Math.min(fishState.total, 30) * 0.018;
    var zone = $("fishZone");
    zone.style.left = (fishZoneStart * 100).toFixed(2) + "%";
    zone.style.width = (fishZoneFrac * 100).toFixed(2) + "%";
    $("fishMarker").style.left = "0%";
    $("fishTrack").hidden = false;
    $("fishCast").hidden = true;
    $("fishReel").hidden = false;
    $("fishResult").hidden = true;
    $("fishMsg").textContent = "有东西靠近了……在光带里收线！";
    fishStart = performance.now();
    var tick = function (now) {
      if (fishMode !== "casting") return;
      var elapsed = (now - fishStart) / 1000;
      var phase = (elapsed * fishSpeed) % 2;
      var pos = phase < 1 ? phase : 2 - phase;
      $("fishMarker").style.left = (pos * 100).toFixed(2) + "%";
      fishRaf = requestAnimationFrame(tick);
    };
    fishRaf = requestAnimationFrame(tick);
  }

  function fishReel() {
    if (fishMode !== "casting") return;
    var pos = parseFloat($("fishMarker").style.left) / 100 || 0;
    cancelAnimationFrame(fishRaf);
    var hit = pos >= fishZoneStart && pos <= fishZoneStart + fishZoneFrac;
    if (!hit) {
      fishMode = "idle";
      $("fishTrack").hidden = true;
      $("fishReel").hidden = true;
      $("fishCast").hidden = false;
      $("fishCast").textContent = "再抛一竿";
      $("fishMsg").textContent = "脱钩了……它滑进星海里了，再试一次";
      return;
    }
    var fish = pickFish();
    fishState.total += 1;
    fishState.caught[fish.id] = (fishState.caught[fish.id] || 0) + 1;
    saveFishState();
    fishMode = "result";
    fishPending = fish;
    $("fishTrack").hidden = true;
    $("fishReel").hidden = true;
    $("fishResult").hidden = false;
    $("fishMsg").textContent = "钓到了！";
    $("frEn").textContent = fish.en;
    $("frName").textContent = fish.name;
    var rr = $("frRarity");
    rr.textContent = RARITY[fish.rarity];
    rr.dataset.rarity = fish.rarity;
    $("frDesc").textContent = fish.desc;
    $("frSeed").textContent = fish.seed;
    var keep = $("frKeep");
    keep.disabled = false;
    keep.textContent = "✦ 灵感入册";
    $("frAgain").textContent = "再抛一竿";
    renderFishDex();
  }

  function fishAmbientFrame(now, ctx, dims, lastRef) {
    if (activeStage !== "fishing") return;
    var dt = Math.min(0.05, (now - lastRef.value) / 1000 || 0);
    lastRef.value = now;
    fishPhaseTime += dt;
    drawFishAmbient(ctx, dims, fishPhaseTime);
    fishAmbRaf = requestAnimationFrame(function (t) { fishAmbientFrame(t, ctx, dims, lastRef); });
  }
  var fishPhaseTime = 0;

  function drawFishAmbient(ctx, dims, t) {
    var W = dims.w, H = dims.h;
    var horizon = H * 0.58;
    var sky = ctx.createLinearGradient(0, 0, 0, horizon);
    sky.addColorStop(0, "#0b1134");
    sky.addColorStop(0.55, "#0d1742");
    sky.addColorStop(1, "#131f55");
    ctx.fillStyle = sky;
    ctx.fillRect(0, 0, W, horizon);
    var sea = ctx.createLinearGradient(0, horizon, 0, H);
    sea.addColorStop(0, "#0c1745");
    sea.addColorStop(1, "#04081c");
    ctx.fillStyle = sea;
    ctx.fillRect(0, horizon, W, H - horizon);

    for (var i = 0; i < dims.stars.length; i++) {
      var s = dims.stars[i];
      var alpha = s.a * (0.6 + 0.4 * Math.sin(t * s.tw + s.p));
      ctx.fillStyle = "rgba(" + s.c + "," + alpha.toFixed(3) + ")";
      ctx.beginPath();
      ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2);
      ctx.fill();
    }

    var glow = ctx.createLinearGradient(0, 0, W, 0);
    glow.addColorStop(0, "rgba(142,162,255,0)");
    glow.addColorStop(0.5, "rgba(142,162,255,0.42)");
    glow.addColorStop(1, "rgba(142,162,255,0)");
    ctx.strokeStyle = glow;
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    ctx.moveTo(0, horizon);
    ctx.lineTo(W, horizon);
    ctx.stroke();

    for (var layer = 0; layer < 3; layer++) {
      ctx.beginPath();
      for (var x = -12; x <= W + 12; x += 12) {
        var y = horizon + 18 + layer * 28 + Math.sin(x * 0.008 * (layer + 1) + t * (0.7 + layer * 0.28) + layer * 1.7) * (4 + layer * 1.6);
        if (x === -12) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }
      ctx.strokeStyle = "rgba(142,162,255," + (0.075 + layer * 0.04).toFixed(3) + ")";
      ctx.lineWidth = 1.2;
      ctx.stroke();
    }

    if (fishMode === "casting") {
      var bx = W * 0.5;
      var by = horizon + 26 + Math.sin(t * 2.4) * 4;
      ctx.strokeStyle = "rgba(255,255,255,0.28)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(W * 0.5, H * 0.1);
      ctx.lineTo(bx, by);
      ctx.stroke();
      var halo = ctx.createRadialGradient(bx, by, 0, bx, by, 26);
      halo.addColorStop(0, "rgba(245,217,160,0.55)");
      halo.addColorStop(1, "rgba(245,217,160,0)");
      ctx.fillStyle = halo;
      ctx.beginPath();
      ctx.arc(bx, by, 26, 0, Math.PI * 2);
      ctx.fill();
      var bob = ctx.createLinearGradient(bx, by - 5, bx, by + 5);
      bob.addColorStop(0, "#ffe2b8");
      bob.addColorStop(1, "#ff9a8b");
      ctx.fillStyle = bob;
      ctx.beginPath();
      ctx.arc(bx, by, 5, 0, Math.PI * 2);
      ctx.fill();
      for (var r = 0; r < 3; r++) {
        var radius = ((t * 30 + r * 22) % 66) + 8;
        ctx.strokeStyle = "rgba(127,227,212," + (0.3 * (1 - radius / 74)).toFixed(3) + ")";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.ellipse(bx, by + 2, radius, radius * 0.28, 0, 0, Math.PI * 2);
        ctx.stroke();
      }
    }
  }

  function startFishing() {
    fishResetUi();
    loadFishState();
    renderFishDex();
    var canvas = $("fishCanvas");
    var ctx = canvas.getContext("2d");
    var dims = { w: 1, h: 1, stars: [] };
    var lastRef = { value: performance.now() };
    fishPhaseTime = 0;

    var resize = function () {
      var rect = canvas.getBoundingClientRect();
      dims.w = Math.max(1, Math.round(rect.width));
      dims.h = Math.max(1, Math.round(rect.height));
      var dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(dims.w * dpr);
      canvas.height = Math.round(dims.h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      var rnd = mulberry32(77123);
      dims.stars = [];
      var count = Math.round(clamp((dims.w * dims.h) / 9000, 50, 160));
      for (var i = 0; i < count; i++) {
        var tone = rnd();
        dims.stars.push({
          x: rnd() * dims.w,
          y: rnd() * dims.h * 0.52,
          r: 0.4 + rnd() * 1.1,
          a: 0.25 + rnd() * 0.5,
          p: rnd() * Math.PI * 2,
          tw: 0.4 + rnd() * 1.4,
          c: tone > 0.8 ? "245,217,160" : tone > 0.55 ? "179,157,255" : "226,232,255"
        });
      }
    };
    resize();
    drawFishAmbient(ctx, dims, 0);
    fishAmbRaf = requestAnimationFrame(function (t) { fishAmbientFrame(t, ctx, dims, lastRef); });
  }

  function stopFishing() {
    cancelAnimationFrame(fishRaf);
    cancelAnimationFrame(fishAmbRaf);
    fishRaf = 0;
    fishAmbRaf = 0;
    if (fishMode === "casting") fishMode = "idle";
  }

  function bindFishingControls() {
    $("fishCast").addEventListener("click", function () {
      if (fishMode === "casting") return;
      if (fishMode === "result") {
        $("fishResult").hidden = true;
        fishMode = "idle";
      }
      fishPending = null;
      fishCast();
    });
    $("fishReel").addEventListener("click", fishReel);
    $("frAgain").addEventListener("click", function () {
      $("fishResult").hidden = true;
      fishMode = "idle";
      fishPending = null;
      fishCast();
    });
    $("frKeep").addEventListener("click", function () {
      var fish = fishPending;
      if (!fish) return;
      var btn = $("frKeep");
      btn.disabled = true;
      keepInspiration({
        text: fish.seed,
        source: "fishing",
        module: "星海垂钓",
        meta: { fish: fish.name, rarity: fish.rarity }
      }).then(function (rec) {
        btn.disabled = false;
        if (rec) {
          btn.textContent = "已入册 ✓";
          toast("「" + fish.name + "」带来的灵感已入册");
        }
      });
    });
  }

  /* ------------------------------------------------------------ 阶段三：流星许愿 */
  var meteorRaf = 0;
  var meteorState = { t: 0, nextSpawn: 0.6, burst: 0, burstAt: 0, meteors: [], last: 0, dims: null };

  function spawnMeteor(strong) {
    var dims = meteorState.dims;
    if (!dims) return;
    var w = dims.w;
    var fromX = w * (0.42 + Math.random() * 0.62);
    var fromY = -30 - Math.random() * dims.h * 0.18;
    var sp = (strong ? 560 : 380) + Math.random() * 240;
    var ang = 0.62 + Math.random() * 0.2;
    meteorState.meteors.push({
      x: fromX, y: fromY,
      vx: -Math.cos(ang) * sp,
      vy: Math.sin(ang) * sp,
      len: 0.2 + Math.random() * 0.14,
      life: 0,
      max: (strong ? 1.5 : 1.1) + Math.random() * 0.7
    });
  }

  function drawMeteorScene(ctx, dims, t) {
    var W = dims.w, H = dims.h;
    ctx.clearRect(0, 0, W, H);
    var sky = ctx.createLinearGradient(0, 0, 0, H);
    sky.addColorStop(0, "#141235");
    sky.addColorStop(0.5, "#0a0d26");
    sky.addColorStop(1, "#04050d");
    ctx.fillStyle = sky;
    ctx.fillRect(0, 0, W, H);

    var neb = ctx.createRadialGradient(W * 0.5, H * 0.16, 0, W * 0.5, H * 0.16, Math.max(W, H) * 0.6);
    neb.addColorStop(0, "rgba(140,120,255,0.2)");
    neb.addColorStop(0.5, "rgba(90,80,200,0.06)");
    neb.addColorStop(1, "rgba(4,5,13,0)");
    ctx.fillStyle = neb;
    ctx.fillRect(0, 0, W, H);

    for (var i = 0; i < dims.stars.length; i++) {
      var s = dims.stars[i];
      var alpha = s.a * (0.55 + 0.45 * Math.sin(t * s.tw + s.p));
      ctx.fillStyle = "rgba(" + s.c + "," + alpha.toFixed(3) + ")";
      ctx.beginPath();
      ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  function drawMeteorHead(ctx, mt) {
    var alpha = Math.sin(Math.min(1, mt.life / mt.max) * Math.PI);
    var tx = mt.x - mt.vx * mt.len;
    var ty = mt.y - mt.vy * mt.len;
    var g = ctx.createLinearGradient(mt.x, mt.y, tx, ty);
    g.addColorStop(0, "rgba(255,250,235," + (alpha * 0.95).toFixed(3) + ")");
    g.addColorStop(0.35, "rgba(200,214,255," + (alpha * 0.55).toFixed(3) + ")");
    g.addColorStop(1, "rgba(179,157,255,0)");
    ctx.strokeStyle = g;
    ctx.lineWidth = 2;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(mt.x, mt.y);
    ctx.lineTo(tx, ty);
    ctx.stroke();
    var halo = ctx.createRadialGradient(mt.x, mt.y, 0, mt.x, mt.y, 9);
    halo.addColorStop(0, "rgba(255,246,220," + (alpha * 0.9).toFixed(3) + ")");
    halo.addColorStop(1, "rgba(255,246,220,0)");
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(mt.x, mt.y, 9, 0, Math.PI * 2);
    ctx.fill();
  }

  function meteorFrame(now) {
    if (activeStage !== "meteor") return;
    var dims = meteorState.dims;
    if (!dims) return;
    var dt = Math.min(0.05, (now - meteorState.last) / 1000 || 0);
    meteorState.last = now;
    meteorState.t += dt;

    if (meteorState.t > meteorState.nextSpawn) {
      spawnMeteor(false);
      meteorState.nextSpawn = meteorState.t + 0.7 + Math.random() * 2.1;
    }
    if (meteorState.burst > 0 && meteorState.t >= meteorState.burstAt) {
      spawnMeteor(true);
      meteorState.burst -= 1;
      meteorState.burstAt = meteorState.t + 0.07;
    }

    var ctx = $("meteorCanvas").getContext("2d");
    drawMeteorScene(ctx, dims, meteorState.t);
    for (var i = meteorState.meteors.length - 1; i >= 0; i--) {
      var mt = meteorState.meteors[i];
      mt.life += dt;
      if (mt.life > mt.max) { meteorState.meteors.splice(i, 1); continue; }
      mt.x += mt.vx * dt;
      mt.y += mt.vy * dt;
      drawMeteorHead(ctx, mt);
    }
    meteorRaf = requestAnimationFrame(meteorFrame);
  }

  function startMeteor() {
    var canvas = $("meteorCanvas");
    var rect = canvas.getBoundingClientRect();
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    var dims = { w: Math.max(1, Math.round(rect.width)), h: Math.max(1, Math.round(rect.height)), stars: [] };
    canvas.width = Math.round(dims.w * dpr);
    canvas.height = Math.round(dims.h * dpr);
    canvas.getContext("2d").setTransform(dpr, 0, 0, dpr, 0, 0);
    var rnd = mulberry32(40417);
    var count = Math.round(clamp((dims.w * dims.h) / 7000, 80, 220));
    for (var i = 0; i < count; i++) {
      var tone = rnd();
      dims.stars.push({
        x: rnd() * dims.w,
        y: rnd() * dims.h,
        r: 0.35 + rnd() * 1.15,
        a: 0.22 + rnd() * 0.5,
        p: rnd() * Math.PI * 2,
        tw: 0.4 + rnd() * 1.4,
        c: tone > 0.82 ? "245,217,160" : tone > 0.58 ? "179,157,255" : "226,232,255"
      });
    }
    meteorState.dims = dims;
    meteorState.t = 0;
    meteorState.last = performance.now();
    meteorState.nextSpawn = 0.5;
    meteorState.burst = 0;
    meteorState.meteors = [];
    renderWishRecent();
    meteorRaf = requestAnimationFrame(meteorFrame);
  }

  function stopMeteor() {
    cancelAnimationFrame(meteorRaf);
    meteorRaf = 0;
  }

  function burstMeteors() {
    meteorState.burst = 14;
    meteorState.burstAt = meteorState.t;
  }

  function submitWish() {
    var input = $("wishInput");
    var text = input.value.trim();
    if (!text) { input.focus(); return; }
    if (state.needsWorkspace || !state.workspace) {
      toast("先回工作台选一个工作区，愿望才有地方落进账本", "bad");
      return;
    }
    var btn = $("wishForm").querySelector('button[type="submit"]');
    btn.disabled = true;
    keepInspiration({ text: text, source: "meteor", module: "流星许愿" }).then(function (rec) {
      btn.disabled = false;
      if (rec) {
        input.value = "";
        burstMeteors();
        toast("愿望已入册 ✦ 流星替你去实现了");
      }
    });
  }

  function bindWishControls() {
    $("wishForm").addEventListener("submit", function (event) {
      event.preventDefault();
      submitWish();
    });
    $("wishInput").addEventListener("keydown", function (event) {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        submitWish();
      }
    });
  }

  /* ------------------------------------------------------------ 舞台管理 */
  var activeStage = "";

  var STAGES = {
    galaxy: { title: "银河漫游", en: "GALACTIC DRIFT", hint: "拖拽旋转视角 · 滚轮缩放 · 点击行星", scene: "stageSceneGalaxy" },
    fishing: { title: "星海垂钓", en: "STAR-SEA FISHING", hint: "抛竿 · 等咬钩 · 在光带里收线", scene: "stageSceneFishing" },
    meteor: { title: "流星许愿", en: "METEOR WISH", hint: "写下来，让它飞进账本", scene: "stageSceneMeteor" }
  };

  function openStage(name) {
    var cfg = STAGES[name];
    if (!cfg) return;
    activeStage = name;
    $("stageName").textContent = cfg.title;
    $("stageEn").textContent = cfg.en;
    $("stageHint").textContent = cfg.hint;
    ["stageSceneGalaxy", "stageSceneFishing", "stageSceneMeteor"].forEach(function (id) {
      $(id).hidden = id !== cfg.scene;
    });
    $("stage").hidden = false;
    document.body.classList.add("lab-lock");
    if (name === "galaxy") {
      var g = ensureGalaxy();
      if (g) {
        updateGalaxyOffset();
        g.start();
      }
    } else if (name === "fishing") {
      startFishing();
    } else if (name === "meteor") {
      startMeteor();
    }
  }

  function closeStage() {
    if (!activeStage) return;
    stopGalaxy();
    stopFishing();
    stopMeteor();
    activeStage = "";
    $("stage").hidden = true;
    if ($("player").hidden) document.body.classList.remove("lab-lock");
    loadLab({ silent: true });
  }

  /* ------------------------------------------------------------ 原型试玩器 */
  function openPlayer(proto) {
    var player = $("player");
    var frame = $("playerFrame");
    var loading = $("playerLoading");
    $("playerName").textContent = proto.title || proto.name;
    $("playerPath").textContent = proto.path;
    player.hidden = false;
    document.body.classList.add("lab-lock");
    frame.hidden = true;
    frame.removeAttribute("srcdoc");
    loading.hidden = false;
    loading.textContent = "正在装载原型……";
    api(withProject("/api/file?path=" + encodeURIComponent(proto.path))).then(function (data) {
      if (typeof data.content !== "string") throw new Error("原型内容为空");
      frame.srcdoc = data.content;
      frame.hidden = false;
      loading.hidden = true;
    }).catch(function (err) {
      loading.hidden = false;
      loading.textContent = "装载失败：" + (err.message || "未知错误");
    });
  }

  function closePlayer() {
    $("player").hidden = true;
    $("playerFrame").removeAttribute("srcdoc");
    $("playerFrame").hidden = true;
    if (!activeStage) document.body.classList.remove("lab-lock");
  }

  /* ------------------------------------------------------------ 上架浮岛：导出上岛包（fudao.play/1） */
  var exportDraft = null;

  function renderExportChecks(checks) {
    var list = $("exChecks");
    list.textContent = "";
    (checks || []).forEach(function (item) {
      var li = el("li");
      li.dataset.ok = item.ok ? "true" : "false";
      li.appendChild(el("i", "", item.ok ? "✓" : "✗"));
      li.appendChild(el("span", "", item.label));
      if (item.note) li.appendChild(el("em", "", item.note));
      li.title = item.note || "";
      list.appendChild(li);
    });
  }

  function renderExportPalette(palette) {
    var colors = palette && palette.length ? palette : ["#0b1026", "#f5d9a0"];
    $("exSw1").style.background = colors[0];
    $("exSw2").style.background = colors[1] || colors[0];
  }

  function setExportBusy(busy, label) {
    $("exSubmit").disabled = busy || !exportDraft || !exportDraft.playable;
    $("exClose").disabled = busy;
    $("exCancel").disabled = busy;
    if (label) $("exState").textContent = label;
  }

  function closeExport() {
    if ($("exportModal").hidden) return;
    $("exportModal").hidden = true;
    exportDraft = null;
    if (!activeStage && $("player").hidden) document.body.classList.remove("lab-lock");
  }

  function openExport(proto) {
    exportDraft = null;
    var modal = $("exportModal");
    $("exError").hidden = true;
    $("exChecks").textContent = "";
    $("exSubmit").disabled = true;
    $("exState").textContent = "正在读取原型与校验项…";
    modal.hidden = false;
    document.body.classList.add("lab-lock");
    api(withProject("/api/lab/export/draft?path=" + encodeURIComponent(proto.path))).then(function (d) {
      exportDraft = d;
      $("exTitleInput").value = d.title || "";
      $("exSummary").value = d.summary || "";
      $("exSlug").value = d.slug || "";
      $("exGithub").value = readLocal("zgent.lab.github") || "";
      $("exTags").value = (d.tags || []).join(", ");
      $("exControls").value = d.controls || "";
      $("exLicense").value = d.license || "CC-BY-4.0";
      $("exRemixOf").value = d.remix_of || "";
      renderExportPalette(d.palette);
      renderExportChecks(d.checks);
      setExportBusy(false, d.playable ? "6 项上岛校验通过 · 可直接生成上岛包" : "有检查项没通过：回工作台改完再导出");
      if ($("exTitleInput").focus) $("exTitleInput").focus();
    }).catch(function (err) {
      if (err.status === 401) showAuthWall();
      modal.hidden = true;
      if (!activeStage && $("player").hidden) document.body.classList.remove("lab-lock");
      toast(err.message || "读取原型失败", "bad");
    });
  }

  function downloadBlob(blob, filename) {
    var url = URL.createObjectURL(blob);
    var link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.style.display = "none";
    document.body.appendChild(link);
    link.click();
    setTimeout(function () {
      link.remove();
      URL.revokeObjectURL(url);
    }, 1200);
  }

  function submitExport() {
    if (!exportDraft) return;
    var payload = {
      project: state.project,
      path: exportDraft.path,
      slug: $("exSlug").value.trim().toLowerCase(),
      title: $("exTitleInput").value.trim(),
      summary: $("exSummary").value.trim(),
      author_github: $("exGithub").value.trim(),
      tags: $("exTags").value,
      controls: $("exControls").value.trim(),
      license: $("exLicense").value,
      palette: exportDraft.palette,
      remix_of: $("exRemixOf").value.trim().toLowerCase()
    };
    if (payload.remix_of) {
      payload.source = exportDraft.remix_of
        ? { skill: "creative-lab", module: "浮岛改编", inspiration: "fudao:" + exportDraft.remix_of }
        : { skill: "creative-lab", module: "浮岛改编", inspiration: "fudao:" + payload.remix_of };
    }
    $("exError").hidden = true;
    setExportBusy(true, "正在生成上岛包…");
    fetch("/api/lab/export", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (res) {
      if (!res.ok) {
        return res.json().catch(function () { return null; }).then(function (data) {
          var err = new Error((data && data.error) || "导出失败（" + res.status + "）");
          err.data = data;
          err.status = res.status;
          throw err;
        });
      }
      var slug = res.headers.get("X-Zgent-Play-Slug") || payload.slug || "play";
      return res.blob().then(function (blob) { return { blob: blob, slug: slug }; });
    }).then(function (result) {
      downloadBlob(result.blob, result.slug + "-fudao-play.zip");
      if (payload.author_github) writeLocal("zgent.lab.github", payload.author_github.replace(/^@/, ""));
      exportDraft = null;
      setExportBusy(false, "已生成 · 解压到浮岛 community-plays/ 后运行 npm run plays:build");
      toast("已生成 " + result.slug + "-fudao-play.zip：解压到浮岛 community-plays/ 后运行 npm run plays:build");
      setTimeout(closeExport, 1600);
    }).catch(function (err) {
      if (err.status === 401) showAuthWall();
      var msg = $("exError");
      msg.textContent = (err.message || "导出失败") + "。";
      msg.hidden = false;
      if (err.data && err.data.checks) renderExportChecks(err.data.checks);
      setExportBusy(false, "导出失败，见上方提示");
    });
  }

  /* ------------------------------------------------------------ 从浮岛导入：岛民作品 → lab/ 二创起点 */
  var importCatalog = null;
  var importBusy = false;
  var autoImportDone = false;

  function setImportError(message) {
    var box = $("imError");
    box.textContent = message || "";
    box.hidden = !message;
  }

  function setImportBusy(busy) {
    importBusy = busy;
    $("imGo").disabled = busy || state.needsWorkspace;
    $("imRef").disabled = busy;
    var buttons = document.querySelectorAll("#imList .im-go");
    for (var i = 0; i < buttons.length; i++) buttons[i].disabled = busy || state.needsWorkspace;
  }

  function importPrompt(play, filename) {
    var author = (play.author && (play.author.github || play.author.display)) || "岛民";
    return [
      "我在浮岛灵感实验室导入了岛民作品《" + play.title + "》（@" + author + "），已经存到 lab/" + filename + "。",
      "先读一遍它现在的玩法，别重写；再帮我把它改编成一个我自己的版本：",
      "要求：保持单文件、零外部依赖、打开就能玩；改完同步 <title> 和 <meta name=\"description\">，再用三句话告诉我改了什么、怎么玩。"
    ].join("\n");
  }

  function renderImportList() {
    var list = $("imList");
    list.textContent = "";
    var plays = importCatalog || [];
    $("imState").textContent = plays.length
      ? "浮岛展台共 " + plays.length + " 件作品 · 点「导入并改编」会存进工作区 lab/ 并回工作台预填改编提示"
      : "浮岛展台上还没有岛民作品";
    if (state.needsWorkspace || !state.workspace) {
      $("imState").textContent = "先回工作台选一个工作区，导入的原型才有地方落盘";
    }
    plays.forEach(function (play) {
      var item = el("article", "im-item");
      var main = el("div", "im-main");
      var head = el("div", "im-head");
      head.appendChild(el("h4", "im-title", play.title));
      if (play.remix_of) head.appendChild(el("span", "im-badge im-badge-remix", "改编"));
      if (play.featured) head.appendChild(el("span", "im-badge", "精选"));
      main.appendChild(head);
      main.appendChild(el("p", "im-summary", play.summary || "这件作品还没有写简介，导入后直接读源码吧。"));
      var meta = el("div", "im-meta");
      meta.appendChild(el("span", "im-author", "@" + ((play.author && (play.author.github || play.author.display)) || "岛民")));
      if (play.controls) meta.appendChild(el("span", "", "怎么玩：" + play.controls));
      if (play.verify && play.verify.total) meta.appendChild(el("span", "im-check", "✦ 验收 " + play.verify.passed + "/" + play.verify.total));
      main.appendChild(meta);
      item.appendChild(main);
      var go = el("button", "btn btn-ghost im-go", "导入并改编 →");
      go.type = "button";
      go.disabled = state.needsWorkspace || importBusy;
      go.addEventListener("click", function () { submitImport(play.slug); });
      item.appendChild(go);
      list.appendChild(item);
    });
  }

  function loadImportCatalog() {
    if (importCatalog) { renderImportList(); setImportBusy(importBusy); return; }
    $("imState").textContent = "正在读取浮岛展台…";
    api("/api/lab/community").then(function (data) {
      importCatalog = data.plays || [];
      renderImportList();
      setImportBusy(importBusy);
    }).catch(function (err) {
      if (err.status === 401) showAuthWall();
      $("imState").textContent = "浮岛展台暂时没连上";
      setImportError((err.message || "读取浮岛作品失败") + "；也可以稍后再试或直接填 slug 导入。");
      renderImportList();
      setImportBusy(importBusy);
    });
  }

  function openImport(preset) {
    $("importModal").hidden = false;
    document.body.classList.add("lab-lock");
    setImportError("");
    if (preset && !$("imRef").value) $("imRef").value = preset;
    renderImportList();
    setImportBusy(false);
    loadImportCatalog();
    if (!$("imRef").value) $("imRef").focus();
  }

  function closeImport() {
    if ($("importModal").hidden) return;
    $("importModal").hidden = true;
    setImportBusy(false);
    if (!$("exportModal").hidden || !$("player").hidden || activeStage) return;
    document.body.classList.remove("lab-lock");
  }

  function submitImport(ref) {
    var value = String(ref === undefined ? $("imRef").value : ref || "").trim();
    if (!value) { setImportError("先粘贴浮岛作品链接，或填写 slug"); $("imRef").focus(); return; }
    if (state.needsWorkspace || !state.workspace) {
      setImportError("先回工作台选一个工作区，导入的原型才有地方落盘");
      return;
    }
    if (importBusy) return;
    setImportError("");
    setImportBusy(true);
    $("imState").textContent = "正在从浮岛导入并复检哈希…";
    api("/api/lab/import", {
      method: "POST",
      body: JSON.stringify({ project: state.project, slug: value })
    }).then(function (data) {
      if (data.state) {
        state.needsWorkspace = !!data.state.needs_workspace;
        state.workspace = data.state.workspace || state.workspace;
        state.inspirations = data.state.inspirations || state.inspirations;
        state.prototypes = data.state.prototypes || state.prototypes;
        renderAll();
      }
      setImportBusy(false);
      closeImport();
      var title = data.play && data.play.title ? data.play.title : value;
      toast("已导入 lab/" + data.filename + " · 改编自《" + title + "》");
      setTimeout(function () {
        handoff(importPrompt(data.play || { title: title, author: {} }, data.filename), "creative-lab");
      }, 450);
    }).catch(function (err) {
      if (err.status === 401) showAuthWall();
      setImportBusy(false);
      setImportError(err.message || "导入失败");
      $("imState").textContent = "导入没有完成，改一下链接或稍后再试";
    });
  }

  function maybeAutoImport() {
    if (autoImportDone) return;
    var match = /[?&]import=([^&#]+)/.exec(window.location.search || "");
    if (!match) return;
    autoImportDone = true;
    var slug = "";
    try { slug = decodeURIComponent(match[1]).replace(/\+/g, " ").trim(); } catch (e) { slug = match[1]; }
    if (!slug) return;
    $("imRef").value = slug;
    openImport(slug);
    if (state.needsWorkspace || !state.workspace) {
      setImportError("先回工作台选一个工作区，再从浮岛导入这件作品");
      return;
    }
    submitImport(slug);
  }

  function bindImportControls() {
    $("protoImportBtn").addEventListener("click", function () { openImport(""); });
    $("imClose").addEventListener("click", closeImport);
    $("importModal").addEventListener("click", function (event) {
      if (event.target === $("importModal")) closeImport();
    });
    $("imForm").addEventListener("submit", function (event) {
      event.preventDefault();
      submitImport();
    });
  }

  function bindExportControls() {
    $("exClose").addEventListener("click", closeExport);
    $("exCancel").addEventListener("click", closeExport);
    $("exSubmit").addEventListener("click", submitExport);
    $("exportModal").addEventListener("click", function (event) {
      if (event.target === $("exportModal")) closeExport();
    });
    ["exTitleInput", "exSummary", "exSlug", "exControls", "exTags", "exRemixOf"].forEach(function (id) {
      var node = $(id);
      if (node) node.addEventListener("keydown", function (event) {
        if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); submitExport(); }
      });
    });
  }

  /* ------------------------------------------------------------ 事件绑定与初始化 */
  function bindEvents() {
    var cards = document.querySelectorAll(".play-card");
    for (var i = 0; i < cards.length; i++) {
      (function (card) {
        var open = function () { openStage(card.dataset.play); };
        card.addEventListener("click", open);
        card.addEventListener("keydown", function (event) {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            open();
          }
        });
      })(cards[i]);
    }

    $("playSlotCta").addEventListener("click", function () {
      handoff(
        "灵感实验室的玩法区还有一个空位。帮我在「创作设计」方向新建一个实验：先告诉我你想做什么、怎么玩，再写进工作区的 lab/ 目录（单文件网页原型，零外部依赖），完成后我可以在实验室展台打开它。",
        "creative-lab"
      );
    });

    $("stageBack").addEventListener("click", closeStage);
    $("playerClose").addEventListener("click", closePlayer);

    $("noteForm").addEventListener("submit", function (event) {
      event.preventDefault();
      var input = $("noteInput");
      var text = input.value.trim();
      if (!text) { input.focus(); return; }
      if (state.needsWorkspace || !state.workspace) {
        toast("先回工作台选一个工作区，灵感才有地方入册", "bad");
        return;
      }
      var btn = $("noteSubmit");
      btn.disabled = true;
      keepInspiration({ text: text, source: "note", module: "手记" }).then(function (rec) {
        btn.disabled = false;
        if (rec) {
          input.value = "";
          toast("已入册 ✦ 共 " + state.inspirations.length + " 份灵感");
        }
      });
    });
    $("noteInput").addEventListener("keydown", function (event) {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        $("noteForm").requestSubmit();
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event.key !== "Escape") return;
      if (!$("importModal").hidden && !importBusy) { closeImport(); return; }
      if (!$("exportModal").hidden) { closeExport(); return; }
      if (!$("player").hidden) { closePlayer(); return; }
      if (activeStage) closeStage();
    });

    window.addEventListener("resize", function () {
      if (activeStage === "galaxy" && galaxy) {
        updateGalaxyOffset();
        galaxy.resize();
      }
    });

    bindGalaxyControls();
    bindFishingControls();
    bindWishControls();
    bindImportControls();
    bindExportControls();
  }

  function init() {
    state.project = readLocal(PROJECT_KEY);
    initBackdrop();
    bindEvents();
    loadLab();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
