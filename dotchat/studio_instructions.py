"""Translate a free-form owner message into one action in the current room."""
from . import automation, dialogue_runner, master_orchestrator, opencode_settings, paperclip_engine as engine


def available(room, text, message_id):
    """Offer the coordinator an idle room, never a competing turn or an approval."""
    from . import studio_handoff
    pc = room.d.get("paperclip") or {}
    chain = pc.get("auto_chain") or {}
    if (not message_id or room.engine() != "paperclip" or not automation.delegated(room)
            or room.d.get("blocked") or chain.get("finishing")
            or (chain.get("active") and not studio_handoff.continuing_product(room))
            or master_orchestrator.m_hash_in_text(text)
            or any(pc.get(k) for k in ("active_task", "chat_run", "specialist_run", "pending_requests",
                                       "pending_approvals", "studio_submission"))
            or (pc.get("last_proposal") or {}).get("important")
            or dialogue_runner.pending_review(room) or master_orchestrator.direct_agent(room, text, message_id)
            or master_orchestrator.release_status(room).get("state") in ("incomplete", "final_polish", "draining", "blocked")):
        return False
    return True


def respond(room, *, text, message_id, origin_channel, request_id, on_progress=None, on_delta=None,
            first=False, allow_auto_execute=True):
    """An interpretation can only delegate to a validated local workflow, never supply code or a path."""
    from . import studio_intent

    pc = room.d["paperclip"]
    rejected = master_orchestrator.check_commit_target(room, text, message_id)
    if rejected:
        return rejected
    epoch = pc.get("control_epoch", 0)
    scope = opencode_settings.session_scope(room)
    if not available(room, text, message_id):
        return {"action": "unavailable"}
    decision = studio_intent.decide(room, text=text, message_id=message_id, origin_channel=origin_channel,
                                    on_progress=on_progress)
    action = decision["action"]
    if (decision.get("duplicate") or epoch != pc.get("control_epoch", 0) or scope != opencode_settings.session_scope(room)
            or not available(room, text, message_id)):
        return {"action": "skipped"}
    writable = allow_auto_execute is not False and not master_orchestrator.forbids_commit(text)
    if action == "build" and first and writable:
        return decision
    if action == "status":
        return engine.orchestrate_from_chat(room, text="estado", message_id=message_id, origin_channel=origin_channel)
    if action in ("discuss", "review"):
        mode = "review" if action == "review" and writable and not first else "discuss"
        engine.handle_chat_message(
            room, text=text, author="Dekaz" if origin_channel == "dekaz" else "MASTER", origin_channel=origin_channel,
            message_id=message_id, request_id=request_id, team_discussion=True, team_action=mode,
            expected_revision=decision.get("revision"), allow_auto_execute=mode == "review",
            on_progress=on_progress, on_delta=on_delta)
        return {"action": mode}
    if action == "chat":
        engine.reply_as_master(room, text=text, message_id=message_id, on_progress=on_progress, on_delta=on_delta)
        return {"action": "chat"}
    answer = decision.get("text") if action in ("answer", "clarify") else ""
    if not answer:
        answer = "Necesito concretar el alcance de esta petición antes de hacer cambios."
        action = "clarify"
    engine.orchestrator_announce(
        room, answer, reply=message_id, key=f"studio-intent-reply-{room.id}-{message_id}",
        evidence=dict(kind="studio_intent", action=action, run_id=decision.get("run_id"), revision=decision.get("revision")))
    return {"action": action, "text": answer}
