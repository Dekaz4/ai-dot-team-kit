"""Local GitHub integration. Delegate authentication to gh, never to a model."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import quote, urlencode

from .gitops import canonical, git
from .store import check, safe


_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,38}/[A-Za-z0-9_.-]{1,100}")
_PREFIXES = ("https://github.com/", "git@github.com:", "ssh://git@github.com/")
_SHA = re.compile(r"[0-9a-f]{40}")
_PRIVATE = re.compile(
    r"(^|/)(?:\.team|\.dotchat|\.git|\.ssh|\.aws|\.env(?:\..*)?|session\.lock|id_(?:rsa|ed25519)|"
    r"credentials?(?:\..*)?|secrets?(?:\..*)?|[^/]*\.(?:(?:sqlite3?|db)(?:-wal|-shm|-journal)?|"
    r"pem|key|pfx|request|response|cancel|stream))"
    r"(?:$|/)", re.I)
_PAGE = 30
_LOGIN = "Comprueba tu conexión y ejecuta gh auth login --hostname github.com --web en una terminal."


def _name(value):
    check(isinstance(value, str), "Indica un repositorio de GitHub.")
    value = value.strip()
    for prefix in _PREFIXES:
        if value.lower().startswith(prefix):
            value = value[len(prefix):].removesuffix("/").removesuffix(".git")
            break
    check(_NAME.fullmatch(value) and not value.endswith(".") and value.split("/")[1].casefold() != ".git",
          "Indica propietario/repositorio o una URL de github.com sin credenciales.")
    return value


def _env():
    # In particular, never pass provider API keys, alternate Git configs, trace
    # targets or token overrides to Git. gh reads the signed-in desktop account.
    keys = {"PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP",
            "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "HOMEDRIVE", "HOMEPATH", "PROGRAMFILES",
            "PROGRAMFILES(X86)", "LANG", "LC_ALL", "GH_CONFIG_DIR", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR",
            "DBUS_SESSION_BUS_ADDRESS", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keys}
    env.update(GH_HOST="github.com", GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1", NO_COLOR="1",
               GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_NO_REPLACE_OBJECTS="1", GIT_ALLOW_PROTOCOL="https", GIT_LFS_SKIP_SMUDGE="1")
    return env


def _run(args, cwd, *, timeout=30):
    env = _env()
    try:
        proc = subprocess.run(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("La conexión con GitHub se interrumpió. Comprueba la cuenta y la red.") from None
    if proc.returncode:
        # Neither child output nor the command line belongs in chat or diagnostics.
        error = proc.stderr.lower()
        if b"403" in error or b"404" in error:
            raise ValueError("GitHub no ha concedido acceso. Comprueba el repositorio y los permisos de la cuenta.")
        if b"401" in error or b"auth login" in error:
            raise ValueError(_LOGIN)
        raise ValueError("No se pudo completar la operación en GitHub. Comprueba la conexión y el acceso.")
    return proc.stdout


def _api(endpoint, fields):
    gh = shutil.which("gh")
    check(gh, "Instala GitHub CLI y reinicia Dot Chat.")
    with tempfile.TemporaryDirectory(prefix="dotchat-gh-") as tmp:
        raw = _run([gh, "api", "--hostname", "github.com", "--method", "GET", endpoint, "--jq", fields], tmp)
    try:
        return json.loads(raw)
    except (ValueError, UnicodeError):
        raise ValueError("GitHub devolvió una respuesta que no se pudo verificar.") from None


def _write_api(method, endpoint, fields):
    gh = shutil.which("gh")
    check(gh, "Instala GitHub CLI y reinicia Dot Chat.")
    params = [item for key, value in fields.items() for item in ("--raw-field", key + "=" + value)]
    with tempfile.TemporaryDirectory(prefix="dotchat-gh-amp-") as tmp:
        raw = _run([gh, "api", "--hostname", "github.com", "--method", method, endpoint, *params], tmp)
    try:
        return json.loads(raw)
    except (ValueError, UnicodeError):
        raise ValueError("GitHub no confirmó la operación del pull request.") from None


def _identity(expected=None):
    data = _api("user", "{login}")
    login = data.get("login") if isinstance(data, dict) else None
    check(isinstance(login, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,38}", login),
          "Cuenta de GitHub no válida.")
    check(expected is None or login == expected, "Cambió la cuenta de GitHub. Actualiza la conexión.")
    return login


def account():
    installed = bool(shutil.which("gh"))
    try:
        return dict(installed=installed, connected=True, login=_identity(), detail="")
    except (ValueError, KeyError, TypeError) as exc:
        detail = _LOGIN if str(exc) == _LOGIN else "Comprueba la red o conecta tu cuenta."
        return dict(installed=installed, connected=False, login="",
                    can_login=installed and os.name == "nt",
                    detail=detail if installed else "Instala GitHub CLI y reinicia Dot Chat.")


def start_login():
    """A user-initiated interactive window. The CLI owns the device code and login."""
    gh = shutil.which("gh")
    check(gh and os.name == "nt", "Conecta tu cuenta desde una terminal con GitHub CLI.")
    env = _env()
    env.pop("GH_PROMPT_DISABLED", None)
    try:
        return subprocess.Popen([gh, "auth", "login", "--hostname", "github.com", "--web",
                                 "--git-protocol", "https"], cwd=Path(gh).parent,
                                env=env, creationflags=subprocess.CREATE_NEW_CONSOLE)
    except OSError:
        raise ValueError("No pude abrir GitHub CLI. Usa el comando de conexión en PowerShell.") from None


_FIELDS = "{full_name,description,private,default_branch,archived,disabled,permissions}"


def _card(data):
    repo = _name(data["full_name"])
    return dict(repo=repo, private=bool(data["private"]), description=(data.get("description") or "")[:280],
                default_branch=data.get("default_branch") or "", url="https://github.com/" + repo,
                can_push=bool((data.get("permissions") or {}).get("push") and not data.get("archived")
                              and not data.get("disabled")))


def metadata(repo):
    repo = _name(repo)
    result = _card(_api("repos/" + repo, _FIELDS))
    check(result["repo"].casefold() == repo.casefold(), "El repositorio cambió de nombre o propietario.")
    return result


def repositories(query="", page=1):
    """Filter only the authenticated account's repositories, including organization memberships."""
    check(type(page) is int and page > 0 and isinstance(query, str) and len(query) <= 240,
          "La página o la búsqueda de GitHub no es válida.")
    query = query.strip()
    if "/" in query or query.startswith("git@"):
        return dict(repos=[metadata(query)], page=1, has_more=False)
    query = query.casefold()
    found, seen, n = [], set(), 0
    while len(found) <= page * _PAGE:
        n += 1
        rows = _api("user/repos?visibility=all&affiliation=owner,collaborator,organization_member"
                    f"&sort=pushed&direction=desc&per_page=100&page={n}", "[.[] | " + _FIELDS + "]")
        old = len(seen)
        for data in rows:
            item = _card(data)
            if item["repo"] not in seen and query in (item["repo"] + " " + item["description"]).casefold():
                found.append(item)
            seen.add(item["repo"])
        if len(rows) < 100 or len(seen) == old:
            break
    return dict(repos=found[(page-1)*_PAGE:page*_PAGE], page=page, has_more=len(found) > page*_PAGE)


