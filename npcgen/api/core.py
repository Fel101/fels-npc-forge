"""What every part of the API uses: the route table, the errors and answers a route gives, and the app a request belongs to."""
import contextvars
import re

CURRENT_APP = contextvars.ContextVar("npcforge_app", default=None)

# Bump when web/app.js starts needing something an older server does not provide; the page compares it with its own
# REQUIRED_API and switches the newer features off (with a banner) instead of crashing. A test keeps the two in sync.
API_VERSION = 58             # 58: a portrait from the owner's own picture; 57: GET /api/search and /api/backup (docs/files.md); 56: a local text model writes dialogue and a described sheet (docs/writing.md); jobs that wait for ComfyUI; `was` on a save


class ApiError(Exception):
    def __init__(self, status, message, headers=None):
        super().__init__(message)
        self.status, self.message, self.headers = status, message, headers or {}


class Raw:
    """A non-JSON response (static file, image, zip). `etag` enables 304 replies for repeat requests."""
    def __init__(self, body, ctype, headers=None, status=200, etag=None):
        self.body, self.ctype, self.headers, self.status, self.etag = body, ctype, headers or {}, status, etag


ROUTES = []


def route(method, pattern, own_page_only=False):
    """Answer `method` requests for paths that match `pattern`: fn(query, body, *groups) returns what goes out as JSON, or a Raw.
    `own_page_only` refuses a request that another site's page made the browser send."""
    def deco(fn):
        if own_page_only:
            fn.own_page_only = True
        ROUTES.append((method, re.compile("^" + pattern + "$"), fn))
        return fn
    return deco


def current_app():
    app = CURRENT_APP.get()
    if app is None:
        raise RuntimeError("No NPC Forge application is active")
    return app


FILE_TYPES = {".png": "image/png", ".json": "application/json", ".wav": "audio/wav", ".ogg": "audio/ogg", ".glb": "model/gltf-binary"}
