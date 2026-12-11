# Gallery

The Mirabel demos were made by NPC Forge on one PC (an AMD Radeon AI PRO R9700 with 32 GB) from one rolled fictional
character. Each demo names the model that made it. The models used in these demos allow commercial use, with additional
conditions for the 3D model ([licences.md](licences.md)).

The demo images were resized for this page. They were made with AI models, as labelled in the original Forge files
([responsible-use.md](responsible-use.md#label-what-you-make)). The [Library screenshots](#the-library) show a larger
collection from a separate run of the app.

## One character in every art style

![Mirabel Millbrook, a rolled elf herbalist, drawn in all 17 art styles](images/gallery/styles.jpg)

Mirabel Millbrook was rolled in the fantasy setting: an elf herbalist healer of 24, with copper coily hair and a green
hooded robe with pouches of herbs. Her portrait was then drawn once in each of the 17 styles, with the same seed, by
**Qwen-Image 2512** with its Lightning LoRA (Apache-2.0). Each took about 15 seconds once the model was loaded.

## A living portrait

![Mirabel's living portrait: she blinks, talks and smiles](images/gallery/living.gif)

The living portrait is the portrait with only the eyes or the mouth changed, so nothing else flickers. Its frames are
edits of the anime portrait by **Qwen-Image-Edit 2511** with its Lightning LoRA (Apache-2.0): ten expressions in under six
minutes. A chat app shows them while a line plays; here the mouth follows a made-up rhythm, because a GIF has no sound.
See [the living portrait](characters.md#living-portrait).

## A model sheet and a 3D model

![Mirabel's 3D model turning, rendered in Blender](images/gallery/turntable.gif)

The model sheet (her front, both sides and her back, each an edit of the full-body sprite by Qwen-Image-Edit 2511) took
under two minutes. **Pixal3D** made the textured 3D model from those views in 26 minutes, at its Medium setting. Pixal3D
is MIT, but it reads Meta's DINOv3, whose licence adds conditions, so Forge rates the model "Allowed, with conditions".
The turn was rendered in Blender from the GLB as Forge saved it, without any clean-up.

## A rigged 3D model

![Dov's 3D model turning, its mesh, its skeleton walking, and five animation clips](images/gallery/rig.webp)

Dov Askelund is a second character: a fantasy fisherman of 19 in the stylised 3D style, made on October 11, 2026 by an
earlier build of NPC Forge on the same PC. His portrait and sprite are by Qwen-Image 2512 and his model sheet by
Qwen-Image-Edit 2511. **Trellis2 four pictures** made the shape from the sheet's front, sides and back in four minutes, at
Medium. **Clean up + paint from pictures** removed the hidden inner skin (166,020 faces), cut the shape from 697,199 faces to
100,000, unwrapped it and painted it from the four views, with **Sharper face**, **Match the hair** and **Clean hands**.
**Attach the detailed head** was tried and failed ("the nose tip or the chin was not found"), so the face is the body's own.
**Add skeleton + animations** placed the 60-bone medium skeleton from SDPose keypoints and copied the 85 library clips onto
it. Trellis2 reads Meta's DINOv3, whose licence adds conditions, so Forge rates the model "Allowed, with conditions".

The clip was rendered in Blender from `model_3d_rigged.glb` as Forge saved it: the painted model, its mesh (all triangles,
no quads), the skeleton inside a see-through body, then the Walk, Wave, Jog, Dance and Talking clips. Nothing was fixed by
hand. The skin weights are automatic, and the long coat shows it: in the jog and the dance, its tails stretch and tear
between the legs. A main character would still need retopology and weight painting by hand. See
[3D models](3d-models.md) and [the skeleton and its clips](rigging.md).

## A walk cycle

![Mirabel walking in four directions in 16-bit pixel art](images/gallery/walk.gif)

The walk is in 16-bit pixel art. Her portrait and full-body sprite were drawn again in that style, followed by a four-frame
walk facing down, right and up using **Qwen-Image-Edit 2511** (Apache-2.0). Forge mirrors the right walk for the left view.
The GIF shows the frames of the Godot export below (128 pixels, shown twice the size) at the clip's own five frames a second.

Forge flagged the original side view because Mirabel kept her feet apart through the whole cycle. The generator kept her
landing poses and redrew both passing poses with one boot planted and the other lifted. Stride contrast in the exported side
view rose from 1.12 to 3.30. Forge flags values under 1.35. See [how Forge draws a walk](animation.md#which-styles-get-the-puppet).

## In Godot

![The exported walk in a Godot 4.7 scene: Mirabel walks a path round a herb garden](images/gallery/godot.gif)

The same walk, exported with the **Godot 4** preset (a PNG strip for each direction and a SpriteFrames `.tres` with
`walk_down`, `walk_left`, `walk_right` and `walk_up`), dropped into an empty Godot 4.7 project. The only code is a
short script that walks her round the path and plays the animation that faces the way she goes, and a second one that
draws the garden. Godot's Movie Maker recorded it at ten frames a second.

The export uses 128-pixel frames and 48 colours (`colors=48` on the export link). All the pixel-art frames share one
palette so colours stay consistent through the clip.

## A cut-out walk

![Orin's AI walk, four drawings played on the spot, beside his cut-out walk, 24 frames moving along a marked ground line](images/gallery/cutout-walk.webp)

Orin Misfold is a third character: a freeform one, described in a sentence as the 56-year-old keeper of the village's
least accurate map shop, in the fairy-tale illustration style. He was made on the same PC on December 2, 2026: his
portrait by Qwen-Image 2512 and his sprite by Qwen-Image-Edit 2511, at draft quality.

**Left, the AI walk** Forge drew for him that day: four drawings by Qwen-Image-Edit 2511, at draft quality, played on the
spot at the clip's five frames a second. Both passing drawings kept his feet apart, so Forge flagged them. The stride
contrast was 0.99, and Forge flags anything under 1.35.

**Right, the cut-out walk** (`walk_cutout`), made from one drawing:
- **SenseNova U1.6 Edit** (Apache-2.0) drew him in mid-step.
- **SDPose** found his joints, and **SAM 3.1** his leg, boot, sleeve, forearm and hand.
- Forge cut the drawing into pieces at the joints and turned them with the Normal gait: 24 frames at 22.4 frames a second.
  Drawing the step, then finding the joints and pieces, took 72 seconds.

It moves along the ground line one frame's share of the walk's `distance_per_loop` each frame, as a game moves it: 313 px
a loop at 512 px, 5.1 px a frame here. The boot on the ground stays on its mark.

SenseNova changed him a little: his hair is dark rather than grey, and he looks younger. The cut-out walk keeps whatever the
step drawing has.

Both walks are Forge's 512-pixel frames shown at 200 pixels; Pillow put the WebP together. SAM 3.1's licence has conditions
of its own (no military or weapons uses), but it only decides which pixels belong to each piece, so it doesn't change the
walk's rating ([licences.md](licences.md)). See [the cut-out walk](animation.md#cut-out-walk) for how it was measured on
five more characters, and [moving it in a game](animation-and-sheets.md#walking-the-cut-out-walk-across-the-screen).

## A pixel game kit

![Six test characters' kits in a 16-bit profile: field sprites at 16x24 on the small body, shown at 4x, walking and standing, and battle poses at 64x96 from behind, shown at 2x](images/gallery/pixel-game-kit.webp)

Six test characters, each as its pixel game kit came out in a 16-bit game profile: 16x24 field sprites on the small
body (a big head), walking down, right and up and standing, and 64x96 battle poses from behind (the battle idle, the
attack and the hurt reaction), in a 42-colour palette with a 1-pixel outline. Each plays at its own frame rate; a
one-shot pose holds its last frame a moment.

Their pictures are test pictures from the kit's development, December 9 and 10, 2026: the small walk's side by
**SenseNova U1.6 Edit**, everything else by **Qwen-Image-Edit 2511** (both Apache-2.0), at standard quality. The kit drew
nothing: it cut, sized and recoloured them in about three seconds a character, on the CPU. The game's own palette check
passed all 109 PNGs of the six kits, and Godot 4.7.2 loaded each one's `SpriteFrames`. Field sprites are shown at 4x and
battle poses at 2x; Pillow put the WebP together.

![The Game kit card: the profile, the item icons, what to look at, and the field sprites and battle poses at the game's size](images/gallery/game-kit.webp)

The **Game kit** card on Maren's page, after **Look at the kit**: what the profile asks for, one item icon picked, what
to look at (two poses run a little past the 64x96 frame; the herb's picture was drawn by a quicker engine than the
profile names), and the kit's animations at the game's size. See [the pixel game kit](pixel-game-kit.md).

## The page

![Mirabel in NPC Forge: portrait, full-body sprite, data sheet and model sheet](images/character.png)

Mirabel open in the Library, in the anime style the living portrait and the 3D model were made from: the portrait by
Qwen-Image 2512, the sprite and the model sheet by Qwen-Image-Edit 2511.

## The Library

Three screenshots of the NPC Forge Library on November 22, 2026. The largest collection shown has 876 character entries.
Each card shows its style, available assets and licence status.

![Fantasy character sprites in a Library with 876 entries](images/gallery/library-fantasy.webp)

![The Library with realistic portraits, fantasy characters and science-fiction characters](images/gallery/library-portraits.webp)

![The Library with chibi characters, manga, stylized 3D characters and pixel-art portraits](images/gallery/library-styles.webp)

## How these were made

- The original demos ran in a copy of NPC Forge with its own library and ComfyUI 0.37, using the [HTTP API](api.md).
  The two passing poses in the updated walk were redrawn with ComfyUI 0.46.2 on the same PC.
- One model on the card at a time, standard quality throughout, except Orin's sprite and AI walk (draft). No picture was
  touched up afterwards; FFmpeg put the GIFs together, Pillow the cut-out walk's WebP, and Blender rendered the turn.
- What did not work the first time:
  - The walk was first drawn in the anime style, from a posed figure. In the stride frames her robe turned into leggings,
    and Forge flagged frames that missed their pose, so the walk was drawn again in pixel art.
  - The first pixel walk slid in profile. A full re-roll also weakened the front view and left bits of background at her
    feet. The current gallery uses the original walk with two passing poses redrawn by Forge.
  - Once, ComfyUI stopped answering while a reference view was drawing. Retry ran the job again from that step and kept
    everything already drawn.
  - The living portrait's blink and talking frames first showed nothing. Qwen-Image-Edit 2511 returns an expression as the
    middle 992 pixels of the 1,024-pixel portrait, and Forge stretched it back, which moved her eyes and mouth by up to
    16 pixels. Forge now puts such a frame back in the middle; the living portrait was assembled again from the same
    edits, with nothing drawn again.

[Back to the documentation](README.md)
