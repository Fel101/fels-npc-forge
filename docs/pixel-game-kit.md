# The pixel game kit

A pixel-art game needs the same set of pictures for every character: field sprites that walk in four directions, battle
poses, dialog faces and item icons, all at the game's own sizes and in the game's own colours. The pixel game kit makes
that set for one character in one export, as a game profile describes it. It draws nothing: the kit is cut from the
pictures and animations the character already has, so it takes a few seconds and no GPU.

![The Game kit card in NPC Forge: a 16-bit profile, what it asks for, what to look at, and the field sprites and battle poses at the game's size](images/gallery/game-kit.webp)

## In the page

The **Game kit** card sits under the character's pictures, after Animations.

1. **Pick a game profile.** Two are built in, "16-bit, 32x48" (for Godot 4) and "RPG Maker MZ"; your own are listed
   under them. The lines under the list say what the profile asks for: the layout and colours, each part's size,
   animations and directions, and the engines your real pictures are drawn with.
2. **Pick the items** whose icons go in the kit, if the profile has item icons. The list shows the items with a main
   picture, from the Items tab.
3. **Look at the kit.** Forge makes the kit and shows it in the card:
   - **Missing**: what the character lacks for this profile, with where to make it ("No guard yet: make it in the
     Animation panel"). Make it, then look again.
   - **To look at**: directions of a clip that are not yet judged to read, a clip made before the sprite was drawn
     again, a part of a pose that runs past the frame's edge, and a picture drawn by an engine the profile doesn't name.
     The colours the palette has nothing close to are folded under one line; open it to see each one.
   - **The animations** at the game's size, each at its own frame rate, shown at 1x to 4x in whole steps so the pixels
     stay square.
4. **Download kit** saves the zip. It is made again from the same pictures, so it is the kit you looked at.

## Game profiles

**Copy and change** makes your own profile from a built-in one, which stays as it is. **Change** edits one of yours; a
new name renames it. **New** starts from "16-bit, 32x48". The bin deletes one of yours; kits already downloaded are not
changed. The editor has:

- **For**: Godot 4 (a PNG strip per animation and a `SpriteFrames` per part), PNG and JSON (a sheet with a JSON atlas
  per animation), or RPG Maker MZ (its own sheets; see [what a kit holds](#what-a-kit-holds)).
- **Colours**: a saved palette (or Forge's own colours), a colour limit for each part, the dark outline, and the
  outline's colour (one of the palette's; the darkest if left empty).
- **Parts**, each switched on or off:
  - **Field**: the frame (width x height), the body (normal, or the small body with a big head, for field sprites 32 px
    tall or less), the animations, the directions, the figure height, the gap under the feet, and **Shrink to fit the
    frame**.
  - **Battle**: the same, without the body. Battle poses stand on the normal body.
  - **Dialog faces**: the size, which faces (none picked means the portrait and every expression), and mirrored.
  - **Item icons**: the size and the icons to a row.
- **Engines**: the engine for portraits, the one for expressions, views and poses, a backup for a view the first one gets
  wrong, and the one for items. The kit names any picture another engine drew, so a quick test picture doesn't slip
  into a game.

An impossible setting is refused when you save, in words, and the editor stays open.

### Setting the numbers from your game

Measure one of the game's own sprites. The **gap under the feet** is the frame's height less the row of its lowest
pixel (counting rows from 0 at the top): the outline's row under the feet and the empty rows below it. The **figure
height** is the figure without its outline. In a 16-bit game whose field frames are 16x24, the lowest pixel was on row
21 and the topmost on row 1, so the gap is 3 and the figure 19 rows tall. Its battle frames, 64x96 from behind, had
their lowest pixel on row 85, so the gap is 11, and the figure stands about 60 rows tall.

Give the part a **figure height** to keep every character the game's size. **Shrink to fit** keeps every pose inside
the frame instead, but each character then gets its own height: in that game's 64x96 frames, fitting shrank six
characters' battle sets to 44 to 53 px, to save under 1% of the pixels of a few poses (a raised weapon, the edge of a
fall). The kit names each pose that runs past the edge, so you can decide; a 96x96 battle frame held them all at 60 px.

## Palettes

**Palettes** (on the card, and beside the palette in the editor) lists your saved palettes with their colours. Add one
from a file (a Lospec `.hex`, a GIMP or Aseprite `.gpl`, a JASC `.pal`, or a `.png` or `.gif` of the colours) or by
pasting hex codes. Deleting one says which profiles use it: they make no kit until another palette is picked.

With a palette every pixel of the kit goes to the nearest of its colours (in CIELAB), with hard alpha, and one mapping
for the whole part, so a colour doesn't flicker between frames. See
[a game's own palette](animation-and-sheets.md#frames-that-arent-square-and-a-games-own-palette) for how the colours are picked.

## What a kit holds

- `field/`, `battle/`, `busts/` and `icons/`: the parts the profile asks for, each with a Godot `SpriteFrames` whose
  animations are named after the clip and direction (`walk_down`, `idle_up`, `attack_up`), whichever body drew them.
- `kit.json`: sizes, the anchor (the feet's pixel), frame rates, the palette, the engines, what is missing and what to
  look at, and the AI label.
- `preview.html`: every part playing at 4x.
- For RPG Maker MZ: `characters/$<name>.png` (the walk, 3 frames by 4 directions), `faces/<name>.png` (eight 144x144
  faces) and `sv_actors/<name>.png` (the side-view battler, 18 motions). The layouts follow RPG Maker MZ's help and its
  engine scripts; they have not been loaded in RPG Maker MZ yet.

[The pixel game kit](animation-and-sheets.md#the-pixel-game-kit-a-games-whole-set-in-one-export) has the files, the
profile's JSON and the RPG Maker MZ layouts in full.

![Six test characters' kits in a 16-bit profile: field sprites at 16x24 on the small body, shown at 4x, walking and standing, and battle poses at 64x96 from behind, shown at 2x](images/gallery/pixel-game-kit.webp)

## Before you make the kit

The kit holds what the character has. For a 16-bit game:

1. The portrait and the expressions you want as dialog faces.
2. The walk and the idle, on the small body if the field sprites are 32 px tall or less (**Small body (a big head)** under
   Animation, in What to make). On the default walk engine the small walk's side is drawn by SenseNova U1.6 Edit and its front and
   back by the edit model, the way it read best on six test characters ([animation.md](animation.md)).
3. The battle poses, in the directions the game shows them. Some directions are still experimental; the card says which.

A view an engine got wrong (a dropped prop, a raised hand) can be drawn again with the backup engine, keeping the
clip's other directions: see [drawing one view again](animation-and-sheets.md#drawing-one-view-again-with-the-backup-engine).

## What has been checked

On six test characters in a 16-bit profile (16x24 field sprites on the small body, 64x96 battle poses from behind,
48x48 dialog faces, a 42-colour palette with a 1-pixel outline), on December 10, 2026:

- The game's own palette check passed all 109 PNGs of the six kits.
- Godot 4.7.2 loaded every kit's 18 `SpriteFrames` and passed all 355 frames: the frame size, hard alpha, every pixel in
  the palette, and the feet on the anchor row.
- RPG Maker MZ kits were written for all six (a character whose walk has no front or back view gets no character sheet,
  and the kit says why), but they have not been loaded in RPG Maker MZ.

The pictures in these kits are test pictures, drawn by Qwen-Image-Edit 2511 and SenseNova U1.6 Edit (both Apache-2.0).

## From a script or an agent

- Command line: `python -m npcgen kit <id> --profile NAME --items ... --out DIR`, and
  `python -m npcgen game-profile list | show | save | delete`.
- HTTP API: `GET /api/npcs/{id}/kit.zip?profile=&items=`, `GET /api/npcs/{id}/kit` (what the card shows: `kit.json`'s
  record and the animations), and `GET`, `POST` and `DELETE /api/game-profiles` and `/api/palettes`
  ([game-clients.md](game-clients.md#the-pixel-game-kit-api-55), [api.md](api.md)).
- MCP: `export_game_kit` ([agents.md](agents.md)).
