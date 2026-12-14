"""Crea el motor portátil en la carpeta del proyecto solo con la biblioteca estándar."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parent
with ZipFile(root / "dotkit.pyz", "w", compression=ZIP_DEFLATED) as z:
    z.write(root / "dot.py", "__main__.py")
    for path in sorted((root / "dotkit").glob("*.py")):
        z.write(path, path.relative_to(root).as_posix())
    z.write(root / "dotkit" / "canvas_probe.js", "dotkit/canvas_probe.js")
