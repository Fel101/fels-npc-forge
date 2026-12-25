# Writing with a local model

NPC Forge can have a text model on your own PC write for a character: their **dialogue**, a **single line** again, and what
your **description** leaves open on the sheet. Nothing is sent anywhere. Without a text model everything works as before:
the built-in dialogue templates need none.

## What you need

[LM Studio](https://lmstudio.ai/) with its local server on (`http://127.0.0.1:1234`; `"lmstudio_url"` in `config.json` names
another address) and a text model downloaded in it. ComfyUI is not needed.

**Models & options → Writing** shows which model writes and lists the others you have. The ones below were tried on two
characters and one description, on a Radeon AI PRO R9700 (32 GB) with 64 GB of RAM, on 2026-12-24:

| Model | File | Loading | 15 lines of dialogue | What it wrote |
|---|---|---|---|---|
| **Qwen4 35B-A3B** (Q4_K_M, the default) | 37 GB | 30 to 46 s | 4 to 8 s | Lively and in character |
| Gemma 4 26B-A4B (Q4_K_M) | 16.9 GB | 26 s | 34 to 44 s | As good, much slower |
| Gemma 4 12B | 7.8 GB | 13 s | 5 to 6 s | Clean, plainer |
| Qwen3.5 9B | 6.5 GB | 21 s | 4 to 12 s | Lively, makes more up |

Qwen4's file is larger than a 32 GB card, so LM Studio keeps part of it in the PC's RAM. On a smaller card, or with 32 GB of
RAM, start with Gemma 4 12B. Without any of the four, nothing is chosen for you: pick one of your own models in the menu.
`"writer_model": "gemma-4-12b-it"` in `config.json` changes the default for the page and for other programs.

Qwen4 was then given eight rolled characters in eight settings, and all 120 lines passed the checks below at the first try. Read
them all the same before you ship them: a model can contradict itself, or make up a fact you do not want.

## Dialogue

On a saved character's **Dialogue** tab, **Write with local model** writes three greetings, idle remarks, trade, quest and
farewell lines from the sheet: how they talk, their goal, quirk and job. **Rewrite** under a line asks for another one in its
place. **Use templates** fills in the ready-made sentences at once, as before. All of it stays editable.

- Every line is checked: labels, stage directions, brackets and lines of more than 240 characters are refused and asked for once
  more. When a kind of line has none left, the job fails and says so, and the old dialogue stays.
- Lines you typed while the model was writing are not overwritten: the card says **The new lines are ready**, and **Show them**
  swaps yours for them.
- A voiced line whose text changed is marked outdated, as after an edit by hand.

## Describe

**Create** answers at once with the character, as always. The blank fields of the sheet (job, traits, hobbies, quirk, goal,
pet peeve, manner and bio) then fill in by themselves. What you typed or locked is kept. The name stays the one NPC Forge rolled
unless your description says one, and so does a race; the age follows the description ("in his sixties"). **The pictures still
follow your own words only**: nothing the model makes up reaches them.

When LM Studio was closed, or for an older character, **Fill in the blanks** above the sheet does the same. **Fill in
described characters by itself**, under Models & options → Writing, turns the automatic part off.

## Sharing the graphics card

Writing is a job in the queue, ahead of pictures that have not started. With **One model at a time** on (the default):

- ComfyUI's models are unloaded first, and the text model is unloaded when a picture or a voice needs the card, or after five
  minutes without writing.
- **Writing right after a picture takes longer.** ComfyUI keeps about 4.7 GB on the card once it has drawn something, and nothing
  outside ComfyUI can take that back. Loaded the usual way beside it, Qwen4 wrote 3 tokens (pieces of words) a second. So NPC Forge then loads
  a mixture-of-experts model (its name has a part like "A3B") with its experts in ordinary memory, which made that 19. A whole
  dialogue took 70 s instead of 141, against 33 s with a ComfyUI that had not drawn yet (loading included; an AMD R9700 with
  32 GB, 2026-12-24). Other models are loaded as always, and are slow there: Gemma 4 12B wrote 5 tokens a second. For full speed,
  write before you draw, or restart ComfyUI first.
- A model that you loaded in LM Studio yourself is used when it is the chosen one, and never unloaded by the writing. When you have
  a different big one loaded, the job says which, and leaves it alone. (Pictures have a switch of their own for that:
  [models.md](models.md).)

## Licences

The character records which model wrote (`dialogue.models`, `profile.text_models`), and its licence badge counts them. The four
models above are Apache-2.0: free for commercial use. Any other model shows as **not cleared** until you have read its own
licence ([licences.md](licences.md)).

## For other programs (API 56)

- `GET /api/writer`: the model that writes unless a request names one, the models there are, and what is missing.
- `POST /api/npcs/<id>/dialogue/write` `{"model": ..., "line": ...}` queues a job. Both are optional; `line` is the id of the one line
  to write again (`quest_2`). The dialogue is replaced when the job is done, and not when somebody changed it meanwhile.
- `POST /api/write/sheet` `{"npc": {...}, "model": ...}` queues a job for a described character that need not be saved. Nothing is saved:
  the finished step's `result` holds the fields to put in its `profile`.
