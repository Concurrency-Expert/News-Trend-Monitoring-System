/* Pipeline DAG Monitor — progressive UI enhancements.
   Event-delegated on <main> and re-initialized on `monitor:fragment-updated`
   so all interactive state survives live polling fragment swaps. */
(() => {
  const main = document.querySelector('main');
  if (!main) return;

  const STREAM_LIMIT = 6;
  const state = {
    streamExpanded: false,
    openStages: new Set(),
    quickStatus: '',
    quickTrigger: '',
  };

  function parseDurationSeconds(text) {
    const raw = String(text || '').trim().toLowerCase().replace(',', '.');
    if (!raw || raw === '—' || raw === '-') return null;
    let total = 0;
    let matched = false;
    const hr = raw.match(/(\d+(?:\.\d+)?)\s*jam/);
    if (hr) { total += Number.parseFloat(hr[1]) * 3600; matched = true; }
    const mn = raw.match(/(\d+(?:\.\d+)?)\s*mnt/);
    if (mn) { total += Number.parseFloat(mn[1]) * 60; matched = true; }
    const sc = raw.match(/(\d+(?:\.\d+)?)\s*dtk/);
    if (sc) { total += Number.parseFloat(sc[1]); matched = true; }
    return matched && Number.isFinite(total) ? total : null;
  }

  function applyStreamCollapse() {
    const list = main.querySelector('[data-trace-list]');
    const wrap = main.querySelector('[data-stream-toggle-wrap]');
    if (!list || !wrap) return;
    const items = list.querySelectorAll('.trace-card');
    const total = items.length;
    if (total <= STREAM_LIMIT) {
      items.forEach(item => { item.hidden = false; });
      wrap.hidden = true;
      wrap.replaceChildren();
      return;
    }

    items.forEach((item, idx) => {
      item.hidden = !state.streamExpanded && idx >= STREAM_LIMIT;
    });

    let btn = wrap.querySelector('[data-stream-toggle]');
    if (!btn) {
      btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn';
      btn.dataset.streamToggle = '1';
      btn.setAttribute('aria-controls', list.id || 'trace-stream-list');
      wrap.replaceChildren(btn);
    }
    btn.setAttribute('aria-expanded', state.streamExpanded ? 'true' : 'false');
    btn.textContent = state.streamExpanded
      ? 'Tampilkan lebih sedikit'
      : `Tampilkan semua (${total})`;
    wrap.hidden = false;
  }

  function restoreMedallionState() {
    const detailsList = main.querySelectorAll('details.medallion-step[data-stage-code]');
    detailsList.forEach(el => {
      const code = el.dataset.stageCode;
      if (code && state.openStages.has(code)) {
        el.open = true;
      }
    });
  }

  function enhanceDurationBars() {
    const rows = Array.from(main.querySelectorAll('[data-run-row]'));
    if (!rows.length) return;
    let maxSec = 0;
    const parsed = rows.map(row => {
      const sec = parseDurationSeconds(row.dataset.durationText);
      if (sec !== null && sec > maxSec) maxSec = sec;
      return sec;
    });
    if (maxSec <= 0) return;

    rows.forEach((row, idx) => {
      const sec = parsed[idx];
      const track = row.querySelector('[data-duration-bar]');
      const fill = track ? track.querySelector('.duration-bar-fill') : null;
      if (!track || !fill) return;
      if (sec === null || sec <= 0) {
        track.hidden = true;
        return;
      }
      const ratio = Math.max(0.06, Math.min(1, sec / maxSec));
      fill.style.transform = `scaleX(${ratio.toFixed(3)})`;
      track.hidden = false;
    });
  }

  function revealCopyButtons() {
    main.querySelectorAll('[data-copy-run-id]').forEach(btn => {
      btn.hidden = false;
    });
  }

  function setChipLabel(btn, baseLabel, count) {
    let badge = btn.querySelector('.count');
    if (!badge) {
      btn.textContent = `${baseLabel} `;
      badge = document.createElement('span');
      badge.className = 'count';
      btn.append(badge);
    }
    badge.textContent = String(count);
  }

  function applyQuickFilters() {
    const toolbar = main.querySelector('[data-runs-toolbar]');
    const rows = Array.from(main.querySelectorAll('[data-run-row]'));
    if (!toolbar || !rows.length) return;

    const statusCounts = { '': rows.length, success: 0, failed: 0, running: 0 };
    const triggerCounts = { '': rows.length, airflow: 0, scheduler: 0, manual: 0 };

    rows.forEach(row => {
      const st = (row.dataset.runStatus || '').toLowerCase();
      const tr = (row.dataset.runTrigger || '').toLowerCase();
      if (st in statusCounts) statusCounts[st] += 1;
      if (tr in triggerCounts) triggerCounts[tr] += 1;
    });

    const statusLabels = { '': 'Semua', success: 'Berhasil', failed: 'Gagal', running: 'Berjalan' };
    toolbar.querySelectorAll('[data-quick-status]').forEach(btn => {
      const val = btn.dataset.quickStatus || '';
      btn.setAttribute('aria-pressed', val === state.quickStatus ? 'true' : 'false');
      if (val in statusLabels) {
        setChipLabel(btn, statusLabels[val], statusCounts[val] ?? 0);
      }
    });

    const triggerLabels = { '': 'Semua', airflow: 'airflow', scheduler: 'scheduler', manual: 'manual' };
    toolbar.querySelectorAll('[data-quick-trigger]').forEach(btn => {
      const val = btn.dataset.quickTrigger || '';
      btn.setAttribute('aria-pressed', val === state.quickTrigger ? 'true' : 'false');
      if (val in triggerLabels) {
        setChipLabel(btn, triggerLabels[val], triggerCounts[val] ?? 0);
      }
    });

    let visible = 0;
    rows.forEach(row => {
      const st = (row.dataset.runStatus || '').toLowerCase();
      const tr = (row.dataset.runTrigger || '').toLowerCase();
      const match =
        (!state.quickStatus || st === state.quickStatus) &&
        (!state.quickTrigger || tr === state.quickTrigger);
      row.hidden = !match;
      if (match) visible += 1;
    });

    const emptyRow = main.querySelector('[data-runs-empty-quick]');
    if (emptyRow) emptyRow.hidden = visible > 0;

    const countEl = main.querySelector('[data-runs-count]');
    if (countEl) {
      countEl.textContent = (state.quickStatus || state.quickTrigger)
        ? `Menampilkan ${visible} dari ${rows.length} baris`
        : `${rows.length} baris ditampilkan`;
    }

    toolbar.hidden = false;
  }

  async function copyText(text) {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch (_) {
        // Fallback below
      }
    }
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.append(ta);
      ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      return ok;
    } catch (_) {
      return false;
    }
  }

  function enhance() {
    if (!main.querySelector('form.pipeline-filters')) return;
    applyStreamCollapse();
    restoreMedallionState();
    enhanceDurationBars();
    revealCopyButtons();
    applyQuickFilters();
  }

  /* Event delegation on <main> */
  main.addEventListener('click', event => {
    const streamBtn = event.target.closest('[data-stream-toggle]');
    if (streamBtn) {
      event.preventDefault();
      state.streamExpanded = !state.streamExpanded;
      applyStreamCollapse();
      return;
    }

    const statusChip = event.target.closest('[data-quick-status]');
    if (statusChip) {
      event.preventDefault();
      state.quickStatus = statusChip.dataset.quickStatus || '';
      applyQuickFilters();
      return;
    }

    const triggerChip = event.target.closest('[data-quick-trigger]');
    if (triggerChip) {
      event.preventDefault();
      state.quickTrigger = triggerChip.dataset.quickTrigger || '';
      applyQuickFilters();
      return;
    }

    const copyBtn = event.target.closest('[data-copy-run-id]');
    if (copyBtn) {
      event.preventDefault();
      const runId = copyBtn.dataset.copyRunId || '';
      if (!runId) return;
      copyText(runId).then(ok => {
        const live = main.querySelector('[data-copy-live]');
        if (!ok) {
          if (live) live.textContent = 'Gagal menyalin Run ID.';
          return;
        }
        const prev = copyBtn.dataset.origLabel || copyBtn.textContent;
        copyBtn.dataset.origLabel = prev;
        copyBtn.textContent = 'Disalin';
        copyBtn.classList.add('is-copied');
        if (live) live.textContent = `Run ID ${runId} disalin ke papan klip.`;
        window.clearTimeout(copyBtn._copyTimer);
        copyBtn._copyTimer = window.setTimeout(() => {
          copyBtn.textContent = copyBtn.dataset.origLabel || 'Salin ID';
          copyBtn.classList.remove('is-copied');
          if (live) live.textContent = '';
        }, 1600);
      });
      return;
    }

    const reset = event.target.closest('a.reset-link');
    if (reset) {
      state.quickStatus = '';
      state.quickTrigger = '';
      state.streamExpanded = false;
    }
  });

  /* Capture non-bubbling `toggle` event on Medallion disclosures */
  main.addEventListener('toggle', event => {
    const target = event.target;
    if (!target || !target.matches || !target.matches('details.medallion-step[data-stage-code]')) return;
    const code = target.dataset.stageCode;
    if (!code) return;
    if (target.open) state.openStages.add(code);
    else state.openStages.delete(code);
  }, true);

  /* Arrow-key roving focus across Medallion stage summaries */
  main.addEventListener('keydown', event => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    const summary = event.target.closest && event.target.closest('details.medallion-step > summary');
    if (!summary) return;
    const summaries = Array.from(main.querySelectorAll('details.medallion-step > summary'));
    const idx = summaries.indexOf(summary);
    if (idx === -1 || summaries.length < 2) return;
    event.preventDefault();
    const nextIdx = event.key === 'ArrowRight'
      ? (idx + 1) % summaries.length
      : (idx - 1 + summaries.length) % summaries.length;
    summaries[nextIdx].focus();
  });

  window.addEventListener('monitor:fragment-updated', enhance);
  enhance();
})();
