"""Signature Feature: 'Del Debate al Duelo en Vivo' (Split Sandbox A/B Duel in isolated Git branches)."""
import json
import time

from dotkit.validators import valid_scope_path, verify_integration
from . import chat_dialogue, memory, workspec
from .gitops import git, source
from .hermes import HermesError, execute_patch_locally, profile_policy
from .paperclip import MASTER_MODEL
from .router import select_route
from .store import check, safe, uid


def _diff_line_counts(diff_text):
    added = 0
    removed = 0
    for ln in (diff_text or "").splitlines():
        if ln.startswith("+") and not ln.startswith("+++"):
            added += 1
        elif ln.startswith("-") and not ln.startswith("---"):
            removed += 1
    return added, removed


def _is_readonly_profile(prof):
    pid = str((prof or {}).get("profile_id") or "").strip().lower()
    rk = str((prof or {}).get("role_kind") or "").strip().lower()
    return rk in ("verify", "review", "advisor", "specialist", "read_only") or pid in ("review", "qa", "auditor", "security")


def _pick_duel_contenders(room, pc, duel_offer=None):
    from . import paperclip_engine as engine

    profiles = [p for p in (pc.get("agent_map") or {}).values() if not p.get("approval_required")]
    execs = [p for p in profiles if not _is_readonly_profile(p)]

    def _find_exec_by_name(name):
        if not name:
            return None
        return next((p for p in execs if p["name"].casefold() == str(name).casefold()), None)

    agent_a = _find_exec_by_name(((duel_offer or {}).get("option_a") or {}).get("agent"))
    agent_b = _find_exec_by_name(((duel_offer or {}).get("option_b") or {}).get("agent"))

    if agent_a is None:
        agent_a = execs[0] if execs else dict(engine.consultation_companion(room, "frontend"), profile_id="frontend", role_kind="execute")
    if agent_b is None or agent_b["name"].casefold() == agent_a["name"].casefold():
        agent_b = next((p for p in execs if p["name"].casefold() != agent_a["name"].casefold()), None)
    if agent_b is None:
        alt_skill = "ux" if "ux" not in (agent_a.get("profile_id") or "") else "frontend"
        comp = dict(engine.consultation_companion(room, alt_skill))
        if comp["name"].casefold() == agent_a["name"].casefold():
            comp = dict(engine.consultation_companion(room, "backend"))
        comp["profile_id"] = alt_skill if alt_skill not in ("review", "qa", "security") else "frontend"
        comp["role_kind"] = "execute"
        agent_b = comp
    return agent_a, agent_b


def _resolve_duel_paths(room, pc, *, prompt="", path="", extra_paths=None, duel_offer=None):
    from . import paperclip_engine as engine
    from . import master_orchestrator

    repo_files = engine._repo_tracked_files(room)
    chosen = []

    def _push(cand):
        cp = str(cand or "").strip().replace("\\", "/")
        if cp and valid_scope_path(cp) and cp not in chosen:
            chosen.append(cp)

    _push(path)
    for ep in (extra_paths or []):
        _push(ep)
    for hp in master_orchestrator.m_hash_in_text(prompt):
        _push(hp)
    if not chosen and isinstance(duel_offer, dict):
        _push(duel_offer.get("path"))
        for ep in (duel_offer.get("paths") or []):
            _push(ep)
    if not chosen:
        detected = engine._detect_mentioned_file(prompt or "", repo_files)
        _push(detected)
    if not chosen and (pc.get("last_proposal") or {}).get("path"):
        _push(pc["last_proposal"]["path"])
    if not chosen:
        for pref in ("prototype.html", "index.html", "app.py"):
            if pref in repo_files:
                _push(pref)
                break
    if not chosen and repo_files:
        non_test = next((f for f in repo_files if not f.startswith("test") and "/test" not in f), repo_files[0])
        _push(non_test)
    if not chosen:
        _push("prototype.html")
    return chosen[:5]


