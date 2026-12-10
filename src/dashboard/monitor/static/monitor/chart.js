(() => {
  let teardown = () => {};
  window.renderNewsVolumeChart = () => {
    teardown();
    const canvas = document.getElementById('volume-chart');
    const data = document.getElementById('chart-data');
    if (!canvas || !data) return;
    const rows = JSON.parse(data.textContent);
    const labels = document.getElementById('chart-labels');
    const tooltip = document.getElementById('chart-tooltip');
    labels.replaceChildren(...rows.map(row => {
      const label = document.createElement('span');
      label.textContent = row.date.slice(5);
      return label;
    }));
    let points = [];
    let activeIndex = -1;
    function palette(name) {
      return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    }
    function draw() {
      const width = canvas.clientWidth;
      const height = canvas.clientHeight;
      if (!width || !height) return;
      const ratio = window.devicePixelRatio || 1;
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
      const ctx = canvas.getContext('2d');
      ctx.scale(ratio, ratio);
      const left = width < 500 ? 38 : 49;
      const right = 12;
      const top = 16;
      const bottom = 12;
      const max = Math.max(4, Math.ceil(Math.max(0, ...rows.map(row => row.count)) / 4) * 4);
      const x = index => left + index * (width - left - right) / Math.max(1, rows.length - 1);
      const y = count => height - bottom - count / max * (height - top - bottom);
      ctx.font = '11px Inter, Segoe UI, sans-serif';
      ctx.textAlign = 'right';
      for (let tick = 0; tick <= 4; tick++) {
        const count = max * tick / 4;
        const position = y(count);
        ctx.strokeStyle = palette('--chart-grid');
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(left, position);
        ctx.lineTo(width - right, position);
        ctx.stroke();
        ctx.fillStyle = palette('--muted-light');
        ctx.fillText(String(count), left - 9, position + 4);
      }
      points = rows.map((row, index) => ({ x: x(index), y: y(row.count) }));
      if (!points.length) return;
      const fill = ctx.createLinearGradient(0, top, 0, height);
      fill.addColorStop(0, palette('--chart-fill'));
      fill.addColorStop(1, 'transparent');
      ctx.beginPath();
      points.forEach((point, index) => index ? ctx.lineTo(point.x, point.y) : ctx.moveTo(point.x, point.y));
      ctx.lineTo(points.at(-1).x, height - bottom);
      ctx.lineTo(points[0].x, height - bottom);
      ctx.closePath();
      ctx.fillStyle = fill;
      ctx.fill();
      ctx.beginPath();
      points.forEach((point, index) => index ? ctx.lineTo(point.x, point.y) : ctx.moveTo(point.x, point.y));
      ctx.strokeStyle = palette('--teal');
      ctx.lineWidth = 3;
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      ctx.stroke();
      points.forEach((point, index) => {
        ctx.beginPath();
        ctx.arc(point.x, point.y, index === activeIndex ? 6 : 4, 0, Math.PI * 2);
        ctx.fillStyle = palette('--surface');
        ctx.fill();
        ctx.strokeStyle = palette('--teal-strong');
        ctx.lineWidth = 2.5;
        ctx.stroke();
      });
    }
    function show(index) {
      if (!rows.length) return;
      activeIndex = Math.max(0, Math.min(index, rows.length - 1));
      const point = points[activeIndex];
      if (!point) return;
      tooltip.textContent = `${rows[activeIndex].date} · ${rows[activeIndex].count} artikel`;
      tooltip.style.left = `${Math.max(58, Math.min(point.x, canvas.clientWidth - 58))}px`;
      tooltip.style.top = `${Math.max(48, point.y)}px`;
      tooltip.hidden = false;
      draw();
    }
    function hide() {
      activeIndex = -1;
      tooltip.hidden = true;
      draw();
    }
    canvas.addEventListener('pointermove', event => {
      if (!points.length) return;
      const rect = canvas.getBoundingClientRect();
      let closest = 0;
      points.forEach((point, index) => {
        if (Math.abs(point.x - (event.clientX - rect.left)) < Math.abs(points[closest].x - (event.clientX - rect.left))) closest = index;
      });
      show(closest);
    });
    canvas.addEventListener('pointerleave', hide);
    canvas.addEventListener('blur', hide);
    canvas.addEventListener('keydown', event => {
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
      event.preventDefault();
      show(activeIndex < 0 ? 0 : activeIndex + (event.key === 'ArrowRight' ? 1 : -1));
    });
    let observer;
    if ('ResizeObserver' in window) {
      observer = new ResizeObserver(draw);
      observer.observe(canvas);
    } else window.addEventListener('resize', draw);
    window.addEventListener('news-monitor-theme-change', draw);
    teardown = () => {
      observer?.disconnect();
      window.removeEventListener('resize', draw);
      window.removeEventListener('news-monitor-theme-change', draw);
    };
    draw();
  };
  window.renderNewsVolumeChart();
})();
