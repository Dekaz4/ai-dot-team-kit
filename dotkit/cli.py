"""Interfaz JSON. Los reintentos reutilizan exactamente op y la carga original."""
import argparse
import json
from pathlib import Path
import shutil
import secrets
import subprocess
import sys
import time

from . import __version__
from .config import check, digest, ident, make_config, string, validate_plan
from .engine import create, start, transition, validate
from .inspection import inspect_project
from .proof import Proof
from .selection import CATALOG
from .store import Store, Conflict, StoreError
from .views import description, render, status

COMMANDS = ("doctor", "catalog", "inspect", "propose", "adopt", "start", "step", "status", "changes", "withdraw",
            "pause", "resume", "reconcile", "validate", "reteam", "dashboard",
            "validate-patch", "verify-integration")


def response(s, oid, now, op=None, duplicate=False, secret=None):
    result = status(s, now)
    result.update(state_commit=oid, duplicate=duplicate)
    t = s["active"]
    if (secret and op and t and t["claim"] and t["claim"]["expires"] > now
            and s["ledger"][op].get("task") == t["id"]
            and s["ledger"][op].get("run") == t["claim"]["run"]):
        result["token"] = secret
    if op:
        result["op"] = op
    return result


def proposal(repo, remote, brief):
    proof = Proof(repo, remote, brief["target"])
    snap = inspect_project(repo, proof.target())
    c, plan = make_config(brief, snap)
    validate_plan(c, plan, c["brief"]["task_needs"])
    return c, plan, proof


