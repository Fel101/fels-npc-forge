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

### Frames that aren't square, and a game's own palette

A frame size given as one number (`--frame 48`) shrinks Forge's whole working picture to a square, as it always has.
Width x height (`--frame 16x24`) fits the figure to the frame instead: it stands the frame height less 2 px tall, with
its feet one row above the bottom, so a 1 px outline fits round it.

- **One size for every clip.** Forge draws every clip with the figure at one standing height, so exports at the same
  frame and figure height (`--figure-height 22`) give a character the same size walking and fighting. The JSON's
  `figure` block records the height and scale.
- **Cut off at the edge?** If part of a view is outside the frame (a sword held out, a wide stance), the export says
  how much. `--fit` shrinks the figure until nothing is cut off and prints the height it used: give that height to
  the character's other clips. `--feet-gap 2` leaves two empty rows under the feet.
- **A game's palette.** `python -m npcgen palette save MyGame palette.hex` once, then `--palette MyGame --outline`:
  every pixel goes to the nearest palette colour, and `<name>_palette.json` says what the palette had no colour for.

```bash
python -m npcgen export kael --clip walk --preset godot --frame 16x24 --palette MyGame --outline --out out/field
python -m npcgen export kael --clip walk --preset godot --frame 64x96 --fit --out out/battle
```

Every export carries a provenance block (generator, model, seeds). `python -m npcgen reassemble <character>` redoes alignment and the
report from the stored raw frames without touching the GPU.

### Dialog busts and item icons

**Busts** are head and shoulders from the portrait and every expression, for a dialog box:

```bash
python -m npcgen export-busts kael --size 48 --palette MyGame --outline --mirror --out out/busts
```

- **The frame.** 48x48 by default, or any size or width x height (`--size 64x96` shows more of the body). Busts are 1.5
  head widths across (`--head-widths`) and start just above the hair. Pick some with `--expressions portrait,happy`.
- **One frame for the set.** Forge's expressions are a slightly smaller cut of the portrait, so each one is first lined
  up with the portrait by its outline, and all of them get the same box: a dialog that swaps expressions does not jump.
  When the hair runs off the top of the pictures, the busts are flat on top and the export says so.
- **What comes out.** One PNG per expression, a sheet (with `--mirror`, a second row flipped for a box on the other side),
  `<name>_busts.json` with the place of each on the sheet, a Godot `SpriteFrames` with an animation per expression
  (`--res-path` sets where it lives in your project), a preview page, and with a palette its report. Pixel-art
  characters shrink the pixel way; painted ones keep soft edges. A picture with a backdrop is cut out first, and one
  whose backdrop cannot be cut out is skipped and named.

**Icons** come from items' main pictures (the Items tab), in a game's palette if you like:

```bash
python -m npcgen item icons all --size 32 --palette MyGame --outline --out out/icons
```

- **The cut.** The backdrop and its floor shadow are taken away on the CPU (no ComfyUI needed), and the item fills the
  frame less a margin (`--margin 1`).
- **The angle.** Long upright things turn to the diagonal, as most RPG icons are drawn: blades point up and right,
  staffs and axes have their wide end up and right. `--angle 0` keeps the drawing as it is; any number turns it that many
  degrees.
- **What comes out.** One PNG per item, a sheet (`--columns`), `icons.json` with each icon's place, angle and item, and
  with a palette its report. An item made from measurements, with no main picture, is skipped and named.
- **Check them by eye.** At 32 px a thin dark line can stay under an item where it stood on the floor, a glass bottle
  keeps the glow of the light through it, and a small bundle (a herb) may not read at all.

The API has `GET /api/npcs/{id}/busts.zip` and `GET /api/items/icons.zip?ids=a,b` (or `ids=all`), with the same options;
MCP `export_characters` takes the format `busts`.

### The pixel game kit: a game's whole set in one export

```bash
python -m npcgen game-profile save MyGame mygame.json
python -m npcgen kit kael --profile MyGame --items all --out out/kael
python -m npcgen kit kael --profile "RPG Maker MZ" --out out/kael-mz
```

