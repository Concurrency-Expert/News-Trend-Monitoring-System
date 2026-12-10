(() => {
  const root = document.documentElement;
  const buttons = [...document.querySelectorAll('[data-theme-option]')];
  const system = window.matchMedia('(prefers-color-scheme: dark)');
  const options = new Set(['light', 'dark', 'system']);

  function apply(theme, save) {
    const selected = options.has(theme) ? theme : 'system';
    root.dataset.theme = selected;
    buttons.forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.themeOption === selected));
    });
    if (save) {
      try { localStorage.setItem('news-monitor-theme', selected); } catch (_) { /* Storage may be disabled. */ }
    }
    window.dispatchEvent(new Event('news-monitor-theme-change'));
  }

  buttons.forEach(button => button.addEventListener('click', () => apply(button.dataset.themeOption, true)));
  system.addEventListener('change', () => {
    if (root.dataset.theme === 'system') window.dispatchEvent(new Event('news-monitor-theme-change'));
  });
  apply(root.dataset.theme, false);
})();
