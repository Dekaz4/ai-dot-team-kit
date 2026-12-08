"""Product discovery is not a code review. Keep ideas structured and explicitly selectable."""
import re
import unicodedata

from .chat_dialogue import _parse_json_lenient
from .store import safe


def _plain(text):
    return unicodedata.normalize("NFKD", text.casefold()).encode("ascii", "ignore").decode()


def requested(text):
    line = _plain(text)
    if re.search(r"\b(?:mejorar|revisar|arreglar|corregir)\s+(?:mi|esta|este|el) (?:repositorio|repo|codigo|proyecto|readme)\b", line):
        return False
    return bool(re.search(r"\b(?:dame|danos|des|dadme|propone?(?:me)?|sugiere(?:me)?|quiero|necesito|busco|busca|buscad|pido)\b"
                          r"[^.?!]{0,65}\bideas\b|\blluvia de ideas\b|\b(?:crear|creemos|desarrollar|inventar|idear)\b"
                          r"[^.?!]{0,45}\b(?:app|aplicacion|programa|software)\b[^.?!]{0,35}"
                          r"\b(?:revolucionari[oa]|innovador[ao]?|original|diferente)\b", line))


def clarification(text):
    return bool(re.fullmatch(r"\s*(?:y\s+)?(?:entonces\s+)?(?:que\s+(?:quieres|necesitas|esperas)\s+que\s+te\s+diga|que\s+(?:quieres|necesitas)\s+(?:de mi|saber)|que\s+te\s+digo|que\s+opcion\s+tengo\s+que\s+elegir)\s*[?!.]*\s*",
                             _plain(text).strip(" ¿¡")))


def delegate_choice(text):
    line = " ".join(_plain(text).strip(" ¡¿!.").split())
    if "?" in line or re.search(r"\b(?:no|evita|sin)\b", line):
        return False
    line = re.sub(r"^@?master[_ -]?ia[:,]?\s+", "", line)
    return bool(re.fullmatch(r"(?:elige(?: tu)? (?:la que (?:quieras|prefieras|veas mejor|consideres mejor)|"
                             r"(?:una|la mejor|la mas viable)(?: de las ideas)?)|elige tu|decide(?:lo)? tu|"
                             r"escoge(?: tu)? (?:la que quieras|la mejor|una)|(?:te )?dejo (?:que elijas|la decision)|"
                             r"lo dejo en tus manos)(?:\s+(?:y sigue|y avanza|y haz el prototipo|por favor))?", line))


def advance_after_search(text):
    line = " ".join(_plain(text).strip(" ¡!.").split())
    return bool(re.fullmatch(r"busca(?:d)? (?:nuevas )?mejoras(?: en (?:este|el) proyecto)?", line))


def parse_decision(text, count):
    result = _parse_json_lenient(text) or {}
    choice = result.get("choice")
    why = result.get("why")
    if type(choice) is not int or not 1 <= choice <= count or not isinstance(why, str):
        return None
    try:
        return choice, safe(" ".join(why.split())[:260], max_len=260)
    except ValueError:
        return None


def selection(text, current=None, *, waiting=False):
    line = _plain(text).strip()
    if "?" in line or re.search(r"\b(?:no|evita)\b", line):
        return None
    digit = re.fullmatch(r"(?:la\s+)?([1-3])[.!]?", line)
    if waiting and digit:
        return int(digit[1]), False
    number = re.search(r"\b(?:idea|opcion)\s*(?:n(?:umero)?\s*\.?\s*)?([1-3])\b", line)
    build = bool(re.search(r"\b(?:crea|haz|construye|implementa|desarrolla|prepara)\b.{0,36}\bprototipo\b", line))
    choose = bool(re.search(r"\b(?:elige|elijo|elegimos|me quedo|me gusta|vamos con|seguimos con)\b", line))
    if not number and choose:
        number = re.search(r"\bla\s+([1-3])\b", line)
    if number and (build or choose):
        return int(number[1]), build
    if build and current:
        return current, True
    return None


FIELDS = {"name": 64, "audience": 160, "problem": 220, "difference": 220, "prototype": 240, "validation": 200}
PROMPT = ('Propón tres aplicaciones diferentes, no una plantilla de planificación. Cada idea debe resolver un problema concreto '
          'para un público identificable con un gesto o flujo distintivo y una prueba de interés medible. '
          'El prototipo debe ser demostrable en un solo archivo HTML que funcione sin servidor ni servicios externos. '
          'Si una idea requiere datos externos para el producto final, usa datos de ejemplo y dilo. '
          'No inventes estudios, ventas ni ausencia de competidores. Devuelve JSON con exactamente tres objetos: '
          '{"ideas":[{"name":"...","audience":"...","problem":"...","difference":"...",'
          '"prototype":"...","validation":"..."}]}')


def parse_ideas(text):
    result = _parse_json_lenient(text) or {}
    items = result.get("ideas")
    if not isinstance(items, list):
        return []
    parsed = []
    for row in items[:3]:
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip() for k in FIELDS):
            continue
        try:
            item = {key: safe(" ".join(row[key].split())[:limit], max_len=limit) for key, limit in FIELDS.items()}
        except ValueError:
            continue
        if not any(i["name"].casefold() == item["name"].casefold() for i in parsed):
            parsed.append(item)
    return parsed


def show_ideas(items):
    return "\n\n".join(f"**{n}. {i['name']}** — {i['audience']}\nProblema: {i['problem']}\n"
                       f"Qué la distingue: {i['difference']}\nPrimer prototipo: {i['prototype']}\n"
                       f"Cómo validarla: {i['validation']}" for n, i in enumerate(items, 1))
