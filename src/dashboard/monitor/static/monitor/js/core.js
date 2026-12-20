/* Shared shell behaviour: header scroll progress, fragment-update plumbing. */
(() => {
  const root = document.documentElement;
  let ticking = false;
  function onScroll() {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(() => {
      const max = root.scrollHeight - root.clientHeight;
      root.style.setProperty('--scroll-progress', max > 0 ? Math.min(1, window.scrollY / max).toFixed(3) : '0');
      ticking = false;
    });
  }
  window.addEventListener('scroll', onScroll, { passive: true });
  onScroll();

  /* Reduced-motion helper for modules. */
  window.monitorReducedMotion = () => window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* Count-up animation for [data-countup] numbers (final text is always the server value). */
  function countUp(root = document) {
    if (window.monitorReducedMotion()) return;
    root.querySelectorAll('[data-countup]').forEach(el => {
      if (el.dataset.counted) return;
      el.dataset.counted = '1';
      const final = el.textContent.trim();
      const target = Number(final.replace(/[^\d.-]/g, ''));
      if (!Number.isFinite(target) || !/^\d[\d.,]*$/.test(final)) return;
      const start = performance.now(), dur = 700;
      const tick = now => {
        const p = Math.min(1, Math.max(0, (now - start) / dur));
        const eased = 1 - Math.pow(1 - p, 3);
        el.textContent = p < 1 ? Math.round(target * eased).toLocaleString('id-ID') : final;
        if (p < 1) requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    });
  }
  window.monitorCountUp = countUp;
  countUp();
  window.addEventListener('monitor:fragment-updated', () => countUp());
})();
