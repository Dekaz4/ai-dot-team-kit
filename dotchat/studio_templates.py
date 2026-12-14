"""Local product starters. Only bundled, known templates run in acceptance checks."""
from html import escape
from importlib.resources import files
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unicodedata

from dotkit.canvas_game import browser_path, check_game

SCAFFOLD_NEXT_STEP = "Prepara el primer hito en esta sala. Si hace falta un permiso, podrás revisarlo aquí."


def fold(text):
    return " ".join(unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower().split())


def kind_for(objective):
    text = fold(objective)
    if re.search(r"\b(?:movil|android|ios|iphone|swift|kotlin|flutter|escritorio|electron|macos|unity|godot)\b", text):
        return "scaffold"
    if re.search(r"\b(?:juego|videojuego|simulador|game)\b", text):
        return "game" if re.search(r"\b(?:coches?|carreras?|autos?|carros?|conducir|conduccion|cars?|racing)\b", text) else "scaffold"
    if re.search(r"\b(?:cli|script|automatizacion|consola|terminal)\b", text):
        return "cli"
    if re.search(r"\b(?:facturas?|facturar|facturacion)\b", text):
        return "invoice"
    if re.search(r"\b(?:web|pagina|sitio|landing|portfolio|portafolio)\b", text):
        return "web"
    return "scaffold"


# This test travels with the app, and runs unchanged on a new local database.
_INVOICE_TEST = '''"""Run with python -I -B test_app.py."""
from contextlib import contextmanager, closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler

sys.path.insert(0, str(Path(__file__).parent))
from app import make_server


@contextmanager
def serve(path):
    with make_server(path) as server:
        thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
        thread.start()
        try:
            yield server.url
        finally:
            server.shutdown()
            thread.join()


class InvoiceTest(unittest.TestCase):
    def test_create_and_reopen(self):
        client = build_opener(ProxyHandler({}))
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / "facturas.sqlite"
            with serve(database) as url:
                with client.open(url, timeout=3) as page:
                    self.assertIn('name="client"', page.read().decode())
                data = urlencode(dict(client="Ana & Sol", description=["Bolsa", "Caja"],
                                      price=["0,10", "0.20"], units=[1, 2]), doseq=True).encode()
                with client.open(url + "guardar", data, timeout=3) as page:
                    self.assertEqual(page.url, url + "1")
                    self.assertIn("0,50 €", page.read().decode())
            with serve(database) as url:
                with client.open(url, timeout=3) as page:
                    self.assertIn('href="' + urlsplit(url).path + '1"', page.read().decode())
                with client.open(url + "1", timeout=3) as page:
                    html = page.read().decode()
                    for text in ("Ana &amp; Sol", "Bolsa", "Caja", "0,50 €"):
                        self.assertIn(text, html)
            with closing(sqlite3.connect(database)) as conn:
                self.assertEqual(conn.execute("SELECT units,cents FROM items ORDER BY rowid").fetchall(),
                                 [(1, 10), (2, 20)])


if __name__ == "__main__":
    unittest.main()
'''

_CLI = '''"""Inventario de archivos locales. No modifica la carpeta ni sigue enlaces."""
from argparse import ArgumentParser
import json
from pathlib import Path


def inventory(folder):
    return [{"name": p.name, "bytes": p.stat().st_size}
            for p in sorted(folder.iterdir(), key=lambda p: p.name)
            if not p.is_symlink() and p.is_file()]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="Carpeta que se va a inspeccionar")
    args = parser.parse_args()
    try:
        print(json.dumps(inventory(args.folder)))
    except OSError:
        parser.error("No puedo leer la carpeta indicada.")
'''

