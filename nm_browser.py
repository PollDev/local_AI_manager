"""
Conexión de las órdenes rápidas con el navegador (Brave, Chrome, Chromium, Vivaldi, Edge…
y Firefox). Sin Qt.

Cómo funciona:
- La extensión `browser_ext/` (se carga una vez en el navegador como «descomprimida»)
  abre al arrancar el programa `nm_browser_host.py` por native messaging. El navegador
  solo deja lanzarlo a esta extensión (su ID va en el manifiesto del programa).
- Ese programa escucha en un socket de archivo de $XDG_RUNTIME_DIR que solo puede usar tu
  usuario. `BrowserLink` se conecta ahí para cada orden.
- La extensión solo entiende órdenes fijas (pestañas, y volumen, me gusta y buscar y
  poner en YouTube y YouTube Music): la app no puede mandarle código.

Aquí también está la instalación: el lanzador del programa y su manifiesto en la carpeta
NativeMessagingHosts de cada navegador de la familia Chromium que haya en el equipo, y en
native-messaging-hosts de Firefox (y LibreWolf, Waterfox). Firefox usa el mismo background.js
con otro manifiesto (Manifest V2 con página de fondo persistente, para que la conexión con el
programa no se corte), que se genera aquí junto con su .xpi.
"""
import json
import os
import shutil
import socket
import stat
import sys
import urllib.parse
import zipfile
from pathlib import Path

from nm_browser_host import socket_dir

HOST_NAME = "com.localaimanager.browser"
EXT_ID = "cnjbflmnigpakbpghbgcmlkhfbonggcd"   # fijo: sale de la clave pública de manifest.json
APP_DIR = Path(__file__).resolve().parent
EXT_SRC = APP_DIR / "browser_ext"
GECKO_ID = "browser@localaimanager"           # ID de la extensión en Firefox
FIREFOX_MIN = "128.0"                         # scripting.executeScript con world MAIN

# navegadores de la familia Firefox: carpeta (dentro de ~) → nombre para mostrar
FIREFOX_BROWSERS = {
    ".mozilla": "Firefox",
    "snap/firefox/common/.mozilla": "Firefox (snap)",
    ".librewolf": "LibreWolf",
    ".waterfox": "Waterfox",
}

# carpetas de configuración conocidas (dentro de ~/.config) → nombre para mostrar
KNOWN_BROWSERS = {
    "BraveSoftware/Brave-Browser": "Brave",
    "BraveSoftware/Brave-Browser-Beta": "Brave Beta",
    "BraveSoftware/Brave-Browser-Nightly": "Brave Nightly",
    "google-chrome": "Google Chrome",
    "google-chrome-beta": "Google Chrome Beta",
    "google-chrome-unstable": "Google Chrome Dev",
    "chromium": "Chromium",
    "vivaldi": "Vivaldi",
    "microsoft-edge": "Microsoft Edge",
    "opera": "Opera",
}

PLAYER_SITES = {"youtube_music": ("music.youtube.com",),
                "youtube": ("www.youtube.com", "youtube.com", "m.youtube.com")}


class BrowserError(Exception):
    pass


def data_dir() -> Path:
    from nm_common import DATA_DIR
    return DATA_DIR


def home_dir() -> Path:
    return Path.home()


def firefox_installed() -> bool:
    return bool(shutil.which("firefox"))


def config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


# ============================================================ instalación
def chromium_dirs() -> list[tuple[str, Path]]:
    """Carpetas de configuración de los navegadores Chromium del equipo: [(nombre, ruta)].
    Las conocidas y cualquier otra de ~/.config con un «Local State» (perfil de Chromium)."""
    base = config_home()
    out, seen = [], set()
    for rel, name in KNOWN_BROWSERS.items():
        p = base / rel
        if p.is_dir():
            out.append((name, p))
            seen.add(p.resolve())
    try:
        cands = [p.parent for p in base.glob("*/Local State")] + \
                [p.parent for p in base.glob("*/*/Local State")]
    except OSError:
        cands = []
    for p in sorted(cands):
        if p.resolve() not in seen:
            out.append((p.name, p))
            seen.add(p.resolve())
    return out


