"""Piloto íntegramente desechable y sin red. Las identidades de prueba son simuladas."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from dotkit.cli import dispatch


def git(repo, *args):
    # Evitar bloqueos indefinidos al invocar git: fijar timeout razonable.
    # Si se requiere más tiempo en entornos concretos, ajustar este valor o exponerlo como parámetro.
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=Demo",
                           "-c", "user.email=demo@localhost", "-c", "commit.gpgsign=false",
                           "-c", "core.hooksPath=" + (repo / ".git" / "empty-hooks").as_posix(),
                           *args], capture_output=True, check=True, timeout=15).stdout.decode("utf-8").strip()


def fixture(repo):
    git(repo, "init", "-b", "main", "-q")
    (repo / "api.py").write_text("def quantity(n):\n    return n\n", encoding="utf-8", newline="\n")
    (repo / "README.md").write_text(
        "# Importador\n\nObjetivo de la API: rechazar cantidades negativas y admitir el cero.\n"
        "Antes de optimizar se debe medir la carga de 10 000 filas.\n", encoding="utf-8", newline="\n")
    git(repo, "add", "api.py", "README.md")
    git(repo, "commit", "-qm", "Base del ejemplo")
    req = json.loads((Path(__file__).parent / "examples" / "alta.json").read_text(encoding="utf-8"))
    req["brief"]["commit"] = dispatch(repo, "inspect", target="main")["commit"]
    return req


def demo(repo):
    req = fixture(repo)
    preview = dispatch(repo, "propose", req)
    result = dispatch(repo, "adopt", req)
    if not dispatch(repo, "adopt", deepcopy(req))["duplicate"]:
        raise RuntimeError("Se repitió el alta")
    trace = []
    actors = dict(define="coordinacion", execute="desarrollo", verify="revision-independiente", close="coordinacion")
    for index in range(4):
        task = result["task"]
        phase, profile = task["phase"], task["owner"]
        run = f"demo-{index}"
        claim = dispatch(repo, "step", dict(op=run+"-inicio", action="claim", task=task["id"],
                                           phase=phase, profile=profile, actor=actors[phase], run=run))
        trace.append(dict(phase=phase, owner=profile, actor=actors[phase]))
        finish = dict(op=run+"-fin", action="finish", task=task["id"], token=claim["token"], run=run)
        if phase == "define":
            finish.update(evidence="Criterios confirmados para -1, 0 y 3. Se conserva quantity(n).")
        elif phase == "execute":
            git(repo, "switch", "-qc", "demo/ped-1")
            (repo / "api.py").write_text(
                "def quantity(n):\n    if n < 0:\n        raise ValueError('cantidad negativa')\n    return n\n",
                encoding="utf-8")
            git(repo, "add", "api.py")
            git(repo, "commit", "-qm", "Validar cantidades negativas")
            finish.update(evidence="Modificada quantity(n) en api.py", sha=git(repo, "rev-parse", "HEAD"))
        elif phase == "verify":
            if git(repo, "rev-parse", "HEAD") != task["head"]:
                raise RuntimeError("La versión de la prueba no coincide")
            # Ejecutar exclusivamente el pequeño ejemplo que se acaba de generar aquí.
            subprocess.run([sys.executable, "-I", "-B", "-c",
                            "import runpy\nq=runpy.run_path('api.py')['quantity']\n"
                            "assert q(0)==0 and q(3)==3\ntry: q(-1)\nexcept ValueError: pass\n"
                            "else: raise AssertionError('falta validación')"], cwd=repo, check=True, timeout=15)
            finish.update(evidence="Pruebas de -1, 0 y 3 superadas en un proceso independiente.",
                          sha=task["head"], decision="approve")
        else:
            git(repo, "switch", "-q", "main")
            git(repo, "merge", "--ff-only", "demo/ped-1")
            finish.update(evidence="Integración de prueba mediante avance rápido en main.")
        result = dispatch(repo, "step", finish)
        if not dispatch(repo, "step", finish)["duplicate"]:
            raise RuntimeError("La entrega se duplicó")
    checked = dispatch(repo, "validate")
    if checked["closed"] != 1 or checked["task"] is not None:
        raise RuntimeError("La mejora no se cerró")
    return dict(example="Simulación temporal. No se han creado Dots.", team=preview["team"],
                turns=trace, valid=checked["valid"], closure=checked["last_closure"])


if __name__ == "__main__":
    try:
        with TemporaryDirectory(prefix="dotkit-demo-") as directory:
            print(json.dumps(demo(Path(directory)), indent=2))
    except subprocess.TimeoutExpired as exc:
        sys.exit(f"La demo superó el límite de {exc.timeout:g} segundos al esperar a un proceso externo.")