def _transport(cwd, login, *args):
    # Run the network operation outside existing clones. A local pushurl,
    # credential helper, pre-push hook or url.insteadOf cannot redirect a push.
    return _run(["git", "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
                 "-c", "core.symlinks=false", "-c", "http.followRedirects=false",
                 "-c", "credential.helper=", "-c", "credential.https://github.com.helper=!gh auth git-credential",
                 "-c", "credential.username=" + login, "-c", "push.followTags=false", *args],
                cwd, timeout=300)


def _origin(root):
    if "origin" not in git(root, "remote").splitlines():
        return None
    urls = git(root, "remote", "get-url", "--all", "origin").splitlines()
    push = git(root, "remote", "get-url", "--push", "--all", "origin").splitlines()
    check(len(urls) == len(push) == 1, "Elige un único destino de GitHub para origin.")
    if not urls[0].lower().startswith(_PREFIXES):
        return None
    repo = _name(urls[0])
    check(push[0].lower().startswith(_PREFIXES) and repo.casefold() == _name(push[0]).casefold(),
          "El destino de publicación de origin es distinto.")
    return repo


def linked_repository(root):
    """Display identity from the local fetch URL; never consult gh or expose a raw remote."""
    try:
        urls = git(root, "remote", "get-url", "--all", "origin").splitlines()
        if len(urls) == 1 and isinstance(urls[0], str) and urls[0].lower().startswith(_PREFIXES):
            return _name(urls[0])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return None


