# Animation, export and model sheets

## Animation and export

```bash
python -m npcgen generate --style pixel --name "Maya Okafor" --gender female --age 34 --occupation barista \
    --portrait --sprite --animations walk --dirs down left right up --frames 4
python -m npcgen export maya --clip walk --preset grid4 --out out/hero        # sheet + JSON + preview.html
python -m npcgen export maya --clip walk --preset godot --frame 48 --dirs right --res-path res://npcs --out out/godot
python -m npcgen export maya --clip walk --preset unity --out out/unity
python -m npcgen export maya --clip walk --preset aseprite --out out/aseprite
```

| Preset | Output |
|---|---|
| `atlas` | One PNG grid (rows = directions), a JSON atlas and a `preview.html` that plays every animation |
| `grid4` | The common 4x4 hero sheet: rows down / left / right / up, four 256px frames each |
| `godot` | A PNG strip per animation and a Godot 4 `SpriteFrames` `.tres` (AtlasTexture regions) |
| `unity` | A PNG grid and Unity-friendly JSON sprite rectangles, pivots, animation order, timing and provenance |
| `aseprite` | A PNG grid and Aseprite JSON hash frames, direction tags and frame durations |

Small pixel-art frames are snapped to **one palette shared by the whole clip**, so colours never shimmer between frames.
Every export carries a provenance block (generator, model, seeds). `python -m npcgen reassemble <character>` redoes alignment and the
report from the stored raw frames without touching the GPU.

### The cut-out walk

The AI walk (`walk`) draws every frame. The cut-out walk (`walk_cutout`, "Walk, cut-out (side views)") draws one: the
character in mid-step. Forge then cuts that drawing into pieces at the joints and moves them like a paper puppet, so every
frame is the same character and the walk is smooth. It makes 12, 16, 24 (the default) or 32 frames, with a Normal, Old or
Brisk gait. Its limits:
- side views only (the left is the right one mirrored);
- it refuses a coat, robe, dress or long skirt that hides the legs: make the AI walk for those characters;
- it refuses a walk whose pieces come apart, as a short skirt's can.

```bash
python -m npcgen generate --ids orin-misfold-828e53 --animations walk_cutout --gait old --frames 32
python -m npcgen reassemble orin --clip walk_cutout --gait brisk --frames 16    # draw it again: 5 to 20 seconds, no GPU
```

It needs SDPose in ComfyUI, and SAM 3.1 helps cut the pieces. In the app:
- tick **Walk, cut-out (side views)** under Animation;
- under the finished clip, **Gait** and **Frames** draw it again;
- its preview walks along a ground line, so a sliding foot would show.

[How it was measured](animation.md#cut-out-walk), and [a picture of it](gallery.md#a-cut-out-walk).

### Walking the cut-out walk across the screen

Every clip is drawn walking on the spot. The cut-out walk (`walk_cutout`) also says how far its feet carry it: the
export's JSON has a `motion` block, in pixels at the size you exported.

| Field | What it is |
|---|---|
| `distance_per_frame` | How far to move the sprite each time its frame changes; the planted foot then stays put |
| `distance_per_loop` | The same for one loop of the walk |
| `loop_seconds`, `pixels_per_second` | The walk's speed |
| `direction_x` | `1` for the right view (it moves right), `-1` for the left; keyed like the JSON's `animations` |
| `baseline` | The row the feet stand on, the same as `anchor[1]` |

Move the sprite when its frame changes, not smoothly in between: a smooth move slides the planted foot within each
frame. The hero sheet (`grid4`) refuses the cut-out walk, because it needs four frames in each of four directions.

In Godot 4, export the right view into your project:

```bash
python -m npcgen export orin --clip walk_cutout --preset godot --dirs right --res-path res://orin --out my-game/orin
```

Then give an `AnimatedSprite2D` this script and put it where the feet should stand:

```gdscript
extends AnimatedSprite2D

var step := 0.0

func _ready() -> void:
	var atlas: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://orin/orin-misfold_walk_cutout.json"))
	var motion: Dictionary = atlas["motion"]
	sprite_frames = load("res://orin/orin-misfold.tres")
	offset.y = float(atlas["frame"][1]) * 0.5 - float(atlas["anchor"][1])    # the feet on this node's position
	step = float(motion["distance_per_frame"]) * float(motion["direction_x"]["walk_cutout_right"])
	frame_changed.connect(func() -> void: position.x += step * scale.x)
	play(&"walk_cutout")
```

An export with both views has the animations `walk_cutout_left` and `walk_cutout_right`: play one and use its own
`direction_x`. Played in a Godot scene, the planted heel stayed within 1 px of its place for each whole stance.

Each clip gets a quality report: how much the legs move, how stable the head is, how well the palette holds. Directions
that fail are flagged, not hidden.

## Model sheets

A turnaround for modelling from, or for feeding an image-to-3D tool: five panels on white (portrait, front, side facing right,
side facing left, back) at one height on one baseline, plus the stitched sheet.

```bash
python -m npcgen generate --setting western --style photoreal --name "Mabel Whitaker" --gender female --age 46 \
    --occupation storekeeper --portrait --sprite --sheet                       # all five views
python -m npcgen generate --ids mabel-whitaker-ab12cd --sheet back --pose relaxed    # redo only the back view
python -m npcgen export-sheet mabel --out out/mabel                           # each view as a PNG, the sheet, a JSON record
```

In the web app tick **Model sheet**, or use the card on a character; every view has its own refresh button, because the back
of the hair and the feet are where a view most often goes wrong. The default pose is an **A-pose** (arms clear of the body,
what 3D artists ask for); "Relaxed" keeps the arms at the sides. The sheet is drawn from the sprite, which is generated
first if the character has none. It works in every art style; **Photorealistic** is the one made for it.
