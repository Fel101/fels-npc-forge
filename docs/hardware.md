# What your PC can make

NPC Forge works without a graphics card: characters, their personalities and backstories, dialogue packs, cast packs and
scene scripts need none, and neither does the MCP server for AI agents. A text model in LM Studio can also write the
dialogue, and that one does want a card ([writing.md](writing.md)). Pictures, animation and 3D models are drawn by
models in [ComfyUI](https://github.com/comfyanonymous/ComfyUI), and those need a graphics card, with the PC's RAM beside it.

The **Your PC** box at the top of the Models card (Models & options) reads the card ComfyUI draws on and the PC's RAM,
says which of the sizes below it is, lists what it makes, and offers the best models for it. A new page starts with them;
you can still pick any model. A request through the API or MCP that names no model gets them too (`config.json`'s
`options` still win).

## The sizes

On a PC with 32 GB of RAM:

| Card | Makes | Also, with more RAM beside the card | Slowly | Starts with |
|---|---|---|---|---|
| None, or no ComfyUI | Characters with their personalities and backstories, dialogue packs (JSON, Ink, Yarn Spinner), cast packs, scene scripts, and the MCP server for AI agents | | | |
| About 8 GB | All of that, and portraits and expressions with MOSS-Image | Portraits with Z-Image Turbo (17 GB), pictures and edits with SenseNova U1.6 (15 GB) | | MOSS-Image and MOSS-Image Edit, which use about 18 GB of RAM beside the card |
| About 12 GB | All of that, full-body sprites with MOSS-Image Edit and 3D models with Hunyuan3D 2.1 made from them, and pictures and edits with SenseNova U1.6 | Portraits with Z-Image Turbo (12 GB) or Qwen-Image 2512 (18 GB) | Expressions with Qwen-Image-Edit 2511 (18 GB; about 6 times as long, since its first picture took 10 minutes) | MOSS-Image and MOSS-Image Edit |
| About 16 GB | All of that, portraits with Z-Image Turbo, and full-body sprites with Qwen-Image-Edit 2511 and 3D models made from them | Portraits with Qwen-Image 2512 (15 GB), expressions with Qwen-Image-Edit 2511 (13 GB) | | Z-Image Turbo and MOSS-Image Edit |
| About 24 GB | All of that, portraits with Qwen-Image 2512 and expressions with Qwen-Image-Edit 2511 | Portraits with Z-Image Turbo (12 GB) | | Qwen-Image 2512 and MOSS-Image Edit |
| 32 GB | Everything: model sheets, walk cycles and other animation, and 3D models with Trellis2 and Pixal3D too | | | Qwen-Image 2512 and Qwen-Image-Edit 2511 |

With 64 GB of RAM a size makes what is in the "more RAM" column too, and the 12, 16 and 24 GB sizes start with Qwen-Image
2512 for portraits. With 16 GB of RAM, every size below 32 GB starts with MOSS-Image. The full card streams nothing from
RAM, so there the RAM decides nothing (Trellis2 and Pixal3D used 18 and 21 GB of it all the same).

Below 32 GB, expressions start with MOSS-Image Edit: on 12 to 24 GB it took about 33 to 50 s an edit, against
Qwen-Image-Edit 2511's 60 to 65 s after its first, with half the RAM, and it kept the face on a Z-Image Turbo portrait.
The 12 GB size is there because it makes what 8 GB doesn't: MOSS-Image Edit's full-body sprites (52 s) and Hunyuan3D models
from them (88 s).

Not on 24, 16 or 12 GB: model sheets and walk cycles (at 24 GB a picture crawled past the 420 s limit in November's
measurements, before ComfyUI streamed from RAM; they were not run again), and so neither Trellis2 nor Pixal3D, which build
a 3D model from the model sheet's four views. On every size below 32 GB the pictures need the whole card to run at their
usual speed, so the Your PC box suggests keeping One model at a time on.

**Set up ComfyUI**, in the same box, ticks what a size makes and installs its model files after a yes. On a 32 GB PC: 13.3
GB for 8 GB, 20.7 GB for 12 GB, 72.3 GB for 16 GB, 73.7 GB for 24 GB and 90.4 GB for 32 GB
([comfyui-setup.md](comfyui-setup.md)).

## RAM beside the card

ComfyUI 0.47 keeps what doesn't fit on the card in the PC's RAM and streams it across as it draws (Windows counts it as
"shared" memory). The picture is the same; it takes longer, and it needs RAM beside the card, more the smaller the card:

- MOSS-Image: about 6 GB beside a 12 to 32 GB card, 13 to 18 GB beside a real 8 GB card.
- SenseNova U1.6: about 6 GB beside a 12 or 16 GB card, 15 GB beside an 8 GB card.
- Z-Image Turbo: 8 to 17 GB. Qwen-Image 2512 and Qwen-Image-Edit 2511: 13 to 18 GB beside a 12 or 16 GB card.

Below 32 GB, a size starts with an engine only when it used at most a third of the PC's RAM beside a card of that size (a
PC whose RAM isn't known counts as 32 GB): Windows, the browser, NPC Forge and a voice or chat model need the rest.
MOSS-Image is the exception. A size starts with it when nothing else fits, and the Your PC box then says how much RAM it
uses. The box lists the other engines with the RAM they need, and Set up ComfyUI leaves them unticked.

## A slow engine stays your choice

Any engine can be picked on any card. NPC Forge refuses or stops a picture when the PC can't hold it, never only because it
is slow (`npcgen/engines.py`):

- **Before a picture**, a big engine starts when the free RAM and the free card memory match one of the card sizes it
  finished on, with the RAM it used there plus 4 GB. SenseNova on a 16 GB card needs about 10 GB of free RAM; on an 8 GB
  card, about 19 GB. Otherwise the picture is refused, saying what was free and how much is needed. An engine that was
  never measured uses its own figures.
- **While it draws**, a card that stays full for 30 s means a crawl, and the picture is stopped, except on a card size the
  engine was measured on: there a full card is ComfyUI streaming from RAM. A picture may take twice the longest one
  measured on that size, or 420 s, whichever is longer. Qwen-Image-Edit's first picture on a 12 GB card took 616 s, so
  there it may take 1,232 s.
- **The RAM guard** always stands, since running out of RAM is what froze PCs, and slowness never did. A picture stops
  when the free RAM falls below 12% of the PC's RAM, between 3 and 8 GB (3.8 GB on a 32 GB PC, 7.7 GB on a 64 GB one).
  A big engine stays loaded for the next picture only while twice that is free.

## One model at a time

The switch beside the Your PC box (and in the header GPU light's popup). On, before NPC Forge makes a picture it asks
Voice Lab, Altera, LM Studio and Ollama to unload their models, and they wait until it is done. Off, pictures share the
card with them. The Your PC box says whether your card is likely to need it: it compares what a picture needs (the room of
the smallest card it ran on at its usual speed) plus about 8 GB for a small voice model and a chat model with the card. See
[models.md](models.md#one-model-on-the-gpu-at-a-time).

## The measurements

Measured on 2026-12-07 on an AMD Radeon AI PRO R9700 (32 GB) under Windows 11, with ComfyUI 0.47.2 and PyTorch 2.12 for
ROCm 7.14, in a PC with 64 GB of RAM. The 8 GB MOSS-Image rows are a real 8 GB card, measured on 2026-12-05: an NVIDIA
GeForce RTX 5070 Laptop GPU in a laptop with 32 GB of RAM, with ComfyUI Desktop 0.47.2. Qwen-Image-Edit's sprite, model
sheet and walk rows, the 3D rows made from them, Z-Image Turbo at 24 GB and the Mage-Flow rows are from 2026-11-25, with
ComfyUI 0.37.0 and PyTorch 2.13, and were not run again.

| What | 32 GB card | 24 GB card | 16 GB card | 12 GB card | 8 GB card |
|---|---|---|---|---|---|
| Portrait, MOSS-Image | 44 s, 12.6 GB, RAM 4.3 GB | not run | 44 s, 12.3 GB, RAM 5.3 GB | 50 s, 12.3 GB (over by 1.3), RAM 4.4 GB | 40 s, 6.1 GB + 1.2 GB shared, RAM 12.7 GB |
| Portrait, Z-Image Turbo | 18 s, 24.7 GB, RAM 5.6 GB | 32 s, 21.4 GB + 2.5 GB shared, RAM 11.7 GB | 42 s, 15.7 GB (over by 0.7) + 3.9 GB shared, RAM 8.0 GB | 36 s, 13.6 GB (over by 2.6) + 4.9 GB shared, RAM 11.6 GB | 28 s, 10.0 GB (over by 3.0) + 8.1 GB shared, RAM 16.5 GB, no helper |
| Portrait, Qwen-Image 2512 + Lightning | 30 s, 30.8 GB + 3.4 GB shared, RAM 8.2 GB | 42 s, 21.9 GB + 5.8 GB shared, RAM 7.3 GB | 38 s, 14.8 GB + 11.2 GB shared, RAM 15.0 GB | 40 s, 12.7 GB (over by 1.7) + 12.3 GB shared, RAM 17.9 GB | not run |
| Four expressions, MOSS-Image Edit | 132 s, 17.1 GB, RAM 5.6 GB | 134 s, 17.1 GB, RAM 5.6 GB | 160 s, 16.6 GB (over by 1.6) + 2.2 GB shared, RAM 5.8 GB | 206 s, 14.1 GB (over by 3.1) + 4.2 GB shared, RAM 5.7 GB | 281 s, 6.3 GB + 5.8 GB shared, RAM 17.6 GB |
| Four expressions, Qwen-Image-Edit 2511 + Lightning | 138 s, 30.8 GB + 5.5 GB shared, RAM 8.0 GB | 279 s, 21.8 GB + 5.8 GB shared, RAM 7.1 GB | 301 s, 16.4 GB (over by 1.4) + 11.1 GB shared, RAM 12.8 GB | 780 s (steps: 616, 44, 59, 60 s), 14.2 GB (over by 3.2) + 13.1 GB shared, RAM 18.2 GB | not run |
| Full-body sprite from the portrait, Qwen-Image-Edit 2511 | 30 s, 28.9 GB + 3.1 GB shared, RAM 5.6 GB | 38 s, 22.4 GB + 4.9 GB shared, RAM 8.2 GB | 58 s, 15.8 GB + 4.6 GB shared, RAM 8.6 GB | not run | not run |
| Model sheet, four views, Qwen-Image-Edit 2511 | 102 s, 29.4 GB + 2.4 GB shared, RAM 4.7 GB | stopped after 833 s: a picture took more than Forge's 420 s limit (steps: 34, 426, 36, 34, 301, 4 s) | not run | not run | not run |
| Walk cycle, four frames facing the camera, Qwen-Image-Edit 2511 | 135 s, 30.3 GB + 1.9 GB shared, RAM 5.7 GB | stopped after 528 s: a picture took more than Forge's 420 s limit (steps: 527, 0 s) | not run | not run | not run |
| 3D model, Hunyuan3D 2.1 | 48 s, 8.2 GB, RAM 9.2 GB | not run | not run | not run | not run |
| 3D model, Trellis2 | 229 s, 16.6 GB, RAM 18.2 GB | not run | stopped after 733 s: ComfyUI failed in node 73 (Trellis2PreProcessImage): zero-size array to reduction operation minimum which has no identity (steps: 38, 225, 240, 225, 4 s) | not run | not run |
| 3D model, Pixal3D (medium) | 1320 s, 10.8 GB, RAM 21.0 GB | not run | not run | not run | not run |
| Full-body sprite from the portrait, MOSS-Image Edit | 36 s, 17.1 GB, RAM 5.8 GB | not run | 44 s, 14.7 GB + 2.2 GB shared, RAM 5.8 GB | 52 s, 12.2 GB (over by 1.2) + 2.2 GB shared, RAM 5.8 GB | not run |
| 3D model, Hunyuan3D 2.1, from MOSS-Image Edit's sprite | 76 s, 14.9 GB, RAM 9.1 GB | not run | 78 s, 14.9 GB, RAM 9.1 GB | 88 s, 11.5 GB (over by 0.5) + 1.6 GB shared, RAM 9.1 GB | not run |
| Four expressions, MOSS-Image Edit on a Z-Image Turbo portrait | 134 s, 17.2 GB, RAM 6.7 GB | not run | 228 s, 12.9 GB + 4.2 GB shared, RAM 6.7 GB | not run | not run |
| Four expressions, SenseNova U1.6 Edit | 94 s, 20.4 GB, RAM 6.1 GB | not run | 225 s, 14.8 GB, RAM 6.2 GB | 239 s, 11.5 GB (over by 0.5), RAM 6.1 GB | 197 s, 9.9 GB (over by 2.9) + 9.4 GB shared, RAM 14.7 GB, no helper |
| Portrait, Mage-Flow | 24 s, 12.7 GB, RAM 4.9 GB | not run | 20 s, 12.9 GB, RAM 7.7 GB | not run | not run |
| Four expressions, Mage-Flow-Edit | 159 s, 15.3 GB, RAM 5.1 GB | not run | 163 s, 15.5 GB, RAM 7.7 GB | not run | not run |

Each cell is one run: how long the job took, the most graphics memory ComfyUI's process held, and the most RAM it used
(private bytes). "Shared" is memory ComfyUI used through the card from the PC's own memory, shown when over 1 GB. On the
full card ComfyUI keeps whatever it may, so a peak there is what it took, not what it needs: the smaller cards say what it
needs. A job includes the pictures it is made from when they were not there yet (the Z-Image Turbo and MOSS-Image row
draws its portrait too).

- **Not run:** that job was not run at that size. The sizes then go by its peak on the full card, or by a smaller card it
  ran on at its usual speed, and a 3D model also by the pictures it is made from.
- **Over by** (GB): ComfyUI's own card memory went past what a card of that size leaves free (the size less 1 GB). On this
  AMD card ComfyUI's working memory is 2 to 4 GB bigger than on NVIDIA: a MOSS-Image portrait used 9.1 GB at "8 GB" here,
  and 6.3 GB on the laptop's real 8 GB card. A run counts when the job finished and went no further over than 4 GB; on a
  real card that part goes to shared memory, a little more slowly.
- **No helper:** at 8 GB the helper process froze the PC for about 2 minutes while Windows moved memory back and forth, so
  those runs used ComfyUI's own limit alone. ComfyUI could then spill into the rest of the card, so they show what can run
  on 8 GB, and no size starts with an engine because of them.
- **Qwen-Image-Edit 2511 at 12 GB:** its first picture took 616 s, read from disk while RAM was short; the next three took
  about a minute each.
- **Trellis2 at 16 GB** (2026-11-25) stopped because the model sheet's front view, made first, came out black.
- Every picture was looked at afterwards, not only timed. A smaller card changed the time, never the picture.

**How.** `scripts/measure_gpu.py` queues each job through a Forge with a library of its own, starting from an empty card,
and reads ComfyUI's process every half second from Windows' per-process counters, as NPC Forge's own GPU check does. A
smaller card is the same card with ComfyUI started with `--reserve-vram` (32 GB less the size, plus 1.5 GB) and a helper
process holding the rest of the card. Windows shares a little over 29 GB of this card among all programs, so it may move
part of the helper out; what counts is ComfyUI's own memory, inside the card or over by no more than 4 GB (above). One
character per engine (a fantasy character, semi-realistic style) at Standard quality.

**What the smaller cards mean.** Told how much room it has, ComfyUI loads what fits and streams the rest from RAM, as it
does on a real card of that size. The check against the real 8 GB card: MOSS-Image's four expressions took 259 s at
"8 GB" here and 280 s on the laptop. Exact 12 and 16 GB figures need real cards; the hardware report form on GitHub is the
place to send them. ComfyUI's older loader (`--disable-dynamic-vram`) did worse: MOSS-Image's expressions took 303 s
instead of 160 s at 16 GB, and Qwen-Image filled 51 GB of RAM until NPC Forge's RAM guard stopped it, so keep ComfyUI's
default.

**Black pictures.** In November's measurements, with the card made to look like 16 GB and no `--reserve-vram`, Qwen-Image
2512 and Qwen-Image-Edit 2511 sometimes finished without an error and returned a black picture. NPC Forge refuses a
picture of one flat colour from the big engines: the step fails, says the GPU ran short of memory, and frees ComfyUI's
models (`npcgen/engines.py`). None came out black on 2026-12-07.

```
python scripts/measure_gpu.py --forge http://127.0.0.1:8775                       # the full card
python scripts/measure_gpu.py --forge http://127.0.0.1:8775 --card-gb 16 --ballast-python <a Python with PyTorch>
python scripts/measure_gpu.py --forge http://127.0.0.1:8775 --card-gb 8 --no-helper       # ComfyUI's own limit alone
python scripts/measure_gpu.py --table local/hardware data/hardware.json --keep    # the table the Your PC box reads
```

Run the Forge it measures with `NPCGEN_MEASURE=1` (it skips the start check whose figures are being measured, the crawl
check and the 420 s limit) and with One model at a time off, and its ComfyUI with `--reserve-vram` for the size measured.
`--keep` keeps the runs already in the table that the new folder has none for.

**What a size makes.** A job belongs to a size when it ran on a card of that size; one that was not run at a size belongs
to it when its peak on the full card fits, or when it ran at its usual speed on a smaller card. One that finished but took
more than three times as long as on the full card is listed as slow, with how many times as long. A size starts with the
best engines that run on it at their usual speed (or slowly, when none does) within a third of the PC's RAM, expressions
below 32 GB with MOSS-Image Edit first, and portraits with MOSS-Image only when no other engine fits. The big engines'
start check uses each card size they finished on, less a little, and the RAM they used there plus 4 GB
(`npcgen/hardware.py`).
