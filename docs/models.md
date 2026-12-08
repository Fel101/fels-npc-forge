# Models: which engine draws and which one edits

The **Models** card picks two engines (`npcgen/engines.py`). **Image** draws from text: the portrait, and the full-body sprite
when it is drawn independently. **Edit** changes a picture: the portrait from your photo, the matched sprite, expressions, the
model sheet and every animation frame (up to three reference pictures at once).

| Image | Edit | Notes, measured on a 32 GB card |
|---|---|---|
| MOSS-Image (built in) | MOSS-Image Edit (built in) | About 30 s a portrait and 35 s an edit on a 32 GB card, where ComfyUI holds about 13 GB of VRAM for a portrait and 17 GB for edits. It is what 8 and 12 GB cards start with (about 40 to 50 s a portrait and 50 to 70 s an edit there), and 16 and 24 GB cards use its edits for expressions (about 33 to 40 s an edit) ([hardware.md](hardware.md)). It draws at cfg 2.5 (the edit LoRA at 4.0), so it does use negative prompts. Apache-2.0. The prompts were first tuned on Mage-Flow, the built-in engine before 1.2, so check a few pictures. |
| Z-Image Turbo | | About 16 s, natural varied faces, but pulls hard toward famous characters (below). |
| Qwen Image 2.1 | Qwen Image 2.1 Edit | About 30 s a portrait; the edit is slow (about 100 s a picture). **Non-commercial licence** (NOTICE.md). |
| Qwen-Image 2512 + Lightning (default) | Qwen-Image-Edit 2511 + Lightning (default) | About 30 s; the edit gives real whole bodies and natural poses (in a walk it keeps the character identical but moves the legs little: check the clip). Apache-2.0. |
| SenseNova U1.6 | SenseNova U1.6 Edit | Draws, reads its own picture and corrects it, up to five passes of eight steps: about 25 s a picture on a 32 GB card, where it holds about 20 GB of VRAM. On 8 to 16 GB cards it takes about a minute, with 6 GB (12 and 16 GB cards) to 15 GB (8 GB) of RAM beside the card ([hardware.md](hardware.md)). It was trained at about 4 megapixels, so check its smaller pictures. Apache-2.0. |
| Ming Image 0.2 Design | Ming Image 0.2 Design Edit | A design model (posters, layouts, lettering) that draws ordinary pictures too, 12 steps, about 30 s. The heaviest here: about 30 GB of free VRAM. MIT. |

The big engines are about 20 GB plus an 8-9 GB text encoder, and left loaded they once froze this PC. So they run the careful
way: ComfyUI unloads everything whenever the weights change, a big picture waits for enough free RAM and VRAM before it starts
(on a smaller card, more RAM: [hardware.md](hardware.md#a-slow-engine-stays-your-choice)), the same engine stays loaded between
pictures only while enough RAM stays free, a watchdog stops a picture that runs the PC short of RAM (below 12% of it, 3 to 8 GB)
or stalls, and the models are unloaded when the queue is empty. A picture a big engine cannot make fails, and the job says why
(try it again when the GPU is free); with **Let MOSS-Image draw when the chosen model cannot** switched on (`engine_fallback`, off by default) it is drawn
with MOSS-Image instead, and the job and the picture say so. SenseNova and Ming leave their templates' prompt enhancer off, so the
wording NPC Forge builds reaches them as written.

The big engines run at cfg 1, so **they ignore negative prompts**: only the positive wording steers them. Two things that showed on
Z-Image and are fixed in the tables: a superhero's "hero's costume with a cape and a chest symbol" came out as Superman's
costume (the outfits now name their own colours and a plain chest), and chibi's "two heads tall" drew a second head.
One is not fixed, because it is Z-Image's own: a long-haired pirate captain (a woman, in the test) came out as Jack Sparrow in
17 of 17 draws, whatever the wording; Mage-Flow and both Qwen engines drew her right. Its note in the Models card says so.
The CLI takes `--image-model`, `--edit-model` and `--engine-fallback` / `--no-engine-fallback`; what they are when not given comes from `config.json`'s `options`, else the Qwen pair with no fallback.

**May you sell what a model makes?** Every model has its own licence, and the pickers say so: a tag after each name (`Z-Image Turbo ·
commercial OK`, `Qwen Image 2.1 · non-commercial`), a note under the chosen model with its licence and a **Details** button, and the
**Licences of every model** button (Models and options, About) with each licence's summary, links and the date it was read. Every
character carries a badge for the worst model that made anything of it, and the Library can filter by it. In short: Z-Image Turbo,
Qwen-Image 2512, Qwen-Image-Edit 2511, the built-in MOSS-Image and SenseNova U1.6 are Apache-2.0 and Ming Image 0.2 Design is MIT
(fine for commercial work); Qwen Image 2.1 and Breeze TTS 2 are non-commercial; Mage-Flow, the built-in engine before 1.2, is
**not cleared** (MIT, but Microsoft says research only), and so are the pictures it drew; Hunyuan3D, Pixal3D, Trellis2 and Idol
carry conditions. [licences.md](licences.md) has the list, how ratings are worked out, the `config.json` setting that makes
the Apache-2.0 pair the default (it is the default now), and how to keep the list current. It is what each model's page says, not legal advice.

## One model on the GPU at a time

**One model at a time** is a switch on the Models card (Models & options) and in the
header GPU light's popup, on by default. Before NPC Forge makes a picture, it waits
for Voice Lab and Altera to finish their work and release the GPU. While an app is
busy the queue shows what it is doing, and you can cancel. Once Forge holds the
GPU lock alone, it unloads LM Studio's and Ollama's models, so a chat reply is
never cut off. **Allow unloading LM Studio and Ollama models**, under the switch,
is on by default and saved as `gpu.unload_external_models`. Turn it off to keep
their models loaded: a picture then waits for the card to empty, and stops with
a message that names the program if it does not. Forge checks ComfyUI and Windows' per-process memory
before loading the model. The first time Forge unloads
another app's model, the job says so. Only pictures are affected: Voice Lab and a
chat in Altera share the GPU either way. The header GPU light shows who holds the
lock ("NPC Forge, alone: pictures").

Turn it off if your card has room for everything at once; the Models card's **Your
PC** box says whether yours is likely to need it ([hardware.md](hardware.md)).
The switch is saved as `gpu.one_model_at_a_time` in `config.json`, and a change
applies from the next job. With it off, if a picture needs more memory while Voice Lab is using it, the queue offers
**Ask Voice Lab to free the GPU**. Forge frees its ComfyUI models after the queue
has been idle for `gpu.unload_idle_seconds` (120 by default) or before it sends
speech to Voice Lab.
