# Set up ComfyUI

NPC Forge draws its pictures and 3D models in [ComfyUI](https://www.comfy.org/download). **Set up ComfyUI** puts in the
model files each size of graphics card needs, so nobody has to copy them into ComfyUI's folders by hand. Characters,
personalities, dialogue packs, cast packs and the MCP server need none of this.

Choose **Add a portrait** on the character sheet to check what that portrait needs. For other models, open
**Set up ComfyUI…** in the **Your PC** box on the Models card.

## Where ComfyUI is

- **ComfyUI is running on this computer** (at `comfy_url`, `http://127.0.0.1:8188` unless `config.json` says otherwise): it
  says where its folders are (`GET /internal/folder_paths`), the folders of `extra_model_paths.yaml` included. A file is
  there when it is in any folder ComfyUI lists for its kind. A new file goes into the first listed folder that has the kind's
  own name (`models/diffusion_models`, not the older `models/unet` ComfyUI lists before it), so it lands where
  [requirements.md](requirements.md) and ComfyUI's own pages say. ComfyUI sees a new model file at once; there is nothing to restart.
- **ComfyUI is not running:** choose its folder with **Choose the ComfyUI folder…** (this computer's own folder picker), or
  type it under *Details*. It is the folder with ComfyUI's `models` and `custom_nodes` folders in it; for the portable ZIP,
  the folder it was unpacked into works too. The choice is kept in `config.json` as `"comfy_folder"`, and files go into its
  `models` folders. A running ComfyUI always wins over the chosen folder.
- **ComfyUI runs on another computer:** nothing is put there from here. Use the table below on that computer.
- **No ComfyUI yet:** the dialog links to [comfy.org](https://www.comfy.org/download) (ComfyUI Desktop or the portable ZIP).
  NPC Forge does not install ComfyUI itself.

The folder picker opens on the computer NPC Forge runs on, so it is not offered when NPC Forge asks for a password (the LAN
mode): type the folder instead.

## What each size of card needs

Picking a size ticks what that card makes, from the measurements in [hardware.md](hardware.md); the card ComfyUI reports
is picked to start with. Anything can be ticked or unticked. On a PC with 32 GB of RAM:

| Card | Parts | Files | Download |
|---|---|---|---|
| About 8 GB | MOSS-Image | 4 | 13.3 GB |
| About 12 GB | MOSS-Image, Hunyuan3D 2.1 | 5 | 20.7 GB |
| About 16 GB | MOSS-Image, Z-Image Turbo, Qwen-Image-Edit 2511, Hunyuan3D 2.1 | 12 | 72.3 GB |
| About 24 GB | MOSS-Image, Qwen-Image 2512, Qwen-Image-Edit 2511, Hunyuan3D 2.1 | 11 | 73.7 GB |
| 32 GB | Z-Image Turbo, Qwen-Image 2512, Qwen-Image-Edit 2511, Hunyuan3D 2.1, Pixal3D, Trellis2 | 15 | 90.4 GB |

Below 32 GB, ComfyUI keeps what doesn't fit on the card in the PC's RAM, so a size ticks only what needs at most a third
of the PC's RAM beside the card. The rest still runs there and can be ticked. With 64 GB of RAM, the 12, 16 and 24 GB
sizes also tick Z-Image Turbo, Qwen-Image 2512 and Qwen-Image-Edit 2511 (94.4 GB in all).

Qwen-Image 2512 and Qwen-Image-Edit 2511 share their text encoder and VAE, which are downloaded once. The 8 and 12 GB
sizes start with MOSS-Image for portraits and edits, and 16 and 24 GB with MOSS-Image Edit for expressions. The 32 GB size
doesn't tick it, but it can be ticked on any card.

| Part | Files (ComfyUI folder, size, where from) | Size |
|---|---|---|
| Portraits with Z-Image Turbo | `diffusion_models/z_image_turbo_bf16.safetensors` (12.3 GB, [Comfy-Org/z_image_turbo](https://huggingface.co/Comfy-Org/z_image_turbo))<br>`text_encoders/qwen_3_4b.safetensors` (8.0 GB, same)<br>`vae/ae.safetensors` (335 MB, same) | 20.7 GB |
| Portraits with Qwen-Image 2512 | `diffusion_models/qwen_image_2512_fp8_e4m3fn.safetensors` (20.4 GB, [Comfy-Org/Qwen-Image_ComfyUI](https://huggingface.co/Comfy-Org/Qwen-Image_ComfyUI))<br>`text_encoders/qwen_2.5_vl_7b_fp8_scaled.safetensors` (9.4 GB, same)<br>`vae/qwen_image_vae.safetensors` (254 MB, same)<br>`loras/Qwen-Image-Lightning-4steps-V2.0.safetensors` (1.7 GB, [lightx2v/Qwen-Image-Lightning](https://huggingface.co/lightx2v/Qwen-Image-Lightning)) | 31.8 GB |
| Expressions, sprites, model sheets and animation with Qwen-Image-Edit 2511 | `diffusion_models/Qwen-Image-Edit-2511-FP8_e4m3fn.safetensors` (20.4 GB, [1038lab/Qwen-Image-Edit-2511-FP8](https://huggingface.co/1038lab/Qwen-Image-Edit-2511-FP8))<br>`text_encoders/qwen_2.5_vl_7b_fp8_scaled.safetensors` and `vae/qwen_image_vae.safetensors` (as above)<br>`loras/Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors` (850 MB, [lightx2v/Qwen-Image-Edit-2511-Lightning](https://huggingface.co/lightx2v/Qwen-Image-Edit-2511-Lightning)) | 30.9 GB |
| 3D models with Hunyuan3D 2.1 | `checkpoints/hunyuan_3d_v2.1.safetensors` (7.4 GB, [Comfy-Org/hunyuan3D_2.1_repackaged](https://huggingface.co/Comfy-Org/hunyuan3D_2.1_repackaged)) | 7.4 GB |
| 3D models with Pixal3D | `diffusion_models/pixal3d_multiview_int8_convrot.safetensors` (5.6 GB, [Comfy-Org/Pixal3D](https://huggingface.co/Comfy-Org/Pixal3D))<br>`clip_vision/dino_v3_L_naf_fp32.safetensors` (1.2 GB, same)<br>`vae/trellis_2_shape_vae_bf16.safetensors` (1.1 GB, same)<br>`vae/trellis_2_texture_vae_bf16.safetensors` (948 MB, same)<br>`background_removal/birefnet.safetensors` (444 MB, [Comfy-Org/BiRefNet](https://huggingface.co/Comfy-Org/BiRefNet))<br>and NPC Forge's own head-texture node | 9.3 GB |
| 3D models with Trellis2 | `background_removal/birefnet.safetensors` (as above), NPC Forge's own shape-decode node, and the [ComfyUI-Trellis2](https://github.com/visualbruno/ComfyUI-Trellis2) node pack with its Pixal3D models, which NPC Forge does not install (on an AMD or RTX 50 card, with [NPC Forge's patch for it](model-import.md#the-patch-for-amd-and-rtx-50-cards)) | 444 MB |
| MOSS-Image, the built-in engine: draws and edits (picked for 8 to 24 GB cards) | `diffusion_models/moss_image_sft_int8_convrot.safetensors` (5.4 GB), `text_encoders/qwen3.5_9b_w4a8_gptq.safetensors` (7.3 GB), `vae/flux2-vae_small.safetensors` (250 MB), `loras/moss_image_edit_lora_rank_64_bf16.safetensors` (297 MB), all [Comfy-Org/MOSS-Image](https://huggingface.co/Comfy-Org/MOSS-Image) | 13.3 GB |
| Pictures and edits with SenseNova U1.6 (not picked for any size) | `checkpoints/sensenova_u1.6_8b_mot_int8_convrot.safetensors` (17.6 GB), `loras/sensenova_u1.6_8b_mot_8step_lora_bf16.safetensors` (815 MB), both [Comfy-Org/SenseNova-U1](https://huggingface.co/Comfy-Org/SenseNova-U1) | 18.4 GB |
| Pictures and edits with Ming Image 0.2 Design (not picked for any size) | `diffusion_models/ming_image_0.2_design_int8_convrot.safetensors` (6.2 GB), `text_encoders/ming_image_0.2_ling_mini_2.0_int8_convrot.safetensors` (19.5 GB), `vae/ming_image_vae_bf16.safetensors` (254 MB), all [Comfy-Org/Ming-Image](https://huggingface.co/Comfy-Org/Ming-Image) | 25.9 GB |
| 3D models in colour with Idol (not picked for any size) | `diffusion_models/idol_fp16.safetensors` (741 MB), `clip_vision/dino_v3_vit_h_bf16.safetensors` (1.7 GB), `vae/idol_decoder_fp16.safetensors` (576 MB), `vae/flux2-vae.safetensors` (336 MB), all [Comfy-Org/Idol](https://huggingface.co/Comfy-Org/Idol), and `background_removal/birefnet.safetensors` (as above) | 3.8 GB |

Each part shows its licence as the [licence list](licences.md) rates it. No size starts with the last three (SenseNova runs
on every size, slowly below 32 GB: [hardware.md](hardware.md)), so they are offered but never ticked for you. Qwen Image 2.1 (non-commercial) and the 3D clean-up's extra
models (SDPose, SAM 3.1, the upscalers) are not in the helper: their own cards say what is missing and where it comes from.

The Qwen-Image 2512 model the measurements in [hardware.md](hardware.md) used was another uploader's fp8 copy of the same
weights (20.48 GB); the helper installs Comfy-Org's, which ComfyUI's own templates use (20.43 GB). A file of the right name
but another size is used as it is (below), so a PC that already has the other copy keeps it.

## If Qwen-Image-Edit 2511 crawls on a 32 GB card

Measured on 2026-12-09 on an AMD Radeon AI PRO R9700 (32 GB) with ComfyUI 0.47.4: Qwen-Image-Edit 2511's animation and
battle drawings, which give it two pictures to work from, took 130 to 330 s each instead of about 21 s. Only the first
drawing after the model loaded was fast. The cause is ComfyUI's dynamic VRAM loader (its `comfy-aimdo` package): started
with `--disable-dynamic-vram`, ComfyUI drew the same pictures in 21 to 23 s. SenseNova U1.6 Edit is fine either way
(about 14 s).

That switch has two costs. ComfyUI keeps about 4.5 GB on the card after a Qwen drawing, so with **One model at a time**
on, NPC Forge's GPU check may refuse the next job until ComfyUI is restarted. And ComfyUI warns when it starts that
the switch will be removed soon. Below 32 GB keep ComfyUI's default: there the older loader was slower
([hardware.md](hardware.md)).

## What is there, and what Install does

A file counts as **there** by its name and size. Then:

- **A different copy** (the right name, another size): NPC Forge uses it as it is and never replaces it.
- **Install** checks the SHA-256 of each file already there before it counts it. A file of the pinned size whose hash does
  not match is damaged: the pinned file is downloaded beside it and replaces it only once it has arrived whole.
- **A missing file** is downloaded from the Hugging Face commit NPC Forge pins for it (`data/comfy_models.json`), checked
  against its size and SHA-256, and only then put in place. One that does not match is deleted and the install says so.
- **Nothing is downloaded without a yes:** Install shows what it will fetch, how much and where, and asks first.
- **Progress and Stop:** the dialog shows each file, how much has arrived, the speed and the time left. Stop (or closing
  NPC Forge) keeps what arrived beside the file, as `<name>.npcforge-part` (ComfyUI does not list it), and the next Install
  carries on from there. A download that breaks off is taken up again a few times on its own.
- **Room:** Install says before it starts when the drive has too little free space, and leaves 1 GB spare.
- **NPC Forge's own ComfyUI nodes** (for Pixal3D and Trellis2) are copied into `custom_nodes`, as
  `scripts/install_pixal_head_node.py` does; ComfyUI loads them when it next starts, and the dialog says so. A folder of that
  name holding another node is left alone. Other people's node packs are named with their page, never installed.

`HF_ENDPOINT`, as Hugging Face's own tools read it, points the downloads at a mirror.

## For scripts

| Route | What it does |
|---|---|
| `GET /api/comfy-setup` | Where ComfyUI is, the tier, what each tier ticks, every part with its files, nodes and licence, and the install in progress (`?progress=1`: just the install) |
| `POST /api/comfy-setup/install` | `{"parts": ["image:zimage", ...], "yes": true}`: starts the install. Refused without `"yes": true` |
| `POST /api/comfy-setup/stop` | Stops it; what arrived is kept |
| `POST /api/comfy-setup/folder` | `{"folder": "D:/ComfyUI"}`, `{"pick": true}` (this computer's folder picker) or `{"folder": null}` |

## Changing a pin

`python scripts/pin_comfy_models.py` writes `data/comfy_models.json` from each repository's current commit, reading Hugging
Face's file lists (no model is downloaded). `--check` checks that every pinned commit still serves the same size and
SHA-256. A test checks that every file a part loads is pinned.
