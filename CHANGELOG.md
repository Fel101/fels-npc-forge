# Changelog

What changed in each version of NPC Forge. The version is shown in the About box and by `python -m npcgen --version`.

## 1.5.3 (2026-12-26)

Bring your own finished portrait, and send a character to Altera before it has one.

### What changed for you

- **Use a picture of your own as the portrait.** **Use my own picture…** takes a finished drawing from your computer as it is,
  see-through background included. Before, a picture you added was always redrawn by a model. Expressions and the full body can
  be drawn from it, the portrait it replaces is kept, and files and cards say whether AI made it, as you tell NPC Forge
  ([how it works](docs/characters.md#your-own-picture-as-the-portrait)).
- **A new character has all its buttons after the first Save.** **Export character card**, **Start scene** and **Delete** only
  appeared once you opened the character again.
- **`python server.py --help` says what the options are.** It started NPC Forge instead.
- **A character without a portrait goes to Altera too.** **Send to Altera** and **Download CHARX** were refused until there was a
  portrait, although Altera shows the initial of someone who has none. A PNG card is the portrait itself, so that one still
  needs it ([character cards](docs/characters.md#character-cards)).
- **A page that does not start says so.** Now and then the page could stay blank when it opened, with no word of why: 1.5.2 removed
  one cause of that, but it was seen once more on a test machine. The page now loads itself once more when a file or an answer does
  not arrive within 15 seconds, and if that fails too it says what was missing, with a **Try again** button
  ([troubleshooting](docs/troubleshooting.md)).

### For other programs

API 58. Nothing was removed, and requests that worked with 1.5.2 work the same. New
([API reference](docs/api.md#changes)):

- `POST /api/npcs/{id}/portrait-upload` makes a finished picture the portrait.
- `card.charx` no longer needs a portrait, and `card-options` says whether there is one.

For contributors: a test that opens the page in Chrome takes the `page_start` fixture (`tests/conftest.py`). When the first try
failed, the test run's summary says what was missing and where the server was in the requests it had not answered.

## 1.5.2 (2026-12-24)

A text model on your own PC can now write what your characters say, the Library finds words in bios and dialogue, one button
backs it all up, and a round of fixes stops the page from losing your work.

### What changed for you

- **Dialogue written on your PC.** With [LM Studio](https://lmstudio.ai/), **Write with local model** on a character's
  Dialogue tab writes 15 lines in their own way of talking, and **Rewrite** writes one line again. A described character's
  blank fields (job, traits, goal, bio) fill in by themselves; what you typed or locked is kept, and the pictures still follow
  your own words. **Models & options → Writing** picks the model and turns the automatic part off. Nothing is sent anywhere,
  and without a text model the ready-made templates work as before ([writing](docs/writing.md)).
- **The Library finds what is written about a character.** The search box now also looks in bios, descriptions, quirks, goals,
  manner, outfits and dialogue, and the card quotes the part it found.
- **Back up the library.** **Back up…** in the Library puts everything in it, and your settings, into one ZIP in a folder you
  choose, best on another drive. It is read back in full before it is called done, and older backups are never deleted. The
  ZIP says how to bring it all back, or one character ([how it works](docs/characters.md#finding-characters-in-the-library)).
- **Unsaved work is kept.** Rolling again or opening another character asks before it replaces what you edited by hand, a
  reload brings unsaved work back, and what you type after a new character's first Save is saved by the next one. Before, it was
  lost.
- **Two tabs, or you and an AI agent, can edit the same character.** Both sets of changes are kept; the page asks only when
  both changed the same field.
- **Pictures wait for ComfyUI.** A job asked for on the page while ComfyUI is closed waits, says so, and goes on by itself once
  ComfyUI runs.
- **Back, Forward and links work.** Every tab and character has an address of its own.
- **A quicker, calmer page.** With ComfyUI closed, the page no longer waits two seconds for it when it opens (0.35 s now). It no
  longer jumps to a tab you had left, and no longer opens blank now and then (7 of 90 loads before, none after). The Library can be
  sorted, has **Select all**, and ticking a character is instant with hundreds of them (0.24 s before, on 878). Finished jobs
  leave the queue after a day.
- **A skeleton no longer costs a 3D model its hand or its cape.** A cleaned-up model can have a second hand painted on its
  clothes, from the side pictures, and the skeleton step took that one for the real hand and cut the real one off; a long cape
  came apart along both arms and was lifted by a wave. On the three models this happened to, 2,022, 102 and 88 faces were cut
  before and none are now. Give such a model its skeleton again to repair it ([rigging](docs/rigging.md)).
- **No second hand painted on the clothes.** The side pictures' arms hang straight down, so **Clean up + paint from pictures**
  could paint a spare hand and forearm on a tunic, an apron or a skirt. It now finds the hands first and paints around them, half a
  minute to a minute more. It needs SDPose in ComfyUI, as the skeleton does; without it the job says so and paints as before.
  Clean up an older model again to be rid of its spare hand ([how it works](docs/model-cleanup.md)).
- **Better grammar in the dialogue templates:** "an innkeeper", "an FBI agent". A described ferrywoman or fisherman now gets the
  gender the word says.

### For other programs

API 57. Nothing was removed, and requests that worked with 1.5.1 work the same; the files NPC Forge shares with Voice Lab and
Altera are unchanged, so neither needs an update. New:

- `GET /api/search?q=` looks through the characters' texts, and `GET` and `POST /api/backup` (with `/stop` and `/folder`) make a
  backup.
- `GET /api/writer`, `POST /api/npcs/{id}/dialogue/write` and `POST /api/write/sheet` write with a local model
  ([writing](docs/writing.md#for-other-programs-api-56)).
- `wait_for_comfy` in a job's options makes it wait for a closed ComfyUI. Without it a job still fails at once with `comfy_down`.
- A character saved with `was`, the version it started from, is merged field by field, and answers 409 when both sides changed
  the same one. A dialogue saved with `was` answers 409 when it was changed meanwhile. Without `was` both are saved as before.
- A fault inside NPC Forge now answers 500 and is written to its window. Some of them used to answer 404, "Not found".
- The MCP server's 13 tools say what they change, return and replace.

For contributors: the routes moved from `server.py` to `npcgen/api/`, one file per subject, and the job steps to
`npcgen/picture_steps.py` and `npcgen/model_steps.py` ([files](docs/files.md)). An add-on is given the same `host` as before.

## 1.5.1 (2026-12-12)

Two fixes found while making the 1.5.0 videos.

### What changed for you

- **A two-handed attack seen from behind ends out to the side.** "Low in front" after the blow read as toward the camera,
  so the back view drew the hands and the weapon on the character's back (4 of 4 seeds on one hero). The back view now
  ends the blow out to one side, where it can be seen: 0 of 3 seeds drew it on the back.
- **Preview pages are light.** The `preview.html` that comes with an exported animation, dialog busts and a game kit now
  shows the frames on a light checkerboard, and so does the Game kit card in both the light and the dark theme. Dark
  outlines and dark clothes were hard to see on the old dark ground.

### For other programs

API 55, unchanged.

## 1.5.0 (2026-12-11)

The pixel game kit: a game's field sprites, battle poses, dialog faces and item icons in its own palette and
sizes, in one export.

### What changed for you

- **Export an animation in a game's own palette.** Give the export a palette (a Lospec `.hex`, a GIMP `.gpl`, a JASC
  `.pal`, a palette `.png` or `.gif`, or pasted hex codes) and every pixel of every frame goes to the nearest of its
  colours, with hard alpha and one mapping for the whole clip, so nothing flickers. An optional limit keeps at most N of
  its colours (SNES sprites had 15), and the outline can be any palette colour (the darkest by default). On five 16-bit
  characters' walks in a 42-colour game palette, the game's own palette check passed 20 sheets of 20.
- **A palette report comes with it** (`<name>_palette.json`, and on the command line): the colours used, how far the
  drawing had to move, and what the palette had no colour for, such as "13% of the figure, dark teal, became green
  (#2f5d3a): the palette has no teal close to it". Shadows going black are not counted as changes.
- **Save palettes by name** in the library: `python -m npcgen palette save MyGame palette.hex`, then
  `export --palette MyGame`. Also `palette list`, `show` and `delete`, the routes `GET`, `POST` and `DELETE /api/palettes`,
  and `palette`, `max_colors` and `outline` on the MCP server's `export_characters`.
- **Frames that aren't square.** Export at width x height, such as `--frame 16x24` for field sprites or `64x96` for
  battle sprites. The figure fills the frame height less 2 px, its feet one row above the bottom, so an outline fits.
  One number (`--frame 48`) frames exports as before. Every manifest says the frame's width and height: the atlas
  JSON, the Godot `.tres` regions, Unity's rects and pivots, and Aseprite's frames.
- **The same size in every clip.** Forge draws every clip at one standing height, so a figure height
  (`--figure-height`) gives a character one scale across clips. The JSON's `figure` block records it. An export
  says when part of a view falls outside the frame, and `--fit` shrinks the figure until none does. `--feet-gap`
  sets the empty rows under the feet. The API's export route and MCP `export_characters` take the same options.
- **Dialog busts.** `export-busts` (and `GET /api/npcs/{id}/busts.zip`, MCP format `busts`) makes head-and-shoulders
  busts from the portrait and every expression, 48x48 or any width x height, in a game's palette if you like, with a
  flipped set for the other side of the dialog box. Each expression is lined up with the portrait by its outline, so a
  dialog that swaps expressions does not jump. Out: PNGs, a sheet, a JSON record and a Godot `SpriteFrames`.
- **Item icons.** `item icons` (and `GET /api/items/icons.zip`) makes 16, 24 or 32 px icons from items' main pictures:
  the backdrop and floor shadow cut away on the CPU, the item fitted with a 1 px margin, and swords, staffs and axes
  turned to the diagonal. On twelve items and five characters' busts in a 42-colour game palette, the game's own
  palette check passed 59 pictures of 59, and Godot 4.7 loaded every one.
- **A standing front with the arms down.** The idle's front was the full-body sprite, which holds its arms out from
  the body. An idle with a front now draws one more reference view, the front with the arms lowered, still holding
  what the sprite holds, and is made from it. The sprite keeps its pose for the walk, the rig and 3D. An idle made
  before keeps its old front until it is made again. On six characters the arms came down on all five that held them
  out; SenseNova U1.6 Edit kept every staff, sword, shield, bow and tankard, Qwen-Image-Edit 2511 all but the tankard.
- **Battle poses, reworded (experimental).** Attack, hurt, cast, fall and guard are four poses each, worded for where
  the character is seen from: `up` is from behind, as in a rear-view battle. The attack is worded for the character's
  weapon (`--weapon`, `animations.weapon`: auto from the appearance, unarmed, one-handed, two-handed, staff or bow), and
  every battle pose names it. The cast lights up only when the spell is released, and the fall starts on its feet.
  The battle idle stands in a drawn ready stance, one per direction, made from the relaxed views. Battle poses are
  drawn square, so a swung sword or a fall stays inside the picture, and keep one scale for each direction (`figure_h`),
  so a raised weapon is not shrunk and a fall is not blown up (its kneeling frames, which the model draws zoomed in, are
  held to a body's height); an export with a figure height keeps the hero the walk's size. The report flags frames cut off at the edge and neighbouring frames that repeat one pose. Each clip lists the
  directions not yet judged (`experimental_directions`). The flat ground shadow the model draws under a kneeling or
  fallen figure is cut out with the backdrop.
- **A small body for field sprites (experimental).** At 16x24 the normal body's head is about 3 px tall. With
  `--small-body` (`"body": "small"`, MCP `small_walk`) Forge redraws the character from the portrait with a big head,
  about 2.5 heads tall, and makes the walk, run and idle from it. They are stored beside the normal body's as
  `small_walk`, `small_run` and `small_idle`, so a character keeps both, and export like any clip (`--clip
  small_walk`). It needs the portrait, not the sprite. On "auto" the walk engine draws the small walk's side only and
  the edit model its front and back: on six characters at 16x24 in a 42-colour game palette, SenseNova U1.6 Edit's side
  walk read for 6 of 6 where Qwen-Image-Edit 2511's slid for 3, and Qwen's walk from behind and from the front read for
  5 of 6 each where SenseNova's back showed the costume's front for 5. Drawn that way, the walk and the idle read in
  every direction.
- **The pixel game kit: a game's whole set in one export.** `python -m npcgen kit kael --profile MyGame --out DIR`
  (and `GET /api/npcs/{id}/kit.zip`, MCP `export_game_kit`) writes the field sprites, battle poses, dialog busts and item
  icons a game profile asks for, a Godot `SpriteFrames` for each part, `kit.json` and a preview page at 4x. Every clip
  of a part has one figure height and its feet on one row, and a colour limit is shared by the whole part. What the
  character lacks is named, not skipped ("No guard yet: make it in the Animation panel"), with what to look at:
  directions not yet judged, a clip out of date, an idle still standing in the sprite's A-pose, a picture drawn by an
  engine the profile does not name.
- **Game profiles.** A profile says once what a game needs: palette, outline, and each part's size and directions, and
  the engines its pictures are drawn with. "16-bit, 32x48" and "RPG Maker MZ" are built in; `game-profile save MyGame
  mygame.json` (or `POST /api/game-profiles`) keeps a game's own.
- **RPG Maker MZ's layouts.** Its profile writes a `$` character sheet (the walk, 3 frames by 4 directions at 48x48),
  a face sheet (eight 144x144 faces) and a side-view battler (18 motions of 3 frames at 64x64, facing left), with the
  motions Forge has no pose for cut from the nearest one and named. Not yet loaded in RPG Maker MZ itself.
- **The Game kit card on the character's page.** Pick a game profile, see what it asks for, pick the items for icons,
  and **Look at the kit**: what is missing, what to look at, and every animation playing at the game's size, before
  **Download kit**. The profile editor (layout, palette, colour limit, outline, each part's size, animations and
  directions, faces, icons and engines) and the palette picker (from a `.hex`, `.gpl`, `.pal`, `.png` or `.gif`, or
  pasted hex codes, shown as swatches) are dialogs of their own. `GET /api/npcs/{id}/kit` is what the card shows.
- **The small body on the page**: **Small body (a big head)** under Animation, for the walk, run and idle.
- **Draw one view again, keeping the rest.** `--redraw-views front_relaxed` (`animations.redraw`) draws the named
  reference views again with a new seed, and with `--edit-model sensenova` by the backup engine, while each clip keeps
  the directions `--dirs` does not make. A frame count that would not match them is refused before the GPU runs.
- **Full-body sprites stand in an A-pose on every engine, with the arms angled down.** The sprite asked for arms "raised
  about 45 degrees", and every engine read that as up: arms held level or over the head, some with a hand cut off by the
  frame's edge. 1.4.0 fixed it for MOSS-Image Edit only. A check on five 16-bit characters found the same on Qwen-Image
  2512, Qwen-Image-Edit 2511 and SenseNova U1.6, from words and from the portrait (23 of 25 sprites), and on MOSS-Image's
  own sprite (9 of 14, an elf alchemist on the 8 GB laptop test among them). Every sprite now asks for the arms angled
  down, with the legs straight: no arm at shoulder height on any of those 39. This matters most for the walk and the model
  sheet, which start from the sprite. A bow or sword the character carries can still touch the edge.
- **Set up ComfyUI names its exception.** A size ticks only what needs at most a third of the PC's RAM beside the card,
  but when nothing does (an 8 GB card), it ticks MOSS-Image anyway. The dialog now says so, and that it then uses more:
  close other programs while it draws.

- **From a photo frames the portrait like a text portrait.** The photo prompt named the whole outfit, trousers and boots
  too, and never said where the picture ends, so Qwen-Image-Edit 2511 drew a whole figure with a small face where a
  head-and-shoulders portrait was wanted. It now names only what the portrait shows of the outfit, says where the
  picture ends, and follows the portrait framing option (head and shoulders, half or full length). Checked on Qwen-Image-
  Edit 2511 at Standard with boots in the outfit: head and shoulders. The prompts preview shows the photo prompt too.
- **The Batch card says a batch does not use your photo.** Generate batch rolls new characters from words; only
  **Generate** on the character you are editing draws from the photo.
- **Qwen-Image-Edit 2511 on a 32 GB card: a note in the setup guide.** On the card measured, ComfyUI's dynamic VRAM
  loader made its two-picture drawings (the animation and battle poses) about ten times slower, and
  `--disable-dynamic-vram` brought them back to about 21 s. What that switch costs is in
  [comfyui-setup.md](docs/comfyui-setup.md#if-qwen-image-edit-2511-crawls-on-a-32-gb-card).

### For other programs

API 55. New routes: `GET /api/npcs/{id}/kit` (what the Game kit card shows) and `kit.zip`, `GET`, `POST` and `DELETE`
`/api/game-profiles` and `/api/palettes`, `GET /api/npcs/{id}/busts.zip` and `GET /api/items/icons.zip`. The export
route takes a frame as width x height, `figure_height`, `fit`, `feet_gap`, `palette`, `max_colors` and `outline`. An
animation request takes `weapon`, `"body": "small"` and `redraw`; `GET /api/config` lists `animations.small_body` and
the battle clips. A record can hold the battle clips (`battle_idle`, `attack`, `hurt`, `cast`, `death`, `guard`), the
small body's clips (`small_walk`, `small_run`, `small_idle`) and views (`small_down`, `small_right`, `small_up`), and
the relaxed and ready views. The MCP server adds `export_game_kit` (13 tools), and `export_characters` takes `palette`,
`max_colors`, `outline` and the `busts` format.

## 1.4.0 (2026-12-08)

Pictures on 12 and 16 GB cards, measured again with the PC's RAM in mind.

### What changed for you

- **A 12 GB size.** Cards of about 12 GB had the 8 GB size's models. They now have their own: MOSS-Image for portraits
  and edits, and full-body sprites with MOSS-Image Edit and 3D models with Hunyuan3D 2.1 made from them (about 52 s a
  sprite and 88 s a model), which 8 GB cards don't get. **Set up ComfyUI** ticks 20.7 GB of files for it.
- **Expressions with MOSS-Image Edit on 12 to 24 GB cards.** About 33 to 50 s an edit there, against Qwen-Image-Edit
  2511's 60 to 65 s, with half the RAM, and the face stays. The full 32 GB card keeps Qwen-Image-Edit. A model you chose
  stays chosen; Your PC's **Use these models** switches.
- **Your PC counts the RAM.** On a smaller card ComfyUI keeps what doesn't fit in the PC's RAM and streams it across, so
  Your PC now reads the PC's RAM too. Below 32 GB, a size starts with a model only when it uses at most a third of the RAM
  beside the card, and Your PC lists the others with the RAM they need. With 64 GB of RAM, 12 to 24 GB cards start with
  Qwen-Image 2512 for portraits; with 16 GB, they start with MOSS-Image. **Set up ComfyUI** ticks the same way and leaves
  the rest for you to tick.
- **A slow model stays your choice.** SenseNova U1.6 was refused on any card below about 20 GB, though it runs on 8 to
  16 GB cards at about a minute a picture. A big model now starts when the free RAM and card memory together match a card
  size it was measured on (SenseNova on a 16 GB card: about 10 GB of free RAM). On such a card a full card no longer
  counts as a crawl, and a picture may take twice the longest one measured there. A refused picture says what was free
  and how much it needs.
- **The RAM guard scales with the PC.** A picture stopped when less than 8 GB of RAM was free, which stopped Z-Image Turbo
  every time on a 32 GB laptop. It now stops below 12% of the PC's RAM, between 3 and 8 GB (3.8 GB on a 32 GB PC), and the
  message says how much was free and what the limit was.
- **The hardware notes** ([hardware.md](docs/hardware.md)) have the new measurements: every size from 8 to 32 GB, the RAM
  each model needs beside the card, and how it was measured. The setup guide's table
  ([comfyui-setup.md](docs/comfyui-setup.md)) has the new sizes and downloads.
- **Idol's notes** ([model-import.md](docs/model-import.md)) have a section of their own, with the two settings it has
  (the picture it starts from and its detail) and a run timed on 2026-12-07: 90 s on a 32 GB card. They had sat inside
  Trellis2's section, so Trellis2's settings and times read as Idol's.
- **Sprites with MOSS-Image Edit stand in an A-pose.** MOSS-Image Edit read the usual pose words as arms up, and raised
  them in every sprite it drew. It now gets wording it reads as arms down and apart (six of six in the check), and is told
  to keep the character's age and the card's distinguishing features, which it often dropped (an elf lost her pointed
  ears until they were named).
- **Closing NPC Forge during a job frees the card.** A job still running when NPC Forge closed left ComfyUI's models on
  the card, so the next program to use the GPU found it full. NPC Forge now unloads them whenever it made anything since
  the last unload.
- **A cancelled request is not a server error.** On Windows, a page that stopped waiting for an answer printed two
  tracebacks in NPC Forge's window. It is now ignored, like the other ways a connection can end.

### For other programs

API 54, unchanged. `GET /api/health` adds `ram_total_mb`, the RAM of the PC ComfyUI runs on. Its `your_pc` adds `ram_mb`,
`ram_room_mb`, `more_ram` (what needs more RAM beside the card than a starting model may use, each with `ram_gb`),
`start_ram_gb`, and `ram_gb` on each `slow` item; `your_pc.tier` can be `"12"`. A request that names no engine on a 12 to
24 GB card gets `moss` for `edit_model`. `GET /api/comfy-setup`'s `tiers` has `"12"` and follows the RAM, which it returns
as `ram_mb`. A picture refused for memory still fails with code `low_memory`; its message names the free RAM and the
limit. `scripts/measure_gpu.py` has four new jobs (`sprite-moss`, `3d-hunyuan21-moss`, `expressions-moss-zimage`,
`expressions-sensenova`), `--no-helper`, and `--table <runs> <table> --keep`.

For contributors: CI runs Ruff (`ruff check .`, the rules in `ruff.toml`: syntax errors, undefined names, unused imports
and variables, as in Voice Lab), and the code passes it. CONTRIBUTING.md has the command.

## 1.3.3 (2026-12-06)

Small fixes from a third test on the NVIDIA laptop (RTX 5070, 8 GB).

### What changed for you

- **"Cannot reach ComfyUI" without Windows' own words.** When ComfyUI closed between two of a job's requests, the job's
  message ended with Windows' text in brackets: `[WinError 10061] No connection could be made because the target machine
  actively refused it`. It now ends at "Is ComfyUI running?", and Windows' words go to NPC Forge's console window
  instead. When ComfyUI is running but doesn't answer in time, the message says so.
- **The setup guide covers 8 GB cards** ([comfyui-setup.md](docs/comfyui-setup.md)). It lists the 8 GB size with
  MOSS-Image (4 files, 13.3 GB), which 1.3.2's guide left out. The Trellis2 page ([model-import.md](docs/model-import.md))
  adds the laptop's run: the 3D shape in about 16 minutes on the 8 GB card, with every other program closed.

### For other programs

API 54, unchanged. A job that cannot reach ComfyUI still fails with code `comfy_down`, or `comfy_busy` when ComfyUI did not
answer in time; only the end of the message changed.

## 1.3.2 (2026-12-05)

Fixes from a second test on the NVIDIA laptop (RTX 5070, 8 GB).

### What changed for you

- **An 8 GB card draws with MOSS-Image.** NPC Forge picked no picture model for a card from 8 to 15 GB, so a portrait
  fell back to Qwen-Image 2512, which needs a 24 GB card, and the queue's button offered its 22 GB download. A card of
  about 8 GB now has its own size: it starts with MOSS-Image for portraits and for edits, and **Set up ComfyUI** ticks its
  13.3 GB of files. On the RTX 5070 it took about 40 s a portrait and 70 s an expression. Your PC suggests keeping **One
  model at a time** on there. Bigger cards keep the models they started with, and a model you chose stays chosen.
- **A card smaller than 8 GB** still starts with no picture model. The queue's **Set up ComfyUI…** button on its failed
  picture now opens Models & options, where Your PC says what to try, instead of ticking a download the card can't run.
- **A Cast voice picked from Voice Lab's list keeps what it is made from.** A voice designed from words, or a voice model's
  own, goes on the character card without the question about a real person's permission. A voice made from a recording
  still asks, and so does a voice from a Voice Lab older than 1.0.1. A character whose voice was picked in 1.3.1 is filled
  in from Voice Lab when its card is made, so nobody needs to pick it again.
- **One NPC Forge per port.** On Windows, a second NPC Forge could start on a port another one already listened on, and
  the two answered there in turn. The second now stops and says the port is in use.
- **A plain message when ComfyUI stops.** When ComfyUI closed the connection in the middle of a job (often out of
  memory), the job said `ConnectionResetError: [WinError 10054]`. It now says that ComfyUI stopped while it was working,
  where to see why, and to start it again; the job's later steps are not tried.
- **The hardware notes** ([hardware.md](docs/hardware.md)) have MOSS-Image's measurements: on the R9700, and on the
  8 GB laptop card.

### For other programs

API 54, unchanged. `GET /api/health`'s `your_pc.tier` can be `"8"`, and `small_card` is true below it. A request that names
no engine on an 8 GB card gets `moss` for `image_model` and `edit_model`. A job ComfyUI drops in the middle of an answer
fails with code `comfy_down`. `scripts/measure_gpu.py` starts MOSS-Image's expressions from its own portrait and records
each run's card.

## 1.3.1 (2026-12-05)

Fixes from a test on an NVIDIA laptop (RTX 5070, 8 GB).

### What changed for you

- **The four-picture 3D shape (Trellis2) works with the Trellis2 node pack as published.** NPC Forge used to send an
  attention setting (`sdpa`) that only a patched copy of the pack accepts, so ComfyUI refused the job everywhere else
  ("Value not in list"). It now asks the pack which settings it takes. NPC Forge's patch for the pack, for AMD cards and
  RTX 50 cards, is in [docs/trellis2](docs/trellis2/npcforge-trellis2.patch), with the tested setups:
  [what it needs](docs/model-import.md#what-it-needs).
- **Set up ComfyUI says what it does not install.** Trellis2 also needs the node pack and its Pixal3D models, which you
  put in yourself: the dialog says so beside the tick box and again when it has finished, where it used to say "ComfyUI
  can use the files now".
- **A card smaller than 16 GB is told so.** Your PC used to call an 8 GB card "too small for pictures", and a portrait
  then failed asking for Qwen-Image's 31.8 GB of files. Your PC now says no picture model is measured for a card that size
  yet, and how to try one anyway; a picture that fails for missing files says the same.
- **A failed picture offers Set up ComfyUI.** When a picture fails because its model files are missing, its job in the
  queue has a **Set up ComfyUI…** button that opens the dialog with the right part ticked.
- **Add a portrait checks the right model.** With MOSS-Image chosen it looked for the wrong part, found nothing and
  went ahead without the files. It now asks ComfyUI which files it has, so a ComfyUI on another computer is checked the
  same way, and MOSS-Image's edit LoRA is needed only to edit. A character with a photo is checked for its edit model,
  which draws that portrait.
- **MOSS-Image no longer stands in without its files.** With **Fall back to MOSS-Image** on, a picture whose engine
  could not draw it went to MOSS-Image even when MOSS-Image was not installed, and ComfyUI's refusal hid the first reason.
  Both reasons are now said, and nothing is sent.
- **A job ComfyUI drops ends in seconds.** When ComfyUI's worker died with an error, or ComfyUI was restarted during a
  job, NPC Forge waited out the job's whole time limit (an hour for 3D). It now notices within half a minute and says
  what happened.
- **A moved NPC Forge starts again.** An installed copy moved to another folder or drive did not start, because its
  Python environment named the old folder. `start.bat` now points it at the folder's own Python. The Start menu shortcut
  still points at the old folder: start `start.bat` in the new one, or run Setup again.
- **The README** gives the Setup file's size as about 48 MB, and links the [itch.io page](https://fel101.itch.io/fels-npc-forge).

### For other programs

API 54, unchanged. `GET /api/health`'s `your_pc` has `small_card`: true for a graphics card smaller than the smallest
measured tier. A job that ComfyUI dropped fails with code `error` and says so.

## 1.3.0 (2026-12-04)

A smooth side-view walk, cut from one drawing.

### What changed for you

- **The cut-out walk.** Tick **Walk, cut-out (side views)** under Animation. Forge draws the character once, in mid-step.
  SDPose finds the joints and SAM 3.1 the pieces (leg, boot, sleeve, forearm, hand), and the pieces are moved like a paper
  puppet. The result is a walk of 12, 16, 24 or 32 frames with a **Normal**, **Old** or **Brisk** gait. Every frame comes
  from the same drawing, so the face and clothes never flicker, and the passing steps always bring the legs together, where
  the AI walk's separate drawings often kept the feet apart. It needs SDPose in ComfyUI; SAM 3.1 helps cut the pieces.
  SenseNova U1.6 Edit draws the step when it is set up and the card has the 19 GB it needs, otherwise the job's edit model
  does (`--walk-model`, or `walk_model` in the API and MCP). How it works and what it was measured on:
  [the animation notes](docs/animation.md#cut-out-walk), and [a picture of it](docs/gallery.md#a-cut-out-walk).
- **Change the gait or the frame count in seconds, without ComfyUI.** The walk's pieces are saved with it, so the page's
  **Gait** and **Frames** pickers, `python -m npcgen reassemble <id> --clip walk_cutout --gait old --frames 32` and the MCP
  tool `redraw_walk` draw it again in 5 to 20 seconds.
- **The feet don't slide in a game.** The walk and its exports say how far it travels a frame, at the exported size, so a
  game can move the sprite at the speed the feet move.
  [Moving it in a game](docs/animation-and-sheets.md#walking-the-cut-out-walk-across-the-screen) has a Godot example. In
  Godot 4.7, Forge's own export, moved that way, kept the planted heel within 1 px. The hero sheet (`grid4`) refuses it,
  because it needs four directions.
- **What it does not do.**
  - It makes the left and right views only. Front and back walks stay with the AI walk.
  - A long coat, robe, dress or long skirt hides the legs, so the walk is refused, with the reason and a suggestion to
    make the AI walk. A short skirt that the pieces cut apart is refused too.
  - Before a walk is saved, Forge checks it for see-through gaps and loose pieces, and flags any over 50 px. A walk that
    comes apart is refused, and so is one whose step SDPose cannot read. Re-roll to draw a new step: a voxel character
    in the tests was refused in 8 of 14 steps.
  - SenseNova can change a character a little, and the walk keeps whatever the step drawing has. In the tests a
    grey-haired man came out dark-haired in every run, and a woman's skin came out lighter. Five ways of giving SenseNova
    more of the character did not fix it.
- **Measured on seven characters** in six styles (fairy-tale, stylised 3D render, voxel, 16-bit pixel art, chibi and
  semi-realistic), through the app: the five in trousers walk, and the two in dresses are refused with their reasons.
  Pixel art works, because the walk is made at full size and pixelated when it is exported.
- **The licence report lists SDPose and SAM 3.1** for a character with a cut-out walk.
- **The gallery shows a rigged 3D model**: its mesh, its skeleton and five of its 85 animation clips, rendered from the
  file as Forge saved it.

### For other programs

API 54. The clip `walk_cutout` takes `animations.gait` and `animations.frames` (`animations.clip_frames` gives it its own
frame count beside the AI walk), and `options.walk_model` picks the engine that draws its step.
`POST /api/npcs/{npc}/animations/walk_cutout/redraw` draws it again without ComfyUI. The clip and its exports carry a
`motion` block. MCP: `make_characters` and `generate_assets` take `cutout_walk` and `walk_model`, and the new tool
`redraw_walk` makes 12 tools ([API](docs/api.md#changes), [agents](docs/agents.md)).

## 1.2.1 (2026-12-02)

Fixes for the suite and the docs.

### What changed for you

- **NPC Forge answers quickly when ComfyUI is not running.** Voice Lab's **Connected apps** could list NPC Forge as not running,
  because NPC Forge's status check took about two seconds to answer with ComfyUI off. The check now gives up on ComfyUI after
  one second.
- **The Body Designer is described as not available in this release,** in the 3D models, items, glasses and rigging pages. They
  no longer point at notes that are not published.

## 1.2.0 (2026-12-01)

A new built-in picture engine, two more picture engines and a 3D generator that makes colour.

### What changed for you

- **The built-in picture engine is now MOSS-Image** (Apache-2.0), in place of Mage-Flow, whose authors released it for
  research only. MOSS-Image draws and, with its edit LoRA, edits, in about 13 GB of VRAM. It is still not the default:
  Qwen-Image 2512 and Qwen-Image-Edit 2511 are. The prompts were first tuned on Mage-Flow, so check a few pictures when you
  pick it. A page, a `config.json` or a script that had chosen Mage-Flow gets MOSS-Image, and other choices stay as they
  were.
- **Pictures drawn before 1.2 keep their licence badge.** Mage-Flow's pictures recorded no engine, so a picture with none is
  still counted as Mage-Flow's (not cleared). MOSS-Image records its name on every picture it draws, including one it draws
  because the chosen engine could not.
- **Two more picture engines: SenseNova U1.6 and Ming Image 0.2 Design.** Pick them in Models like the others; the defaults
  do not change. **SenseNova U1.6** (Apache-2.0) draws, reads its own picture and corrects it, up to five passes of eight
  steps, in about 30 s and about 18 GB of VRAM. It was trained at about 4 megapixels, so check its smaller pictures. **Ming
  Image 0.2 Design** (MIT) is a design model for posters, layouts and lettering that also draws ordinary pictures in 12
  steps. Its text encoder alone is 18 GB, so it needs about 30 GB of free VRAM, more than any other engine here. Both
  leave their templates' prompt enhancer off, so the wording NPC Forge builds reaches the model as written.
- **A new 3D generator: Idol.** Sperid Labs' fine-tune of TripoSplat (Apache-2.0) makes shape **and colour** from a single
  picture, where Hunyuan3D and Trellis2 make shape only, in about 1-2 minutes. Its colour is on the mesh's vertices, so the
  clean-up now carries vertex colour into the texture and lets the pictures refine it; a model with no colour of its own
  still gets the blank texture it always had. Choose it in Models (**Idol**, `--three-d-model idol`), with **Idol detail**
  (draft or standard) and **Idol picture** (the model sheet's front or the sprite). It reads DINOv3, so it carries that
  licence's conditions ([licences](docs/licences.md)).
- **Set up ComfyUI** offers MOSS-Image, SenseNova U1.6, Ming Image 0.2 Design and Idol, each pinned to its exact files. No
  card size ticks them for you: they were not measured on the smaller cards.
- **3D models start from the model sheet's front picture.** Hunyuan3D and Idol default to the sheet's straight-on front
  picture, made first if missing: the shape then lines up with the side and back pictures, so painting it from them works
  much better. The full-body sprite stays selectable for either.
- **The full-body sprite stands in an A-pose**, arms raised about 45 degrees and hands well clear of the hips. A plain
  standing sprite came out about 0.27 as wide as it was tall and left a 3D generator to guess the arms; the same character
  and engine measured 0.65 with the new wording.
- **High quality pictures are drawn at their size.** The big engines now draw up to 2 megapixels (it was 1.1), so High
  quality's 1.57 MP sprite is no longer drawn smaller and scaled up. A 2 MP picture needs more free VRAM; an engine that
  cannot get it says so instead of drawing something worse.

### For other programs

API 53. The built-in engine's id is `moss` (a request or `config.json` that names `mage` gets it), with `sensenova`, `ming` and the
`idol` 3D generator, and `GET /api/config` adds `three_d_idol_sources` and `three_d_idol_qualities`
([API](docs/api.md#changes)).

## 1.1.1 (2026-11-27)

Fixes after 1.1.0, and NPC Forge now waits for the other Fel's Studio apps before it takes the graphics card.

### What changed for you

- **A character sheet first.** A new page starts with **Make a character sheet**: roll a character, change anything and
  **Save** it, all on the CPU with no downloads. **Add a portrait** on the sheet checks what that portrait needs and opens
  **Set up ComfyUI** for it when ComfyUI or its model is missing. Setup's last page no longer offers Set up ComfyUI.
- **One model at a time waits its turn.** Before it draws, NPC Forge waits for Voice Lab and Altera to finish what they are
  doing, then takes the card alone and only then unloads LM Studio's and Ollama's models, so an Altera reply is never cut
  off. **Allow unloading LM Studio and Ollama models**, under the switch, is on by default; turn it off to keep their
  models loaded.
- **Pixel-art walks step properly.** A side-view walk drawn with Qwen-Image-Edit 2511 whose passing step came out too wide
  gets that frame redrawn, up to twice. A redraw is kept only when the legs moved and the figure still matches.

### Fixed

- **Cut-out sprites:** no magenta (or green) fringe round the figure, and the backdrop's own soft shadow, which the models
  sometimes draw between the feet, is cut out too.
- **Pixel-art exports** keep small colours such as a face beside a large robe: the palette is shared out by colour, not by
  pixel count, so a 24-colour export no longer turns skin olive.
- **Lines a character speaks** are in the first person: "My aim is clearing my name", not "her name", and a typed
  occupation reads "the crook", not "the Crook".
- **A walk** whose reference view failed is not drawn without it: that direction and the assembly say why, and **Retry**
  runs them again.
- **The header's tabs** take a row of their own when they do not fit, instead of scrolling.
- A job that had just reported progress could be stopped as stalled. The check and the progress now take turns.
- Reading a face scan while it was being replaced could fail. It is read again.
- Links to Altera use its new address, github.com/Fel101/fels-altera.

### For other programs

API 52. `GET /api/gpu` adds `unload_external_models`, and `PUT /api/gpu/settings` takes one setting per request. docs/api.md
names the export route's parts: `/api/npcs/{npc}/export/{clip}/{preset}.zip`.

## 1.1.0 (2026-11-26)

NPC Forge is now one of the four apps of Fel's Studio, with Voice Slate, Voice Lab and Altera: each is free, runs on your own
PC and works on its own, and together they hand voices and characters to each other.

### What changed for you

- **A new address: port 8766.** NPC Forge opens at http://127.0.0.1:8766, because 8765 is Voice Lab's. The first time
  `start.bat` runs, a `config.json` that saved port 8765 is changed to 8766, and it says so. Change bookmarks, and any game
  client or script that names port 8765; the MCP server finds NPC Forge by itself.
- **The parts made for adults are a separate add-on.** The core no longer has them. Characters made with them stay in your
  library and keep their saved settings; the add-on is available privately ([extensions](docs/extensions.md)).
- **Voices come from Voice Lab.** NPC Forge no longer installs voice engines of its own. In the Voice Designer you pick one
  of Voice Lab's ready voices, describe a new one, or send a recording made with permission, and Voice Lab speaks the lines.
  This needs a Voice Lab with Suite API 1; with an older one, NPC Forge says to update it. Voices and packs made by 1.0 can
  still be read. The `voice-envs` and `voice-models` folders where 1.0 kept its engines are no longer used: the update says
  how large they are, and you can delete them.
- **Character cards.** A saved character exports as a character card (PNG, V3 with V2 inside) or as CHARX, a ZIP with its
  pictures, living portrait, voice and licence, which SillyTavern and other chat apps read. **Send to Altera** puts it in
  Altera's inbox. A voice from a recording goes with the card only when you confirm the permission.
- **What your PC can make.** The **Your PC** box on the Models card says what your graphics card makes: about 16 GB
  makes portraits with Z-Image Turbo, full-body sprites and Hunyuan3D models, with expressions slowly; about 24 GB adds
  Qwen-Image 2512 portraits; 32 GB makes everything, model sheets, walk cycles, Trellis2 and Pixal3D too. A new page, and a
  request that names no engine, starts with the engines for your card. The sizes were measured on one card
  ([hardware](docs/hardware.md)).

### Added

- **Setup.exe**, with its own Python: nothing else to install first, and no administrator rights; it installs for your
  Windows account in `%LOCALAPPDATA%\FelsNPCForge`. A newer Setup.exe run over an older copy updates it and keeps your
  characters. Each release also has a ZIP, a `SHA256SUMS` file and a GitHub attestation that they were built from this
  repository by its release workflow; the README says how to check them.
- **Set up ComfyUI** finds your ComfyUI and installs the models for your card (59 GB for 16 GB, 81 GB for 24 GB, 90 GB for
  32 GB), each pinned to its exact file, checked as it arrives and resumed after a stop. Nothing downloads until you
  choose Install. Setup.exe offers it on its last page.
- **One model at a time**, a switch on the Models card and in the GPU light, on by default: before NPC Forge draws, Voice
  Lab, Altera, LM Studio and Ollama unload their models and wait, and the job's note says what was unloaded.
- **Connected apps** in About shows where Voice Lab and Altera answer, how many of the Lab's voices are ready, and
  whether Send to Altera can reach Altera.
- **The AI label in every file.** AI-generated PNGs carry IPTC's `trainedAlgorithmicMedia` source type and the models that
  made them, and GLB files carry the same in `asset.extras.fels` ([licences](docs/licences.md)).
- A [gallery](docs/gallery.md) of one character made on one PC, and a [responsible use](docs/responsible-use.md) page.

### Changed

- The README is short, with the rest in [docs](docs/README.md) pages for people. The Voice Designer, Scenes and Creatures
  tabs are labelled Preview.
- A picture of one flat colour from Qwen-Image 2512 or Qwen-Image-Edit 2511, which they can return when the card runs
  short of memory, fails its step with that reason instead of being kept.
- NPC Forge has a Windows icon, the anvil of Fel's Studio's icon family.

### Fixed

- The living portrait's blink and talking frames showed nothing with Qwen-Image-Edit 2511, which returns each one as the
  middle 992 pixels of the 1,024 pixel portrait; they are now lined up instead of stretched.
- On Windows, saving a character, item or scene could fail while another part of NPC Forge was reading the same file.

### For other programs

API 51 (1.0.0 was API 44). `GET /api/health?identity=1` names the app and its version (45); body build controls come
from an extension (46); speech goes through Voice Lab (47); characters export as PNG cards and CHARX (48); One model at a
time and the Your PC tier (49); Set up ComfyUI (50); Connected apps (51). [API](docs/api.md) lists each change.

## 1.0.0 (2026-11-20)

The first public release.

- **Characters:** roll, describe or import a cast; 20 settings, 632 occupations with outfits, personalities, cast packs.
- **Pictures:** portraits, expressions, full-body sprites and model sheets in 17 art styles, drawn by Qwen-Image 2512 and
  Qwen-Image-Edit 2511 by default, with Mage-Flow, Z-Image Turbo and Qwen Image 2.1 to choose from.
- **Animation:** 4-direction walk cycles and experimental clips, exported for Godot 4, Unity, Aseprite or a plain atlas.
- **3D:** models from the model sheet (Trellis2, Pixal3D, Hunyuan3D), clean-up and painting, a detailed head, skeletons and the
  Quaternius animation library, game-size versions, and models imported from elsewhere.
- **Items:** weapons, armour, hats, shoes, bags and props as 3D models; procedural glasses fitted to a face; held items and
  hats put on a rigged character.
- **Licences:** every model is rated for commercial use, and every character carries the worst rating of what made it.
- **Experimental:** the Voice Designer, Scenes and Creatures tabs.
- **Updates:** About > Check for updates and Update now, and `update.bat` / `update.sh` (with `--check`, `--dry-run` and
  `--undo`), keeping the library, `config.json`, `local` and `.venv`.
- **Agents:** an MCP server (`python -m npcgen.mcp`) so Claude Code, Codex, opencode and other MCP clients can make characters
  and export them for a game.
- The Body Designer (designed bodies and fitted clothes) is an optional add-on and is not part of this release.
