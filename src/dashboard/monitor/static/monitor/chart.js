(() => {
  let teardown = () => {};
  let chartMode = 'area';

  try {
    const saved = sessionStorage.getItem('news-monitor-chart-mode');
    if (saved === 'area' || saved === 'bar') chartMode = saved;
  } catch (_) {}

  function formatDateId(iso) {
    if (!iso) return '';
    const d = new Date(`${iso}T00:00:00Z`);
    if (Number.isNaN(d.getTime())) return iso;
    try {
      return new Intl.DateTimeFormat('id-ID', {
        weekday: 'short', day: '2-digit', month: 'short', year: 'numeric', timeZone: 'UTC',
      }).format(d);
    } catch (_) {
      return iso;
    }
  }

  function formatNumId(n) {
    try { return new Intl.NumberFormat('id-ID').format(n); }
    catch (_) { return String(n); }
  }

  function selectDateAndSubmit(isoDate) {
    const form = document.querySelector('form.filters');
    if (!form || !isoDate) return;
    const input = form.querySelector('input[name="date"]');
    if (!input) return;
    input.value = isoDate;
    if (typeof form.requestSubmit === 'function') {
      form.requestSubmit();
    } else {
      form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    }
  }

  function getSelectedDay(canvas) {
    if (canvas && canvas.dataset.selectedDay) return canvas.dataset.selectedDay;
    const input = document.querySelector('form.filters input[name="date"]');
    if (input && input.value) return input.value;
    const frag = document.getElementById('overview-fragment');
    if (frag && frag.dataset.day) return frag.dataset.day;
    return '';
  }

  function syncModeButtons() {
    document.querySelectorAll('[data-chart-mode]').forEach(btn => {
      btn.setAttribute('aria-pressed', btn.dataset.chartMode === chartMode ? 'true' : 'false');
    });
  }

  window.setNewsVolumeChartMode = mode => {
    if (mode !== 'area' && mode !== 'bar') return;
    chartMode = mode;
    try { sessionStorage.setItem('news-monitor-chart-mode', mode); } catch (_) {}
    syncModeButtons();
    window.renderNewsVolumeChart?.();
  };

  window.getNewsVolumeChartMode = () => chartMode;

  window.renderNewsVolumeChart = () => {
    teardown();
    syncModeButtons();

    const canvas = document.getElementById('volume-chart');
    const data = document.getElementById('chart-data');
    if (!canvas || !data) return;

    let rows = [];
    try { rows = JSON.parse(data.textContent) || []; } catch (_) { rows = []; }
    const labels = document.getElementById('chart-labels');
    const tooltip = document.getElementById('chart-tooltip');
    const selectedDay = getSelectedDay(canvas);

    if (labels) {
      labels.replaceChildren(...rows.map(row => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.textContent = (row.date || '').slice(5);
        btn.setAttribute('aria-label', `Filter tanggal ${formatDateId(row.date)} (${row.count} artikel)`);
        if (row.date && row.date === selectedDay) {
          btn.className = 'is-selected';
          btn.setAttribute('aria-current', 'date');
        }
        btn.addEventListener('click', () => selectDateAndSubmit(row.date));
        return btn;
      }));
    }

    let points = [];
    let activeIndex = -1;

    function palette(name, fallback) {
      const val = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
      return val || fallback;
    }

    function draw() {
      const width = canvas.clientWidth;
      const height = canvas.clientHeight;
      if (!width || !height) return;
      const ratio = window.devicePixelRatio || 1;
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
      const ctx = canvas.getContext('2d');
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);

      const left = width < 500 ? 38 : 49;
      const right = 12;
      const top = 18;
      const bottom = 12;
      const plotW = Math.max(1, width - left - right);
      const plotH = Math.max(1, height - top - bottom);
      const rawMax = Math.max(0, ...rows.map(row => Number(row.count) || 0));
      const rawStep = Math.max(1, rawMax) / 4;
      const mag = Math.pow(10, Math.floor(Math.log10(rawStep)));
      const norm = rawStep / mag;
      const stepVal = norm <= 1 ? 1 * mag : norm <= 2 ? 2 * mag : norm <= 4 ? 4 * mag : norm <= 5 ? 5 * mag : 10 * mag;
      const max = Math.max(4, Math.ceil(rawMax / stepVal) * stepVal);
      const step = rows.length > 1 ? plotW / rows.length : plotW;

      const xForIndex = index => {
        if (chartMode === 'bar') return left + step * index + step / 2;
        if (rows.length <= 1) return left + plotW / 2;
        return left + index * plotW / (rows.length - 1);
      };
      const yForCount = count => height - bottom - (count / max) * plotH;

      const gridColor = palette('--viz-grid', '#dfd8c8');
      const mutedColor = palette('--muted', '#5d574b');
      const accentColor = palette('--viz-1', '#b3321c');
      const lineColor = palette('--viz-2', '#3d372e');
      const inkColor = palette('--ink', '#17140f');
      const surfaceColor = palette('--surface', '#fbf9f3');
      const monoFont = palette('--font-mono', 'ui-monospace, monospace');

      // Y-axis ticks & grid
      ctx.font = `11px ${monoFont}`;
      ctx.textAlign = 'right';
      ctx.textBaseline = 'middle';
      for (let count = 0; count <= max; count += stepVal) {
        const pos = Math.round(yForCount(count)) + 0.5;
        ctx.strokeStyle = count === 0 ? palette('--line-strong', inkColor) : gridColor;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(left, pos);
        ctx.lineTo(width - right, pos);
        ctx.stroke();
        ctx.fillStyle = mutedColor;
        ctx.fillText(formatNumId(count), left - 9, pos);
      }

      if (!rows.length) return;
      points = rows.map((row, index) => ({
        x: xForIndex(index),
        y: yForCount(Number(row.count) || 0),
        date: row.date,
        count: Number(row.count) || 0,
        selected: Boolean(row.date && row.date === selectedDay),
      }));

      // Vertical crosshair on hover/focus
      if (activeIndex >= 0 && points[activeIndex]) {
        const px = Math.round(points[activeIndex].x) + 0.5;
        ctx.save();
        ctx.strokeStyle = palette('--line-strong', inkColor);
        ctx.globalAlpha = 0.25;
        ctx.setLineDash([4, 4]);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(px, top);
        ctx.lineTo(px, height - bottom);
        ctx.stroke();
        ctx.restore();
      }

      if (chartMode === 'bar') {
        const barW = Math.max(10, Math.min(44, step * 0.56));
        points.forEach((pt, idx) => {
          const isActive = idx === activeIndex;
          const barH = Math.max(0, (height - bottom) - pt.y);
          const bx = pt.x - barW / 2;
          const by = pt.y;
          const r = Math.min(4, barW / 2, barH);
          ctx.beginPath();
          if (barH > 0) {
            ctx.moveTo(bx, height - bottom);
            ctx.lineTo(bx, by + r);
            ctx.quadraticCurveTo(bx, by, bx + r, by);
            ctx.lineTo(bx + barW - r, by);
            ctx.quadraticCurveTo(bx + barW, by, bx + barW, by + r);
            ctx.lineTo(bx + barW, height - bottom);
            ctx.closePath();
          }
          if (pt.selected) {
            ctx.fillStyle = accentColor;
          } else if (isActive) {
            ctx.fillStyle = inkColor;
          } else {
            ctx.fillStyle = palette('--viz-2', '#3d372e');
            ctx.globalAlpha = 0.65;
          }
          ctx.fill();
          ctx.globalAlpha = 1;
          if (pt.selected || isActive) {
            ctx.fillStyle = pt.selected ? accentColor : inkColor;
            ctx.textAlign = 'center';
            ctx.textBaseline = 'bottom';
            ctx.font = `600 11px ${monoFont}`;
            ctx.fillText(formatNumId(pt.count), pt.x, Math.max(top, by - 4));
          }
        });
      } else {
        // Calm warm area fill
        const isDark = document.documentElement.dataset.theme === 'dark' ||
          (document.documentElement.dataset.theme !== 'light' && window.matchMedia?.('(prefers-color-scheme: dark)').matches);
        const fill = ctx.createLinearGradient(0, top, 0, height - bottom);
        fill.addColorStop(0, isDark ? 'rgba(242, 237, 226, .12)' : 'rgba(23, 20, 15, .09)');
        fill.addColorStop(1, 'transparent');
        ctx.beginPath();
        points.forEach((pt, idx) => idx ? ctx.lineTo(pt.x, pt.y) : ctx.moveTo(pt.x, pt.y));
        ctx.lineTo(points.at(-1).x, height - bottom);
        ctx.lineTo(points[0].x, height - bottom);
        ctx.closePath();
        ctx.fillStyle = fill;
        ctx.fill();

        // Editorial line stroke (selected point carries the accent)
        ctx.beginPath();
        points.forEach((pt, idx) => idx ? ctx.lineTo(pt.x, pt.y) : ctx.moveTo(pt.x, pt.y));
        ctx.strokeStyle = lineColor;
        ctx.lineWidth = 2;
        ctx.lineJoin = 'round';
        ctx.lineCap = 'round';
        ctx.stroke();

        // Points
        points.forEach((pt, idx) => {
          const isActive = idx === activeIndex;
          if (pt.selected) {
            ctx.beginPath();
            ctx.arc(pt.x, pt.y, isActive ? 10 : 8, 0, Math.PI * 2);
            ctx.fillStyle = palette('--viz-fill', 'rgba(179, 50, 28, .12)');
            ctx.fill();
          }
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, isActive ? 5.5 : pt.selected ? 5 : 3.5, 0, Math.PI * 2);
          ctx.fillStyle = pt.selected ? accentColor : surfaceColor;
          ctx.fill();
          ctx.strokeStyle = pt.selected ? accentColor : lineColor;
          ctx.lineWidth = isActive ? 2.5 : 1.75;
          ctx.stroke();
        });
      }
    }

    function show(index) {
      if (!rows.length || !tooltip) return;
      activeIndex = Math.max(0, Math.min(index, rows.length - 1));
      const point = points[activeIndex];
      if (!point) return;

      const dateEl = document.createElement('strong');
      dateEl.textContent = `${formatDateId(rows[activeIndex].date)} · ${formatNumId(rows[activeIndex].count)} artikel`;
      const hintEl = document.createElement('small');
      hintEl.textContent = rows[activeIndex].date === selectedDay ? 'Tanggal aktif saat ini' : 'Klik untuk memfilter tanggal ini';
      tooltip.replaceChildren(dateEl, hintEl);

      const maxLeft = Math.max(90, canvas.clientWidth - 90);
      tooltip.style.left = `${Math.max(90, Math.min(point.x, maxLeft))}px`;
      tooltip.style.top = `${Math.max(56, point.y)}px`;
      tooltip.hidden = false;
      draw();
    }

    function hide() {
      activeIndex = -1;
      if (tooltip) tooltip.hidden = true;
      draw();
    }

    function closestIndex(clientX) {
      const rect = canvas.getBoundingClientRect();
      const x = clientX - rect.left;
      let closest = 0;
      points.forEach((pt, idx) => {
        if (Math.abs(pt.x - x) < Math.abs(points[closest].x - x)) closest = idx;
      });
      return closest;
    }

    const onPointerMove = event => {
      if (!points.length) return;
      show(closestIndex(event.clientX));
    };

    const onClick = event => {
      if (!points.length) return;
      const idx = closestIndex(event.clientX);
      if (points[idx]?.date) selectDateAndSubmit(points[idx].date);
    };

    const onKeyDown = event => {
      if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        event.preventDefault();
        const delta = event.key === 'ArrowRight' ? 1 : -1;
        const startIdx = activeIndex < 0
          ? Math.max(0, points.findIndex(p => p.selected))
          : activeIndex;
        show(activeIndex < 0 ? startIdx : startIdx + delta);
      } else if ((event.key === 'Enter' || event.key === ' ') && activeIndex >= 0 && points[activeIndex]?.date) {
        event.preventDefault();
        selectDateAndSubmit(points[activeIndex].date);
      } else if (event.key === 'Escape') {
        hide();
      }
    };

    const onFocus = () => {
      if (!points.length) return;
      const selIdx = points.findIndex(p => p.selected);
      show(selIdx >= 0 ? selIdx : points.length - 1);
    };

    canvas.addEventListener('pointermove', onPointerMove);
    canvas.addEventListener('pointerleave', hide);
    canvas.addEventListener('click', onClick);
    canvas.addEventListener('focus', onFocus);
    canvas.addEventListener('blur', hide);
    canvas.addEventListener('keydown', onKeyDown);

    let observer;
    if ('ResizeObserver' in window) {
      observer = new ResizeObserver(draw);
      observer.observe(canvas);
    } else {
      window.addEventListener('resize', draw);
    }
    window.addEventListener('news-monitor-theme-change', draw);

    teardown = () => {
      canvas.removeEventListener('pointermove', onPointerMove);
      canvas.removeEventListener('pointerleave', hide);
      canvas.removeEventListener('click', onClick);
      canvas.removeEventListener('focus', onFocus);
      canvas.removeEventListener('blur', hide);
      canvas.removeEventListener('keydown', onKeyDown);
      observer?.disconnect();
      window.removeEventListener('resize', draw);
      window.removeEventListener('news-monitor-theme-change', draw);
    };

    draw();
  };

  window.renderNewsVolumeChart();
})();