def clone(repo, directory, *, login=None):
    login = _identity(login)
    item = metadata(repo)
    branch = item["default_branch"]
    check(branch and branch.lower() != "team-state", "El repositorio necesita una rama inicial con código.")
    base = Path(directory).expanduser().absolute()
    root = base.joinpath(*item["repo"].split("/"))
    check(root.resolve() == root and not root.is_reserved() and not root.parent.is_reserved(),
          "La carpeta de destino no es segura.")
    if root.exists():
        check((root / ".git").is_dir() and canonical(root)[0] == str(root)
              and (_origin(root) or "").casefold() == item["repo"].casefold(),
              "La carpeta ya existe y corresponde a otra copia. No se ha modificado.")
        return root
    root.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    check(root.parent.resolve() == root.parent, "Cambió la carpeta de destino.")
    with tempfile.TemporaryDirectory(dir=root.parent, prefix=".dotchat-clone-") as tmp:
        checkout = Path(tmp) / "checkout"
        _transport(tmp, login, "clone", "--template=", "--single-branch", "--no-tags", "--no-recurse-submodules",
                   "--branch", branch, "--", item["url"] + ".git", str(checkout))
        check(git(checkout, "symbolic-ref", "HEAD") == "refs/heads/" + branch and
              _SHA.fullmatch(git(checkout, "rev-parse", "--verify", "HEAD")) and _origin(checkout) == item["repo"],
              "GitHub no devolvió una rama inicial válida.")
        check(not root.exists() and root.resolve() == root, "La carpeta de destino ha cambiado.")
        checkout.rename(root)
    return root


def _local(root):
    canonical(root)
    repo = _origin(root)
    if not repo:
        return None
    ref = git(root, "symbolic-ref", "HEAD")
    check(ref.startswith("refs/heads/") and ref.casefold() != "refs/heads/team-state",
          "Selecciona la rama de código local.")
    sha = git(root, "rev-parse", "--verify", "HEAD")
    check(_SHA.fullmatch(sha), "La rama de código no tiene una versión de GitHub válida.")
    return dict(repo=repo, sha=sha, branch=ref.removeprefix("refs/heads/"),
                dirty=bool(git(root, "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=all")))


def project(root):
    local = _local(root)
    if not local:
        return None
    login = _identity()
    info = metadata(local["repo"])
    return dict({**local, **info}, login=login, suggested_branch="dotchat/" + local["sha"][:10], detail="")


def _branch(name, info):
    check(isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._/-]{0,199}", name)
          and ".." not in name and not name.endswith(".")
          and all(part and not part.startswith(".") and not part.endswith(".lock") for part in name.split("/")),
          "Indica un nombre de rama válido.")
    reserved = {"head", "main", "master", "trunk", "develop", "team-state", info["default_branch"].casefold(),
                info["branch"].casefold()}
    check(name.casefold() not in reserved and not name.casefold().startswith(("chat/", "team-state/")),
          "Publica en una rama nueva de trabajo, por ejemplo dotchat/mi-mejora.")
    return "refs/heads/" + name


def _remote_heads(cwd, login, url, *refs):
    raw = _transport(cwd, login, "ls-remote", "--refs", "--heads", "--", url, *refs)
    heads = {}
    for row in raw.decode("utf8").splitlines():
        oid, _, ref = row.partition("\t")
        if ref in refs and _SHA.fullmatch(oid):
            heads[ref] = oid
    return heads


def _check_content(content):
    if content.strip():
        safe(content.decode("utf8", "replace"), max_len=len(content))
    check(not re.search(rb"\b(?:gh[pousr]_[a-zA-Z0-9]{30,}|github_pat_[a-zA-Z0-9_]{40,})", content),
          "El cambio parece contener una credencial de GitHub.")