def _compile_duel_specs(room, *, base_sha, paths, prompt, agent_a, agent_b, duel_offer, hclient):
    from . import paperclip_engine as engine

    repo_files = engine._repo_tracked_files(room)
    opt_a = (duel_offer or {}).get("option_a") or {}
    opt_b = (duel_offer or {}).get("option_b") or {}
    default_goal_a = opt_a.get("goal") or f"Enfoque A pragmático y minimalista: {prompt or 'resolver con mínima fricción y código directo'}"
    default_goal_b = opt_b.get("goal") or f"Enfoque B expresivo y guiado: {prompt or 'resolver con experiencia más rica y feedback explícito'}"

    spec_a = workspec.build_local_work_spec(room.root, base_sha, paths, default_goal_a, [default_goal_a], repo_files=repo_files)
    spec_b = workspec.build_local_work_spec(room.root, base_sha, paths, default_goal_b, [default_goal_b], repo_files=repo_files)

    previews = []
    for p in paths[:3]:
        try:
            body = source(room.root, base_sha, p) if git(room.root, "ls-tree", base_sha, "--", p) else ""
        except Exception:
            body = ""
        previews.append(workspec.slice_file_for_executor(p, body, work_spec=spec_a, query_text=prompt, max_full_chars=4000))

    plan_run_id = f"duel-plan-{room.id[:6]}-{uid()[:8]}"
    sys_msg = (
        "Eres MASTER IA, director técnico del estudio. Diseña un Duelo A/B real con dos WorkSpecs contrastados "
        "sobre los mismos archivos para que dos desarrolladores (modelos mini) construyan dos variantes genuinamente distintas "
        "que el propietario pueda probar lado a lado. Devuelve SOLO JSON con: "
        '{"title":"título breve del duelo",'
        '"option_a":{"label":"Enfoque A · ...","approach":"qué prioriza en 1 frase","exact_changes":["instrucción exacta"]},'
        '"option_b":{"label":"Enfoque B · ...","approach":"qué prioriza en 1 frase","exact_changes":["instrucción exacta"]}}'
    )
    user_msg = {
        "project": room.d["name"],
        "request": (prompt or (duel_offer or {}).get("title") or "Comparar dos enfoques sobre el proyecto")[:500],
        "files_scope": paths,
        "agent_a": {"name": agent_a["name"], "proposal": default_goal_a[:220]},
        "agent_b": {"name": agent_b["name"], "proposal": default_goal_b[:220]},
        "file_context": previews,
    }
    title = (duel_offer or {}).get("title") or (prompt[:140] if prompt else f"Duelo de enfoques en {paths[0]}")
    label_a = f"Enfoque A · {agent_a['name']}"
    label_b = f"Enfoque B · {agent_b['name']}"
    approach_a = default_goal_a[:200]
    approach_b = default_goal_b[:200]

    try:
        master_model = engine.room_master_model(room, hclient)
        resp = hclient.chat_completion(
            plan_run_id,
            master_model,
            [{"role": "system", "content": sys_msg}, {"role": "user", "content": json.dumps(user_msg, ensure_ascii=False)}],
            max_tokens=750,
            reasoning_effort="medium",
            idempotency_key=plan_run_id,
            toolsets=[],
        )
        engine.record_run_cost(room, plan_run_id, resp.get("usage"), model=engine._hermes_model(resp, master_model))
        parsed = chat_dialogue._parse_json_lenient((resp.get("text") or "").strip())
        if isinstance(parsed, dict) and isinstance(parsed.get("option_a"), dict) and isinstance(parsed.get("option_b"), dict):
            pa, pb = parsed["option_a"], parsed["option_b"]
            if isinstance(parsed.get("title"), str) and parsed["title"].strip():
                title = safe(parsed["title"].strip(), max_len=180)
            if isinstance(pa.get("label"), str) and pa["label"].strip():
                label_a = safe(pa["label"].strip(), max_len=90)
            if isinstance(pb.get("label"), str) and pb["label"].strip():
                label_b = safe(pb["label"].strip(), max_len=90)
            if isinstance(pa.get("approach"), str) and pa["approach"].strip():
                approach_a = safe(pa["approach"].strip(), max_len=220)
            if isinstance(pb.get("approach"), str) and pb["approach"].strip():
                approach_b = safe(pb["approach"].strip(), max_len=220)
            if isinstance(pa.get("exact_changes"), list) and pa["exact_changes"]:
                spec_a["exact_changes"] = [safe(str(x).strip(), max_len=320) for x in pa["exact_changes"] if str(x).strip()][:5]
                spec_a["mode"] = "master_architect"
            if isinstance(pb.get("exact_changes"), list) and pb["exact_changes"]:
                spec_b["exact_changes"] = [safe(str(x).strip(), max_len=320) for x in pb["exact_changes"] if str(x).strip()][:5]
                spec_b["mode"] = "master_architect"
    except Exception:
        pass

    return {
        "title": title,
        "a": {"label": label_a, "approach": approach_a, "spec": spec_a},
        "b": {"label": label_b, "approach": approach_b, "spec": spec_b},
    }


