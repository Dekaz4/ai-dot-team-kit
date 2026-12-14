"""MASTER IA WorkSpec compiler, AST/landmark context slicer, memory filter & MilestonePlan queue."""
import ast
from functools import lru_cache
import json
from pathlib import PurePosixPath
import re

from dotkit.validators import valid_scope_path
from .gitops import git, source
from .paperclip import MASTER_MODEL
from .store import safe, uid

_STOP_WORDS = {
    "para", "como", "esta", "este", "esos", "esas", "sobre", "desde", "hasta", "donde",
    "cuando", "porque", "pero", "solo", "todo", "toda", "todos", "todas", "hacer", "hace",
    "aplicar", "mejora", "mejorar", "acordada", "prioritaria", "archivo", "archivos",
    "cambio", "cambios", "codigo", "proyecto", "equipo", "master", "version", "actual",
}
_HIGH_RISK_RE = re.compile(
    r"(?i)\b(?:auth|autenticaci[oó]n|permiso|permission|acl|rbac|secret|token|password|credential|"
    r"oauth|pago|payment|stripe|sqlite|migraci[oó]n|migration|drop\s+table|delete\s+from|"
    r"rmtree|unlink|concurrencia|concurrency|deadlock|seguridad|vulnerabilidad|cripto)\b"
)


def infer_work_spec_risk(paths, query_text="", focal_tests=None):
    """Deterministic risk semaphore ('normal' | 'high') for QA escalation."""
    combined = " ".join([*(paths or []), query_text or ""])
    if _HIGH_RISK_RE.search(combined):
        return "high"
    py_code_touched = any(str(p).lower().endswith((".py", ".pyw")) and "test" not in str(p).lower() for p in (paths or []))
    if len(paths or []) >= 4 and py_code_touched and not focal_tests:
        return "high"
    return "normal"


@lru_cache(maxsize=64)
def source_at_sha(repo, sha, path):
    """Cache only validated immutable Git blobs across repeated phase attempts."""
    if not re.fullmatch(r"[a-f0-9]{40,64}", sha):
        raise ValueError("La evidencia de ejecución requiere un SHA completo.")
    return source(repo, sha, path)


def delivery_strategy(task, phase):
    if phase == "verify":
        return "review_diff"
    compact = bool(task.get("compact_retry"))
    if (task.get("create_path") and task["head_sha"] == task["base_sha"]
            and len(task.get("allowed_paths") or [task["path"]]) == 1):
        brief = " ".join([task["title"], *task.get("criteria", [])])
        if (compact or len(task.get("criteria", [])) >= 3 or len(brief) > 400
                or re.search(r"(?i)\b(juego|game|simulador|aplicación|interactive|interactiv\w*)\b", brief)):
            task.setdefault("creation_stage", "minimal")
    stage = task.get("creation_stage")
    if stage in ("minimal", "expand"):
        return stage + ("_compact" if compact else "")
    return "compact_patch" if compact else "patch"


def stage_instruction(strategy, path):
    if strategy == "minimal_compact" and path.lower().endswith((".htm", ".html")):
        return ("Etapa mínima tras el corte. Entrega solo el documento HTML completo, del doctype al cierre "
                "</html>, sin JSON ni Markdown. Una sola interacción elemental en unas 30 líneas, sin "
                "estilos elaborados. La siguiente etapa incorporará el resto de los criterios.")
    if strategy.startswith("minimal"):
        return ("Primera etapa: crea una base mínima ejecutable con una interacción o función real "
                "y una estructura sencilla que permita ampliarla. Reserva los criterios adicionales para "
                "la siguiente etapa. Devuelve SOLO JSON con path, base_sha y content."
                + (" Limita esta base a una sola función breve." if strategy.endswith("compact") else ""))
    if strategy.startswith("expand"):
        return ("Amplía la versión mínima indicada por base_sha con parches pequeños, hasta cumplir los criterios "
                "de esta etapa. Devuelve SOLO JSON con path, base_sha y edits (de 1 a 4 bloques search/replace "
                "literales). Conserva la estructura existente y omite el contenido completo del archivo.")
    if strategy == "compact_patch":
        return ('Devuelve solo JSON con "base_sha", "path" y "edits": [{"search":"bloque literal",'
                '"replace":"bloque nuevo"}]. Para varios archivos usa "changes": [{"path":"...", "edits":[...]}].')
    return ""


