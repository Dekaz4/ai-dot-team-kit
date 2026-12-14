"""Read a bounded, single-file diff and its recorded checks without running project code."""
from dotkit.inspection import _SENSITIVE

from . import github, preview
from .gitops import MAX_SOURCE_BYTES, git, list_tracked_files, source, valid_relpath
from .store import check


_MAX_FILES = 250
_DIFF_OPTIONS = ("--root", "--no-commit-id", "--no-renames", "--no-ext-diff", "--no-textconv", "-r")


def _permitted(path):
    if not valid_relpath(path) or _SENSITIVE.search(path):
        return False
    try:
        github._check_content(path.encode())
    except ValueError:
        return False
    return True


def _label(text, limit=180):
    if not isinstance(text, str):
        return ""
    try:
        github._check_content(text.encode())
    except ValueError:
        return ""
    return " ".join(text.split())[:limit]


def _test_rows(report, sha):
    if not isinstance(report, dict) or report.get("sha", sha) != sha:
        return []
    summary = _label(report.get("summary"))
    if not report.get("tested") or report.get("pending"):
        return [{"name": summary, "status": "unknown"}] if summary else []
    if report.get("ok") and report.get("checks"):
        rows = []
        for item in report["checks"][:32]:
            label = _label(item)
            if label:
                status = "unknown" if label.startswith("node-skip:") else "passed"
                rows.append({"name": label, "status": status})
        if rows:
            return rows
    status = {True: "passed", False: "failed"}.get(report.get("ok"), "unknown")
    row = {"name": summary or "Pruebas de la entrega", "status": status}
    duration = report.get("duration_ms")
    if type(duration) is int and duration >= 0:
        row["duration_ms"] = duration
    return [row]


def _evidence(room, sha):
    pc = room.d.get("paperclip") or {}
    for task in (pc.get("active_task") or {}, *reversed(pc.get("history") or [])):
        for delivery in reversed(task.get("deliveries") or []):
            if delivery.get("sha") == sha:
                reviewer = next((_label(a.get("reviewer_name")) for a in reversed(task.get("approvals") or [])
                                 if a.get("sha") == sha and a.get("decision") == "approve"), "")
                return _test_rows(delivery.get("tests"), sha), reviewer
    for duel in (pc.get("active_duel") or {}, *reversed(pc.get("duel_history") or [])):
        for entry in duel.get("contenders") or []:
            if entry.get("sha") == sha and entry.get("smoke_summary"):
                return _test_rows({"tested": True, "ok": entry.get("smoke_ok"),
                                   "summary": entry["smoke_summary"]}, sha), ""
    project = room.d.get("studio_project") or {}
    if project.get("sha") == sha and project.get("tests"):
        # Starter checks for Python and web templates record status rather than "tested".
        report = {"tested": project.get("status") == "verified", **project["tests"]}
        return _test_rows(report, sha), ""
    return [], ""


def _changed_paths(repo, revisions, priority):
    """Check paths, regular-file modes and sizes on BOTH sides before asking Git for a patch."""
    data = git(repo, "diff-tree", *_DIFF_OPTIONS, "--raw", "--no-abbrev", "-z", *revisions, "--", raw=True)
    entries = iter(data.split(b"\0"))
    candidates = {}
    objects = set()
    for meta, name in zip(entries, entries):
        path = name.decode("utf8", "replace")
        if len(candidates) >= _MAX_FILES and path not in priority:
            continue
        before, after, old, new, status = meta[1:].split()
        if (not _permitted(path) or status not in (b"A", b"D", b"M")
                or not {before, after} <= {b"100644", b"100755", b"000000"}):
            continue
        ids = [oid for oid in (old, new) if oid.strip(b"0")]
        candidates[path] = (status, ids)
        objects.update(ids)
    if not objects:
        return {}
    info = git(repo, "cat-file", "--batch-check", data=b"\n".join(objects) + b"\n", raw=True)
    small = set()
    for line in info.splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[1] == b"blob" and int(fields[2]) <= MAX_SOURCE_BYTES:
            small.add(fields[0])
    return {path: status for path, (status, ids) in candidates.items() if small.issuperset(ids)}


def _read_file(repo, revisions, path, status):
    content = "" if status == b"D" else source(repo, revisions[-1], path)
    check("\0" not in content, "Archivo binario.")
    github._check_content(content.encode())
    patch = b""
    if status:
        patch = git(repo, "diff-tree", *_DIFF_OPTIONS, "-p", "--no-color", *revisions, "--", path, raw=True)
        github._check_content(patch)
    return {"path": path, "content": content, "diff": patch[:MAX_SOURCE_BYTES].decode("utf8", "ignore"),
            "truncated": len(patch) > MAX_SOURCE_BYTES}


def change_data(room, target, *, path="", pin_sha=""):
    if path:
        check(_permitted(path), "Elige un archivo de código admitido por el proyecto.")
    if pin_sha:
        sha = preview._authorized_pinned_sha(room, target, pin_sha)
        origin, preferred = "pinned", None
    else:
        snapshot = preview.snapshot(room, target)
        sha, origin, preferred = snapshot["sha"], snapshot["origin"], snapshot["preferred"]
    repo = room.root
    meta = git(repo, "log", "-1", "--no-show-signature", "--format=%P%x00%s", sha, "--", raw=True)
    parents, _, title = meta.partition(b"\0")
    base = parents.decode().partition(" ")[0]
    revisions = (base, sha) if base else (sha,)
    changed = _changed_paths(repo, revisions, {path, preferred})
    tests, reviewer = _evidence(room, sha)
    paths = dict.fromkeys(changed)
    paths.update((f["path"], None) for f in list_tracked_files(repo, sha, limit=_MAX_FILES)
                 if _permitted(f["path"]))
    ordered = sorted(paths, key=lambda p: (p not in changed, p != preferred, p.endswith((".md", ".rst", ".txt"))))
    ordered = ordered[:_MAX_FILES]
    result = dict(sha=sha, base=base, origin=origin, title=_label(title.decode("utf8", "replace")),
                  reviewer=reviewer, tests=tests, path="", content="", diff="", detail="", truncated=False)
    if not ordered and not path:
        return {**result, "files": [], "detail": "Esta versión no contiene archivos de texto visibles."}
    # Never substitute a different file for one explicitly requested by the user.
    for focus in [path] if path else ordered[:4]:
        try:
            result.update(_read_file(repo, revisions, focus, changed.get(focus)))
        except ValueError:
            continue
        if focus not in ordered:
            ordered = [focus, *ordered[:_MAX_FILES - 1]]
        break
    else:
        result["path"] = path if path in ordered else ""
        result["detail"] = "El archivo o su cambio supera los límites de lectura o contiene datos protegidos."
    result["files"] = [{"path": name, "changed": name in changed} for name in ordered]
    return result