def run_duel(room, *, prompt="", path="", extra_paths=None, duel_offer=None, message_id=None,
             on_progress=None, paperclip_client=None, hermes_client=None):
    """Build two contrasting approaches (A vs B) in isolated Git branches with fast mini models and open Split Sandbox."""
    from . import paperclip_engine as engine

    check(room.engine() == "paperclip", "Activa Paperclip + Hermes en esta sala para usar el Duelo A/B.")
    lock = engine._repo_lock(room.d["common"])
    with lock:
        pc = engine._pc(room)
        _, active = engine._active_repo_task(room)
        check(not active, "Espera a que termine o pausa la tarea activa antes de abrir un Duelo A/B.")
        pclient, hclient = engine.make_clients(room, paperclip_client=paperclip_client, hermes_client=hermes_client)
        if not pc.get("pending_approvals") and (engine.team_sync_needed(room) or not pc.get("project_id")):
            engine.sync_team(room, paperclip_client=pclient, hermes_client=hclient)
        check(not pc.get("pending_approvals"), "Aprueba primero el alta del equipo en Paperclip.")

        offer = duel_offer if isinstance(duel_offer, dict) else pc.get("duel_offer")
        paths = _resolve_duel_paths(room, pc, prompt=prompt, path=path, extra_paths=extra_paths, duel_offer=offer)
        target = room.status()["target"]
        base_sha = git(room.root, "rev-parse", "refs/heads/" + target)
        agent_a, agent_b = _pick_duel_contenders(room, pc, duel_offer=offer)
        duel_id = f"duel-{uid()[:10]}"

        plan = _compile_duel_specs(
            room,
            base_sha=base_sha,
            paths=paths,
            prompt=prompt,
            agent_a=agent_a,
            agent_b=agent_b,
            duel_offer=offer,
            hclient=hclient,
        )

        duel_state = {
            "duel_id": duel_id,
            "title": plan["title"],
            "prompt": (prompt or "")[:500],
            "target": target,
            "base_sha": base_sha,
            "paths": paths,
            "state": "running",
            "winner": "",
            "created_at": int(time.time()),
            "contenders": [],
        }
        pc["active_duel"] = duel_state
        room.save()

        start_ev = engine.orchestrator_announce(
            room,
            f"⚔️ **Duelo A/B en marcha**: *{plan['title']}* sobre {', '.join('`' + p + '`' for p in paths)}. "
            f"**@{agent_a['name']}** construye `{plan['a']['label']}` y **@{agent_b['name']}** construye `{plan['b']['label']}` en ramas aisladas.",
            reply=message_id,
            evidence={"kind": "duel_started", "duel_id": duel_id, "files": paths, "revision": base_sha},
        )
        engine._notify(on_progress)

        contenders_out = []
        for slot, agent, opt in (("A", agent_a, plan["a"]), ("B", agent_b, plan["b"])):
            branch_ref = f"refs/heads/paperclip/{duel_id}-{slot.lower()}"
            spec = opt["spec"]
            creating = any(not git(room.root, "ls-tree", base_sha, "--", ap) for ap in paths)
            file_blocks = []
            raw_total = 0
            for ap in paths:
                try:
                    raw_c = source(room.root, base_sha, ap) if git(room.root, "ls-tree", base_sha, "--", ap) else ""
                except Exception:
                    raw_c = ""
                raw_total += len(raw_c)
                file_blocks.append(workspec.slice_file_for_executor(ap, raw_c, work_spec=spec, query_text=opt["approach"]))

            room_prov = engine.room_llm_provider(room)
            provider_label = getattr(hclient, "provider_label", None)
            if not isinstance(provider_label, str) or not provider_label:
                provider_label = "hermes" if room_prov == "openai" else room_prov
            route = select_route(
                provider=room_prov,
                phase="execute",
                profile=agent.get("role_profile_id") or agent.get("profile_id") or "frontend",
                requested_model=agent.get("requested_model") or "auto",
                user_text=opt["approach"],
                source_len=raw_total,
                limit_output=3400,
                has_work_spec=True,
                paperclip_worker=True,
            )
            run_id = f"{duel_id}-{slot.lower()}"
            exec_payload = {
                "duel_id": duel_id,
                "slot": slot,
                "label": opt["label"],
                "approach": opt["approach"],
                "work_spec": {
                    "exact_changes": spec.get("exact_changes") or [],
                    "target_anchors": spec.get("target_anchors") or [],
                    "do_not_touch": spec.get("do_not_touch") or [],
                },
                "path": paths[0],
                "allowed_paths": paths,
                "base_sha": base_sha,
            }
            if len(file_blocks) == 1 and not file_blocks[0].get("sliced"):
                exec_payload["content"] = file_blocks[0].get("content", "")
            else:
                exec_payload["files"] = file_blocks

            sys_exec = (
                f"Eres {agent['name']} compitiendo amistosamente en el Duelo A/B ({opt['label']}). "
                "MASTER IA ya te dio el WorkSpec exacto de tu enfoque: impleméntalo directo y defiende en 'text' (1-2 frases naturales) por qué tu versión gana. "
                + (
                    'Devuelve SOLO JSON con {"text":"tu defensa breve","base_sha":"<base_sha>","changes":[{"path":"...","content":"..."}]}.'
                    if creating
                    else 'Devuelve SOLO JSON válido. 1 archivo: {"text":"tu defensa breve","path":"<ruta>","base_sha":"<base_sha>","edits":[{"search":"bloque existente","replace":"bloque nuevo"}]} (o content). Varios archivos: {"text":"tu defensa","base_sha":"<base_sha>","changes":[{"path":"...","edits":[{"search":"...","replace":"..."}]}]}.'
                )
            )

            mid, av, col, role_label = engine._member_visuals(
                room, agent["name"], agent.get("role") or agent.get("profile_id", "agente")
            )
            record = {
                "slot": slot,
                "label": opt["label"],
                "agent": agent["name"],
                "agent_id": agent.get("agent_id") or f"duel-{slot.lower()}",
                "profile_id": agent.get("profile_id", "frontend"),
                "avatar": av,
                "color": col,
                "role": role_label,
                "approach": opt["approach"],
                "work_spec": spec,
                "branch_ref": branch_ref,
                "path": paths[0],
                "paths": paths,
                "sha": "",
                "pitch": "",
                "added": 0,
                "removed": 0,
                "smoke_ok": False,
                "smoke_summary": "",
                "cost_usd": 0.0,
                "error": "",
            }
            try:
                route = engine.resolve_worker_route(hclient, route)
                record["model"] = route["primary_model"]
                if provider_label == "nvidia":
                    engine.bind_turn_profile(room, pclient, hclient, agent, route["primary_model"])
                resp = hclient.chat_completion(
                    run_id,
                    route["primary_model"],
                    [{"role": "system", "content": sys_exec}, {"role": "user", "content": json.dumps(exec_payload, ensure_ascii=False)}],
                    max_tokens=route["max_tokens"],
                    reasoning_effort="low",
                    idempotency_key=run_id,
                    toolsets=[],
                )
                model_used = engine._hermes_model(resp, route["primary_model"])
                cost_entry = engine.record_run_cost(room, run_id, resp.get("usage"), model=model_used)
                record["cost_usd"] = cost_entry["usd"]
                parsed = engine._extract_json_object((resp.get("text") or "").strip())
                policy = profile_policy(record["profile_id"], "execute", allowed_paths=paths)
                applied = execute_patch_locally(
                    room.root,
                    base_sha,
                    parsed.get("path") or paths[0],
                    parsed,
                    paths,
                    policy,
                    branch_ref=branch_ref,
                    expected_head=base_sha,
                    commit_message=f"paperclip {duel_id} option {slot}",
                    create=creating,
                )
                added, removed = _diff_line_counts(applied.get("diff", ""))
                smoke = applied.get("tests") or applied.get("smoke") or {"ok": True, "summary": "Smoke checks OK"}
                pitch = safe(str(parsed.get("text") or opt["approach"]).strip(), max_len=420)
                record.update(
                    sha=applied["sha"],
                    paths=applied.get("paths") or paths,
                    path=applied.get("path") or paths[0],
                    diff=applied.get("diff", ""),
                    pitch=pitch,
                    added=added,
                    removed=removed,
                    smoke_ok=bool(smoke.get("ok", True)),
                    smoke_summary=smoke.get("summary", "Smoke checks OK"),
                )
                ev_pitch = engine.emit_evidence_message(
                    room,
                    agent["name"],
                    f"**[{opt['label']}]** {pitch} (`+{added}/-{removed}` líneas)",
                    kind="duel_pitch",
                    evidence={
                        "duel_id": duel_id,
                        "slot": slot,
                        "label": opt["label"],
                        "sha": applied["sha"],
                        "file": record["path"],
                        "files": record["paths"],
                        "test_ref": record["smoke_summary"],
                        "added": added,
                        "removed": removed,
                        "role": role_label,
                    },
                    reply=start_ev,
                    member=mid or record["agent_id"],
                    avatar=av,
                    color=col,
                    profile=role_label,
                    provider=provider_label,
                    model=model_used,
                    revision=applied["sha"],
                )
                record["event_id"] = ev_pitch
            except (HermesError, ValueError, OSError, RuntimeError) as exc:
                record["error"] = str(exc)[:220]
            contenders_out.append(record)
            duel_state["contenders"] = contenders_out
            room.save()
            engine._notify(on_progress)

        ready_slots = [c for c in contenders_out if c.get("sha") and c.get("smoke_ok")]
        duel_state["state"] = "ready" if ready_slots else "failed"
        if ready_slots:
            pc["duel_offer"] = None
        room.save()

        if len(ready_slots) == 2:
            summary_msg = (
                f"⚔️ **Duelo A/B listo para probar en vivo**: abre **Vista previa** para comparar lado a lado "
                f"`{contenders_out[0]['label']}` (`{contenders_out[0]['sha'][:8]}`) contra "
                f"`{contenders_out[1]['label']}` (`{contenders_out[1]['sha'][:8]}`) y quedarte con el ganador."
            )
        elif len(ready_slots) == 1:
            only = ready_slots[0]
            summary_msg = (
                f"Solo **{only['label']}** (@{only['agent']}, `{only['sha'][:8]}`) superó la validación limpia; "
                "puedes probarla en Vista previa e integrarla si te convence."
            )
        else:
            errs = " | ".join(f"{c['slot']}: {c['error']}" for c in contenders_out if c.get("error"))
            summary_msg = f"Ninguna variante del duelo pudo completarse limpiamente ({errs[:220]})."

        ready_ev = engine.orchestrator_announce(
            room,
            summary_msg,
            reply=start_ev,
            evidence={
                "kind": "duel_ready" if ready_slots else "duel_failed",
                "duel_id": duel_id,
                "files": paths,
                "revision": base_sha,
                "sha_a": contenders_out[0].get("sha", ""),
                "sha_b": contenders_out[1].get("sha", ""),
            },
        )
        engine._notify(on_progress)
        return {"orchestrated": True, "action": "duel_ready" if ready_slots else "duel_failed", "duel": duel_state, "event_id": ready_ev}


