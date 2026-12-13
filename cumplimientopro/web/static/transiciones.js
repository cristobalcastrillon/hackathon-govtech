/* ── Forseti Motion Engine v2 (transiciones.js) ─────────────────────
   Scroll-reveal progresivo, barra de progreso nativa con fallback JS,
   estado .nav-scrolled, parallax GPU, contadores en formato CO,
   spotlight reactivo ([data-spotlight]), deslizador de navegación
   (.nav-glider) y paleta de comandos rápida (<dialog class="forseti-cmd">).
   Idempotente, 0 dependencias externas, 100% DOM seguro. */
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

  var hoverQuery = window.matchMedia
    ? window.matchMedia('(hover: hover)')
    : { matches: false };

  function isReducedMotion() {
    return Boolean(reducedQuery && reducedQuery.matches);
  }

  function supportsHoverPointer() {
    return Boolean(hoverQuery && hoverQuery.matches);
  }

  var supportsScrollTimeline = Boolean(
    window.CSS &&
      typeof window.CSS.supports === 'function' &&
      window.CSS.supports('animation-timeline: scroll()')
  );

  var supportsViewTimeline = Boolean(
    window.CSS &&
      typeof window.CSS.supports === 'function' &&
      window.CSS.supports('animation-timeline: view()')
  );

  var scrollBar = null;
  var revealObserver = null;
  var countObserver = null;
  var trackedParallax = [];
  var trackedHeaders = [];
  var trackedGliders = [];
  var pendingReveals = new Set();
  var scrollTicking = false;
  var safetyTimer = null;

  /* ── Barra de progreso de scroll ── */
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

  /* ── Revelado de elementos [data-reveal] y fallback [data-curtain] ── */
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

  /* ── Spotlight reactivo al cursor ([data-spotlight]) ── */
  var spotlightBound = false;
  var spotlightRaf = 0;
  var pendingSpotlight = null;

  function applySpotlightFrame() {
    spotlightRaf = 0;
    if (!pendingSpotlight || isReducedMotion()) {
      pendingSpotlight = null;
      return;
    }
    var card = pendingSpotlight.target;
    var clientX = pendingSpotlight.x;
    var clientY = pendingSpotlight.y;
    pendingSpotlight = null;

    if (!card || !card.isConnected) return;
    var rect = card.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    var mx = clientX - rect.left;
    var my = clientY - rect.top;
    card.style.setProperty('--mx', mx.toFixed(1) + 'px');
    card.style.setProperty('--my', my.toFixed(1) + 'px');
  }

  function handleSpotlightPointerMove(e) {
    if (isReducedMotion() || !supportsHoverPointer()) return;
    var target = e.target;
    if (!target || typeof target.closest !== 'function') return;
    var card = target.closest('[data-spotlight]');
    if (!card) return;

    pendingSpotlight = {
      target: card,
      x: e.clientX,
      y: e.clientY
    };

    if (!spotlightRaf) {
      spotlightRaf = window.requestAnimationFrame(applySpotlightFrame);
    }
  }

  function initSpotlight() {
    if (spotlightBound || !supportsHoverPointer()) return;
    spotlightBound = true;
    document.addEventListener('pointermove', handleSpotlightPointerMove, { passive: true });
  }

  /* ── Indicador deslizante en la navegación (.nav-glider) ── */
  function findActiveNavLink(nav) {
    return nav.querySelector('a.activo, a[aria-current="page"]');
  }

  function moveNavGlider(nav, glider, link) {
    if (!glider) return;
    if (!link || !link.isConnected || link.offsetWidth === 0) {
      glider.classList.remove('is-visible');
      return;
    }
    var inset = Math.min(10, Math.floor(link.offsetWidth * 0.16));
    var x = link.offsetLeft + inset;
    var w = Math.max(12, link.offsetWidth - inset * 2);
    glider.style.setProperty('--glider-x', x.toFixed(1) + 'px');
    glider.style.setProperty('--glider-w', w.toFixed(1) + 'px');
    glider.classList.add('is-visible');
  }

  function bindNavGlider(nav) {
    if (!nav || nav.getAttribute('data-glider-bound') === '1') return;
    var glider = nav.querySelector('.nav-glider');
    if (!glider) {
      glider = document.createElement('span');
      glider.className = 'nav-glider';
      glider.setAttribute('aria-hidden', 'true');
      nav.appendChild(glider);
    }
    nav.setAttribute('data-glider-bound', '1');

    var entry = { nav: nav, glider: glider };
    trackedGliders.push(entry);

    function resetToActive() {
      moveNavGlider(nav, glider, findActiveNavLink(nav));
    }

    resetToActive();
    window.requestAnimationFrame(function () {
      glider.classList.add('is-ready');
    });

    nav.addEventListener('pointerover', function (e) {
      var link = e.target && typeof e.target.closest === 'function' ? e.target.closest('a') : null;
      if (link && nav.contains(link)) {
        moveNavGlider(nav, glider, link);
      }
    });

    nav.addEventListener('pointerleave', resetToActive);

    nav.addEventListener('focusin', function (e) {
      var link = e.target && typeof e.target.closest === 'function' ? e.target.closest('a') : null;
      if (link && nav.contains(link)) {
        moveNavGlider(nav, glider, link);
      }
    });

    nav.addEventListener('focusout', function (e) {
      if (!e.relatedTarget || !nav.contains(e.relatedTarget)) {
        resetToActive();
      }
    });
  }

  function initNavGliders(root) {
    var scope = root && typeof root.querySelectorAll === 'function' ? root : document;
    var navs = scope.querySelectorAll('.topbar .nav');
    for (var i = 0; i < navs.length; i++) {
      bindNavGlider(navs[i]);
    }
  }

  function updateAllNavGliders() {
    for (var i = 0; i < trackedGliders.length; i++) {
      var item = trackedGliders[i];
      if (!item.nav.isConnected) continue;
      moveNavGlider(item.nav, item.glider, findActiveNavLink(item.nav));
    }
  }

  /* ── Paleta de comandos rápida (Ctrl+K / Cmd+K) con <dialog> nativo ── */
  var CMD_ROUTES = [
    {
      href: '/',
      title: 'Inicio',
      desc: 'Resumen de emergencia sísmica, cifras y módulos',
      group: 'General',
      keywords: 'landing portada emergencia inicio home sismo'
    },
    {
      href: '/estado',
      title: 'Estado del Estado',
      desc: 'Tablero nacional de priorización difusa y avances',
      group: 'Operación',
      keywords: 'estado tablero priorizacion difusa kpi'
    },
    {
      href: '/cupos',
      title: 'Cupos y Presupuesto',
      desc: 'Techos sectoriales, alertas de déficit y rubros',
      group: 'Operación',
      keywords: 'cupos presupuesto techos rubros caps dinero'
    },
    {
      href: '/libro',
      title: 'Libro de Actividad',
      desc: 'Trazabilidad inmutable y cadena de eventos',
      group: 'Operación',
      keywords: 'libro actividad auditoria eventos trazabilidad hash'
    },
    {
      href: '/macheo',
      title: 'Match de Proveedores',
      desc: 'Emparejamiento, puntaje y evaluación de empresas',
      group: 'Operación',
      keywords: 'match macheo proveedores empresas evaluacion'
    },
    {
      href: '/ejecucion',
      title: 'Contratos y Ejecución',
      desc: 'Cronograma Gantt, facturas DIAN y alertas de sobrecosto',
      group: 'Operación',
      keywords: 'ejecucion contratos gantt facturas dian sobrecosto pagos'
    },
    {
      href: '/postulacion',
      title: 'Postulación de Proveedores',
      desc: 'Registro de empresa, experiencia y documentos soporte',
      group: 'Proveedores',
      keywords: 'postulacion registro proveedor empresa formulario'
    },
    {
      href: '/proveedores',
      title: 'Módulo Proveedores',
      desc: 'Espacio de empresas postulantes y proyectos con match',
      group: 'Módulos',
      keywords: 'modulo proveedores empresas contratistas'
    },
    {
      href: '/gobierno',
      title: 'Módulo Gobierno Territorial',
      desc: 'Gestión de entidades territoriales, necesidades y contratos',
      group: 'Módulos',
      keywords: 'modulo gobierno territorial alcaldia gobernacion entidades'
    },
    {
      href: '/nacion',
      title: 'Módulo Nación',
      desc: 'Supervisión nacional, cupos presupuestales y auditoría',
      group: 'Módulos',
      keywords: 'modulo nacion ministerio supervision auditoria'
    }
  ];

  var cmdDialog = null;
  var cmdShell = null;
  var cmdInput = null;
  var cmdList = null;
  var cmdCountEl = null;
  var cmdFiltered = [];
  var cmdActiveIndex = 0;
  var cmdBound = false;

  function normalizeText(value) {
    var str = String(value || '').toLowerCase();
    if (typeof str.normalize === 'function') {
      str = str.normalize('NFD').replace(/[\u0300-\u036f]/g, '');
    }
    return str.trim();
  }

  function createSearchSvg() {
    var ns = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('class', 'forseti-cmd-ico');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '2');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');

    var circle = document.createElementNS(ns, 'circle');
    circle.setAttribute('cx', '11');
    circle.setAttribute('cy', '11');
    circle.setAttribute('r', '7');
    svg.appendChild(circle);

    var line = document.createElementNS(ns, 'path');
    line.setAttribute('d', 'm20 20-3.5-3.5');
    svg.appendChild(line);

    return svg;
  }

  function navigateToRoute(href) {
    closeCommandPalette();
    if (href) {
      window.location.assign(href);
    }
  }

  function renderCmdList(query) {
    if (!cmdList) return;
    var q = normalizeText(query);
    var currentPath = window.location.pathname || '/';

    cmdFiltered = CMD_ROUTES.filter(function (item) {
      if (!q) return true;
      var haystack = normalizeText(
        item.title + ' ' + item.desc + ' ' + item.group + ' ' + item.href + ' ' + item.keywords
      );
      return haystack.indexOf(q) !== -1;
    });

    if (cmdActiveIndex >= cmdFiltered.length) {
      cmdActiveIndex = 0;
    }

    while (cmdList.firstChild) {
      cmdList.removeChild(cmdList.firstChild);
    }

    if (cmdCountEl) {
      cmdCountEl.textContent =
        cmdFiltered.length + (cmdFiltered.length === 1 ? ' ruta' : ' rutas');
    }

    if (cmdFiltered.length === 0) {
      var emptyLi = document.createElement('li');
      emptyLi.className = 'forseti-cmd-empty';
      emptyLi.setAttribute('role', 'status');
      emptyLi.textContent = 'Sin resultados para «' + query.trim() + '».';
      cmdList.appendChild(emptyLi);
      if (cmdInput) cmdInput.removeAttribute('aria-activedescendant');
      return;
    }

    for (var i = 0; i < cmdFiltered.length; i++) {
      (function (item, idx) {
        var li = document.createElement('li');
        li.setAttribute('role', 'presentation');

        var btn = document.createElement('button');
        btn.type = 'button';
        btn.id = 'forseti-cmd-opt-' + idx;
        btn.className = 'forseti-cmd-item' + (idx === cmdActiveIndex ? ' is-active' : '');
        btn.setAttribute('role', 'option');
        btn.setAttribute('aria-selected', idx === cmdActiveIndex ? 'true' : 'false');

        var main = document.createElement('span');
        main.className = 'forseti-cmd-main';

        var title = document.createElement('span');
        title.className = 'forseti-cmd-title';
        title.textContent = item.title;

        if (currentPath === item.href) {
          var badge = document.createElement('span');
          badge.className = 'forseti-cmd-current';
          badge.textContent = 'Actual';
          title.appendChild(badge);
        }

        var desc = document.createElement('span');
        desc.className = 'forseti-cmd-desc';
        desc.textContent = item.desc;

        main.appendChild(title);
        main.appendChild(desc);

        var meta = document.createElement('span');
        meta.className = 'forseti-cmd-meta';

        var group = document.createElement('span');
        group.className = 'forseti-cmd-group';
        group.textContent = item.group;

        var path = document.createElement('span');
        path.className = 'forseti-cmd-path';
        path.textContent = item.href;

        meta.appendChild(group);
        meta.appendChild(path);

        btn.appendChild(main);
        btn.appendChild(meta);

        btn.addEventListener('pointerenter', function () {
          setCmdActive(idx, false);
        });

        btn.addEventListener('click', function () {
          navigateToRoute(item.href);
        });

        li.appendChild(btn);
        cmdList.appendChild(li);
      })(cmdFiltered[i], i);
    }

    if (cmdInput) {
      cmdInput.setAttribute('aria-activedescendant', 'forseti-cmd-opt-' + cmdActiveIndex);
    }
  }

  function setCmdActive(nextIndex, shouldScroll) {
    if (!cmdList || cmdFiltered.length === 0) return;
    var count = cmdFiltered.length;
    cmdActiveIndex = ((nextIndex % count) + count) % count;

    var buttons = cmdList.querySelectorAll('.forseti-cmd-item');
    for (var i = 0; i < buttons.length; i++) {
      var active = i === cmdActiveIndex;
      buttons[i].classList.toggle('is-active', active);
      buttons[i].setAttribute('aria-selected', active ? 'true' : 'false');
      if (active && shouldScroll && typeof buttons[i].scrollIntoView === 'function') {
        buttons[i].scrollIntoView({ block: 'nearest' });
      }
    }

    if (cmdInput) {
      cmdInput.setAttribute('aria-activedescendant', 'forseti-cmd-opt-' + cmdActiveIndex);
    }
  }

  function ensureCommandPalette() {
    if (cmdDialog && cmdDialog.isConnected) return cmdDialog;
    if (!document.body) return null;

    var existing = document.querySelector('dialog.forseti-cmd');
    if (existing) {
      cmdDialog = existing;
      cmdShell = existing.querySelector('.forseti-cmd-shell');
      cmdInput = existing.querySelector('.forseti-cmd-input');
      cmdList = existing.querySelector('.forseti-cmd-list');
      cmdCountEl = existing.querySelector('.forseti-cmd-count');
      return cmdDialog;
    }

    var dialog = document.createElement('dialog');
    dialog.className = 'forseti-cmd';
    dialog.setAttribute('aria-label', 'Paleta de navegación rápida de Forseti');

    var shell = document.createElement('div');
    shell.className = 'forseti-cmd-shell';

    var head = document.createElement('div');
    head.className = 'forseti-cmd-head';
    head.appendChild(createSearchSvg());

    var input = document.createElement('input');
    input.type = 'search';
    input.className = 'forseti-cmd-input';
    input.placeholder = 'Ir a pantalla, módulo o ruta de Forseti…';
    input.autocomplete = 'off';
    input.spellcheck = false;
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-expanded', 'true');
    input.setAttribute('aria-controls', 'forseti-cmd-listbox');
    input.setAttribute('aria-label', 'Filtrar rutas de Forseti');
    head.appendChild(input);

    var escBadge = document.createElement('span');
    escBadge.className = 'forseti-cmd-esc';
    escBadge.textContent = 'ESC';
    head.appendChild(escBadge);

    var list = document.createElement('ul');
    list.id = 'forseti-cmd-listbox';
    list.className = 'forseti-cmd-list';
    list.setAttribute('role', 'listbox');

    var foot = document.createElement('div');
    foot.className = 'forseti-cmd-foot';

    var hints = document.createElement('span');
    hints.className = 'forseti-cmd-hints';
    hints.textContent = '↑↓ Navegar · ↵ Abrir · ESC Cerrar';

    var count = document.createElement('span');
    count.className = 'forseti-cmd-count';

    foot.appendChild(hints);
    foot.appendChild(count);

    shell.appendChild(head);
    shell.appendChild(list);
    shell.appendChild(foot);
    dialog.appendChild(shell);

    input.addEventListener('input', function () {
      cmdActiveIndex = 0;
      renderCmdList(input.value);
    });

    dialog.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setCmdActive(cmdActiveIndex + 1, true);
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setCmdActive(cmdActiveIndex - 1, true);
      } else if (e.key === 'Home') {
        e.preventDefault();
        setCmdActive(0, true);
      } else if (e.key === 'End') {
        e.preventDefault();
        setCmdActive(cmdFiltered.length - 1, true);
      } else if (e.key === 'Enter') {
        if (cmdFiltered.length > 0 && cmdFiltered[cmdActiveIndex]) {
          e.preventDefault();
          navigateToRoute(cmdFiltered[cmdActiveIndex].href);
        }
      } else if (e.key === 'Escape') {
        if (typeof dialog.close !== 'function') {
          e.preventDefault();
          closeCommandPalette();
        }
      }
    });

    /* Light dismiss al hacer clic sobre el backdrop fuera de .forseti-cmd-shell */
    dialog.addEventListener('click', function (e) {
      if (e.target === dialog) {
        closeCommandPalette();
        return;
      }
      if (shell) {
        var rect = shell.getBoundingClientRect();
        var inside =
          e.clientX >= rect.left &&
          e.clientX <= rect.right &&
          e.clientY >= rect.top &&
          e.clientY <= rect.bottom;
        if (!inside) {
          closeCommandPalette();
        }
      }
    });

    document.body.appendChild(dialog);
    cmdDialog = dialog;
    cmdShell = shell;
    cmdInput = input;
    cmdList = list;
    cmdCountEl = count;
    return cmdDialog;
  }

  function isCommandPaletteOpen() {
    return Boolean(cmdDialog && cmdDialog.open);
  }

  function openCommandPalette() {
    var dialog = ensureCommandPalette();
    if (!dialog) return;
    if (dialog.open) return;

    cmdActiveIndex = 0;
    if (cmdInput) {
      cmdInput.value = '';
    }
    renderCmdList('');

    if (typeof dialog.showModal === 'function') {
      try {
        dialog.showModal();
      } catch (_err) {
        dialog.setAttribute('open', '');
      }
    } else {
      dialog.setAttribute('open', '');
    }

    if (cmdInput) {
      window.requestAnimationFrame(function () {
        cmdInput.focus();
      });
    }
  }

  function closeCommandPalette() {
    if (!cmdDialog) return;
    if (typeof cmdDialog.close === 'function' && cmdDialog.open) {
      cmdDialog.close();
    } else {
      cmdDialog.removeAttribute('open');
    }
  }

  function initCommandPaletteBindings() {
    if (cmdBound) return;
    cmdBound = true;

    document.addEventListener('keydown', function (e) {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && String(e.key || '').toLowerCase() === 'k') {
        e.preventDefault();
        if (isCommandPaletteOpen()) {
          closeCommandPalette();
        } else {
          openCommandPalette();
        }
      }
    });

    document.addEventListener('click', function (e) {
      var target = e.target;
      if (!target || typeof target.closest !== 'function') return;
      var trigger = target.closest('[data-cmd-open]');
      if (!trigger) return;
      e.preventDefault();
      openCommandPalette();
    });
  }

  function refreshCachedElements() {
    trackedParallax = Array.prototype.slice.call(
      document.querySelectorAll('[data-parallax]')
    );
    trackedHeaders = Array.prototype.slice.call(
      document.querySelectorAll('header, .topbar, .barra, body > nav')
    );
  }

  /* ── Frame de scroll (fallback barra de progreso + .nav-scrolled + parallax GPU) ── */
  function updateOnScroll() {
    scrollTicking = false;

    var scrollY = window.scrollY || window.pageYOffset || 0;
    var docEl = document.documentElement;
    var vh = window.innerHeight || docEl.clientHeight || 800;

    if (!supportsScrollTimeline) {
      var maxScroll = Math.max(docEl.scrollHeight - vh, 0);
      var progress = maxScroll > 0 ? Math.min(Math.max(scrollY / maxScroll, 0), 1) : 0;
      var bar = ensureScrollBar();
      if (bar) {
        bar.style.setProperty('--scroll-progress', progress.toFixed(4));
        bar.style.transform = 'scaleX(' + progress.toFixed(4) + ')';
      }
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
    initNavGliders(targetRoot);
    initSpotlight();

    var revealSelector = supportsViewTimeline ? '[data-reveal]' : '[data-reveal], [data-curtain]';
    var reveals = [];
    if (
      targetRoot.nodeType === 1 &&
      (targetRoot.hasAttribute('data-reveal') ||
        (!supportsViewTimeline && targetRoot.hasAttribute('data-curtain')))
    ) {
      reveals.push(targetRoot);
    }
    if (typeof targetRoot.querySelectorAll === 'function') {
      var foundReveals = targetRoot.querySelectorAll(revealSelector);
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
    updateAllNavGliders();
  }

  function boot() {
    ensureScrollBar();
    initCommandPaletteBindings();
    observe(document);
    window.addEventListener('scroll', requestScrollTick, { passive: true });
    window.addEventListener(
      'resize',
      function () {
        requestScrollTick();
        updateAllNavGliders();
      },
      { passive: true }
    );

    if (document.fonts && document.fonts.ready && typeof document.fonts.ready.then === 'function') {
      document.fonts.ready.then(updateAllNavGliders);
    }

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
    refresh: refresh,
    openCommandPalette: openCommandPalette,
    closeCommandPalette: closeCommandPalette
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot, { once: true });
  } else {
    boot();
  }
})();