_WEB = """<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title><style>
* { box-sizing:border-box }
body { margin:0; background:#faf6eb; color:#152e23; font:17px/1.6 system-ui,sans-serif }
header,main,footer { margin:auto; width:min(91%,1100px) }
header,footer { display:flex; align-items:center; justify-content:space-between; padding:24px 0 }
header { border-bottom:1px solid #adbcb0 }
a { color:inherit }
section { padding:clamp(36px,8vw,94px) 0 }
#inicio { display:grid; grid-template-columns:1.55fr 1fr; gap:5%; align-items:center }
h1 { margin:.4em 0; font:normal clamp(48px,7vw,100px)/1 Georgia,serif; letter-spacing:-.05em; overflow-wrap:anywhere }
mark { font-weight:700; font-size:.73rem; letter-spacing:.14em; background:#f6cb73; padding:5px 10px }
.cta { display:inline-block; padding:13px 22px; background:#194a35; color:white; border-radius:40px; text-decoration:none }
.cta:hover { background:#126445 }
svg { width:100%; display:block }
#proyecto { border-block:1px solid #adbcb0 }
summary { font:normal clamp(24px,4vw,48px) Georgia,serif; cursor:pointer }
details p { max-width:55ch; overflow-wrap:anywhere }
@media (max-width:680px) { #inicio {grid-template-columns:1fr} svg {width:75%; margin:0 auto 30px} }
</style></head>
<body><header><strong>__TITLE__</strong><a href="#proyecto">El proyecto</a></header>
<main><section id="inicio"><div><mark>EN DESARROLLO</mark><h1>__TITLE__</h1>
<a class="cta" href="#proyecto">Descubrir el proyecto ↓</a></div>
<svg viewBox="0 0 360 400" aria-hidden="true">
<defs><clipPath id="window"><path d="M0 400 V180 A180 180 0 0 1 360 180 V400 Z"/></clipPath></defs>
<g clip-path="url(#window)"><rect width="360" height="400" fill="#cedfd4"/><circle cx="185" cy="145" r="80" fill="#e97645"/>
<path d="M0 180 Q160 260 360 146 V400 H0" fill="#c6c56e"/>
<path d="M0 212 Q160 163 360 350 V400 H0" fill="#507f57"/>
<path d="M0 400 Q155 255 360 257 V400" fill="#194a35"/></g></svg>
</section><section id="proyecto"><details open><summary>Qué estamos creando</summary>
<p>__DESCRIPTION__</p></details></section></main>
<footer><span>__TITLE__</span><a href="#inicio">Volver arriba ↑</a></footer></body></html>
"""


def _subject(objective):
    # The static page is a draft. Do not copy the full private chat prompt into it.
    match = re.search(r'\b(?:para|sobre|llamad[ao]|de)\s+([^.;!?\n]{2,56})', objective, re.I)
    return match.group(1).strip().capitalize() if match else "Nuevo proyecto"


def _scaffold_tools(objective):
    text = fold(objective)
    tools = []
    for pattern, binary in [(r"\b(?:movil|android|kotlin)\b", "adb"), (r"\b(?:ios|iphone|swift)\b", "xcodebuild"),
                            (r"\bflutter\b", "flutter"), (r"\bgodot\b", "godot"), (r"\bunity\b", "unity"),
                            (r"\b(?:electron|node|react)\b", "node")]:
        if re.search(pattern, text):
            tools.append(binary + (" detectado" if shutil.which(binary) else " sin detectar"))
    return tools


def starter(objective):
    """Describe only the bounded initial delivery. Never certify the whole user request."""
    kind = kind_for(objective)
    tools = ["Git"]
    browser = browser_path() if kind in ("web", "game") else None
    if kind in ("web", "game"):
        tools.append(Path(browser).name if browser else "Chromium pendiente")
    if kind in ("cli", "invoice"):
        tools.append("Python " + sys.version.split()[0])
    if kind == "invoice":
        tools.append("SQLite " + sqlite3.sqlite_version)
        title, artifact, mode = "Facturas", "app.py", "app"
        run = "python -I -B app.py"
        criteria = ["Guardar un cliente y una factura con varios conceptos.",
                    "Conservar el importe en céntimos y recuperar la factura al reiniciar."]
        instructions = ("Abre la dirección de bucle local que imprime el comando. Los datos se guardan en "
                        "facturas.sqlite, fuera del historial de Git. Prueba con python -I -B test_app.py.")
        content = {"app.py": files("dotchat").joinpath("studio_invoices.py").read_text(encoding="utf-8"),
                   "test_app.py": _INVOICE_TEST,
                   ".gitignore": "__pycache__/\nfacturas.sqlite*\n"}
    elif kind == "cli":
        title, artifact, mode = "Automatización", "report.py", "command"
        run = "python -I -B report.py ."
        criteria = ["Inventariar nombres y tamaños de los archivos de una carpeta sin modificarla.",
                    "Producir JSON estable al repetir la consulta y detectar una ruta inexistente."]
        instructions = "Sustituye el punto final por la carpeta de entrada. La salida contiene un inventario JSON."
        content = {artifact: _CLI}
    elif kind == "web":
        title, artifact, mode = "Página web", "index.html", "preview"
        run = ""
        criteria = ["Navegar de la portada a la presentación y desplegar su contenido."]
        instructions = "Abre index.html en la vista previa local. Revisa los textos antes de publicarla."
        subject = escape(_subject(objective))
        html = _WEB.replace("__TITLE__", subject).replace("__DESCRIPTION__", "Primera versión de " + subject + ".")
        content = {artifact: html}
    elif kind == "game":
        title, artifact, mode = "Juego de coches", "index.html", "preview"
        run = ""
        criteria = ["Conducir con el teclado en una pista.", "Comprobar el movimiento y reiniciar la partida."]
        instructions = "Abre index.html en la vista previa. Usa las flechas o WASD para conducir y R para reiniciar."
        content = {artifact: (Path(__file__).resolve().parents[1] / "examples/juego-coches.html").read_text(encoding="utf-8")}
    else:
        title, artifact, mode = _subject(objective), "README.md", "none"
        tools.extend(_scaffold_tools(objective))
        run = ""
        criteria = ["Construir y comprobar el flujo principal en la plataforma solicitada."]
        instructions = SCAFFOLD_NEXT_STEP
        content = {}
    content["README.md"] = (f"# {title}\n\n## Primera entrega\n\n" + "".join("- " + c + "\n" for c in criteria)
                            + ("\n    " + run + "\n" if run else "") + "\n" + instructions + "\n")
    spec = dict(title=title, kind=kind, artifact=artifact, criteria=criteria, tools=tools, open_mode=mode,
                run_command=run, paths=[key for key in content if not key.startswith(".")],
                next_step=instructions)
    return spec, content


