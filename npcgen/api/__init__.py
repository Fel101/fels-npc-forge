"""The HTTP API and the web server around it, one file per subject (server.py starts it).

A file adds its routes to core.ROUTES when it is imported, so every one of them is named here. docs/api.md lists the routes; run
scripts/make_api_doc.py after changing one."""
from . import about, backup, bodies, cards, casts, characters, creatures, dialogue, exports, items, scenes  # noqa: F401
from . import setup, updates, voices, work  # noqa: F401
