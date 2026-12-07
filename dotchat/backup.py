"""Safe backup and restore of Dot Chat history, settings and channel metadata."""
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time
from zipfile import ZipFile, ZIP_DEFLATED

from .gitops import git
from .store import check


def _repo_version(app_root):
    try:
        return git(app_root, "rev-parse", "HEAD")
    except Exception:
        return "unknown"


def create_backup(home_dir, dest_zip=None, *, output_dir=None, app_root=None):
    """Create a consistent backup archive using SQLite online backup (safe even if active)."""
    if hasattr(home_dir, "home"):
        home_dir = home_dir.home
    home = Path(home_dir).expanduser().resolve()
    db_src = home / "chat.sqlite"
    check(db_src.is_file(), "No existe chat.sqlite en " + str(home))
    if dest_zip is None:
        out_base = Path(output_dir).expanduser().resolve() if output_dir else (home / "backups")
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dest = out_base / f"dotchat-backup-{stamp}.zip"
    else:
        dest = Path(dest_zip).expanduser().resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    app_dir = Path(app_root).resolve() if app_root else Path(__file__).resolve().parents[1]

    with tempfile.TemporaryDirectory(prefix="dotchat-bak-") as tmp:
        snap_db = Path(tmp) / "chat.sqlite"
        src_conn = sqlite3.connect(str(db_src), timeout=5)
        dst_conn = sqlite3.connect(str(snap_db))
        try:
            src_conn.backup(dst_conn)
            counts = {
                "rooms": dst_conn.execute("select count(*) from rooms").fetchone()[0],
                "events": dst_conn.execute("select count(*) from events").fetchone()[0],
                "roster": dst_conn.execute("select count(*) from roster").fetchone()[0],
                "settings": dst_conn.execute("select count(*) from settings").fetchone()[0],
            }
        finally:
            dst_conn.close()
            src_conn.close()

        manifest = {
            "kind": "dotchat-backup",
            "schema": 1,
            "created_at": int(time.time()),
            "app_commit": _repo_version(app_dir),
            "source_home": str(home),
            "counts": counts,
        }
        tmp_zip = dest.with_suffix(dest.suffix + ".tmp")
        with ZipFile(tmp_zip, "w", compression=ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
            zf.write(snap_db, "chat.sqlite")
        tmp_zip.replace(dest)
    return dict(ok=True, path=str(dest), archive=str(dest), **manifest)


def verify_backup(backup_zip):
    """Verify backup archive manifest and SQLite integrity in a temporary directory."""
    archive = Path(backup_zip).expanduser().resolve()
    check(archive.is_file(), "Archivo de respaldo no encontrado")
    with tempfile.TemporaryDirectory(prefix="dotchat-ver-") as tmp:
        res = restore_backup(archive, Path(tmp) / "check", overwrite=True)
    return dict(ok=True, archive=str(archive), manifest=res["manifest"], counts=res["counts"], integrity=res["integrity"])


def restore_backup(backup_zip, target_home, *, overwrite=False):
    """Restore a backup archive into a clean or explicitly overwritten directory and verify integrity."""
    archive = Path(backup_zip).expanduser().resolve()
    check(archive.is_file(), "Archivo de respaldo no encontrado")
    target = Path(target_home).expanduser().resolve()
    if (target / "chat.sqlite").exists():
        check(overwrite, "El directorio de destino ya contiene chat.sqlite. Usa overwrite=True para sustituirlo.")
    target.mkdir(parents=True, mode=0o700, exist_ok=True)

    with ZipFile(archive, "r") as zf:
        names = set(zf.namelist())
        check({"manifest.json", "chat.sqlite"} <= names, "Respaldo incompleto o inválido")
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        check(manifest.get("kind") == "dotchat-backup" and manifest.get("schema") == 1,
              "Formato de respaldo incompatible")
        tmp_db = target / "chat.sqlite.restore"
        tmp_db.write_bytes(zf.read("chat.sqlite"))

    conn = sqlite3.connect(str(tmp_db))
    try:
        integrity = conn.execute("pragma integrity_check").fetchone()[0]
        check(integrity == "ok", "La base de datos restaurada no superó la comprobación de integridad")
        counts = {
            "rooms": conn.execute("select count(*) from rooms").fetchone()[0],
            "events": conn.execute("select count(*) from events").fetchone()[0],
            "roster": conn.execute("select count(*) from roster").fetchone()[0],
            "settings": conn.execute("select count(*) from settings").fetchone()[0],
        }
    finally:
        conn.close()

    shutil.move(str(tmp_db), str(target / "chat.sqlite"))
    return dict(ok=True, restored_to=str(target), manifest=manifest, counts=counts, integrity="ok")
