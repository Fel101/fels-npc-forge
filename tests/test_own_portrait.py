"""A finished picture from the owner's computer as the portrait: kept as it is, labelled as theirs, and nothing said about it that
NPC Forge does not know. Nothing here needs a GPU."""
import copy
import io
import json
import subprocess
import threading
import time
import urllib.parse
import zipfile

import pytest
from PIL import Image, PngImagePlugin

from npcgen import character_card, config, export, gamekit, jobs, licences, media, service
from npcgen.api import serving
from npcgen.library import Library
from test_server import api  # noqa: F401  (a fixture)

KIND = {"Content-Type": "application/x-npcforge-picture"}


def picture(mode="RGB", colour=(40, 90, 160), size=(60, 80), form="PNG", hole=False, **options):
    image = Image.new(mode, size, colour)
    if hole:
        image.paste((0, 0, 0, 0), (0, 0, size[0], 20))
    out = io.BytesIO()
    image.save(out, form, **options)
    return out.getvalue()


def opened(data):
    return Image.open(io.BytesIO(data))


def saved(api):  # noqa: F811
    _, draft = api("POST", "/api/roll", {"setting": "modern", "style": "semi_real"})
    return api("POST", "/api/npcs", draft)[1]


# ---- the file --------------------------------------------------------------------------------------------------------------
def test_the_picture_keeps_its_shape_and_its_transparency():
    png, clear = service.clean_picture(picture("RGBA", (40, 90, 160, 255), hole=True))
    assert clear and opened(png).mode == "RGBA" and opened(png).size == (60, 80) and opened(png).getpixel((0, 0))[3] == 0
    png, clear = service.clean_picture(picture("RGBA", (40, 90, 160, 255)))                  # an alpha channel that hides nothing
    assert not clear and opened(png).mode == "RGB"
    png, clear = service.clean_picture(picture(form="JPEG"))
    assert not clear and opened(png).format == "PNG"
    assert opened(service.clean_picture(picture(size=(4096, 1024)))[0]).size == (2048, 512)
    with pytest.raises(ValueError, match="valid image"):
        service.clean_picture(b"a text file")


def test_a_file_that_says_ai_made_it_is_believed():
    def noted(key, text="masterpiece"):
        info = PngImagePlugin.PngInfo()
        info.add_text(key, text)
        return picture(pnginfo=info)
    assert [media.says_ai(noted(key)) for key in ("parameters", "prompt", "workflow", "Author")] == [True, True, True, False]
    assert media.says_ai(media.label(picture(), ["Z-Image Turbo"])) and not media.says_ai(media.label(picture(), ai_generated=False))
    assert media.says_ai(picture(form="JPEG") + media.AI_SOURCE.encode())                    # IPTC's words, wherever the file keeps them
    assert not media.says_ai(picture()) and not media.says_ai(picture(form="JPEG")) and not media.says_ai(media.PNG + b"broken")


def test_the_owners_picture_is_never_called_a_model():
    label = media.read_label(media.label(picture(), [media.UPLOADED]))
    assert label["ai-generated"] is False and label["models"] == []
    label = media.read_label(media.label(picture(), [media.UPLOADED_AI]))
    assert label["ai-generated"] is True and label["models"] == []
    label = media.read_label(media.png(opened(picture()), models=[media.UPLOADED, "Qwen-Image-Edit 2511"]))  # an expression drawn from it
    assert label["ai-generated"] is True and label["models"] == ["Qwen-Image-Edit 2511"]


