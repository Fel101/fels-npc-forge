"""The pixel game kit on the page (web/game-kit-view.js): the words the card uses for a profile, the body the profile editor saves,
the query the look and the download send, and the size the kit's animations are shown at."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")

HELPERS = r"""
import assert from 'node:assert/strict';
globalThis.document = { createElement: () => ({}) };
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
const kit = await import(process.env.VIEW);
const cfg = {
  animations: { clips: [{ id: 'walk', label: 'Walk cycle' }, { id: 'idle', label: 'Idle (breathing)' },
    { id: 'attack', label: 'Attack (experimental)' }, { id: 'guard', label: 'Guard (experimental)' }] },
  expressions: [{ id: 'happy', label: 'Happy' }, { id: 'angry', label: 'Angry' }],
  engines: { image: [{ id: 'qwen2512', label: 'Qwen-Image 2512' }], edit: [{ id: 'sensenova', label: 'SenseNova U1.6 Edit' }] },
};
const mygame = { name: 'MyGame', target: 'godot', palette: 'MyGame', max_colors: null, outline: true, outline_color: '#1a1c2c',
  field: { frame: '16x24', body: 'small', clips: ['walk', 'idle'], directions: ['down', 'left', 'right', 'up'], figure_height: 19, feet_gap: 3, fit: false },
  battle: { frame: '64x96', body: 'normal', clips: ['attack', 'guard'], directions: ['up'], figure_height: 60, feet_gap: 11, fit: false },
  busts: { size: '48x48', mirror: false, head_widths: null, expressions: ['portrait', 'happy'] },
  icons: null, engines: { portrait: 'qwen2512', edit: null, backup: 'sensenova', items: null } };

// the card says what the profile asks for, in words, without the clips' "(experimental)" tags
assert.deepEqual(kit.profileLines(mygame, cfg), [
  'Godot 4, the MyGame palette, outline #1a1c2c',
  'Field: 16x24, the small body, walk cycle and idle, all four directions, the figure 19 px tall',
  'Battle: 64x96, attack and guard, from behind, the figure 60 px tall',
  'Dialog faces: 48x48, portrait and happy',
  'Drawn with: Qwen-Image 2512 (portrait), SenseNova U1.6 Edit (backup)',
]);
const plain = { ...mygame, palette: null, outline_color: null, battle: { ...mygame.battle, figure_height: null, fit: true, directions: ['left', 'right'] },
  busts: { size: '144x144', expressions: null }, icons: { size: '32x32' }, engines: {} };
assert.deepEqual(kit.profileLines(plain, cfg).slice(2), ['Battle: 64x96, attack and guard, from the side (left and right), the figure fitted to the frame',
  'Dialog faces: 144x144, the portrait and every expression', 'Item icons: 32x32, from the items you pick below']);
assert.equal(kit.profileLines(plain, cfg)[0], "Godot 4, Forge's own colours, a dark outline");
assert.deepEqual(kit.profileLines({ error: 'unknown palette' }, cfg), ['This saved profile no longer reads: unknown palette']);
assert.equal(kit.directionWords(['down', 'up']), 'from the front, from behind');
assert.equal(kit.directionWords(['right']), 'from the side (facing right)');

// the editor sends what it shows: an empty number box as null (the server's default), a part switched off as null
const draft = structuredClone(mygame);
Object.assign(draft, { name: '  My game ', max_colors: '', outline_color: ' ', icons: null });
Object.assign(draft.field, { figure_height: '', feet_gap: '2' });
draft.busts.expressions = [];
const body = kit.profileBody(draft);
assert.equal(body.name, 'My game');
assert.equal(body.max_colors, null);
assert.equal(body.outline_color, null);
assert.equal(body.field.figure_height, null);
assert.equal(body.field.feet_gap, '2');
assert.equal(body.busts.expressions, null);
assert.equal(body.icons, null);
assert.deepEqual(body.engines, { portrait: 'qwen2512', edit: null, backup: 'sensenova', items: null });

// the look and the download ask for the same kit
assert.equal(kit.kitQuery('16-bit, 32x48', []), 'profile=16-bit%2C+32x48');
assert.equal(kit.kitQuery('MyGame', ['herb-1', 'sword-2']), 'profile=MyGame&items=herb-1%2Csword-2');

// pixel art is shown at a whole scale, 1x to 4x, at most 192 px tall
assert.deepEqual([24, 48, 64, 96, 144, 400].map(kit.previewScale), [4, 4, 3, 2, 1, 1]);

// the palette's report lines fold away; the rest stay in view
assert.equal(kit.isColourNote('Field: 4% of the figure, orange, became red (#d9542f, delta E 15): the palette has no orange close to it'), true);
assert.equal(kit.isColourNote('Busts: 0.5% of the figure, olive, became brown'), true);
assert.equal(kit.isColourNote('The fall: 0.2% of the up view is outside the 64x96 frame'), false);
"""


def test_the_card_the_editor_and_the_look_agree_with_the_server():
    checked = subprocess.run(["node", "--input-type=module", "-e", HELPERS], capture_output=True, text=True, timeout=60,
                             env={**os.environ, "VIEW": (WEB / "game-kit-view.js").as_uri()})
    assert checked.returncode == 0, checked.stderr[-2000:]


ITEMS_AGAIN = r"""
import assert from 'node:assert/strict';
globalThis.document = { createElement: () => ({}) };
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
const asked = [];
globalThis.fetch = async path => {
  asked.push(path);
  const body = path === '/api/items' ? [{ id: 'sword-1', has: { hero: true } }]
    : path === '/api/game-profiles' ? { profiles: [], targets: {} } : { palettes: [] };
  return { ok: true, json: async () => body };
};
const kit = await import(process.env.VIEW);
const settle = () => new Promise(resolve => setTimeout(resolve, 20));
let shown = 0;
const view = kit.createGameKit({ rerender: () => { shown += 1; } });
view.ensure(); await settle();
view.ensure(); await settle();
assert.deepEqual(asked, ['/api/game-profiles', '/api/palettes', '/api/items']);     // read once while nothing changes
view.itemsChanged(); view.ensure(); await settle();
assert.deepEqual(asked.slice(3), ['/api/items']);                                    // after an item changed: the items alone
assert.equal(shown, 2);
"""


def test_the_card_reads_the_items_again_after_an_item_changed():
    """An item made after the card first loaded can be picked for an icon (app.js calls itemsChanged when an item job is done
    and on the Items tab)."""
    checked = subprocess.run(["node", "--input-type=module", "-e", ITEMS_AGAIN], capture_output=True, text=True, timeout=60,
                             env={**os.environ, "VIEW": (WEB / "game-kit-view.js").as_uri()})
    assert checked.returncode == 0, checked.stderr[-2000:]
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert "if (job.status === 'done') gameKit.itemsChanged();" in app and "itemController.renderItems(); gameKit.itemsChanged();" in app