def firefox_dirs() -> list[tuple[str, Path]]:
    """Carpetas de los navegadores Firefox del equipo: [(nombre, ruta)]. ~/.mozilla cuenta
    también si aún no existe pero Firefox está instalado (no se ha abierto nunca)."""
    home = home_dir()
    out = []
    for rel, name in FIREFOX_BROWSERS.items():
        p = home / rel
        if p.is_dir() or (rel == ".mozilla" and firefox_installed()):
            out.append((name, p))
    return out


def firefox_host_manifest(launcher: Path) -> dict:
    return {"name": HOST_NAME,
            "description": "Local AI Manager: órdenes rápidas en el navegador",
            "path": str(launcher), "type": "stdio",
            "allowed_extensions": [GECKO_ID]}


def firefox_manifest() -> dict:
    """Manifiesto para Firefox a partir del de Chromium (mismos permisos y versión)."""
    src = json.loads((EXT_SRC / "manifest.json").read_text(encoding="utf-8"))
    return {"manifest_version": 2, "name": src["name"], "version": src["version"],
            "description": src["description"],
            "browser_specific_settings": {"gecko": {"id": GECKO_ID,
                                                    "strict_min_version": FIREFOX_MIN}},
            "background": {"scripts": ["background.js"], "persistent": True},
            "permissions": src["permissions"] + src["host_permissions"]}


def firefox_ext_dir() -> Path:
    return data_dir() / "browser_ext_firefox"


def firefox_xpi() -> Path:
    return data_dir() / "local-ai-manager-firefox.xpi"


def _write_firefox_ext():
    dst = firefox_ext_dir()
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    manifest = json.dumps(firefox_manifest(), indent=2, ensure_ascii=False) + "\n"
    (dst / "manifest.json").write_text(manifest, encoding="utf-8")
    shutil.copy2(EXT_SRC / "background.js", dst / "background.js")
    xpi = firefox_xpi()
    tmp = xpi.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", manifest)
        z.write(dst / "background.js", "background.js")
    tmp.replace(xpi)


def _host_files() -> list[tuple[str, Path]]:
    """(navegador, manifiesto del programa) en todos los navegadores que hay."""
    return ([(n, d / "NativeMessagingHosts" / f"{HOST_NAME}.json") for n, d in chromium_dirs()]
            + [(n, d / "native-messaging-hosts" / f"{HOST_NAME}.json")
               for n, d in firefox_dirs()])


def host_manifest(launcher: Path) -> dict:
    return {"name": HOST_NAME,
            "description": "Local AI Manager: órdenes rápidas en el navegador",
            "path": str(launcher), "type": "stdio",
            "allowed_origins": [f"chrome-extension://{EXT_ID}/"]}


def launcher_path() -> Path:
    return data_dir() / "browser_host"


def ext_dir() -> Path:
    """Copia de la extensión que se carga en el navegador (fuera de app/, para que una
    reinstalación no la cambie de sitio)."""
    return data_dir() / "browser_ext"


def install(python: str | None = None) -> list[str]:
    """Copia la extensión, crea el lanzador y lo registra en cada navegador. Devuelve los
    nombres de los navegadores donde ha quedado registrado."""
    dst = ext_dir()
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(EXT_SRC, dst)
    launcher = launcher_path()
    launcher.parent.mkdir(parents=True, exist_ok=True)
    launcher.write_text(launcher_text(python), encoding="utf-8")
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR)
    done = []
    for name, d in chromium_dirs():
        hosts = d / "NativeMessagingHosts"
        hosts.mkdir(exist_ok=True)
        (hosts / f"{HOST_NAME}.json").write_text(
            json.dumps(host_manifest(launcher), indent=2), encoding="utf-8")
        done.append(name)
    firefox = firefox_dirs()
    if firefox:
        _write_firefox_ext()
    for name, d in firefox:
        hosts = d / "native-messaging-hosts"
        hosts.mkdir(parents=True, exist_ok=True)
        (hosts / f"{HOST_NAME}.json").write_text(
            json.dumps(firefox_host_manifest(launcher), indent=2), encoding="utf-8")
        done.append(name)
    return done