def _check_commits(root, base, sha):
    """Never transmit a separate state branch or a private file deleted by a later commit."""
    try:
        git(root, "merge-base", "--is-ancestor", base, sha)
    except ValueError:
        raise ValueError("El historial local y el de GitHub han divergido. Actualiza la copia antes de publicar.") from None
    history = git(root, "rev-list", "--parents", base + ".." + sha).splitlines()
    check(history, "Esta versión ya está en GitHub. No hay cambios que publicar.")
    for entry in history:
        parts = entry.split()
        check(len(parts) == 2, "Hay un historial combinado o incompleto. Revisa la publicación desde Git.")
        head, parent = parts
        _check_content(git(root, "cat-file", "commit", head, raw=True))
        changes = git(root, "diff", "--raw", "--no-abbrev", "--no-renames", "--no-ext-diff", "--no-textconv",
                      "-z", parent, head, raw=True).split(b"\0")
        for fields, name in zip(changes[0:-1:2], changes[1::2], strict=True):
            _, mode, _, oid, action = fields.decode("ascii").split()
            check(not _PRIVATE.search(name.decode("utf8")), "El historial incluye datos privados o estado local.")
            if action != "D":
                check(mode in ("100644", "100755"), "Revisa enlaces y submódulos antes de compartirlos.")
                check(int(git(root, "cat-file", "-s", oid)) <= 2_000_000,
                      "El cambio incluye un archivo demasiado grande para comprobarlo desde el chat.")
                _check_content(git(root, "cat-file", "blob", oid, raw=True))


def publish(root, *, repo, sha, branch, source_branch, login):
    """Publish a pinned, clean local HEAD to a new branch only, then verify the remote SHA."""
    check(login and _identity(login), "Comprueba la sesión de GitHub.")
    local = _local(root)
    check(local and local["repo"].casefold() == _name(repo).casefold() and sha == local["sha"]
          and source_branch == local["branch"], "Cambió el repositorio, la rama o la versión. Vuelve a comprobarlo.")
    check(not local["dirty"], "Guarda y confirma los cambios locales antes de publicar.")
    def recheck():
        check(_local(root) == local, "Cambió la copia local antes de publicar.")

    return _publish(root, {**local, **metadata(repo)}, sha, branch, login, recheck=recheck)


def delivery_branch(sha):
    return "dotchat/entrega-" + sha[:16]


def publish_delivery(root, *, repo, sha, base, source_branch, login, authorized):
    """Ship only the exact delivery reviewed by a separate participant."""
    check(_SHA.fullmatch(sha) and _SHA.fullmatch(base) and sha != base, "Versión de entrega no válida.")
    check(not source_branch.casefold().startswith(("team-state", "chat/")), "Rama de código no válida.")
    git(root, "check-ref-format", "refs/heads/" + source_branch)
    authorized()
    check(login and _identity(login), "Comprueba la sesión de GitHub.")

    def recheck():
        canonical(root)
        check((_origin(root) or "").casefold() == _name(repo).casefold(), "Cambió el repositorio autorizado.")
        authorized()

    recheck()
    return _publish(root, {**metadata(repo), "branch": source_branch}, sha, delivery_branch(sha), login,
                    recheck=recheck, reviewed_base=base)


