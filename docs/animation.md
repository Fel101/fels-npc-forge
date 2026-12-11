# Animation with Mage-Flow-Edit: what we tried and what worked

Goal: turn one character into a game-ready walk cycle (up to four directions) that still looks like the same person in
every frame. Mage-Flow-Edit, the built-in edit engine before 1.2, has no notion of "animation", so each frame is its own edit of a reference image. This page
records the experiments that shaped the pipeline, including the ones that failed, so you can judge (and re-run) them.

The first experiments below ("round 1") come from a **pixel-art test character** (a barista in a green apron) at 576x864, 20
steps, on an AMD Radeon AI PRO R9700. Round 1 produced walks that scored well on the measures and still did not look like
walking, once someone looked at them in the semi-realistic style. **Round 2** (further down) is what went wrong and what
replaced it. All numbers are small samples, not benchmarks.

The **cut-out walk**, a side-view walk made from one drawing, is a different method; its measurements are under
[Cut-out walk](#cut-out-walk).

## Measures

Colour fidelity alone is not enough (a frame can keep its palette and still be a different pose or a different head), so
the pipeline measures three things on the cut-out frames (`npcgen/anim.py`):

| Measure | What it is | Healthy | Flag when |
|---|---|---|---|
| Leg variation | 1 - mean pairwise IoU of the bottom 45% of the silhouette across a clip's frames | about 0.3 for a real walk | below 0.12 (below 0.05 for a puppet-guided walk seen from the front or back; measured static "walks": 0.00 to 0.09) |
| Head stability | mean pairwise IoU of the top 22% of the silhouette, cropped to the head's own width | 0.98 to 1.0 | below 0.85 (a drifting hair shape measured 0.89) |
| Palette coverage | share of a frame's pixels within 40 RGB of the reference palette | above 0.9 | reported, not flagged |

Two measurement bugs are worth knowing about: cropping the head by the *whole figure's* width made arm swing look like
head drift, and a stability score alone rewards frames that are simply copies of the reference. That is why both the leg
and head measures exist.

## Experiment 1: a whole sprite sheet in one image

Mage-Flow supports very wide aspect ratios, so we tried a 2048x512 strip (four cells) and a 1024x1024 2x2 grid, each
edited from a template of four copies of the character, asking for four walk frames facing right.

**Result: does not work.** Two of the four cells stayed front-facing and only nudged their legs (the template pose
dominates), and one had a corrupted eye. Colours were fine (98 to 99% palette coverage), which is exactly why colour
fidelity alone is a poor check. The pipeline therefore generates each frame separately.

## Experiment 2: which references for each frame?

One edit per frame, same seed and prompt style, four frames each. "Front" is the character's standing sprite, "canonical"
is a generated still of the same character in the target view.

| View | References | Leg variation | Head stability | What it looked like |
|---|---|---|---|---|
| side | front only | 0.28 | 0.89 | real walk, but the hair changed (bun, ponytail) between frames |
| side | canonical only | 0.06 | 0.997 | almost identical frames: the reference wins, the pose barely changes |
| side | **canonical + front** | **0.33** | **0.98** | real walk and a stable look: the best of both |
| front | front only | 0.27 | n/a | good walk toward the camera |
| back | front only | 0.23 | n/a | walks, with some clothing-detail drift |
| back | canonical + front | 0.07 | 0.96 | static: all four frames identical |
| back | canonical only, stronger pose wording | 0.09 | 0.99 | crossed legs and colour drift in the shoes |

So the strategy is direction specific (`reference_strategy` in `data/animations.json`): side views use canonical + front,
front and back views use the sprite alone. Re-test if you change the style or the model.

## What the pipeline does

1. Uses the character's full-body sprite as the front view.
2. Generates a canonical side view and back view from it (once; reused). The idle loop and the head-stability measure use them.
   For the idle it also draws a **front view with the arms at the sides** (`front_relaxed`), because a game character
   standing still should not hold its arms out. The A-pose sprite stays the reference for the walk (its puppets and
   scoring), the rig and 3D. For the battle idle it draws a **ready stance** in each direction (`ready_down`,
   `ready_right`, `ready_up`), from the relaxed view of that direction and the sprite.
3. **Walk:** draws a puppet of each pose (`npcgen/pose.py`) in the character's own colours, and has the model repaint it as the
   character (round 2). Other generated clips (`run`) still use a pose phrase and the round-1 references.
   **Battle poses** (attack, hurt, cast, fall, guard) use a phrase per frame too, worded for where the character is seen
   from, on a square picture, from the relaxed view of their direction (the relaxed front, or the side or back view) and
   the sprite. See [Battle poses](#battle-poses-2026-12-09).
4. Cuts out the backdrop, scales every frame to one figure height (correcting up to x1.6, because generated frames can
   differ in size by 25%), and anchors the feet on one baseline and the torso on one centre line. A walk then gets its
   up-and-down back (see round 2). Battle poses instead stand smaller on the canvas (330 of 512 px, recorded as the
   clip's `figure_h`) with one scale for each direction, so a raised weapon or a fall keeps its size.
5. Writes a report and flags directions whose legs barely move, whose head changes shape, whose frames missed their pose, or
   whose feet never come together and apart. For battle poses it flags frames cut off by the edge of their drawing or by
   the canvas, and neighbouring frames that repeat one pose (`frame_overlap`).
6. On export, downscales and (for small pixel-art frames) snaps to **one palette shared by the whole clip**. Snapping each
   frame to its own palette gave frames that differed by a shade or two, which shimmers when played.

`left` is a mirror of `right` by default (halving the cost), like most 4-direction sprite sheets.

**The small body** (`"body": "small"` in the animation request, `--small-body` on the command line, `small_walk` on the MCP
server) is a second body for field sprites of 32 px or less, where the normal body's head is about 3 px tall. Its front
(`small_down`) is the portrait redrawn with a big head, about 2.5 heads tall; its side and back views (`small_right`,
`small_up`) are drawn from that front with the normal views' words. Its walk is always worded, never drawn from a puppet,
because the puppet stands in the normal body's proportions, and every frame says to keep the proportions. It makes the
walk, the run and the idle, stored beside the normal body's as `small_walk`, `small_run` and `small_idle` (export
`--clip small_walk`), so a character keeps both. It needs the portrait, not the sprite, and a new portrait dates it; a new
sprite does not. See [The small body](#the-small-body-2026-12-10).

## Round 2: a walk that did not walk, and a breath that bounced

Both were reported by looking at the result, and both passed the round-1 measures.

### The breath

The idle loop stretched the whole figure by 2.5% and then went through `align()`, which rescales every frame to one figure
height. That erased the vertical motion completely and left the width: in a real idle the figure was 441 px high in every
frame and its width went 138, 140, 138, 138, 140, 144, 145, 144 px. The whole body, legs included, got fatter and thinner
at 1.5 Hz, which looks like a bounce. Now only the upper body moves (head and shoulders rise about 1% of the height, the
ribcage widens about 1.4%, the hips and legs never move), the loop is built on the already-aligned still so nothing rescales
it, and its length is fixed at 1.8 s whatever the frame count.

### The walk, in words

Four side-view walk frames from a semi-realistic character were the same wide stride four times. Words cannot draw the
"passing" pose: the strongest wording tried ("one leg straight and vertical carrying the weight, the other knee bent with its
foot lifted off the ground, the feet close together") still gave a stride with the feet apart. A walk without a passing pose
is a figure sliding along in one stance. The round-1 measure (leg variation, "about 0.3 for a real walk") could not tell:
those frames scored 0.16 to 0.35 because the legs differed a little from frame to frame.

### Steering the pose with a drawing

Semi-realistic test character, 576x864, 25 steps, the same seed unless stated. The puppet is a small 3D skeleton drawn as
capsules (`pose.paint`).

| First image | Second image(s) | Result |
|---|---|---|
| none (words only) | canonical side view + sprite | contact pose fine; the passing pose is a wide stride again |
| grey mannequin | sprite | the pose is followed exactly, but the grey limbs are painted onto the character |
| sprite | grey mannequin | mostly ignored; ghost mannequin limbs |
| grey mannequin | canonical + sprite | the model returns the mannequin |
| **puppet in the character's colours** | **sprite** | **poses followed (toe-off, mid-step, stride); the same character across a cycle within one seed** |
| puppet with the real head pasted on | sprite | merged legs, an oversized head |
| puppet | canonical + sprite | the model copies the puppet as drawn |

The colours matter: what leaks from a puppet in the character's own colours is harmless. The experiments looked good, and the
first runs through the real pipeline then found five more problems. Each one is why some code exists:

| Problem | What was measured | The fix |
|---|---|---|
| A draw comes out **zoomed in**: the figure fills the picture and the feet come together | 2 of 3 seeds were fine; the third filled 93 to 94% of the height and was cut off | "the whole figure, from the top of the head to both shoes, fits inside the picture" in the prompt, and a check that nothing is cut off |
| The **front view is the standing sprite four times** | the legs differed from the sprite by 0.02 to 0.05 (a real step: 0.27 to 0.40). A front pose barely differs from a standing front view, and the sprite is the second image | exaggerated front and back poses (a long step, a raised knee) seen from a 24 degree camera, "caught in mid-step ... the pose changes from the standing picture" for the front view only, and a check that the legs really differ from the standing view |
| A side-view frame **faces the camera** | it was the only frame the check on the feet passed with the legs far apart; its chest was 1.47x as wide as the character's own side view (good draws 0.85 to 1.07x) | a check on the width at the shoulders against the character's standing view. (It first measured the chest, where a step's swinging hands made 11 of 48 good side views look turned, most of them SenseNova's; the shoulders, above the swing, measured 0.25 to 1.27x on side views and 1.37 to 1.61x on drawings facing the camera, so the limit is 1.32x. Measured 2026-12-03 on five characters drawn by three edit models.) |
| The **look changes with the seed** | at the job's seed the stride frames came out facing the camera and the passing frames had auburn hair; at another seed all four frames were one black-haired woman. Frames redrawn with another seed looked like a different outfit | one seed for the whole clip. It is chosen on two probe frames, the first stride and the first passing step (a seed that draws the stride well may draw the passing step as a stride again, measured): a seed is kept only if both come out right, up to four seeds are tried, and the other frames use it. Any tone difference left is then pulled toward the character's standing view (a Lab mean and spread match, clamped) |
| The **hair colour drifted** | with a skin-coloured puppet head, black hair came out auburn in half the frames | the puppet's head is drawn with the hair colour read from the character's data (a hat hides it in the picture) and a face. Not the whole cause: the seed is the larger one |
| A stride puppet was **cut off** at the bottom of the picture | the front and back cameras push the leading foot below the edge | the puppet keeps its lowest foot on the floor line |

Tried and dropped: the canonical side view as a third image (either before or after the sprite) made the model paint the puppet's
capsules and its red-brown head onto the figure, for every frame.

Every draw is checked (`guided_score`): the whole figure inside the picture (70 to 96.5% of the height, nothing cut off); it faces
the way the puppet does; in a side view the feet are about as far apart as the puppet's (at least 0.75x as far when the puppet's feet are at least 0.30 of the figure's height apart, and not more
than 0.16 of the figure's height further); in a front or back view the legs differ from the standing view (at least 0.12). A
draw that fails is drawn again with another seed, up to three draws in all, and the best is kept. The first version of the feet
check was too strict and cost a lot of GPU time: frames judged fine by eye were 0.12 to 0.135 off its 0.10 tolerance (a stride
of 0.42 to 0.60 of the height for a puppet's 0.48, "passing" feet 0.27 apart for 0.14), while the real failure, a stride drawn
with the feet together, was 0.20 off. It also wanted a figure 72 to 91% high, but a front view keeps the sprite's own framing and
is 82 to 95% high with the pose right.

What the walk does now: 4 or 8 frames per direction, the sprite as the only identity reference, one seed per clip chosen on the
probe frames (see above), a later frame that fails redrawn with other seeds (up to three draws, the best kept), every frame's
colours matched to the standing view, one step of about 0.8 s (5 fps for 4 frames, 10 for 8), and an up-and-down of the body
(lowest as a foot lands, highest as the legs pass, about 1% of the height) put back after the frames are aligned, because
aligning gives every frame the same height and so flattens it.

**Stride contrast** (side views) compares the narrower landing pose with the wider passing pose. Both steps need feet
that come together between landings. Forge flags the clip below 1.35 and lists any frames that missed their pose.
For 16-bit pixel-art side views with Qwen-Image-Edit 2511, Forge also redraws a passing frame that misses this check,
using the preceding landing pose and the standing side view, and asking the model to lift a single boot. Forge keeps
a redraw when the legs moved, the step narrowed enough, and the side profile still matches. Each passing frame can get
up to two extra draws. If a redraw fails, the original frame and its stride warning remain available.

### Which styles get the puppet

The original theory here was "the puppet works when the model has to repaint it, which is the painterly and photographic
styles; a flat-shaded style just returns the puppet as it is, because flat capsules already look like pixel art or a vector
cartoon." Round 3 (below) shows that theory is wrong, or at least incomplete: three more flat/cel-shaded styles were added
(comic ink, anime, chibi) expecting them to need the words fallback too, and all three kept the puppet cleanly, better than
the two painterly newcomers did. What actually predicts failure is still unclear; pixel art and flat cartoon are the only
two measured failures so far, and both happen to be the two styles with the hardest, thinnest outlines and the fewest
shades per surface. Treat this as "check every new style on a GPU," not as a rule to extrapolate from.

Round 4 (also below) reinforces the same lesson from the opposite direction: two painterly/line-art styles (watercolor,
manga) were expected to keep the puppet the way concept art, comic ink and the others did, and both lost it instead
(frames missing their drawn pose even after the built-in retries), while a new blocky style (voxel) kept the puppet
reasonably well despite looking, on paper, like the same repaint risk pixel art and flat cartoon turned out to be.

| Style | Character | What happened |
|---|---|---|
| Semi-realistic | a landscaper in a hat | works after the fixes above; no flags |
| Photorealistic | an Old West cowhand (hat, plaid shirt, chaps, spurs) | works, every draw passed on the first seeds; stride contrast 3.8; no flags |
| Pixel art | a barista | the stride frames came back as the stick figure; blurring the puppet (3 or 7 px) gave a front-facing standing figure or a distorted one, 12 draws |
| Flat cartoon | a merchant with a pack | the stride frames were the raw puppet again; the passing steps and the front view were repainted well |
| Concept art (round 3) | a fantasy merchant with a pack | works, weakest of round 3: stride contrast 1.47 (barely above the 1.35 slide line), one frame needed a re-roll, some head/hair drift |
| Stylised 3D render (round 3) | the same merchant | works, similar to concept art: stride contrast 1.44, one frame needed a re-roll; still a clearly readable stride by eye |
| Comic ink (round 3) | the same merchant | works well: stride contrast 3.68, one head/hair-drift flag |
| Anime (round 3) | the same merchant | works cleanly: stride contrast 3.40, no flags |
| Chibi (round 3) | the same merchant | works cleanest of the nine styles: stride contrast 6.58, no flags |
| 8-bit pixel art (round 4), words | the same merchant | clean: leg variation 0.39, head 1.00, no flags -- not tested against the puppet |
| Voxel art (round 4), words | the same merchant | reads as a slide: leg variation 0.13, stride contrast 1.0, flagged |
| Voxel art (round 4), puppet | the same merchant | kept the puppet: leg variation 0.53, no slide flag, one head/hair-stability flag (0.69) -- chosen over the words fallback |
| Watercolor storybook (round 4), puppet | the same merchant | lost the puppet: all 4 frames missed their drawn pose despite 4 seed tries and up to 3 draws each; falls back to words |
| Manga, monochrome (round 4), puppet | the same merchant | lost the puppet: 2 of 4 frames missed their pose, plus a head/hair-stability flag (0.78); falls back to words |
| Cel-shaded outline (round 5), puppet | a fantasy merchant with a pack | lost it: the stride frames were the raw puppet with a painted head |
| Cel-shaded outline (round 5), words | the same merchant | clean: stride contrast 1.93, head 1.00, no flags |
| Fairy-tale illustration (round 5), puppet | the same merchant | kept the puppet: stride contrast 1.65, no flags; the body stays three-quarter-on |
| Retro sci-fi pulp (round 5), puppet | the same merchant | lost it: front-facing figure with puppet sticks left beside the legs, 2 frames missed their pose |
| Retro sci-fi pulp (round 5), words | the same merchant | clean: stride contrast 2.35, head 1.00, no flags |
| Dark gothic painting (round 5), puppet | the same merchant | ignored it: the same front-facing standing figure in all 4 frames |
| Dark gothic painting (round 5), words | the same merchant | reads as a slide (stride contrast 1.13) but side-on and steady |

So `data/styles.json` has `"guided_walk": false` for pixel art, flat cartoon, 8-bit pixel art, watercolor storybook,
manga, cel-shaded outline, retro sci-fi pulp and dark gothic painting (eight of the seventeen styles), and the walk uses pose words there (the round-1 method; it still gets the fixed
frame rate, the step bob and the stride-contrast flag, which reads a slide as 1.1 to 1.2). Every other style, including
the five added in round 3, voxel art from round 4 and fairy-tale illustration from round 5, keeps the puppet. Each style above was measured on one character
and one direction; check any new style you add the same way before trusting either setting.

### A numeric fault that looked like an image fault

Re-assembling the same stored frames twice gave different pictures: bands of noisy pixels across the legs, in about 1 run in 10.
The cause was numpy's matrix multiply (`pixels @ matrix`) on a 130,000-row array, which returned a different answer for the same
input about 1 run in 50 on the machine this was built on (numpy 2.0.1, Windows). Colour conversions are now written out by hand
(`anim._apply`), and a test scans the package so that the operator cannot come back. The lesson for image code: run the same
step twice and compare the bytes before trusting a picture.

## A real run, round 1 (pixel art, pose words only)

Standard quality, pixel art, four directions x four frames, one candidate per frame, on the R9700:

| Step | Time |
|---|---|
| Portrait | 28 s |
| Full-body sprite (edited from the portrait) | 38 s |
| Two reference views | 15 s each |
| Down / right / up frames (4 each) | 65 s / 91 s / 55 s |
| Assemble | 18 s |
| **Total** | **about 5.4 minutes** |

| Direction | Leg variation | Head stability | Palette (worst frame) |
|---|---|---|---|
| down | 0.21 | 0.995 | 0.96 |
| right (and its mirror, left) | 0.35 | 0.994 | 0.95 |
| up | 0.43 | **0.84 (flagged)** | 0.94 |

The back view is the weakest direction: the head shape and clothing details vary between frames, and the tool says so.
Drawing more candidates per frame (`--best-of 3`) is the first thing to try.

## A real run, round 2 (photorealistic, pose-guided)

Standard quality, photorealistic Old West cowhand, four directions x four frames, one candidate per frame, on the R9700:

| Step | Time |
|---|---|
| Two reference views (right, up) | 23 s + 16 s |
| Front, 4 frames (the probe frames needed 4 seeds) | 188 s |
| Side, 4 frames (the first seed was accepted) | 125 s |
| Back, 4 frames | 125 s |
| Assemble | 19 s |
| **Walk, all directions** | **about 8 minutes** |

The semi-realistic character took 132 s, 222 s (four seeds tried) and 124 s for the same three directions. A direction takes
two to four and a half minutes depending on how many seeds its probe frames need, against about a minute and a half each with
words alone, which is what the seeds and the retries buy.

| Direction | Leg variation | Head stability | Palette (worst frame) | Stride contrast |
|---|---|---|---|---|
| front | 0.09 | 0.99 | 0.97 | |
| side (and its mirror) | 0.55 | 0.88 | 0.98 | **3.8** |
| back | 0.23 | 0.89 | 1.00 | |

No flags. The frames are one woman throughout: the hat, the plaid shirt and the chaps stay; the back view is the least steady (in
one frame the hair changed from long and tied back to a bob).

## A real run, round 3 (five new styles, one direction each)

Standard quality, a fantasy merchant with a pack, right-facing walk only (4 frames, one candidate), same roll and same base
seed for every style, on the R9700:

| Style | Walk (seed search + 4 frames) | Seeds tried on the probes | Stride contrast | Flags |
|---|---|---|---|---|
| Concept art | 214 s | 1 | 1.47 | frame 2 needed a re-roll; some head/hair drift |
| Stylised 3D render | 212 s | 4 | 1.44 | frame 2 needed a re-roll |
| Comic ink | 122 s | 1 | 3.68 | some head/hair drift |
| Anime | 142 s | 2 | 3.40 | none |
| Chibi | 250 s | 4 | 6.58 | none |

Time does not track quality here: chibi took the longest (four seeds tried before one passed both probe poses) and came out
the cleanest by every measure; comic passed its first seed and still logged a flag. All five kept the pose puppet (see
"Which styles get the puppet" above) and, looked at by eye, all five read as a walk, including the two with the lower
stride-contrast numbers. This was one character, one direction, one draw per frame: the front and back views, the other
three directions, and more characters are still unchecked for these five styles.

## A real run, round 4 (four new styles, one direction each)

Standard quality, the same fantasy merchant as round 3 (Osric Blackwood, a traveling merchant, re-rolled once and then
reused across every style so the character itself stays constant), right-facing walk only (4 frames, one candidate),
same seed (12345) for every style, on the R9700.

A script bug caught mid-round is worth recording alongside the numbers: reusing a character across styles with `--ids`
does **not** regenerate its sprite unless `--sprite` is passed explicitly (`Jobs.plan` in `npcgen/jobs.py` adds a
sprite step when one is asked for, or (for an animation, a model sheet or a 3D model) when the NPC has no sprite yet or its sprite is marked stale, whatever style it is currently set to). The first pass through this round
silently edited voxel's, watercolor's and manga's walks from the *8-bit pixel art* sprite left over from the first style
tested, instead of a sprite in their own style. The tell was palette coverage falling off a cliff style by style (0.95,
then 0.63, then 0.15) as each style's edit prompt fought a progressively more mismatched reference image -- nothing to
do with the styles themselves. Every number below is from the redone run, with `--sprite` forced fresh before each walk.

| Style | Method | Walk (seed search + 4 frames) | Flags |
|---|---|---|---|
| 8-bit pixel art | words (`guided_walk: false`) | 121 s | none; leg variation 0.39, head stability 1.00, palette 0.96 |
| Voxel art | words | 124 s | feet never come together and apart (stride contrast 1.0): reads as a slide |
| Voxel art | puppet | 186 s (2 seeds tried on the probes) | head/hair stability 0.69 (flagged); leg variation 0.53, no slide flag |
| Watercolor storybook | puppet | 291 s (4 seed tries, up to 3 draws a frame) | all 4 frames missed their drawn pose even after retries |
| Manga (monochrome) | puppet | 264 s (4 seed tries, up to 3 draws a frame) | frames 1 and 3 missed their pose; head/hair stability 0.78 (flagged) |

Voxel's two rows side by side are the actual finding of round 4. The puppet gives a real stride (leg variation 0.53, no
slide flag) at the cost of a hair-stability flag -- the same trade comic ink made in round 3 and still shipped with. The
words fallback gives a rock-steady head (1.00) but a walk that does not read as walking at all (stride contrast 1.0,
explicitly flagged as a slide). Between "the hair shifts a little between frames" and "the character does not appear to
move," the puppet is the better default, so voxel keeps `guided_walk` at its default (true) rather than getting the
`false` override pixel art and flat cartoon have. Watercolor and manga did not get that same choice to make: their
puppet runs failed outright (the pose checker rejected most or all frames even after its own retries), so both fall back
to words like pixel art and flat cartoon do -- untested head-to-head against a second, words-only run, since the puppet
path was already disqualified on its own.

Four setting portraits (gothic horror, noir detective, superhero, adventurers' guild) were also drawn through the real
pipeline, one character each in the semi-realistic style: a 73-year-old town sheriff, a private investigator, a bartender
and a guild receptionist, all rolled from their setting's own tables and rendered without error.

## A real run, round 5 (four more styles, one direction each)

Standard quality, one fantasy traveling merchant (Fenna Ironside) reused across every style with `--sprite` forced on
each switch (the round-4 lesson), right-facing walk only (4 frames, one candidate), image seed 12345, on the R9700 with
Mage-Flow. Each style was drawn with the puppet first; the three that lost it were then drawn again with pose words.

| Style | Method | Walk | Flags, and what the frames actually show |
|---|---|---|---|
| Cel-shaded outline | puppet | 174 s | head/hair stability 0.68 flagged. Frames 0 and 2 are the puppet handed back: bare coloured capsules with only the head painted on |
| Cel-shaded outline | words (`guided_walk: false`) | 124 s | none; stride contrast 1.93, head stability 1.00. Clean side view, same character in every frame, small real steps |
| Fairy-tale illustration | puppet | 130 s | none; stride contrast 1.65, head stability 0.91. Real strides, but the body stays three-quarter-on and the boots become shoes in the stride frames |
| Retro sci-fi pulp | puppet | 230 s | frames 1 and 3 missed their pose. Frames 0 and 2 are a front-facing figure with left-over puppet sticks painted beside her legs |
| Retro sci-fi pulp | words | 124 s | none; stride contrast 2.35, head stability 1.00. Clean side view with real steps |
| Dark gothic painting | puppet | 229 s | legs barely move (0.11), frames 1 and 3 missed their pose, slide (1.1). All four frames are the same front-facing figure standing still |
| Dark gothic painting | words | 124 s | slide (stride contrast 1.13): side-on and steady, but the same stride in every frame. It also paints a floor shadow despite "no shadow" |

So fairy-tale keeps the puppet and the other three use words. For cel-shaded outline and pulp the words walk is the best
result of the round; gothic's is the weak kind pixel art and flat cartoon already have (a slide), but it still beats its
puppet run, which never turned sideways at all.

**A gap in the frame checks, found here:** the pose checker passed cel-shaded's two handed-back puppet frames and pulp's
two stick-leaking frames as "ok" (right size, facing the right way, feet where the puppet's were), because a handed-back
puppet *is* in the drawn pose. The only number that showed it was palette coverage (0.27 for cel-shaded, against 0.92 for
the same character's words walk). Palette coverage is not flagged today: before it becomes a flag it needs a threshold
measured across more styles and characters, so for now look at the frames of any new style, as this doc keeps saying.

## Cut-out walk

Rounds 1 to 5 draw every frame of a walk with the AI. Two faults never went away:
- the passing drawings often keep the feet apart, so the walk reads as a slide;
- four or eight separate drawings never move smoothly.

Orin Misfold, a fairy-tale shopkeeper drawn on 2026-12-02 with Qwen-Image-Edit 2511, shows both: his two passing drawings
missed their pose, and the stride contrast was 0.99 ([the gallery](gallery.md#a-cut-out-walk) has it).

The cut-out walk (`walk_cutout`, `npcgen/cutout_walk.py`) asks the AI for one drawing, the character in mid-step, and
makes every frame from it:

1. **The step drawing.** SenseNova U1.6 Edit draws it when ComfyUI has it and the card has the 19 GB it needs to run at its usual speed;
   otherwise the job's edit model does (`--walk-model` picks another). It goes through the same seed search, retries and
   pose checks as a frame of the AI walk.
2. **The joints.** SDPose finds the hips, knees, ankles, shoulders, elbows, wrists, heels and toes.
3. **The pieces.** SAM 3.1 finds the near leg, boot, trousers, sleeve, forearm and hand by name. Where it misses one, the
   joints cut it; without SAM 3.1, the joints cut every piece.
4. **The checks** below decide whether the drawing can be cut. If not, the step fails with the reason and suggests a
   re-roll or the AI walk.
5. **The walk.** The pieces turn at their joints for 12, 16, 24 or 32 frames:
   - The far leg and arm are darker copies of the near ones, standing 4 to 5 px higher for depth.
   - Under the arms, the body is filled with its own colours.
   - Seams up to 4 px wide are closed after each frame is drawn.
   - A hip that would make a leg reach further than it is long is lowered for that frame, so no leg stretches.
6. **The pieces are saved** with the clip in `animations/walk_cutout/rig/`: the geometry as JSON, and the eight masks as
   one PNG. Another gait or frame count is drawn from them in 5 to 20 seconds, with no ComfyUI.

The left view is the right one mirrored; front and back walks stay with the AI walk. The clip's entry and every export
carry a `motion` block that says how far the walk travels
([moving it in a game](animation-and-sheets.md#walking-the-cut-out-walk-across-the-screen)).

| Gait | Step, as a share of the leg | Loop | How it moves |
|---|---|---|---|
| Normal | 0.81 | 1.07 s | The hip rises over the standing leg, whose knee bends 4 to 16 degrees |
| Old | 0.58 | 1.20 s | Shorter steps on bent knees, a small bob, leaning 3 degrees forward |
| Brisk | 0.95 | 0.90 s | Longer, quicker steps with more arm swing, leaning 2 degrees forward |

In every gait a foot is on the ground for 61% of the loop.

### Orin, one character (2026-12-02 and 12-03)

The first test set the automatic joints and pieces against a hand-made rig of the same drawing, built for a video.

| Walk | Worst see-through gap above the legs | Frames with gaps |
|---|---|---|
| Hand-made rig | 522 px | 19 of 36 |
| Automatic, Normal | 30 px | 1 of 32 |
| Automatic, Old | 0 px | 0 of 36 |

The space between the legs is counted apart, because it is real background.

- **SDPose's points against the hand-made ones,** at 512 px:

  | Joint | Off by |
  |---|---|
  | Knee | 2.5 px |
  | Ankle | 8 px |
  | Hip | 18 px |
  | Shoulder | 22 px |

  The hand-made rig put the hip and shoulder at the seams where its pieces turn; SDPose puts them at the real joints. The
  walk built from SDPose's points works, so the joints are checked against the pose puppet instead (the side-view check
  below).
- **The arm turns about the middle of its own top end,** found from the arm piece, not about SDPose's shoulder point.
- **SAM 3.1's words:**
  - "leg" gave the near leg with its boot, and "trousers" both trouser legs;
  - the near arm took three words: "sleeve", "forearm" and "hand";
  - "arm" alone found only the far forearm;
  - "coat", "skirt", "dress" and "robe" returned masks on Orin too, who wears none of them, so the outfit checks measure
    shapes, not SAM's words.
- **Through Forge:** 72 s in all for the step drawing, SDPose and SAM.
  - Normal, 24 frames: 22.4 frames a second, 313 px a loop at 512 px. The standing foot moved 0.25 px.
  - Old, 32 frames, drawn again with ComfyUI off: 17 s. The standing foot moved 0.06 px.
- **In Godot 4.7,** from Forge's own export at 192 px, moved by its `motion` block: the planted heel stayed within 1 px of
  its place for each whole stance. A copy moving 25% too slowly slid 9 to 13 px a stance, so the measure does see
  sliding.

### Five more characters, three edit models (2026-12-03)

Five characters were each drawn three times, once by each edit model: the right side, 4 frames, standard quality. Each
model's first drawing (a step) was then cut.
- Imani: stylised 3D render, jacket and jeans.
- Clara: stylised 3D render, short ragged dress.
- Osric: voxel art, cowboy hat, vest and jeans.
- Brenna: pixel art.
- Briar: semi-realistic, long gown (the expected refusal).

| Edit model | Time per AI walk | Stride contrast | Kept the character | Side view |
|---|---|---|---|---|
| Qwen-Image-Edit 2511 | 20 to 39 min | 1.05 to 1.33 | No: 2 of Osric's 4 drawings are someone else, and Briar loses her gown in 2 of 4 | Yes |
| Ming Image 0.2 Edit | 2.6 to 4.8 min | 0.99 to 2.98 | Partly: Imani's black hair turns white, Clara's skin turns green | No: 4 of 5 face the camera |
| SenseNova U1.6 Edit | 1.2 to 4.1 min | 1.40 to 2.99 | Yes, in all 20 drawings | Yes |

- **Only SenseNova drew real passing poses** with the legs together, so it now draws walks by default (`walk_model`
  `auto`): both the AI walk and the cut-out walk's step.
- **Qwen was slow here,** on a 32 GB card, probably because it was reloaded around the pose checks. That cause wasn't
  measured.
- **Ming isn't used for walks:** it turned most characters to face the camera.
- **Forge's facing check was retuned** on 48 walk drawings by the three models. It now measures the width at the
  shoulders, above the swinging arms, against the character's own standing view:
  - side views measured 0.25 to 1.27 times as wide, and drawings facing the camera 1.37 to 1.61, so the limit is 1.32;
  - at the chest, where it used to measure, an arm swing measured up to 2.48, and 11 good side views were refused.

The cut-out walk from each first drawing, with Forge's code as it is now:

| Character | Qwen-Image-Edit 2511 | Ming Image 0.2 Edit | SenseNova U1.6 Edit |
|---|---|---|---|
| Imani | Walks; flagged for see-through gaps up to 373 px in 2 of 24 frames | Refused: not a side view | Walks, no gaps |
| Clara | Walks, wrongly: the short skirt is cut into pieces | Refused: not a side view | Refused: the skirt, and SDPose unsure of an ankle |
| Osric | Walks, but Qwen drew someone else | Refused: not a side view | Walks, no gaps |
| Brenna | Walks, no gaps | Walks; flagged for gaps up to 363 px in 2 of 24 frames | Walks, no gaps |
| Briar | Refused: the gown | Refused: not a step, not a side view, the gown | Refused: the gown, and SDPose unsure of the knees and ankles |

- Every walk that passed kept the planted foot within 0.9 px and stretched no leg, at 512 px.
- Each took about 11 s on the CPU, from the joints to 24 frames.
- SenseNova's drawings make the best cut-out walks: its three walks have no gaps at all.

**The checks,** with the values measured on these drawings:

| Check | Limit | Measured |
|---|---|---|
| SDPose's score for the near hip, knee, ankle, shoulder, elbow and wrist, and the far knee and ankle | 0.5 or more | Passes 0.54 and up; refusals 0.37 to 0.47 |
| The near leg reads hip, knee, ankle from the top down | | |
| Thigh over shin | 0.6 to 1.6 | 0.85 to 1.2 |
| How far apart the ankles are, as a share of the leg | 0.15 or more | Steps 0.28 to 1.05; a standing drawing 0.03 |
| How far the leg joints are from the pose puppet's, as a share of the figure's height | 0.15 or less | Side views up to 0.12 (voxel 0.10, pixel art 0.12); facing the camera 0.18 to 0.22 |
| How much of the figure from the hips to mid-shin lies outside the legs and arms | 0.20 or less | Trousers in a side view up to 0.08 (0.15 facing the camera); a short skirt 0.38; gowns 0.23 and 0.39 |
| The same from the knees to the feet | 0.20 or less | Trousers up to 0.09; gowns 0.31 to 0.64 |

The walk made from the pieces is checked too:
- refused: a planted foot that moves more than 2 px, a leg stretched past its length, and a walk that comes apart (see
  the next section);
- flagged: see-through gaps over 50 px inside the figure above the legs, and pieces over 50 px left apart from it.

- **Pixel art works.** The walk is animated at 512 px, and Forge's pixel export (128 px, one shared palette) makes the
  pixels afterwards. So the walk stays crisp and the cut edges don't show at game size. Brenna walks with all three
  editors.
- **Big heads and short legs:** Osric's voxel figure walked with SenseNova's drawing. The bob and arm swing needed no
  values of their own at this size.
- **Tried and dropped: a skirt rule** that measured how full the space between the thighs is, below the crotch. Real side
  views have no such space, because the thighs overlap down to the knee, so it called jeans 81% full.
- **Known limits:**
  - A short skirt can pass the outfit checks (Qwen's Clara, and SenseNova's in the next section). When the pieces then
    cut it apart the walk is refused, but a skirt cut a little less would pass with a flag.
  - At full size the seams show in a few frames: a small notch at the front of a bent knee, and at a vest's hem. They
    don't show at game size.
  - SenseNova can change a character a little, and the cut-out walk keeps whatever the step drawing has. Orin's grey
    hair came out dark, and he looked younger, in every run of the next section; Imani came out lighter. Five ways of
    giving SenseNova more of the character were tried, and none kept Orin's hair ("Keeping the character in the step",
    below).
  - Osric's voxel steps are refused more often than not (8 of 14): SDPose is unsure of his joints. A re-roll draws a
    new step.

### Seven characters through the app (2026-12-03)

The five characters above, Orin, and Lorraine Malone each got a cut-out walk through Forge, as the page asks for one:
right and left, Normal, 24 frames, standard quality, a fresh seed each time. Lorraine is chibi, a noir crook in a
pinstripe suit and a fedora. Each run drew a new side view (Qwen-Image-Edit 2511) and a new step (SenseNova U1.6 Edit),
then found new joints and pieces. Forge ran from a working copy with its own library, on the dev PC's ComfyUI.

- **Time:** about 2 minutes a character, 12 to 14 minutes for all seven:
  - the side view, 36 to 43 s;
  - the step, 31 to 90 s (one to three seed tries);
  - the joints, the pieces and the walk, 37 to 43 s.
- **Four runs.** Each found a fault, which was fixed before the next run (below). Run 4's refused jobs were then
  retried in the app with the fix, as the page's Retry button does: on the same drawings, with the code as it is now.

| Character | Expected | Run 1 | Run 2 | Run 3 | Run 4 |
|---|---|---|---|---|---|
| Orin, fairy-tale | Walks | Walks | Walks, but slivers of the floor shadow come loose | Refused by the first limit (below); retried, walks with a 60 px strip flagged | Walks |
| Imani, stylised 3D render | Walks | Walks, but her far wristband is left behind | Walks | Walks | Walks |
| Osric, voxel art | Walks | Refused: SDPose unsure of the hip, shoulder, elbow and wrist | Walks | Walks | Walks, but the step drawing lost his hat |
| Brenna, pixel art | Walks | Walks; an 82 px gap in 1 frame flagged | Walks | Walks; a 122 px gap in 1 frame flagged | Walks |
| Lorraine, chibi | Walks | Walks | Walks; an 82 px gap in 1 frame flagged | Walks | Refused: her far arm comes off; retried, walks |
| Clara, short ragged dress | Refused | Refused: not a step, and SDPose unsure of an ankle | Walks, cut apart (refused now) | Walks, flagged; her far leg comes off in one frame (refused now) | Refused: her legs come away from the dress |
| Briar, long gown | Refused | Refused: the gown, not a step, SDPose unsure of the knees | Refused: the gown, not a step | Refused: the gown | Refused: the gown |

**The faults, and what Forge does now:**

1. **A wristband left behind** (Imani, run 1). SAM 3.1 found her far sleeve and her hand, but not the wristband between
   them. Left with the body, it hung in the air where the arm had been: 310 to 1,040 px in 21 of 24 frames. A piece that
   the arms cut off from the body, lying along a forearm or hand, now goes with that arm.
2. **A far hand turned about the elbow** (the same drawing). With the wristband joined, the far arm was only the hand and
   its cuff. Turned about the elbow, it swung away from the sleeve: 715 px in 3 frames. A far arm that starts below the
   elbow now turns about the middle of its own top end, as the near arm does.
3. **Slivers of the floor shadow** (Orin, run 2). The slanted ends of the shadow beside his boots, and a speck by a hand,
   lay apart from the figure. The pieces they fell in carried them through the walk: 150 px loose in 23 of 24 frames.
   Specks under 1% of the figure are now dropped with the shadow, before the cut.
4. **A strip of shadow in the forearm** (Orin, run 3). SAM's forearm took a strip of shadow beside his bag, 4 px from
   the arm. It swung with the arm and hung behind the elbow: up to 60 px in 10 of 24 frames. Pieces of an arm apart from
   the rest of it, under 5% of the arm, now go back to the body. Detected again, the same drawing walks with no flags.
5. **A whole far arm turned about the elbow** (Lorraine, run 4). Her far arm swung forward clear of the body, the whole
   sleeve seen from the shoulder. Turned about the elbow, as a far forearm is, its top swung away from the shoulder:
   1,971 px loose in 5 of 24 frames, and the walk was refused. A far arm that reaches the shoulder now turns about its
   top end there, with the near arm's swing. Retried, her walk has no flags. Osric's far arm in run 4 is whole too, and
   run 4's four walks made before this fix walk with no flags when detected again with it.

The earlier checks missed the first four, because they measured only see-through gaps. Forge now also counts
**loose pixels**: those of a frame not joined to the figure, beyond what the drawing itself has.
- Over 50 px is a flag. Clean walks measure 0 to 3 px.
- **A walk that comes apart is refused:** a quarter of its frames with gaps or loose pieces over 100 px, or one frame
  over 1,000 px.
  - Good walks measured up to 122 px in their worst frame, and never in more than 1 frame of 24.
  - Clara's run 2 walk came apart in 20 of 24 frames, by 134 to 3,915 px.
  - Her run 3 walk held together in 20 frames, but her far leg came off whole in one: 3,705 px.
  - In run 4 her legs came away from the dress in all 24 frames, by up to 8,839 px.
- Run 3 used a first limit of 50 px. It refused Orin for the 60 px strip, a walk that looks right at game size, so the
  limit is now 100 px.

**Every walk, measured:**
- **The planted heel** was measured apart from Forge. Each frame was moved along by its share of the loop's distance, as
  a game does. The measure followed the heel of a foot with its whole sole down, leaving out the landing and lift-off
  frames.
  - The heel stayed within 0.9 px for each whole stance in every walk, at 512 px. Orin's run 2 walk couldn't be
    measured: the shadow's slivers lay on the floor line beside his boots.
  - Forge's own measure said 0.2 to 0.95 px.
  - One reading of 1.9 px (Lorraine, run 3) came from the boot's lowest row rising 1 px mid-stance. At a fixed height
    her heel moved 0.4 px.
- **The gaps over the 50 px flag** were all slits between an arm and the body, in a single frame: Brenna 82 and 122 px,
  Lorraine 82 px. They are flagged, not refused. At game size they are 1 or 2 px wide.

**What SenseNova changes:** Qwen's side views kept every character. The step drawings changed three of them:
- Orin's grey hair came out dark, and he looked younger, in all four runs; in run 1 his glasses turned red;
- Imani's skin came out lighter in all four runs;
- Osric lost his cowboy hat in run 4, and his purple trousers came out blue.

Brenna, Lorraine, Clara and Briar were kept. The step's prompt asks to keep the face, hair, skin tone and clothing,
but doesn't say what they are (grey hair, a man of 56).

### Keeping the character in the step (2026-12-04)

Step 9's step drawings were drawn again from their own seeds, so each change could be compared drawing for drawing.
SenseNova got the puppet and the front sprite, as before, and one change at a time. The walks were then made from each
drawing with Forge's own joints step. **None of the five changes kept Orin's hair:** it came out dark in all 20 of his
drawings, as in step 9, and Imani came out lighter than her sprite, without her face marks, in every drawing. So Forge
draws the step as before.

- **The puppet's head painted the colour of the top of the sprite's head:** no change.
- **The step's prompt naming the age, and for a character made from fields the hair, skin and facial hair:** Osric lost
  his hat in 4 of 4.
- **A close-up of the front sprite's head as a third image:** no better.
- **The whole side view as a third image.** Some of Orin's beards came out greyer, but SenseNova copied the side view's
  standing body too:
  - Osric's voxel steps came out as a block profile SDPose could not read: 0 of 4 walked (3 of 4 without), and none in
    app runs 5 and 6;
  - Brenna walked in 4 of 4, two of them flagged (a piece 950 px loose in 3 frames, a 361 px gap in 1), and in app run
    6 her walk came apart (a 630 px gap in 6 of 24 frames) and was refused.
- **The side view's head as a third image** (the top 35% of its figure, square on its own backdrop):
  - Orin's hair stayed dark, in the 4 drawings and in app runs 7 and 8. Some faces came out younger, and some had a
    greyish goatee that his sprite doesn't have. (Seen small, the grey goatee looked like the fix; seen close, it isn't.)
  - Osric kept his hat and his purple trousers about as often as without: about half the time.
  - Walks, on step 9's four seeds: 18 of 20 for the five characters in trousers (19 without). On 8 more seeds for Osric
    and Brenna: 11 of 16 with it and without, Osric on the same 3 seeds.
  - Against one fixed side view, Brenna's step failed the facing check in 6 of 8 seeds with it (3 of 8 without),
    though every drawing faced the right way. Her shoulders measured 1.26 to 1.53 times their width on her standing side
    view, either side of the 1.32 limit. A failed check costs another seed try, about 20 s.

Two things found on the way are fixed:

- **Greying hair.** The puppet's hair is painted from the words of the character's hair. Imani's "black thin wisps of
  brittle, graying hair" painted it grey; it is now black. Hair is grey only when it names no other colour ("dark wavy
  hair graying at the temples"). Drawn with black hair, her step walked on step 9's four seeds (one with an 87 px gap
  in 1 frame flagged) and in app run 9.
- **A sixth fault: a whole far arm drawn a little low** (Lorraine, app run 5). Her far arm reached the shoulder, but its
  top lay 0.36 of the upper arm from SDPose's shoulder point, which is at the top of the shoulder. The limit was 0.35, so
  the arm turned about the elbow and came off: 1,988 px loose in 8 of 24 frames, and the walk was refused. A far arm now
  counts as whole when it reaches the first 30% of the upper arm, measured from the line of the arm, not from the point.
  Detected again, her run 5 drawing walks with no flags. The other 34 step drawings saved from step 9 and run 5 got the
  same verdicts as before.

**Through the app,** all seven characters as in step 9, with the code as it was at each run (run 9 is the code as it is
now):

| Run | Third image | Orin | Imani | Osric | Brenna | Lorraine | Clara | Briar |
|---|---|---|---|---|---|---|---|---|
| 5 | Whole side view | Walks | Walks | Refused: SDPose unsure | Walks; a 358 px gap in 2 frames flagged | Refused: the sixth fault | Refused: comes apart | Refused: the gown |
| 6 | Whole side view | Walks | Walks | Refused: SDPose unsure, legs hidden | Refused: comes apart | Walks | Refused: not the step asked for | Refused: the gown |
| 7 | Side view's head | Walks | Walks | Refused: SDPose unsure | Walks; a 275 px gap in 3 frames flagged | Walks; a 275 px gap in 3 frames flagged | Refused: comes apart | Refused: the gown |
| 8 | Side view's head | Walks; a 94 px gap in 1 frame flagged | Walks | Refused: SDPose unsure, legs hidden | Refused: SDPose unsure of the knees | Walks; a 297 px gap in 3 frames flagged | Refused: comes apart | Refused: the gown |
| 9 | None, as now | Walks | Walks | Refused: drawn half facing the camera, SDPose unsure | Walks; a 333 px gap in 2 frames flagged | Walks | Refused: comes apart | Refused: the gown |

In run 9 Orin came out dark-haired and younger again, and Imani lighter. Clara and Briar are refused as they should
be. Drawn as Forge draws it now, Osric's step was refused in 8 of 14 (step 9, the fixed seeds above and run 9): a
re-roll draws a new step. Brenna walked in all 14; her run 8 refusal came with the side view's head, from a tunic
drawn down to mid-thigh as her side view in that run has it.

## Battle poses (2026-12-09)

The battle clips (`battle_idle`, `attack`, `hurt`, `cast`, `death`, `guard`) are four poses each, drawn one frame at a
time like the AI walk, for side-view battles (`left`, `right`), rear-view battles (`up`, the character from behind) and
a character facing the player (`down`). They are experimental for each direction until judged on six characters; the
clip lists the directions still unjudged in `experimental_directions`.

**How they are worded.** Each frame says where the character is seen from first ("from directly behind, back view,
facing away from the camera") and then the pose. Poses written for walking ("reeling from a blow away from the camera")
read badly from behind, so battle poses use the direction's `facing` phrase, `{ahead}` ("toward the camera", "away
from the camera", "forward") for the way the character moves, and `{toward}` for where it aims. `{toward}` is `{ahead}`
from the front or behind, and "toward the right edge of the picture" (or the left) from the side: "the arms thrust
forward" turned side views round to face the camera. The attack has one set of four poses for each weapon (`unarmed`,
`blade`, `two_handed`, `staff`, `bow`), and every battle frame names the weapon by the appearance's own word ("still
holding the longsword"). The cast says magic only on the release frame: Qwen-Image-Edit 2511 runs with its four-step
Lightning LoRA, without guidance, so a negative prompt does nothing, and "casting a spell" on every frame drew a glow on
every frame. Its light stays at the hands: "a burst of light leaving the hands toward the right edge" ran into the edge
of the picture on all six side views, on both engines. The guard never says "guard" or "shield": "the guard still up"
drew a shield on four of six characters who carry none. The fall's first frame is still standing (`upright`); seen from
the front or behind, its one-knee frame says "kneeling on one knee" ("dropped down onto one knee, the back straight"
drew three of six fronts standing, on both engines) and its last frame lies sideways across the picture.

**What they are drawn from.** In a two-character pilot (Kael, Maren), frames drawn from the A-pose sprite alone drifted
back to the A-pose seen from the front or behind: a ready stance with the arms out to the picture's edge, a fall whose
last frame stood up, a guard from behind that never moved. Side frames, drawn from the relaxed side view, held their
poses. So battle frames are drawn from the relaxed view of their direction (`battle_refs`: the relaxed front for `down`,
the side or back view for the others) and then the sprite. The side and back views often lose what the sprite holds
(Kael's sword and buckler, Garran's sword), and the ready stance drawn from them came out empty-handed until the
weapon was named.

**Their size.** 34 of the pilot's 120 frames ran off the side of the walk's 2:3 picture (a swung sword, a staff, a
fall), so battle frames are drawn square with the same area. On the 512 px canvas the figure stands 330 px tall
(`figure_h`), with one scale for each direction taken from its standing frames, so a raised sword is not shrunk and a
fall is not blown up. The edit model zooms in on a kneeling figure, though: on six characters the fall's one-knee frame
came out 0.78 to 0.97 of the standing height and its both-knees frame 0.69 to 0.99 (a body is about 0.72 and 0.6), so
the character grew as it fell. A clip can hold a frame to a share of the standing height (`most`); the fall holds its
kneeling frames to 0.8 and 0.7. Exported for a game, a battle frame needs more width than a walk frame: at a 16-bit
game's figure height of 72 px, 26 of 36 clips ran past a 64 px wide frame (the fall most, up to 6%), and a 96x96 frame held 8 of
9 of the widest.

**The ground shadow.** Qwen-Image-Edit 2511 draws a flat, darker patch of the backdrop's colour under a kneeling or
fallen figure (49 of the first 96 battle frames), and its hard pixel-art edge kept it past the shadow rule the sprites
use, which follows a shadow that fades in. Battle frames also take out regions of exactly the backdrop's colour, darker,
touching the backdrop and at least 0.12% of the picture (`flat_shadows`): on those 96 frames it took the shadows and
nothing else.

**What the report checks.** Frames whose drawing touches its edge (`cut_off`), frames that fall outside the canvas, and
neighbouring frames that repeat one pose: their silhouettes overlap more than 0.82 (`frame_overlap`) and their colours
change less than 0.11 (`frame_change`, the mean RGB difference over both figures). The outline alone misfired: a cast
seen from the front thrusts its arms toward the camera, so its release and its lowering overlapped 0.87 to 0.94 though
the eye sees two poses (their colours change 0.117 to 0.150); the one pair the eye took for a repeat, Kael's fall from
the side, overlapped 0.84 and changed 0.106. The threshold rests on that one pair, measured before the fall's kneeling
frames were held to a body's height; held, the two frames differ in size and are no longer flagged. A guard's held
frames (`holds`) are not counted.

## The small body (2026-12-10)

At 16x24, a field sprite's size in many 16-bit games, the normal body's head is about 3 px tall, and in a 42-colour game
palette its front and back came out as a dark figure with no face (pixel game kit, step 1). The small body is the
character redrawn with a big head, about 2.5 heads tall, from the portrait. Measured on six characters (five 16-bit ones
and a painted one), each made with `--small-body --animations walk idle` at Standard, seed 11, and judged at 16x24 in that
palette, shown at 4x and 5x. The views and the idle were drawn by Qwen-Image-Edit 2511; the walk was drawn twice, once
entirely by Qwen-Image-Edit 2511 and once by SenseNova U1.6 Edit (the walk engine "auto" picks on a big enough card):

| | From behind | Side | Front |
| --- | --- | --- | --- |
| Walk, Qwen-Image-Edit 2511 | **5 of 6** | 3 of 6 | **5 of 6** |
| Walk, SenseNova U1.6 Edit | 1 of 6 | **6 of 6** | 3 of 6 |
| Idle, Qwen-Image-Edit 2511 | **6 of 6** | **6 of 6** | **6 of 6** |

Each engine failed where the other read, so on "auto" the small walk's side is drawn by the walk engine and its front and
back by the edit model; a walk engine named in the request (`walk_model`, `--walk-model`) draws every direction. On a card
too small for SenseNova, the edit model draws the side too.

- **The views kept the proportions** in all 18 drawings: front, side and back, each with a face, hair and colours that
  still show at 16x24. No back view showed the front of the costume.
- **Each character stayed itself** across its walk: the head's shape held 0.95 to 1.00 between frames with either engine.
- **Qwen's side walks: three slid.** Kael's, Garran's and Orin's feet stayed apart in every frame (stride contrast 1.08 to
  1.13, flagged), though the passing step was drawn again twice for each; Maren's, Hollis's and Sefa's came together
  (1.45 to 1.76). Garran's kept a few pixels of the backdrop under the feet, which show at 16x24 as purple specks.
  **SenseNova's** all came together (1.98 to 2.56), with none of the specks: at 16x24 the stride and the passing step
  alternate for every character. This is what SenseNova did for the normal body's walk too (2026-12-03).
- **From behind, Qwen's walk showed its front once:** Garran's back frames carry the emblem from his chest, though his
  back view does not. **SenseNova's showed it five times:** the head turned away but the body kept the front of the
  costume (Kael's buckles, Maren's pouches, Hollis's apron, Sefa's chest straps, Garran's emblem); only Orin's was a back.
  The back frames are drawn from the front picture alone (`reference_strategy`), as the normal walk's are.
- **From the front, legs that barely move** were flagged once for Qwen (Kael's, 0.10) and three times for SenseNova (Kael's,
  Sefa's and Garran's, 0.09 to 0.11).

The pictures and the sheets are in the measuring folder (`kit-step7`), not in the repository. The clips' `passed` lists
(`small_body.passed` in `data/animations.json`) record the directions that read on "auto": the walk and the idle in every
direction.

## Not yet verified

- The cut-out walk in the styles the seven characters above don't cover, such as anime, comic ink, watercolor and manga.
- The cut-out walk with its step drawn by Qwen or Ming, as it is on a card without the 19 GB SenseNova needs to run at
  its usual speed (it can still be picked there, at about a minute a drawing). Their drawings were only cut from their
  saved joints and SAM masks (the fifteen above), not drawn through a job.
- SenseNova's AI walk in the styles of rounds 1 to 5. The table of which styles keep the puppet was measured with
  Mage-Flow, and SenseNova now draws walks by default where it is set up.

- The 8-frame walk through the real model (its plumbing is tested with a stand-in; the poses and prompts are not).
- The experimental `run` clip beyond one four-frame right-facing draft GPU sample. That sample did not alternate legs
  clearly or produce the requested airborne poses; see [gpu-validation.md](gpu-validation.md).
- The pose-guided walk on more than three characters (one semi-realistic, one photorealistic, one fantasy), and on faces,
  hair and clothing the model finds hard: hair from behind changes between frames on several styles.
- The round-3 styles (concept art, stylised 3D render, comic ink, anime, chibi) on the front and back directions, and on
  more than one character: round 3 only drew the right-facing (side) walk.
- A flat-shaded style with a walk that reads as one: the words method flags a slide for pixel art, flat cartoon and voxel
  art's words fallback (stride contrast 1.0 to 1.2). 8-bit pixel art's words fallback did not slide (leg variation 0.39,
  no flag) -- so even within "uses words," which styles actually slide is not predictable either.
- Experimental run, attack, hurt, casting and fall/death clips are available in `data/animations.json`. One four-frame
  right-facing draft GPU sample of each was visually reviewed in September 2026; all showed quality gaps, and run,
  hurt and death/fall failed their intended motion. Other characters, directions and styles remain unverified.
  See [gpu-validation.md](gpu-validation.md).
- Idle is procedural (a breathing loop from the still), not generated. Checked on a real character (the head rises 5 px in 441 and
  the feet never move) but not judged in motion. Its front is made from the relaxed front view; an idle made before that view
  existed keeps the sprite's A-pose until it is made again (the clip's `front` says which: `relaxed` or `sprite`).
- The relaxed front view, measured 2026-12-09 on six characters at Standard (five 16-bit, one painted): the arms came down
  on all five that held them out, with both Qwen-Image-Edit 2511 and SenseNova U1.6 Edit. Its wording keeps what the
  sprite holds: "still holding exactly what they hold in the first image and nothing else". SenseNova kept every staff,
  sword, shield, bow and tankard; Qwen dropped the tankard. Two other wordings failed: "holding anything they carry"
  dropped the props (all of them on Qwen), and a list of examples ("a staff stays in one hand, a shield on the
  forearm...") made both models hand a spear, a sword and a shield to everyone, the innkeeper included.
- The post-apocalypse and cyberpunk settings, and the fantasy and sci-fi tables' new entries: rolled and validated by the
  automated tests (outfits for every gender, no duplicate ids, over 200 seeds each), but no character from either has been
  drawn through the real pipeline yet.
- The round-4 styles (8-bit pixel art, voxel art, watercolor storybook, manga) on the front and back directions, and on
  more than one character: round 4, like round 3, only drew the right-facing (side) walk. Watercolor's and manga's words
  fallback specifically has never been drawn at all -- only their (failed) puppet path was tested, so it is merely assumed
  to behave like the other words-fallback styles rather than measured.
- The four round-4 settings (gothic horror, noir detective, superhero, adventurers' guild): rolled and validated by the
  automated tests (outfits for every gender, no duplicate ids, hundreds of seeds each) and one portrait per setting drawn
  through the real pipeline, but no sprite, walk or model sheet from any of them yet.
- The three newest settings (pirates, Nordic saga, zombie outbreak) add no new style and no new `guided_walk` question --
  every occupation draws with a style that was already verified above -- so they only needed the same rolling checks
  (outfits for every gender, no duplicate ids, hundreds of seeds each) plus one portrait per setting: Josefina Sable, a
  32-year-old pirate first mate (photorealistic, 32.8s); Halla Hardanger, an 85-year-old Nordic saga jarl (semi-realistic,
  13.7s); and Matteo Hartmann, a 40-year-old zombie-outbreak military officer (semi-realistic). All three rendered
  cleanly on the first try: no deformities, and the zombie setting's decay wording (necrotic skin, wounds, torn insignia)
  came through as an unsettling but coherent face, not a broken one. No sprite, walk or model sheet from any of them yet.
  The zombie setting also adds its own `bio_templates` (past tense: "was", not "is") and its own `traits` pool, chosen to
  exclude every word `common.json`'s `trait_looks` turns into a living facial expression, so `default_expression`
  ("a slack-jawed, vacant stare") always wins instead of a stray "warm, friendly smile" on a corpse -- verified by reading
  actual generated bios for five seeds, not just by the passing assertions (see the pattern noted throughout this doc:
  judge text and images by looking at real output, not only by a metric).
- The anthro setting (ten species: seven bipedal anthros, a therianthrope, and two four-legged taurs) also adds no new
  style, so the same "no guided_walk question" logic applies -- but its own body-plan question needed more than one
  portrait to answer, since a head-and-shoulders crop cannot show whether a species below the shoulders actually
  rendered. Six portraits (semi-realistic): a wolf anthro carpenter, an avian anthro hunter, a reptile anthro farmer, a
  therianthrope artist, a taur blacksmith and a dragontaur trapper. All six were coherent with no deformities -- the
  wolf and avian anthros in particular kept a fully muzzled/beaked face with fur- or feather-covered arms exactly as
  worded, and the dragontaur (obsidian scaled skin, small horns, one scaled arm, a finned tail) was the most visually
  striking result of the whole pass. Two measured misses, both real and worth knowing:
  - The reptile anthro and the therianthrope species, whose most distinctive traits (a reptilian snout; clawed hands)
    either compete with the portrait's occupation prop (a straw hat, here) or fall below the shoulders entirely (hands
    are never in a head-and-shoulders crop), came back reading closer to a plain human with an animal detail at the
    edge of frame than to the wolf/avian's unmistakably animal face. Not broken, just a weaker read than the
    face-forward species -- one data point each, worth another seed or two before relying on them.
  - The full-body sprite is where the taur body plan itself was tested, and it does not hold up: both the taur and the
    dragontaur sprite came back as an ordinary two-legged person (in the taur's case, literally wearing the boots its
    blacksmith outfit names) rather than a four-legged animal lower body. Root cause, read from the code rather than
    guessed: the default sprite mode edits the portrait, and that edit prompt (`prompts.sprite_edit`) says only "the
    same woman/man", never the race or its features -- the four-legged description exists only in the portrait
    prompt, which is already gone by the sprite step. Tried `--sprite-mode independent` (which builds the sprite
    prompt from `describe()`, so it DOES carry the race features and the full outfit text) on the same taur character
    and seed: a real improvement -- visible fur down the legs and a fluffy tail between them, a more muzzled face --
    but still two legs, not four. Likely a limit of the underlying model's anatomy prior more than of the prompt: it
    is a well-known general weakness of diffusion image models to draw a centaur-like body as "a human with extra fur
    on normal legs" rather than actually restructure the leg count. Portraits are unaffected (they never show the
    lower body), so this is specifically a full-body/sprite/model-sheet limitation of the two taur species, not a
    setting-breaking one -- documented here rather than worked around, since a real per-species outfit or sprite-mode
    override would be a genuinely separate feature, not a one-line fix. (Since then a taur gets its own sprite prompt, `prompts._taur_sprite`, which describes the four-legged body: see the follow-up below.)

### Taur morphology follow-up (2026-09)

The app now records morphology explicitly and blocks taur full-body jobs by default. I also ran direct ComfyUI draft
tests (576x864, 20 steps, semi-real style) against a taur-specific prompt that separates the human torso from the
quadruped body and removes the generic "extra limbs" negative. The prompt can produce the intended shape, but the
result is not reliable across seeds: some samples still have human legs or replace the human face with an animal head.
Dragontaur samples also varied between one human head and an additional dragon head. The new prompt is available to
the prompt preview, but sprites, animations, and model sheets remain blocked until repeated GPU samples preserve the
human head and four-legged lower body. Portraits and expressions remain available.

## Reproduce

```bash
python -m npcgen generate --style pixel --name "Maya Okafor" --gender female --age 34 --occupation barista \
    --portrait --sprite --animations walk --dirs down left right up --frames 4 --quality standard
python -m npcgen export maya --clip walk --preset grid4 --out out/grid4
python -m npcgen reassemble maya --clip walk        # redo alignment and the report locally, no GPU
```
