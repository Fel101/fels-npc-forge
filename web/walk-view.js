// The cut-out walk on the page (clip kind 'rigged', npcgen/cutout_walk.py): one drawing of the character in mid-step, cut at its
// joints and moved like a paper puppet, side views only. Its preview walks along a ground line at the speed the clip's motion
// block gives, one frame's share of the distance a frame, as a game moves it: a planted foot that slides shows against the
// marks. Its gait and frame count are changed by drawing it again from its saved pieces (POST .../redraw: 5 to 20 seconds, no GPU).
import { S, api, assetUrl, h, isActive, toast } from './core.js';

export const GAIT_NAMES = { normal: 'Normal', old: 'Old (slow, bent knees)', brisk: 'Brisk' };
export const gaitName = id => GAIT_NAMES[id] || String(id).charAt(0).toUpperCase() + String(id).slice(1);
export const isRigged = (defs, id) => defs.find(clip => clip.id === id)?.kind === 'rigged';
export const SIDES = ['left', 'right'];
/** Whether these clips are asked for on the small body: it is ticked, and it makes every one of them. */
/** A stored clip's definition in /api/config: the small body's small_walk is the walk (its record says so in `clip`). */
export const clipDefinition = (defs, id, meta) => defs.find(c => c.id === (meta?.clip || id));
export const smallBody = (anim, clips, smallClips) => anim.body === 'small' && !!smallClips?.length && clips.every(id => smallClips.includes(id));
const PREVIEW = 150;               // the figure's size on the strip, in pixels
const STRIP = 440;                 // the strip's width before it is on the page

/** The gait and frame count to ask for: the sidebar's, unless this server's clip has no such gait or count. */
export function walkChoice(anim, def) {
  return { gait: def.gaits.includes(anim.gait) ? anim.gait : def.default_gait,
    frames: def.frames.includes(+anim.cutout_frames) ? +anim.cutout_frames : def.default_frames };
}

/** The animation request for these clips from the sidebar's settings. The cut-out walk takes its own gait and frame count
 *  (clip_frames, so the AI walk keeps its 4 or 8); asked for on its own it is asked for its side views only. With the small
 *  body ticked, and only clips the small body makes (`smallClips`), the request is for the small body (npcgen/anim.py). */
export function animationRequest(anim, clips, defs, smallClips) {
  const req = { clips, dirs: anim.dirs, frames: anim.frames, candidates: anim.candidates, mirror_left: anim.mirror_left };
  if (smallBody(anim, clips, smallClips)) req.body = 'small';
  const rigged = clips.filter(id => isRigged(defs, id));
  if (!rigged.length) return req;
  if (rigged.length === clips.length) {
    const sides = anim.dirs.filter(d => SIDES.includes(d));
    req.dirs = sides.length ? sides : [...SIDES];
  }
  const choice = walkChoice(anim, defs.find(clip => clip.id === rigged[0]));
  return { ...req, gait: choice.gait, clip_frames: Object.fromEntries(rigged.map(id => [id, choice.frames])) };
}

/** Where the figure stands after `step` frames, in pixels from the strip's left edge: it starts in the middle, moves its
 *  distance a loop one frame's share at a time (rightwards when it faces right), and comes back in at the other side. */
export function stripX(motion, frames, step, scale, width, size, dir) {
  const span = width + size;
  const along = (span / 2 + ((motion?.distance_per_loop || 0) / frames) * step * scale) % span;
  return dir === 'left' ? width - along : along - size;
}