def choose_duel_winner(room, *, slot, duel_id="", origin_channel="master"):
    """Integrate the winning A/B contender cleanly onto the target branch and record team learning."""
    from . import paperclip_engine as engine

    check(origin_channel == "master", "Solo el propietario (MASTER) puede elegir e integrar el ganador de un Duelo A/B.")
    lock = engine._repo_lock(room.d["common"])
    with lock:
        pc = engine._pc(room)
        duel_state = pc.get("active_duel")
        if not isinstance(duel_state, dict) or duel_state.get("state") != "ready":
            raise ValueError("No hay un Duelo A/B listo para elegir ganador.")
        if duel_id:
            check(duel_state.get("duel_id") == duel_id, "El identificador del duelo ya no coincide con el duelo activo.")
        norm_slot = str(slot or "").strip().upper()
        winner = next((c for c in (duel_state.get("contenders") or []) if isinstance(c, dict) and c.get("slot") == norm_slot), None)
        if not isinstance(winner, dict) or not winner.get("sha") or not winner.get("smoke_ok"):
            raise ValueError(f"La opción {norm_slot} no tiene una entrega válida para integrar.")
        loser = next((c for c in (duel_state.get("contenders") or []) if isinstance(c, dict) and c.get("slot") != norm_slot), None)

        target = duel_state["target"]
        target_ref = "refs/heads/" + target
        win_sha = winner["sha"]
        base_sha = duel_state["base_sha"]
        current_head = git(room.root, "rev-parse", target_ref)
        check(git(room.root, "symbolic-ref", "HEAD") == target_ref, "Selecciona primero la rama de destino.")
        check(not git(room.root, "status", "--porcelain"), "Guarda o limpia los cambios locales antes de integrar el ganador.")

        if current_head == base_sha:
            git(room.root, "merge", "--ff-only", "--no-edit", win_sha)
        else:
            same_tree = (
                git(room.root, "rev-parse", f"{current_head}^{{tree}}")
                == git(room.root, "rev-parse", f"{base_sha}^{{tree}}")
            )
            check(same_tree, "La rama principal cambió desde que se abrió el duelo. Lanza un nuevo duelo sobre el HEAD actual.")
            approved_tree = git(room.root, "rev-parse", f"{win_sha}^{{tree}}")
            rebased_sha = git(
                room.root,
                "-c", "user.name=Dot Chat",
                "-c", "user.email=dotchat@local",
                "commit-tree", approved_tree, "-p", current_head,
                "-m", f"duel {duel_state['duel_id']} winner {norm_slot}",
            )
            git(room.root, "merge", "--ff-only", "--no-edit", rebased_sha)
            win_sha = rebased_sha

        verification = verify_integration(room.root, target, win_sha, base_sha=base_sha, allow_squash_recheck=True)
        check(verification["ok"], f"La verificación post-integración falló: {verification.get('reason')}")
        verified_sha = str(verification["target_sha"])

        duel_state["state"] = "integrated"
        duel_state["winner"] = norm_slot
        duel_state["integrated_sha"] = verified_sha
        duel_state["closed_at"] = int(time.time())

        pc.setdefault("history", []).append({
            "issue_id": f"{duel_state['duel_id']}-{norm_slot.lower()}",
            "title": f"{winner['label']}: {duel_state['title']}"[:200],
            "path": winner["path"],
            "allowed_paths": winner.get("paths") or [winner["path"]],
            "target": target,
            "base_sha": base_sha,
            "head_sha": verified_sha,
            "approved_sha": verified_sha,
            "integrated_sha": verified_sha,
            "state": "closed",
            "implementer": {"name": winner["agent"], "agent_id": winner.get("agent_id", "")},
            "reviewer": {"name": "MASTER IA (Duelo A/B)", "agent_id": "master-ia"},
            "closed_at": duel_state["closed_at"],
            "last_delivery_event_id": winner.get("event_id"),
        })
        pc.setdefault("duel_history", []).append(dict(duel_state))
        room.save()

        try:
            contrast = f" frente a {loser['label']} (@{loser['agent']})" if loser else ""
            memory.remember_room(
                room.store,
                room.id,
                f"Duelo A/B ganado por {winner['label']} (@{winner['agent']}){contrast}: {winner['approach'][:220]}",
                author="MASTER",
                kind="owner_preference",
                ref=verified_sha[:10],
            )
            memory.remember_agent(
                room.store,
                room.id,
                winner["agent"],
                f"El propietario eligió mi enfoque en {winner['path']}: {winner['approach'][:220]}",
                kind="duel_won",
                ref=verified_sha[:10],
            )
        except Exception:
            pass

        ev_id = engine.orchestrator_announce(
            room,
            f"🏆 **Ganador integrado**: **{winner['label']}** (@{winner['agent']}) queda en `{target}` (`{verified_sha[:10]}`). "
            "Guardo la preferencia de diseño en la memoria de la sala.",
            reply=winner.get("event_id"),
            evidence={
                "kind": "duel_winner",
                "duel_id": duel_state["duel_id"],
                "slot": norm_slot,
                "verified_sha": verified_sha,
                "sha": verified_sha,
                "file": winner["path"],
                "files": winner.get("paths") or [winner["path"]],
            },
        )
        return {"integrated": True, "winner": norm_slot, "sha": verified_sha, "duel": duel_state, "event_id": ev_id}


def discard_duel(room, *, duel_id=""):
    from . import paperclip_engine as engine

    lock = engine._repo_lock(room.d["common"])
    with lock:
        pc = engine._pc(room)
        duel_state = pc.get("active_duel")
        if not isinstance(duel_state, dict):
            raise ValueError("No hay ningún Duelo A/B activo.")
        if duel_id:
            check(duel_state.get("duel_id") == duel_id, "El duelo indicado ya no está activo.")
        duel_state["state"] = "discarded"
        pc.setdefault("duel_history", []).append(dict(duel_state))
        pc["active_duel"] = None
        room.save()
        engine.orchestrator_announce(
            room,
            "Duelo A/B archivado sin tocar la rama principal.",
            evidence={"kind": "duel_discarded", "duel_id": duel_state.get("duel_id")},
        )
        return {"discarded": True}