def _keywords(text):
    words = re.findall(r"[a-zA-Z0-9_áéíóúñÁÉÍÓÚÑ]{3,}", (text or "").casefold())
    return [w for w in words if w not in _STOP_WORDS][:24]


def extract_file_landmarks(path, content):
    """Build a compact structural map (symbols + line spans) without sending full file bodies."""
    if not content:
        return []
    low = (path or "").lower()
    landmarks = []
    if low.endswith((".py", ".pyw")):
        try:
            tree = ast.parse(content)
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    args = ", ".join(a.arg for a in node.args.args[:5])
                    landmarks.append({
                        "kind": "def",
                        "name": node.name,
                        "signature": f"def {node.name}({args})",
                        "start": int(getattr(node, "lineno", 1)),
                        "end": int(getattr(node, "end_lineno", getattr(node, "lineno", 1))),
                    })
                elif isinstance(node, ast.ClassDef):
                    methods = [
                        n.name for n in node.body
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    ][:8]
                    landmarks.append({
                        "kind": "class",
                        "name": node.name,
                        "signature": f"class {node.name}" + (f" ({', '.join(methods)})" if methods else ""),
                        "start": int(getattr(node, "lineno", 1)),
                        "end": int(getattr(node, "end_lineno", getattr(node, "lineno", 1))),
                    })
            return landmarks[:400]
        except SyntaxError:
            pass

    lines = content.splitlines()
    if low.endswith((".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx")):
        pat = re.compile(r"^\s*(?:export\s+)?(?:async\s+)?(?:function\s+([A-Za-z0-9_$]+)|class\s+([A-Za-z0-9_$]+)|const\s+([A-Za-z0-9_$]+)\s*=\s*(?:async\s*)?\()")
    elif low.endswith((".html", ".htm")):
        pat = re.compile(r"<(?:section|main|header|aside|div|form|template|script|style)[^>]*(?:id|class)=[\"']([^\"']+)[\"']", re.I)
    elif low.endswith((".md", ".rst")):
        pat = re.compile(r"^(#{1,3}\s+.+)$")
    else:
        pat = re.compile(r"^\s*(?:def|func|fn|class|struct|interface)\s+([A-Za-z0-9_]+)")

    for idx, ln in enumerate(lines, 1):
        m = pat.search(ln)
        if m:
            name = next((g for g in m.groups() if g), ln.strip()[:60])
            landmarks.append({
                "kind": "landmark",
                "name": name.strip()[:60],
                "signature": ln.strip()[:90],
                "start": idx,
                "end": min(len(lines), idx + 35),
            })
            if len(landmarks) >= 300:
                break
    return landmarks


