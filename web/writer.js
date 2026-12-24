// Writing with a local text model in LM Studio (npcgen/writer.py): which model writes, the buttons on the Dialogue card, and filling
// in what a description leaves open on the sheet. The writing itself is a job in the queue; this puts what it made in the open character.
import { S, api, btn, getPath, h, isActive, npcPayload, safe, saveRecipe, setPath, toast } from './core.js';
import { licenceNote, optionTag } from './licences-view.js';
import { rememberSaved, saveSheet } from './unsaved.js';

const KINDS = ['write_dialogue', 'write_line', 'write_sheet'];
const BLANK_FIELDS = ['occupation', 'personality', 'hobbies', 'quirk', 'goal', 'peeve', 'speech', 'demeanor', 'bio'];
// A described character is drawn from the description alone, so filling in the rest of the sheet puts no picture or model out of date.
const keep_fresh = ['portrait', 'sprite', 'sheet', 'living', 'model_3d', 'rig_3d', 'head_3d', 'expressions', 'animation_views', 'animations'];
const blank = value => (Array.isArray(value) ? !value.length : !String(value ?? '').trim());
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/** Put the answer of a "write_sheet" job in a character: only where nothing is, and never in a locked field or one that was edited.
 *  `was` is the name and the age the character had when the job was asked for: they give way only while they are still those.
 *  Returns the paths that changed. */
export function fillBlanks(npc, result, was = {}, keep = () => false) {
  const changed = [], profile = npc.profile;
  const put = (key, value) => { setPath(npc, `profile.${key}`, value); changed.push(`profile.${key}`); };
  const free = key => !keep(`profile.${key}`);
  for (const key of [...BLANK_FIELDS, 'race', 'heritage'])
    if (!blank(result[key]) && blank(profile[key]) && free(key)) put(key, result[key]);
  if (result.first_name && profile.first_name === was.first_name && profile.last_name === was.last_name && free('first_name') && free('last_name')) {
    put('first_name', result.first_name); put('last_name', result.last_name || '');
  }
  if (result.age && profile.age === was.age && profile.age_source === 'rolled' && free('age')) {
    if (profile.age !== result.age) put('age', result.age);
    delete profile.age_source;                                // (it is the description's now, not a random one)
  }
  if (changed.length && result.text_models) profile.text_models = result.text_models;       // who wrote it, for the licence list
  return changed;
}

/** What the queue says when a writing job is done, or null for any other job. */
export function writtenText(job) {
  return { write_dialogue: `${job.npc_name}'s dialogue is written`, write_line: `${job.npc_name} has a new line`,
    write_sheet: `${job.npc_name}'s sheet is filled in` }[job.steps[0]?.kind] || null;
}

