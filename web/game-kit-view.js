// The pixel game kit on the page (npcgen/gamekit.py): a card under the character's pictures that picks a game profile, says what
// the profile asks for, shows the kit as it will be (what it holds, what is missing, what to look at, and its animations at the
// game's own size) and downloads it as a zip. The profile editor and the palette picker are dialogs of their own. Making the kit
// draws nothing: it is cut from the pictures and animations the character already has, in a few seconds, without the GPU.
import { $, S, api, btn, h, icon, safe, saveRecipe, toast } from './core.js';

export const DEFAULT_PROFILE = '16-bit, 32x48';
export const PART_NAMES = { field: 'Field', battle: 'Battle', busts: 'Dialog faces', icons: 'Item icons' };
export const TARGET_NAMES = { godot: 'Godot 4', png: 'PNG and JSON', rpgmaker: 'RPG Maker MZ' };
export const ENGINE_ROLES = [['portrait', 'image', 'Portraits'], ['edit', 'edit', 'Expressions, views and poses'],
  ['backup', 'edit', 'Backup for a view the first gets wrong'], ['items', 'image', 'Items']];
const DIRS = ['down', 'left', 'right', 'up'];
const PREVIEW_HEIGHT = 192;        // the tallest a kit animation is shown, in pixels (at most 4x, at least 1x)
// What a part holds when it is switched on in the editor and the profile had none: the built-in profile's.
const PART_DEFAULTS = {
  field: { frame: '32x48', body: 'normal', clips: ['walk', 'idle'], directions: [...DIRS], figure_height: null, feet_gap: null, fit: false },
  battle: { frame: '64x64', clips: ['battle_idle', 'attack', 'hurt', 'cast', 'death', 'guard'], directions: ['left', 'right'],
    figure_height: null, feet_gap: null, fit: true },
  busts: { size: '48x48', mirror: false, head_widths: null, expressions: null },
  icons: { size: '32x32', columns: null },
};

/** "profile=...&items=a,b" for kit.zip and the look at the kit. */
export function kitQuery(profile, items) {
  const q = new URLSearchParams({ profile });
  if (items?.length) q.set('items', items.join(','));
  return q.toString();
}

/** Directions in words: "all four directions", "from behind", "from the side (left and right)". */
export function directionWords(dirs) {
  const set = new Set(dirs || []);
  if (DIRS.every(d => set.has(d))) return 'all four directions';
  const words = [];
  if (set.has('down')) words.push('from the front');
  if (set.has('left') && set.has('right')) words.push('from the side (left and right)');
  else if (set.has('left')) words.push('from the side (facing left)');
  else if (set.has('right')) words.push('from the side (facing right)');
  if (set.has('up')) words.push('from behind');
  return words.join(', ');
}

