"""Read-only preview of the target branch or the current locally validated delivery."""

from html import escape
from html.parser import HTMLParser
import posixpath
import re
from urllib.parse import unquote, urlsplit

from .gitops import git, list_tracked_files, source


_SHA = re.compile(r"[a-f0-9]{40}|[a-f0-9]{64}")
_HTML_SUFFIXES = (".html", ".htm")
_CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "img-src data:; font-src data:; connect-src 'none'; object-src 'none'; "
        "frame-src 'none'; form-action 'none'; base-uri 'none'")
_BLOCK = {"base", "meta", "link", "iframe", "frame", "frameset", "portal", "object", "embed"}


def snapshot(room, target):
    task = ((room.d.get("paperclip") or {}).get("active_task") or {}) if room.engine() == "paperclip" else {}
    delivery = next(iter(reversed(task.get("deliveries") or ())), {})
    sha = delivery.get("sha") or ""
    if (_SHA.fullmatch(sha) and sha == task.get("head_sha") and (delivery.get("tests") or {}).get("ok")
            and task.get("state") not in ("cancelled", "closed", "idle")):
        return {"sha": sha, "origin": "delivery", "preferred": delivery.get("path") or task.get("path")}
    sha = git(room.root, "rev-parse", "--verify", "refs/heads/" + target)
    return {"sha": sha, "origin": "target", "preferred": None}


def _entry(files, preferred):
    pages = [f["path"] for f in files if f["path"].casefold().endswith(_HTML_SUFFIXES)]
    if preferred in pages:
        return preferred
    defaults = ("prototype.html", "index.html", "index.htm")
    return next((p for p in defaults if p in pages), pages[0] if pages else None)


class _Bundle(HTMLParser):
    """Inline bounded local CSS/classic JS without giving the iframe a base URL."""

    def __init__(self, read, path):
        super().__init__(convert_charrefs=False)
        self.read, self.path = read, path
        self.parts = []
        self.deferred = []
        self.assets = {}
        self.asset_budget = 256_000
        self.omitting_script = False

    def _asset(self, url, suffix):
        try:
            ref = urlsplit(url or "")
            relative = unquote(ref.path)
        except ValueError:
            return None
        if ref.scheme or ref.netloc or not relative or relative.startswith(("/", "\\")):
            return None
        path = posixpath.normpath(posixpath.join(posixpath.dirname(self.path), relative))
        if not path.casefold().endswith(suffix) or path in (".", "..") or path.startswith("../"):
            return None
        if path not in self.assets and len(self.assets) < 8 and self.asset_budget > 0:
            try:
                text = self.read(path)
                self.assets[path] = (text, len(text.encode("utf-8")))
            except (ValueError, OSError):
                self.assets[path] = None
        asset = self.assets.get(path)
        if asset is None or asset[1] > self.asset_budget:
            return None
        text, size = asset
        self.asset_budget -= size
        return text

    def handle_starttag(self, tag, attrs):
        if self.omitting_script:
            return
        values = dict(attrs)
        if tag == "link" and "stylesheet" in (values.get("rel") or "").casefold().split():
            css = self._asset(values.get("href"), ".css")
            if css is not None:
                css = re.sub(r"(?i)</style", lambda _: r"<\2f style", css)
                media = values.get("media")
                media = f' media="{escape(media, quote=True)}"' if media else ""
                self.parts.append(f"<style{media}>{css}</style>")
            return
        if tag in _BLOCK:
            return
        if tag == "script" and "src" in values:
            self.omitting_script = True
            if (values.get("type") or "").strip().casefold() not in ("", "text/javascript", "application/javascript"):
                return
            js = self._asset(values.get("src"), (".js", ".mjs"))
            if js is not None:
                js = re.sub(r"(?i)</script", lambda m: "<\\/" + m[0][2:], js)
                scripts = self.deferred if "defer" in values else self.parts
                scripts.append(f"<script>{js}</script>")
            return
        allowed = []
        for key, value in attrs:
            if not re.fullmatch(r"[a-z][a-z0-9:_.-]*", key) or key in {
                    "srcdoc", "srcset", "action", "formaction", "ping", "target", "download", "poster", "background", "attributionsrc"}:
                continue
            if key in ("href", "xlink:href") and not (value or "").startswith("#"):
                continue
            if key == "src" and not (tag == "img" and (value or "").startswith("data:image/")):
                continue
            allowed.append(key if value is None else f'{key}="{escape(value, quote=True)}"')
        self.parts.append("<" + " ".join([tag, *allowed]) + ">")

    def handle_startendtag(self, tag, attrs):
        before = len(self.parts)
        self.handle_starttag(tag, attrs)
        if tag == "script":
            self.handle_endtag(tag)
        elif tag not in _BLOCK and len(self.parts) > before:
            self.parts[-1] = self.parts[-1][:-1] + "/>"

    def handle_endtag(self, tag):
        if self.omitting_script:
            if tag == "script":
                self.omitting_script = False
            return
        if tag not in _BLOCK:
            self.parts.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.omitting_script:
            self.parts.append(data)

    def handle_entityref(self, name):
        self.handle_data(f"&{name};")

    def handle_charref(self, name):
        self.handle_data(f"&#{name};")