def installed_in() -> list[str]:
    return [name for name, f in _host_files() if f.is_file()]


def ext_outdated() -> bool:
    """La copia de la extensión (o la de Firefox, si está) no es la de esta versión."""
    try:
        if any((EXT_SRC / f).read_bytes() != (ext_dir() / f).read_bytes()
               for f in ("manifest.json", "background.js")):
            return True
        ff = firefox_ext_dir()
        if ff.exists():
            return ((ff / "background.js").read_bytes() != (EXT_SRC / "background.js").read_bytes()
                    or json.loads((ff / "manifest.json").read_text(encoding="utf-8"))
                    != firefox_manifest())
        return False
    except (OSError, ValueError):
        return True


def launcher_text(python: str | None = None) -> str:
    return ("#!/bin/sh\n# Lo lanza el navegador para la extensión de Local AI Manager\n"
            f'exec "{python or sys.executable}" -I "{APP_DIR / "nm_browser_host.py"}" "$@"\n')


def needs_update() -> bool:
    """La extensión o el lanzador no son los de esta app (otra versión, otra carpeta)."""
    try:
        return ext_outdated() or launcher_path().read_text(encoding="utf-8") != launcher_text()
    except OSError:
        return True


def ext_version() -> str:
    """Versión de la extensión que trae esta app."""
    try:
        return str(json.loads((EXT_SRC / "manifest.json").read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError):
        return ""


def refresh_extension(link: "BrowserLink") -> str:
    """Si la extensión conectada es de otra versión, le pide que se recargue (desde la 1.1
    sabe hacerlo). Devuelve «» si está al día, «reloading» o «outdated» (hay que recargarla
    a mano una vez)."""
    info = link.hello()
    if not info or info.get("version") == ext_version():
        return ""
    try:
        link.call("reload", timeout=3)
        return "reloading"
    except (BrowserError, OSError):
        return "outdated"


def uninstall_paths() -> list[Path]:
    """Lo que deja la instalación: manifiestos, lanzador y copia de la extensión."""
    out = [f for _, f in _host_files() if f.is_file()]
    return out + [p for p in (launcher_path(), ext_dir(), firefox_ext_dir(), firefox_xpi())
                  if p.exists()]


# ============================================================ conexión
class BrowserLink:
    """Cliente de los programas de la extensión que haya en marcha (uno por navegador)."""

    def __init__(self, sock_dir: Path | None = None):
        self.sock_dir = sock_dir
        self._last: dict | None = None

    def sockets(self) -> list[Path]:
        d = self.sock_dir or socket_dir()
        try:
            socks = [p for p in d.glob("*.sock") if p.is_socket()]
        except OSError:
            return []
        return sorted(socks, key=lambda p: p.stat().st_mtime, reverse=True)

    def _call(self, path: Path, cmd: str, args: dict, timeout: float) -> dict:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout + 5)
        try:
            s.connect(str(path))
            s.sendall(json.dumps({"cmd": cmd, "args": args, "timeout": timeout}).encode() + b"\n")
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
        finally:
            s.close()
        try:
            return json.loads(buf or b"{}")
        except ValueError as e:
            raise BrowserError(f"respuesta no válida: {e}") from e

    def hello(self) -> dict | None:
        """{browser, version, pid} del primer navegador conectado, o None. Los sockets de
        programas que ya no están se borran."""
        for p in self.sockets():
            try:
                info = self._call(p, "hello", {}, 2)
            except OSError:
                try:
                    p.unlink()                      # programa muerto: socket huérfano
                except OSError:
                    pass
                continue
            if "error" not in info:
                self._last = {"path": p, **info}
                return info
        self._last = None
        return None

    def connected(self) -> bool:
        return self.hello() is not None

    def call(self, cmd: str, args: dict | None = None, timeout: float = 10) -> dict:
        """Una orden a la extensión. BrowserError si no hay navegador conectado o falla."""
        if not self._last or not Path(self._last["path"]).exists():
            if not self.hello():
                raise BrowserError("no hay ningún navegador conectado")
        try:
            res = self._call(self._last["path"], cmd, args or {}, timeout)
        except OSError:
            self._last = None
            if not self.hello():
                raise BrowserError("no hay ningún navegador conectado") from None
            res = self._call(self._last["path"], cmd, args or {}, timeout)
        if res.get("error"):
            raise BrowserError(str(res["error"]))
        return res

    def tabs(self) -> list[dict]:
        return list(self.call("tabs").get("tabs") or [])


