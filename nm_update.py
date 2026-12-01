"""
Actualizar desde la propia app. Sin Qt.

Las versiones son las etiquetas `vX.Y[.Z]` del repositorio de GitHub (las que crea
`tools/release.sh --tag`). Para actualizar:

1. check(): pide la lista de etiquetas a la API de GitHub, elige la versión más alta y, si es
   más nueva que la instalada, baja su CHANGELOG.md para enseñar qué cambia.
2. stage(): baja el código de esa etiqueta (tar.gz de codeload.github.com, por HTTPS), lo
   extrae con la extracción segura de la app y comprueba que es lo que dice ser (install.sh
   y un VERSION con esa versión).
3. La ventana ejecuta `bash install.sh --update` de lo descargado (el instalador de siempre,
   sin preguntas: no instala paquetes de sistema ni la voz) y reinicia la app.

No se comprueba nada automáticamente salvo que el usuario lo active (la app funciona sin
conexión y no tiene por qué llamar a casa).
"""
import json
import re
import shutil
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from nm_common import APP_VERSION, UnsafeArchive, safe_extract

REPO = "PollDev/local_AI_manager"      # se puede cambiar con update.repo en config.json
TAGS_URL = "https://api.github.com/repos/{repo}/tags?per_page=100"
TARBALL_URL = "https://codeload.github.com/{repo}/tar.gz/refs/tags/{tag}"
CHANGELOG_URL = "https://raw.githubusercontent.com/{repo}/{tag}/CHANGELOG.md"
CHECK_EVERY = 24 * 3600                # comprobación automática: como mucho una vez al día
TIMEOUT = 20
MAX_DOWNLOAD = 200 * 1024 * 1024
MAX_NOTES = 6000
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_TAG_RE = re.compile(r"^v?(\d+(?:\.\d+){0,3})$")


class UpdateError(Exception):
    pass


def parse_version(s: str) -> tuple | None:
    """'v1.29.1' / '1.30' → (1, 29, 1) / (1, 30); None si no es una versión."""
    m = _TAG_RE.match((s or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def newer(a: str, b: str) -> bool:
    """¿La versión a es más nueva que b? (1.30 > 1.29.1; 1.30 == 1.30.0)."""
    va, vb = parse_version(a), parse_version(b)
    if va is None or vb is None:
        return False
    n = max(len(va), len(vb))
    return va + (0,) * (n - len(va)) > vb + (0,) * (n - len(vb))


def repo_of(cfg: dict) -> str:
    repo = str(((cfg or {}).get("update") or {}).get("repo") or REPO).strip()
    if repo.startswith("https://github.com/"):
        repo = repo[len("https://github.com/"):].removesuffix(".git").strip("/")
    if not REPO_RE.match(repo):
        raise UpdateError(f"Repositorio no válido: {repo!r} (tiene que ser «usuario/repo»).")
    return repo


def due(cfg: dict, now: float | None = None) -> bool:
    """¿Toca la comprobación automática? Solo si está activada y hace más de un día."""
    up = (cfg or {}).get("update") or {}
    if not up.get("auto"):
        return False
    now = time.time() if now is None else now
    try:
        last = float(up.get("last_check", 0))
    except (TypeError, ValueError):
        last = 0
    return now - last >= CHECK_EVERY


def _get(url: str, opener=None, limit: int = 2 * 1024 * 1024) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": f"local-ai-manager/{APP_VERSION}",
        "Accept": "application/vnd.github+json" if "api.github.com" in url else "*/*"})
    try:
        with (opener or urllib.request.urlopen)(req, timeout=TIMEOUT) as r:
            data = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise UpdateError(f"No existe en GitHub: {url}") from None
        if e.code in (403, 429):
            raise UpdateError("GitHub limita las consultas sin cuenta: prueba dentro de un "
                              "rato.") from None
        raise UpdateError(f"GitHub respondió {e.code}.") from None
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise UpdateError(f"No se pudo contactar con GitHub: {reason}") from None
    if len(data) > limit:
        raise UpdateError("La respuesta es demasiado grande.")
    return data


