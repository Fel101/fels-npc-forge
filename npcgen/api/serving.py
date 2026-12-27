"""The web server: static files, who may ask, reading a request, and turning a route's answer into a reply."""
import base64
import hmac
import ipaddress
import json
import mimetypes
import os
import pathlib
import re
import socket
import sys
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .. import config as cfgmod, scene_recording
from ..app import App
from ..comfy import ComfyError
from ..errors import NotFound
from .characters import MODEL_UPLOAD_TYPE, PICTURE_UPLOAD_TYPE
from .core import ApiError, CURRENT_APP, ROUTES, Raw
from .extension_host import MOUNTS, shown

WEB = cfgmod.ROOT / "web"

# On Windows mimetypes reads the registry, which may not know these (the style samples, the 3D viewer's decoders).
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("image/svg+xml", ".svg")


def _serve(root, rel):
    root = pathlib.Path(root).resolve()
    target = (root / rel).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise ApiError(404, "Not found")
    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return Raw(target.read_bytes(), ctype, {"Cache-Control": "no-store"})


def static_response(path):
    for prefix, root in MOUNTS.items():                       # pages added by local extensions
        if path.startswith(prefix):
            if not shown(prefix.split("/")[2]):
                raise ApiError(404, "Not found")
            return _serve(root, path[len(prefix):] or "index.html")
    return _serve(WEB, "index.html" if path in ("/", "") else path.lstrip("/"))


# ---- HTTP plumbing ---------------------------------------------------------------------------------------------------------
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _loopback(host):
    if str(host).lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _auth_header(token):
    encoded = base64.b64encode(f"npcforge:{token}".encode("ascii")).decode("ascii")
    return "Basic " + encoded


class NPCServer(ThreadingHTTPServer):
    """An HTTP server owns exactly one App and shuts its worker down with the socket."""
    daemon_threads = True
    # How many connections may wait to be accepted. Python's own 5 is fewer than a browser opens at once, and Windows refuses the
    # rest: one refused script file left the whole page blank, on 7 of 90 loads (2026-12-24).
    request_queue_size = 128
    # The port is this NPC Forge's alone. With SO_REUSEADDR, which HTTPServer sets, Windows lets a second program of the same
    # user bind a port another one listens on, and both answer there (two Alteras did on the RTX 5070 laptop, 2026-12-05).
    # On Windows the port is claimed exclusively instead, as Voice Lab does; elsewhere SO_REUSEADDR never shares a listening
    # port and lets NPC Forge start again at once.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, address, app, require_auth=False):
        self.npc_app = app
        self.require_auth = require_auth
        app.password_needed = bool(require_auth)        # what only the computer NPC Forge runs on may do (its own folder picker)
        self._app_closed = False
        super().__init__(address, Handler)

    def server_close(self):
        try:
            super().server_close()
        finally:
            if not self._app_closed:
                self._app_closed = True
                self.npc_app.close()


def create_server(address, app=None, require_auth=None):
    """Application factory: build an isolated App + HTTP server, with no import-time worker or library singleton."""
    app = app or App()
    external = not _loopback(address[0])
    # The caller may require auth on loopback (e.g. tests), but may never disable it on a network bind.
    protected = external or bool(require_auth)
    token = app.cfg.get("auth_token")
    if protected:
        if not isinstance(token, str) or len(token) < 16:
            app.close()
            raise ValueError("Non-loopback binding requires NPCGEN_AUTH_TOKEN with at least 16 characters")
        try:
            token.encode("ascii")
        except UnicodeEncodeError:
            app.close()
            raise ValueError("NPCGEN_AUTH_TOKEN must contain ASCII characters only") from None
    try:
        return NPCServer(address, app, protected)
    except Exception:
        app.close()
        raise


MAX_BODY = 2_000_000       # largest request body the API reads
MODEL_UPLOAD = re.compile(r"/api/npcs/[a-z0-9-]+/model-upload")
MAX_MODEL_BODY = 320 << 20  # a .glb the owner uploads as a character's model (a raw generator shape is bigger: it comes in through ComfyUI's folders, npcgen/import3d.py)
PICTURE_UPLOAD = re.compile(r"/api/npcs/[a-z0-9-]+/portrait-upload")
MAX_PICTURE_BODY = 16_000_000  # a picture the owner uploads as a character's portrait
MAX_VIDEO_BODY = scene_recording.MAX_FRAMES_BODY
MAX_DRAIN = 16_000_000     # largest refused body read and thrown away so the error reply arrives (Handler._drain_body)