def locate_target_windows(path, content, query_text="", explicit_anchors=None, *, padding=38, max_windows=3):
    """Find 1..N merged verbatim line windows (1-based) matching explicit anchors or query keywords."""
    lines = (content or "").splitlines()
    total = len(lines)
    if total == 0:
        return [], []
    landmarks = extract_file_landmarks(path, content)
    kws = _keywords(query_text)
    raw_spans = []
    matched_symbols = []

    for anc in (explicit_anchors or []):
        if isinstance(anc, dict):
            sym = str(anc.get("symbol") or anc.get("name") or "").strip()
            if sym:
                for lm in landmarks:
                    if lm["name"].casefold() == sym.casefold():
                        raw_spans.append((max(1, lm["start"] - 6), min(total, lm["end"] + 8)))
                        if lm["name"] not in matched_symbols:
                            matched_symbols.append(lm["name"])
            s_val = anc.get("start") or anc.get("start_line")
            e_val = anc.get("end") or anc.get("end_line") or s_val
            if s_val:
                try:
                    s_i = max(1, min(total, int(s_val)))
                    e_i = max(s_i, min(total, int(e_val or s_i)))
                    raw_spans.append((max(1, s_i - padding // 2), min(total, e_i + padding // 2)))
                except (TypeError, ValueError):
                    pass
        elif isinstance(anc, str) and anc.strip():
            for lm in landmarks:
                if lm["name"].casefold() == anc.strip().casefold():
                    raw_spans.append((max(1, lm["start"] - 6), min(total, lm["end"] + 8)))
                    if lm["name"] not in matched_symbols:
                        matched_symbols.append(lm["name"])

    # Score landmarks by keyword hits
    if len(raw_spans) < max_windows and kws:
        scored_lms = []
        for lm in landmarks:
            hay = (lm["name"] + " " + lm["signature"]).casefold()
            score = sum(4 if kw == lm["name"].casefold() else 2 for kw in kws if kw in hay)
            if score > 0:
                scored_lms.append((score, lm))
        for _, lm in sorted(scored_lms, key=lambda x: -x[0])[:max_windows]:
            span_end = min(total, min(lm["end"], lm["start"] + 85) + 6)
            raw_spans.append((max(1, lm["start"] - 4), span_end))
            if lm["name"] not in matched_symbols:
                matched_symbols.append(lm["name"])

    # Line-level keyword scan fallback
    if not raw_spans and kws:
        best_lines = []
        for idx, ln in enumerate(lines, 1):
            low_ln = ln.casefold()
            sc = sum(1 for kw in kws if kw in low_ln)
            if sc > 0:
                best_lines.append((sc, idx))
        for _, idx in sorted(best_lines, key=lambda x: (-x[0], x[1]))[:max_windows]:
            raw_spans.append((max(1, idx - padding), min(total, idx + padding)))

    if not raw_spans:
        raw_spans.append((1, min(total, padding * 2 + 10)))

    # Sort and merge overlapping/adjacent windows
    merged = []
    for s, e in sorted(raw_spans):
        if merged and s <= merged[-1][1] + 8:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged[:max_windows], matched_symbols[:6]


def slice_file_for_executor(path, content, *, work_spec=None, query_text="", max_full_chars=9500):
    """Return full content for small files or surgical verbatim windows + outline for large files."""
    if not content or len(content) <= max_full_chars:
        return {"path": path, "sliced": False, "content": content or ""}

    anchors = []
    if isinstance(work_spec, dict):
        for entry in (work_spec.get("target_anchors") or []):
            if isinstance(entry, dict) and entry.get("path") == path:
                for sym in (entry.get("symbols") or []):
                    anchors.append({"symbol": sym})
                for rng in (entry.get("ranges") or []):
                    if isinstance(rng, (list, tuple)) and len(rng) >= 2:
                        anchors.append({"start": rng[0], "end": rng[1]})
    q = " ".join([
        query_text or "",
        " ".join((work_spec or {}).get("exact_changes") or []) if isinstance((work_spec or {}).get("exact_changes"), list) else "",
    ])
    windows, symbols = locate_target_windows(path, content, q, anchors, padding=42, max_windows=3)
    lines = content.splitlines()
    landmarks = extract_file_landmarks(path, content)
    outline = [f"{lm['signature']} [L{lm['start']}-{lm['end']}]" for lm in landmarks[:28]]
    window_blocks = [
        {
            "start_line": s,
            "end_line": e,
            "code": "\n".join(lines[s - 1:e]),
        }
        for s, e in windows
    ]
    return {
        "path": path,
        "sliced": True,
        "total_lines": len(lines),
        "focus_symbols": symbols,
        "outline": outline,
        "windows": window_blocks,
    }


def filter_relevant_memories(mem_bundle, paths, query_text="", *, max_items=3):
    """Keep only high-signal memories relevant to target paths or owner preferences to save worker tokens."""
    bundle = mem_bundle if isinstance(mem_bundle, dict) else {}
    kws = set(_keywords(query_text))
    path_tokens = {PurePosixPath(p).name.casefold() for p in (paths or []) if p} | {str(p).casefold() for p in (paths or []) if p}

    def _score_list(items):
        scored = []
        for idx, item in enumerate(items or []):
            if not isinstance(item, dict) or not item.get("text"):
                continue
            txt = item["text"].casefold()
            kind = item.get("kind") or ""
            score = idx * 0.05  # slight recency tie-breaker
            if kind in ("owner_preference", "review_feedback"):
                score += 4.0
            if any(pt and pt in txt for pt in path_tokens):
                score += 5.0
            score += sum(1.5 for kw in kws if kw in txt)
            scored.append((score, item))
        top = [it for _, it in sorted(scored, key=lambda x: -x[0])[:max_items]]
        return sorted(top, key=lambda it: it.get("at") or 0)

    return {
        "room_memory": _score_list(bundle.get("room_memory")),
        "private_agent_memory": _score_list(bundle.get("private_agent_memory")),
    }


def discover_focal_tests(repo_root, base_sha, repo_files, target_paths):
    """Find lightweight companion unit test files for touched Python modules (<22KB, no heavy servers)."""
    if not repo_files or not target_paths:
        return []
    by_low = {f.casefold(): f for f in repo_files if valid_scope_path(f)}
    candidates = []
    for p in target_paths:
        pp = PurePosixPath(str(p).replace("\\", "/"))
        if pp.suffix.lower() not in (".py", ".pyw") or pp.name.startswith("test_"):
            continue
        stem = pp.stem.casefold()
        for probe in (f"test_{stem}.py", f"tests/test_{stem}.py", f"{pp.parent.as_posix()}/test_{stem}.py"):
            probe_clean = probe.lstrip("./")
            real = by_low.get(probe_clean.casefold())
            if real and real not in candidates:
                try:
                    body = source(repo_root, base_sha, real)
                except Exception:
                    continue
                if 0 < len(body) <= 22000 and "ThreadingHTTPServer" not in body:
                    candidates.append(real)
    return candidates[:2]


def build_local_work_spec(repo_root, base_sha, paths, title, criteria, *, replies=None, repo_files=None):
    """Zero-cost deterministic WorkSpec compiled from AST/landmarks, criteria and team consensus."""
    norm_paths = []
    for p in (paths or []):
        cp = str(p or "").strip().replace("\\", "/")
        if cp and valid_scope_path(cp) and cp not in norm_paths:
            norm_paths.append(cp)
    norm_paths = norm_paths[:5]
    clean_criteria = [str(c).strip()[:320] for c in (criteria or []) if str(c).strip()][:5]
    reply_notes = " ".join(str((r or {}).get("text") or "")[:240] for r in (replies or [])[-3:])
    query = " ".join([title or "", *clean_criteria, reply_notes])

    target_anchors = []
    do_not_touch = []
    for p in norm_paths:
        try:
            body = source(repo_root, base_sha, p) if git(repo_root, "ls-tree", base_sha, "--", p) else ""
        except Exception:
            body = ""
        if not body:
            target_anchors.append({"path": p, "symbols": [], "ranges": [], "create": True})
            continue
        windows, syms = locate_target_windows(p, body, query, padding=35, max_windows=2)
        all_lms = [lm["name"] for lm in extract_file_landmarks(p, body)]
        untouched = [name for name in all_lms if name not in syms][:4]
        if untouched:
            do_not_touch.append(f"En {p}, mantener intactas las firmas y lógica de: {', '.join(untouched)}.")
        target_anchors.append({
            "path": p,
            "symbols": syms,
            "ranges": [[s, e] for s, e in windows],
        })

    if not do_not_touch:
        do_not_touch.append("No tocar archivos fuera de files_scope ni alterar contratos públicos existentes.")

    exact_changes = []
    for p in norm_paths:
        anc = next((a for a in target_anchors if a["path"] == p), {})
        where = (
            f" (símbolos: {', '.join(anc.get('symbols') or [])})"
            if anc.get("symbols")
            else (f" (líneas {anc['ranges'][0][0]}-{anc['ranges'][0][1]})" if anc.get("ranges") else "")
        )
        exact_changes.append(f"{p}{where}: {title[:220]}")
    for c in clean_criteria:
        if c != title and len(exact_changes) < 6:
            exact_changes.append(c)

    focal_tests = discover_focal_tests(repo_root, base_sha, repo_files or [], norm_paths)
    risk = infer_work_spec_risk(norm_paths, query, focal_tests=focal_tests)
    checks = list(clean_criteria) if clean_criteria else [f"Aplicar cambio verificable en {', '.join(norm_paths)}"]
    checks.append("Superar smoke checks estáticos sin regresiones colaterales.")

    return {
        "version": "1.0",
        "compiled_by": "MASTER IA",
        "mode": "local_ast",
        "risk": risk,
        "files_scope": norm_paths,
        "target_anchors": target_anchors,
        "exact_changes": exact_changes[:6],
        "do_not_touch": do_not_touch[:4],
        "acceptance_checks": checks[:5],
        "focal_tests": focal_tests,
        "director_summary": f"Alcance acotado en {', '.join('`' + p + '`' for p in norm_paths)} con puntos de edición localizados.",
        "next_steps": [],
    }


def compile_work_spec_with_master(room, *, paths, title, criteria, user_text="", replies=None,
                                  allow_milestones=False, hermes_client=None):
    """Optional high-reasoning MASTER IA (Astra) architect pass producing WorkSpec + MilestonePlan queue."""
    from . import chat_dialogue
    from . import paperclip_engine as engine

    st = room.status()
    base_sha = git(room.root, "rev-parse", "refs/heads/" + st["target"])
    repo_files = engine._repo_tracked_files(room)
    base_spec = build_local_work_spec(
        room.root, base_sha, paths, title, criteria, replies=replies, repo_files=repo_files
    )
    _, hclient = engine.make_clients(room, hermes_client=hermes_client)

    file_previews = []
    for p in base_spec["files_scope"][:4]:
        try:
            body = source(room.root, base_sha, p) if git(room.root, "ls-tree", base_sha, "--", p) else ""
        except Exception:
            body = ""
        sliced = slice_file_for_executor(p, body, work_spec=base_spec, query_text=title, max_full_chars=4500)
        file_previews.append(sliced)

    run_id = f"wspec-{room.id[:8]}-{uid()[:8]}"
    sys_prompt = (
        "Eres MASTER IA (Astra), arquitecto principal del estudio. Tu misión NO es pedir un modelo caro para quien pica código, "
        "sino masticar y trocear el encargo al 100% para que un ejecutor rápido (gpt-6-luna) lo clave a la primera sin explorar ni dudar. "
        "Marca además el semáforo 'risk' ('normal' o 'high') para decidir si QA revisa en Luna ('normal') o sube a Sol/Astra ('high': permisos, seguridad, pagos, borrados, SQLite/concurrencia crítica o cambio delicado sin tests). "
        "Devuelve SOLO un objeto JSON con: "
        '{"director_summary":"cierre humano natural de 1-2 frases para el chat",'
        '"risk":"normal|high",'
        '"files_scope":["ruta"],'
        '"target_anchors":[{"path":"ruta","symbols":["fn"],"ranges":[[inicio,fin]]}],'
        '"exact_changes":["instrucción imperativa exacta por archivo, entradas/salidas y casos borde"],'
        '"do_not_touch":["invariante que no debe romperse"],'
        '"acceptance_checks":["comprobación objetiva"]'
        + (',"next_steps":[{"title":"siguiente paso atómico","path":"ruta_existente","criteria":["criterio"]}]' if allow_milestones else "")
        + "}. No incluyas código completo ni rutas fuera del repositorio."
    )
    user_payload = {
        "project": room.d["name"],
        "goal": title[:280],
        "user_request": (user_text or title)[:600],
        "criteria": criteria[:5],
        "repo_files": repo_files[:50],
        "team_notes": [{"author": r.get("agent"), "text": (r.get("text") or "")[:260]} for r in (replies or [])[-4:]],
        "file_context": file_previews,
    }
    try:
        master_model = engine.room_master_model(room, hclient)
        resp = hclient.chat_completion(
            run_id,
            master_model,
            [{"role": "system", "content": sys_prompt}, {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)}],
            max_tokens=850,
            reasoning_effort="medium",
            idempotency_key=run_id,
            toolsets=[],
        )
        engine.record_run_cost(room, run_id, resp.get("usage"), model=engine._hermes_model(resp, master_model))
        parsed = chat_dialogue._parse_json_lenient((resp.get("text") or "").strip())
        if not isinstance(parsed, dict) or not isinstance(parsed.get("exact_changes"), list) or not parsed.get("exact_changes"):
            return base_spec

        valid_repo = set(repo_files)
        merged_paths = []
        for candidate in (parsed.get("files_scope") or base_spec["files_scope"]):
            cp = str(candidate or "").strip().replace("\\", "/")
            if cp and valid_scope_path(cp) and (cp in valid_repo or cp in base_spec["files_scope"]) and cp not in merged_paths:
                merged_paths.append(cp)
        if not merged_paths:
            merged_paths = list(base_spec["files_scope"])

        spec = dict(base_spec)
        spec["mode"] = "master_architect"
        spec["model"] = engine._hermes_model(resp, master_model)
        raw_risk = str(parsed.get("risk") or "").strip().lower()
        spec["risk"] = "high" if (raw_risk == "high" or base_spec.get("risk") == "high") else "normal"
        spec["files_scope"] = merged_paths[:5]
        spec["exact_changes"] = [safe(str(x).strip(), max_len=360) for x in parsed["exact_changes"] if str(x).strip()][:6] or base_spec["exact_changes"]
        if isinstance(parsed.get("do_not_touch"), list) and parsed["do_not_touch"]:
            spec["do_not_touch"] = [safe(str(x).strip(), max_len=280) for x in parsed["do_not_touch"] if str(x).strip()][:4]
        if isinstance(parsed.get("acceptance_checks"), list) and parsed["acceptance_checks"]:
            spec["acceptance_checks"] = [safe(str(x).strip(), max_len=280) for x in parsed["acceptance_checks"] if str(x).strip()][:5]
        if isinstance(parsed.get("director_summary"), str) and parsed["director_summary"].strip():
            spec["director_summary"] = safe(parsed["director_summary"].strip(), max_len=340)
        if isinstance(parsed.get("target_anchors"), list) and parsed["target_anchors"]:
            clean_anchors = []
            for item in parsed["target_anchors"][:5]:
                if isinstance(item, dict) and item.get("path") in spec["files_scope"]:
                    syms = [str(s).strip()[:80] for s in (item.get("symbols") or []) if str(s).strip()][:5]
                    rngs = []
                    for r in (item.get("ranges") or [])[:3]:
                        if isinstance(r, (list, tuple)) and len(r) >= 2:
                            try:
                                rngs.append([max(1, int(r[0])), max(1, int(r[1]))])
                            except (TypeError, ValueError):
                                pass
                    clean_anchors.append({"path": item["path"], "symbols": syms, "ranges": rngs})
            if clean_anchors:
                spec["target_anchors"] = clean_anchors

        next_steps = []
        if allow_milestones and isinstance(parsed.get("next_steps"), list):
            for st_item in parsed["next_steps"][:3]:
                if not isinstance(st_item, dict):
                    continue
                sp = str(st_item.get("path") or "").strip().replace("\\", "/")
                st_title = str(st_item.get("title") or "").strip()
                if sp in valid_repo and valid_scope_path(sp) and st_title:
                    st_crit = [safe(str(c).strip(), max_len=260) for c in (st_item.get("criteria") or [st_title]) if str(c).strip()][:3]
                    next_steps.append({"path": sp, "title": safe(st_title, max_len=220), "criteria": st_crit or [safe(st_title, max_len=220)]})
        spec["next_steps"] = next_steps
        return spec
    except Exception:
        return base_spec