def latest_tag(tags: list) -> tuple[str, str] | None:
    """(versión, etiqueta) más alta de la lista de la API; ignora lo que no es versión."""
    best = None
    for t in tags if isinstance(tags, list) else []:
        name = t.get("name") if isinstance(t, dict) else None
        if not isinstance(name, str) or parse_version(name) is None:
            continue
        ver = name.lstrip("v")
        if best is None or newer(ver, best[0]):
            best = (ver, name)
    return best


def changes_since(changelog: str, current: str, limit: int = MAX_NOTES) -> str:
    """Las secciones «### X.Y» del CHANGELOG más nuevas que current, recortadas."""
    out, keep = [], False
    for line in changelog.splitlines():
        m = re.match(r"^#{2,3}\s+v?(\d+(?:\.\d+)*)\b", line)
        if m:
            keep = newer(m.group(1), current)
        if keep:
            out.append(line)
    text = "\n".join(out).strip()
    if len(text) > limit:
        text = text[:limit].rsplit("\n", 1)[0] + "\n…"
    return text


def check(cfg: dict, current: str | None = None, opener=None) -> dict | None:
    """{version, tag, repo, url, notes} si hay una versión más nueva que current (la
    instalada si no se dice); None si no."""
    current = current or APP_VERSION
    repo = repo_of(cfg)
    try:
        tags = json.loads(_get(TAGS_URL.format(repo=repo), opener))
    except ValueError:
        raise UpdateError("GitHub ha devuelto algo que no es JSON.") from None
    best = latest_tag(tags)
    if best is None or not newer(best[0], current):
        return None
    ver, tag = best
    try:
        notes = changes_since(_get(CHANGELOG_URL.format(repo=repo, tag=tag), opener)
                              .decode("utf-8", "replace"), current)
    except UpdateError:
        notes = ""
    return {"version": ver, "tag": tag, "repo": repo, "notes": notes,
            "url": TARBALL_URL.format(repo=repo, tag=tag)}


def stage(info: dict, workdir: Path, opener=None, progress=None) -> Path:
    """Baja y extrae la versión; devuelve la carpeta con su install.sh."""
    workdir = Path(workdir)
    shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True)
    archive = workdir / f"{info['tag']}.tar.gz"
    if progress:
        progress(f"Descargando {info['tag']}…")
    archive.write_bytes(_get(info["url"], opener, MAX_DOWNLOAD))
    if progress:
        progress("Extrayendo…")
    dest = workdir / "src"
    try:
        safe_extract(archive, dest)
    except (UnsafeArchive, tarfile.TarError, OSError) as e:
        raise UpdateError(f"El paquete descargado no es válido: {e}") from None
    finally:
        archive.unlink(missing_ok=True)
    tops = [d for d in dest.iterdir() if d.is_dir()]
    src = tops[0] if len(tops) == 1 else dest
    if not (src / "install.sh").is_file() or not (src / "local_ai_manager.py").is_file():
        raise UpdateError("El paquete descargado no trae install.sh: no es Local AI Manager.")
    got = (src / "VERSION").read_text(encoding="utf-8").strip() if (src / "VERSION").is_file() \
        else ""
    if parse_version(got) != parse_version(info["version"]):
        raise UpdateError(f"El paquete dice ser la versión {got or '?'} y se esperaba la "
                          f"{info['version']}.")
    return src


def installer_command(src: Path) -> list[str]:
    return ["bash", str(Path(src) / "install.sh"), "--update"]


def relaunch_script() -> str:
    """sh -c: espera a que se cierre esta instancia (su socket) y abre la nueva.
    Argumentos: $1 socket, $2 lanzador, $3 log."""
    return ('i=0; while [ -S "$1" ] && [ $i -lt 100 ]; do sleep 0.2; i=$((i+1)); done; '
            'exec "$2" >> "$3" 2>&1')