- **A game profile** says once what the game needs: its palette (saved by name, see above) and outline, and the size of
  each part: the field sprites (the walk and idle, on the normal body or the small one, in the directions it uses), the
  battle poses, the dialog busts and the item icons, and the engines its pictures are drawn with. Two are built in,
  "16-bit, 32x48" (for Godot) and "RPG Maker MZ"; `game-profile list`, `show`, `save NAME FILE.json` and `delete` keep
  a game's own. A part set to `null` is left out.

```json
{ "target": "godot", "palette": "MyGame", "outline": true, "outline_color": "#1a1c2c",
  "field":  { "frame": "16x24", "body": "small", "clips": ["walk", "idle"], "figure_height": 19, "feet_gap": 3 },
  "battle": { "frame": "64x96", "clips": ["battle_idle", "attack", "hurt", "cast", "death", "guard"],
              "directions": ["up"], "figure_height": 60, "feet_gap": 11 },
  "busts":  { "size": "48x48" }, "icons": { "size": "32x32" },
  "engines": { "portrait": "qwen2512", "edit": "qwen2511", "backup": "sensenova", "items": "ming" } }
```

- **What comes out.** `field/`, `battle/`, `busts/` and `icons/`, one Godot `SpriteFrames` for each part (its
  animations are called `walk_down`, `idle_up`, `attack`, ... whichever body drew them), `kit.json` and `preview.html`,
  which plays every part at 4x. With `"target": "png"` the parts are PNG sheets with a JSON atlas each.
- **One size for each part.** Every clip of a part has the same figure height and its feet on the same row, so the walk
  and the idle, or every battle pose, line up. With `fit` the figure shrinks until no clip of the part is cut off at the
  frame's edge. A colour limit (`max_colors`) is shared by all of a part's pictures, as a sprite's palette is.
- **What is missing is named, not skipped.** `kit.json`'s `missing` says what to make ("No guard yet: make it in the
  Animation panel"), and `notes` what to look at: directions not yet judged, a clip out of date, an idle whose front
  is still the sprite's A-pose, a picture drawn with an engine the profile does not name, and what the palette had no
  colour for. The command line prints both.
- **RPG Maker MZ.** `characters/$<name>.png` is the walk, 3 frames by 4 rows of 48x48 (down, left, right, up: a step,
  the passing frame, the other step; RPG Maker plays them 2nd, 3rd, 2nd, 1st and stands on the 2nd). `faces/<name>.png`
  holds eight 144x144 faces, 4 by 2. `sv_actors/<name>.png` is the side-view battler, 9 by 6 cells of 64x64: 18 motions
  of 3 frames, facing left, cut from the battle poses seen from the side; a motion Forge has no pose for (evade, item,
  victory, dying, abnormal, sleep) is cut from the nearest one and named in `kit.json`. Icons are 32x32 for pasting into
  `IconSet.png`. The layouts follow RPG Maker MZ's help and its engine scripts; it has not been loaded in RPG Maker yet.

The API has `GET /api/npcs/{id}/kit.zip?profile=MyGame&items=all` and `GET`, `POST` and `DELETE /api/game-profiles`;
the MCP server has `export_game_kit`.

### Drawing one view again, with the backup engine

```bash
python -m npcgen generate --ids hollis-80017c --animations idle --dirs down --redraw-views front_relaxed --edit-model sensenova
python -m npcgen generate --ids kael-37a168 --animations walk --small-body --dirs right --redraw-views right --edit-model sensenova
```

`--redraw-views` draws the reference views it names again even though they exist, with a new seed (unless `--seed` is
given); with `--edit-model` they are drawn by another engine, such as SenseNova U1.6 Edit when Qwen-Image-Edit 2511 got
one view wrong. The clip keeps the directions `--dirs` does not make: their frames, engines and report stay as they were
(the report lists them under `kept`), and a left mirrored from the right is mirrored again. A frame count other than
the kept directions' is refused before anything is drawn. The views are `right`, `up`, `front_relaxed` and `ready_<direction>`,
or with `--small-body` `down`, `right` and `up`; `--redraw-views` with no view keeps the other directions and redraws
nothing. The API takes `animations.redraw`.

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
