// Which picture engine is ready, and which Set up ComfyUI part puts in what a failed picture lacks. No page code here, so
// tests/test_engine_parts.py can run it in Node.

/** The Set up ComfyUI part that puts in an engine: MOSS-Image's is "moss" (it draws and edits), the others "image:<id>" or
 * "edit:<id>". Before 1.3.1 Add a portrait looked for "image:moss", found nothing and went ahead without the files. */
export const setupPartOf = (kind, id) => (id === 'moss' ? 'moss' : `${kind}:${id}`);

/** The files ComfyUI lacks for the engine that will draw a picture, from ComfyUI's own model lists in /api/health, so a
 * ComfyUI on another computer (whose folders Set up ComfyUI cannot look in) is judged the same way. MOSS-Image's are health's
 * `missing` less its edit LoRA when it only draws (t2i_graph does not load it); another engine's are `engines_missing`, where
 * an engine ComfyUI could not be asked about is left out, as on the Models card. null: ComfyUI is not answering. */
export function engineLacks(health, kind, id) {
  if (!health?.online) return null;
  if (id === 'moss') return (health.missing || []).filter(file => kind === 'edit' || !file.startsWith('loras/'));
  return health.engines_missing?.[id] || [];
}

/** Of the parts Set up ComfyUI has, the one a no_model message is about. Engines share files (Qwen-Image 2512 and Qwen-Image-Edit
 * 2511 load the same VAE and text encoder), so the part is the one whose missing files the message names first (the engine that
 * failed: MOSS-Image's files follow when it could not stand in either), then the one with more of them named, then the one with
 * fewer missing files the message does not name. undefined when the message names none. */
export function partForMissing(parts, message) {
  const rank = item => {
    const at = item.files.filter(f => !['ready', 'other'].includes(f.state)).map(f => message.indexOf(`${f.folder}/${f.name}`));
    const named = at.filter(i => i >= 0);
    return named.length ? [Math.min(...named), -named.length, at.length - named.length] : null;
  };
  return parts.filter(item => !item.ready).map(item => ({ item, r: rank(item) })).filter(({ r }) => r)
    .sort((a, b) => a.r[0] - b.r[0] || a.r[1] - b.r[1] || a.r[2] - b.r[2])[0]?.item;
}
