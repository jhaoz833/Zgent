/* Z·LAB 银河漫游 —— 参考浮岛 fudao 的微缩银河，为 Zgent 灵感实验室重写的原生 Canvas 模块。
   纯手写 2.5D 投影：星轨长曝光、七颗行星公转自转、拖拽改视角、滚轮缩放、点击行星采灵感。
   对外只暴露 window.ZLabGalaxy.create(canvas, { onSelect })。 */
(function () {
  "use strict";

  var TAU = Math.PI * 2;

  /* 行星档案：星体故事沿用浮岛，灵感领域与灵感种子是 Zgent 的创作设计适配层。 */
  var PLANETS = [
    {
      id: "zhulong", name: "烛龙", en: "EMBER", type: "烬核矮星",
      orbit: 0.22, size: 5, speed: 0.5, phase: 2.1,
      color: "255,154,98", accent: "255,217,160", glow: 1.3,
      desc: "银河里被点亮的第二束光，是星海边缘一枚不肯熄灭的余烬。它跑得最快，像怕错过某个约定。",
      domain: "视觉 · 色彩",
      seed: "只用余烬的橙红色，做一套从深夜烧到天亮的配色。"
    },
    {
      id: "jinshu", name: "金枢", en: "AURUM", type: "鎏金枢纽",
      orbit: 0.33, size: 7.5, speed: 0.34, phase: 4.6,
      color: "245,217,160", accent: "255,243,214", glow: 1.1,
      desc: "银河的金枢。每一圈轨道都是一首未写完的诗，星光是它悬而未落的标点。",
      domain: "排版 · 标识",
      seed: "为你自己的名字设计一枚会转动的星轨徽记。"
    },
    {
      id: "canglan", name: "沧澜", en: "AZURE", type: "蔚蓝行星",
      orbit: 0.45, size: 9.5, speed: 0.24, phase: 0.6,
      color: "142,162,255", accent: "195,205,255", glow: 1.0, moon: true,
      desc: "一颗永不入睡的蓝色星球。它的小月亮是唯一写给夜空的信，每晚按时寄出。",
      domain: "影像 · 动态",
      seed: "拍一支十秒的潮汐：不用水，只用光。"
    },
    {
      id: "ziyao", name: "紫曜", en: "VIOLET", type: "星云凝结体",
      orbit: 0.58, size: 8.5, speed: 0.175, phase: 3.4,
      color: "179,157,255", accent: "217,204,255", glow: 1.15,
      desc: "由紫色星云凝结而成的行星。它的梦比夜更深一层，那里的极光从不落幕。",
      domain: "想象 · 世界观",
      seed: "写一颗星的梦境档案：三条设定，不要解释。"
    },
    {
      id: "peihuan", name: "环佩", en: "ORBITA", type: "光环巨行星",
      orbit: 0.71, size: 11.5, speed: 0.125, phase: 5.3,
      color: "232,217,176", accent: "154,216,207", glow: 1.0, ring: true,
      desc: "戴着一圈星尘戒指，像银河忘了取下的一件佩饰。光穿过环时，会留下温柔的影子。",
      domain: "器物 · 交互",
      seed: "给一件旧物加一圈星尘戒指，让它值得被收藏。"
    },
    {
      id: "wangshu", name: "望舒", en: "LUNA", type: "银月驭者",
      orbit: 0.84, size: 7.5, speed: 0.09, phase: 1.4,
      color: "223,230,255", accent: "245,248,255", glow: 0.85,
      desc: "月之银驭者。它跑得很慢，负责陪每一个晚归的人走完最后一段路。",
      domain: "叙事 · 角色",
      seed: "创造一位替晚归的人引路的角色，只给一句口头禅。"
    },
    {
      id: "xuanming", name: "玄冥", en: "UMBRA", type: "外缘守望者",
      orbit: 0.97, size: 5.5, speed: 0.062, phase: 4.0,
      color: "111,134,217", accent: "160,180,255", glow: 0.5,
      desc: "外缘的守望者，银河尽处最后一批星光。用最慢的轨道，守着尚未被命名的黑暗。",
      domain: "极简 · 留白",
      seed: "用最少的元素做一张最暗的封面，让人一眼看见光在哪。"
    }
  ];

  function mulberry32(seed) {
    var a = seed >>> 0;
    return function () {
      a |= 0; a = (a + 0x6d2b79f5) | 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function clamp(v, lo, hi) {
    return v < lo ? lo : v > hi ? hi : v;
  }

  function create(canvas, options) {
    var opts = options || {};
    var ctx = canvas.getContext("2d");
    var W = 0, H = 0, DPR = 1;
    var yaw = -0.35, tilt = 0.42, zoom = 1;
    var offsetX = 0, offsetY = 0;
    var speed = 1;
    var simTime = 0, last = 0, raf = 0, running = false;
    var stars = [], dust = [];
    var selected = -1, hovered = -1;
    var dragging = false, moved = 0, lastX = 0, lastY = 0;
    var screen = [];

    function buildScene() {
      var rnd = mulberry32(20261215);
      var count = Math.round(clamp((W * H) / 7200, 140, 460));
      stars = [];
      for (var i = 0; i < count; i++) {
        var tone = rnd();
        stars.push({
          x: rnd() * W,
          y: rnd() * H,
          r: 0.35 + rnd() * 1.25,
          a: 0.22 + rnd() * 0.62,
          p: rnd() * TAU,
          tw: 0.5 + rnd() * 1.6,
          c: tone > 0.82 ? "245,217,160" : tone > 0.58 ? "179,157,255" : "226,232,255"
        });
      }
      dust = [];
      var tones = ["226,232,255", "142,162,255", "179,157,255", "245,217,160"];
      for (var j = 0; j < 140; j++) {
        var arm = j % 2 === 0 ? 0 : Math.PI;
        var baseR = 0.06 + rnd() * 0.5;
        dust.push({
          r: baseR,
          a0: arm + baseR * 3.6 + rnd() * 0.6,
          y: (rnd() - 0.5) * 0.05 * (1 - baseR),
          sp: 0.16 / (0.25 + baseR),
          size: 0.55 + rnd() * 1.15,
          c: tones[(rnd() * tones.length) | 0]
        });
      }
    }

    function resize() {
      var rect = canvas.getBoundingClientRect();
      W = Math.max(1, Math.round(rect.width));
      H = Math.max(1, Math.round(rect.height));
      DPR = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(W * DPR);
      canvas.height = Math.round(H * DPR);
      ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
      buildScene();
    }

    function draw() {
      var cx = W / 2 + offsetX;
      var cy = H / 2 + offsetY;
      var base = Math.min(W, H);
      var R = base * 0.42 * zoom;
      var cyw = Math.cos(yaw), syw = Math.sin(yaw);
      var ct = Math.cos(tilt), st = Math.sin(tilt);

      function project(x, y, z) {
        var x1 = x * cyw - z * syw;
        var z1 = x * syw + z * cyw;
        var y2 = y * ct - z1 * st;
        var z2 = y * st + z1 * ct;
        var k = 1.55 / (1.55 + z2 * 0.72);
        return { x: cx + x1 * R * k, y: cy + y2 * R * k, k: k, z: z2 };
      }

      ctx.clearRect(0, 0, W, H);

      /* 远景星空 */
      for (var i = 0; i < stars.length; i++) {
        var s = stars[i];
        var tw = 0.62 + 0.38 * Math.sin(simTime * s.tw + s.p);
        ctx.fillStyle = "rgba(" + s.c + "," + (s.a * tw).toFixed(3) + ")";
        ctx.beginPath();
        ctx.arc(s.x, s.y, s.r, 0, TAU);
        ctx.fill();
      }

      /* 星云底色 */
      var neb = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 1.4);
      neb.addColorStop(0, "rgba(118,132,255,0.16)");
      neb.addColorStop(0.42, "rgba(120,86,208,0.075)");
      neb.addColorStop(1, "rgba(4,5,13,0)");
      ctx.fillStyle = neb;
      ctx.beginPath();
      ctx.arc(cx, cy, R * 1.4, 0, TAU);
      ctx.fill();

      /* 银心 */
      var pulse = 0.86 + Math.sin(simTime * 1.25) * 0.14;
      var coreR = R * 0.36 * pulse;
      var core = ctx.createRadialGradient(cx, cy, 0, cx, cy, coreR);
      core.addColorStop(0, "rgba(255,246,220,0.95)");
      core.addColorStop(0.1, "rgba(255,214,150,0.62)");
      core.addColorStop(0.34, "rgba(179,157,255,0.22)");
      core.addColorStop(1, "rgba(142,162,255,0)");
      ctx.fillStyle = core;
      ctx.beginPath();
      ctx.arc(cx, cy, coreR, 0, TAU);
      ctx.fill();

      /* 旋臂星尘：带一小段星轨长曝光 */
      for (var d = 0; d < dust.length; d++) {
        var p = dust[d];
        for (var t = 3; t >= 0; t--) {
          var a = p.a0 + simTime * p.sp - t * 0.03;
          var pr = project(Math.cos(a) * p.r, p.y, Math.sin(a) * p.r);
          var alpha = (t === 0 ? 0.62 : 0.13 * (4 - t)) * clamp(pr.k * 0.85, 0.25, 1.2);
          ctx.fillStyle = "rgba(" + p.c + "," + alpha.toFixed(3) + ")";
          ctx.beginPath();
          ctx.arc(pr.x, pr.y, p.size * (t === 0 ? 1 : 0.72) * clamp(pr.k, 0.6, 1.4), 0, TAU);
          ctx.fill();
        }
      }

      /* 轨道环 */
      for (var o = 0; o < PLANETS.length; o++) {
        var ring = PLANETS[o];
        ctx.beginPath();
        for (var seg = 0; seg <= 96; seg++) {
          var ang = (seg / 96) * TAU;
          var rp = project(Math.cos(ang) * ring.orbit, 0, Math.sin(ang) * ring.orbit);
          if (seg === 0) ctx.moveTo(rp.x, rp.y); else ctx.lineTo(rp.x, rp.y);
        }
        ctx.strokeStyle = o === selected ? "rgba(245,217,160,0.28)" : "rgba(208,218,255,0.075)";
        ctx.lineWidth = o === selected ? 1.2 : 1;
        ctx.stroke();
      }

      /* 行星：按深度由远到近绘制 */
      var items = [];
      for (var n = 0; n < PLANETS.length; n++) {
        var pl = PLANETS[n];
        var pa = pl.phase + simTime * pl.speed * 0.55;
        var pp = project(Math.cos(pa) * pl.orbit, 0, Math.sin(pa) * pl.orbit);
        var pr2 = Math.max(3, pl.size * 1.5 * pp.k * (R / 250));
        items.push({ i: n, pl: pl, a: pa, p: pp, r: pr2 });
      }
      items.sort(function (m, q) { return q.p.z - m.p.z; });

      /* 星轨拖影 */
      for (var it = 0; it < items.length; it++) {
        var item = items[it];
        for (var k = 12; k >= 1; k--) {
          var ta = item.a - k * 0.04;
          var tp = project(Math.cos(ta) * item.pl.orbit, 0, Math.sin(ta) * item.pl.orbit);
          var fade = (1 - k / 13);
          ctx.fillStyle = "rgba(" + item.pl.color + "," + (0.2 * fade).toFixed(3) + ")";
          ctx.beginPath();
          ctx.arc(tp.x, tp.y, Math.max(0.6, item.r * 0.2 * fade + 0.4), 0, TAU);
          ctx.fill();
        }
      }

      screen = [];
      for (var x = 0; x < items.length; x++) {
        var obj = items[x];
        var pln = obj.pl, px = obj.p.x, py = obj.p.y, r = obj.r;

        /* 外发光 */
        var glowR = r * 3.6 * (pln.glow || 1);
        var glow = ctx.createRadialGradient(px, py, r * 0.4, px, py, glowR);
        glow.addColorStop(0, "rgba(" + pln.color + "," + (0.28 * (pln.glow || 1)).toFixed(3) + ")");
        glow.addColorStop(1, "rgba(" + pln.color + ",0)");
        ctx.fillStyle = glow;
        ctx.beginPath();
        ctx.arc(px, py, glowR, 0, TAU);
        ctx.fill();

        /* 光环（环佩） */
        if (pln.ring) {
          ctx.save();
          ctx.translate(px, py);
          ctx.rotate(-0.32 + yaw * 0.18);
          ctx.strokeStyle = "rgba(" + pln.accent + ",0.5)";
          ctx.lineWidth = Math.max(1, r * 0.16);
          ctx.beginPath();
          ctx.ellipse(0, 0, r * 2.05, r * 0.6, 0, 0, TAU);
          ctx.stroke();
          ctx.strokeStyle = "rgba(" + pln.color + ",0.22)";
          ctx.lineWidth = Math.max(0.8, r * 0.08);
          ctx.beginPath();
          ctx.ellipse(0, 0, r * 2.5, r * 0.74, 0, 0, TAU);
          ctx.stroke();
          ctx.restore();
        }

        /* 球体 */
        var sphere = ctx.createRadialGradient(px - r * 0.34, py - r * 0.38, r * 0.08, px, py, r * 1.12);
        sphere.addColorStop(0, "rgb(" + pln.accent + ")");
        sphere.addColorStop(0.48, "rgb(" + pln.color + ")");
        sphere.addColorStop(1, "rgba(" + shade(pln.color, 0.32) + ",0.96)");
        ctx.fillStyle = sphere;
        ctx.beginPath();
        ctx.arc(px, py, r, 0, TAU);
        ctx.fill();

        /* 小月亮（沧澜） */
        if (pln.moon) {
          var ma = simTime * 1.35 + x;
          var mx = px + Math.cos(ma) * r * 2.5;
          var my = py + Math.sin(ma) * r * 0.95 - r * 0.15;
          ctx.fillStyle = "rgba(236,240,255,0.92)";
          ctx.beginPath();
          ctx.arc(mx, my, Math.max(1.2, r * 0.16), 0, TAU);
          ctx.fill();
        }

        /* 选中 / 悬停态 */
        if (obj.i === selected || obj.i === hovered) {
          var isSel = obj.i === selected;
          if (isSel) {
            ctx.save();
            ctx.strokeStyle = "rgba(245,217,160,0.82)";
            ctx.lineWidth = 1;
            ctx.setLineDash([3, 4]);
            ctx.beginPath();
            ctx.arc(px, py, r + 7, 0, TAU);
            ctx.stroke();
            ctx.restore();
          }
          ctx.font = "600 12.5px 'Inter','PingFang SC','Microsoft YaHei',sans-serif";
          ctx.textAlign = "center";
          ctx.textBaseline = "alphabetic";
          ctx.fillStyle = isSel ? "#f5d9a0" : "#e9ecff";
          ctx.fillText(pln.name, px, py - r - 12);
        }

        screen.push({ i: obj.i, x: px, y: py, r: Math.max(r + 8, 14) });
      }
    }

    function shade(rgb, factor) {
      var parts = rgb.split(",");
      var out = [];
      for (var i = 0; i < 3; i++) {
        out.push(Math.round(clamp(parseFloat(parts[i]) * factor, 0, 255)));
      }
      return out.join(",");
    }

    function pick(x, y) {
      for (var i = screen.length - 1; i >= 0; i--) {
        var s = screen[i];
        var dx = x - s.x, dy = y - s.y;
        if (dx * dx + dy * dy <= s.r * s.r) return s.i;
      }
      return -1;
    }

    function localPoint(event) {
      var rect = canvas.getBoundingClientRect();
      return { x: event.clientX - rect.left, y: event.clientY - rect.top };
    }

    function select(index) {
      selected = index;
      if (opts.onSelect) opts.onSelect(index >= 0 ? PLANETS[index] : null, index);
    }

    function onPointerDown(event) {
      if (event.button !== undefined && event.button !== 0) return;
      dragging = true;
      moved = 0;
      lastX = event.clientX;
      lastY = event.clientY;
      try { canvas.setPointerCapture(event.pointerId); } catch (e) { /* ignore */ }
      canvas.style.cursor = "grabbing";
    }

    function onPointerMove(event) {
      if (dragging) {
        var dx = event.clientX - lastX;
        var dy = event.clientY - lastY;
        lastX = event.clientX;
        lastY = event.clientY;
        moved += Math.abs(dx) + Math.abs(dy);
        yaw -= dx * 0.0052;
        tilt = clamp(tilt - dy * 0.004, -0.12, 1.12);
        return;
      }
      var pt = localPoint(event);
      var hit = pick(pt.x, pt.y);
      if (hit !== hovered) hovered = hit;
      canvas.style.cursor = hit >= 0 ? "pointer" : "grab";
    }

    function onPointerUp(event) {
      if (!dragging) return;
      dragging = false;
      canvas.style.cursor = "grab";
      if (moved < 7) {
        var pt = localPoint(event);
        var hit = pick(pt.x, pt.y);
        select(hit);
        if (hit < 0) canvas.style.cursor = "grab";
      }
    }

    function onWheel(event) {
      event.preventDefault();
      var factor = Math.exp(-event.deltaY * 0.0011);
      zoom = clamp(zoom * factor, 0.62, 2.15);
    }

    function onLeave() {
      if (!dragging) {
        hovered = -1;
        canvas.style.cursor = "grab";
      }
    }

    function frame(now) {
      if (!running) return;
      var dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
      last = now;
      if (!dragging) yaw += dt * 0.022 * speed;
      simTime += dt * speed;
      draw();
      raf = requestAnimationFrame(frame);
    }

    function start() {
      if (running) return;
      running = true;
      last = performance.now();
      resize();
      raf = requestAnimationFrame(frame);
    }

    function stop() {
      running = false;
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
    }

    function resetView() {
      yaw = -0.35;
      tilt = 0.42;
      zoom = 1;
    }

    canvas.style.cursor = "grab";
    canvas.style.touchAction = "none";
    canvas.addEventListener("pointerdown", onPointerDown);
    canvas.addEventListener("pointermove", onPointerMove);
    canvas.addEventListener("pointerup", onPointerUp);
    canvas.addEventListener("pointercancel", onPointerUp);
    canvas.addEventListener("pointerleave", onLeave);
    canvas.addEventListener("wheel", onWheel, { passive: false });

    return {
      planets: PLANETS,
      start: start,
      stop: stop,
      resize: function () { resize(); if (!running) draw(); },
      resetView: resetView,
      setSpeed: function (mult) { speed = mult; },
      setViewOffset: function (x, y) { offsetX = x || 0; offsetY = y || 0; },
      select: select,
      getSelected: function () { return selected; }
    };
  }

  window.ZLabGalaxy = { create: create, planets: PLANETS };
})();
