/* Page interactions — Berita (overview, route /).
   Idempotent and re-initialized on `monitor:fragment-updated` after AJAX swaps. */
(() => {
  const main = document.querySelector('main');
  if (!main) return;

  const AUTOPLAY_MS = 6000;
  let carouselCleanup = () => {};
  let treemapCleanup = () => {};

  const reducedMotion = () =>
    typeof window.monitorReducedMotion === 'function'
      ? window.monitorReducedMotion()
      : Boolean(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);

  function fmtNum(n) {
    try { return new Intl.NumberFormat('id-ID').format(n); }
    catch (_) { return String(n); }
  }

  /* ---------- 1. Hero Carousel ---------- */
  function initCarousel() {
    carouselCleanup();
    const root = main.querySelector('[data-hero-carousel]');
    if (!root) return;

    const slides = [...root.querySelectorAll('[data-carousel-slide]')];
    if (slides.length <= 1) return;

    const dots = [...root.querySelectorAll('[data-carousel-dot]')];
    const pauseBtn = root.querySelector('[data-carousel-pause]');
    const pauseLabel = pauseBtn?.querySelector('[data-pause-label]');

    let current = Math.max(0, slides.findIndex(s => s.classList.contains('is-active')));
    let timer = null;
    let userPaused = reducedMotion();
    let hovering = false;
    let focused = false;
    let dragStartX = null;

    function isPaused() {
      return userPaused || hovering || focused || document.hidden || reducedMotion();
    }

    function syncProgressBar() {
      dots.forEach((dot, i) => {
        const bar = dot.querySelector('.hero-dot-progress');
        if (!bar) return;
        bar.style.animation = 'none';
        if (i === current && !userPaused && !reducedMotion()) {
          void bar.offsetWidth;
          bar.style.animation = '';
        }
      });
    }

    function stopTimer() {
      if (timer) {
        clearInterval(timer);
        timer = null;
      }
    }

    function updateAutoplayClass() {
      const autoplayAllowed = !userPaused && !reducedMotion();
      const paused = isPaused();
      root.classList.toggle('is-autoplay', autoplayAllowed);
      root.classList.toggle('is-paused', paused);
      if (track) track.setAttribute('aria-live', paused ? 'polite' : 'off');
      if (pauseBtn) {
        pauseBtn.setAttribute('aria-pressed', userPaused ? 'true' : 'false');
        pauseBtn.setAttribute('aria-label', userPaused ? 'Lanjutkan pergantian otomatis' : 'Jeda pergantian otomatis');
        if (pauseLabel) pauseLabel.textContent = userPaused ? 'Putar' : 'Jeda';
      }
    }

    function startTimer() {
      stopTimer();
      updateAutoplayClass();
      if (isPaused()) return;
      timer = setInterval(() => {
        if (!isPaused()) goTo(current + 1);
      }, AUTOPLAY_MS);
    }

    function goTo(index) {
      const next = ((index % slides.length) + slides.length) % slides.length;
      if (next === current && slides[next].classList.contains('is-active')) return;
      current = next;
      slides.forEach((slide, i) => {
        const active = i === current;
        slide.classList.toggle('is-active', active);
        if (active) {
          slide.removeAttribute('aria-hidden');
        } else {
          slide.setAttribute('aria-hidden', 'true');
        }
      });
      dots.forEach((dot, i) => {
        const active = i === current;
        dot.classList.toggle('is-active', active);
        if (active) dot.setAttribute('aria-current', 'true');
        else dot.removeAttribute('aria-current');
      });
      syncProgressBar();
      startTimer();
    }

    const onClick = event => {
      if (event.target.closest('[data-carousel-prev]')) {
        goTo(current - 1);
      } else if (event.target.closest('[data-carousel-next]')) {
        goTo(current + 1);
      } else if (event.target.closest('[data-carousel-pause]')) {
        userPaused = !userPaused;
        syncProgressBar();
        startTimer();
      } else {
        const dot = event.target.closest('[data-carousel-dot]');
        if (dot) {
          const idx = Number(dot.dataset.carouselDot);
          if (Number.isFinite(idx)) goTo(idx);
        }
      }
    };

    const onKeyDown = event => {
      if (event.key === 'ArrowLeft') {
        event.preventDefault();
        goTo(current - 1);
      } else if (event.key === 'ArrowRight') {
        event.preventDefault();
        goTo(current + 1);
      }
    };

    const onPointerEnter = () => { hovering = true; updateAutoplayClass(); };
    const onPointerLeave = () => { hovering = false; updateAutoplayClass(); startTimer(); };
    const onFocusIn = () => { focused = true; updateAutoplayClass(); };
    const onFocusOut = event => {
      if (!root.contains(event.relatedTarget)) {
        focused = false;
        updateAutoplayClass();
        startTimer();
      }
    };
    const onVisibility = () => {
      updateAutoplayClass();
      if (document.hidden) stopTimer();
      else startTimer();
    };

    const track = root.querySelector('[data-carousel-track]');
    const onPointerDown = event => {
      if (event.target.closest('a, button')) return;
      dragStartX = event.clientX;
    };
    const onPointerUp = event => {
      if (dragStartX === null) return;
      const dx = event.clientX - dragStartX;
      dragStartX = null;
      if (Math.abs(dx) > 45) goTo(current + (dx < 0 ? 1 : -1));
    };

    root.addEventListener('click', onClick);
    root.addEventListener('keydown', onKeyDown);
    root.addEventListener('pointerenter', onPointerEnter);
    root.addEventListener('pointerleave', onPointerLeave);
    root.addEventListener('focusin', onFocusIn);
    root.addEventListener('focusout', onFocusOut);
    document.addEventListener('visibilitychange', onVisibility);
    const onPointerCancel = () => { dragStartX = null; };
    if (track) {
      track.addEventListener('pointerdown', onPointerDown);
      track.addEventListener('pointerup', onPointerUp);
      track.addEventListener('pointercancel', onPointerCancel);
    }

    updateAutoplayClass();
    syncProgressBar();
    startTimer();

    carouselCleanup = () => {
      stopTimer();
      root.removeEventListener('click', onClick);
      root.removeEventListener('keydown', onKeyDown);
      root.removeEventListener('pointerenter', onPointerEnter);
      root.removeEventListener('pointerleave', onPointerLeave);
      root.removeEventListener('focusin', onFocusIn);
      root.removeEventListener('focusout', onFocusOut);
      document.removeEventListener('visibilitychange', onVisibility);
      if (track) {
        track.removeEventListener('pointerdown', onPointerDown);
        track.removeEventListener('pointerup', onPointerUp);
        track.removeEventListener('pointercancel', onPointerCancel);
      }
    };
  }

  /* ---------- 2. Continuous trend bars ---------- */
  function initTrendBars() {
    main.querySelectorAll('[data-trend-list]').forEach(list => {
      const links = [...list.querySelectorAll('.trend-item-link')];
      if (!links.length) return;
      const growths = links.map(a => Math.max(0, parseFloat(a.dataset.growth) || 0));
      const useGrowth = growths.some(v => v > 0);
      const values = useGrowth ? growths : links.map(a => Math.max(0, parseFloat(a.dataset.volume) || 0));
      const maxVal = Math.max(1, ...values);
      links.forEach((link, idx) => {
        const ratio = Math.max(0.12, Math.min(1, values[idx] / maxVal));
        const fill = link.querySelector('[data-trend-bar]');
        if (fill) fill.style.setProperty('--trend-bar', ratio.toFixed(3));
      });
    });
  }

  /* ---------- 3. Proportional Squarified Treemap ---------- */
  function squarifyLayout(items, width, height) {
    if (!items.length || width <= 0 || height <= 0) return [];
    const total = items.reduce((s, it) => s + it.weight, 0);
    if (total <= 0) return [];

    const totalArea = width * height;
    const nodes = items
      .map(it => ({ ...it, area: (it.weight / total) * totalArea }))
      .sort((a, b) => b.area - a.area);

    const results = [];

    function worstAspect(row, shortSide) {
      if (!row.length || shortSide <= 0) return Infinity;
      const sum = row.reduce((s, n) => s + n.area, 0);
      const maxA = Math.max(...row.map(n => n.area));
      const minA = Math.min(...row.map(n => n.area));
      const s2 = shortSide * shortSide;
      return Math.max((s2 * maxA) / (sum * sum), (sum * sum) / (s2 * minA));
    }

    function layoutRow(row, rect) {
      const rowArea = row.reduce((s, n) => s + n.area, 0);
      if (rect.w >= rect.h) {
        const colW = rect.h > 0 ? rowArea / rect.h : 0;
        let y = rect.y;
        row.forEach(n => {
          const h = colW > 0 ? n.area / colW : 0;
          results.push({ ...n, x: rect.x, y, w: colW, h });
          y += h;
        });
        return { x: rect.x + colW, y: rect.y, w: Math.max(0, rect.w - colW), h: rect.h };
      }
      const rowH = rect.w > 0 ? rowArea / rect.w : 0;
      let x = rect.x;
      row.forEach(n => {
        const w = rowH > 0 ? n.area / rowH : 0;
        results.push({ ...n, x, y: rect.y, w, h: rowH });
        x += w;
      });
      return { x: rect.x, y: rect.y + rowH, w: rect.w, h: Math.max(0, rect.h - rowH) };
    }

    let rect = { x: 0, y: 0, w: width, h: height };
    let row = [];
    for (const node of nodes) {
      const shortSide = Math.min(rect.w, rect.h);
      if (!row.length || worstAspect([...row, node], shortSide) <= worstAspect(row, shortSide)) {
        row.push(node);
      } else {
        rect = layoutRow(row, rect);
        row = [node];
      }
    }
    if (row.length) layoutRow(row, rect);
    return results;
  }

  function initTopicMap() {
    treemapCleanup();
    const wrap = main.querySelector('[data-topic-map]');
    const grid = wrap?.querySelector('[data-topic-map-grid]');
    const tooltip = wrap?.querySelector('[data-topic-map-tooltip]');
    if (!wrap || !grid) return;

    const tiles = [...grid.querySelectorAll('[data-map-tile]')];
    if (!tiles.length) return;

    const hasDailyStats = wrap.dataset.hasDailyStats === '1';
    const items = tiles.map(el => {
      const count = Math.max(1, parseFloat(el.dataset.count) || 1);
      const rawMetric = hasDailyStats ? parseFloat(el.dataset.growth) : parseFloat(el.dataset.score);
      return {
        el,
        count,
        media: parseInt(el.dataset.media || '0', 10),
        metric: Number.isFinite(rawMetric) ? rawMetric : null,
        trending: el.dataset.trending === '1',
        label: el.dataset.label || '',
        weight: count,
      };
    });

    const finiteMetrics = items.map(it => it.metric).filter(v => v !== null);
    const minM = finiteMetrics.length ? Math.min(...finiteMetrics) : 0;
    const maxM = finiteMetrics.length ? Math.max(...finiteMetrics) : 1;
    const span = maxM - minM;

    items.forEach(it => {
      const norm = it.metric === null ? 0.35 : span > 0 ? (it.metric - minM) / span : 0.5;
      it.el.classList.remove('is-step-1', 'is-step-2', 'is-step-3', 'is-dark-bg');
      const step = norm >= 0.72 ? 'is-step-3' : norm >= 0.38 ? 'is-step-2' : 'is-step-1';
      it.el.classList.add(step);
    });

    function render() {
      const width = grid.clientWidth;
      if (width < 200) return;
      grid.classList.add('is-treemap');
      const height = grid.clientHeight || 360;
      const placed = squarifyLayout(items, width, height);
      placed.forEach(node => {
        const { el, x, y, w, h } = node;
        el.style.left = `${(x / width) * 100}%`;
        el.style.top = `${(y / height) * 100}%`;
        el.style.width = `${(w / width) * 100}%`;
        el.style.height = `${(h / height) * 100}%`;
        const isTiny = w < 72 || h < 48;
        const isCompact = !isTiny && (w < 130 || h < 78);
        el.classList.toggle('is-tiny', isTiny);
        el.classList.toggle('is-compact', isCompact);
        const area = w * h;
        const fs = area > 28000 ? '1.25rem' : area > 12000 ? '1.05rem' : '.84rem';
        el.style.setProperty('--tile-fs', fs);
      });
    }

    function showTooltip(tile) {
      if (!tooltip) return;
      const label = tile.dataset.label || '';
      const count = tile.dataset.count || '0';
      const media = tile.dataset.media || '0';
      const trending = tile.dataset.trending === '1';
      const growth = tile.dataset.growth;
      const score = tile.dataset.score;

      const titleEl = document.createElement('strong');
      titleEl.textContent = label;
      const metaEl = document.createElement('div');
      metaEl.className = 'tt-meta';
      const parts = [`${fmtNum(Number(count))} artikel`, `${fmtNum(Number(media))} media`];
      if (hasDailyStats && growth !== '') parts.push(`Growth ${Number(growth).toFixed(1)}%`);
      else if (!hasDailyStats && score !== '') parts.push(`Skor ${Number(score).toFixed(2)}`);
      if (trending) parts.push('TRENDING');
      metaEl.textContent = parts.join(' · ');

      tooltip.replaceChildren(titleEl, metaEl);
      tooltip.hidden = false;

      const wrapRect = wrap.getBoundingClientRect();
      const tileRect = tile.getBoundingClientRect();
      const left = tileRect.left - wrapRect.left + tileRect.width / 2;
      const top = tileRect.top - wrapRect.top;
      const ttW = tooltip.offsetWidth || 200;
      const clampedLeft = Math.max(ttW / 2 + 8, Math.min(left, wrapRect.width - ttW / 2 - 8));
      const clampedTop = top > 76 ? top - tooltip.offsetHeight - 8 : tileRect.bottom - wrapRect.top + 8;
      tooltip.style.left = `${clampedLeft - ttW / 2}px`;
      tooltip.style.top = `${Math.max(4, clampedTop)}px`;
    }

    function hideTooltip() {
      if (tooltip) tooltip.hidden = true;
    }

    const onPointerOver = event => {
      const tile = event.target.closest('[data-map-tile]');
      if (tile) showTooltip(tile);
    };
    const onPointerOut = event => {
      const tile = event.target.closest('[data-map-tile]');
      if (tile && !tile.contains(event.relatedTarget)) hideTooltip();
    };
    const onFocusIn = event => {
      const tile = event.target.closest('[data-map-tile]');
      if (tile) showTooltip(tile);
    };
    const onFocusOut = () => hideTooltip();

    wrap.addEventListener('pointerover', onPointerOver);
    wrap.addEventListener('pointerout', onPointerOut);
    wrap.addEventListener('focusin', onFocusIn);
    wrap.addEventListener('focusout', onFocusOut);

    let observer;
    if ('ResizeObserver' in window) {
      observer = new ResizeObserver(render);
      observer.observe(grid);
    } else {
      window.addEventListener('resize', render);
    }

    render();

    treemapCleanup = () => {
      wrap.removeEventListener('pointerover', onPointerOver);
      wrap.removeEventListener('pointerout', onPointerOut);
      wrap.removeEventListener('focusin', onFocusIn);
      wrap.removeEventListener('focusout', onFocusOut);
      observer?.disconnect();
      window.removeEventListener('resize', render);
    };
  }

  /* ---------- 4. Ranking table search / trending filter / sort ---------- */
  function applyRankingFilter() {
    const tbody = main.querySelector('[data-ranking-body]');
    if (!tbody) return;
    const rows = [...tbody.querySelectorAll('[data-topic-row]')];
    if (!rows.length) return;

    const searchInput = main.querySelector('[data-topic-search]');
    const trendingBtn = main.querySelector('[data-filter-trending]');
    const countEl = main.querySelector('[data-ranking-count]');
    const emptyRow = tbody.querySelector('[data-ranking-empty]');

    const query = (searchInput?.value || '').trim().toLowerCase();
    const onlyTrending = trendingBtn?.getAttribute('aria-pressed') === 'true';

    let visible = 0;
    rows.forEach(row => {
      const label = row.dataset.label || '';
      const kw = row.dataset.keywords || '';
      const matchesQuery = !query || label.includes(query) || kw.includes(query);
      const matchesTrending = !onlyTrending || row.dataset.trending === '1';
      const show = matchesQuery && matchesTrending;
      row.hidden = !show;
      if (show) visible += 1;
    });

    if (emptyRow) emptyRow.hidden = visible > 0;
    if (countEl) {
      const total = rows.length;
      countEl.textContent = visible === total ? `${fmtNum(total)} topik` : `${fmtNum(visible)} dari ${fmtNum(total)} topik`;
    }
  }

  function sortRankingTable(key, direction) {
    const tbody = main.querySelector('[data-ranking-body]');
    if (!tbody) return;
    const rows = [...tbody.querySelectorAll('[data-topic-row]')];
    const emptyRow = tbody.querySelector('[data-ranking-empty]');
    const mult = direction === 'ascending' ? 1 : -1;

    rows.sort((a, b) => {
      if (key === 'label') {
        return (a.dataset.label || '').localeCompare(b.dataset.label || '', 'id') * mult;
      }
      const va = parseFloat(a.dataset[key] || '0');
      const vb = parseFloat(b.dataset[key] || '0');
      return (va - vb) * mult;
    });

    rows.forEach(row => tbody.append(row));
    if (emptyRow) tbody.append(emptyRow);
  }

  /* ---------- Delegated listeners on main (survive AJAX swaps) ---------- */
  main.addEventListener('click', event => {
    // 01: Trend window segmented toggle
    const trendTab = event.target.closest('[data-trend-tab]');
    if (trendTab) {
      const section = trendTab.closest('[data-trend-view]');
      if (section) {
        section.dataset.trendView = trendTab.dataset.trendTab;
        section.querySelectorAll('[data-trend-tab]').forEach(btn => {
          btn.setAttribute('aria-pressed', btn === trendTab ? 'true' : 'false');
        });
      }
      return;
    }

    // 02: Quick media chips
    const mediaChip = event.target.closest('[data-media-chip]');
    if (mediaChip) {
      const form = main.querySelector('form.filters');
      const select = form?.querySelector('select[name="source"]');
      if (!form || !select) return;
      select.value = mediaChip.dataset.mediaChip || '';
      main.querySelectorAll('[data-media-chip]').forEach(chip => {
        chip.setAttribute('aria-pressed', chip === mediaChip ? 'true' : 'false');
      });
      if (typeof form.requestSubmit === 'function') {
        form.requestSubmit();
      } else {
        form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      }
      return;
    }

    // 04: Chart Area | Batang toggle
    const modeBtn = event.target.closest('[data-chart-mode]');
    if (modeBtn) {
      window.setNewsVolumeChartMode?.(modeBtn.dataset.chartMode);
      return;
    }

    // 05: Only trending toggle chip
    const trendingToggle = event.target.closest('[data-filter-trending]');
    if (trendingToggle) {
      const next = trendingToggle.getAttribute('aria-pressed') !== 'true';
      trendingToggle.setAttribute('aria-pressed', next ? 'true' : 'false');
      applyRankingFilter();
      return;
    }

    // 05: Reset ranking filter button
    if (event.target.closest('[data-reset-ranking]')) {
      const searchInput = main.querySelector('[data-topic-search]');
      const trendingToggleBtn = main.querySelector('[data-filter-trending]');
      if (searchInput) searchInput.value = '';
      if (trendingToggleBtn) trendingToggleBtn.setAttribute('aria-pressed', 'false');
      applyRankingFilter();
      searchInput?.focus();
      return;
    }

    // 05: Column sort buttons
    const sortBtn = event.target.closest('[data-sort-key]');
    if (sortBtn) {
      const table = sortBtn.closest('[data-ranking-table]');
      const key = sortBtn.dataset.sortKey;
      const current = sortBtn.getAttribute('aria-sort') || 'none';
      const next = current === 'ascending' ? 'descending' : current === 'descending' ? 'ascending' : (key === 'rank' || key === 'label' ? 'ascending' : 'descending');
      table?.querySelectorAll('[data-sort-key]').forEach(btn => {
        btn.setAttribute('aria-sort', btn === sortBtn ? next : 'none');
      });
      sortRankingTable(key, next);
      applyRankingFilter();
    }
  });

  main.addEventListener('input', event => {
    if (event.target.matches('[data-topic-search]')) {
      applyRankingFilter();
    }
  });

  function initAll() {
    initCarousel();
    initTrendBars();
    initTopicMap();
    applyRankingFilter();
  }

  initAll();
  window.addEventListener('monitor:fragment-updated', initAll);
})();
