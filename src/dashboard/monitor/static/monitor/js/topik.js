/* Detail Topik interactions:
   - Editorial facts strip (derived strictly from articles DOM + history JSON)
   - Portal distribution bar & accessible legend
   - Client-side article filtering (portal chips, title search, sort newest/oldest)
   - Interactive 14-day inline SVG chart synced bidirectionally with history table
   Vanilla ES2020+, zero dependencies, degrades gracefully without JS. */
(() => {
  const numFmt = new Intl.NumberFormat('id-ID');
  const dec1Fmt = { format: n => Number(n).toFixed(1) };
  const dec2Fmt = { format: n => Number(n).toFixed(2) };
  const shortDateFmt = new Intl.DateTimeFormat('id-ID', { day: 'numeric', month: 'short', timeZone: 'UTC' });
  const fullDateFmt = new Intl.DateTimeFormat('id-ID', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });

  function parseIsoDate(raw) {
    if (!raw || typeof raw !== 'string') return null;
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(raw.trim());
    if (!m) return null;
    return new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
  }

  function formatShortDate(raw) {
    const d = parseIsoDate(raw);
    return d ? shortDateFmt.format(d) : String(raw || '');
  }

  function formatFullDate(raw) {
    const d = parseIsoDate(raw);
    return d ? fullDateFmt.format(d) : String(raw || '');
  }

  function portalColorIdx(name, fallbackIdx) {
    const lower = String(name || '').toLowerCase();
    if (lower.includes('detik')) return 0;
    if (lower.includes('republika')) return 1;
    if (lower.includes('cnbc')) return 2;
    if (lower.includes('kompas')) return 3;
    return fallbackIdx % 5;
  }

  function el(tag, attrs, text) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v !== null && v !== undefined && v !== false) {
          node.setAttribute(k, v === true ? '' : String(v));
        }
      }
    }
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function svgEl(tag, attrs, text) {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v !== null && v !== undefined) node.setAttribute(k, String(v));
      }
    }
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  /* ---------- Load history JSON safely ---------- */
  function readHistory() {
    const script = document.getElementById('topic-history-data');
    if (!script) return [];
    try {
      const parsed = JSON.parse(script.textContent || '[]');
      return Array.isArray(parsed) ? parsed : [];
    } catch (_) {
      return [];
    }
  }

  /* ---------- Collect articles from server DOM ---------- */
  const articleList = document.getElementById('article-list');
  const articleNodes = articleList ? Array.from(articleList.querySelectorAll('article.article')) : [];
  const headingNodes = articleList ? Array.from(articleList.querySelectorAll('.article-date-heading')) : [];
  const headingByKey = new Map();
  headingNodes.forEach(h => {
    const key = h.dataset.dateHeading || 'unknown';
    if (!headingByKey.has(key)) headingByKey.set(key, h);
  });

  const articles = articleNodes.map((node, index) => {
    const source = (node.dataset.source || 'Sumber tidak diketahui').trim();
    const title = (node.dataset.title || '').trim();
    const tsRaw = node.dataset.ts || '';
    const tsParsed = tsRaw ? Date.parse(tsRaw) : NaN;
    const dateKey = node.dataset.dateKey || 'unknown';
    return {
      node,
      index,
      source,
      title,
      titleLower: title.toLowerCase(),
      ts: Number.isFinite(tsParsed) ? tsParsed : null,
      dateKey,
      dateLabel: node.dataset.dateLabel || 'Tanpa tanggal',
    };
  });

  /* Portal tally sorted by count desc, then name asc */
  const portalMap = new Map();
  articles.forEach(a => {
    portalMap.set(a.source, (portalMap.get(a.source) || 0) + 1);
  });
  const portalStats = Array.from(portalMap.entries())
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'id'))
    .map(([name, count], i) => ({
      name,
      count,
      idx: portalColorIdx(name, i),
      pct: articles.length ? (count / articles.length) * 100 : 0,
    }));
  const portalIdxMap = new Map(portalStats.map(p => [p.name, p.idx]));

  /* Tag server-rendered source badges with consistent portal dot color */
  articles.forEach(a => {
    const tag = a.node.querySelector('.source-tag');
    if (tag) tag.classList.add(`portal-idx-${portalIdxMap.get(a.source) ?? 4}`);
  });

  const history = readHistory();

  /* ---------- 1. Populate fakta singkat strip ---------- */
  function initFacts() {
    const showFact = (key, value, note, accent) => {
      const box = document.querySelector(`[data-fact="${key}"]`);
      const valEl = document.getElementById(`fact-${key}-value`);
      const noteEl = document.getElementById(`fact-${key}-note`);
      if (!box || !valEl) return;
      valEl.textContent = value;
      if (accent) valEl.classList.add('is-accent');
      if (noteEl) {
        if (note) {
          noteEl.textContent = note;
          noteEl.hidden = false;
        } else {
          noteEl.hidden = true;
        }
      }
      box.hidden = false;
    };

    if (portalStats.length > 0) {
      const top = portalStats[0];
      showFact(
        'portals',
        numFmt.format(portalStats.length),
        `Terbanyak: ${top.name} (${numFmt.format(top.count)})`,
        false
      );
    }

    if (history.length > 0) {
      const trendingDays = history.filter(p => Boolean(p.is_trending)).length;
      showFact(
        'trending-days',
        `${numFmt.format(trendingDays)} / ${numFmt.format(history.length)}`,
        `hari di riwayat`,
        trendingDays > 0
      );

      let peak = null;
      for (const p of history) {
        const g = Number(p.growth_rate);
        if (Number.isFinite(g) && (peak === null || g > peak.value)) {
          peak = { value: g, date: p.date, isTrending: Boolean(p.is_trending) };
        }
      }
      if (peak !== null) {
        const sign = peak.value > 0 ? '+' : '';
        showFact(
          'peak-growth',
          `${sign}${dec1Fmt.format(peak.value)}%`,
          peak.date ? `pada ${formatShortDate(peak.date)}` : '',
          peak.isTrending || peak.value > 0
        );
      }
    }
  }

  /* ---------- 2. Portal distribution + Client-side toolbar ---------- */
  function initArticlesUI() {
    if (!articleList || articles.length === 0) return;

    const distWrap = document.getElementById('portal-dist');
    const distBar = document.getElementById('portal-dist-bar');
    const distLegend = document.getElementById('portal-dist-legend');
    const distSummary = document.getElementById('portal-dist-summary');

    const toolbar = document.getElementById('article-toolbar');
    const chipsWrap = document.getElementById('portal-chips');
    const searchInput = document.getElementById('article-search');
    const sortWrap = document.getElementById('article-sort');
    const statusEl = document.getElementById('article-filter-status');
    const resetBtn = document.getElementById('article-filter-reset');
    const emptyState = document.getElementById('article-filter-empty');
    const emptyResetBtn = document.getElementById('article-empty-reset');

    let activePortal = '';
    let searchQuery = '';
    let sortMode = 'newest';
    let lastRenderedSort = '';
    let orderedArticles = articles.slice();

    /* Build portal distribution bar + accessible legend */
    const segByPortal = new Map();
    const legendByPortal = new Map();
    if (distWrap && distBar && distLegend && portalStats.length > 0) {
      distBar.replaceChildren();
      distLegend.replaceChildren();
      const summaryParts = [];
      portalStats.forEach(p => {
        const seg = el('div', {
          class: `portal-dist-seg portal-color-${p.idx}`,
          style: `flex-grow: ${p.count}`,
          title: `${p.name}: ${numFmt.format(p.count)} artikel (${dec1Fmt.format(p.pct)}%)`,
        });
        distBar.appendChild(seg);
        segByPortal.set(p.name, seg);

        const item = el('li', { class: 'portal-dist-item' });
        item.appendChild(el('span', { class: `portal-swatch portal-color-${p.idx}`, 'aria-hidden': 'true' }));
        item.appendChild(el('span', { class: 'portal-dist-name' }, p.name));
        item.appendChild(el('span', { class: 'portal-dist-pct num' }, `${numFmt.format(p.count)} (${dec1Fmt.format(p.pct)}%)`));
        distLegend.appendChild(item);
        legendByPortal.set(p.name, item);

        summaryParts.push(`${p.name} ${numFmt.format(p.count)} artikel (${dec1Fmt.format(p.pct)}%)`);
      });

      if (distSummary) {
        distSummary.textContent = `${numFmt.format(portalStats.length)} portal · ${numFmt.format(articles.length)} artikel`;
      }
      const srSummary = el('p', { class: 'sr-only' }, `Distribusi artikel: ${summaryParts.join(', ')}.`);
      distWrap.appendChild(srSummary);
      distWrap.hidden = false;
    }

    /* Build portal filter chips */
    const chipButtons = [];
    if (chipsWrap) {
      chipsWrap.replaceChildren();
      const makeChip = (label, portalValue, count, colorIdx) => {
        const btn = el('button', {
          type: 'button',
          class: 'chip',
          'data-portal': portalValue,
          'aria-pressed': portalValue === activePortal ? 'true' : 'false',
        });
        if (colorIdx !== null) {
          btn.appendChild(el('span', { class: `chip-dot portal-color-${colorIdx}`, 'aria-hidden': 'true' }));
        }
        btn.appendChild(document.createTextNode(label));
        btn.appendChild(el('span', { class: 'count num' }, numFmt.format(count)));
        btn.addEventListener('click', () => {
          activePortal = portalValue;
          syncChips();
          applyFilters();
        });
        chipsWrap.appendChild(btn);
        chipButtons.push(btn);
      };

      makeChip('Semua portal', '', articles.length, null);
      portalStats.forEach(p => makeChip(p.name, p.name, p.count, p.idx));
    }

    function syncChips() {
      chipButtons.forEach(btn => {
        btn.setAttribute('aria-pressed', (btn.dataset.portal || '') === activePortal ? 'true' : 'false');
      });
      segByPortal.forEach((seg, name) => {
        seg.classList.toggle('is-dim', Boolean(activePortal) && name !== activePortal);
      });
      legendByPortal.forEach((item, name) => {
        item.classList.toggle('is-dim', Boolean(activePortal) && name !== activePortal);
      });
    }

    function sortArticlesList(list) {
      return list.slice().sort((a, b) => {
        if (a.ts === null && b.ts === null) {
          return sortMode === 'newest' ? a.index - b.index : b.index - a.index;
        }
        if (a.ts === null) return 1;
        if (b.ts === null) return -1;
        if (a.ts !== b.ts) {
          return sortMode === 'newest' ? b.ts - a.ts : a.ts - b.ts;
        }
        return a.index - b.index;
      });
    }

    function applyFilters() {
      const q = searchQuery.trim().toLowerCase();
      const needsReorder = sortMode !== lastRenderedSort;

      if (needsReorder) {
        orderedArticles = sortArticlesList(articles);
        const frag = document.createDocumentFragment();
        const insertedDates = new Set();
        orderedArticles.forEach(item => {
          if (!insertedDates.has(item.dateKey)) {
            insertedDates.add(item.dateKey);
            let heading = headingByKey.get(item.dateKey);
            if (!heading) {
              heading = el('h3', {
                class: 'article-date-heading',
                'data-date-heading': item.dateKey,
              }, item.dateLabel);
              headingByKey.set(item.dateKey, heading);
            }
            frag.appendChild(heading);
          }
          frag.appendChild(item.node);
        });
        articleList.replaceChildren(frag);
        lastRenderedSort = sortMode;
      }

      const visibleDates = new Set();
      let visibleCount = 0;

      orderedArticles.forEach(item => {
        const matchesPortal = !activePortal || item.source === activePortal;
        const matchesQuery = !q || item.titleLower.includes(q);
        const visible = matchesPortal && matchesQuery;
        item.node.hidden = !visible;
        if (visible) {
          visibleCount += 1;
          visibleDates.add(item.dateKey);
        }
      });

      headingByKey.forEach((h, key) => {
        h.hidden = !visibleDates.has(key);
      });

      const isFiltered = Boolean(activePortal || q);
      if (statusEl) {
        statusEl.textContent = isFiltered
          ? `Menampilkan ${numFmt.format(visibleCount)} dari ${numFmt.format(articles.length)} artikel`
          : `${numFmt.format(articles.length)} artikel ditampilkan`;
      }
      if (resetBtn) resetBtn.hidden = !isFiltered;
      if (emptyState) emptyState.hidden = visibleCount !== 0;
      articleList.hidden = visibleCount === 0;
    }

    function resetAll() {
      activePortal = '';
      searchQuery = '';
      if (searchInput) searchInput.value = '';
      syncChips();
      applyFilters();
      if (searchInput) searchInput.focus();
    }

    if (searchInput) {
      searchInput.addEventListener('input', () => {
        searchQuery = searchInput.value;
        applyFilters();
      });
    }

    if (sortWrap) {
      const sortButtons = Array.from(sortWrap.querySelectorAll('button[data-sort]'));
      sortButtons.forEach(btn => {
        btn.addEventListener('click', () => {
          sortMode = btn.dataset.sort === 'oldest' ? 'oldest' : 'newest';
          sortButtons.forEach(b => b.setAttribute('aria-pressed', b === btn ? 'true' : 'false'));
          applyFilters();
        });
      });
    }

    if (resetBtn) resetBtn.addEventListener('click', resetAll);
    if (emptyResetBtn) emptyResetBtn.addEventListener('click', resetAll);

    if (toolbar) toolbar.hidden = false;
    applyFilters();
  }

  /* ---------- 3. History chart + view toggle + table sync ---------- */
  function initHistoryUI() {
    const panel = document.getElementById('history-panel');
    if (!panel || history.length === 0) return;

    const toggleWrap = document.getElementById('history-view-toggle');
    const chartWrap = document.getElementById('history-chart-wrap');
    const chartHost = document.getElementById('history-chart');
    const chartStage = document.getElementById('history-chart-stage');
    const tooltip = document.getElementById('history-tooltip');
    const table = document.getElementById('history-table');
    const rows = table ? Array.from(table.querySelectorAll('tbody tr[data-history-date]')) : [];

    /* View segmented control: Keduanya | Grafik | Tabel */
    if (toggleWrap) {
      const viewButtons = Array.from(toggleWrap.querySelectorAll('button[data-history-view]'));
      viewButtons.forEach(btn => {
        btn.addEventListener('click', () => {
          const view = btn.dataset.historyView || 'both';
          panel.dataset.view = view;
          viewButtons.forEach(b => b.setAttribute('aria-pressed', b === btn ? 'true' : 'false'));
          if (view === 'table') setActiveIndex(-1, false);
        });
      });
      toggleWrap.hidden = false;
    }

    if (!chartWrap || !chartHost || !chartStage || !tooltip) return;

    const series = history.map(p => ({
      date: String(p.date || ''),
      v24h: Number.isFinite(Number(p.v_24h)) ? Number(p.v_24h) : 0,
      b7: Number.isFinite(Number(p.baseline_7d)) ? Number(p.baseline_7d) : 0,
      b14: Number.isFinite(Number(p.baseline_14d)) ? Number(p.baseline_14d) : 0,
      growth: Number.isFinite(Number(p.growth_rate)) ? Number(p.growth_rate) : 0,
      isTrending: Boolean(p.is_trending),
    }));

    const rowByDate = new Map();
    rows.forEach(row => {
      const d = row.dataset.historyDate || '';
      if (d) rowByDate.set(d, row);
    });

    /* Build crisp inline SVG chart */
    const W = 1120;
    const H = 272;
    const pad = { top: 20, right: 20, bottom: 38, left: 46 };
    const plotW = W - pad.left - pad.right;
    const plotH = H - pad.top - pad.bottom;

    const maxData = Math.max(
      1,
      ...series.map(d => Math.max(d.v24h, d.b7, d.b14))
    );
    const niceStep = max => {
      const raw = max / 4;
      const mag = Math.pow(10, Math.floor(Math.log10(Math.max(raw, 0.1))));
      const norm = raw / mag;
      if (norm <= 1) return 1 * mag;
      if (norm <= 2) return 2 * mag;
      if (norm <= 5) return 5 * mag;
      return 10 * mag;
    };
    const step = niceStep(maxData);
    const yMax = Math.ceil(maxData / step) * step;
    const tickCount = Math.max(1, Math.round(yMax / step));

    const n = series.length;
    const slotW = plotW / n;
    const barW = Math.min(44, Math.max(12, slotW * 0.52));
    const cx = i => pad.left + slotW * (i + 0.5);
    const yPos = val => pad.top + plotH - (Math.max(0, val) / yMax) * plotH;

    const svg = svgEl('svg', {
      viewBox: `0 0 ${W} ${H}`,
      role: 'group',
      'aria-label': `Grafik riwayat tren ${numFmt.format(n)} hari: volume 24 jam dibandingkan baseline 7 hari dan 14 hari.`,
    });

    /* Y-axis gridlines & labels */
    for (let t = 0; t <= tickCount; t++) {
      const v = t * step;
      const y = yPos(v);
      svg.appendChild(svgEl('line', {
        class: t === 0 ? 'hc-axis-line' : 'hc-grid',
        x1: pad.left, y1: y, x2: W - pad.right, y2: y,
      }));
      const lbl = Number.isInteger(v) ? numFmt.format(v) : dec1Fmt.format(v);
      svg.appendChild(svgEl('text', {
        class: 'hc-axis-label',
        x: pad.left - 10,
        y: y + 4,
        'text-anchor': 'end',
      }, lbl));
    }

    /* Crosshair behind bars */
    const crosshair = svgEl('line', {
      class: 'hc-crosshair',
      x1: 0, y1: pad.top, x2: 0, y2: pad.top + plotH,
      visibility: 'hidden',
    });
    svg.appendChild(crosshair);

    /* Volume bars */
    const barsGroup = svgEl('g', { class: 'hc-bars' });
    const barEls = series.map((d, i) => {
      const barH = Math.max(d.v24h > 0 ? 3 : 0, (d.v24h / yMax) * plotH);
      const y = pad.top + plotH - barH;
      const bar = svgEl('rect', {
        class: d.isTrending ? 'hc-bar is-trending' : 'hc-bar',
        x: (cx(i) - barW / 2).toFixed(1),
        y: y.toFixed(1),
        width: barW.toFixed(1),
        height: barH.toFixed(1),
        rx: 2,
      });
      barsGroup.appendChild(bar);
      return bar;
    });
    svg.appendChild(barsGroup);

    /* Baseline 7h & 14h polylines */
    const buildLine = key => series.map((d, i) => `${i === 0 ? 'M' : 'L'}${cx(i).toFixed(1)},${yPos(d[key]).toFixed(1)}`).join(' ');
    if (n > 1) {
      svg.appendChild(svgEl('path', { class: 'hc-line-b14', d: buildLine('b14') }));
      svg.appendChild(svgEl('path', { class: 'hc-line-b7', d: buildLine('b7') }));
    } else if (n === 1) {
      const half = Math.min(36, barW * 0.9);
      const x0 = cx(0);
      svg.appendChild(svgEl('line', {
        class: 'hc-line-b14',
        x1: x0 - half, y1: yPos(series[0].b14),
        x2: x0 + half, y2: yPos(series[0].b14),
      }));
      svg.appendChild(svgEl('line', {
        class: 'hc-line-b7',
        x1: x0 - half, y1: yPos(series[0].b7),
        x2: x0 + half, y2: yPos(series[0].b7),
      }));
    }

    const activeDotB7 = svgEl('circle', { class: 'hc-dot-b7', r: 4.5, visibility: 'hidden' });
    const activeDotB14 = svgEl('circle', { class: 'hc-dot-b14', r: 4.5, visibility: 'hidden' });
    svg.appendChild(activeDotB14);
    svg.appendChild(activeDotB7);

    /* X-axis labels (thin gracefully if crowded) */
    const labelEvery = n > 10 ? 2 : 1;
    series.forEach((d, i) => {
      if (i % labelEvery !== 0 && i !== n - 1) return;
      svg.appendChild(svgEl('text', {
        class: 'hc-axis-label',
        x: cx(i).toFixed(1),
        y: H - 12,
        'text-anchor': 'middle',
      }, formatShortDate(d.date)));
    });

    /* Interactive hit columns with full keyboard support */
    const hitGroups = series.map((d, i) => {
      const g = svgEl('g', {
        class: 'hc-hit-group',
        role: 'button',
        tabindex: i === n - 1 ? 0 : -1,
        'aria-label': `${formatFullDate(d.date)}: Volume ${numFmt.format(d.v24h)}, baseline 7 hari ${dec2Fmt.format(d.b7)}, baseline 14 hari ${dec2Fmt.format(d.b14)}, growth ${dec1Fmt.format(d.growth)}%, status ${d.isTrending ? 'Trending' : 'Normal'}.`,
      });
      const hitX = pad.left + slotW * i;
      g.appendChild(svgEl('rect', {
        class: 'hc-hit',
        x: hitX.toFixed(1),
        y: pad.top,
        width: slotW.toFixed(1),
        height: plotH,
      }));
      g.addEventListener('mouseenter', () => setActiveIndex(i, true));
      g.addEventListener('focus', () => setActiveIndex(i, true));
      g.addEventListener('keydown', e => {
        if (e.key === 'ArrowRight') {
          e.preventDefault();
          const next = Math.min(n - 1, i + 1);
          hitGroups[i].setAttribute('tabindex', '-1');
          hitGroups[next].setAttribute('tabindex', '0');
          hitGroups[next].focus();
        } else if (e.key === 'ArrowLeft') {
          e.preventDefault();
          const prev = Math.max(0, i - 1);
          hitGroups[i].setAttribute('tabindex', '-1');
          hitGroups[prev].setAttribute('tabindex', '0');
          hitGroups[prev].focus();
        } else if (e.key === 'Escape') {
          setActiveIndex(-1, false);
        }
      });
      svg.appendChild(g);
      return g;
    });

    chartHost.replaceChildren(svg);
    chartWrap.hidden = false;

    let activeIdx = -1;

    function updateTooltip(idx) {
      if (idx < 0 || idx >= n) {
        tooltip.hidden = true;
        return;
      }
      const d = series[idx];
      const head = el('div', { class: 'history-tooltip-head' });
      head.appendChild(el('span', { class: 'history-tooltip-date' }, formatFullDate(d.date)));
      if (d.isTrending) {
        head.appendChild(el('span', { class: 'trending-badge' }, 'TRENDING'));
      } else {
        head.appendChild(el('span', { class: 'window-pill' }, 'Normal'));
      }

      const body = el('div', { class: 'history-tooltip-rows' });
      const addRow = (label, value, accent) => {
        const r = el('div', { class: 'history-tooltip-row' });
        r.appendChild(el('span', null, label));
        r.appendChild(el('strong', accent ? { class: 'is-trending-val' } : null, value));
        body.appendChild(r);
      };
      addRow('Volume 24j', numFmt.format(d.v24h), d.isTrending);
      addRow('Baseline 7h', dec2Fmt.format(d.b7), false);
      addRow('Baseline 14h', dec2Fmt.format(d.b14), false);
      const sign = d.growth > 0 ? '+' : '';
      addRow('Growth', `${sign}${dec1Fmt.format(d.growth)}%`, d.isTrending);

      tooltip.replaceChildren(head, body);
      tooltip.hidden = false;

      /* Position tooltip smoothly using percentage so it adapts without layout thrash */
      const xPct = (cx(idx) / W) * 100;
      if (xPct > 58) {
        tooltip.style.left = 'auto';
        tooltip.style.right = `${Math.max(0, 100 - xPct + 2).toFixed(1)}%`;
      } else {
        tooltip.style.right = 'auto';
        tooltip.style.left = `${Math.max(0, xPct + 2).toFixed(1)}%`;
      }
    }

    function setActiveIndex(idx, showTooltip) {
      if (idx === activeIdx && (!tooltip.hidden === showTooltip)) return;
      activeIdx = idx;
      const hasActive = idx >= 0 && idx < n;
      barsGroup.classList.toggle('hc-bar-dim', hasActive);
      barEls.forEach((bar, i) => bar.classList.toggle('is-active', i === idx));

      if (hasActive) {
        const d = series[idx];
        const x = cx(idx);
        crosshair.setAttribute('x1', x.toFixed(1));
        crosshair.setAttribute('x2', x.toFixed(1));
        crosshair.setAttribute('visibility', 'visible');

        activeDotB7.setAttribute('cx', x.toFixed(1));
        activeDotB7.setAttribute('cy', yPos(d.b7).toFixed(1));
        activeDotB7.setAttribute('visibility', 'visible');

        activeDotB14.setAttribute('cx', x.toFixed(1));
        activeDotB14.setAttribute('cy', yPos(d.b14).toFixed(1));
        activeDotB14.setAttribute('visibility', 'visible');

        if (showTooltip) updateTooltip(idx);
      } else {
        crosshair.setAttribute('visibility', 'hidden');
        activeDotB7.setAttribute('visibility', 'hidden');
        activeDotB14.setAttribute('visibility', 'hidden');
        tooltip.hidden = true;
      }

      /* Sync highlight to history table */
      const activeDate = hasActive ? series[idx].date : '';
      rows.forEach(row => {
        row.classList.toggle('is-linked-active', Boolean(activeDate) && row.dataset.historyDate === activeDate);
      });
    }

    chartStage.addEventListener('mouseleave', () => setActiveIndex(-1, false));
    chartStage.addEventListener('focusout', e => {
      if (!chartStage.contains(e.relatedTarget)) setActiveIndex(-1, false);
    });

    /* Table row hover/focus syncs back to chart */
    series.forEach((d, i) => {
      const row = rowByDate.get(d.date);
      if (!row) return;
      row.addEventListener('mouseenter', () => setActiveIndex(i, true));
      row.addEventListener('focus', () => setActiveIndex(i, true));
      row.addEventListener('mouseleave', () => setActiveIndex(-1, false));
      row.addEventListener('blur', () => setActiveIndex(-1, false));
    });
  }

  initFacts();
  initArticlesUI();
  initHistoryUI();
})();