# ---- the character -----------------------------------------------------------------------------------------------------------
def test_an_uploaded_picture_is_the_portrait_and_the_old_one_is_kept(api):  # noqa: F811
    npc = saved(api)
    lib, url = api.app.lib, f"/api/npcs/{npc['id']}/portrait-upload"
    lib.write_asset(npc["id"], "portrait.png", media.label(picture(colour=(200, 0, 0)), ["Z-Image Turbo"]))
    lib.update(npc["id"], lambda n: n["assets"].update(
        portrait={"file": "portrait.png", "engine": "Z-Image Turbo", "seed": 7}, sprite={"file": "sprite.png", "mode": "match"},
        expressions={"happy": {"file": "expressions/happy.png"}}, model_3d={"file": "model_3d.glb"}))

    status, npc = api("POST", url + "?name=C%3A%5Cart%5CMira%20final.png", headers=KIND, raw_body=picture())
    assert status == 200
    portrait, assets = npc["assets"]["portrait"], npc["assets"]
    assert (portrait["engine"], portrait["source"], portrait["uploaded"]) == ("Uploaded picture", "upload", "Mira final.png")
    assert portrait["size"] == [60, 80] and portrait["transparent"] is False and "raw" not in portrait
    assert assets["sprite"]["stale"] and assets["expressions"]["happy"]["stale"] and assets["model_3d"]["stale"]  # drawn from the old one
    data = lib.read_asset(npc["id"], "portrait.png")
    assert opened(data).convert("RGB").getpixel((5, 5)) == (40, 90, 160)
    for file in ("portrait.png", "thumb.png"):
        label = media.read_label(lib.read_asset(npc["id"], file))
        assert label["ai-generated"] is False and label["models"] == [], file
    (old,) = assets["candidates"]["portrait"]
    assert old["seed"] == 7

    # The earlier one can come back, and then the uploaded one is in the list, still marked as the owner's
    status, back = api("POST", f"/api/npcs/{npc['id']}/assets/portrait/candidates/{old['id']}/select")
    assert status == 200 and back["assets"]["portrait"]["engine"] == "Z-Image Turbo"
    mine = next(c for c in back["assets"]["candidates"]["portrait"] if c.get("source") == "upload")
    assert media.read_label(lib.read_asset(npc["id"], mine["file"]))["ai-generated"] is False
    with zipfile.ZipFile(io.BytesIO(lib.export_zip([npc["id"]]))) as z:
        assert media.read_label(z.read(f"{npc['id']}/portrait.png"))["models"] == ["Z-Image Turbo"]


@pytest.mark.parametrize("asked, ai", [("", False), ("&ai=1", True)])
def test_its_card_and_exports_say_whose_it_is(api, asked, ai):  # noqa: F811
    npc = saved(api)
    status, npc = api("POST", f"/api/npcs/{npc['id']}/portrait-upload?name=Mira.png{asked}", headers=KIND, raw_body=picture(size=(256, 256)))
    assert status == 200 and npc["assets"]["portrait"]["engine"] == (media.UPLOADED_AI if ai else media.UPLOADED)
    report = licences.check(npc)
    assert report["verdict"] == "unclear" and [m["id"] for m in report["models"]] == ["uploaded_picture"] and report["unknown"] == []
    with zipfile.ZipFile(io.BytesIO(character_card.build(api.app.lib, npc, "charx"))) as z:
        fels = json.loads(z.read("card.json"))["data"]["extensions"]["fels"]
        assert media.read_label(z.read("assets/icon/images/main.png"))["ai-generated"] is ai
    assert fels["ai_generated"] is ai and fels["licence"]["rating"] == "not_cleared"
    assert media.read_label(character_card.build(api.app.lib, npc, "png"))["ai-generated"] is ai
    record = export._provenance(npc, npc["assets"]["portrait"], [[npc["assets"]["portrait"]["engine"]]], "portrait")
    assert record["ai_generated"] is ai and record["note"].startswith("AI-generated.") is ai


def test_a_see_through_picture_gets_a_flat_backdrop_to_draw_from(api):  # noqa: F811
    npc = saved(api)
    api.app.lib.update(npc["id"], lambda n: n["appearance"].update(outfit="a grey coat", accessory="", hair="black", skin_tone="", extra=""))
    data = picture("RGBA", (40, 90, 160, 255), hole=True)
    status, npc = api("POST", f"/api/npcs/{npc['id']}/portrait-upload?name=cut.png", headers=KIND, raw_body=data)
    portrait = npc["assets"]["portrait"]
    assert status == 200 and portrait["transparent"] is True and portrait["key"] == "magenta" and portrait["raw"] == "portrait_raw.png"
    raw = opened(api.app.lib.read_asset(npc["id"], "portrait_raw.png"))
    assert raw.mode == "RGB" and raw.getpixel((0, 0)) == (255, 0, 255) and raw.getpixel((5, 60)) == (40, 90, 160)
    status, npc = api("POST", f"/api/npcs/{npc['id']}/portrait-upload?name=whole.png", headers=KIND, raw_body=picture())
    assert status == 200 and not api.app.lib.resolve(npc["id"], "portrait_raw.png").exists()