# ============================================================ elegir pestaña
def host_of(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def site_of(tab: dict) -> str:
    """youtube_music | youtube | «» según la dirección de la pestaña."""
    h = host_of(tab.get("url", ""))
    for key, hosts in PLAYER_SITES.items():
        if h in hosts:
            return key
    return ""


def player_tab(tabs: list[dict], site: str = "") -> dict | None:
    """La pestaña de YouTube o YouTube Music a la que se refiere una orden de volumen o de
    me gusta: la que suena, si no la activa de la ventana con el foco, si no cualquiera
    (YouTube Music antes que YouTube)."""
    cands = [t for t in tabs if site_of(t) and (not site or site_of(t) == site)]
    if not cands:
        return None
    for test in (lambda t: t.get("audible"),
                 lambda t: t.get("active") and t.get("focused"),
                 lambda t: site_of(t) == "youtube_music",
                 lambda t: True):
        hit = [t for t in cands if test(t)]
        if hit:
            return hit[0]
    return None


def tab_for_url(tabs: list[dict], url: str) -> dict | None:
    """Una pestaña abierta del mismo sitio (para ir a ella en vez de abrir otra)."""
    h = host_of(url).removeprefix("www.")
    if not h:
        return None
    same = [t for t in tabs if host_of(t.get("url", "")).removeprefix("www.") == h]
    if not same:
        return None
    path = urllib.parse.urlsplit(url).path.rstrip("/")
    exact = [t for t in same if urllib.parse.urlsplit(t["url"]).path.rstrip("/").startswith(path)]
    pick = exact or same
    focused = [t for t in pick if t.get("focused") and t.get("active")]
    return (focused or pick)[0]


TAB_STOP = {"la", "el", "lo", "los", "las", "de", "del", "en", "y", "a", "al", "que", "un", "una",
            "pestana", "pestanas", "tab", "brave", "chrome", "chromium", "navegador", "barra",
            "punto", "reproducir"}


def find_tabs(tabs: list[dict], spec: str, normalize) -> list[dict]:
    """Pestañas que encajan con lo dicho («youtube», «la de gmail», «el correo», o el
    título dictado). Primero todas las palabras tal cual; si no, por parecido: el dictado
    deforma los títulos («la zaga de baldoria» por «la saga de Valdoria»), así que
    cuenta cuántas palabras dichas se parecen a alguna del título."""
    import difflib
    words = [w for w in normalize(spec).split() if w not in TAB_STOP]
    if not words:
        return []

    def hay_of(t):
        host = host_of(t.get("url", "")).removeprefix("www.")
        return normalize(t.get("title", "")) + " " + normalize(host.replace(".", " "))

    out = [t for t in tabs if all(w in hay_of(t).split() or w in hay_of(t) for w in words)]
    # «youtube» no debe coger YouTube Music si hay YouTube a secas
    if out and words == ["youtube"]:
        plain = [t for t in out if site_of(t) == "youtube"]
        out = plain or out
    if out:
        return out
    useful = [w for w in words if len(w) >= 3 or w.isdigit()]
    if len(useful) < 2:
        return []
    scored = []
    for t in tabs:
        toks = hay_of(t).split()
        hits = 0.0
        for w in useful:
            best = max((difflib.SequenceMatcher(None, w, x).ratio() for x in toks), default=0)
            hits += 1 if best >= 0.8 else (0.5 if best >= 0.65 else 0)
        scored.append((hits / len(useful), t))
    scored.sort(key=lambda x: -x[0])
    best = scored[0][0] if scored else 0
    if best < 0.5:
        return []
    # solo si destaca: la mejor y las que empatan casi con ella
    return [t for sc, t in scored if sc >= best - 0.1]
