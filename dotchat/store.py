"""Private single-user session. One foreground process per store, durable events and DPAPI API vault."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import time
from uuid import uuid4

from dotkit.cli import dispatch
from dotkit.engine import check_delivery_tree
from dotkit.selection import CATALOG
from dotkit.store import Store
from .gitops import canonical, git, source, candidate, publish, check_code, MAX_SOURCE_BYTES
from .providers import (
    PROVIDER_CATALOG,
    VALID_PROVIDERS,
    connection,
    detect_ollama_models,
    validate_custom_url,
    validate_service_url,
)

VALID_ENGINES = ("dotkit", "paperclip")


def default_paperclip_state():
    return {
        "base_url": "http://127.0.0.1:3100",
        "hermes_url": "http://127.0.0.1:8642",
        "company_id": "",
        "project_id": "",
        "session_key_strategy": "run",
        "kanban_disabled": True,
        "agent_map": {},
        "team_synced": False,
        "pending_approvals": [],
        "active_task": None,
        "pending_requests": [],
        "history": [],
        "ledger": {},
        "seen_events": [],
        "revoked_runs": [],
        "accounted_runs": {},
        "partial_cost_coverage": False,
        "pairing": None,
        "last_health": None,
    }
from .private import pack, unpack, protect_text, unprotect_text

AVATAR_PALETTE = [
    ("✨", "#8b5cf6"),
    ("👩‍💻", "#ec4899"),
    ("🔍", "#0ea5e9"),
    ("🛡️", "#10b981"),
    ("🎨", "#f59e0b"),
    ("⚡", "#6366f1"),
    ("🧠", "#14b8a6"),
]

AGENT_TEMPLATES = [
    {
        "key": "sofia_ux",
        "name": "Sofia",
        "avatar": "✨",
        "color": "#ec4899",
        "profile": "frontend",
        "provider": "free",
        "model": "auto",
        "instructions": "Diseñadora UX/UI e ingeniera frontend. Cuida los detalles visuales, la fluidez de uso y propón interfaces modernas y limpias.",
    },
    {
        "key": "iria_backend",
        "name": "Iria",
        "avatar": "👩‍💻",
        "color": "#8b5cf6",
        "profile": "backend",
        "provider": "free",
        "model": "auto",
        "instructions": "Especialista en backend, lógica de negocio y persistencia. Propón cambios mínimos, limpios, seguros y fáciles de probar.",
    },
    {
        "key": "brais_qa",
        "name": "Brais",
        "avatar": "🔍",
        "color": "#0ea5e9",
        "profile": "review",
        "provider": "free",
        "model": "auto",
        "instructions": "Revisor independiente y QA. Busca casos límite, regresiones y comprueba que cada cambio cumpla todos los criterios.",
    },
    {
        "key": "mateo_arch",
        "name": "Mateo",
        "avatar": "🛡️",
        "color": "#10b981",
        "profile": "security",
        "provider": "free",
        "model": "auto",
        "instructions": "Arquitecto de software y seguridad. Vela por el aislamiento de secretos, rendimiento, contratos claros y resiliencia.",
    },
    {
        "key": "noa_product",
        "name": "Noa",
        "avatar": "🎨",
        "color": "#f59e0b",
        "profile": "product",
        "provider": "free",
        "model": "auto",
        "instructions": "Product Manager técnica. Aterriza ideas en requisitos claros, criterios verificables y prioridades de alto impacto.",
    },
]

DEFAULT_PREFS = {
    "default_provider": "openai",
    "nvidia_transport": "direct",
    "free_primary": "openrouter",
    "free_model": "openrouter/free",
    "theme": "pastel",
    "last_room_id": "",
    "auto_handoff": True,
    "auto_work": True,
    "studio_nvidia_default": False,
    "delegated": None,  # Unset until a local operator chooses a policy.
    "max_hops": 3,
    "autonomous_cycles": -1,
}

APPEARANCE_LIMITS = {
    "scale": (75, 125), "chat": (12, 22), "code": (11, 21),
    "avatar": (24, 60), "split": (20, 80), "tests": (10, 75),
}


def _read_api_key(db, provider, alias):
    if provider in ("free", "bridge", "ollama"):
        return "", "", ""
    row = db.execute("select value from settings where key=?", (f"cred:{provider}:{alias}",)).fetchone()
    custom_url = ""
    if row:
        try:
            data = json.loads(row[0])
            custom_url = data.get("custom_url", "")
            dec = unprotect_text(data.get("secret", ""))
            if dec:
                return dec, custom_url, "vault"
        except Exception:
            pass
    env_val = os.getenv(connection(provider, alias), "").strip()
    return env_val, custom_url, "env" if env_val else ""


def options_for_service_start(data_dir):
    """Resolve the same local gateway profile without opening or recovering a desktop session."""
    path = (Path(data_dir).expanduser() / "chat.sqlite").resolve()
    if not path.is_file():
        return {}
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            db.execute("BEGIN")
            row = db.execute("select value from settings where key='prefs'").fetchone()
            prefs = json.loads(row[0]) if row else {}
            # Read only connection selectors. Never unpack pending turns or their credentials.
            modes = set()
            for url, mode, project, approved in db.execute("""
                    SELECT json_extract(data, '$.paperclip.hermes_url'), json_extract(data, '$.paperclip.llm_provider'),
                           json_extract(data, '$.studio_project'), json_extract(data, '$.external_provider_consents.nvidia_build.approved')
                      FROM rooms WHERE json_extract(data, '$.engine') = 'paperclip'
                       AND json_extract(data, '$.opencode.enabled') = 1
                       AND json_extract(data, '$.opencode.use_hermes') = 1"""):
                if (url or "http://127.0.0.1:8642").rstrip("/") in ("http://127.0.0.1:8642", "http://localhost:8642"):
                    selected = mode or prefs.get("default_provider", "openai")
                    if project and selected != "openai" and not approved:
                        continue
                    modes.add("openai" if selected == "openai" else "nvidia")
            if modes:
                from . import opencode_settings
                from types import SimpleNamespace
                if len(modes) > 1:
                    return {"hermes_url": ""}  # The desktop reports the conflicting profiles.
                provider = modes.pop()
                key, _, _ = _read_api_key(db, provider, "DEFAULT")
                if provider == "nvidia" and not key:
                    key = opencode_settings.nvidia_key(SimpleNamespace(db=db))
                return {"studio_profile": path.parent / "services" / "studio-hermes",
                        "hermes_api_key": _read_api_key(db, "hermes", "DEFAULT")[0],
                        provider + "_api_key": key}
            if (isinstance(prefs, dict) and prefs.get("default_provider") == "nvidia"
                    and prefs.get("nvidia_transport") == "hermes"):
                key, _, _ = _read_api_key(db, "nvidia", "DEFAULT")
                return {"nvidia_api_key": key} if key else {}
    except (sqlite3.Error, ValueError, AttributeError):
        pass
    return {}


def nvidia_key_for_service_start(data_dir):
    return options_for_service_start(data_dir).get("nvidia_api_key")


def uid():
    return uuid4().hex


def check(ok, error):
    if not ok:
        raise ValueError(error)


def safe(value, max_len=24000):
    check(isinstance(value, str) and value.strip() and len(value) <= max_len, "Texto vacío o demasiado largo")
    check(
        not re.search(r"(?i)(?:(?<![a-z0-9])(?:sk|nvapi)-[a-z0-9_-]{12,}|-----BEGIN .*PRIVATE KEY|Bearer\s+\S{12,})", value),
        "Posible credencial. Omite los secretos.",
    )
    for name, val in os.environ.items():
        if name.endswith("_API_KEY") and len(val) >= 8:
            check(val not in value, "Se ha detectado una credencial")
    return value


def _mask_key(raw):
    if not raw:
        return ""
    if len(raw) <= 8:
        return "••••••••"
    return raw[:4] + "••••" + raw[-4:]


class StoreDB:
    def __init__(self, home):
        self.home = Path(home).expanduser().resolve()
        self.home.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.lock = (self.home / "session.lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self.lock.seek(0)
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lock.close()
            raise ValueError("Ya hay una sesión abierta en este directorio") from None
        self.db = sqlite3.connect(self.home / "chat.sqlite", check_same_thread=False)
        self.db.execute("PRAGMA busy_timeout=5000")
        try:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.OperationalError:
            pass
        schema_ver = self.db.execute("pragma user_version").fetchone()[0]
        check(schema_ver in (0, 1, 2), "Versión de datos incompatible")
        # Snapshot an existing installation once, before changing memory identities.
        has_rooms = self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rooms'").fetchone()
        has_settings = self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone()
        migrated = has_settings and self.db.execute("SELECT 1 FROM settings WHERE key='studio_migration_v1'").fetchone()
        if not migrated and has_rooms and self.db.execute("SELECT 1 FROM rooms LIMIT 1").fetchone():
            from . import backup
            try:
                target = self.home / "backups" / ("pre-studio-" + uuid4().hex + ".zip")
                backup.create_backup(self.home, target)
                backup.verify_backup(target)
            except Exception:
                self.db.close()
                self.lock.close()
                raise
        self.db.executescript(
            """
        CREATE TABLE IF NOT EXISTS rooms(id TEXT PRIMARY KEY, repo TEXT, data TEXT);
        CREATE INDEX IF NOT EXISTS rooms_by_repo ON rooms(repo);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, room TEXT, body TEXT, key TEXT UNIQUE);
        CREATE INDEX IF NOT EXISTS by_room ON events(room,id);
        CREATE TABLE IF NOT EXISTS roster(id TEXT PRIMARY KEY, data TEXT);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS memories(
            room TEXT NOT NULL,
            agent TEXT NOT NULL,
            scope TEXT NOT NULL,
            data TEXT NOT NULL,
            updated INTEGER NOT NULL,
            PRIMARY KEY(room, agent, scope)
        );
        """
        )
        # Non-destructive migration from v1 (repo TEXT UNIQUE) -> v2 (multiple rooms per repo)
        if schema_ver == 1:
            ddl = self.db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='rooms'").fetchone()
            if ddl and "UNIQUE" in (ddl[0] or "").upper():
                with self.db:
                    self.db.executescript(
                        """
                        CREATE TABLE rooms_v2(id TEXT PRIMARY KEY, repo TEXT, data TEXT);
                        INSERT INTO rooms_v2(id, repo, data) SELECT id, repo, data FROM rooms;
                        DROP TABLE rooms;
                        ALTER TABLE rooms_v2 RENAME TO rooms;
                        CREATE INDEX IF NOT EXISTS rooms_by_repo ON rooms(repo);
                        """
                    )
        with self.db:
            self.db.execute("PRAGMA user_version=2")
        self.rooms = {k: Room(self, unpack(d)) for k, d in self.db.execute("select id,data from rooms")}
        self.members = {}
        for idx, (k, d) in enumerate(self.db.execute("select id,data from roster")):
            m = json.loads(d)
            av, col = AVATAR_PALETTE[idx % len(AVATAR_PALETTE)]
            m.setdefault("avatar", av)
            m.setdefault("color", col)
            m.setdefault("custom_url", "")
            self.members[k] = m
        from . import memory
        memory.migrate_agent_keys(self)
        if not migrated:
            with self.db:
                self.db.execute("INSERT OR IGNORE INTO settings VALUES ('studio_migration_v1','1')")
        for room in self.rooms.values():
            # Earlier sessions could queue a correction message immediately after
            # the second rejection. Recover the actual pause, never resend work.
            work = room.d.get("work") or {}
            if (room.d["blocked"] and work.get("feedback") and not room.d["pending"]
                    and not room.d["job"] and not work.get("review_stop")):
                try:
                    if room.status().get("paused"):
                        room.rejection_guard()
                except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
                    pass  # An offline repository must not prevent opening other rooms.
            if room.d["job"] and room.d["job"]["state"] == "calling":
                job = room.d["job"]
                if job["provider"] == "bridge" and (self.home / (job["run"] + ".response")).is_file():
                    continue
                room.d["blocked"] = True
                room.d["job"]["state"] = "unknown"
                room.event("Sistema", "Llamada interrumpida. Comprueba su terminación antes de recuperar.")
            pc = room.d.get("paperclip")
            if isinstance(pc, dict):
                interrupted = [p for p in (pc.get("specialist_profiles") or {}).values() if p.get("status") == "running"]
                for profile in interrupted:
                    profile.update(status="error", detail="Dot Chat se cerró durante la consulta. Comprueba Hermes antes de repetirla.")
                if pc.pop("specialist_run", None) or interrupted:
                    room.save()
            if isinstance(pc, dict) and pc.get("chat_run"):
                cr = pc["chat_run"]
                if isinstance(cr, dict) and cr.get("dispatch_id") and cr.get("state") == "running":
                    cr["state"] = "pending_recovery"
                    cr["remote_run_id"] = cr.get("remote_run_id") or cr["dispatch_id"]
                    room.save()
                keep_recovery = (
                    isinstance(cr, dict)
                    and cr.get("state") == "pending_recovery"
                    and cr.get("remote_run_id")
                )
                if not keep_recovery:
                    pc["chat_run"] = None
                    room.save()

    # --- Settings & Encrypted API Vault ---

    def get_prefs(self):
        row = self.db.execute("select value from settings where key='prefs'").fetchone()
        saved = json.loads(row[0]) if row else {}
        saved.pop("monthly_budget_usd", None)
        return {**DEFAULT_PREFS, **saved}

    def set_prefs(self, **updates):
        prefs = self.get_prefs()
        if "studio_nvidia_default" in updates:
            check(type(updates["studio_nvidia_default"]) is bool, "El permiso predeterminado debe ser explícito.")
            prefs["studio_nvidia_default"] = updates["studio_nvidia_default"]
        if any(k in updates and updates[k] != prefs.get(k) for k in ("free_primary", "free_model")):
            check(not any(self.members[mid]["provider"] == "free" for mid in self.assigned_members()),
                  "Cambia la conexión gratuita cuando termine la tarea que la usa.")
        if "default_provider" in updates and updates["default_provider"] in ("auto", "openai", "openrouter", "nvidia", "free", "gemini", "groq", "deepseek", "anthropic", "ollama"):
            prefs["default_provider"] = updates["default_provider"]
        if "nvidia_transport" in updates:
            check(updates["nvidia_transport"] in ("direct", "hermes"), "Elige la API directa de NVIDIA o Hermes.")
            prefs["nvidia_transport"] = updates["nvidia_transport"]
        if "free_primary" in updates and updates["free_primary"] in ("openrouter", "gemini", "groq", "ollama"):
            prefs["free_primary"] = updates["free_primary"]
        if "free_model" in updates and isinstance(updates["free_model"], str):
            prefs["free_model"] = updates["free_model"].strip()[:160] or "openrouter/free"
        if "theme" in updates and updates["theme"] in ("pastel", "telegram", "dark"):
            prefs["theme"] = updates["theme"]
            prefs["workspace_theme_selected"] = True
        if "appearance" in updates:
            appearance = updates["appearance"]
            check(isinstance(appearance, dict) and appearance.keys() <= APPEARANCE_LIMITS.keys(),
                  "Los ajustes de apariencia no son válidos.")
            for name, value in appearance.items():
                lower, upper = APPEARANCE_LIMITS[name]
                check(type(value) is int and lower <= value <= upper, "El tamaño elegido está fuera de rango.")
            prefs["appearance"] = {**prefs.get("appearance", {}), **appearance}
        if "last_room_id" in updates and isinstance(updates["last_room_id"], str):
            prefs["last_room_id"] = updates["last_room_id"].strip()[:120]
        if "auto_work" in updates:
            prefs["auto_work"] = updates["auto_work"] is True
        if "delegated" in updates:
            prefs["delegated"] = updates["delegated"] is True
        if "auto_handoff" in updates:
            prefs["auto_handoff"] = bool(updates["auto_handoff"])
        if "max_hops" in updates:
            hops = int(updates["max_hops"])
            check(0 <= hops <= 8, "El límite de relevos entre agentes debe estar entre 0 y 8")
            prefs["max_hops"] = hops
        if "autonomous_cycles" in updates:
            cycles = int(updates["autonomous_cycles"])
            check(cycles == -1 or 0 <= cycles <= 10, "Los ciclos autónomos deben ser -1 (continuo) o estar entre 0 y 10")
            prefs["autonomous_cycles"] = cycles
        with self.db:
            self.db.execute(
                "insert into settings values('prefs',?) on conflict(key) do update set value=excluded.value",
                (json.dumps(prefs),),
            )
        return prefs

    def preferred_agent_provider(self):
        """Use paid providers when selected in preferences."""
        prefs = self.get_prefs()
        dp = prefs.get("default_provider", "openai")
        if dp != "auto":
            return dp
        return "free"

    def github_push_grant(self, common):
        row = self.db.execute("select value from settings where key=?", ("github-team-push:" + common,)).fetchone()
        return json.loads(row[0]) if row else None

    def set_github_push_grant(self, common, *, repo=None, login=None, grant_id=None, merge=False):
        key = "github-team-push:" + common
        grant = {"repo": repo, "login": login, "id": grant_id or uid(), "merge": merge is True} if repo and login else None
        with self.db:
            if grant:
                self.db.execute("insert or replace into settings values(?,?)", (key, json.dumps(grant)))
            else:
                self.db.execute("delete from settings where key=?", (key,))
        return grant

    def assigned_members(self):
        frozen = set()
        for room in self.rooms.values():
            w = room.d.get("work") or {}
            frozen.update(w.get("bindings", {}).values())
            frozen.update(item["mid"] for item in room.d.get("specialists", [])
                          if w and item.get("task") == w["id"] and item.get("state") in ("queued", "calling"))
        return frozen

    def apply_provider_to_all(self, provider="openai", model="auto", alias="DEFAULT"):
        connection(provider, alias)
        check(not self.assigned_members(), "Hay agentes con una tarea activa. Cambia sus conexiones entre tareas.")
        updated = 0
        with self.db:
            for mid, cur in list(self.members.items()):
                cur = dict(cur, provider=provider, model=model, alias=alias, version=cur.get("version", 1) + 1)
                self.db.execute("update roster set data=? where id=?", (json.dumps(cur), mid))
                self.members[mid] = cur
                updated += 1
        return updated

    def _month_key(self):
        return "spend:" + time.strftime("%Y-%m")

    def record_spend(self, cost_usd=0.0, tokens=0, cached_tokens=0, model="", *, room=None):
        return self.record_run_spend("", cost_usd, tokens, cached_tokens, model, room=room)

    def _add_monthly_spend(self, conn, cost_usd, tokens, cached_tokens, model):
        skey = self._month_key()
        row = conn.execute("select value from settings where key=?", (skey,)).fetchone()
        cur = json.loads(row[0]) if row else {"usd": 0.0, "calls": 0, "tokens": 0, "cached_tokens": 0, "by_model": {}}
        cur["usd"] = round(float(cur.get("usd", 0.0)) + float(cost_usd or 0.0), 6)
        cur["calls"] = int(cur.get("calls", 0)) + 1
        cur["tokens"] = int(cur.get("tokens", 0)) + int(tokens or 0)
        cur["cached_tokens"] = int(cur.get("cached_tokens", 0)) + int(cached_tokens or 0)
        if model:
            bm = cur.setdefault("by_model", {})
            entry = bm.get(model) or {"calls": 0, "usd": 0.0}
            entry["calls"] += 1
            entry["usd"] = round(entry["usd"] + float(cost_usd or 0.0), 6)
            bm[model] = entry
        conn.execute("insert into settings values(?,?) on conflict(key) do update set value=excluded.value",
                     (skey, json.dumps(cur)))
        return cur

    def record_run_spend(self, run_id, cost_usd=0.0, tokens=0, cached_tokens=0, model="", *, partial=False, room=None):
        """Record spend at most once per run_id (idempotent across retries, reconnects and reloads)."""
        run_id = str(run_id or "").strip()
        entry = {
            "usd": round(float(cost_usd or 0.0), 6),
            "tokens": int(tokens or 0),
            "cached_tokens": int(cached_tokens or 0),
            "model": model or "",
            "partial": bool(partial),
            "at": int(time.time()),
        }
        # A separate transaction prevents simultaneous room workers from overwriting totals
        # or committing a different worker's half-written monthly entry on the shared connection.
        with closing(sqlite3.connect(self.home / "chat.sqlite", timeout=10)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if run_id:
                row = conn.execute("select value from settings where key='accounted_runs'").fetchone()
                ledger = json.loads(row[0]) if row else {}
                if run_id in ledger:
                    return ledger[run_id]
                ledger[run_id] = entry
                if len(ledger) > 4000:
                    for old_key in list(ledger)[:-4000]:
                        ledger.pop(old_key, None)
                conn.execute("insert or replace into settings values('accounted_runs',?)", (json.dumps(ledger),))
            month = self._add_monthly_spend(conn, entry["usd"], entry["tokens"], entry["cached_tokens"], model)
            if room is not None:
                room._save(conn)
            if partial:
                conn.execute(
                    "insert into settings values('partial_cost_coverage','true') "
                    "on conflict(key) do update set value='true'"
                )
        return entry if run_id else month

    def get_budget_summary(self):
        """Report recorded spending across all months, independent of round limits."""
        months = [json.loads(row[0]) for row in
                  self.db.execute("select value from settings where key like 'spend:____-__'")]
        partial_row = self.db.execute("select value from settings where key='partial_cost_coverage'").fetchone()
        room_partial = any((r.d.get("paperclip") or {}).get("partial_cost_coverage") for r in self.rooms.values())
        return {"spent_usd": round(sum(month.get("usd", 0.0) for month in months), 4),
                "calls": sum(month.get("calls", 0) for month in months),
                "tokens": sum(month.get("tokens", 0) for month in months),
                "cached_tokens": sum(month.get("cached_tokens", 0) for month in months),
                "partial_coverage": bool((partial_row and partial_row[0] == "true") or room_partial)}

    def set_api_key(self, provider, api_key="", alias="DEFAULT", custom_url=""):
        connection(provider, alias)
        check(provider != "nvidia" or not custom_url, "NVIDIA Nemotron utiliza la dirección oficial de la API de NVIDIA.")
        if custom_url:
            if provider in ("paperclip", "hermes"):
                custom_url = validate_service_url(custom_url)
            else:
                custom_url = validate_custom_url(custom_url)
        skey = f"cred:{provider}:{alias}"
        api_key = (api_key or "").strip()
        if not api_key and not custom_url:
            with self.db:
                self.db.execute("delete from settings where key=?", (skey,))
            return
        existing_key, existing_url, src = self.get_api_key(provider, alias)
        final_key = api_key if api_key else (existing_key if src == "vault" else "")
        payload = {
            "secret": protect_text(final_key) if final_key else "",
            "custom_url": custom_url or (existing_url if not custom_url else ""),
            "updated": int(time.time()),
        }
        with self.db:
            self.db.execute(
                "insert into settings values(?,?) on conflict(key) do update set value=excluded.value",
                (skey, json.dumps(payload)),
            )

    def clear_api_key(self, provider, alias="DEFAULT"):
        connection(provider, alias)
        with self.db:
            self.db.execute("delete from settings where key=?", (f"cred:{provider}:{alias}",))

    def get_api_key(self, provider, alias="DEFAULT"):
        return _read_api_key(self.db, provider, alias)

    def has_credential(self, provider, alias="DEFAULT", custom_url=""):
        if provider in ("bridge", "ollama", "free"):
            return True
        if provider == "paperclip":
            return True
        if provider == "custom":
            _, saved_url, _ = self.get_api_key("custom", alias)
            return bool(custom_url or saved_url)
        key, _, _ = self.get_api_key(provider, alias)
        return bool(key)

    def build_provider_env(self, job):
        """Inject DPAPI-decrypted API keys exclusively into child process memory."""
        extra = {}
        prefs = self.get_prefs()
        extra["DOTCHAT_FREE_PRIMARY"] = prefs.get("free_primary", "openrouter")
        provider = job["provider"]
        alias = job.get("alias", "DEFAULT")
        if provider == "free":
            for free_prov in {"openrouter", extra["DOTCHAT_FREE_PRIMARY"]} & {"openrouter", "gemini", "groq"}:
                k, _, _ = self.get_api_key(free_prov, "DEFAULT")
                if k:
                    extra[connection(free_prov, "DEFAULT")] = k
        elif provider not in ("ollama", "bridge"):
            k, saved_url, _ = self.get_api_key(provider, alias)
            if k:
                extra[connection(provider, alias)] = k
            url = job.get("custom_url") or saved_url
            if url:
                extra["DOTCHAT_CUSTOM_URL"] = url
        return extra

    def list_connections(self, check_ollama=False):
        ollama_models = detect_ollama_models(0.8) if check_ollama else []
        items = []
        for pid, meta in PROVIDER_CATALOG.items():
            if pid in ("lobehub",):
                continue
            key, custom_url, source_kind = self.get_api_key(pid, "DEFAULT")
            if pid == "ollama":
                configured = bool(ollama_models) if check_ollama else True
                masked = f"{len(ollama_models)} modelos locales" if ollama_models else "Local 127.0.0.1:11434"
            elif pid == "free":
                preferred = self.get_prefs()["free_primary"]
                eligible = {"openrouter", preferred} & {"openrouter", "gemini", "groq"}
                any_free = any(self.get_api_key(p)[0] for p in eligible) or bool(ollama_models)
                configured = any_free
                masked = "Auto-Fallback activo" if any_free else "Pendiente de clave gratuita u Ollama"
            elif pid == "bridge":
                configured = True
                masked = "Manual local"
            elif pid == "paperclip":
                effective_url = custom_url or "http://127.0.0.1:3100"
                configured = bool(custom_url or key)
                masked = f"{effective_url} · {_mask_key(key)}" if key else effective_url
            elif pid == "hermes":
                effective_url = custom_url or "http://127.0.0.1:8642"
                configured = bool(key)
                masked = f"{effective_url} · {_mask_key(key)}" if key else f"Pendiente clave · {effective_url}"
            else:
                configured = bool(key) or (pid == "custom" and bool(custom_url))
                masked = _mask_key(key)
            models = list(meta.get("models", []))
            if pid == "ollama" and ollama_models:
                models = ollama_models + [m for m in models if m not in ollama_models]
            items.append(
                {
                    "id": pid,
                    "label": meta["label"],
                    "free": meta["free"],
                    "needs_key": meta["needs_key"],
                    "custom_url_supported": bool(meta.get("custom_url")),
                    "custom_url": custom_url,
                    "default_model": meta["default_model"],
                    "models": models,
                    "help_url": meta.get("help_url", ""),
                    "note": meta.get("note", ""),
                    "configured": configured,
                    "masked": masked,
                    "source": source_kind,
                }
            )
        return items

    # --- Project Registration & 1-Click Auto-Onboarding ---

    def preferred_workflow_engine(self):
        """Use the configured workflow for newly linked projects."""
        if self.preferred_agent_provider() == "nvidia" or any(room.engine() == "paperclip" for room in self.rooms.values()):
            return "paperclip"
        credential, url, _ = self.get_api_key("hermes")
        return "paperclip" if credential or url else "dotkit"

    def _paperclip_endpoints(self, existing=None):
        defaults = default_paperclip_state()
        endpoints = {}
        for provider, setting in (("paperclip", "base_url"), ("hermes", "hermes_url")):
            if existing and existing.get(setting) not in (None, "", defaults[setting]):
                continue
            _, url, _ = self.get_api_key(provider)
            if url:
                endpoints[setting] = url
        return endpoints

    def register(self, path, *, engine="dotkit"):
        check(engine in VALID_ENGINES, "Motor de proyecto no válido")
        root, common = canonical(path)
        check(all(item.d["common"] != common for item in self.rooms.values()), "Proyecto ya registrado")
        check(not self.home.is_relative_to(Path(root)), "Guarda los datos fuera del repositorio")
        state = dispatch(root, "validate")
        d = dict(
            id=uid(),
            root=root,
            common=common,
            name=state["project"],
            remote=None,
            members=[],
            work=None,
            job=None,
            pending=None,
            blocked=False,
            count=0,
            tokens=0,
            reserved=0,
            limits=dict(calls=24, seconds=900, output=1800, total=43200),
            began=None,
            tools=0,
            queue=[],
            stamp=0,
            engine=engine,
            paperclip={**default_paperclip_state(), **(self._paperclip_endpoints() if engine == "paperclip" else {})},
        )
        room = Room(self, d)
        room.event("Sistema", "Grupo vinculado a " + state["project"] + " · estado Git local validado")
        if state["last_closure"]:
            room.event(
                "Kit",
                "Último cambio integrado en " + state["target"] + " · " + state["last_closure"]["integrated"],
                revision=state["last_closure"]["integrated"],
            )
        self.rooms[d["id"]] = room
        return room

    def create_chat_for_project(self, path, title="", *, engine="paperclip", attach_starter_team=True):
        """Create an additional independent chat room for an existing repository (sharing 1-active-task-per-repo limit)."""
        engine = engine if engine in VALID_ENGINES else "paperclip"
        root, common = canonical(path)
        check(not self.home.is_relative_to(Path(root)), "Guarda los datos fuera del repositorio")
        oid, _ = Store(root).load()
        if oid is None:
            return self.register_or_adopt(root, project_name=title, attach_starter_team=attach_starter_team,
                                          engine=engine)
        state = dispatch(root, "validate")
        base_name = (title or "").strip()[:120] or f"{state['project']} · Sala {sum(1 for r in self.rooms.values() if r.d['common'] == common) + 1}"
        d = dict(
            id=uid(),
            root=root,
            common=common,
            name=base_name,
            remote=None,
            members=[],
            work=None,
            job=None,
            pending=None,
            blocked=False,
            count=0,
            tokens=0,
            reserved=0,
            limits=dict(calls=24, seconds=900, output=1800, total=43200),
            began=None,
            tools=0,
            queue=[],
            stamp=0,
            engine=engine,
            paperclip={**default_paperclip_state(), **(self._paperclip_endpoints() if engine == "paperclip" else {})},
        )
        room = Room(self, d)
        room.event("Sistema", "Sala independiente creada para " + state["project"], technical=True)
        self.rooms[d["id"]] = room
        if attach_starter_team:
            self.ensure_starter_team(room)
        return room

    def register_or_adopt(self, path, project_name="", attach_starter_team=True, objective="", *, engine=None,
                          studio_kind=""):
        from . import teams
        root, common = canonical(path)
        check(not self.home.is_relative_to(Path(root)), "Guarda los datos fuera del repositorio")
        existing = next((r for r in self.rooms.values() if r.d["common"] == common), None)
        if existing:
            if attach_starter_team and not (existing.d.get("work") or existing.d.get("job") or existing.d.get("pending")
                                            or existing.d["blocked"] or existing.d.get("draft")):
                if objective and existing.state()[1]["config"]["brief"]["objective"] != objective:
                    teams.reassess(existing, objective)
                elif existing.d.get("managed_team"):
                    self.ensure_starter_team(existing)
            return existing
        engine = self.preferred_workflow_engine() if engine is None else engine
        check(engine in VALID_ENGINES, "Motor de proyecto no válido")
        oid, _ = Store(root).load()
        if oid is None:
            branch = git(root, "symbolic-ref", "--short", "HEAD")
            snap = dispatch(root, "inspect", target=branch)
            brief = teams.build_brief(root, project_name, snap, branch, objective=objective, studio_kind=studio_kind)
            dispatch(root, "adopt", {"op": "alta-auto-" + uid()[:10], "brief": brief})
        room = self.register(root, engine=engine)
        if attach_starter_team:
            self.ensure_starter_team(room)
        return room

    def ensure_starter_team(self, room):
        from . import teams
        assigned = teams.ensure_team(self, room)
        room.d["managed_team"] = True
        room.save()
        return assigned

    # --- Agent Roster Management ---

    def member(self, name, profile, provider=None, alias="DEFAULT", model="auto", instructions="", *, avatar="", color="", custom_url=""):
        alias = (alias or "DEFAULT").strip().upper()
        provider = (provider or self.preferred_agent_provider()).strip().lower()
        connection(provider, alias)
        model = (model or PROVIDER_CATALOG.get(provider, {}).get("default_model") or "auto").strip()
        instructions = (instructions or f"Especialista con perfil {profile}. Colabora de forma clara y rigurosa.").strip()
        check(
            re.fullmatch(r"[\w-]{1,32}", name)
            and len(model) <= 160
            and len(instructions) <= 2000
            and len(profile) <= 75,
            "Nombre, modelo o instrucciones no válidos",
        )
        for field in (name, profile, model, instructions):
            safe(field)
        if custom_url:
            custom_url = validate_custom_url(custom_url)
        av_default, col_default = AVATAR_PALETTE[len(self.members) % len(AVATAR_PALETTE)]
        data = dict(
            id=uid(),
            name=name,
            profile=profile,
            provider=provider,
            alias=alias,
            model=model,
            instructions=instructions,
            avatar=(avatar or av_default).strip()[:8],
            color=(color or col_default).strip()[:16],
            custom_url=custom_url,
            version=1,
        )
        with self.db:
            self.db.execute("insert into roster values(?,?)", (data["id"], json.dumps(data)))
        self.members[data["id"]] = data
        return data["id"]

    def update_member(self, mid, **updates):
        check(mid in self.members, "Agente no encontrado")
        check(mid not in self.assigned_members(), "El agente está asignado a una tarea. Guarda sus cambios cuando termine.")
        cur = dict(self.members[mid])
        name = updates.get("name", cur["name"]).strip()
        profile = updates.get("profile", cur["profile"]).strip()
        provider = updates.get("provider", cur["provider"]).strip().lower()
        alias = updates.get("alias", cur.get("alias", "DEFAULT")).strip().upper() or "DEFAULT"
        model = updates.get("model", cur["model"]).strip() or PROVIDER_CATALOG.get(provider, {}).get("default_model") or "auto"
        instructions = updates.get("instructions", cur["instructions"]).strip()
        avatar = updates.get("avatar", cur.get("avatar", "✨")).strip()[:8] or "✨"
        color = updates.get("color", cur.get("color", "#8b5cf6")).strip()[:16] or "#8b5cf6"
        custom_url = updates.get("custom_url", cur.get("custom_url", "")).strip()
        if custom_url:
            custom_url = validate_custom_url(custom_url)
        connection(provider, alias)
        check(
            re.fullmatch(r"[\w-]{1,32}", name)
            and len(model) <= 160
            and len(instructions) <= 2000
            and len(profile) <= 75,
            "Nombre, modelo o instrucciones no válidos",
        )
        for field in (name, profile, model, instructions):
            safe(field)
        for room in self.rooms.values():
            if mid in room.d["members"]:
                check(
                    all(self.members[other]["name"].casefold() != name.casefold() for other in room.d["members"] if other != mid),
                    f"Ya existe otro participante llamado @{name} en {room.d['name']}",
                )
        cur.update(
            name=name,
            profile=profile,
            provider=provider,
            alias=alias,
            model=model,
            instructions=instructions,
            avatar=avatar,
            color=color,
            custom_url=custom_url,
            version=cur.get("version", 1) + 1,
        )
        with self.db:
            self.db.execute("update roster set data=? where id=?", (json.dumps(cur), mid))
        self.members[mid] = cur
        return cur

    def close(self):
        try:
            self.db.close()
        except Exception:
            pass
        if getattr(self, "lock", None) and not self.lock.closed:
            try:
                if os.name == "nt":
                    import msvcrt
                    self.lock.seek(0)
                    msvcrt.locking(self.lock.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            try:
                self.lock.close()
            except OSError:
                pass


class Room:
    def __init__(self, db, data):
        self.store, self.d = db, data
        self.db, self.id, self.root = db.db, data["id"], data["root"]
        if self.d.get("engine") not in VALID_ENGINES:
            self.d["engine"] = "dotkit"
        pc = self.d.get("paperclip")
        if not isinstance(pc, dict):
            self.d["paperclip"] = default_paperclip_state()
        else:
            for k, v in default_paperclip_state().items():
                pc.setdefault(k, v)

    def engine(self):
        return self.d.get("engine", "dotkit")

    def adopt_preferred_engine(self):
        """Move untouched, idle legacy rooms to the configured Paperclip workflow."""
        if (self.engine() != "dotkit" or self.d.get("engine_explicit") or self.d.get("draft")
                or self.store.preferred_workflow_engine() != "paperclip"):
            return False
        if self.db.execute(
                "select 1 from events where room=? and json_extract(body,'$.engine_switch')='dotkit' limit 1",
                (self.id,)).fetchone():
            return False
        try:
            self.set_engine("paperclip", self.store._paperclip_endpoints(self.d["paperclip"]), require_repo=True)
        except ValueError:
            return False
        return True

    def engine_idle_check(self, *, require_repo=False):
        """Return (ok, reason) indicating whether this project can safely switch workflow engines."""
        d = self.d
        if d.get("pending"):
            return False, "Hay una operación pendiente de reconciliar. Resuélvela antes de cambiar de motor."
        if d.get("work"):
            return False, "Hay una mejora activa en DotKit. Ciérrala o cancélala antes de cambiar de motor."
        job = d.get("job") or {}
        if job.get("state") in ("calling", "ready", "unknown"):
            return False, "Hay una ejecución de agente en curso o sin confirmar. Espera o resuélvela primero."
        if d.get("blocked"):
            return False, "La sala está bloqueada o en pausa. Resuelve la parada antes de cambiar de motor."
        if d.get("queue"):
            return False, "Hay turnos en cola. Espera a que terminen antes de cambiar de motor."
        if d.get("permission"):
            return False, "Hay una autorización pendiente. Resuélvela antes de cambiar de motor."
        pc = d.get("paperclip") or {}
        active_pc = pc.get("active_task")
        if active_pc and active_pc.get("state") not in ("closed", "cancelled", "idle"):
            return False, "Hay una mejora activa en Paperclip. Ciérrala o cancélala antes de cambiar de motor."
        try:
            st = self.status()
            if st.get("task") or st.get("running") or st.get("paused"):
                return False, "Existe una tarea o pausa abierta en el estado Git de DotKit. Ciérrala antes de cambiar de motor."
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
            if require_repo:
                return False, "No se pudo comprobar el estado Git de la sala."
        return True, ""

    def set_engine(self, engine, config=None, *, explicit=False, require_repo=False):
        """Switch project workflow engine strictly between tasks, preserving full history."""
        engine = (engine or "").strip().lower()
        check(engine in VALID_ENGINES, f"Motor no válido. Usa uno de: {', '.join(VALID_ENGINES)}")
        prev = self.engine()
        if engine != prev:
            ok, reason = self.engine_idle_check(require_repo=require_repo)
            check(ok, reason)
        pc = self.d.setdefault("paperclip", default_paperclip_state())
        if isinstance(config, dict):
            if config.get("base_url"):
                pc["base_url"] = validate_service_url(config["base_url"])
            if config.get("hermes_url"):
                pc["hermes_url"] = validate_service_url(config["hermes_url"])
            if "company_id" in config and isinstance(config["company_id"], str):
                pc["company_id"] = config["company_id"].strip()[:128]
            if "project_id" in config and isinstance(config["project_id"], str):
                pc["project_id"] = config["project_id"].strip()[:128]
            pc["session_key_strategy"] = "run"
            pc["kanban_disabled"] = True
        if explicit:
            self.d["engine_explicit"] = True
        if engine != prev:
            self.d["engine"] = engine
            label = (
                "Motor del proyecto cambiado a Paperclip + Hermes. La cola autónoma local queda desactivada para este proyecto."
                if engine == "paperclip"
                else "Motor del proyecto restaurado a DotKit local. Se conserva todo el historial."
            )
            self.event("Sistema", label, engine_switch=engine)
        else:
            self.save()
        return {"engine": self.d["engine"], "paperclip": dict(pc)}

    def _save(self, conn=None):
        self.d["stamp"] = int(time.time())
        (self.db if conn is None else conn).execute(
            "insert into rooms values(?,?,?) on conflict(id) do update set data=excluded.data",
            (self.id, self.d["common"], pack(self.d)),
        )

    def save(self):
        with self.db:
            self._save()

    def event(self, author, text, *, key=None, max_len=24000, **meta):
        body = dict(author=author, text=safe(text, max_len=max_len), at=int(time.time()), **meta)
        with self.db:
            if key:
                existing = self.db.execute("select id from events where key=?", (key,)).fetchone()
                if existing:
                    return existing[0]
            cur = self.db.execute(
                "insert or ignore into events(room,body,key) values(?,?,?)",
                (self.id, json.dumps(body), key),
            )
            self._save()
        if key and not cur.rowcount:
            existing = self.db.execute("select id from events where key=?", (key,)).fetchone()
            if existing:
                return existing[0]
        return cur.lastrowid

    def events(self, limit=180):
        rows = self.db.execute(
            "select id,body from events where room=? order by id desc limit ?",
            (self.id, limit),
        ).fetchall()
        return [dict(id=i, **json.loads(body)) for i, body in reversed(rows)]

    def service_notice(self, turn, service, state, detail):
        """One persistent, editable incident per service and turn, including its resolution."""
        key = f"service:{self.id}:{turn}:{service}"
        waits = self.d["paperclip"].setdefault("service_waits", {})
        opened = waits.get(key, {})
        if state in ("available", "superseded") and not opened:
            return
        now = int(time.time())
        record = {"turn": turn, "service": service, "state": state, "detail": detail,
                  "since": opened.get("since", now)}
        if opened == record:
            return
        if state in ("available", "superseded"):
            waits.pop(key)
            message = (f"{service} disponible. Se ha recuperado la conexión del turno." if state == "available"
                       else f"Espera de {service} cerrada porque el turno ha cambiado.")
        else:
            waits[key] = record
            label = {"starting": "Iniciando", "reconnecting": "Reconectando con", "failed": "Fallo de conexión con"}[state]
            message = f"{label} {service}. El turno espera al servicio. {detail}".strip()
        body = {"author": "Sistema", "text": safe(message), "at": record["since"], "updated_at": now,
                "notice": True, "service_incident": record}
        with self.db:
            self.db.execute("insert into events(room,body,key) values(?,?,?) "
                            "on conflict(key) do update set body=excluded.body",
                            (self.id, json.dumps(body), key))
            self._save()
        return True

    def queue_github_delivery(self, *, sha, base, target, task, writers):
        """Called by the local workflow only after the independent close is verified."""
        grant = self.store.github_push_grant(self.d["common"])
        if not grant or not writers or sha == base:
            return
        waiting = self.d.setdefault("github_deliveries", [])
        if not any(row["sha"] == sha for row in waiting):
            waiting.append(dict(grant=grant, sha=sha, base=base, source_branch=target, task=task, writers=writers))
            self.save()

    def attach(self, mid):
        name = self.store.members[mid]["name"].casefold()
        check(
            all(self.store.members[m]["name"].casefold() != name for m in self.d["members"]),
            "Nombre repetido en el grupo",
        )
        self.d["members"].append(mid)
        m = self.store.members[mid]
        self.event("Sistema", f"Se une @{m['name']} ({m['profile']}) al chat")

    def detach(self, mid):
        check(mid in self.d["members"], "El agente no está en este grupo")
        w = self.d.get("work")
        check(not w or mid not in (w.get("bindings") or {}).values(), "El agente participa en la mejora activa")
        job = self.d.get("job")
        check(not job or job.get("mid") != mid, "Espera a que termine la respuesta actual del agente")
        name = self.store.members[mid]["name"]
        self.d["members"].remove(mid)
        self.d["queue"] = [e for e in self.d["queue"] if (e if isinstance(e, str) else e.get("mid")) != mid]
        self.event("Sistema", f"@{name} salió del grupo")

    def status(self):
        check(canonical(self.root) == (self.root, self.d["common"]), "La ruta registrada ha cambiado")
        status = dispatch(self.root, "status", remote=self.d["remote"])
        w = self.d["work"]
        if w and not self.d["pending"] and not self.d["job"] and not w.get("turn") and (
            (status["task"] or {}).get("id") != w["id"]
        ):
            oid, state = Store(self.root).load()
            if oid == status["state_commit"]:
                closed = next((t for t in state["history"] if t["id"] == w["id"] and t["base"] == w["base"]), None)
                if closed:
                    self.d["work"] = None
                    closure = closed["closure"]
                    self.event("Kit", f"Integrado en {closure['target']} · {closure['integrated']}",
                               revision=closure["integrated"], exit_code=0)
        return status

    def state(self):
        s = self.status()
        oid, data = Store(self.root).load()
        check(oid == s["state_commit"], "Estado modificado. Vuelve a consultar.")
        return s, data

    def human(self, text, reply=None, *, status_query=False, request_id=None):
        if reply:
            check(
                self.db.execute("select 1 from events where id=? and room=?", (reply, self.id)).fetchone(),
                "Mensaje fuera del grupo",
            )
        key = f"master-msg-{self.id}-{request_id}" if request_id else None
        return self.event(
            "MASTER",
            text,
            key=key,
            reply=reply,
            human=True,
            origin_channel="master",
            status_query=status_query,
        )

    def dekaz_message(self, text, reply=None, *, request_id=None, dot_request=False, single_reply=False):
        if reply:
            check(
                self.db.execute("select 1 from events where id=? and room=?", (reply, self.id)).fetchone(),
                "Mensaje fuera del grupo",
            )
        key = f"dekaz-msg-{self.id}-{request_id}" if request_id else None
        return self.event(
            "Dekaz",
            text,
            key=key,
            reply=reply,
            personal_dot=True,
            origin_channel="dekaz",
            technical=False,
            dot_request=dot_request,
            single_reply=single_reply,
        )

    def limits(self, calls, seconds, output, total):
        d = self.d
        job = d["job"] or {}
        check(not d["pending"] and job.get("state") not in ("calling", "unknown"),
              "Espera a que termine el turno antes de ajustar la ronda")
        if d["work"]:
            previous = d["limits"]
            check(seconds == previous["seconds"] and output == previous["output"]
                  and calls >= previous["calls"] and total >= previous["total"],
                  "Con una mejora activa puedes ampliar las intervenciones y la reserva total de la ronda.")
        check(
            1 <= calls <= 120 and 10 <= seconds <= 7200 and 64 <= output <= 8192 and output <= total <= 250000,
            "Límites fuera del intervalo",
        )
        d["limits"] = dict(calls=calls, seconds=seconds, output=output, total=total)
        self.save()

    def new_discussion(self):
        d = self.d
        st = self.status()
        check(not (d["job"] or d["blocked"] or d["pending"] or st["paused"] or st["running"]),
              "Resuelve la pausa, la entrega o la ejecución pendiente antes de renovar la ronda.")
        if d["work"]:
            self.current()
        d.update(count=0, tokens=0, reserved=0, began=None, queue=[], draft=None, permission=None)
        if not st["task"]:
            d["tools"] = 0
        self.event("Sistema", "Nuevo debate iniciado. Se conservan el historial y el estado de la tarea.")

    def operation(self, command, **data):
        check(not self.d["pending"], "Reconcilia la operación anterior")
        check(command in ("start", "step", "pause", "resume", "reconcile", "changes", "withdraw", "reteam"), "Operación no permitida")
        if command == "step" and data["action"] == "claim":
            check(self.d["tools"] < 64, "Límite de operaciones del adaptador")
        self.d["pending"] = [command, dict(op=uid(), **data)]
        self.save()
        return self.replay()

    def replay(self):
        command, payload = self.d["pending"]
        self.status()
        try:
            result = dispatch(self.root, command, payload, remote=self.d["remote"])
        except ValueError:
            self.d["pending"] = None
            self.save()
            raise
        d, w = self.d, self.d["work"]
        run = payload.get("run")
        self.d["tools"] += 1
        label = command + " · " + payload.get("action", "") + " " + (run or "")
        if command == "start":
            w["started"] = True
            label = "Mejora " + w["id"] + " · " + w["path"]
        if command == "step":
            if payload["action"] == "claim":
                check(
                    result["running"] and result["running"][0]["run"] == run,
                    "Turno ya no vigente. Consulta el estado.",
                )
                w["turn"] = payload
                label = ("Consulta de " + payload["topic"] if payload.get("advice") else "Turno de " + payload["profile"] + " · " + payload["phase"]) + " · " + run
            else:
                turn = w["turn"]
                label = turn["phase"] + " · " + payload.get("decision", payload["action"]) + " · " + run
                if "sha" in payload:
                    label += "\n" + payload["sha"]
                if turn["phase"] == "close" and payload["action"] == "finish":
                    label = "Integrado en " + result["target"] + " · " + result["last_closure"]["integrated"]
                    d["work"] = None
                w["turn"] = None
                d["job"] = None
        if command == "pause" and w:
            w["turn"] = None
        if command == "withdraw":
            d.update(work=None, job=None, blocked=False, queue=[], draft=None, permission=None)
            label = "Mejora " + payload["task"] + " cancelada y archivada sin integrar. " + payload["reason"]
        if command == "resume":
            d["blocked"] = False
            d.update(job=None, queue=[])
        d["pending"] = None
        self.event(
            "Kit",
            label.strip(),
            key=payload["op"],
            tool=command,
            run=run,
            revision=result["state_commit"],
            exit_code=0,
        )
        return result

    def start(self, title, criteria, needs, path, bindings, draft=None, *, automated=False):
        d = self.d
        check(not d["work"] and not d["job"] and not d["blocked"], "Hay trabajo pendiente")
        s, state = self.state()
        check(not s["task"] and not s["paused"], "Existe otra tarea o una pausa")
        from dotkit.config import plan_for
        plan = plan_for(state["config"], needs)
        roles = set(plan["execute"] + [plan["verify"]])
        check(
            roles == set(bindings) and len(set(bindings.values())) == len(roles),
            "Asigna un miembro diferente a cada perfil requerido",
        )
        for role, mid in bindings.items():
            check(
                mid in d["members"] and self.store.members[mid]["profile"] == role,
                "Se necesita el perfil " + role,
            )
        base = git(self.root, "rev-parse", "refs/heads/" + s["target"])
        if draft:
            check(
                d.get("draft") == draft
                and draft["state"] == s["state_commit"]
                and draft["sha"] == base
                and self.last_human() == draft["message"],
                "La propuesta ha caducado. Pide una nueva revisión.",
            )
        safe(source(self.root, base, path), max_len=MAX_SOURCE_BYTES + 4000)
        tid = "CHAT-" + uid()[:10]
        task = dict(id=tid, title=safe(title), criteria=[safe(x) for x in criteria], needs=needs)
        d.update(
            work=dict(
                id=tid,
                path=path,
                bindings=bindings,
                turn=None,
                started=False,
                ref="refs/heads/chat/" + tid,
                base=base,
                report=draft["report"] if draft and draft["report"]["path"] == path else None,
            ),
            count=d["count"] if automated else 0,
            tokens=d["tokens"] if automated else 0,
            reserved=d["reserved"] if automated else 0,
            began=d["began"] if automated else None,
            tools=0,
            queue=[],
            draft=None,
            permission=None,
        )
        try:
            result = self.operation("start", task=task)
        except ValueError:
            if not d["pending"]:
                d["work"] = None
                self.save()
            raise
        check(result["task"]["base"] == base, "El destino cambió durante el alta. Pausa y revisa.")
        if automated:
            self.event("Dekaz", title + "\n" + "\n".join(criteria), coordination=True)
        else:
            self.event("Tú", title + "\n" + "\n".join(criteria), human=True)
        return result

    def current(self):
        d, w = self.d, self.d["work"]
        s, state = self.state()
        t = s["task"]
        check(w and t and t["id"] == w["id"] and t["base"] == w["base"], "La tarea no pertenece a este chat")
        check(not d["blocked"] and not s["paused"] and not s["expired"], "Trabajo detenido o caducado")
        check(
            sum(r["decision"] == "reject" for r in state["active"]["reviews"]) < 2,
            "Dos rechazos. Se requiere intervención.",
        )
        if w["turn"]:
            check(s["running"] and s["running"][0]["run"] == w["turn"]["run"], "Turno perdido")
        else:
            check(not s["running"], "Hay otro ejecutor")
        return t

    def claim(self, advisor=None):
        w = self.d["work"]
        t = self.current()
        check(not w["turn"], "Turno ya reclamado")
        actor = (
            "member-" + w["bindings"][t["owner"]]
            if t["phase"] in ("execute", "verify")
            else "desktop-coordinator"
        )
        self.operation(
            "step",
            action="claim",
            actor=("member-" + advisor["mid"]) if advisor else actor,
            run=uid(),
            task=t["id"],
            profile=t["owner"],
            phase=t["phase"],
            secret=secrets.token_hex(32),
            **({"advice": advisor["id"], "topic": advisor["skill"], "sha": t["head"]} if advisor else {}),
        )
        return t

    def finish(self, evidence, action="finish", **fields):
        w = self.d["work"]
        turn = w["turn"]
        self.current()
        return self.operation(
            "step",
            action=action,
            task=w["id"],
            run=turn["run"],
            token=turn["secret"],
            evidence=evidence,
            **fields,
        )

    def coordinate(self):
        check(not self.d["job"], "Finaliza la intervención antes de continuar")
        t = self.current()
        check(t["phase"] in ("define", "close"), "Es el turno de un agente")
        if t["phase"] == "close":
            from dotkit.proof import Proof
            Proof(self.root, None, self.status()["target"]).integrated(t["head"])
        if not self.d["work"]["turn"]:
            self.claim()
        w = self.d["work"]
        result = self.finish(
            "Alcance y criterios confirmados desde el grupo."
            if t["phase"] == "define"
            else "Integración verificada por Git desde el grupo."
        )
        if t["phase"] == "close" and not self.d["remote"]:
            closure = result["last_closure"]
            if closure["integrated"] == closure["approved"] == t["head"]:
                writers = [self.store.members[mid]["name"] for role in t["plan"]["execute"]
                           if (mid := w["bindings"].get(role)) in self.store.members]
                self.queue_github_delivery(sha=t["head"], base=t["base"], target=result["target"], task=t["id"], writers=writers)
        return result

    def apply(self):
        d, w, job = self.d, self.d["work"], self.d["job"]
        check(job and job["state"] == "ready" and job["phase"], "Falta una propuesta operativa")
        t = self.current()
        check(w["turn"]["run"] == job["run"] and t["head"] == job["sha"], "La versión ha cambiado")
        check(job["human"] == self.last_human(), "Hay una intervención nueva. Descarta y repite el turno.")
        check(job.get("candidate") or time.time() <= d["began"] + d["limits"]["seconds"],
              "Tiempo agotado. No se acepta la entrega.")
        data = job["answer"]
        if job["phase"] == "execute":
            files = data.get("files")
            if "files" in data:
                check(isinstance(files, dict) and set(files) == {w["path"]}, "La entrega debe limitarse al archivo autorizado")
            def save(sha, result, diff):
                _, state = self.state()
                active = state["active"]
                check(active and active["id"] == t["id"] and active["head"] == t["head"],
                      "La tarea cambió antes de guardar la entrega")
                check_delivery_tree(active, git(self.root, "rev-parse", sha + "^{tree}"), state.get("withdrawn", ()))
                job["candidate"] = [sha, result, safe(diff, max_len=MAX_SOURCE_BYTES + 24000)]
                self.save()

            from .evidence import validate_change
            content = files[w["path"]] if files is not None else data["content"]
            validate_change(w["path"], source(self.root, t["base"], w["path"]), content, w.get("report"))
            if "candidate" in job:
                sha, result, diff = job["candidate"]
                paths = git(self.root, "diff", "--name-only", t["head"], sha)
                check(paths == w["path"], "La entrega debe limitarse al archivo autorizado")
                check(git(self.root, "rev-parse", sha + "^") == t["head"], "La entrega guardada parte de otra versión")
                check(source(self.root, sha, w["path"]) == content, "La propuesta recuperada ha cambiado")
                self.current()
                publish(self.root, w["ref"], t["head"], sha, t["base"])
            else:
                code_main = safe(files[w["path"]] if files is not None else data["content"],
                                 max_len=MAX_SOURCE_BYTES + 4000)
                sha, result, diff = candidate(
                    self.root,
                    t,
                    w["path"],
                    code_main,
                    w["ref"],
                    self.current,
                    save,
                )
            self.event(
                "Git",
                w["ref"][11:] + " · " + sha + "\n" + result + "\n" + diff,
                key="diff-" + job["run"],
                tool="commit-tree / diff",
                run=job["run"],
                revision=sha,
                diff_card=True,
                branch=w["ref"][11:],
                path=w["path"],
                exit_code=0,
                max_len=MAX_SOURCE_BYTES + 24000,
            )
            finished = self.finish("Diff y validación local en evento " + job["run"], sha=sha)
            w.pop("halt", None)
            self.save()
            return finished
        check(
            data["sha"] == t["head"] and data["decision"] in ("approve", "reject"),
            "El dictamen no tiene el SHA exacto y una decisión válida",
        )
        check(data["decision"] == "reject" or git(self.root, "diff", "--name-only", t["base"], t["head"]) == w["path"],
              "La entrega cambia archivos fuera del alcance revisado")
        result = check_code(w["path"], source(self.root, t["head"], w["path"]))
        if data["decision"] == "approve" and w.get("report"):
            from .evidence import validate_change
            validate_change(w["path"], source(self.root, t["base"], w["path"]),
                            source(self.root, t["head"], w["path"]), w["report"])
        if data["decision"] == "reject":
            w["feedback"] = {"sha": t["head"], "text": data["text"][:3000], "run": job["run"]}
        self.event(
            "Pruebas",
            result,
            key="check-" + job["run"],
            tool="check_code",
            run=job["run"],
            revision=t["head"],
            exit_code=0,
        )
        status = self.finish(
            "Dictamen y pruebas en evento " + job["run"],
            sha=t["head"],
            decision=data["decision"],
        )
        if data["decision"] == "reject" and self.rejection_guard():
            return self.status()
        return status

    def rejection_guard(self):
        w = self.d["work"]
        if w:
            s, state = self.state()
            t = state["active"]
            if t and t["id"] == w["id"] and sum(r["decision"] == "reject" for r in t["reviews"]) >= 2:
                self.d["blocked"] = True
                w["auto"] = False
                self.save()
                if not s["paused"]:
                    self.operation("pause", reason="Dos rechazos independientes. Límite del chat.")
                if not w.get("review_stop"):
                    reasons = []
                    for review in (r for r in t["reviews"] if r["decision"] == "reject"):
                        row = self.db.execute("SELECT body FROM events WHERE room=? AND key=?",
                                              (self.id, "msg-" + review["run"])).fetchone()
                        note = json.loads(row[0]) if row else {}
                        text = note.get("text", "") if note.get("revision") == review["sha"] else ""
                        if (w.get("feedback") or {}).get("run") == review["run"]:
                            text = w["feedback"]["text"]
                        reason = " ".join(text.split()) or "Consulta el dictamen en el historial."
                        if len(reason) > 520:
                            reason = "…" + reason[-520:].partition(" ")[2]
                        reasons.append(f"Revisión {review['cycle']} · {review['sha'][:10]} — {reason}")
                    w["review_stop"] = "Dos rechazos. La tarea requiere una decisión humana. No hay otra ejecución en curso."
                    self.event("Dekaz", w["review_stop"] + "\n" + "\n".join(reasons),
                               key="review-stop-" + self.id + "-" + t["id"], coordination=True, task=t["id"])
                return True
        return False

    def last_human(self):
        # Requests drive revision and retry checks. A channel note is only commentary.
        return self.db.execute(
            "select max(id) from events where room=? and "
            "(json_extract(body,'$.human')=1 or json_extract(body,'$.dot_request')=1) "
            "and coalesce(json_extract(body,'$.status_query'),0)=0",
            (self.id,),
        ).fetchone()[0]