def dispatch(repo, cmd, req=None, remote=None, target=None, now=None):
    now = int(time.time()) if now is None else now
    if cmd == "catalog":
        return CATALOG
    if cmd == "doctor":
        return dict(version=__version__, python=sys.version.split()[0], git=shutil.which("git"),
                    gh=shutil.which("gh"), repository=inspect_project(repo)["branch"], remote=remote)
    if cmd == "validate-patch":
        from .validators import apply_isolated_patch, run_isolated_tests
        check(isinstance(req, dict), "Se necesita una solicitud JSON")
        payload = req.get("payload") or {}
        result = apply_isolated_patch(
            repo,
            req["base_sha"],
            req["path"],
            allowed_paths=req.get("allowed_paths"),
            content=payload.get("content"),
            edits=payload.get("edits"),
            branch_ref=req.get("branch_ref"),
            expected_head=req.get("expected_head"),
            commit_message=req.get("commit_message", "dotkit isolated patch"),
        )
        if req.get("test_command"):
            result["tests"] = run_isolated_tests(repo, result["sha"], req["test_command"])
        return result
    if cmd == "verify-integration":
        from .validators import verify_integration
        check(isinstance(req, dict), "Se necesita una solicitud JSON")
        target_branch = req.get("target_branch") or str(req.get("target_ref", "")).removeprefix("refs/heads/")
        return verify_integration(
            repo,
            target_branch,
            req["approved_sha"],
            base_sha=req.get("base_sha"),
            test_command=req.get("test_command"),
        )
    store = Store(repo, remote)
    if cmd == "inspect":
        check(not remote or target, "Indica --target al inspeccionar el remoto")
        return inspect_project(repo, Proof(repo, remote, target).target() if target else "HEAD")
    if cmd == "propose":
        c, plan, _ = proposal(repo, remote, req["brief"])
        return dict(team=description(c, plan), plan=plan, cost=c["cost"], warnings=c["warnings"], limits=c["limits"])
    oid, s = store.load()
    if s is not None:
        validate(s)
    if cmd in ("status", "validate"):
        check(s is not None, "Falta incorporar el proyecto con adopt")
        data = response(s, oid, now)
        if cmd == "validate":
            check(store.views_match(oid, render(s)), "Las vistas no coinciden con el estado canónico. Ejecuta reconcile.")
            data["valid"] = True
        return data
    check(isinstance(req, dict), "Se necesita una solicitud JSON")
    op = ident(req["op"], "op")
    key = digest([cmd, req])
    if s and op in s["ledger"]:
        check(s["ledger"][op]["hash"] == key, "La clave op ya se usó con otros datos")
        return response(s, oid, now, op, True, req.get("secret"))
    secret = None
    if cmd == "step" and req.get("action") == "claim":
        secret = req.get("secret", secrets.token_hex(32))
        req = req | {"secret": secret}
    if cmd == "adopt":
        check(s is None, "El proyecto ya está incorporado. Para cambios justificados usa reteam entre tareas.")
        c, plan, proof = proposal(repo, remote, req["brief"])
        s = create(c, remote)
        if "task" in req:
            check(set(req["task"]["needs"]) == set(c["brief"]["task_needs"]), "La primera tarea no coincide con el análisis")
            start(s, req["task"], proof)
            check(s["active"]["base"] == c["inspected"], "La rama ha cambiado desde la inspección")
    else:
        check(s is not None, "Falta incorporar el proyecto con adopt")
        if cmd == "reteam":
            check(not s["active"] and not s["paused"], "El equipo solo puede revisarse entre tareas")
            string(req["reason"], "reason")
            c, plan, _ = proposal(repo, remote, req["brief"])
            check(c != s["config"], "La propuesta no introduce cambios")
            s["config"] = c
        else:
            transition(s, cmd, req, now, Proof(repo, remote, s["config"]["target"]))
    s["ledger"][op] = {"hash": key}
    if cmd == "step" and req["action"] == "claim":
        s["ledger"][op]["run"] = req["run"]
        s["ledger"][op]["task"] = req["task"]
    detail = req.get("reason") or req.get("evidence") or req.get("action") or op
    s["decisions"].append(dict(at=now, cmd=cmd, detail=string(detail, "detalle"), op=op))
    validate(s)
    saved = store.save(oid, s, render(s), f"dotkit {cmd} {op}")
    result = response(s, saved, now, op, secret=secret)
    if cmd in ("adopt", "start", "reteam"):
        result["team"] = description(s["config"], s["active"]["plan"] if s["active"] else None)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="AI Dot Team Kit · Coordinación por proyecto y tarea")
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("--repo", action="append", help="Repositorio Git. Repetible para dashboard")
    parser.add_argument("--output", help="Archivo .html para dashboard")
    parser.add_argument("--remote", help="Nombre Git del remoto compartido. Sin él, piloto local")
    parser.add_argument("--target", help="Rama de destino para inspect")
    parser.add_argument("--input", help="Archivo JSON de solicitud o - para stdin")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    try:
        repos = args.repo or ["."]
        if args.command == "dashboard":
            from .dashboard import export
            check(args.output and not args.input and not args.target, "dashboard necesita --output PANEL.html y uno o más --repo")
            print(json.dumps(export(repos, args.output, args.remote), ensure_ascii=True))
            return 0
        check(not args.output and len(repos) == 1, "Solo dashboard acepta --output o varios repositorios")
        req = None
        if args.input:
            raw = sys.stdin.buffer.read() if args.input == "-" else Path(args.input).read_bytes()
            req = json.loads(raw.decode("utf-8-sig"))
        result = dispatch(repos[0], args.command, req, args.remote, args.target)
        print(json.dumps(result, ensure_ascii=True, indent=2, sort_keys=True))
        return 0
    except (StoreError, ValueError, KeyError, TypeError, IndexError, AttributeError,
            OSError, subprocess.TimeoutExpired, RecursionError) as exc:
        conflict = isinstance(exc, Conflict)
        msg = f"Falta el campo {exc}" if isinstance(exc, KeyError) else str(exc)
        print(json.dumps({"error": msg, "conflict": conflict}, ensure_ascii=True), file=sys.stderr)
        return 3 if conflict else 2