def merge_reviewed_delivery(root, *, repo, sha, base, source_branch, login, authorized):
    """Merge the exact reviewed delivery through a same-repository GitHub PR."""
    check(_SHA.fullmatch(sha) and _SHA.fullmatch(base) and sha != base, "SHA de entrega no válido.")
    check(source_branch and source_branch.casefold() != "team-state" and not source_branch.startswith(("chat/", "dotchat/")),
          "La rama de destino no admite merge de entregas.")
    git(root, "check-ref-format", "refs/heads/" + source_branch)
    info = metadata(repo)
    repo = info["repo"]
    check(info["can_push"], "La cuenta conectada no tiene permisos para integrar en GitHub.")
    branch = delivery_branch(sha)
    check(branch != source_branch, "La rama de entrega no puede ser el destino.")
    prefix = "repos/" + repo

    def recheck():
        check((_origin(root) or "").casefold() == repo.casefold(), "Cambió el origen de GitHub de la sala.")
        _identity(login)
        authorized()

    recheck()
    query = urlencode({"head": repo.split("/")[0] + ":" + branch, "base": source_branch, "state": "all"})
    matches = _api(prefix + "/pulls?" + query, "[.[].number]")
    check(isinstance(matches, list) and len(matches) <= 1, "Hay más de un PR para esa entrega. Revísalos en GitHub.")
    if matches:
        number = matches[0]
    else:
        recheck()
        created = _write_api("POST", prefix + "/pulls", {"title": "Dot Chat · Entrega revisada " + sha[:10],
                             "head": branch, "base": source_branch, "body": "Commit revisado por el equipo de Dot Chat: `" + sha + "`."})
        number = created.get("number")
    check(type(number) is int and number > 0, "GitHub no confirmó el número del PR.")
    path = f"{prefix}/pulls/{number}"
    pr = _api(path, "{head:{sha:.head.sha,ref:.head.ref,repo:.head.repo.full_name},"
              "base:{ref:.base.ref,repo:.base.repo.full_name},state,merged,draft,mergeable_state,merge_commit_sha}")
    check(pr["head"] == {"sha": sha, "ref": branch, "repo": repo} and pr["base"] == {"ref": source_branch, "repo": repo},
          "El PR no coincide con el repositorio, destino y commit que revisó el equipo.")
    target_ref = prefix + "/git/ref/heads/" + quote(source_branch, safe="/")
    report = {"number": number, "merged": False, "target_branch": source_branch, "url": f"https://github.com/{repo}/pull/{number}"}

    def confirm_target(merge_sha):
        # A merge receipt alone does not establish that the currently published ref contains the delivery.
        try:
            target_head = _api(target_ref, "{sha:.object.sha}")["sha"]
            if _SHA.fullmatch(target_head):
                contains = target_head == sha
                if not contains:
                    comparison = _api(f"{prefix}/compare/{sha}...{target_head}", "{status,ancestor:.merge_base_commit.sha}")
                    contains = comparison.get("ancestor") == sha and comparison.get("status") in ("identical", "ahead")
                if contains:
                    verified = {**report, "merged": True, "target_sha": target_head}
                    if _SHA.fullmatch(str(merge_sha)):
                        verified["merge_commit_sha"] = merge_sha
                    return verified
        except (ValueError, KeyError, TypeError):
            pass
        return {**report, "reported_merged": True, "detail": f"PR fusionado. Falta confirmar el SHA en {source_branch}."}

    if pr["merged"]:
        return confirm_target(pr.get("merge_commit_sha"))
    if pr["state"] != "open" or pr["draft"]:
        return {**report, "detail": "El PR está cerrado o en borrador."}
    if pr["mergeable_state"] != "clean":
        return {**report, "detail": "GitHub aún no autoriza el merge. Comprueba revisiones, checks o conflictos del PR."}
    current = _api(target_ref, "{sha:.object.sha}")["sha"]
    if current != base:
        return {**report, "detail": "La rama de destino avanzó desde la revisión. Actualiza la base y vuelve a revisar."}
    recheck()
    result = _write_api("PUT", path + "/merge", {"sha": sha, "merge_method": "merge"})
    if result.get("merged"):
        return confirm_target(result.get("sha") or pr.get("merge_commit_sha"))
    return {**report, "detail": "GitHub no confirmó el merge de este PR."}


def sync_merged_branch(root, *, repo, login, branch, expected_sha, merge_commit_sha):
    """Advance local checked-out branch via ff-only to GitHub's verified merge commit when trees match."""
    if not (_SHA.fullmatch(str(expected_sha or "")) and _SHA.fullmatch(str(merge_commit_sha or ""))):
        return {"synced": False, "reason": "SHA de merge no válido."}
    if not branch or branch.casefold() == "team-state" or branch.casefold().startswith(("chat/", "dotchat/")):
        return {"synced": False, "reason": "Rama local no apta para sincronización automática."}
    try:
        local = _local(root)
    except ValueError as exc:
        return {"synced": False, "reason": str(exc)}
    if not local or local["repo"].casefold() != _name(repo).casefold():
        return {"synced": False, "reason": "El repositorio remoto no coincide."}
    if local["branch"] != branch:
        return {"synced": False, "reason": "La rama activa cambió."}
    if local["dirty"]:
        return {"synced": False, "reason": "Hay cambios locales sin guardar."}
    if local["sha"] == merge_commit_sha:
        if git(root, "rev-parse", merge_commit_sha + "^{tree}") != git(root, "rev-parse", expected_sha + "^{tree}"):
            return {"synced": False, "reason": "La rama local contiene cambios fuera de la entrega revisada."}
        return {"synced": True, "sha": merge_commit_sha}
    info = metadata(repo)
    objects = Path(git(root, "rev-parse", "--path-format=absolute", "--git-path", "objects")).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="dotchat-sync-") as tmp:
        _transport(tmp, login, "init", "--quiet", "--bare", "--template=")
        alternates = Path(tmp) / "objects" / "info" / "alternates"
        alternates.parent.mkdir(exist_ok=True)
        alternates.write_bytes(os.fsencode(objects.as_posix()) + b"\n")
        _transport(tmp, login, "fetch", "--no-tags", "--", info["url"] + ".git",
                   f"refs/heads/{branch}:refs/heads/synced-remote")
        observed = git(tmp, "rev-parse", "refs/heads/synced-remote")
        if observed != merge_commit_sha:
            return {"synced": False, "reason": "La rama remota cambió desde la confirmación del merge."}
        # A local bundle is read directly by Git, including on Windows without a shell.
        try:
            git(tmp, "merge-base", "--is-ancestor", local["sha"], observed)
        except ValueError:
            return {"synced": False, "reason": "La rama local y la rama remota han divergido."}
        bundle = str(Path(tmp) / "merge.bundle")
        git(tmp, "bundle", "create", bundle, "refs/heads/synced-remote", "^" + local["sha"])
        git(root, "fetch", "--quiet", "--no-tags", "--", bundle,
            f"refs/heads/synced-remote:refs/remotes/origin/{branch}")
    try:
        git(root, "merge-base", "--is-ancestor", local["sha"], merge_commit_sha)
        merged_tree = git(root, "rev-parse", f"{merge_commit_sha}^{{tree}}")
        expected_tree = git(root, "rev-parse", f"{expected_sha}^{{tree}}")
    except ValueError:
        return {"synced": False, "reason": "El merge remoto contiene cambios fuera de la entrega revisada."}
    if merged_tree != expected_tree:
        return {"synced": False, "reason": "El árbol remoto del merge no coincide con la versión revisada."}
    try:
        git(root, "merge", "--ff-only", "--no-edit", merge_commit_sha)
    except ValueError:
        return {"synced": False, "reason": "No se pudo avanzar fast-forward localmente."}
    return {"synced": True, "sha": merge_commit_sha}


