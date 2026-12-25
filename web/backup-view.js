// Back up the library (npcgen/backup.py): one ZIP with everything in it, in a folder the person chose, made while the app goes on.
import { $, api, btn, h, safe, toast } from './core.js';

const ACTIVE = new Set(['copying', 'checking', 'stopping']);
const VERB = { copying: 'Copying', checking: 'Checking what was written' };
const size = bytes => (bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round((bytes || 0) / 1e6))} MB`);
const view = { status: null, timer: null, busy: false };

/** "today at 19:55", "yesterday at 08:10", "12 days ago (12 Dec 2026)": how old a backup is. */
export function howLongAgo(made, now = new Date()) {
  const then = new Date(made); const day = date => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
  const days = Math.round((day(now) - day(then)) / 86400000);
  const clock = then.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
  if (days <= 0) return `today at ${clock}`;
  if (days === 1) return `yesterday at ${clock}`;
  return `${days} days ago (${then.toLocaleDateString(undefined, { dateStyle: 'medium' })})`;
}

export async function openBackup() {
  let dlg = $('#backup');
  if (!dlg) {
    dlg = h('dialog', { id: 'backup', class: 'about backup', 'aria-labelledby': 'backupTitle',
      onclick: event => { if (event.target === event.currentTarget) event.currentTarget.close(); } });
    document.body.append(dlg);
  }
  view.busy = false;
  dlg.replaceChildren(h('div', { class: 'about-body' }, h('h2', { id: 'backupTitle' }, 'Back up the library'), h('p', { class: 'hint' }, 'Looking at your library…')));
  if (!dlg.open) dlg.showModal();
  try { view.status = await api('GET', '/api/backup'); } catch (error) { dlg.close(); throw error; }
  paint();
  if (ACTIVE.has(view.status.run.state)) startPolling();
}

/** Do one thing with the server at a time, and draw what it answers. */
const act = work => safe(async () => {
  if (view.busy) return;
  view.busy = true; paint();
  try { view.status = { ...view.status, ...await work() }; } finally { view.busy = false; paint(); }
  if (ACTIVE.has(view.status.run.state)) startPolling();
});

const pick = act(() => {
  toast('The folder picker is open on this computer (it may be behind this window).');
  return api('POST', '/api/backup/folder', { pick: true });
});
const start = act(() => api('POST', '/api/backup', {}));
const stop = act(() => api('POST', '/api/backup/stop', {}));

function paint() {
  const dlg = $('#backup'); const status = view.status;
  if (!dlg || !status) return;
  const run = status.run; const active = ACTIVE.has(run.state);
  const typed = h('input', { type: 'text', placeholder: 'E:\\Backups', 'aria-label': 'Backup folder', value: status.folder || '' });
  const open = $('#backupHow', dlg)?.open;
  dlg.replaceChildren(h('div', { class: 'about-body' },
    h('h2', { id: 'backupTitle' }, 'Back up the library'),
    h('p', {}, `Puts everything in your library (about ${size(status.size)}) and your settings into one ZIP file: characters with their pictures, models and voices, items, creatures, scenes, cast packs and the trash.`),
    h('h3', {}, 'Where to'),
    status.folder ? h('p', { class: 'backup-folder' }, status.folder) : h('p', { class: 'hint' }, 'No folder chosen yet. Another drive or a USB stick is best: a copy beside the library is lost with it when the disk breaks.'),
    status.folder && !status.there ? h('p', { class: 'warn-text' }, 'This folder is not there now. If it is on another drive, connect that drive and open this window again, or choose another folder.') : null,
    status.same_drive ? h('p', { class: 'hint' }, 'This folder is on the same drive as your library. That helps against mistakes, but not when the drive breaks.') : null,
    h('div', { class: 'row wrap' }, btn(status.folder ? 'Choose another folder…' : 'Choose a folder…', '', pick, { cls: 'small', disabled: active || view.busy })),
    h('details', {}, h('summary', {}, 'Type the folder instead'), h('div', { class: 'row' }, typed,
      btn('Use this folder', '', act(() => api('POST', '/api/backup/folder', { folder: typed.value })), { cls: 'small', disabled: active || view.busy }))),
    status.there ? h('p', { class: 'hint', id: 'backupLast' }, status.last
      ? `Last backup here: ${howLongAgo(status.last.made)}, ${size(status.last.size)}. Older ones are never deleted for you.` : 'There is no backup in this folder yet.') : null,
    h('div', { id: 'backupRun', role: 'status', 'aria-live': 'polite' }, runLines(run)),
    h('details', { id: 'backupHow', open }, h('summary', {}, 'How to bring a backup back'),
      h('ol', {}, h('li', {}, 'Close NPC Forge.'), h('li', {}, 'Open the library folder: ', h('code', {}, status.library), '. Move anything in it that you want to keep somewhere else first.'),
        h('li', {}, 'Copy what is in the ZIP\'s ', h('code', {}, 'library'), ' folder into it.'), h('li', {}, 'Start NPC Forge.')),
      h('p', { class: 'hint' }, 'For one character, copy only its folder. The same steps are in the ZIP, in "Read me first.txt".'))),
  h('div', { class: 'row about-foot' }, h('span', { class: 'grow' }),
    btn('Close', '', () => dlg.close(), { cls: 'ghost' }),
    active ? btn('Stop', 'x', stop, { cls: 'danger', disabled: view.busy || run.state === 'stopping' })
      : btn('Back up now', 'save', start, { cls: 'primary', disabled: view.busy || !status.there })));
}

function runLines(run) {
  if (ACTIVE.has(run.state)) {
    const total = run.bytes_total || 1, done = Math.min(run.bytes_done || 0, total);
    return [h('progress', { max: total, value: done, 'aria-label': 'Backup progress' }),
      h('p', {}, run.state === 'stopping' ? 'Stopping…' : !run.bytes_total ? 'Looking at your library…' : `${VERB[run.state]}: ${size(done)} of ${size(total)}`),
      h('p', { class: 'hint' }, 'You can close this window and go on working.')];
  }
  if (run.state === 'done') return [h('p', { class: 'ok-text' }, `The backup is ready and checked: ${run.name} (${size(run.size)}, ${run.characters} character${run.characters === 1 ? '' : 's'}).`)];
  if (run.state === 'failed') return [h('p', { class: 'warn-text' }, run.message)];
  return run.state === 'stopped' ? [h('p', { class: 'hint' }, run.message)] : [];
}

/** Follow the backup. It goes on when the window is closed: a toast then says how it ended. */
function startPolling() {
  if (view.timer) return;
  const look = async () => {
    try { view.status.run = (await api('GET', '/api/backup?progress=1')).run; } catch { view.timer = setTimeout(look, 2000); return; }
    const run = view.status.run;
    if (ACTIVE.has(run.state)) {
      const box = $('#backupRun');
      if (box) box.replaceChildren(...runLines(run));
      view.timer = setTimeout(look, 500);
      return;
    }
    view.timer = null;
    if ($('#backup')?.open) { try { view.status = await api('GET', '/api/backup'); } catch { /* what is known stays */ } paint(); }
    else if (run.state === 'done') toast(`The backup is ready: ${run.name}`, 'ok');
    else if (run.state === 'failed') toast(run.message, 'error');
  };
  view.timer = setTimeout(look, 300);
}