class Handler(BaseHTTPRequestHandler):
    server_version = "NPCForge/1.0"

    def log_request(self, code="-", size="-"):
        if code == 200 and self.command == "GET" and self.path == "/api/gpu?lock=1":
            return
        super().log_request(code, size)

    def log_message(self, fmt, *args):
        line = fmt % args                                    # args are not always strings (send_error passes an HTTPStatus)
        if "/api/jobs" not in line:                          # the UI polls the queue constantly; keep the log readable
            sys.stderr.write("%s - %s\n" % (self.address_string(), line))

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _guard(self, method):
        """This server can spend GPU time and delete files, so refuse requests that did not come from our own page."""
        host_header = self.headers.get("Host") or ""
        try:
            hostname = urllib.parse.urlsplit("//" + host_header).hostname or ""
        except ValueError:
            hostname = ""
        if self.server.require_auth:
            supplied = self.headers.get("Authorization") or ""
            expected = _auth_header(self.server.npc_app.cfg["auth_token"])
            if not hmac.compare_digest(supplied, expected):
                raise ApiError(401, "Authentication required", {"WWW-Authenticate": 'Basic realm="NPC Forge", charset="UTF-8"'})
        elif hostname not in LOCAL_HOSTS:
            raise ApiError(403, "Forbidden host")
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlparse(origin).netloc != host_header:
            raise ApiError(403, "Cross-origin requests are not allowed")
        media = method == "POST" and re.fullmatch(r"/api/scenes/scene-[a-f0-9]{10}/frames", self.path)
        model = method == "POST" and MODEL_UPLOAD.fullmatch(urllib.parse.urlsplit(self.path).path)
        picture = method == "POST" and PICTURE_UPLOAD.fullmatch(urllib.parse.urlsplit(self.path).path)
        if method != "GET" and not ("application/json" in (self.headers.get("Content-Type") or "")
                                    or (media and "application/x-npcforge-frames" in (self.headers.get("Content-Type") or ""))
                                    or (model and MODEL_UPLOAD_TYPE in (self.headers.get("Content-Type") or ""))
                                    or (picture and PICTURE_UPLOAD_TYPE in (self.headers.get("Content-Type") or ""))):
            raise ApiError(415, "Content-Type must be application/json")

    def _dispatch(self, method):
        token = CURRENT_APP.set(self.server.npc_app)
        self._body_read = False              # until the body is read; _send drains it otherwise
        try:
            self._guard(method)
            parsed = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(parsed.path)
            query = urllib.parse.parse_qs(parsed.query)
            body = {}
            if method in ("POST", "PUT"):
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    raise ApiError(400, "Content-Length must be a non-negative number") from None
                if length < 0:
                    raise ApiError(400, "Content-Length must be a non-negative number")
                media = method == "POST" and re.fullmatch(r"/api/scenes/scene-[a-f0-9]{10}/frames", path)
                sound_upload = method == 'POST' and re.fullmatch(r'/api/scenes/scene-[a-f0-9]{10}/media', path)
                model_upload = method == "POST" and MODEL_UPLOAD.fullmatch(path)
                picture_upload = method == "POST" and PICTURE_UPLOAD.fullmatch(path)
                if length > (MAX_VIDEO_BODY if media else MAX_MODEL_BODY if model_upload else MAX_PICTURE_BODY if picture_upload
                             else 8_000_000 if sound_upload else MAX_BODY):
                    raise ApiError(413, "Request too large")
                raw = self.rfile.read(length) if length else b""
                self._body_read = True
                if media:
                    try:
                        revision = int(self.headers.get("X-Scene-Revision", ""))
                    except ValueError:
                        raise ApiError(400, "Missing scene revision") from None
                    fingerprint = self.headers.get("X-Scene-Fingerprint") or ""
                    if not re.fullmatch(r"[a-f0-9]{64}", fingerprint):
                        raise ApiError(400, "Missing scene fingerprint")
                    body = {"revision": revision, "fingerprint": fingerprint, "frames": raw}
                elif model_upload and MODEL_UPLOAD_TYPE in (self.headers.get("Content-Type") or ""):
                    body = {"glb": raw}
                elif picture_upload and PICTURE_UPLOAD_TYPE in (self.headers.get("Content-Type") or ""):
                    body = {"picture": raw}
                else:
                    try:
                        body = json.loads(raw) if raw else {}
                    except ValueError:
                        raise ApiError(400, "Body is not valid JSON") from None
                if not isinstance(body, dict):
                    raise ApiError(400, "Body must be a JSON object")
            if not path.startswith("/api/"):
                if method != "GET":
                    raise ApiError(405, "Method not allowed")
                if path == "/favicon.ico":                      # the page names its icon (/icon.svg); stop browsers asking for this one
                    return self._send(Raw(b"", "image/x-icon", status=204))
                return self._send(static_response(path))
            for m, rx, fn in ROUTES:
                match = rx.match(path)
                if match and m == method:
                    if getattr(fn, "own_page_only", False) and self.headers.get("Sec-Fetch-Site") == "cross-site":
                        raise ApiError(403, "Open NPC Forge directly to export a character card.")
                    return self._send(fn(query, body, *match.groups()))
            allowed = any(rx.match(path) for _, rx, _ in ROUTES)
            raise ApiError(405 if allowed else 404, "Method not allowed" if allowed else "Unknown API endpoint")
        except ApiError as e:
            self._send_json({"error": e.message}, e.status, e.headers)
        except ComfyError as e:
            self._send_json({"error": str(e)}, 502)
        except NotFound as e:
            self._send_json({"error": f"Not found: {e.args[0] if e.args else e}"}, 404)
        except ConnectionError:                                 # the browser went away (a broken pipe, a reset, or on Windows
            pass                                                # an abort, WinError 10053): nobody is left to answer
        except Exception as e:                                  # a bug: report it to the UI and the console
            traceback.print_exc()
            self._send_json({"error": f"Server error: {type(e).__name__}: {e}"}, 500)
        finally:
            CURRENT_APP.reset(token)

    def _send_json(self, payload, status=200, headers=None):
        self._send(Raw(json.dumps(payload).encode(), "application/json", headers=headers, status=status))

    def _drain_body(self):
        """Read and throw away the body of a request refused before its body was read (wrong content type, too large, a
        forbidden host). The connection closes after every reply, and closing a socket with unread data in it resets the
        connection on Windows: the client then saw a dropped connection instead of our error, 2 times in 30 for a 1 MB body
        (measured 2026-09-25). Only what fits under MAX_DRAIN is read, a chunk at a time, so nothing big is buffered."""
        if getattr(self, "_body_read", True):
            return
        self._body_read = True
        try:
            left = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        if not 0 < left <= MAX_DRAIN:
            return
        before = self.connection.gettimeout()
        try:
            self.connection.settimeout(5)            # a client that never sends the body it announced cannot hold the thread
            while left > 0:
                chunk = self.rfile.read(min(left, 65536))
                if not chunk:
                    break
                left -= len(chunk)
        except OSError:
            pass
        finally:
            self.connection.settimeout(before)

    def _send(self, result):
        self._drain_body()
        if not isinstance(result, Raw):
            result = Raw(json.dumps(result).encode(), "application/json")
        if result.etag and self.headers.get("If-None-Match") == result.etag:
            result = Raw(b"", result.ctype, {"Cache-Control": "no-cache"}, status=304, etag=result.etag)
        if result.etag:
            result.headers["ETag"] = result.etag
        if result.status == 200 and result.ctype.startswith(('audio/', 'video/')) and self.command == 'GET':
            result.headers['Accept-Ranges'] = 'bytes'
            requested = self.headers.get('Range')
            if_range = self.headers.get('If-Range')
            if requested and (not if_range or if_range == result.etag):
                size = len(result.body)
                match = re.fullmatch(r'bytes=(\d{0,20})-(\d{0,20})', requested)
                start, end = -1, -1
                if match and any(match.groups()) and size:
                    first, last = match.groups()
                    if first:
                        start = int(first); end = min(int(last), size - 1) if last else size - 1
                    elif int(last) > 0:
                        start, end = max(0, size - int(last)), size - 1
                if not 0 <= start <= end < size:
                    result.status = 416; result.body = b''
                    result.headers['Content-Range'] = f'bytes */{size}'
                else:
                    result.status = 206; result.body = result.body[start:end + 1]
                    result.headers['Content-Range'] = f'bytes {start}-{end}/{size}'
        self.send_response(result.status)
        self.send_header("Content-Type", result.ctype)
        self.send_header("Content-Length", str(len(result.body)))
        for k, v in result.headers.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(result.body)