def _publish(root, info, sha, branch, login, *, recheck, reviewed_base=None):
    check(info["can_push"], "Tu cuenta no tiene permiso de escritura en este repositorio.")
    check(info["default_branch"] and info["default_branch"].casefold() != "team-state",
          "El repositorio necesita una rama inicial con código.")
    dst = _branch(branch, info)
    url = info["url"] + ".git"
    src, default = ("refs/heads/" + b for b in (info["branch"], info["default_branch"]))
    previous = "refs/heads/" + delivery_branch(reviewed_base) if reviewed_base else dst
    objects = Path(git(root, "rev-parse", "--path-format=absolute", "--git-path", "objects")).resolve(strict=True)
    check(not re.search(r"[\r\n]", str(objects)), "La ruta de objetos de Git no es compatible.")
    with tempfile.TemporaryDirectory(prefix="dotchat-publish-") as tmp:
        _transport(tmp, login, "init", "--quiet", "--bare", "--template=")
        # Inspect and transmit exactly the same commit graph. A local graft,
        # shallow boundary or replacement ref must not hide ancestors from the review.
        alternates = Path(tmp) / "objects" / "info" / "alternates"
        alternates.parent.mkdir(exist_ok=True)
        alternates.write_bytes(os.fsencode(objects.as_posix()) + b"\n")
        heads = _remote_heads(tmp, login, url, src, default, dst, previous)
        result = dict(repo=info["repo"], branch=branch, sha=sha, url=info["url"] + "/tree/" + quote(branch),
                      compare_url=info["url"] + "/compare/" + quote(info["default_branch"]) + "..." + quote(branch))
        if reviewed_base and heads.get(dst) == sha:
            return result  # The prior push completed, even if its local receipt was lost.
        check(dst not in heads, "Esa rama ya existe. Elige otro nombre.")
        base = heads.get(src) or heads.get(default)
        check(base, "No se pudo comprobar la rama de origen en GitHub.")
        if reviewed_base:
            if base != reviewed_base:
                check(heads.get(previous) == reviewed_base,
                      "La base revisada aún no está en GitHub. Sincroniza la rama o publica primero la entrega anterior.")
                git(tmp, "merge-base", "--is-ancestor", base, reviewed_base)
            base = reviewed_base
        _check_commits(tmp, base, sha)
        _identity(login)
        recheck()
        try:
            # An empty expected value is an atomic create-only lease, even if a
            # concurrent writer creates a branch that is an ancestor of our SHA.
            _transport(tmp, login, "push", "--porcelain", "--recurse-submodules=no",
                       "--force-with-lease=" + dst + ":", "--", url, sha + ":" + dst)
            check(_remote_heads(tmp, login, url, dst).get(dst) == sha, "Versión remota inesperada.")
        except ValueError:
            raise ValueError("No se pudo confirmar la publicación. Comprueba la rama en GitHub antes de repetir.") from None
    return result
