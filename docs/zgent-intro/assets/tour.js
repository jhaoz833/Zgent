/* Zgent 介绍页：产品导览交互（页签、选项、开关）。无外部依赖。 */
(function () {
  function ready(fn) {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fn);
    else fn();
  }

  ready(function () {
    // 1) 导览页签
    var tabLists = document.querySelectorAll('[data-tabs]');
    Array.prototype.forEach.call(tabLists, function (list) {
      var scope = list.closest('[data-tour]') || document;
      var tabs = list.querySelectorAll('[role="tab"]');
      var panels = scope.querySelectorAll('[role="tabpanel"]');

      function activate(id) {
        Array.prototype.forEach.call(tabs, function (t) {
          var on = t.getAttribute('data-tab') === id;
          t.setAttribute('aria-selected', on ? 'true' : 'false');
          t.tabIndex = on ? 0 : -1;
        });
        Array.prototype.forEach.call(panels, function (p) {
          p.hidden = p.getAttribute('data-panel') !== id;
        });
      }

      Array.prototype.forEach.call(tabs, function (t) {
        t.addEventListener('click', function () { activate(t.getAttribute('data-tab')); });
        t.addEventListener('keydown', function (ev) {
          var idx = Array.prototype.indexOf.call(tabs, t);
          var next = null;
          if (ev.key === 'ArrowRight') next = tabs[(idx + 1) % tabs.length];
          if (ev.key === 'ArrowLeft') next = tabs[(idx - 1 + tabs.length) % tabs.length];
          if (next) { ev.preventDefault(); next.focus(); activate(next.getAttribute('data-tab')); }
        });
      });

      var current = list.querySelector('[aria-selected="true"]');
      activate(current ? current.getAttribute('data-tab') : tabs[0].getAttribute('data-tab'));
    });

    // 2) 可点选的解释项（意图澄清）
    var optionGroups = document.querySelectorAll('[data-options]');
    Array.prototype.forEach.call(optionGroups, function (group) {
      var buttons = group.querySelectorAll('button');
      Array.prototype.forEach.call(buttons, function (b) {
        b.addEventListener('click', function () {
          Array.prototype.forEach.call(buttons, function (o) { o.classList.remove('is-on'); });
          b.classList.add('is-on');
          var note = group.parentNode.querySelector('[data-options-note]');
          if (note) note.textContent = b.getAttribute('data-note') || '';
        });
      });
    });

    // 3) 分段控件（模式 / 权限 / 推理档位）
    var segments = document.querySelectorAll('[data-segment]');
    Array.prototype.forEach.call(segments, function (seg) {
      var buttons = seg.querySelectorAll('button');
      var hint = seg.parentNode.querySelector('[data-segment-hint]');
      Array.prototype.forEach.call(buttons, function (b) {
        b.addEventListener('click', function () {
          Array.prototype.forEach.call(buttons, function (o) { o.classList.remove('is-on'); });
          b.classList.add('is-on');
          if (hint) hint.textContent = b.getAttribute('data-hint') || '';
        });
      });
    });

    // 4) 开关（独立验收）
    var switches = document.querySelectorAll('[data-switch]');
    Array.prototype.forEach.call(switches, function (sw) {
      sw.addEventListener('click', function () {
        var on = sw.getAttribute('aria-checked') !== 'true';
        sw.setAttribute('aria-checked', on ? 'true' : 'false');
        var note = sw.parentNode.querySelector('[data-switch-note]');
        if (note) note.textContent = on ? sw.getAttribute('data-on') : sw.getAttribute('data-off');
      });
    });

    // 5) 卡片聚光（跟随指针的柔光）
    var cards = document.querySelectorAll('.spot');
    Array.prototype.forEach.call(cards, function (card) {
      card.addEventListener('pointermove', function (ev) {
        var rect = card.getBoundingClientRect();
        card.style.setProperty('--mx', (ev.clientX - rect.left) + 'px');
        card.style.setProperty('--my', (ev.clientY - rect.top) + 'px');
      });
    });

    // 6) 顶栏语言切换：按当前语言高亮
    var lang = document.documentElement.getAttribute('lang') || 'zh-CN';
    var links = document.querySelectorAll('[data-lang-link]');
    Array.prototype.forEach.call(links, function (a) {
      var isCurrent = (lang.indexOf('en') === 0 && a.getAttribute('data-lang-link') === 'en') ||
                      (lang.indexOf('zh') === 0 && a.getAttribute('data-lang-link') === 'zh');
      if (isCurrent) a.setAttribute('aria-current', 'page');
    });

    // 7) 滚动揭示（逐行升起 / 渐显上移），动效关闭时全部直接显示
    var root = document.documentElement;
    var targets = document.querySelectorAll('[data-rv], [data-lines]');
    var motionOn = function () { return !root.classList.contains('motion-off'); };
    var showAll = function () {
      Array.prototype.forEach.call(targets, function (el) { el.classList.add('is-in'); });
    };

    if (!motionOn() || !('IntersectionObserver' in window)) {
      showAll();
    } else {
      var io = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          entry.target.classList.add('is-in');
          io.unobserve(entry.target);
        });
      }, { rootMargin: '0px 0px -10% 0px', threshold: 0 });
      Array.prototype.forEach.call(targets, function (el) { io.observe(el); });
    }

    document.addEventListener('zgent:motion', function (ev) {
      if (!ev.detail || !ev.detail.on) showAll();
    });

    // 8) 顶栏阅读进度
    var bar = document.querySelector('[data-progress]');
    if (bar) {
      var pending = false;
      var update = function () {
        var doc = document.documentElement;
        var max = doc.scrollHeight - doc.clientHeight;
        var p = max > 0 ? doc.scrollTop / max : 0;
        bar.style.setProperty('--p', p.toFixed(4));
        pending = false;
      };
      window.addEventListener('scroll', function () {
        if (pending) return;
        pending = true;
        window.requestAnimationFrame(update);
      }, { passive: true });
      update();
    }
  });
})();
