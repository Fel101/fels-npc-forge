// "Use my own picture…" under the portrait: a finished picture from this computer becomes the portrait as it is
// (npcgen/jobs.py use_uploaded_picture). Not the photo under Who, which a picture model redraws in the chosen style.
import { btn, h } from './core.js';

const MAX_PICTURE = 16_000_000;                                // (npcgen/api/serving.py MAX_PICTURE_BODY)
export const PICTURE_TYPES = 'image/png,image/jpeg,image/webp';

/** Send the picture; resolves to the character with it as the portrait. */
export async function sendPortrait(id, file, ai) {
  let response;
  try {
    response = await fetch(`/api/npcs/${id}/portrait-upload?name=${encodeURIComponent(file.name)}${ai ? '&ai=1' : ''}`,
      { method: 'POST', headers: { 'Content-Type': 'application/x-npcforge-picture' }, body: file });
  } catch { throw new Error('Cannot reach the NPC server. Is it still running?'); }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `The server reported an error (code ${response.status}) and gave no details.`);
  return data;
}

/** Show the chosen file and ask whether AI made it. `use(ai)` makes it the portrait; the window stays open, with the
 * reason, when that fails. */
export function askAboutPicture(file, { replaces, use }) {
  if (file.size > MAX_PICTURE)
    throw new Error(`${file.name} is ${Math.ceil(file.size / 1e6)} MB and the most that can be sent here is ${MAX_PICTURE / 1e6} MB. Save a smaller copy and choose that one.`);
  const url = URL.createObjectURL(file);
  const ai = h('input', { type: 'checkbox', id: 'ownPictureAi' });
  const error = h('p', { role: 'alert', hidden: true });
  let working = false;
  const cancel = btn('Cancel', null, () => dialog.close(), { cls: 'ghost' });
  const accept = btn('Use this picture', 'upload', async () => {
    working = accept.disabled = cancel.disabled = true;
    error.hidden = true;
    try {
      await use(ai.checked);
      dialog.close();
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    } finally {
      working = accept.disabled = cancel.disabled = false;
    }
  }, { cls: 'primary' });
  const dialog = h('dialog', { class: 'about own-picture', 'aria-labelledby': 'ownPictureTitle',
    oncancel: event => { if (working) event.preventDefault(); }, onclose: () => { URL.revokeObjectURL(url); dialog.remove(); } },
    h('div', { class: 'about-body' },
      h('div', { class: 'about-head' }, h('h2', { id: 'ownPictureTitle', class: 'grow' }, 'Use this as the portrait?')),
      h('img', { src: url, alt: 'The picture you chose' }),
      h('p', {}, 'It becomes the portrait just as it is, and stays on this computer. Expressions and the full body can be drawn from it.'),
      replaces ? h('p', { class: 'hint' }, 'The portrait it replaces is kept under Earlier versions. What was made from that one is marked outdated.') : null,
      h('label', { class: 'check' }, ai, h('span', {}, 'This picture was made with AI')),
      h('p', { class: 'hint' }, 'This is written into the files and character cards it goes into.'),
      error, h('div', { class: 'actions' }, accept, cancel)));
  document.body.append(dialog);
  dialog.showModal();
}
