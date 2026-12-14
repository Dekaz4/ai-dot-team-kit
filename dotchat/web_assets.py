"""Dot Chat project workspace, served entirely by the local desktop backend."""
from functools import lru_cache
from html import escape
import json
from pathlib import Path

from .github_ui import GITHUB_CSS, GITHUB_HTML, GITHUB_JS
from .personal_ui import DOT_CSS, DOT_HTML, DOT_JS


_THEME_LABELS = {
    "pastel": "Claro",
    "telegram": "Telegram",
    "dark": "Oscuro",
}
_STATIC = Path(__file__).with_name("static")
_ASSETS = {
    "/static/workspace.css": ("workspace.css", "text/css; charset=utf-8", GITHUB_CSS + DOT_CSS),
    "/static/workspace.js": ("workspace.js", "text/javascript; charset=utf-8", GITHUB_JS + DOT_JS),
}
for _name in ("studio.css", "conversation.css", "robots.css", "changes.css", "appearance.css",
              "robots.js", "changes.js", "appearance.js"):
    _mime = "text/css" if _name.endswith(".css") else "text/javascript"
    _ASSETS[f"/static/{_name}"] = (_name, f"{_mime}; charset=utf-8", "")


@lru_cache(maxsize=1)
def _template():
    return (_STATIC / "index.html").read_text(encoding="utf-8").replace("__DOTCHAT_PANELS__", GITHUB_HTML + DOT_HTML)


@lru_cache(maxsize=len(_ASSETS))
def static_resource(path):
    """Return only the named, token-free workspace assets."""
    if path not in _ASSETS:
        return None
    filename, content_type, panels = _ASSETS[path]
    content = (_STATIC / filename).read_text(encoding="utf-8").replace("__DOTCHAT_THEME_NAMES__", json.dumps(_THEME_LABELS))
    return content_type, (content + "\n" + panels).encode("utf-8")


def render_html(session_token, theme="pastel"):
    theme_key = theme if theme in _THEME_LABELS else "pastel"
    return (
        _template()
        .replace("__DOTCHAT_TOKEN__", escape(session_token, quote=True))
        .replace("__DOTCHAT_THEME__", theme_key)
        .replace("__DOTCHAT_THEME_LABEL__", _THEME_LABELS[theme_key])
    )
