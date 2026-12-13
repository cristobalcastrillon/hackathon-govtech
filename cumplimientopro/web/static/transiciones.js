/* ── Forseti Motion Engine (transiciones.js) ────────────────────────
   Scroll-reveal progresivo, barra de progreso de scroll, estado
   .nav-scrolled, parallax GPU y contadores animados en formato CO.
   Idempotente: seguro aunque se cargue más de una vez. */
(function () {
  'use strict';

  if (window.ForsetiMotion && window.ForsetiMotion.__init) {
    return;
  }

  var rootEl = document.documentElement;
  rootEl.classList.add('js-motion');

  var reducedQuery = window.matchMedia
    ? window.matchMedia('(prefers-reduced-motion: reduce)')
    : { matches: false };

  function isReducedMotion() {
    return Boolean(reducedQuery && reducedQuery.matches);
  }

  var scrollBar = null;
  var revealObserver = null;
  var countObserver = null;
  var trackedParallax = [];
  var trackedHeaders = [];
  var pendingReveals = new Set();
  var scrollTicking = false;
  var safetyTimer = null;

  function ensureScrollBar() {
    if (scrollBar && scrollBar.isConnected) return scrollBar;
    var existing = document.querySelector('.forseti-scroll-bar');
    if (existing) {
      scrollBar = existing;
      return scrollBar;
    }
    if (!document.body) return null;
    var bar = document.createElement('div');
    bar.className = 'forseti-scroll-bar';
    bar.setAttribute('aria-hidden', 'true');
    document.body.appendChild(bar);
    scrollBar = bar;
    return scrollBar;
  }

  /* ── Contadores animados en formato colombiano (es-CO) ── */
  function parseCountSpec(el) {
    var attr = el.getAttribute('data-count');
    var rawText = (el.textContent || '').trim();
    var prefix = el.getAttribute('data-prefix');
    var suffix = el.getAttribute('data-suffix');
    var decimalsAttr = el.getAttribute('data-decimals');
    var target = NaN;
    var decimals = 0;

    if (attr !== null && attr.trim() !== '') {
      var normalized = attr.trim().replace(/\s+/g, '');
      if (normalized.indexOf(',') !== -1 && normalized.indexOf('.') !== -1) {
        normalized = normalized.replace(/\./g, '').replace(',', '.');
      } else if (normalized.indexOf(',') !== -1) {
        normalized = normalized.replace(',', '.');
      }
      target = Number(normalized);
      var dotIdx = normalized.indexOf('.');
      if (dotIdx !== -1) {
        decimals = normalized.length - dotIdx - 1;
      }
      if (prefix === null || suffix === null) {
        var matchText = rawText.match(/^([^\d\-]*)(-?[\d.,]+)(.*)$/);
        if (matchText) {
          if (prefix === null) prefix = matchText[1];
          if (suffix === null) suffix = matchText[3];
        }
      }
    } else if (rawText) {
      var m = rawText.match(/^([^\d\-]*)(-?[\d.,]+)(.*)$/);
      if (!m) return null;
      if (prefix === null) prefix = m[1];
      if (suffix === null) suffix = m[3];
      var numStr = m[2];
      var lastComma = numStr.lastIndexOf(',');
      var lastDot = numStr.lastIndexOf('.');
      if (lastComma > lastDot) {
        decimals = numStr.length - lastComma - 1;
        numStr = numStr.replace(/\./g, '').replace(',', '.');
      } else if (lastDot !== -1) {
        var afterDot = numStr.length - lastDot - 1;
        var dotCount = (numStr.match(/\./g) || []).length;
        if (dotCount === 1 && afterDot > 0 && afterDot <= 2) {
          decimals = afterDot;
        } else {
          numStr = numStr.replace(/\./g, '');
        }
      }
      target = Number(numStr);
    }

    if (!isFinite(target)) return null;
    if (decimalsAttr !== null && decimalsAttr !== '') {
      var parsedDec = parseInt(decimalsAttr, 10);
      if (isFinite(parsedDec) && parsedDec >= 0) decimals = parsedDec;
    }

    return {
      target: target,
      decimals: Math.min(decimals, 4),
      prefix: prefix || '',
      suffix: suffix || ''
    };
  }

  function formatNumberCO(value, decimals) {
    try {
      return new Intl.NumberFormat('es-CO', {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals
      }).format(value);
    } catch (_err) {
      return value.toFixed(decimals);
    }
  }

  function animateCounter(el) {
    var spec = parseCountSpec(el);
    if (!spec) return;

    var key = spec.prefix + '|' + spec.target + '|' + spec.decimals + '|' + spec.suffix;
    if (el.getAttribute('data-counted-key') === key) return;
    el.setAttribute('data-counted-key', key);

    if (isReducedMotion()) {
      el.textContent = spec.prefix + formatNumberCO(spec.target, spec.decimals) + spec.suffix;
      return;
    }

    var duration = 880;
    var startTime = null;

    function step(ts) {
      if (startTime === null) startTime = ts;
      var elapsed = ts - startTime;
      var progress = Math.min(elapsed / duration, 1);
      var eased = 1 - Math.pow(1 - progress, 3);
      var current = spec.target * eased;
      if (spec.decimals === 0) {
        current = Math.round(current);
      }
      el.textContent = spec.prefix + formatNumberCO(current, spec.decimals) + spec.suffix;
      if (progress < 1) {
        window.requestAnimationFrame(step);
      } else {
        el.textContent = spec.prefix + formatNumberCO(spec.target, spec.decimals) + spec.suffix;
      }
    }

    window.requestAnimationFrame(step);
  }

  /* ── Revelado de elementos [data-reveal] ── */
  function revealElement(el) {
    if (!el || el.classList.contains('is-visible')) return;
    el.classList.add('is-visible');
    pendingReveals.delete(el);
    if (revealObserver) {
      revealObserver.unobserve(el);
    }
    if (el.hasAttribute('data-count')) {
      animateCounter(el);
    }
    var nestedCounts = el.querySelectorAll('[data-count]');
    for (var i = 0; i < nestedCounts.length; i++) {
      animateCounter(nestedCounts[i]);
    }
  }

  function initObservers() {
    if (typeof window.IntersectionObserver !== 'function') return;

    if (!revealObserver) {
      revealObserver = new window.IntersectionObserver(
        function (entries) {
          for (var i = 0; i < entries.length; i++) {
            if (entries[i].isIntersecting) {
              revealElement(entries[i].target);
            }
          }
        },
        { threshold: 0.08, rootMargin: '0px 0px -40px 0px' }
      );
    }

    if (!countObserver) {
      countObserver = new window.IntersectionObserver(
        function (entries) {
          for (var i = 0; i < entries.length; i++) {
            if (entries[i].isIntersecting) {
              animateCounter(entries[i].target);
              countObserver.unobserve(entries[i].target);
            }
          }
        },
        { threshold: 0.15 }
      );
    }
  }

  function isInOrAboveViewport(el, marginBottom) {
    var rect = el.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) return false;
    var vh = window.innerHeight || document.documentElement.clientHeight || 800;
    return rect.top <= vh - (marginBottom || 0);
  }

  function sweepVisibleOrPassed() {
    if (pendingReveals.size === 0) return;
    pendingReveals.forEach(function (el) {
      if (!el.isConnected) {
        pendingReveals.delete(el);
        return;
      }
      if (isInOrAboveViewport(el, 0)) {
        revealElement(el);
      }
    });
  }

  function scheduleSafetySweep() {
    if (safetyTimer) {
      window.clearTimeout(safetyTimer);
    }
    safetyTimer = window.setTimeout(function () {
      safetyTimer = null;
      sweepVisibleOrPassed();
    }, 1200);
  }

  function applyStagger(root) {
    var containers = [];
    if (root && root.nodeType === 1 && root.hasAttribute('data-stagger')) {
      containers.push(root);
    }
    if (root && typeof root.querySelectorAll === 'function') {
      var found = root.querySelectorAll('[data-stagger]');
      for (var i = 0; i < found.length; i++) {
        containers.push(found[i]);
      }
    }

    for (var c = 0; c < containers.length; c++) {
      var container = containers[c];
      var children = container.children;
      var hasExplicitChildReveal = false;
      for (var k = 0; k < children.length; k++) {
        if (children[k].hasAttribute('data-reveal')) {
          hasExplicitChildReveal = true;
          break;
        }
      }
      var containerSelfReveal = container.hasAttribute('data-reveal');
      var idx = 0;
      for (var j = 0; j < children.length; j++) {
        var child = children[j];
        var tag = child.tagName;
        if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'TEMPLATE' || child.hidden) {
          continue;
        }
        child.style.setProperty('--stagger-i', String(Math.min(idx, 7)));
        if (!hasExplicitChildReveal && !containerSelfReveal) {
          var isModal =
            child.getAttribute('role') === 'dialog' ||
            child.classList.contains('modal') ||
            child.classList.contains('modal-bg');
          if (!isModal) {
            child.setAttribute('data-reveal', 'fade-up');
          }
        }
        idx++;
      }
    }
  }

  function refreshCachedElements() {
    trackedParallax = Array.prototype.slice.call(
      document.querySelectorAll('[data-parallax]')
    );
    trackedHeaders = Array.prototype.slice.call(
      document.querySelectorAll('header, .topbar, .barra, body > nav')
    );
  }

  /* ── Frame de scroll (barra de progreso + .nav-scrolled + parallax GPU) ── */
  function updateOnScroll() {
    scrollTicking = false;

    var scrollY = window.scrollY || window.pageYOffset || 0;
    var docEl = document.documentElement;
    var vh = window.innerHeight || docEl.clientHeight || 800;
    var maxScroll = Math.max(docEl.scrollHeight - vh, 0);
    var progress = maxScroll > 0 ? Math.min(Math.max(scrollY / maxScroll, 0), 1) : 0;

    var bar = ensureScrollBar();
    if (bar) {
      bar.style.setProperty('--scroll-progress', progress.toFixed(4));
      bar.style.transform = 'scaleX(' + progress.toFixed(4) + ')';
    }

    var scrolled = scrollY > 16;
    for (var h = 0; h < trackedHeaders.length; h++) {
      var hdr = trackedHeaders[h];
      if (hdr && hdr.isConnected) {
        hdr.classList.toggle('nav-scrolled', scrolled);
      }
    }

    if (!isReducedMotion() && trackedParallax.length > 0) {
      for (var p = 0; p < trackedParallax.length; p++) {
        var el = trackedParallax[p];
        if (!el || !el.isConnected) continue;
        var host = el.parentElement || el;
        var rect = host.getBoundingClientRect();
        if (rect.bottom < -120 || rect.top > vh + 120) continue;

        var rawSpeed = parseFloat(el.getAttribute('data-parallax'));
        var speed = isFinite(rawSpeed) ? Math.max(-0.5, Math.min(0.5, rawSpeed)) : 0.15;
        var centerDelta = rect.top + rect.height * 0.5 - vh * 0.5;
        var maxOffset = Math.min(44, Math.max(18, rect.height * 0.18));
        var offset = Math.max(-maxOffset, Math.min(maxOffset, centerDelta * speed));
        el.style.transform = 'translate3d(0, ' + offset.toFixed(2) + 'px, 0)';
      }
    } else if (isReducedMotion() && trackedParallax.length > 0) {
      for (var r = 0; r < trackedParallax.length; r++) {
        if (trackedParallax[r] && trackedParallax[r].style.transform) {
          trackedParallax[r].style.transform = '';
        }
      }
    }

    if (pendingReveals.size > 0) {
      sweepVisibleOrPassed();
    }
  }

  function requestScrollTick() {
    if (!scrollTicking) {
      scrollTicking = true;
      window.requestAnimationFrame(updateOnScroll);
    }
  }

  function observe(root) {
    var targetRoot = root || document;
    ensureScrollBar();
    initObservers();
    applyStagger(targetRoot);

    var reveals = [];
    if (targetRoot.nodeType === 1 && targetRoot.hasAttribute('data-reveal')) {
      reveals.push(targetRoot);
    }
    if (typeof targetRoot.querySelectorAll === 'function') {
      var foundReveals = targetRoot.querySelectorAll('[data-reveal]');
      for (var i = 0; i < foundReveals.length; i++) {
        reveals.push(foundReveals[i]);
      }
    }

    var reduced = isReducedMotion();
    var hasIO = Boolean(revealObserver);

    for (var j = 0; j < reveals.length; j++) {
      var el = reveals[j];
      if (el.classList.contains('is-visible')) continue;

      if (reduced || !hasIO) {
        revealElement(el);
        continue;
      }

      if (isInOrAboveViewport(el, 24)) {
        pendingReveals.add(el);
        (function (node) {
          window.requestAnimationFrame(function () {
            revealElement(node);
          });
        })(el);
      } else {
        pendingReveals.add(el);
        revealObserver.observe(el);
      }
    }

    var counters = [];
    if (targetRoot.nodeType === 1 && targetRoot.hasAttribute('data-count')) {
      counters.push(targetRoot);
    }
    if (typeof targetRoot.querySelectorAll === 'function') {
      var foundCounters = targetRoot.querySelectorAll('[data-count]');
      for (var c = 0; c < foundCounters.length; c++) {
        counters.push(foundCounters[c]);
      }
    }

    for (var m = 0; m < counters.length; m++) {
      var counterEl = counters[m];
      if (reduced || !countObserver || isInOrAboveViewport(counterEl, 20)) {
        animateCounter(counterEl);
      } else {
        countObserver.observe(counterEl);
      }
    }

    refreshCachedElements();
    requestScrollTick();
    scheduleSafetySweep();
  }

  function refresh() {
    observe(document);
  }

  function boot() {
    ensureScrollBar();
    observe(document);
    window.addEventListener('scroll', requestScrollTick, { passive: true });
    window.addEventListener('resize', requestScrollTick, { passive: true });
    if (reducedQuery && typeof reducedQuery.addEventListener === 'function') {
      reducedQuery.addEventListener('change', function () {
        if (isReducedMotion()) {
          pendingReveals.forEach(function (el) {
            revealElement(el);
          });
        }
        requestScrollTick();
      });
    }
  }

  window.ForsetiMotion = {
    __init: true,
    observe: observe,
    refresh: refresh
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot, { once: true });
  } else {
    boot();
  }
})();
