"""Looking through what is written about a character: the bio, the manner, the looks and the dialogue.

The Library's own search box matches what its cards already show (name, job, heritage, hair...). These texts are not in the list
the page gets, so the library keeps them in memory beside its cards and looks through them here (GET /api/search). In a text a word counts where it begins one: "art" finds an artist and not a heart, "fish" finds fishing."""
import re

FIELDS = (("Bio", "profile", "bio"), ("Quirk", "profile", "quirk"), ("Life goal", "profile", "goal"), ("Pet peeve", "profile", "peeve"),
          ("How they talk", "profile", "speech"), ("Comes across", "profile", "demeanor"), ("Personality", "profile", "personality"),
          ("Hobbies", "profile", "hobbies"), ("Marks", "appearance", "distinguishing"), ("Outfit", "appearance", "outfit"),
          ("Accessory", "appearance", "accessory"))
LONGEST = 200           # characters of a search that are read; the page's box takes no more
AROUND = 60             # characters shown on each side of the first word found


def texts(npc):
    """[(what it is, the text, the text in lower case)] of one character: its described words, its sheet, then each dialogue line."""
    rows = []

    def add(label, value):
        text = ", ".join(str(v) for v in value) if isinstance(value, list) else value
        if isinstance(text, str) and text.strip():
            text = " ".join(text.split())
            rows.append((label, text, text.lower()))
    look = npc.get("appearance") if isinstance(npc.get("appearance"), dict) else {}
    add("Description" if npc.get("freeform") else "Extra notes", look.get("extra"))
    for label, part, key in FIELDS:
        add(label, (npc.get(part) or {}).get(key))
    lines = (npc.get("dialogue") or {}).get("lines") if isinstance(npc.get("dialogue"), dict) else None
    for category in (lines.values() if isinstance(lines, dict) else ()):
        for line in (category if isinstance(category, list) else ()):
            add("Dialogue", line.get("text") if isinstance(line, dict) else line)
    return rows


def words(query):
    """The words to look for: each one once, in lower case."""
    return list(dict.fromkeys(str(query or "")[:LONGEST].lower().split()))


def look(rows, wanted):
    """None, or what one character's texts have of the `wanted` words: {"words": those found, "parts": [{"label", "text", "words"}]}.
    The parts are as few texts as have all of those words between them, the one with most of them first, each cut to the part
    around its longest word."""
    left, parts = list(wanted), []
    begins = {word: re.compile(r"(?<!\w)" + re.escape(word)) for word in wanted}
    while left:
        most, best = [], None
        for row in rows:
            here = [w for w in left if w in row[2] and begins[w].search(row[2])]
            if len(here) > len(most):
                most, best = here, row
        if best is None:
            break
        label, text, low = best
        parts.append({"label": label, "text": _part(text, begins[max(most, key=len)].search(low).start()), "words": [w for w in wanted if begins[w].search(low)]})
        left = [w for w in left if w not in most]
    return {"words": [w for w in wanted if w not in left], "parts": parts} if parts else None


def _part(text, at):
    start, end = max(at - AROUND, 0), min(at + AROUND + 20, len(text))
    if start:                                   # begin and end at a whole word
        start = text.find(" ", start, at) + 1 or start
    if end < len(text):
        end = max(text.rfind(" ", at, end), at) if " " in text[at:end] else end
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")
