// The character open in Create, while it holds something the library does not have: when to ask before it is replaced, and
// keeping it when the page is reloaded. No view-specific rendering.
import { S, api, fullName, npcPayload } from './core.js';

const KEY = 'npcforge.unsaved.v1';

/** Note a change made by hand. A saved character then has unsaved changes; one that is not in the library yet remembers which
 *  fields were touched, so that rolling again (which is meant to replace the rest) asks only when it would lose them. */
export function markEdited(path) {
  if (S.draft?.id) S.dirty = true;
  else S.edited.add(path);
}

/** Note the open character as the library has it now, so that a save can tell what was changed here from what was changed
 *  somewhere else (another tab, an AI agent) in the meantime. */
export function rememberSaved() {
  S.base = S.draft?.id ? structuredClone({ sheet: npcPayload(S.draft), lines: S.draft.dialogue?.lines || null }) : null;
}

/** Save over the library's copy. Changes made somewhere else to other fields are kept; when both changed the same one, `ask`
 *  decides, and a no saves nothing (the error says what clashed). */
async function saveOver(path, body, ask) {
  try { return await api('PUT', path, body); } catch (error) {
    if (error.status !== 409) throw error;
    if (!ask(`${error.message} Save yours over it?`)) throw new Error(`${error.message} Nothing was saved.`);
    return api('PUT', path, { ...body, keep_mine: true });
  }
}
export const saveSheet = (npc, ask = confirm, extra = {}) => saveOver(`/api/npcs/${npc.id}`, { ...npcPayload(npc), was: S.base?.sheet, ...extra }, ask);
export const saveLines = (npc, ask = confirm) =>
  saveOver(`/api/npcs/${npc.id}/dialogue`, { dialogue: npc.dialogue, was: S.base?.lines || undefined }, ask);

/** What to ask before the open character is replaced, or null when nothing would be lost. `rolling`: by Roll again, which
 *  keeps the locked fields and is how a rolled character nobody touched is meant to be passed over. */
export function replaceQuestion({ rolling = false } = {}) {
  if (!S.draft) return null;
  if (S.draft.id) {
    if (!S.dirty && !S.dialogueDirty) return null;
    return rolling ? 'This NPC has unsaved changes. Roll a new one anyway?'
      : 'The NPC you are editing has unsaved changes. Open another anyway?';
  }
  if (!rolling) return `${fullName(S.draft)} is not saved to the library yet and would be lost. Open another character anyway?`;
  return [...S.edited].some(path => !S.locks.has(path))
    ? `You edited ${fullName(S.draft)} and have not saved. Rolling again replaces every field that is not locked. Roll anyway?` : null;
}

/** After a roll, only the edits behind a padlock are still on the sheet. */
export function keepLockedEdits() {
  S.edited = new Set([...S.edited].filter(path => S.locks.has(path)));
}

/** Put the unsaved character aside for this tab, or clear what was there when everything is saved. */
export function keepUnsaved(storage = sessionStorage) {
  try {
    const draft = S.draft;
    if (!draft || (draft.id && !S.dirty && !S.dialogueDirty)) return storage.removeItem(KEY);
    storage.setItem(KEY, JSON.stringify({
      // A saved character's pictures and voice are read from the library again: only what was typed is kept.
      draft: draft.id ? { id: draft.id, ...npcPayload(draft), dialogue: S.dialogueDirty ? draft.dialogue : undefined } : draft,
      base: S.base, dirty: S.dirty, dialogueDirty: S.dialogueDirty, locks: [...S.locks], edited: [...S.edited], panelTab: S.panelTab,
    }));
  } catch { /* storage unavailable or full: a reload starts empty, as before */ }
}

/** Bring back what keepUnsaved put aside. `load(id)` reads a saved character from the library. Returns the character, or null
 *  when there is none, or it can no longer be shown (it was deleted, or its setting is switched off). */
export async function restoreUnsaved(load, storage = sessionStorage) {
  let kept = null;
  try { kept = JSON.parse(storage.getItem(KEY)); } catch { /* unreadable: nothing to bring back */ }
  const draft = kept?.draft;
  if (!draft?.profile || !draft.appearance || !S.cfg.settings[draft.setting] || !S.cfg.styles[draft.style]) return null;
  let npc = draft;
  if (draft.id) {
    const saved = await load(draft.id).catch(() => null);
    if (!saved) return null;
    const { dialogue, ...typed } = draft;
    npc = { ...saved, ...typed, ...(kept.dialogueDirty && dialogue ? { dialogue } : {}) };
  }
  S.draft = npc;
  S.dirty = kept.dirty === true; S.dialogueDirty = kept.dialogueDirty === true;
  S.base = kept.base || null;
  S.locks = new Set(kept.locks); S.edited = new Set(kept.edited);
  if (kept.panelTab) S.panelTab = kept.panelTab;
  return npc;
}

/** Keep the unsaved character whenever the page is left. Call it once restoreUnsaved has run: before that there is nothing
 *  open yet, and a second reload would clear what the first one kept. */
export function watchUnsaved() {
  window.addEventListener('pagehide', () => keepUnsaved());
  document.addEventListener('visibilitychange', () => { if (document.hidden) keepUnsaved(); });      // a tab that is closed by a crash
}
