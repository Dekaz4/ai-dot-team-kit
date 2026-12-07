"""Interfaz local para el Dot personal. No necesita navegador ni servidor HTTP."""
import argparse
import json
import sqlite3
import sys

from dotchat.dot_link import run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sala", help="Identificador del canal si hay varias salas activas")
    parser.add_argument("--id", dest="request_id", default="", help="Identificador idempotente del encargo")
    parser.add_argument("accion", choices=("estado", "revisar", "mensaje", "preguntar", "debate", "buscar", "encargar"))
    parser.add_argument("texto", nargs="?", default="")
    args = parser.parse_args()
    try:
        result = run(args.accion, args.texto, args.sala, request_id=args.request_id)
    except FileExistsError:
        result = {"error": "Ya hay una indicación pendiente. No se ha sustituido."}
    except (OSError, sqlite3.Error, KeyError, TypeError, RecursionError):
        result = {"error": "No se ha podido consultar el canal. Comprueba su activación en Dot Chat."}
    except ValueError as exc:
        result = {"error": str(exc)[:240]}
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False) + "\n").encode("utf8"))
    return int("error" in result)


if __name__ == "__main__":
    raise SystemExit(main())