def test_what_cannot_be_used_is_refused_and_changes_nothing(api, monkeypatch):  # noqa: F811
    npc = saved(api)
    url = f"/api/npcs/{npc['id']}/portrait-upload?name=x.png"
    assert api("POST", url, headers={"Content-Type": "text/plain"}, raw_body=picture())[0] == 415     # (only our own page's kind of request)
    assert "picture file itself" in api("POST", url, {})[1]["error"]
    status, bad = api("POST", url, headers=KIND, raw_body=b"not a picture")
    assert status == 400 and "PNG, JPEG or WebP" in bad["error"]
    assert api("POST", "/api/npcs/nobody-000000/portrait-upload", headers=KIND, raw_body=picture())[0] == 404
    monkeypatch.setattr(api.app.jobs, "busy_npc", lambda other: other == npc["id"])
    assert api("POST", url, headers=KIND, raw_body=picture())[0] == 409
    monkeypatch.setattr(serving, "MAX_PICTURE_BODY", 50)
    assert api("POST", url, headers=KIND, raw_body=picture())[0] == 413
    assert "portrait" not in api.app.lib.get(npc["id"])["assets"]


def test_a_game_kit_does_not_say_the_owners_picture_came_from_the_wrong_engine():
    kit = gamekit._Kit.__new__(gamekit._Kit)
    kit.allowed, kit.groups, kit._engine_notes = {"portrait": ["Z-Image Turbo"]}, [], {}
    kit.check_engines("the portrait picture", [media.UPLOADED], "portrait")
    assert kit.engine_notes() == [] and kit.groups == [[media.UPLOADED]]


def test_a_strange_file_name_is_only_a_label(tmp_path):
    lib = Library(tmp_path)
    npc = lib.create({"setting": "modern", "style": "semi_real", "seed": 1, "profile": {"first_name": "A", "last_name": "B"}, "appearance": {}})
    png, clear = service.clean_picture(picture())
    for name, label in (("../../evil<b>.png", "evil_b_.png"), ("", "picture"), (None, "picture"), ("Ünï 1.png", "Ünï 1.png")):
        assert jobs.use_uploaded_picture(lib, npc["id"], png, clear, name, False)["assets"]["portrait"]["uploaded"] == label