def _authorized_pinned_sha(room, target, pin_sha):
    """Verify pin_sha belongs to this room's target ancestry, active delivery, history, or active A/B duel."""
    if not _SHA.fullmatch(pin_sha or ""):
        raise ValueError("SHA de versión no válido para vista previa.")
    pc = (room.d.get("paperclip") or {}) if room.engine() == "paperclip" else {}
    known = set()
    active = pc.get("active_task") or {}
    if active.get("head_sha"):
        known.add(active["head_sha"])
    for d in (active.get("deliveries") or ()):
        if isinstance(d, dict) and d.get("sha"):
            known.add(d["sha"])
    for h in (pc.get("history") or ()):
        if isinstance(h, dict):
            for k in ("integrated_sha", "approved_sha", "head_sha"):
                if h.get(k):
                    known.add(h[k])
    for duel_item in [pc.get("active_duel"), *(pc.get("duel_history") or ())]:
        if isinstance(duel_item, dict):
            if duel_item.get("base_sha"):
                known.add(duel_item["base_sha"])
            if duel_item.get("integrated_sha"):
                known.add(duel_item["integrated_sha"])
            for c in (duel_item.get("contenders") or ()):
                if isinstance(c, dict) and c.get("sha"):
                    known.add(c["sha"])
    if pin_sha in known:
        git(room.root, "cat-file", "-e", pin_sha + "^{commit}")
        return pin_sha
    # Also permit any ancestor commit of the target branch
    target_sha = git(room.root, "rev-parse", "--verify", "refs/heads/" + target)
    if pin_sha == target_sha:
        return pin_sha
    git(room.root, "merge-base", "--is-ancestor", pin_sha, target_sha)
    return pin_sha


def preview_data(room, target, *, revision="", origin="", path="", pin_sha=""):
    if pin_sha:
        sha = _authorized_pinned_sha(room, target, pin_sha.strip())
        current = {"sha": sha, "origin": "pinned", "preferred": None}
        matches = True
    else:
        current = snapshot(room, target)
        sha = current["sha"]
        matches = revision == sha and origin == current["origin"]
    if not path:
        if not pin_sha and matches:
            return {**current, "unchanged": True}
        files = list_tracked_files(room.root, sha, limit=250)
        preferred = current["preferred"]
        if preferred and preferred.casefold().endswith(_HTML_SUFFIXES) and not any(f["path"] == preferred for f in files):
            try:
                content = source(room.root, sha, preferred)
                files.insert(0, {"path": preferred, "size": len(content.encode("utf-8"))})
            except (ValueError, OSError):
                pass
        return {**current, "files": files, "entry": _entry(files, preferred)}
    if not matches:
        return {**current, "refresh": True}
    read = lambda name: source(room.root, sha, name)
    content = read(path)
    if not path.casefold().endswith(_HTML_SUFFIXES):
        return {**current, "path": path, "text": content}
    bundle = _Bundle(read, path)
    bundle.feed(content)
    bundle.close()
    # The outer iframe omits allow-same-origin, forms, popups and top navigation.
    # This policy precedes all repository markup and blocks network subresources.
    html = (f'<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="{_CSP}">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">' + "".join(bundle.parts + bundle.deferred))
    return {**current, "path": path, "html": html}