def _run(folder, argv):
    allowed = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "PATHEXT", "LANG", "LC_ALL", "HOME", "USERPROFILE",
               "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "TEMP", "TMP",
               "TMPDIR", "XDG_RUNTIME_DIR"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    return subprocess.run(argv, cwd=folder, env=env, input=b"", capture_output=True, timeout=15,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _test_python(folder, spec, content):
    # Execute a fresh copy from memory instead of trusting paths in the target project.
    for name, text in content.items():
        if name.endswith(".py"):
            (folder / name).write_bytes(text.encode())
    python = [sys.executable, "-I", "-B"]
    if spec["kind"] == "invoice":
        proc = _run(folder, [*python, "test_app.py"])
        if proc.returncode or b"Ran 1 test" not in proc.stderr:
            return dict(ok=False, summary="No se pudo comprobar el guardado y la reapertura. Ejecuta python -I -B test_app.py.")
        return dict(ok=True, summary="La prueba guardó una factura de dos conceptos por HTTP y recuperó 0,50 € de SQLite al reiniciar el servidor de prueba.")
    sample = folder / "sample"
    sample.mkdir()
    (sample / "prueba.txt").write_bytes(b"abc")
    run = [*python, "report.py"]
    first = _run(folder, [*run, "sample"])
    second = _run(folder, [*run, "sample"])
    error = _run(folder, [*run, "missing"])
    if (first.returncode or second.returncode or first.stdout != second.stdout
            or json.loads(first.stdout) != [{"name": "prueba.txt", "bytes": 3}]
            or not error.returncode or b"No puedo leer" not in error.stderr
            or (sample / "prueba.txt").read_bytes() != b"abc"):
        return dict(ok=False, summary="Queda pendiente comprobar la salida del inventario y los errores.")
    return dict(ok=True, summary="Dos ejecuciones devolvieron el mismo inventario JSON y la ruta inexistente produjo un error.")


def _browser_check(folder, html, probe):
    """Run a local fixture with a disposable browser profile, never a project URL."""
    browser = browser_path()
    if not browser:
        return False
    page = folder / "check.html"
    page.write_bytes(html.replace("</html>", probe + "</html>").encode())
    result = _run(folder, [browser, "--headless", "--disable-gpu", "--no-first-run", "--disable-extensions",
                           "--disable-background-networking", "--disable-sync", "--proxy-server=http://127.0.0.1:9",
                           "--user-data-dir=" + str(folder / "profile"), "--dump-dom", page.as_uri()])
    return not result.returncode and b'<body data-tested="yes">' in result.stdout


def _test_web(folder, html):
    if not browser_path():
        return dict(ok=False, summary="Falta Chromium, Edge o Chrome para comprobar la navegación.")
    probe = """<script>
        document.querySelector('.cta').click();
        const panel = document.querySelector(':target details') || document.querySelector('#proyecto details');
        const open = panel.open;
        panel.querySelector('summary').click();
        if (open && !panel.open && location.hash === '#proyecto') {
          panel.querySelector('summary').click();
          if (panel.open && panel.getBoundingClientRect().height > 0) document.body.dataset.tested = 'yes';
        }
    </script>"""
    if not _browser_check(folder, html, probe):
        return dict(ok=False, summary="El navegador no confirmó la navegación y el contenido desplegable.")
    return dict(ok=True, summary="El navegador abrió la página, siguió el enlace y cerró y abrió la sección del proyecto.")


def verify_starter(spec, content):
    kind = spec["kind"]
    if kind == "scaffold":
        return dict(ok=False, summary="Proyecto inicializado. Aún no hay un producto ejecutable.")
    try:
        if kind == "game":
            return check_game(content["index.html"], goal="Juego de coches")
        with tempfile.TemporaryDirectory(prefix="dotchat-check-", ignore_cleanup_errors=True) as temp:
            folder = Path(temp)
            if kind == "web":
                return _test_web(folder, content["index.html"])
            return _test_python(folder, spec, content)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return dict(ok=False, summary="La prueba local de la plantilla no se completó. Queda pendiente de verificar.")
