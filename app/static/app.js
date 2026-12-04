// loader while a page is opening
const L = () => document.getElementById('loader');
const show = () => L() && L().classList.add('on');
document.addEventListener('click', e => {
  const a = e.target.closest('a[href]');
  if (!a || e.defaultPrevented || e.button || e.ctrlKey || e.metaKey || e.shiftKey || a.target === '_blank') return;
  const h = a.getAttribute('href');
  if (h.startsWith('#') || a.hasAttribute('data-download') || /\.xlsx|\/file\/|\.pdf|backup|download/.test(h)) return;
  show();
});
document.addEventListener('submit', e => { if (!e.defaultPrevented && !e.target.hasAttribute('data-noload') && !/backup|download/.test(e.target.action)) show(); });
window.addEventListener('pageshow', () => L() && L().classList.remove('on'));

// alert badge, refreshed every 30 s (this does not keep an idle session alive on the chat page only when hidden)
const bell = document.getElementById('bellcount');
async function alerts() {
  if (!bell || document.hidden) return;
  try { const r = await fetch('/alerts.json', {headers: {'X-Background': '1'}}); const j = await r.json(); bell.textContent = j.n > 99 ? '99+' : j.n; bell.hidden = !j.n; } catch (e) {}
}
setInterval(alerts, 30000);

// chat
const box = document.getElementById('msgs');
if (box) {
  const form = document.getElementById('send'), input = form.body;
  const bottom = () => { box.scrollTop = box.scrollHeight; };
  bottom(); input.focus();
  setInterval(async () => {
    if (document.hidden) return;
    const near = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
    try {
      const r = await fetch(box.dataset.feed, {headers: {'X-Background': '1'}});
      if (!r.ok || r.redirected) return;
      const html = await r.text();
      if (html !== box.dataset.last) { box.dataset.last = html; box.innerHTML = html; if (near) bottom(); }
    } catch (e) {}
  }, 5000);
  input.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });
  document.querySelectorAll('[data-insert]').forEach(s => s.addEventListener('change', () => {
    if (s.value) { input.value += (input.value && !input.value.endsWith(' ') ? ' ' : '') + s.value + ' '; s.selectedIndex = 0; input.focus(); }
  }));
  form.file.addEventListener('change', () => { document.getElementById('fname').textContent = form.file.files[0]?.name || ''; });
}
