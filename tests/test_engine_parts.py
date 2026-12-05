"""Add a portrait's check and a failed picture's Set up ComfyUI button (web/engine-parts.js): whether the engine that will draw
is ready, from ComfyUI's own model lists, and which part a no_model message is about when engines share files."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from npcgen import comfy_setup

WEB = Path(__file__).resolve().parent.parent / "web"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")

CHECKS = r"""
import assert from 'node:assert/strict';
const { engineLacks, partForMissing, setupPartOf } = await import(process.env.PARTS);
const moss = ['diffusion_models/moss.safetensors', 'text_encoders/te.safetensors', 'vae/vae.safetensors', 'loras/moss_edit.safetensors'];

// ComfyUI not answering: not ready, whatever the engine.
assert.equal(engineLacks({ online: false }, 'image', 'moss'), null);
assert.equal(engineLacks(undefined, 'image', 'zimage'), null);
// MOSS-Image draws without its edit LoRA, and edits with it.
assert.deepEqual(engineLacks({ online: true, missing: ['loras/moss_edit.safetensors'] }, 'image', 'moss'), []);
assert.deepEqual(engineLacks({ online: true, missing: ['loras/moss_edit.safetensors'] }, 'edit', 'moss'), ['loras/moss_edit.safetensors']);
assert.deepEqual(engineLacks({ online: true, missing: moss }, 'image', 'moss'), moss.slice(0, 3));
// Another engine: what ComfyUI's lists lack; one ComfyUI could not be asked about is left to the run, as on the Models card.
assert.deepEqual(engineLacks({ online: true, engines_missing: { zimage: ['vae/ae.safetensors'] } }, 'image', 'zimage'), ['vae/ae.safetensors']);
assert.deepEqual(engineLacks({ online: true, engines_missing: {} }, 'image', 'zimage'), []);
// A ComfyUI on another computer: Set up ComfyUI cannot see its files, ComfyUI's lists can.
assert.deepEqual(engineLacks({ online: true, missing: [], engines_missing: { qwen2511: [] } }, 'edit', 'qwen2511'), []);

assert.equal(setupPartOf('image', 'moss'), 'moss');
assert.equal(setupPartOf('edit', 'qwen2511'), 'edit:qwen2511');

const parts = JSON.parse(process.env.PARTS_JSON);
const named = files => 'ComfyUI is missing ' + files.join(', ') + '.';
const qwenEdit = parts.find(p => p.id === 'edit:qwen2511'), qwenImage = parts.find(p => p.id === 'image:qwen2512');
const paths = part => part.files.map(f => `${f.folder}/${f.name}`);
// Qwen-Image-Edit 2511 lacks everything: its own weights are named first, so its part, not Qwen-Image 2512's.
assert.equal(partForMissing(parts, named(paths(qwenEdit))).id, 'edit:qwen2511');
// Only the shared VAE and text encoder are named, and 2511 has the rest: 2511, not 2512 with its weights still to come.
const shared = paths(qwenEdit).filter(p => paths(qwenImage).includes(p));
assert.ok(shared.length >= 2);
const only = parts.map(p => p.id === 'edit:qwen2511' ? { ...p, files: p.files.map(f => shared.includes(`${f.folder}/${f.name}`) ? f : { ...f, state: 'ready' }) } : p);
assert.equal(partForMissing(only, named(shared)).id, 'edit:qwen2511');
// The failed engine's files and then MOSS-Image's (it could not stand in either): the failed engine's part.
assert.equal(partForMissing(parts, `${named(paths(qwenEdit))} MOSS-Image could not draw it in its place either: ${named(paths(parts.find(p => p.id === 'moss')))}`).id, 'edit:qwen2511');
// A message that names no file: no part.
assert.equal(partForMissing(parts, 'Value not in list'), undefined);
"""


def test_the_engine_check_and_the_part_a_failed_picture_needs():
    # The real parts and their files, every file missing (a ComfyUI with nothing in it).
    parts = [{"id": p["id"], "ready": False, "files": [{"folder": folder, "name": name, "state": "missing"}
                                                       for folder, name in comfy_setup.part_files(p["id"])]}
             for p in comfy_setup.PARTS]
    checked = subprocess.run(["node", "--input-type=module", "-e", CHECKS], capture_output=True, text=True, timeout=60,
                             env={**os.environ, "PARTS": (WEB / "engine-parts.js").as_uri(),
                                  "PARTS_JSON": __import__("json").dumps(parts)})
    assert checked.returncode == 0, checked.stderr[-2000:]
