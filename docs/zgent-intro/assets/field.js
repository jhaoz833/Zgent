/* Zgent 介绍页：量化线场（Quantized Line Field）背景与卡片线稿。
   纯 Canvas 2D + Path2D，无外部依赖。尊重 prefers-reduced-motion。 */
(function () {
  var reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var motionOn = !reduce;

  var LEVELS = [
    { w: 0.7, a: 0.06 },
    { w: 1.2, a: 0.14 },
    { w: 2.1, a: 0.26 },
    { w: 3.6, a: 0.5 }
  ];

  var fields = [];
  var pointer = { x: -9999, y: -9999, sx: -9999, sy: -9999 };
  var t0 = performance.now();
  var raf = null;

  function bolt(ctx, cx, cy, s) {
    // Zgent 闪电标的简化轮廓
    var pts = [
      [0.18, -0.5], [-0.28, 0.06], [-0.02, 0.06],
      [-0.18, 0.5], [0.3, -0.1], [0.04, -0.1]
    ];
    ctx.beginPath();
    for (var i = 0; i < pts.length; i++) {
      var x = cx + pts[i][0] * s;
      var y = cy + pts[i][1] * s;
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }
    ctx.closePath();
  }

  function Field(canvas, opts) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.opts = opts;
    this.mask = null;
    this.resize();
  }

  Field.prototype.resize = function () {
    var rect = this.canvas.getBoundingClientRect();
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.W = Math.max(1, Math.round(rect.width));
    this.H = Math.max(1, Math.round(rect.height));
    this.canvas.width = Math.round(this.W * dpr);
    this.canvas.height = Math.round(this.H * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.gap = this.opts.gap || 10;
    this.seg = this.opts.seg || 26;
    this.buildMask();
    this.draw(0);
  };

  Field.prototype.buildMask = function () {
    var off = document.createElement('canvas');
    off.width = this.W;
    off.height = this.H;
    var o = off.getContext('2d');
    o.fillStyle = '#000';
    o.fillRect(0, 0, this.W, this.H);
    o.fillStyle = '#fff';
    var s = Math.min(this.W, this.H) * (this.opts.markScale || 0.62);
    bolt(o, this.W * (this.opts.markX || 0.5), this.H * (this.opts.markY || 0.5), s);
    var data = o.getImageData(0, 0, this.W, this.H).data;
    var cols = Math.ceil(this.W / this.gap);
    var rows = Math.ceil(this.H / this.seg);
    var grid = new Float32Array(cols * rows);
    for (var c = 0; c < cols; c++) {
      for (var r = 0; r < rows; r++) {
        var x0 = c * this.gap;
        var y0 = r * this.seg;
        var hit = 0;
        var samples = 0;
        for (var sy = 0; sy < this.seg; sy += 4) {
          for (var sx = 0; sx < this.gap; sx += 3) {
            var px = x0 + sx;
            var py = y0 + sy;
            if (px >= this.W || py >= this.H) continue;
            samples++;
            if (data[(py * this.W + px) * 4] > 120) hit++;
          }
        }
        grid[c * rows + r] = samples ? hit / samples : 0;
      }
    }
    this.grid = grid;
    this.cols = cols;
    this.rows = rows;
  };

  Field.prototype.level = function (v) {
    if (v < 0.1) return 0;
    if (v < 0.32) return 1;
    if (v < 0.62) return 2;
    return 3;
  };

  Field.prototype.draw = function (time) {
    var ctx = this.ctx;
    ctx.clearRect(0, 0, this.W, this.H);
    var scan = ((time * 0.00006) % 1.4) - 0.2;
    var scanX = scan * this.W;
    var px = pointer.sx;
    var py = pointer.sy;

    for (var c = 0; c < this.cols; c++) {
      var x = c * this.gap + this.gap / 2;
      var dxScan = Math.abs(x - scanX) / (this.W * 0.16);
      var scanBoost = dxScan < 1 ? (1 - dxScan) * 0.42 : 0;
      for (var r = 0; r < this.rows; r++) {
        var y = r * this.seg + this.seg / 2;
        var v = this.grid[c * this.rows + r] * 0.92;
        v += 0.06 + 0.03 * Math.sin(c * 0.19 + r * 0.31 + time * 0.0006);
        v += scanBoost;
        var dx = x - px;
        var dy = y - py;
        var d = Math.sqrt(dx * dx + dy * dy);
        if (d < 220) v += (1 - d / 220) * 0.55;
        var lv = this.level(v);
        var L = LEVELS[lv];
        ctx.fillStyle = 'rgba(214, 224, 255, ' + L.a + ')';
        ctx.fillRect(x - L.w / 2, r * this.seg + 1, L.w, this.seg - 2);
      }
    }
  };

  function tick(now) {
    pointer.sx += (pointer.x - pointer.sx) * 0.12;
    pointer.sy += (pointer.y - pointer.sy) * 0.12;
    for (var i = 0; i < fields.length; i++) fields[i].draw(now - t0);
    raf = requestAnimationFrame(tick);
  }

  function start() {
    if (raf) cancelAnimationFrame(raf);
    raf = null;
    if (motionOn) raf = requestAnimationFrame(tick);
    else for (var i = 0; i < fields.length; i++) fields[i].draw(0);
  }

  function init() {
    var nodes = document.querySelectorAll('[data-field]');
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      fields.push(new Field(el, {
        gap: parseFloat(el.getAttribute('data-gap') || '10'),
        seg: parseFloat(el.getAttribute('data-seg') || '26'),
        markScale: parseFloat(el.getAttribute('data-mark-scale') || '0.62'),
        markX: parseFloat(el.getAttribute('data-mark-x') || '0.5'),
        markY: parseFloat(el.getAttribute('data-mark-y') || '0.5')
      }));
    }
    window.addEventListener('resize', function () {
      for (var j = 0; j < fields.length; j++) fields[j].resize();
    });
    window.addEventListener('pointermove', function (ev) {
      for (var k = 0; k < fields.length; k++) {
        var rect = fields[k].canvas.getBoundingClientRect();
        if (ev.clientY >= rect.top && ev.clientY <= rect.bottom) {
          pointer.x = ev.clientX - rect.left;
          pointer.y = ev.clientY - rect.top;
          return;
        }
      }
      pointer.x = -9999;
      pointer.y = -9999;
    });

    var toggle = document.getElementById('motionToggle');
    var stateEl = toggle ? toggle.querySelector('.toggle-state') : null;

    function applyMotion() {
      document.documentElement.classList.toggle('motion-off', !motionOn);
      if (toggle) toggle.setAttribute('aria-pressed', motionOn ? 'true' : 'false');
      if (stateEl) {
        stateEl.textContent = motionOn
          ? (toggle.getAttribute('data-on') || 'On')
          : (toggle.getAttribute('data-off') || 'Off');
      }
      try {
        document.dispatchEvent(new CustomEvent('zgent:motion', { detail: { on: motionOn } }));
      } catch (e) { /* 老浏览器忽略 */ }
    }

    if (toggle) {
      toggle.addEventListener('click', function () {
        motionOn = !motionOn;
        applyMotion();
        start();
      });
    }
    applyMotion();
    start();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
