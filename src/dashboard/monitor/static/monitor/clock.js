(() => {
  const clock = document.getElementById('live-clock');
  if (!clock) return;

  const formatter = new Intl.DateTimeFormat('id-ID', {
    timeZone: 'Asia/Jakarta',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  });

  function updateClock() {
    const now = new Date();
    clock.textContent = formatter.format(now).replace(/\./g, ':');
    clock.dateTime = now.toISOString();
  }

  updateClock();
  setInterval(updateClock, 1000);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) updateClock();
  });
})();
