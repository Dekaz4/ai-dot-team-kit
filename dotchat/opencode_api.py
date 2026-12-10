"""Local MASTER controls for the optional Paperclip executor."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from uuid import uuid4

from . import opencode_executor, opencode_settings
from .paperclip_engine import _repo_lock


def handle(room, body):
    if room.engine() != "paperclip":
        raise ValueError("Selecciona una sala Paperclip para configurar OpenCode.")
    action = body.get("action")
    if action == "save":
        return {"settings": opencode_settings.configure(room, body)}
    with _repo_lock(room.d["common"]):
        settings = opencode_settings.public_settings(room)
        if action == "get":
            return {"settings": settings}
        if action not in ("health", "probe"):
            raise ValueError("Acción de OpenCode desconocida.")
        binary = opencode_settings.validate_binary_path(body.get("binary_path", settings["binary_path"]))
        if action == "probe":
            model = opencode_settings.validate_model(body.get("model", settings["model"]))
            key = body.get("api_key") or opencode_settings.nvidia_key(room.store)
            if not isinstance(key, str) or not key or len(key) > 4096 or any(c.isspace() for c in key):
                raise ValueError("Introduce una clave de NVIDIA Build válida para probar el modelo.")
    if action == "health":
        return opencode_executor.health(binary)
    return _synthetic_probe(binary, model, key)


def _synthetic_probe(binary, model, key):
    """The probe can never attach to a user's repository or existing session."""
    try:
        with TemporaryDirectory(prefix="dotchat-opencode-probe-") as directory:
            response = opencode_executor.run_execute(
                run_id="probe-" + uuid4().hex, binary_path=binary, model=model, api_key=key,
                timeout_seconds=30, session_dir=Path(directory), session_id=None,
                files={"probe.txt": "A"}, prompt="Cambia el contenido de probe.txt de A a B, sin salto de línea.",
                cancel_event=Event(),
            )
        if response.get("changes") == [{"path": "probe.txt", "content": "B"}]:
            return {"ok": True, "detail": "OpenCode y NVIDIA Build completaron el cambio de prueba con el modelo elegido."}
        return {"ok": False, "detail": "El modelo respondió, pero no completó el cambio de prueba."}
    except opencode_executor.ExecutorError as exc:
        reason = {
            "quota": "Se alcanzó la cuota del proveedor.",
            "rate_limit": "El proveedor limitó la frecuencia de llamadas.",
            "timeout": "Se agotó el tiempo de la prueba.",
            "auth": "NVIDIA Build rechazó la credencial.",
        }.get(exc.kind, "Comprueba el binario, el identificador de modelo y la conexión.")
        return {"ok": False, "detail": "Falló la prueba de OpenCode. " + reason}