/** The preview of one direction: the figure walking along a marked ground line, level with the feet. */
export function walkStrip(clipId, meta, dir) {
  const urls = meta.files[dir].map(f => assetUrl(f, meta.created));
  urls.forEach(u => { new Image().src = u; });                       // preload so the loop never flickers
  const motion = meta.motion || {}, canvas = motion.canvas || meta.canvas || 512;
  const baseline = motion.baseline ?? canvas * 480 / 512;            // (a walk made before the entry said where the feet stand)
  const scale = PREVIEW / canvas;
  const img = h('img', { src: urls[0], alt: `${clipId}, walking ${dir}`, draggable: false, style: { width: `${PREVIEW}px`, height: `${PREVIEW}px` } });
  const stage = h('div', { class: 'walkstage checker', style: { height: `${PREVIEW}px` } },
    h('div', { class: 'groundline', style: { top: `${(baseline * scale).toFixed(1)}px` } }), img);
  const label = S.cfg.animations.directions.find(x => x.id === dir)?.label || dir;
  const perFrame = (motion.distance_per_loop || 0) / urls.length;
  const strip = h('div', { class: 'tile anim walkstrip', dataset: { dir, gait: meta.gait || '', frames: String(urls.length), created: meta.created || '',
      perFrame: (perFrame * scale).toFixed(3), ground: (baseline * scale).toFixed(1), size: String(PREVIEW) } },
    h('div', { class: 'title' }, h('span', {}, label), h('span', { class: 'cap' }, gaitName(meta.gait || 'normal'))),
    stage,
    h('div', { class: 'cap' }, `${urls.length} frames · ${meta.fps} fps${meta.mirrored?.[dir] ? ' · mirrored' : ''}`
      + (motion.distance_per_loop ? ` · moves ${Math.round(motion.distance_per_loop)} px a loop of ${motion.loop_seconds} s (at ${canvas} px)` : '')));
  let step = 0;
  const place = () => {
    const x = stripX(motion, urls.length, step, scale, stage.clientWidth || STRIP, PREVIEW, dir);
    img.src = urls[step % urls.length];
    img.style.transform = `translateX(${x.toFixed(2)}px)`;
    strip.dataset.step = String(step); strip.dataset.x = x.toFixed(2);
  };
  place();
  S.animTimers.push(setInterval(() => { step += 1; place(); }, 1000 / meta.fps));
  return strip;
}

/** True while the character has work queued or running: the server refuses to draw the walk again then (409). */
export const characterBusy = npcId => S.jobs.some(job => job.npc_id === npcId && isActive(job));

/** The gait and frame pickers under a cut-out walk: a change draws it again and hands the new entry to `done`. */
export function walkControls(npc, clipId, meta, def, done) {
  const busy = characterBusy(npc.id);
  const why = busy ? 'Wait for this character\'s work to finish' : 'Draws the walk again from its pieces: 5 to 20 seconds, no GPU';
  const pick = (items, value, label) => {
    const el = h('select', { 'aria-label': label, title: why, disabled: busy, style: { width: 'auto' }, dataset: { walk: label.toLowerCase() } },
      items.map(([id, text]) => h('option', { value: id }, text)));
    el.value = String(value);
    return el;
  };
  const gait = pick(def.gaits.map(g => [g, gaitName(g)]), meta.gait || def.default_gait, 'Gait');
  const frames = pick(def.frames.map(n => [String(n), `${n} frames`]), meta.frames, 'Frames');
  const note = h('span', { class: 'cap hint', style: { margin: 0 } }, busy ? why + '.' : 'Changing these draws the walk again from its pieces: 5 to 20 seconds, no GPU.');
  const redraw = async () => {
    gait.disabled = frames.disabled = true;
    note.textContent = 'Drawing the walk again…';
    try {
      const got = await api('POST', `/api/npcs/${npc.id}/animations/${clipId}/redraw`, { gait: gait.value, frames: +frames.value });
      done(got.animation);
    } catch (error) {
      toast(error.message || String(error), 'error');
      gait.value = meta.gait || def.default_gait; frames.value = String(meta.frames);
      gait.disabled = frames.disabled = false;
      note.textContent = 'Changing these draws the walk again from its pieces: 5 to 20 seconds, no GPU.';
    }
  };
  gait.addEventListener('change', redraw); frames.addEventListener('change', redraw);
  return h('div', { class: 'row wrap walk-controls' }, h('label', { class: 'row' }, h('span', { class: 'cap' }, 'Gait'), gait),
    h('label', { class: 'row' }, h('span', { class: 'cap' }, 'Frames'), frames), note);
}