# ---- the page ---------------------------------------------------------------------------------------------------------------
PROBE = r"""<script>(async () => {
  const sleep = ms => new Promise(done => setTimeout(done, ms));
  const until = async (what, test, ms = 20000) => {
    const end = Date.now() + ms;
    for (;;) { const got = await test(); if (got) return got; if (Date.now() > end) throw new Error('timed out waiting for ' + what); await sleep(30); }
  };
  const r = {}, $ = q => document.querySelector(q), all = q => [...document.querySelectorAll(q)];
  const button = (name, root = document) => [...root.querySelectorAll('button')].find(b => b.textContent.trim() === name);
  const drawn = colour => new Promise(done => { const c = document.createElement('canvas'); c.width = 90; c.height = 60; const x = c.getContext('2d'); x.fillStyle = colour; x.fillRect(0, 0, 90, 60); c.toBlob(done, 'image/png'); });
  const choose = async (name, colour) => {
    const files = new DataTransfer(); files.items.add(new File([await drawn(colour)], name, { type: 'image/png' }));
    const input = $('#portrait-file'); input.files = files.files; input.dispatchEvent(new Event('change', { bubbles: true }));
    return until('the question', () => $('.own-picture'));
  };
  const cap = () => $('.tile.portrait .cap')?.textContent || '';
  const card = async () => {
    button('Export character card').click();
    const box = await until('the card window', () => { const d = $('dialog[aria-labelledby=characterCardTitle]'); return d && button('Download CHARX', d) && d; });
    const png = button('Download PNG', box), hint = [...box.querySelectorAll('p.hint')].some(p => !p.hidden && p.textContent.includes('no portrait yet'));
    const got = [png.disabled, hint]; button('Close', box).click(); return got;
  };
  try {
    await until('the page', () => $('#sidebar'), 60000);
    button('Roll NPC').click(); await until('a character', () => button('Use my own picture…'));
    let ask = await choose('mine.png', '#246');                                    // (never saved: using the picture saves the character first)
    r.first = ask.textContent.includes('Earlier versions'); button('Cancel', ask).click(); await until('it to close', () => !$('.own-picture'));
    r.cancelled = !!button('Use my own picture…') && !$('.tile.portrait img');
    button('Save').click(); await until('the save', () => button('Export character card')); r.bare = await card();
    ask = await choose('mine.png', '#246'); r.fits = ask.scrollWidth <= ask.clientWidth; button('Use this picture', ask).click();
    await until('the portrait', () => cap().includes('your picture mine.png')); r.cap = cap(); r.full = await card();
    ask = await choose('robot.png', '#624'); r.second = ask.textContent.includes('Earlier versions'); $('#ownPictureAi').click(); button('Use this picture', ask).click();
    await until('the second', () => cap().includes('robot.png')); r.ai = cap(); r.kept = all('.tile.portrait .version').length;
    const real = window.fetch; window.fetch = (...a) => String(a[0]).includes('portrait-upload') ? Promise.reject(new Error('gone')) : real(...a);
    ask = await choose('third.png', '#111'); button('Use this picture', ask).click();
    r.failed = (await until('the reason', () => { const p = ask.querySelector('[role=alert]'); return !p.hidden && p.textContent; })); r.open = $('.own-picture') === ask; window.fetch = real;
  } catch (error) { r.error = String(error && error.stack || error); }
  fetch('/__test_portrait/' + encodeURIComponent(JSON.stringify(r)));
})();</script>"""


@pytest.mark.usefixtures("page_start")
def test_in_chrome_a_picture_of_ones_own_becomes_the_portrait(tmp_path, monkeypatch):
    from test_walk_page import _chrome
    chrome = _chrome()
    if not chrome:
        pytest.skip("Chrome is not installed")
    import server

    monkeypatch.setenv("FELS_SUITE_DIR", str(tmp_path / "suite"))
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    seen, done, static_response = {}, threading.Event(), serving.static_response

    def with_probe(path):
        if path.startswith("/__test_portrait/"):
            seen.update(json.loads(urllib.parse.unquote(path[len("/__test_portrait/"):])))
            done.set()
            return serving.Raw(b"", "text/plain", status=204)
        response = static_response(path)
        if path == "/":
            response.body = response.body.replace(b"</body>", PROBE.encode() + b"</body>", 1)
        return response

    monkeypatch.setattr(serving, "static_response", with_probe)
    cfg = copy.deepcopy(config.DEFAULTS)
    cfg.update(library_path=tmp_path / "library", comfy_url="http://127.0.0.1:9")
    httpd = server.create_server(("127.0.0.1", 0), server.App(cfg))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        log_path = tmp_path / "chrome-stderr.log"
        with log_path.open("wb") as errors:
            browser = subprocess.Popen(
                [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run", "--disable-background-networking",
                 "--window-size=1200,800", f"--user-data-dir={tmp_path / 'chrome-profile'}", f"http://127.0.0.1:{httpd.server_address[1]}/"],
                stdout=subprocess.DEVNULL, stderr=errors)
            try:
                deadline = time.monotonic() + 120
                while browser.poll() is None and time.monotonic() < deadline and not done.wait(0.25):
                    pass
            finally:
                browser.kill()
                browser.wait(timeout=10)
        assert done.is_set(), "Chrome sent nothing back.\n" + log_path.read_text("utf-8", errors="replace")[-2000:]
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
    assert "error" not in seen, seen["error"] + " " + json.dumps(seen)
    assert seen["first"] is False and seen["cancelled"] is True and seen["fits"] is True
    assert seen["bare"] == [True, True] and seen["full"] == [False, False]             # the PNG card waits for a portrait
    assert seen["cap"] == "90×60 · your picture mine.png"
    assert seen["second"] is True and seen["ai"].endswith("your picture robot.png · made with AI") and seen["kept"] == 1
    assert "Is it still running?" in seen["failed"] and seen["open"] is True
