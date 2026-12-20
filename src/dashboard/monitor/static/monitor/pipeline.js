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
  let timerId = null;
  let liveAuto = true;
  let intervalMs = 5000;

  const initialToggle = main.querySelector('[data-live-toggle]');
  const initialInterval = main.querySelector('[data-live-interval]');
  if (initialToggle && initialToggle.dataset && initialToggle.dataset.liveAuto === 'false') {
    liveAuto = false;
  }
  if (initialInterval && initialInterval.value !== undefined) {
    const parsed = Number.parseInt(initialInterval.value, 10);
    if (!Number.isNaN(parsed)) intervalMs = parsed;
    if (intervalMs === 0) liveAuto = false;
  }

  function syncLiveControls() {
    const toggle = main.querySelector('[data-live-toggle]');
    const select = main.querySelector('[data-live-interval]');
    const stateLabel = main.querySelector('[data-live-state-label]');
    const dot = main.querySelector('.live-dot');
    const active = liveAuto && intervalMs > 0;

    if (toggle && toggle.dataset) {
      toggle.dataset.liveAuto = active ? 'true' : 'false';
      if (typeof toggle.setAttribute === 'function') {
        toggle.setAttribute('aria-pressed', active ? 'true' : 'false');
      }
      toggle.textContent = active ? 'Jeda Live' : 'Aktifkan Live';
    }
    if (select && select.value !== undefined) {
      select.value = String(intervalMs);
    }
    if (stateLabel && stateLabel.tagName !== undefined) {
      stateLabel.textContent = active ? 'LIVE AUTO-SYNC' : 'LIVE PAUSED';
    }
    if (dot && dot.classList && typeof dot.classList.toggle === 'function') {
      dot.classList.toggle('is-paused', !active);
    }
  }

  function captureOpenRunIds() {
    if (typeof main.querySelectorAll !== 'function') return new Set();
    const ids = new Set();
    for (const el of main.querySelectorAll('details.run-details[open]')) {
      const id = el.dataset && el.dataset.runId;
      if (id) ids.add(id);
    }
    return ids;
  }

  function restoreOpenRunIds(ids) {
    if (!ids || ids.size === 0 || typeof main.querySelectorAll !== 'function') return;
    for (const el of main.querySelectorAll('details.run-details')) {
      const id = el.dataset && el.dataset.runId;
      if (id && ids.has(id)) el.setAttribute('open', '');
    }
  }

  function stopPolling() {
    if (timerId !== null && typeof clearInterval === 'function') {
      clearInterval(timerId);
      timerId = null;
    }
  }

  function startPolling() {
    stopPolling();
    if (!liveAuto || intervalMs <= 0) return;
    if (typeof setInterval !== 'function') return;
    if (!main.querySelector('[data-live-toggle]')) return;
    timerId = setInterval(() => {
      if (pending) return;
      if (document.hidden === true || document.visibilityState === 'hidden') return;
      update(new URL(window.location.href), false, false, true);
    }, intervalMs);
  }

  async function update(url, push, fromHistory = false, silent = false) {
    pending?.abort();
    const request = new AbortController();
    pending = request;
    const openRunIds = captureOpenRunIds();

    if (!silent) {
      main.setAttribute('aria-busy', 'true');
      feedback.textContent = 'Memuat data pipeline…';
      feedback.hidden = false;
    }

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
      restoreOpenRunIds(openRunIds);
      syncLiveControls();
      window.dispatchEvent?.(new Event('monitor:fragment-updated'));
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
      if (!silent) {
        feedback.textContent = 'Filter pipeline gagal dimuat. Coba lagi.';
      }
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

  main.addEventListener('change', event => {
    const select = event.target.closest && event.target.closest('[data-live-interval]');
    if (!select) return;
    const parsed = Number.parseInt(select.value, 10);
    if (Number.isNaN(parsed)) return;
    intervalMs = parsed;
    liveAuto = intervalMs > 0;
    syncLiveControls();
    startPolling();
  });

  main.addEventListener('click', event => {
    const liveToggle = event.target.closest('[data-live-toggle]');
    if (liveToggle) {
      event.preventDefault();
      if (liveAuto && intervalMs > 0) {
        liveAuto = false;
      } else {
        if (intervalMs <= 0) intervalMs = 5000;
        liveAuto = true;
      }
      syncLiveControls();
      startPolling();
      return;
    }
    const stageChip = event.target.closest('a.stage-chip');
    if (stageChip) {
      event.preventDefault();
      update(new URL(stageChip.href), true);
      return;
    }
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
  if (typeof document.addEventListener === 'function') {
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && liveAuto && intervalMs > 0 && !pending) {
        update(new URL(window.location.href), false, false, true);
      }
    });
  }

  syncLiveControls();
  startPolling();
})();
