// The page's address says what is open (#/library, #/character/<id>...), so Back, Forward, a reload and a link in a new tab
// all work. Only the address is handled here: web/app.js opens what it names.
const VIEWS = { create: 'Create', library: 'Library', items: 'Items', creatures: 'Creatures', voices: 'Voice Designer', scenes: 'Scenes' };
const ID = /^[a-z0-9-]+$/;

export const characterRoute = id => `#/character/${id}`;

/** The address of what is open now. */
export const routeOf = state => (state.view === 'create' && state.draft?.id ? characterRoute(state.draft.id) : `#/${state.view}`);

/** What an address names: { view, id } (id only for a character), or null for one that is not ours. */
export function parseRoute(hash) {
  const [, first, second, ...rest] = String(hash || '').split('/');
  if (!String(hash || '').startsWith('#/') || rest.length) return null;
  if (first === 'character') return ID.test(second || '') ? { view: 'create', id: second } : null;
  return Object.hasOwn(VIEWS, first) && second === undefined ? { view: first, id: null } : null;
}

export const pageTitle = (state, name) => `${name || VIEWS[state.view] || ''} · NPC Forge`;
