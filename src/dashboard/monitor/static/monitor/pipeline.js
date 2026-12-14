(() => {
  const main = document.querySelector('main');
  const headerDate = document.querySelector('.header-date');
  if (!main || !main.querySelector('form.pipeline-filters')) return;

  const feedback = document.createElement('p');
  feedback.className = 'filter-feedback';
  feedback.setAttribute('role', 'status');
  feedback.hidden = true;
  document.body.append(feedback);
  let pending;

  async function update(url, push, fromHistory = false) {
    pending?.abort();
    const request = new AbortController();
    pending = request;
    main.setAttribute('aria-busy', 'true');
    feedback.textContent = 'Memuat data pipeline…';
    feedback.hidden = false;

    try {
      const response = await fetch(url, {
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
        signal: request.signal,
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const page = new DOMParser().parseFromString(await response.text(), 'text/html');
      const fragment = page.getElementById('pipeline-fragment');
      if (!fragment) throw new Error('Respons filter pipeline tidak lengkap');
      if (pending !== request) return;

      main.replaceChildren(...fragment.childNodes);
      if (headerDate && fragment.dataset.dateLabel) {
        headerDate.textContent = fragment.dataset.dateLabel;
      }
      if (push) history.pushState({}, '', url);
      feedback.hidden = true;
    } catch (error) {
      if (error.name === 'AbortError' || pending !== request) return;
      if (fromHistory) {
        window.location.reload();
        return;
      }
      feedback.textContent = 'Filter pipeline gagal dimuat. Coba lagi.';
    } finally {
      if (pending === request) {
        pending = null;
        main.removeAttribute('aria-busy');
      }
    }
  }

  main.addEventListener('submit', event => {
    if (!event.target.matches('form.pipeline-filters')) return;
    event.preventDefault();
    const url = new URL(event.target.action || window.location.href);
    url.search = new URLSearchParams(new FormData(event.target)).toString();
    update(url, true);
  });

  main.addEventListener('click', event => {
    const refresh = event.target.closest('button.refresh-button');
    if (refresh) {
      event.preventDefault();
      update(new URL(window.location.href), false);
      return;
    }
    const reset = event.target.closest('a.reset-link');
    if (!reset) return;
    event.preventDefault();
    update(new URL(reset.href), true);
  });

  window.addEventListener('popstate', () => update(new URL(window.location.href), false, true));
})();