export function createWriter({ afterSubmit, renderSidebar, renderPanel, updateHead, redrawDialogue, refreshLibrary, renderSettings, saveDraft, saveDialogue, openSettings }) {
  let asking = null;                                          // the character a sheet is being asked for right now
  const waiting = new Map();                                  // sheet jobs asked for here: job id -> the character they are for
  const choice = () => (S.recipe.writer ||= { model: '', describe: true });
  const models = () => S.writer?.models || [];
  /** The model that writes: the one chosen in Models & options while LM Studio has it, else the server's own pick. */
  const model = () => models().find(m => m.key === choice().model) || models().find(m => m.key === S.writer?.model) || null;
  const jobsFor = npc => S.jobs.filter(job => isActive(job) && job.npc_id === npc?.id && KINDS.includes(job.steps[0]?.kind));
  const sheetJob = npc => (npc?.sheet_job ? S.jobs.find(job => job.id === npc.sheet_job.id && isActive(job)) : null);

  /** Ask which text models there are. (The server asks LM Studio at most every half minute.) */
  async function refresh() {
    if (S.outdated) return;
    const before = JSON.stringify(S.writer);
    try { S.writer = await api('GET', '/api/writer'); } catch { S.writer = null; }
    if (JSON.stringify(S.writer) !== before) { renderSettings(); if (S.recipe?.mode === 'describe') renderSidebar(); redrawDialogue(); if (S.panelTab === 'profile' && S.draft?.freeform) renderPanel(); }
  }

  // ---- the dialogue --------------------------------------------------------------------------------------------------
  async function write(line) {
    if (!line && S.dialogueDirty && !confirm('Replace the unsaved dialogue edits?')) return;
    if (S.dirty || S.pendingPhoto) await saveDraft();         // (the model reads the saved sheet)
    else if (line && S.dialogueDirty) await saveDialogue(true);
    const npc = S.draft, before = structuredClone(npc.dialogue?.lines || null);
    const { job } = await api('POST', `/api/npcs/${npc.id}/dialogue/write`, { model: model()?.key, ...(line ? { line: line.id } : {}) });
    npc.replacing = { job: job.id, lines: before };
    afterSubmit({ jobs: [job] }, { quiet: true });           // (the card itself says how it goes: a queue on top would cover the lines)
    redrawDialogue();
  }

  const why = () => S.writer?.missing?.length ? `Needs ${S.writer.missing.join(' and ')}.` : 'Choose a text model under Models & options.';
  function writeButton(npc) {
    if (S.outdated) return null;
    const busy = jobsFor(npc).length > 0;
    return btn('Write with local model', 'zap', safe(() => write()), { cls: 'small primary', disabled: !model() || busy,
      title: model() ? `${model().name} writes 15 lines in this character's own way of talking` : why() });
  }

  function rewriteButton(line) {
    if (S.outdated || !S.draft?.id) return null;
    const busy = jobsFor(S.draft).some(job => job.steps[0].kind === 'write_dialogue' || job.steps[0].key === line.id);
    return btn(busy ? 'Writing…' : 'Rewrite', '', safe(() => write(line)), { cls: 'small', disabled: !model() || busy,
      title: model() ? `${model().name} writes another line in its place` : why() });
  }

  /** What the Dialogue card says about where its lines come from. */
  function status(npc) {
    const job = jobsFor(npc).find(j => j.steps[0].kind === 'write_dialogue');
    if (job) return job.status === 'running' ? `${model()?.name || 'The local model'} is writing. The first time it has to be loaded, which takes a minute or so.` : 'The writing waits for its turn in the queue.';
    const by = (npc.dialogue?.models || []).join(', ');
    if (!by) return null;
    return npc.dialogue.generator === 'npcforge-local-model' ? `Written by ${by}` : `From the templates, with lines by ${by}`;
  }

  /** New lines arrived while there were unsaved edits in the old ones: shown only when asked for. */
  function newLinesNotice(npc) {
    if (!npc.new_dialogue) return null;
    return h('div', { class: 'row wrap' }, h('span', { class: 'badge warn' }, 'The new lines are ready'),
      btn('Show them', '', () => { takeDialogue(npc.new_dialogue); redrawDialogue(true); }, { cls: 'small', title: 'Replaces your unsaved edits' }));
  }

  function takeDialogue(pack) {
    S.draft.dialogue = pack; S.dialogueDirty = false;
    delete S.draft.new_dialogue;
    if (S.base) S.base.lines = structuredClone(pack.lines);
    updateHead();
  }

  async function dialogueWritten(job) {
    if (S.draft?.id !== job.npc_id) return;
    const fresh = (await api('GET', `/api/npcs/${job.npc_id}`)).dialogue, npc = S.draft;
    if (npc?.id !== job.npc_id || !fresh) return;
    const replacing = npc.replacing?.job === job.id ? npc.replacing.lines : undefined;
    if (!S.dialogueDirty || (replacing !== undefined && same(replacing, npc.dialogue?.lines || null))) takeDialogue(fresh);
    else if (job.steps[0].kind === 'write_line') {            // other lines were edited meanwhile: only the new one goes in
      const id = job.steps[0].key, find = lines => Object.values(lines || {}).flat().find(line => line.id === id);
      const now = find(fresh.lines), mine = find(npc.dialogue.lines), base = find(S.base?.lines);
      if (now && mine && base && mine.text === base.text) { mine.text = now.text; base.text = now.text; npc.dialogue.models = fresh.models; }
      else npc.new_dialogue = fresh;
    } else npc.new_dialogue = fresh;
    redrawDialogue(true);
  }

  // ---- a described character's sheet -----------------------------------------------------------------------------------
  const hasBlanks = npc => !!npc?.freeform && BLANK_FIELDS.some(key => blank(npc.profile[key]));

  /** Ask for the open character's blanks to be filled in. `unasked`: by Create itself, which says nothing when it cannot be done. */
  async function fillSheet({ unasked = false } = {}) {
    const npc = S.draft;
    if (S.outdated || !hasBlanks(npc) || asking === npc || (unasked && !choice().describe)) return;
    asking = npc;
    if (model()) showNote();
    try {
      await refresh();
      if (!model()) { if (!unasked) throw new Error(why()); return; }
      if (S.draft !== npc || sheetJob(npc)) return;
      const { first_name, last_name, age } = npc.profile;
      const { job } = await api('POST', '/api/write/sheet', { npc: npcPayload(npc), model: model().key });
      npc.sheet_job = { id: job.id, first_name, last_name, age };
      waiting.set(job.id, npc);
      afterSubmit({ jobs: [job] }, { quiet: true });
      if (S.draft !== npc) dropSheet(npc);                    // rolled again before the answer came
    } finally {
      if (asking === npc) asking = null;
      showNote();
    }
  }

  /** A new roll replaces the character a sheet is being written for: nobody will read that sheet. */
  function dropSheet(npc) {
    const job = !npc?.id && sheetJob(npc);
    if (job) { waiting.delete(job.id); api('POST', `/api/jobs/${job.id}/cancel`).catch(() => { /* it finishes for nothing */ }); }
  }

  async function sheetWritten(job) {
    if (job.status !== 'done') return showNote();             // it failed or was cancelled: Retry in the queue still fills this character in
    const asked = waiting.get(job.id), open = S.draft;
    const mine = open?.sheet_job?.id === job.id || (asked?.id && open?.id === asked.id);
    const npc = mine ? open : asked?.id ? await api('GET', `/api/npcs/${asked.id}`).catch(() => null) : null;
    const was = open?.sheet_job?.id === job.id ? open.sheet_job : asked?.sheet_job;
    waiting.delete(job.id);
    if (!npc) return;
    delete npc.sheet_job;
    const changed = fillBlanks(npc, job.steps[0].result || {}, was, path => mine && (S.locks.has(path) || S.edited.has(path)));
    if (!mine) {                                              // another character was opened meanwhile: this one goes straight to the library
      if (changed.length) await api('PUT', `/api/npcs/${npc.id}`, { ...npcPayload(npc), keep_fresh });
      return refreshLibrary();
    }
    if (changed.length && npc.id && !S.dirty) {
      S.dirty = true;                                         // (unsaved until the library has it, should the save fail)
      try { Object.assign(npc, await saveSheet(npc, () => false, { keep_fresh })); S.dirty = false; rememberSaved(); refreshLibrary(); } catch (error) { toast(error.message, 'error'); }
    }
    if (S.panelTab === 'edit') {                              // somebody may be typing here: only the boxes that changed are touched
      for (const path of changed) {
        const box = document.getElementById('f-' + path.replace('.', '-')), value = getPath(npc, path);
        if (box) box.value = Array.isArray(value) ? value.join(', ') : value;
      }
      showNote();
    } else if (S.panelTab !== 'dialogue') renderPanel();
    updateHead();
  }

  /** Above a described character's sheet: that it is being filled in, or a button that does it. */
  function sheetNote(npc) {
    if (S.outdated || !npc.freeform) return null;
    const job = sheetJob(npc);
    if (job || asking === npc) return h('div', { class: 'row' }, h('span', { class: 'spinner small' }), h('span', { class: 'hint' },
      job?.status === 'running' ? 'A local model is filling in the rest of the sheet. What you type or lock stays yours.' : 'Filling in the rest of the sheet waits for its turn in the queue.'));
    if (!hasBlanks(npc) || !model()) return null;
    return h('div', { class: 'row' }, btn('Fill in the blanks', 'zap', safe(() => fillSheet()), { cls: 'small', title: `${model().name} makes up what is still empty, to fit the description` }));
  }
  /** Only the note changes: somebody may be typing in the sheet below it. */
  const showNote = () => document.getElementById('sheet-writing')?.replaceChildren(...[S.draft && sheetNote(S.draft)].filter(Boolean));
  const sheetNoteBox = npc => h('div', { id: 'sheet-writing' }, sheetNote(npc));

  // ---- jobs and settings ------------------------------------------------------------------------------------------------
  /** Called for every job that moved on (web/queue-view.js). */
  async function onJobChange(job) {
    const kind = job.steps[0]?.kind;
    if (!KINDS.includes(kind)) return;
    S.jobs = S.jobs.map(known => (known.id === job.id ? job : known));      // (the queue puts its new list in place only after telling everybody)
    if (kind === 'write_sheet') {
      if (!isActive(job)) return sheetWritten(job);
      if (S.draft?.sheet_job?.id === job.id) showNote();
    } else if (job.status === 'done') return dialogueWritten(job);
    else if (S.draft?.id === job.npc_id) redrawDialogue();
  }

  /** After a reload: the sheet of the unsaved character that came back may have been finished meanwhile. */
  function catchUp() {
    const asked = S.draft?.sheet_job;
    if (!asked) return;
    waiting.set(asked.id, S.draft);
    const job = S.jobs.find(j => j.id === asked.id);
    if (!job) { waiting.delete(asked.id); delete S.draft.sheet_job; }
    else if (!isActive(job)) sheetWritten(job).catch(error => toast(error.message, 'error'));
  }

  function settings() {
    if (S.outdated) return null;
    const used = model(), pick = models().find(m => m.key === S.writer?.model);
    const label = m => `${m.name} · ${m.size_gb} GB${m.loaded ? ' · loaded' : ''}${optionTag(`text:${m.short}`)}`;
    const group = (name, test) => { const list = models().filter(test); return list.length ? h('optgroup', { label: name }, list.map(m => h('option', { value: m.key }, label(m)))) : null; };
    const control = h('select', { 'aria-label': 'Writing model', disabled: !models().length, onchange: event => { choice().model = event.target.value; saveRecipe(); renderSettings(); redrawDialogue(); } },
      h('option', { value: '' }, pick ? `Automatic (${pick.name})` : models().length ? 'Choose a model' : 'None found'),
      group('Tried with NPC Forge', m => m.suggested), group('Your other models', m => !m.suggested));
    control.value = models().some(m => m.key === choice().model) ? choice().model : '';
    return h('section', { class: 'adv-group' }, h('h4', { class: 'lbl' }, 'Writing'), h('div', { class: 'stack' },
      h('div', {}, h('label', { class: 'lbl' }, 'Writing model (LM Studio)'), control,
        h('p', { class: 'hint' }, models().length ? 'Writes dialogue when you press Write with local model, and what a description leaves open. It runs on your graphics card, one model at a time, so it waits its turn in the queue.'
          : `${why()} The built-in dialogue templates work without it.`),
        used ? licenceNote(`text:${used.short}`) || h('p', { class: 'hint' }, 'This model is not in the licence list. Read its own licence before you sell what it writes.') : null),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: choice().describe !== false, onchange: event => { choice().describe = event.target.checked; saveRecipe(); renderSidebar(); } }),
        h('span', {}, h('span', { class: 'name' }, 'Fill in described characters by itself'),
          h('span', { class: 'hint', style: { display: 'block' } }, 'After Create, the job, personality, manner and bio are made up to fit your description. The pictures still follow your own words.')))));
  }

  return { refresh, willFill: () => !S.outdated && !!model() && choice().describe !== false, writeButton, rewriteButton, status, newLinesNotice, fillSheet, dropSheet, sheetNoteBox, onJobChange, catchUp, settings,
    hint: () => (model() ? null : h('p', { class: 'hint' }, `Write with local model: ${why()} `, h('button', { type: 'button', class: 'linkish', onclick: openSettings }, 'Models & options'))) };
}
