// Theme: follow the device until the reader picks one. Loaded in <head>, so a saved choice does not flash.
const root = document.documentElement;
try { const saved = localStorage.getItem('theme'); if (saved) root.dataset.theme = saved } catch {}
document.addEventListener('click', e => {
  if (!e.target.closest('#theme')) return;
  const now = root.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  root.dataset.theme = now == 'dark' ? 'light' : 'dark';
  try { localStorage.setItem('theme', root.dataset.theme) } catch {}
});