const listWords = items => items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items.at(-1)}`;
const label = (rows, id) => rows?.find(row => row.id === id)?.label || id;
const plain = text => String(text).replace(/\s*\([^)]*\)\s*$/, '');      // 'Guard (experimental)' -> 'Guard'

/** What a (cleaned) profile asks for, a line per part, in words: for the card and the editor's preview. */
export function profileLines(p, cfg) {
  if (p.error) return [`This saved profile no longer reads: ${p.error}`];
  const clips = cfg?.animations?.clips || [];
  const colours = p.palette ? `the ${p.palette} palette${p.max_colors ? `, at most ${p.max_colors} colours a part` : ''}` : "Forge's own colours";
  const lines = [`${TARGET_NAMES[p.target] || p.target}, ${colours}${p.outline_color ? `, outline ${p.outline_color}` : p.outline ? ', a dark outline' : ''}`];
  for (const part of ['field', 'battle']) {
    const s = p[part];
    if (!s) continue;
    const size = s.figure_height ? `the figure ${s.figure_height} px tall` : s.fit ? 'the figure fitted to the frame' : 'the figure at its usual size';
    lines.push(`${PART_NAMES[part]}: ${s.frame}${s.body === 'small' ? ', the small body' : ''}, ${listWords(s.clips.map(c => plain(label(clips, c)).toLowerCase()))}, `
      + `${directionWords(s.directions)}, ${size}`);
  }
  if (p.busts) {
    const faces = p.busts.expressions ? listWords(p.busts.expressions.map(e => e === 'portrait' ? 'portrait' : label(cfg?.expressions, e).toLowerCase())) : 'the portrait and every expression';
    lines.push(`${PART_NAMES.busts}: ${p.busts.size}, ${faces}${p.busts.mirror ? ', mirrored' : ''}`);
  }
  if (p.icons) lines.push(`${PART_NAMES.icons}: ${p.icons.size}, from the items you pick below`);
  const picked = ENGINE_ROLES.filter(([role]) => p.engines?.[role]);
  if (picked.length) lines.push(`Drawn with: ${picked.map(([role, kind]) => `${label(cfg?.engines?.[kind], p.engines[role])} (${role === 'backup' ? 'backup' : role})`).join(', ')}`);
  return lines;
}

/** The body the editor saves: the draft as it is, a number box left empty sent as null (the server fills in the default). */
export function profileBody(draft) {
  const num = v => (v === '' || v === undefined ? null : v);
  const out = { name: (draft.name || '').trim(), target: draft.target, palette: draft.palette || null, max_colors: num(draft.max_colors),
    outline: !!draft.outline, outline_color: (draft.outline_color || '').trim() || null, engines: {} };
  for (const part of Object.keys(PART_NAMES)) {
    const s = draft[part];
    if (!s) { out[part] = null; continue; }
    out[part] = Object.fromEntries(Object.entries(s).map(([k, v]) => [k, ['figure_height', 'feet_gap', 'head_widths', 'columns'].includes(k) ? num(v) : v]));
    if (part === 'busts' && !s.expressions?.length) out[part].expressions = null;
  }
  for (const [role] of ENGINE_ROLES) out.engines[role] = draft.engines?.[role] || null;
  return out;
}

/** A palette report line: "Field: 4% of the figure, orange, became red (...)": there can be many, so they fold away. */
export const isColourNote = note => /^[A-Z][a-z ]+: [\d.]+% of the figure, /.test(note);
const sentence = text => String(text).charAt(0).toUpperCase() + String(text).slice(1);

/** The scale an animation of this height is shown at: as big as fits PREVIEW_HEIGHT, 1x to 4x, whole numbers only (pixel art). */
export const previewScale = height => Math.max(1, Math.min(4, Math.floor(PREVIEW_HEIGHT / height)));

export function createGameKit({ rerender }) {
  const st = { profiles: null, targets: {}, palettes: null, items: null, itemsStale: false, loading: null, look: null, lookKey: '',
    looking: false };

  async function loadItems() {
    st.itemsStale = false;
    st.items = (await api('GET', '/api/items')).filter(item => item.has?.hero);
  }
  async function load() {
    const [profiles, palettes] = await Promise.all([api('GET', '/api/game-profiles'), api('GET', '/api/palettes'), loadItems()]);
    st.profiles = profiles.profiles; st.targets = profiles.targets; st.palettes = palettes.palettes;
  }
  function ensure() {
    if ((st.profiles && !st.itemsStale) || st.loading) return;
    const reading = st.profiles ? ['the items', loadItems()] : ['the game profiles', load()];
    st.loading = reading[1].catch(error => toast(`Could not read ${reading[0]}: ${error.message}`, 'error'))
      .finally(() => { st.loading = null; rerender(); });
  }
  /** Items were made, changed or deleted (an item job, the Items tab): the card reads the list again the next time it shows,
   * so an item made after the card first loaded can be picked for an icon. */
  function itemsChanged() { st.itemsStale = true; }
  async function reload() { await load(); rerender(); }

  const choice = () => {
    S.recipe.kit ??= { profile: DEFAULT_PROFILE, items: [] };
    return S.recipe.kit;
  };
  const chosen = () => {
    const name = choice().profile;
    return st.profiles.find(p => p.name === name) || st.profiles.find(p => p.name === DEFAULT_PROFILE) || st.profiles[0];
  };
  const pickedItems = () => (chosen()?.profile?.icons ? choice().items.filter(id => st.items.some(item => item.id === id)) : []);
  const keyOf = npc => `${npc.id}|${kitQuery(chosen().name, pickedItems())}`;

  function choose(name) {
    choice().profile = name; saveRecipe(); rerender();
  }

  async function lookAt(npc) {
    const key = keyOf(npc);
    st.looking = true; st.look = null; st.lookKey = key; rerender();
    try {
      const look = await api('GET', `/api/npcs/${npc.id}/kit?${kitQuery(chosen().name, pickedItems())}`);
      if (st.lookKey === key) st.look = look;
    } catch (error) {
      if (st.lookKey === key) st.look = { error: error.message };
    } finally {
      if (st.lookKey === key) { st.looking = false; rerender(); }
    }
  }

  function animCell(anim, src) {
    const scale = previewScale(anim.h);
    const canvas = h('canvas', { width: anim.w * scale, height: anim.h * scale, 'aria-label': `${anim.name} at ${scale}x` });
    const ctx = canvas.getContext('2d');
    const img = new Image();
    img.onload = () => {
      ctx.imageSmoothingEnabled = false;
      let f = 0;
      const draw = () => {
        const [x, y] = anim.cells[f];
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(img, x, y, anim.w, anim.h, 0, 0, canvas.width, canvas.height);
        f = (f + 1) % anim.cells.length;
      };
      draw();
      if (anim.cells.length > 1) S.animTimers.push(setInterval(draw, 1000 / anim.fps));   // stopped when the gallery is painted again
    };
    img.src = src;
    return h('figure', { class: 'kit-anim' }, canvas, h('figcaption', {}, anim.name));
  }

  function lookView(look) {
    if (look.error) return h('p', { class: 'hint warn' }, look.error);
    const kit = look.kit;
    const colours = kit.notes.filter(isColourNote), notes = kit.notes.filter(n => !isColourNote(n));
    return h('div', { class: 'kit-look' },
      kit.missing.length ? [h('h4', {}, 'Missing'), h('ul', { class: 'flags' }, kit.missing.map(m => h('li', {}, sentence(m))))] : null,
      notes.length || colours.length ? h('h4', {}, 'To look at') : null,
      notes.length ? h('ul', { class: 'kit-notes' }, notes.map(n => h('li', {}, sentence(n)))) : null,
      colours.length ? h('details', { class: 'kit-colours' },
        h('summary', {}, `${colours.length} colour${colours.length === 1 ? '' : 's'} the palette has nothing close to`),
        h('ul', { class: 'kit-notes' }, colours.map(n => h('li', {}, n)))) : null,
      look.preview.parts.filter(part => part.anims.length).map(part => [h('h4', {}, `${part.title} · ${part.anims[0].w}x${part.anims[0].h}, shown at ${previewScale(part.anims[0].h)}x`),
        h('div', { class: 'kit-anims' }, part.anims.map(anim => animCell(anim, look.images[anim.image])))]),
      h('p', { class: 'hint' }, `${kit.files.length} files. ${kit.provenance.note}`));
  }

  function card(npc) {
    if (S.outdated) return null;
    ensure();
    const head = h('h3', {}, 'Game kit');
    if (!st.profiles) return h('section', { class: 'card' }, head, h('p', { class: 'hint' }, 'Reading the game profiles...'));
    const entry = chosen(), p = entry.profile;
    const items = pickedItems(), key = npc.id ? keyOf(npc) : '';
    const look = st.lookKey === key ? st.look : null, looking = st.lookKey === key && st.looking;
    const profiles = h('select', { 'aria-label': 'Game profile', onchange: e => choose(e.target.value) },
      h('optgroup', { label: 'Built in' }, st.profiles.filter(x => x.builtin).map(x => h('option', { value: x.name }, x.name))),
      st.profiles.some(x => !x.builtin) ? h('optgroup', { label: 'Yours' }, st.profiles.filter(x => !x.builtin).map(x => h('option', { value: x.name }, x.name))) : null);
    profiles.value = entry.name;
    const toggleItem = id => {
      const set = new Set(choice().items); set.has(id) ? set.delete(id) : set.add(id);
      choice().items = [...set]; saveRecipe(); rerender();
    };
    return h('section', { class: 'card' + (look && !look.error ? ' wide' : '') }, head,
      h('div', { class: 'row wrap' }, profiles,
        btn(entry.builtin ? 'Copy and change' : 'Change', '', () => openEditor(entry), { cls: 'small',
          title: entry.builtin ? 'Built-in profiles stay as they are: this makes your own from it' : 'Change this profile' }),
        btn('New', 'plus', () => openEditor(null), { cls: 'small ghost', title: 'A profile of your own, for your game' }),
        entry.builtin ? null : btn('', 'trash', safe(() => removeProfile(entry.name)), { cls: 'small icon ghost danger', title: 'Delete this profile' }),
        btn('Palettes', '', () => openPalettes(), { cls: 'small ghost', title: "Your games' palettes" })),
      h('ul', { class: 'kit-profile' }, profileLines(p, S.cfg).map(line => h('li', {}, line))),
      p.icons ? h('div', { class: 'stack', style: { gap: '6px', marginTop: '8px' } },
        h('span', { class: 'lbl', style: { margin: 0 } }, 'Item icons from'),
        st.items.length ? h('div', { class: 'chips' }, st.items.map(item => h('button', { type: 'button', class: 'chip' + (items.includes(item.id) ? ' on' : ''),
          'aria-pressed': String(items.includes(item.id)), onclick: () => toggleItem(item.id) }, item.name || item.id)))
          : h('p', { class: 'hint', style: { margin: 0 } }, 'No items with a main picture yet: make them in the Items tab.')) : null,
      npc.id ? h('div', { class: 'row wrap', style: { marginTop: '10px' } },
        btn('Look at the kit', 'eye', safe(() => lookAt(npc)), { cls: 'small primary', disabled: looking || p.error,
          title: 'Make the kit and show it here before you download it (a few seconds, no GPU)' }),
        p.error ? null : h('a', { class: 'btn small', href: `/api/npcs/${npc.id}/kit.zip?${kitQuery(entry.name, items)}`, download: '',
          title: 'The whole kit as one zip: the pictures, a SpriteFrames per part for Godot (or the RPG Maker MZ sheets), kit.json and a preview page' },
        icon('download'), 'Download kit')) : h('p', { class: 'hint' }, 'Save or generate the character first.'),
      looking ? h('div', { class: 'notice', style: { marginTop: '10px' } }, h('div', { class: 'spinner' }), 'Making the kit (a few seconds)...') : null,
      look ? lookView(look) : null,
      h('p', { class: 'hint' }, 'The kit is cut from the pictures and animations above and nothing is drawn, so it takes seconds and no GPU. '
        + 'What it lacks is named under Missing: make that in its panel, then look again.'));
  }

  async function removeProfile(name) {
    if (!confirm(`Delete the game profile "${name}"? Kits already downloaded are not changed.`)) return;
    await api('DELETE', `/api/game-profiles?name=${encodeURIComponent(name)}`);
    if (choice().profile === name) { choice().profile = DEFAULT_PROFILE; saveRecipe(); }
    toast(`Deleted the game profile "${name}".`);
    await reload();
  }

  // ---- the profile editor -------------------------------------------------------------------------------------------------
  function dialog(id, title) {
    let dlg = $('#' + id);
    if (!dlg) {
      dlg = h('dialog', { id, class: 'about advanced kit-dialog', 'aria-labelledby': id + 'Title' });
      document.body.append(dlg);
    }
    return dlg;
  }

  function openEditor(entry) {
    const from = entry?.profile && !entry.profile.error ? entry.profile : st.profiles.find(p => p.name === DEFAULT_PROFILE).profile;
    const draft = structuredClone(from);
    const editing = entry && !entry.builtin ? entry.name : null;          // a saved profile is changed in place (or renamed)
    draft.name = editing || (entry ? `My ${entry.name}` : 'My game');
    draft.engines ??= {};
    const kept = {};                                                       // a part switched off keeps its settings until saved
    const dlg = dialog('kitEditor');
    let error = '';

    const clipsFor = part => (S.cfg.animations.clips || []).filter(c => !!c.battle === (part === 'battle'));
    const smallClips = S.cfg.animations.small_body?.clips || [];
    const chips = (options, values, onchange, allowed) => h('div', { class: 'chips' }, options.map(([id, text]) => {
      const on = values.includes(id), ok = !allowed || allowed.includes(id);
      return h('button', { type: 'button', class: 'chip' + (on ? ' on' : ''), 'aria-pressed': String(on), disabled: !ok && !on,
        onclick: () => { onchange(on ? values.filter(v => v !== id) : options.map(([o]) => o).filter(o => o === id || values.includes(o))); paint(); } }, text);
    }));
    const text = (value, onchange, props = {}) => h('input', { type: 'text', value: value ?? '', ...props, oninput: e => onchange(e.target.value) });
    const number = (value, onchange, props = {}) => h('input', { type: 'number', value: value ?? '', ...props, oninput: e => onchange(e.target.value) });
    const field = (name, control, hint) => h('label', { class: 'kit-field' }, h('span', { class: 'lbl' }, name), control, hint ? h('span', { class: 'hint' }, hint) : null);
    const checkbox = (name, checked, onchange, hint) => h('label', { class: 'check' },
      h('input', { type: 'checkbox', checked, onchange: e => { onchange(e.target.checked); paint(); } }),
      h('span', {}, h('span', { class: 'name' }, name), hint ? h('span', { class: 'hint', style: { display: 'block' } }, hint) : null));
    const seg = (options, value, onpick) => h('div', { class: 'seg', role: 'group' }, options.map(([id, words]) =>
      h('button', { type: 'button', 'aria-pressed': String(id === value), onclick: () => { onpick(id); paint(); } }, words)));

    function partBox(part, body) {
      const on = !!draft[part];
      return h('fieldset', { class: 'kit-part' + (on ? '' : ' off') },
        h('legend', {}, checkbox(PART_NAMES[part], on, v => {
          if (v) draft[part] = kept[part] || structuredClone(PART_DEFAULTS[part]);
          else { kept[part] = draft[part]; draft[part] = null; }
        })),
        on ? body(draft[part]) : null);
    }

    function figureBox(part) {
      return partBox(part, s => {
        const clipRows = clipsFor(part).map(c => [c.id, c.label]);
        const smallOnly = part === 'field' && s.body === 'small';
        return h('div', { class: 'kit-grid' },
          field('Frame', text(s.frame, v => { s.frame = v; }, { placeholder: part === 'field' ? '16x24' : '64x96', style: { width: '90px' } }), 'Width x height in pixels'),
          part === 'field' ? field('Body', seg([['normal', 'Normal'], ['small', 'Small (big head)']], s.body, v => {
            s.body = v; if (v === 'small') s.clips = s.clips.filter(c => smallClips.includes(c));
          }), 'The small body reads at 32 px tall or less') : null,
          field('Animations', chips(clipRows, s.clips, v => { s.clips = v; }, smallOnly ? smallClips : null)),
          field('Directions', chips(DIRS.map(d => [d, label(S.cfg.animations.directions, d)]), s.directions, v => { s.directions = v; })),
          field('Figure height', number(s.figure_height, v => { s.figure_height = v; }, { min: 4, max: 1024, placeholder: 'usual', style: { width: '90px' } }),
            'Pixels from head to feet, the same for every animation of the part'),
          field('Gap under the feet', number(s.feet_gap, v => { s.feet_gap = v; }, { min: 0, placeholder: 'usual', style: { width: '90px' } }), 'Rows under the feet, the outline\'s row included'),
          checkbox('Shrink to fit the frame', !!s.fit, v => { s.fit = v; },
            'Every animation of the part at the one height that keeps them all inside the frame (a raised sword can make it small)'));
      });
    }

    function paint() {
      const palettes = st.palettes || [];
      const faceRows = [['portrait', 'Portrait'], ...(S.cfg.expressions || []).map(e => [e.id, e.label])];
      const engineSelect = (role, kind) => {
        const el = h('select', { onchange: e => { draft.engines[role] = e.target.value || null; } },
          h('option', { value: '' }, 'Not named'), (S.cfg.engines?.[kind] || []).map(e => h('option', { value: e.id }, e.label)));
        el.value = draft.engines[role] || '';
        return el;
      };
      const paletteSelect = h('select', { onchange: e => { draft.palette = e.target.value || null; if (!draft.palette) { draft.max_colors = null; draft.outline_color = null; } paint(); } },
        h('option', { value: '' }, "Forge's own colours"), palettes.map(x => h('option', { value: x.name }, `${x.name} (${x.colors.length} colours)`)));
      paletteSelect.value = draft.palette || '';
      const keep = dlg.querySelector('.about-body')?.scrollTop || 0;
      dlg.replaceChildren(h('div', { class: 'about-body' },
        h('div', { class: 'about-head' },
          h('div', { class: 'grow' }, h('h2', { id: 'kitEditorTitle' }, editing ? `Game profile: ${editing}` : 'New game profile'),
            h('p', { class: 'hint' }, 'What your game needs, said once: every character\'s kit in this profile comes out the same way.')),
          btn('Close', '', () => dlg.close(), { cls: 'small ghost' })),
        h('div', { class: 'kit-grid' },
          field('Name', text(draft.name, v => { draft.name = v; }, { maxLength: 60, style: { width: '220px' } })),
          field('For', seg(Object.keys(st.targets).map(t => [t, TARGET_NAMES[t] || t]), draft.target, v => {
            draft.target = v;
            if (v === 'rpgmaker') {
              if (draft.field) Object.assign(draft.field, { clips: [...new Set(['walk', ...draft.field.clips])], directions: [...DIRS] });
              if (draft.busts) draft.busts.size = '144x144';
            }
          }), st.targets[draft.target])),
        h('h3', {}, 'Colours'),
        h('div', { class: 'kit-grid' },
          field('Palette', h('div', { class: 'row' }, paletteSelect, btn('Palettes', '', () => openPalettes(name => { draft.palette = name; paint(); }), { cls: 'small ghost' })),
            'Every pixel of the kit in these colours'),
          draft.palette ? field('Colour limit', number(draft.max_colors, v => { draft.max_colors = v; }, { min: 2, max: 256, placeholder: 'none', style: { width: '90px' } }),
            'At most this many of the palette\'s colours a part') : null,
          checkbox('Dark outline', !!draft.outline, v => { draft.outline = v; }, 'A one-pixel outline round the figure'),
          draft.palette && draft.outline ? field('Outline colour', text(draft.outline_color, v => { draft.outline_color = v; }, { placeholder: 'the darkest', style: { width: '110px' } }),
            'A colour of the palette, such as #1a1c2c') : null),
        h('h3', {}, 'Parts'),
        figureBox('field'), figureBox('battle'),
        partBox('busts', s => h('div', { class: 'kit-grid' },
          field('Size', text(s.size, v => { s.size = v; }, { placeholder: '48x48', style: { width: '90px' } })),
          field('Faces', chips(faceRows, s.expressions || [], v => { s.expressions = v.length ? v : null; }), 'None picked: the portrait and every expression'),
          checkbox('Mirrored', !!s.mirror, v => { s.mirror = v; }, 'Facing the other way'))),
        partBox('icons', s => h('div', { class: 'kit-grid' },
          field('Size', text(s.size, v => { s.size = v; }, { placeholder: '32x32', style: { width: '90px' } })),
          field('Icons to a row', number(s.columns, v => { s.columns = v; }, { min: 1, max: 64, placeholder: 'auto', style: { width: '90px' } })))),
        h('h3', {}, 'Engines'),
        h('p', { class: 'hint', style: { margin: 0 } }, 'The engines your real pictures are drawn with. A kit says which picture another engine drew, so a test picture never slips into the game.'),
        h('div', { class: 'kit-grid' }, ENGINE_ROLES.map(([role, kind, words]) => field(words, engineSelect(role, kind)))),
        error ? h('p', { class: 'hint warn', role: 'alert' }, error) : null,
        h('div', { class: 'row', style: { justifyContent: 'flex-end' } },
          btn('Cancel', '', () => dlg.close(), { cls: 'small ghost' }),
          btn('Save', 'save', safe(save), { cls: 'small primary' }))));
      dlg.querySelector('.about-body').scrollTop = keep;
    }

    async function save() {
      const body = profileBody(draft);
      let saved;
      try {
        saved = await api('POST', '/api/game-profiles', body);
      } catch (e) {
        error = e.message; paint();
        dlg.querySelector('[role=alert]')?.scrollIntoView({ block: 'nearest' });
        return;
      }
      if (editing && editing.toLowerCase() !== saved.name.toLowerCase())               // renamed: the old name goes
        await api('DELETE', `/api/game-profiles?name=${encodeURIComponent(editing)}`).catch(() => {});
      choice().profile = saved.name; saveRecipe();
      dlg.close();
      toast(`Saved the game profile "${saved.name}".`);
      await reload();
    }

    paint();
    if (!dlg.open) dlg.showModal();
  }

  // ---- the palette picker ---------------------------------------------------------------------------------------------------
  function openPalettes(pick) {
    const dlg = dialog('kitPalettes');
    const form = { name: '', text: '', file: null, error: '' };

    async function readFile(file) {
      if (/\.(png|gif)$/i.test(file.name)) {
        const url = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result); reader.onerror = () => reject(reader.error);
          reader.readAsDataURL(file);
        });
        return { data_base64: String(url).split(',')[1] };
      }
      return { text: await file.text() };
    }

    async function add() {
      if (!form.name.trim()) { form.error = 'Give the palette a name.'; paint(); return; }
      if (!form.file && !form.text.trim()) { form.error = 'Choose a palette file or paste the colours.'; paint(); return; }
      try {
        const body = { name: form.name, source: form.file ? form.file.name : 'pasted', ...(form.file ? await readFile(form.file) : { text: form.text }) };
        const saved = await api('POST', '/api/palettes', body);
        toast(`Saved the palette "${saved.name}" (${saved.colors.length} colours).`);
        Object.assign(form, { name: '', text: '', file: null, error: '' });
        await load(); paint(); rerender();
      } catch (e) { form.error = e.message; paint(); }
    }

    async function remove(name) {
      const users = st.profiles.filter(p => p.profile?.palette === name).map(p => p.name);
      if (!confirm(`Delete the palette "${name}"?` + (users.length ? ` ${listWords(users)} use${users.length === 1 ? 's' : ''} it and will not make a kit until another palette is picked.` : ''))) return;
      await api('DELETE', `/api/palettes?name=${encodeURIComponent(name)}`);
      await load(); paint(); rerender();
    }

    function paint() {
      const palettes = st.palettes || [];
      dlg.replaceChildren(h('div', { class: 'about-body' },
        h('div', { class: 'about-head' },
          h('div', { class: 'grow' }, h('h2', { id: 'kitPalettesTitle' }, 'Game palettes'),
            h('p', { class: 'hint' }, "A game's own colours. A game profile with a palette maps every pixel of its kits to them.")),
          btn('Close', '', () => dlg.close(), { cls: 'small ghost' })),
        palettes.length ? h('ul', { class: 'kit-palettes' }, palettes.map(x => h('li', {},
          h('div', { class: 'row' }, h('strong', {}, x.name), h('span', { class: 'hint', style: { margin: 0 } }, `${x.colors.length} colours${x.source ? ` · from ${x.source}` : ''}`),
            h('span', { class: 'grow' }),
            pick ? btn('Use', '', () => { pick(x.name); dlg.close(); }, { cls: 'small primary' }) : null,
            btn('', 'trash', safe(() => remove(x.name)), { cls: 'small icon ghost danger', title: `Delete the palette "${x.name}"` })),
          h('div', { class: 'swatches', 'aria-label': `The ${x.name} palette's colours` }, x.colors.map(c => h('span', { class: 'swatch', title: c, style: { background: c } }))))))
          : h('p', { class: 'hint' }, 'No palettes yet.'),
        h('h3', {}, 'Add a palette'),
        h('div', { class: 'kit-grid' },
          field('Name', h('input', { type: 'text', value: form.name, maxLength: 60, placeholder: 'My game', oninput: e => { form.name = e.target.value; } })),
          h('div', { class: 'kit-field' }, h('span', { class: 'lbl' }, 'File'),
            h('input', { type: 'file', id: 'kitPaletteFile', hidden: true, accept: '.hex,.gpl,.pal,.txt,.png,.gif',
              onchange: e => { form.file = e.target.files[0] || null; if (form.file && !form.name.trim()) form.name = form.file.name.replace(/\.[^.]+$/, ''); paint(); } }),
            h('div', { class: 'row' }, btn(form.file ? 'Another file' : 'Choose a file', 'upload', () => $('#kitPaletteFile').click(), { cls: 'small ghost' }),
              form.file ? h('span', { class: 'hint', style: { margin: 0 } }, form.file.name) : null),
            h('span', { class: 'hint' }, 'A .hex, .gpl (GIMP, Aseprite) or .pal file, or a .png or .gif of the colours'))),
        field('Or paste the colours', h('textarea', { rows: 3, value: form.text, placeholder: '#1a1c2c #5d275d #b13e53 ...', oninput: e => { form.text = e.target.value; } }),
          'Hex codes, separated by spaces, commas or new lines'),
        form.error ? h('p', { class: 'hint warn', role: 'alert' }, form.error) : null,
        h('div', { class: 'row', style: { justifyContent: 'flex-end' } }, btn('Save palette', 'plus', safe(add), { cls: 'small primary' }))));
    }
    const field = (name, control, hint) => h('label', { class: 'kit-field' }, h('span', { class: 'lbl' }, name), control, hint ? h('span', { class: 'hint' }, hint) : null);

    paint();
    if (!dlg.open) dlg.showModal();
  }

  return { card, openPalettes, itemsChanged, ensure };
}
