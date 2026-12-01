"""
Órdenes rápidas (modo «bot», estilo Siri / Google Assistant).

«Abre la calculadora», «abre el editor de texto», «pon YouTube Music», «busca lofi en
YouTube Music», «pausa la música», «sube el volumen», «cierra la calculadora»…

- Camino rápido sin modelo: reglas en español + búsqueda aproximada entre las apps
  instaladas (archivos .desktop). Responde al momento.
- Camino de respaldo con el modelo (si el servidor está listo): elige UNA acción de una
  lista cerrada mediante un esquema JSON. El modelo nunca escribe comandos: solo nombra
  una app instalada, un sitio de la lista, una acción de música o de volumen.
- Memoria corta: las últimas órdenes (y lo que pasó) se recuerdan unos minutos. Así
  «otra vez», «ciérrala» o «y ahora divídelo entre dos» se entienden. Las referencias
  claras se resuelven por reglas; el resto, el modelo con el historial delante.
- Carpetas: «abre Descargas», «abre la carpeta de documentos», «abre la papelera» (carpetas
  XDG, las del asistente y las de Blender, y por nombre las de la carpeta personal).
- Temporizadores y recordatorios: «pon un temporizador de 10 minutos», «recuérdame en media
  hora sacar la pizza», «despiértame mañana a las 7», «¿cuánto queda?», «cancela el
  temporizador». Los guarda un TimerStore (nm_timers) y avisa la pestaña Órdenes.
- Navegador (con la extensión, ver nm_browser): reconoce las pestañas abiertas («ve a la
  pestaña de Gmail», «cierra esta pestaña», «¿qué pestañas tengo?»), va a la pestaña de un
  sitio si ya está abierta y, en YouTube y YouTube Music, sube o baja el volumen del vídeo,
  da «me gusta», dice qué suena y busca y pone lo que se le pida en su propia pestaña.
- Escribir en otra app: «abre el editor de texto» y luego «escribe dentro: hola», «en la
  calculadora escribe 1955 por 3», «pulsa intro». Con xdotool (X11): trae la ventana al
  frente y teclea. Nunca en una terminal (podría ejecutar órdenes).
- Las webs se abren en el navegador por defecto (xdg-settings). Si ya está abierto, la
  página sale en una pestaña nueva de su ventana (así funcionan Chromium, Brave y
  Firefox al recibir una URL) y se trae la ventana al frente.

Sin Qt: se usa desde la pestaña Órdenes, desde las pestañas de asistente y desde
`local-ai-manager --do "…"`.
"""
import configparser
import dataclasses
import datetime as dt
import difflib
import gettext
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from nm_browser import (BrowserError, BrowserLink, PLAYER_SITES, find_tabs, player_tab,
                        site_of, tab_for_url)
from nm_timers import (MAX_SECONDS, TimerStore, find_clock, find_duration, fmt_clock,
                       fmt_duration, strip_day_words, words_to_numbers)

# ============================================================ sitios
# clave → {name, url, search (opcional, {q}), aliases}
DEFAULT_SITES = {
    "youtube_music": {"name": "YouTube Music", "url": "https://music.youtube.com",
                      "search": "https://music.youtube.com/search?q={q}",
                      "aliases": ["youtube music", "yt music", "musica de youtube",
                                  "youtube musica", "you tube music"]},
    "youtube": {"name": "YouTube", "url": "https://www.youtube.com",
                "search": "https://www.youtube.com/results?search_query={q}",
                "aliases": ["youtube", "you tube", "yutub"]},
    "google": {"name": "Google", "url": "https://www.google.com",
               "search": "https://www.google.com/search?q={q}",
               "aliases": ["google", "gugel"]},
    "brave_search": {"name": "Brave Search", "url": "https://search.brave.com",
                     "search": "https://search.brave.com/search?q={q}",
                     "aliases": ["brave search", "buscador de brave"]},
    "gmail": {"name": "Gmail", "url": "https://mail.google.com",
              "aliases": ["gmail", "correo", "mi correo", "el correo"]},
    "maps": {"name": "Google Maps", "url": "https://www.google.com/maps",
             "search": "https://www.google.com/maps/search/{q}",
             "aliases": ["google maps", "maps", "mapas", "mapa"]},
    "translate": {"name": "Traductor de Google", "url": "https://translate.google.com",
                  "aliases": ["traductor", "traductor de google", "google translate"]},
    "drive": {"name": "Google Drive", "url": "https://drive.google.com",
              "aliases": ["google drive", "drive"]},
    "calendar": {"name": "Google Calendar", "url": "https://calendar.google.com",
                 "aliases": ["calendario", "google calendar", "calendario de google"]},
    "wikipedia": {"name": "Wikipedia", "url": "https://es.wikipedia.org",
                  "search": "https://es.wikipedia.org/w/index.php?search={q}",
                  "aliases": ["wikipedia", "la wikipedia"]},
    "github": {"name": "GitHub", "url": "https://github.com",
               "search": "https://github.com/search?q={q}",
               "aliases": ["github", "git hub"]},
    "blender_manual": {"name": "Manual de Blender",
                       "url": "https://docs.blender.org/manual/es/latest/",
                       "search": "https://docs.blender.org/manual/es/latest/search.html?q={q}",
                       "aliases": ["manual de blender", "documentacion de blender"]},
    "twitch": {"name": "Twitch", "url": "https://www.twitch.tv",
               "aliases": ["twitch"]},
    "whatsapp": {"name": "WhatsApp Web", "url": "https://web.whatsapp.com",
                 "aliases": ["whatsapp", "whatsapp web", "guasap"]},
}
MUSIC_SITE = "youtube_music"          # «pon música de…», «reproduce…»
DEFAULT_SEARCH = "google"             # «busca X» sin decir dónde

# palabras que no cambian la orden
LEAD_WORDS = ("oye", "hey", "eh", "nemo", "nemotron", "asistente", "venga", "vale",
              "ahora", "y ahora", "y", "luego", "despues", "tambien", "a ver", "bueno", "pues",
              "por favor", "porfa", "porfi", "puedes", "podrias", "me puedes", "me podrias",
              "quiero que", "necesito que", "haz el favor de")
TAIL_WORDS = ("por favor", "porfa", "porfi", "gracias", "ahora", "ya", "rapido")
ARTICLES = ("el programa", "la aplicacion", "la app", "el", "la", "los", "las", "un",
            "una", "mi", "programa", "aplicacion", "app")

# pseudónimos de las apps por defecto del sistema
DEFAULT_ROLES = {
    "browser": ["navegador", "navegador web", "el navegador", "internet", "browser"],
    "files": ["explorador de archivos", "gestor de archivos", "archivos", "explorador",
              "mis archivos", "nemo"],
    "text": ["editor de texto", "editor de textos", "bloc de notas", "editor"],
    "terminal": ["terminal", "consola", "la terminal", "una terminal"],
}
ROLE_MIME = {"files": "inode/directory", "text": "text/plain"}

# carpetas de usuario (xdg-user-dirs) y cómo se dicen
FOLDER_ALIASES = {
    "DOWNLOAD": ["descargas", "mis descargas", "downloads"],
    "DOCUMENTS": ["documentos", "mis documentos", "documents"],
    "PICTURES": ["imagenes", "mis imagenes", "fotos", "mis fotos", "pictures"],
    "MUSIC": ["musica", "mi musica", "music"],
    "VIDEOS": ["videos", "mis videos"],
    "DESKTOP": ["escritorio", "desktop"],
    "TEMPLATES": ["plantillas", "templates"],
    "PUBLICSHARE": ["publico", "carpeta publica", "public"],
}
HOME_ALIASES = ["carpeta personal", "mi carpeta personal", "mi carpeta", "carpeta de usuario",
                "carpeta del usuario", "carpeta principal", "home", "inicio"]
TRASH_ALIASES = ["papelera", "papelera de reciclaje", "la papelera"]
TRASH_URI = "trash:///"

# sonidos de aviso (el primero que exista)
ALARM_SOUNDS = ["/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga",
                "/usr/share/sounds/freedesktop/stereo/complete.oga",
                "/usr/share/sounds/freedesktop/stereo/bell.oga"]

# lanzadores que no dicen qué programa es (para deducir la clase de ventana)
WRAPPERS = {"env", "sh", "bash", "flatpak", "snap", "gtk-launch", "gio", "exo-open"}


# ============================================================ texto
def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def normalize(s: str) -> str:
    s = strip_accents((s or "").lower())
    s = re.sub(r"[^a-z0-9ñ]+", " ", s)
    return " ".join(s.split())


def _sing(tok: str) -> str:
    return tok[:-1] if len(tok) > 3 and tok.endswith("s") else tok


def tokens(s: str) -> list[str]:
    return [_sing(t) for t in normalize(s).split()]


def _strip_words(text: str, words, lead: bool) -> str:
    changed = True
    while changed and text:
        changed = False
        for w in sorted(words, key=len, reverse=True):
            if lead and (text == w or text.startswith(w + " ")):
                text = text[len(w):].strip()
                changed = True
            elif not lead and (text == w or text.endswith(" " + w)):
                text = text[: len(text) - len(w)].strip()
                changed = True
    return text


def clean_command(text: str) -> str:
    """Normaliza y quita saludos, cortesías y relleno del principio y del final."""
    t = normalize(text)
    t = _strip_words(t, LEAD_WORDS, lead=True)
    t = _strip_words(t, TAIL_WORDS, lead=False)
    return t


def strip_articles(t: str) -> str:
    return _strip_words(t, ARTICLES, lead=True)


FILE_RE = re.compile(r"(?:^|[\s/~])[\w.-]*\.(?:py|blend\d?|txt|md|json|png|jpe?g|webp|gif|"
                     r"tga|tiff?|exr|fbx|obj|glb|gltf|abc|usd[az]?|zip|pdf|sh|csv|toml|cfg|"
                     r"ini|log|mp[34]|wav|mkv|webm|svg|odt|docx?|xlsx?)\b|(?:^|\s)~?/[\w.]", re.I)


def looks_like_file(text: str) -> bool:
    """«abre rig.py», «abre ~/Descargas»: es para el asistente de archivos, no una orden."""
    return bool(FILE_RE.search(text or ""))




def find_domain(raw: str) -> str | None:
    """«github.com», «github punto com» (como lo transcribe Whisper) → URL https."""
    t = strip_accents(raw.lower().strip().rstrip("."))
    t = re.sub(r"\s+punto\s+", ".", t)
    m = re.search(r"((?:https?://)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|es|org|net|io|tv|"
                  r"dev|app|ai|eu|info|me|co|gg)(?:/\S*)?)\b", t)
    if not m:
        return None
    d = m.group(1)
    return d if d.startswith("http") else "https://" + d


def restore_words(raw: str, phrase: str) -> str:
    """Devuelve `phrase` (normalizada) con las palabras como se escribieron en `raw`
    (tildes, eñes, mayúsculas): «llamar a mama» → «llamar a mamá»."""
    orig = re.findall(r"[^\W_]+", raw or "")
    norm = [normalize(w) for w in orig]
    out, i = [], 0
    for w in phrase.split():
        j = next((k for k in range(i, len(norm)) if norm[k] == w), None)
        if j is None:
            out.append(w)
        else:
            out.append(orig[j])
            i = j + 1
    return " ".join(out)


def xdg_user_dirs() -> dict[str, str]:
    """Las carpetas de usuario de ~/.config/user-dirs.dirs (DOWNLOAD → /home/…/Descargas).
    Las que apuntan a la carpeta personal están desactivadas y no cuentan."""
    home = Path.home()
    base = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    out = {}
    try:
        text = (base / "user-dirs.dirs").read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        m = re.match(r'\s*XDG_(\w+)_DIR="(.*)"\s*$', line)
        if not m:
            continue
        path = m.group(2).replace("$HOME", str(home))
        if path.startswith("/") and Path(path).resolve() != home.resolve():
            out[m.group(1)] = path
    return out


# ============================================================ apps (.desktop)
@dataclass
class App:
    id: str                      # p. ej. «org.gnome.Calculator.desktop»
    path: str
    name: str
    names: list[str] = field(default_factory=list)      # todos los idiomas útiles
    generic: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    exec: str = ""
    wmclass: str = ""
    terminal: bool = False

    @property
    def stem(self) -> str:
        return self.id.removesuffix(".desktop")

    def exec_name(self) -> str:
        """Nombre del programa real («brave-origin», «xed»), saltando envoltorios."""
        try:
            parts = shlex.split(self.exec)
        except ValueError:
            parts = self.exec.split()
        for p in parts:
            if p.startswith("--command="):
                return p.split("=", 1)[1]
        wrapped = bool(parts) and os.path.basename(parts[0]) in WRAPPERS
        for i, p in enumerate(parts):
            base = os.path.basename(p)
            if ("=" in p and i == 0) or base in WRAPPERS or p.startswith(("-", "@@", "%")):
                continue
            if wrapped and base.count(".") >= 2:              # id de flatpak
                return base.rsplit(".", 1)[-1].lower()
            if wrapped and p in ("run", "exec"):
                continue
            return base
        return ""

    def window_classes(self) -> set[str]:
        c = {self.wmclass.lower(), self.exec_name().lower(), self.stem.lower(),
             self.stem.rsplit(".", 1)[-1].lower()}
        return {x for x in c if x}


def desktop_dirs() -> list[Path]:
    home = Path.home()
    data_home = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
    data_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    dirs = [data_home / "applications",
            data_home / "flatpak/exports/share/applications"]
    dirs += [Path(d) / "applications" for d in data_dirs.split(":") if d]
    dirs += [Path("/var/lib/flatpak/exports/share/applications"),
             Path("/var/lib/snapd/desktop/applications")]
    seen, out = set(), []
    for d in dirs:
        if d not in seen:
            seen.add(d)
            out.append(d)
    return out


LOCALE_DIRS = ["/usr/share/locale", "/usr/share/locale-langpack"]
_GT_CACHE: dict = {}


def _languages() -> list[str]:
    out = []
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        for part in (os.environ.get(var) or "").split(":"):
            lang = part.split(".")[0]
            if lang and lang not in ("C", "POSIX") and lang not in out:
                out.append(lang)
    for lang in ("es_ES", "es"):                 # la app habla español
        if lang not in out:
            out.append(lang)
    return out


def _translator(domain: str):
    """Traducciones de un .desktop que no las lleva dentro (X-Ubuntu-Gettext-Domain,
    X-GNOME-Gettext-Domain): en Mint y Ubuntu muchas apps las tienen en los .mo."""
    if domain not in _GT_CACHE:
        tr = None
        for d in LOCALE_DIRS:
            try:
                tr = gettext.translation(domain, localedir=d, languages=_languages())
                break
            except (OSError, ValueError):
                continue
        _GT_CACHE[domain] = tr
    return _GT_CACHE[domain]


def _locale_values(sec, key: str) -> list[str]:
    vals = []
    for k in (f"{key}[es_ES]", f"{key}[es]"):
        v = sec.get(k)
        if v and v not in vals:
            vals.append(v)
    base = sec.get(key)
    domain = (sec.get("X-Ubuntu-Gettext-Domain") or sec.get("X-GNOME-Gettext-Domain") or
              sec.get("X-Debian-Gettext-Domain") or "")
    if base and domain:
        tr = _translator(domain)
        v = tr.gettext(base) if tr else base
        if v and v not in vals:
            vals.append(v)
    if base and base not in vals:
        vals.append(base)
    return vals


# nombres en español de apps que a veces solo traen el inglés
ES_ALIASES = {"calculadora": "calculator", "editor de texto": "text editor",
              "editor de textos": "text editor", "archivos": "files",
              "configuracion": "settings", "ajustes": "settings",
              "monitor del sistema": "system monitor", "capturas de pantalla": "screenshot",
              "visor de imagenes": "image viewer", "reproductor de video": "video player",
              "reproductor de musica": "music player", "calendario": "calendar",
              "reloj": "clock", "tiempo": "weather", "mapa de caracteres": "character map",
              "gestor de actualizaciones": "update manager", "camara": "camera"}


def parse_desktop(path: Path, app_id: str) -> App | None:
    cp = configparser.RawConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    try:
        cp.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError, OSError):
        return None
    if not cp.has_section("Desktop Entry"):
        return None
    sec = cp["Desktop Entry"]
    if sec.get("Type", "Application") != "Application":
        return None
    if sec.get("NoDisplay", "").lower() == "true" or sec.get("Hidden", "").lower() == "true":
        return None
    desk = {"X-Cinnamon", "Cinnamon", "GNOME", "X-GNOME"}
    only = set(filter(None, sec.get("OnlyShowIn", "").split(";")))
    if only and not (only & desk):
        return None
    exe = sec.get("Exec", "")
    if not exe:
        return None
    try_exec = sec.get("TryExec")
    if try_exec and not (shutil.which(try_exec) or Path(try_exec).exists()):
        return None
    names = _locale_values(sec, "Name")
    if not names:
        return None
    kw = []
    for v in _locale_values(sec, "Keywords"):
        kw += [k.strip() for k in v.split(";") if k.strip()]
    return App(id=app_id, path=str(path), name=names[0], names=names,
               generic=_locale_values(sec, "GenericName"), keywords=kw, exec=exe,
               wmclass=sec.get("StartupWMClass", ""),
               terminal=sec.get("Terminal", "").lower() == "true")


class AppIndex:
    """Apps instaladas, con la prioridad de XDG (las del usuario tapan a las del sistema)."""

    def __init__(self, dirs: list[Path] | None = None):
        self.dirs = dirs
        self.apps: dict[str, App] = {}
        self.loaded = 0.0

    def load(self, force: bool = False) -> "AppIndex":
        if not force and self.apps and time.time() - self.loaded < 120:
            return self
        apps: dict[str, App] = {}
        for d in (self.dirs if self.dirs is not None else desktop_dirs()):
            if not d.is_dir():
                continue
            for p in sorted(d.rglob("*.desktop")):
                app_id = str(p.relative_to(d)).replace("/", "-")
                if app_id in apps:
                    continue
                app = parse_desktop(p, app_id)
                if app:
                    apps[app_id] = app
                else:
                    apps.setdefault(app_id, None)        # oculta: tapa a las de detrás
        self.apps = {k: v for k, v in apps.items() if v}
        self.loaded = time.time()
        return self

    def get(self, app_id: str) -> App | None:
        if not app_id:
            return None
        self.load()
        return self.apps.get(app_id if app_id.endswith(".desktop") else app_id + ".desktop")

    def names(self) -> list[str]:
        self.load()
        return sorted({a.name for a in self.apps.values()}, key=str.lower)

    def match(self, query: str) -> tuple[App | None, int]:
        """La app que mejor encaja con lo dicho y su puntuación (0-100)."""
        self.load()
        best, score = None, 0
        for app in self.apps.values():
            s = score_app(query, app)
            if s > score or (s == score and best and len(app.name) < len(best.name)):
                best, score = app, s
        return (best, score) if best else (None, 0)


def score_app(query: str, app: App) -> int:
    en = ES_ALIASES.get(normalize(query))
    if en:                                       # «calculadora» también como «calculator»
        return max(_score_app(query, app), _score_app(en, app))
    return _score_app(query, app)


def _score_app(query: str, app: App) -> int:
    q = tokens(query)
    if not q:
        return 0
    qs = " ".join(q)
    cands = [(n, 100, 78) for n in app.names] + [(g, 92, 72) for g in app.generic] + \
            [(app.stem.rsplit(".", 1)[-1], 88, 0), (app.exec_name(), 88, 0)] + \
            [(k, 85, 0) for k in app.keywords]
    best = 0
    for text, exact, partial in cands:
        c = tokens(text)
        if not c:
            continue
        cs = " ".join(c)
        if cs == qs:
            best = max(best, exact)
            continue
        if partial:
            if set(q) <= set(c) and any(len(t) >= 3 for t in q):
                best = max(best, partial + int(10 * len(q) / len(c)))
            elif set(c) <= set(q) and len(q) - len(c) <= 1 and len(cs) >= 4:
                best = max(best, partial - 4)
            elif len(q) == 1 and len(qs) >= 4 and any(t.startswith(qs) for t in c):
                best = max(best, partial - 8)
        r = difflib.SequenceMatcher(None, qs, cs).ratio()
        if r >= 0.86:
            best = max(best, int(55 + 25 * r))
    return best


# ============================================================ sistema
def clean_env() -> dict:
    """Entorno para lanzar programas: sin el venv de la app."""
    env = dict(os.environ)
    venv = env.pop("VIRTUAL_ENV", "")
    for k in ("PYTHONHOME", "PYTHONPATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "QT_PLUGIN_PATH"):
        env.pop(k, None)
    if venv:
        env["PATH"] = ":".join(p for p in env.get("PATH", "").split(":")
                               if not p.startswith(venv))
    return env


class Runner:
    """Ejecuta programas. Las pruebas lo sustituyen para ver qué se habría lanzado."""

    def which(self, name: str) -> bool:
        return shutil.which(name) is not None

    def run(self, cmd: list[str], timeout: float = 4) -> tuple[int, str]:
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                               env=clean_env())
            return p.returncode, (p.stdout or "") + (p.stderr or "")
        except (OSError, subprocess.SubprocessError) as e:
            return 127, str(e)

    def spawn(self, cmd: list[str]) -> None:
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, env=clean_env(),
                         cwd=str(Path.home()))

    def later(self, seconds: float, fn) -> None:
        threading.Timer(seconds, fn).start()


def exec_command(app: App, args: list[str] | None = None) -> list[str]:
    """Exec de un .desktop con sus códigos de campo resueltos (especificación freedesktop)."""
    args = list(args or [])
    try:
        parts = shlex.split(app.exec)
    except ValueError:
        parts = app.exec.split()
    out, used = [], False
    for p in parts:
        if p in ("@@u", "@@", "@@f"):           # marcas de flatpak
            continue
        if p in ("%u", "%f"):
            out += args[:1]
            used = True
        elif p in ("%U", "%F"):
            out += args
            used = True
        elif p == "%i":
            continue
        elif p == "%c":
            out.append(app.name)
        elif p == "%k":
            out.append(app.path)
        elif re.fullmatch(r"%[dDnNvm]", p):
            continue
        else:
            out.append(p.replace("%%", "%"))
    if args and not used:
        out += args
    return [p for p in out if p != "--new-window"]


@dataclass
class Window:
    id: str
    wm_class: str
    title: str


@dataclass
class Result:
    ok: bool
    message: str


# ============================================================ acciones
@dataclass
class Action:
    kind: str                   # open_app, open_url, search, media, volume, close_app, blender, reply
    target: str = ""            # media: play/pause/toggle/next/previous · volume: up/down/mute/unmute/NN
    query: str = ""
    app: App | None = None
    url: str = ""
    label: str = ""
    new: bool = False           # «abre otra terminal»: no reutilizar la ventana
    explicit: bool = True       # búsqueda con sitio o «música» dicho (no «busca X» a secas)
    source: str = "rules"       # rules | model | memory
    path: str = ""              # open_folder: la carpeta
    seconds: int = 0            # timer: duración (0 = a una hora: `due`)
    due: float = 0.0            # timer a una hora (epoch)
    value: int = 0              # player: volumen pedido (volume_set) o cuánto subir/bajar
    keys: tuple = ()            # type: teclas después del texto («y pulsa intro»)
    play: bool = False          # search: poner el primer resultado (no solo buscar)
    voice: bool = False         # se pidió hablando (el aviso se dirá en voz alta)
    pc_fallback: bool = False   # player: «la música» sin YouTube abierto → volumen del PC

    def describe(self) -> str:
        return {"open_app": f"abrir {self.label}", "open_url": f"abrir {self.label}",
                "search": f"buscar «{self.query}» en {self.label}",
                "media": f"música: {self.target}", "volume": f"volumen: {self.target}",
                "close_app": f"cerrar {self.label}", "blender": "abrir Blender",
                "open_folder": f"abrir la carpeta {self.label}",
                "timer": f"poner {self.label}", "timers": f"temporizadores: {self.target}",
                "tab": f"pestañas: {self.target}", "player": f"reproductor: {self.target}",
                "type": f"escribir en {self.label or 'la ventana'}",
                "reply": self.label}.get(self.kind, self.kind)


OPEN_RE = re.compile(r"^(?:abre(?:me|nos)?|abra|abrir|abreme|lanza(?:me)?|ejecuta(?:me)?|"
                     r"inicia(?:me)?|arranca(?:me)?|ensename|muestrame|entra en|entra a|"
                     r"ve a|vete a|llevame a|ir a|quiero ver|carga(?:me)?)\s+(.+)$")
PUT_RE = re.compile(r"^(pon(?:me|nos)?|reproduce(?:me)?|toca|escuchar|quiero escuchar)\s+(.+)$")
SEARCH_RE = re.compile(r"^(?:busca(?:me)?|buscar|encuentra(?:me)?|googlea)\s+(.+?)"
                       r"(?:\s+en\s+(?:el\s+|la\s+)?(.+))?$")
CLOSE_RE = re.compile(r"^(?:cierra(?:me)?|cerrar|quita(?:me)?|mata)\s+(.+)$")
IN_BROWSER_RE = re.compile(r"\s+en\s+(?:el\s+)?(?:navegador|brave(?:\s+origin)?|firefox|chrome|"
                           r"chromium|internet)$")
NEW_RE = re.compile(r"^(?:otra|otro|una nueva|un nuevo|nueva|nuevo)\s+")

MEDIA_RULES = [
    (re.compile(r"^(?:repite|repetir|vuelve a poner(?:me)?|pon(?:me)? otra vez|pon(?:me)? de "
                r"nuevo|vuelve a empezar|empieza)\s+(?:la\s+|esta\s+|esa\s+)?(?:cancion|"
                r"tema|pista)(?:\s+(?:otra vez|de nuevo|desde el principio))?$|"
                r"^(?:otra vez|de nuevo)\s+(?:la\s+|esta\s+|esa\s+)?(?:cancion|tema)$|"
                r"^(?:la\s+|esta\s+)?(?:cancion|tema)\s+(?:otra vez|de nuevo|desde el "
                r"principio)$|^desde el principio$"), "restart"),
    (re.compile(r"^(?:pausa|pausar|para|parar|deten|detener|stop)(?:\s+(?:la|el)?\s*"
                r"(?:musica|cancion|reproduccion|video|audio|tema))?$"), "pause"),
    (re.compile(r"^(?:pon\s+)?(?:la\s+)?(?:musica|cancion)\s+en\s+pausa$"), "pause"),
    (re.compile(r"^(?:reanuda|reanudar|continua|continuar|sigue|seguir|play|dale|"
                r"dale al play|dale a play|reproduce|quita la pausa|vuelve a poner|"
                r"sigue reproduciendo|continua reproduciendo|sigue poniendo)"
                r"(?:\s+(?:con|a))?(?:\s+(?:la|el|esta|este)?\s*(?:musica|cancion|"
                r"reproduccion|video|audio))?$"), "play"),
    (re.compile(r"^(?:pon(?:me)?\s+|pasa\s+a\s+|ve\s+a\s+)?(?:la\s+|el\s+)?(?:siguiente|proxima|"
                r"proximo)(?:\s+(?:cancion|tema|pista|video))?$|"
                r"^(?:pasa|salta|cambia)(?:\s+(?:de|la|el))?\s*(?:cancion|tema|pista)?"
                r"(?:\s+siguiente)?$|^otra cancion$"), "next"),
    (re.compile(r"^(?:pon(?:me)?\s+|vuelve\s+a\s+)?(?:la\s+|el\s+)?(?:anterior)(?:\s+(?:cancion|"
                r"tema|pista|video))?$|"
                r"^(?:cancion|tema|pista)\s+anterior$|^vuelve a la (?:cancion )?anterior$"),
     "previous"),
]
# verbos de música que el dictado deforma («renadua» → reanuda)
MEDIA_VERBS = ("reanuda", "continua", "pausa", "siguiente", "anterior", "reproduce",
               "sigue", "para")


def fix_media_verb(t: str) -> str:
    """Corrige la primera palabra si se parece mucho a un verbo de música."""
    first, _, rest = t.partition(" ")
    if len(first) < 5 or first in MEDIA_VERBS:
        return t
    for v in MEDIA_VERBS:                       # letras cambiadas de sitio: «renadua»
        if sorted(first) == sorted(v) and first[0] == v[0]:
            return (v + " " + rest).strip()
    best = max(MEDIA_VERBS, key=lambda v: difflib.SequenceMatcher(None, first, v).ratio())
    if difflib.SequenceMatcher(None, first, best).ratio() >= 0.8:
        return (best + " " + rest).strip()
    return t


# el modelo a veces «contesta» lo que haría en vez de elegir la acción: «Pausando la música»
REPLY_AS_MEDIA = [(re.compile(r"^(?:reanudando|reproduciendo|continuando|poniendo|dando al play|"
                              r"le doy al play|reanudo|reproduzco|continuo)\b"), "play"),
                  (re.compile(r"^(?:pausando|parando|deteniendo|pauso|paro)\b"), "pause"),
                  (re.compile(r"^(?:pasando a la siguiente|siguiente|paso a la siguiente)\b"),
                   "next")]

REPLY_VOLUME_VERBS = {"bajando": "baja", "bajo": "baja", "subiendo": "sube", "subo": "sube",
                      "silenciando": "silencia", "silencio": "silencia", "ajustando": "ajusta",
                      "ajusto": "ajusta", "poniendo": "pon", "pongo": "pon"}

# «… en YouTube Music», «… que está puesta en YouTube», «… de la pestaña de YouTube»:
# la orden de música es para esa pestaña (se quita para reconocer la orden)
MEDIA_SITE_RE = re.compile(r"\s+(?:(?:que|lo que)\s+(?:esta|tengo|hay)\s+(?:puesta?s?|puesto|"
                           r"abierta?|sonando)\s+)?(?:(?:en|de|del|a)\s+)?(?:la\s+)?(?:pestana\s+de\s+|"
                           r"ventana\s+de\s+)?(youtube music|youtube)$")
# «ponme la música de YouTube Music»: seguir con lo que hay ahí (no buscar «youtube music»)
MEDIA_SITE_PLAY_RE = re.compile(r"^(?:pon(?:me|ga|gas)?|me pongas?|me ponga|reproduce(?:me)?|"
                                r"dale|sigue con|continua con|vuelve a)\s+(?:a\s+)?(?:la\s+)?"
                                r"(?:musica|cancion|reproduccion)\s+(?:de|en|del)\s+(?:la\s+)?"
                                r"(?:pestana\s+de\s+)?(youtube music|youtube)$")

VOLUME_RULES = [
    (re.compile(r"^(?:sube|subir|aumenta|mas)(?:\s+(?:el|un poco el))?\s*(?:volumen|"
                r"sonido|alto)(?:\s+un poco)?$|^mas alto$|^sube$"), "up"),
    (re.compile(r"^(?:baja|bajar|disminuye|menos)(?:\s+(?:el|un poco el))?\s*(?:volumen|"
                r"sonido)(?:\s+un poco)?$|^mas bajo$|^baja$"), "down"),
    (re.compile(r"^(?:silencia|silenciar|mutea|mute|quita el sonido|sin sonido|"
                r"silencio)(?:\s+(?:el|la)?\s*(?:volumen|sonido|audio|musica))?$"), "mute"),
    (re.compile(r"^(?:activa|pon|devuelve)\s+el\s+sonido$|^quita el silencio$|^desmutea$"),
     "unmute"),
]
_VSET_VERB = r"(?:(?:pon|baja|sube|ajusta|deja|cambia)(?:me|le|lo)?\s+)?"
VOLUME_SET_RE = re.compile(r"^" + _VSET_VERB + r"(?:el\s+)?(?:volumen|sonido)\s+"
                           r"(?:al|a|en|hasta(?:\s+el)?)\s+(\d{1,3})(?:\s*(?:por ciento|%))?$")

FOLDER_WORD_RE = re.compile(r"^(?:carpeta|directorio)(?:\s+(?:de|del))?\s+(.+)$")

# temporizadores y recordatorios
TIMER_RE = re.compile(r"^(?:(?:pon(?:me|nos)?|crea(?:me)?|activa(?:me)?|inicia(?:me)?|"
                      r"programa(?:me)?|empieza|arranca|quiero)\s+)?(?:un|una|el|la|1)?\s*"
                      r"(temporizador|cuenta atras|alarma|timer)\b\s*(.*)$")
REMIND_RE = re.compile(r"^(recuerdame|recordarme|recuerda me|acuerdame|avisame|despiertame|"
                       r"me recuerdas|me avisas|haz que me acuerde de|que me recuerdes|"
                       r"que me avises)\s+(.+)$")
TIMER_NOUN = (r"(temporizador(?:es)?|alarmas?|recordatorios?|cuentas? atras|avisos?)")


def noun_kind(noun: str) -> str:
    """«temporizadores» → timer, «recordatorio» → reminder, «avisos» → (todos)."""
    if noun.startswith("recordatorio"):
        return "reminder"
    return "timer" if noun.startswith(("temporizador", "alarma", "cuenta")) else ""

LIST_RE = re.compile(r"^(?:que|cuales|cuantos|cuantas)\s+" + TIMER_NOUN +
                     r"\s+(?:tengo|hay|quedan)(?:\s+puest[oa]s)?$|"
                     r"^(?:tengo|hay)\s+(?:algun|alguna|algunos|algunas)?\s*" + TIMER_NOUN +
                     r"(?:\s+puest[oa]s?)?$|^(?:mis|lista(?:me)?(?:\s+(?:los|las|mis))?|"
                     r"dime(?:\s+(?:los|las|mis))?|ensename(?:\s+(?:los|las|mis))?)\s+" +
                     TIMER_NOUN + r"$")
REMAIN_RE = re.compile(r"^(?:cuanto|cuanto tiempo)\s+(?:le\s+)?(?:queda|falta)n?"
                       r"(?:\s+(?:al|del|para el|para la|a la|de la|para|en el)\s+(.+))?$")
CANCEL_VERB = (r"(?:cancela|cancelar|quita|quitar|borra|borrar|elimina|eliminar|anula|anular|"
               r"apaga|para|deten|olvida)(?:me|lo|la)?")
CANCEL_RE = re.compile(r"^" + CANCEL_VERB + r"\s+(?:(todos|todas)\s+)?(?:el|la|los|las|mi|"
                       r"mis|ese|esa)?\s*" + TIMER_NOUN +
                       r"(?:\s+(?:de|del|para|de la|para la|que|a la|a las)\s+(.+))?$")
CANCEL_REF_RE = re.compile(r"^" + CANCEL_VERB + r"\s+(?:el|la)\s+(?:de|del|para)\s+(.+)$")
LABEL_EDGE_RE = re.compile(r"^(?:que|de|para|y|por|a|en|dentro de)\s+|\s+(?:y|de|para|en)$")

# navegador: el reproductor de YouTube / YouTube Music y las pestañas
_POBJ = (r"(cancion|tema|video|musica|pista de musica|pista de audio|pista|reproductor|"
         r"youtube music|youtube)")
# «baja la música»: si no hay YouTube ni YouTube Music, es el volumen del PC
GENERIC_POBJ = {"musica", "pista de musica", "pista de audio", "pista"}
_PART = r"(?:(?:a|al|de|del|en)\s+)?(?:(?:la|esta|esa|el|este|ese)\s+)?"
_PSITE = r"(?:\s+(?:de|en)\s+(youtube music|youtube))?"       # «el vídeo de YouTube»
PLAYER_RULES = [
    (re.compile(r"^(?:sube(?:le)?|subir|aumenta(?:le)?)\s+(?:un poco\s+)?(?:(?:el\s+)?(?:volumen|"
                r"sonido)\s+)?" + _PART + _POBJ + _PSITE + r"(?:\s+un poco)?$"), "volume_up"),
    (re.compile(r"^(?:baja(?:le)?|bajar|disminuye|disminuyele)\s+(?:un poco\s+)?(?:(?:el\s+)?"
                r"(?:volumen|sonido)\s+)?" + _PART + _POBJ + _PSITE + r"(?:\s+un poco)?$"),
     "volume_down"),
    (re.compile(r"^(?:silencia|mutea|quita el sonido)\s+" + _PART + _POBJ + _PSITE + "$"), "mute"),
    (re.compile(r"^(?:quita(?:le)? el silencio|activa el sonido|desmutea|devuelve el sonido)"
                r"\s+" + _PART + _POBJ + _PSITE + "$"), "unmute"),
]
PLAYER_SET_RE = re.compile(r"^" + _VSET_VERB + r"(?:el\s+)?(?:(?:volumen|sonido)\s+(?:de|del|a|al)\s+)?"
                           r"(?:(?:la|esta|esa|el|este|ese)\s+)?" + _POBJ + _PSITE +
                           r"\s+(?:al|a|en|hasta(?:\s+el)?)\s+(\d{1,3})(?:\s+por ciento)?$")
_SONG = r"(?:\s+(?:a\s+|al\s+)?(?:(?:la|esta|esa|el|este|ese)\s+)?(?:cancion|tema|video))?"
LIKE_RE = re.compile(r"^(?:dale|da|pon(?:le)?|marca(?:la|lo)?|deja(?:le)?)\s+(?:un\s+|a\s+|al\s+)?"
                     r"(?:like|me gusta|megusta|corazon)" + _SONG + "$|"
                     r"^(?:esta|este|esa|ese)\s+(?:cancion|tema|video)\s+me\s+(?:gusta|encanta|"
                     r"mola)(?:\s+mucho)?$|"
                     r"^me\s+(?:gusta|encanta|mola)\s+(?:mucho\s+)?(?:esta|este|esa|ese)\s+"
                     r"(?:cancion|tema|video)(?:\s+mucho)?$|"
                     r"^marca(?:la|lo)? como me gusta$|^guarda(?:la|lo)? en (?:me gusta|favoritos)$")
LIKE_BARE_RE = re.compile(r"^(?:me\s+(?:gusta|encanta|mola)(?:\s+mucho)?|like)$")
UNLIKE_RE = re.compile(r"^(?:quita(?:le)?|borra)\s+(?:el\s+)?(?:like|me gusta)" + _SONG + "$|"
                       r"^ya no me gusta" + _SONG + "$")
DISLIKE_RE = re.compile(r"^no me gusta(?:\s+(?:nada\s+)?(?:esta|este|esa|ese)\s+(?:cancion|tema|"
                        r"video))?(?:\s+nada)?$|^(?:dale|da|pon(?:le)?)\s+(?:a\s+|un\s+)?"
                        r"(?:no me gusta|dislike)" + _SONG + "$|^dislike$|"
                        r"^(?:esta|este|esa|ese)\s+(?:cancion|tema|video)\s+no me gusta(?:\s+nada)?$")
NOW_PLAYING_RE = re.compile(r"^(?:que|cual)\s+(?:cancion|tema|video)\s+(?:es esta|es este|es esto|"
                            r"suena|esta sonando|estoy escuchando|es)$|"
                            r"^que (?:suena|esta sonando|estoy escuchando)$|"
                            r"^como se llama (?:esta|este|la|el)\s+(?:cancion|tema|video)$|"
                            r"^(?:quien canta|de quien es) (?:esto|esta cancion|este tema)$")
TAB_FOCUS_RE = re.compile(r"^(?:ve|vete|pasa|pasame|cambia|cambiame|llevame|salta|vuelve|ir)\s+"
                          r"(?:a|al)\s+(?:la\s+)?(?:pestana|tab)\s+(?:de\s+|del\s+)?(.+)$|"
                          r"^(?:abre|muestrame|ensename|pon(?:me)?)\s+la\s+(?:pestana|tab)\s+"
                          r"(?:de\s+|del\s+)?(.+)$")
TAB_CLOSE_RE = re.compile(r"^(?:cierra(?:me)?|quita)\s+(?:la\s+|las\s+|esta\s+|esa\s+)?"
                          r"(pestanas?|tabs?)(?:\s+(?:de|del)\s+(.+))?$")
_IN_BROWSER = (r"(?:\s+(?:abiertas?|activas?|puestas?|delante))?(?:\s+en\s+(?:el\s+)?"
               r"(?:brave|chrome|chromium|navegador|vivaldi|edge))?(?:\s+ahora(?:\s+mismo)?)?")
TAB_LIST_RE = re.compile(r"^(?:dime\s+)?(?:que|cuales|cuantas)\s+pestanas\s+(?:tengo|hay)" +
                         _IN_BROWSER + "$|"
                         r"^(?:lista(?:me)?|dime|ensename)\s+(?:las\s+|mis\s+)?pestanas" +
                         _IN_BROWSER + "$")
# «¿qué pestaña tengo abierta en Brave?», «¿en qué pestaña estoy?»: la que está delante
TAB_CURRENT_RE = re.compile(r"^(?:dime\s+)?(?:que|cual|en que)\s+(?:es\s+la\s+)?pestana\s+"
                            r"(?:tengo|hay|esta|estoy|es)" + _IN_BROWSER + "$")
# «pon a reproducir la pestaña de …», «reproduce la pestaña de …»
TAB_PLAY_RE = re.compile(r"^(?:(?:ve|vete|vayas|vaya|ir)\s+a\s+las\s+pestanas(?:\s+de\s+\w+)?"
                         r"\s+y\s+)?"
                         r"(?:pon(?:me|ga|gas)?|me pongas?|reproduce(?:me)?|dale al play a)\s+"
                         r"(?:a reproducir\s+)?(?:la\s+)?(?:pestana|tab)\s+(?:a reproducir\s+)?"
                         r"(?:de\s+|del\s+|que\s+)?(.+?)(?:\s+a reproducir)?$")
SITE_NAMES = {"youtube_music": "YouTube Music", "youtube": "YouTube"}


PC_VOLUME = {"volume_up": "up", "volume_down": "down", "volume_set": "", "mute": "mute",
             "unmute": "unmute"}


def obj_site(word: str) -> str:
    return {"youtube music": "youtube_music", "youtube": "youtube"}.get(word, "")

# escribir en otra app
TYPE_VERB_RE = re.compile(r"\b(?:escr[ií]be(?:me|lo|la)?|escriba|escribas|teclea(?:me)?|tecléa(?:me)?)\b"
                          r"[\s,:;]*", re.I)
TYPE_HERE_RE = re.compile(r"^(?:ah[ií]\s+|all[ií]\s+)?(?:dentro|ah[ií]|all[ií]|en él|en ella)"
                          r"(?:\s+de\s+(?:la|el)\s+[^,:;]+?)?[\s,:;]+", re.I)
TYPE_IN_PREFIX_RE = re.compile(r"^(?:en|dentro de)\s+(?:la|el)?\s*(.+?)$")
KEY_NAMES = {"intro": "Return", "enter": "Return", "escape": "Escape", "esc": "Escape",
             "tabulador": "Tab", "tab": "Tab", "retroceso": "BackSpace", "borrar": "BackSpace",
             "suprimir": "Delete", "espacio": "space", "igual": "equal"}
KEY_RE = re.compile(r"^(?:pulsa|presiona|dale a|dale al|aprieta|toca)\s+(?:la tecla\s+)?"
                    r"(?:el\s+|la\s+)?(" + "|".join(KEY_NAMES) + r")(?:\s+(?:en|dentro de)\s+"
                    r"(?:la|el)\s+(.+))?$")
TYPE_ENTER_RE = re.compile(r"[\s,]+y\s+(?:pulsa|presiona|dale a|dale al)\s+(?:la tecla\s+)?"
                           r"(?:el\s+)?(intro|enter|igual)\.?$", re.I)
CALC_WORDS = [(r"\s+(?:multiplicado\s+)?por\s+", "*"), (r"\s+x\s+", "*"),
              (r"\s+(?:dividido\s+)?entre\s+", "/"), (r"\s+m[aá]s\s+", "+"),
              (r"\s+menos\s+", "-"), (r"(\d),(\d)", r"\1.\2")]


# ============================================================ memoria
REPEAT_RE = re.compile(r"^(?:otra vez|otra|otro|de nuevo|repite(?:lo)?|repitelo|una vez mas|"
                       r"otra mas|lo mismo|hazlo (?:otra vez|de nuevo)|vuelve a hacerlo|"
                       r"(?:y\s+)?otra vez mas)$")
CLOSE_IT_RE = re.compile(r"^(?:cierra(?:la|lo|las|los)|cierrame(?:la|lo)|"
                         r"cierra(?:me)?\s+(?:eso|esa|ese|esto|esta|este)(?:\s+(?:app|"
                         r"aplicacion|programa|ventana))?)$")


@dataclass
class Turn:
    text: str                   # lo que dijo el usuario
    action: Action
    result: str                 # lo que se le contestó
    ok: bool
    when: float


class CommandMemory:
    """Memoria corta de las órdenes: las últimas `turns`, mientras no pasen `minutes` sin
    hablar. Solo en esta sesión de la app (no se guarda en disco)."""

    def __init__(self, turns: int = 6, minutes: float = 5, clock=time.monotonic):
        self.turns, self.minutes, self.clock = turns, minutes, clock
        self._items: list[Turn] = []

    def items(self) -> list[Turn]:
        if self._items and self.clock() - self._items[-1].when > self.minutes * 60:
            self._items = []                          # mucho rato callado: se empieza de cero
        return list(self._items)

    def add(self, text: str, action: Action, result: str, ok: bool) -> None:
        if self.turns <= 0:
            return
        self.items()
        self._items.append(Turn(text.strip()[:300], action, result, ok, self.clock()))
        del self._items[:-self.turns]

    def clear(self) -> None:
        self._items = []

    def __len__(self) -> int:
        return len(self.items())

    def last_action(self) -> Action | None:
        """La última orden que hizo algo (no las respuestas ni las que fallaron)."""
        for t in reversed(self.items()):
            if t.ok and t.action.kind != "reply":
                return t.action
        return None

    def last_app(self) -> App | None:
        """La última app abierta (o traída al frente) que sigue sin cerrar."""
        for t in reversed(self.items()):
            if t.action.kind == "close_app" and t.ok:
                return None
            if t.action.kind == "open_app" and t.ok and t.action.app:
                return t.action.app
        return None

    def messages(self) -> list[dict]:
        """El historial como mensajes de chat para el modelo (en el mismo JSON que responde)."""
        out = []
        for t in self.items():
            out.append({"role": "user", "content": t.text})
            out.append({"role": "assistant", "content": json.dumps(
                action_json(t.action, t.result), ensure_ascii=False)})
        return out


OUTDATED_EXT = ("La extensión del navegador es de una versión anterior de la app: recárgala "
                "una vez con ⟳ en brave://extensions (o chrome://extensions). Las próximas "
                "veces se recargará sola.")


def browser_error(e: Exception, where: str) -> str:
    if "desconocid" in str(e):                    # la extensión no conoce esa orden: es vieja
        return OUTDATED_EXT
    return f"No he podido en {where}: {e}."


def _short(s: str, n: int = 45) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def action_json(a: Action, result: str) -> dict:
    """Una acción hecha, en el formato del esquema del modelo; reply = lo que pasó."""
    kind = {"open_url": "open_site", "reply": "none", "blender": "open_app"}.get(a.kind, a.kind)
    if a.kind in ("open_app", "close_app"):
        target = a.app.name if a.app else a.label
    elif a.kind in ("open_url", "search", "blender", "open_folder"):
        target = a.label
    elif a.kind == "media":
        target = a.target
    elif a.kind == "type":
        target = a.label
    elif a.kind == "player" and a.target == "volume_set":
        target = str(a.value)
    elif a.kind == "search" and a.play:
        kind, target = "play", a.target
    elif a.kind == "timer":
        target = str(a.seconds) if a.seconds else \
            dt.datetime.fromtimestamp(a.due).strftime("%Y-%m-%d %H:%M")
    else:
        target = a.target
    return {"action": kind, "target": target, "query": a.query, "reply": result}


class CommandEngine:
    def __init__(self, cfg: dict | None = None, index: AppIndex | None = None,
                 runner: Runner | None = None, timers: TimerStore | None = None,
                 browser: BrowserLink | None = None):
        """timers: dónde se guardan los temporizadores. None (p. ej. `--do` con la app
        cerrada): no se pueden poner, porque nadie quedaría para avisar."""
        self.cfg = cfg if cfg is not None else {}
        ccfg = self.cfg.setdefault("commands", {})
        ccfg.setdefault("enabled", True)
        ccfg.setdefault("sites", {})
        ccfg.setdefault("search", DEFAULT_SEARCH)
        ccfg.setdefault("memory_turns", 6)
        ccfg.setdefault("memory_minutes", 5)
        self.index = index or AppIndex()
        self.runner = runner or Runner()
        self.memory = CommandMemory(int(ccfg["memory_turns"]), float(ccfg["memory_minutes"]))
        self.timers = timers
        self.browser = browser if browser is not None else BrowserLink()
        self.now = dt.datetime.now                  # las pruebas lo sustituyen

    # --------------------------------------------------------- datos
    @property
    def ccfg(self) -> dict:
        return self.cfg["commands"]

    def sites(self) -> dict:
        s = json.loads(json.dumps(DEFAULT_SITES))
        for k, v in (self.ccfg.get("sites") or {}).items():
            if isinstance(v, dict) and v.get("url", "").startswith(("https://", "http://")):
                s[k] = dict(s.get(k, {}), **v)
                s[k].setdefault("name", k)
                s[k].setdefault("aliases", [normalize(s[k]["name"])])
        return s

    def find_site(self, text: str, fuzzy: bool = True) -> str | None:
        t = strip_articles(normalize(text))
        t = IN_BROWSER_RE.sub("", t).strip()
        if not t:
            return None
        sites = self.sites()
        for key, s in sites.items():
            al = [normalize(a) for a in s.get("aliases", [])] + [normalize(s["name"])]
            if t in al:
                return key
        if fuzzy:
            best, ratio = None, 0.0
            for key, s in sites.items():
                for a in [normalize(a) for a in s.get("aliases", [])] + [normalize(s["name"])]:
                    r = difflib.SequenceMatcher(None, t, a).ratio()
                    if r > ratio:
                        best, ratio = key, r
            if ratio >= 0.86:
                return best
        return None

    def default_app(self, role: str) -> App | None:
        r = self.runner
        if role == "browser":
            for cmd in (["xdg-settings", "get", "default-web-browser"],
                        ["xdg-mime", "query", "default", "x-scheme-handler/https"],
                        ["xdg-mime", "query", "default", "x-scheme-handler/http"]):
                rc, out = r.run(cmd)
                app = self.index.get(out.strip().splitlines()[0]) if rc == 0 and out.strip() else None
                if app:
                    return app
            return None
        if role in ROLE_MIME:
            rc, out = r.run(["xdg-mime", "query", "default", ROLE_MIME[role]])
            app = self.index.get(out.strip()) if rc == 0 and out.strip() else None
            if app:
                return app
        if role == "terminal":
            for schema in ("org.cinnamon.desktop.default-applications.terminal",
                           "org.gnome.desktop.default-applications.terminal"):
                rc, out = r.run(["gsettings", "get", schema, "exec"])
                exe = out.strip().strip("'\"") if rc == 0 else ""
                if exe:
                    for app in self.index.load().apps.values():
                        if app.exec_name() == os.path.basename(exe):
                            return app
        fallback = {"files": "archivos", "text": "editor de texto", "terminal": "terminal"}
        app, score = self.index.match(fallback.get(role, role))
        return app if score >= 70 else None

    def role_for(self, target: str) -> str | None:
        for role, words in DEFAULT_ROLES.items():
            if target in [normalize(w) for w in words]:
                return role
        return None

    def folders(self) -> list[dict]:
        """Carpetas que se pueden abrir por su nombre: name, path, aliases (normalizados)."""
        out, seen = [], set()

        def add(name, path, aliases):
            key = path.rstrip("/") or path
            if key in seen:
                return
            seen.add(key)
            al = {normalize(a) for a in aliases} | {normalize(name)}
            out.append({"name": name, "path": path, "aliases": sorted(a for a in al if a)})

        home = str(Path.home())
        add("Carpeta personal", home, HOME_ALIASES)
        add("Papelera", TRASH_URI, TRASH_ALIASES)
        for key, path in xdg_user_dirs().items():
            add(Path(path).name, path, FOLDER_ALIASES.get(key, []))
        extra = [f.get("path", "") for f in self.cfg.get("assistant", {}).get("folders", [])
                 if isinstance(f, dict)] + list(self.cfg.get("blender", {}).get("work_dirs", []))
        for path in extra:
            if isinstance(path, str) and path.startswith("/"):
                add(Path(path).name, path, [])
        for alias, path in (self.ccfg.get("folders") or {}).items():
            if isinstance(path, str) and path.startswith("/"):
                add(alias, os.path.expanduser(path), [alias])
        return out

    def find_folder(self, target: str, explicit: bool = False) -> dict | None:
        """La carpeta de la que se habla. Con «carpeta …» dicho (`explicit`), también una
        subcarpeta de la carpeta personal por su nombre («la carpeta proyectos»)."""
        t = normalize(target)
        if not t:
            return None
        folders = self.folders()
        for f in folders:
            if t in f["aliases"]:
                return f
        if not explicit:
            return None
        best, ratio = None, 0.0
        for f in folders:
            for a in f["aliases"]:
                r = difflib.SequenceMatcher(None, t, a).ratio()
                if r > ratio:
                    best, ratio = f, r
        if ratio >= 0.86:
            return best
        try:
            subs = [p for p in Path.home().iterdir() if p.is_dir() and not p.name.startswith(".")]
        except OSError:
            subs = []
        best, ratio = None, 0.0
        for p in subs:
            r = 1.0 if normalize(p.name) == t else \
                difflib.SequenceMatcher(None, t, normalize(p.name)).ratio()
            if r > ratio:
                best, ratio = p, r
        if best and ratio >= 0.86:
            return {"name": best.name, "path": str(best), "aliases": [normalize(best.name)]}
        return None

    def _folder(self, f: dict) -> Action:
        return Action("open_folder", path=f["path"], label=f["name"])

    # --------------------------------------------------------- temporizadores
    def _timer(self, rest: str, raw: str, reminder: bool) -> Action:
        """«de 10 minutos para la pasta», «en media hora sacar la pizza», «a las 7»."""
        t = words_to_numbers(rest)
        now = self.now()
        d = find_duration(t)
        c = find_clock(t, now)
        seconds, due = 0, 0.0
        if d and (not c or d[1] < c[1]):
            seconds, (_, a, b) = d[0], d
            left = re.sub(r"(?:\ben|dentro de|durante|de|por)\s*$", "", t[:a])
            label = left + " " + t[b:]
        elif c:
            due, (_, a, b) = c[0], c
            label = strip_day_words(t[:a] + " " + t[b:])
        elif not reminder and re.fullmatch(r"(?:de\s+)?(\d+)", t.strip()):
            seconds, label = int(re.search(r"\d+", t).group(0)) * 60, ""      # «de 10»
        else:
            return Action("reply", label=(
                "¿Cuándo te lo recuerdo? Por ejemplo: «recuérdame en 20 minutos…» o «…a las "
                "18:30»." if reminder else
                "¿De cuánto? Por ejemplo: «pon un temporizador de 10 minutos»."))
        label = " ".join(label.split())
        prev = None
        while label != prev:
            prev, label = label, LABEL_EDGE_RE.sub("", label).strip()
        label = restore_words(raw, label)
        if seconds > MAX_SECONDS or (due and due - now.timestamp() > MAX_SECONDS):
            return Action("reply", label="Como mucho, una semana.")
        kind = "reminder" if reminder and label else "timer"
        if seconds:
            what = ("recordatorio en " if kind == "reminder" else "temporizador de ") + \
                fmt_duration(seconds)
        else:
            what = ("recordatorio" if kind == "reminder" else "alarma") + " " + \
                fmt_clock(due, now.timestamp())
        return Action("timer", target=kind, seconds=seconds, due=due, query=label, label=what)

    def _timers_query(self, t: str) -> Action | None:
        """¿Qué hay pendiente?, ¿cuánto queda?, cancela… None si no es una de estas."""
        has = bool(self.timers and self.timers.items)
        m = LIST_RE.match(t)
        if m:
            noun = next((g for g in m.groups() if g), "")
            return Action("timers", target="list", label=noun_kind(noun))
        m = REMAIN_RE.match(t)
        if m:
            spec = m.group(1) or ""
            if spec and not (has and self.timers.match(normalize(spec))):
                return None                       # «cuánto falta para Navidad»: no es nuestro
            return Action("timers", target="list", query=spec)
        m = CANCEL_RE.match(t)
        if m:
            every, noun, spec = m.group(1), m.group(2), m.group(3) or ""
            plural = noun.split()[0].endswith("s")
            return Action("timers", target="cancel_all" if every or (plural and not spec)
                          else "cancel", query=spec, label=noun_kind(noun))
        m = CANCEL_REF_RE.match(t)
        if m and has and self.timers.match(normalize(m.group(1))):
            return Action("timers", target="cancel", query=m.group(1))
        return None

    def _browser_rule(self, t: str) -> Action | None:
        """Pestañas y reproductor de YouTube / YouTube Music."""
        for rx, what in PLAYER_RULES:
            m = rx.match(t)
            if m and what in ("mute", "unmute") and m.group(1) in GENERIC_POBJ:
                continue                          # «silencia la música»: el volumen del PC
            if m:
                return Action("player", target=what, query=obj_site(m.group(2) or m.group(1)),
                              pc_fallback=m.group(1) in GENERIC_POBJ and not m.group(2))
        m = PLAYER_SET_RE.match(words_to_numbers(t))
        if m:
            return Action("player", target="volume_set", query=obj_site(m.group(2) or m.group(1)),
                          value=min(100, int(m.group(3))),
                          pc_fallback=m.group(1) in GENERIC_POBJ and not m.group(2))
        if UNLIKE_RE.match(t):
            return Action("player", target="unlike")
        if DISLIKE_RE.match(t):
            return Action("player", target="dislike")
        if LIKE_RE.match(t):
            return Action("player", target="like")
        if LIKE_BARE_RE.match(t):                 # «me gusta» a secas: en los asistentes, no
            return Action("player", target="like", explicit=False)
        if NOW_PLAYING_RE.match(t):
            return Action("player", target="now_playing")
        if TAB_LIST_RE.match(t):
            return Action("tab", target="list")
        if TAB_CURRENT_RE.match(t):
            return Action("tab", target="current")
        m = TAB_PLAY_RE.match(t)
        if m:
            return Action("tab", target="play", query=m.group(1))
        m = TAB_CLOSE_RE.match(t)
        if m:
            plural = m.group(1).endswith("s")
            return Action("tab", target="close_all" if plural else "close", query=m.group(2) or "")
        m = TAB_FOCUS_RE.match(t)
        if m:
            return Action("tab", target="focus", query=m.group(1) or m.group(2))
        return None

    def _type_rule(self, raw: str, t: str) -> Action | None:
        """«Dentro de la calculadora, escribe 1955», «escribe dentro: hola», «escribe hola
        en el editor de texto», «escribe 1955 y pulsa intro». El texto, tal como se dictó."""
        m = KEY_RE.match(t)
        if m:
            target = strip_articles(m.group(2) or "")
            return Action("type", keys=(KEY_NAMES[m.group(1)],),
                          label=target, explicit=bool(target))
        m = TYPE_VERB_RE.search(raw)
        if not m:
            return None
        before = clean_command(raw[:m.start()])
        if before and not TYPE_IN_PREFIX_RE.match(before):
            return None                            # el verbo no va al principio: no es esto
        target = TYPE_IN_PREFIX_RE.match(before).group(1).strip() if before else ""
        if target and not self._typing_app(target):
            return None                            # «en la playa escribe…»: no es una app
        text = raw[m.end():].strip()
        here = TYPE_HERE_RE.match(text)
        if here:                                   # «escribe dentro: …» → la de antes
            text = text[here.end():]
        if not target:                             # «escribe hola en el editor de texto»
            mm = re.search(r"\s+(?:en|dentro de)\s+(?:la|el)\s+([\w\s]{3,40}?)[.!]?$", text)
            if mm and self._typing_app(mm.group(1)):
                target, text = mm.group(1), text[:mm.start()]
            mm = re.match(r"(?:en|dentro de)\s+(?:la|el)\s+([^,:;]{3,40}?)\s*[,:;]\s*(.+)$", text)
            if mm:                                 # «escribe en la X: …»: X tiene que ser una app
                if not self._typing_app(mm.group(1)):
                    return Action("reply", label=f"No encuentro la app «{mm.group(1)}».")
                target, text = mm.group(1), mm.group(2)
        keys = ()
        mk = TYPE_ENTER_RE.search(text)
        if mk:
            keys = (KEY_NAMES[normalize(mk.group(1))],)
            text = text[:mk.start()]
        text = text.strip().strip("«»\"'").strip()
        text = re.sub(r"[.]$", "", text).strip()   # el punto final del dictado
        if not text:
            return None
        target = strip_articles(normalize(target)) if target else ""
        # explícito si se dice dónde; si no, en los asistentes no se coge («escribe un
        # script que…» es para el asistente)
        return Action("type", query=text[:500], label=target, keys=keys,
                      explicit=bool(target or here))

    def _typing_app(self, name: str) -> App | None:
        name = strip_articles(normalize(name))
        role = self.role_for(name)
        if role:
            return self.default_app(role)
        app, score = self.index.match(name)
        return app if app and score >= 80 else None

    # --------------------------------------------------------- reglas
    def plan(self, text: str) -> Action | None:
        """Camino rápido, sin modelo. None si no es (claramente) una orden."""
        if not self.ccfg.get("enabled", True):
            return None
        raw = text
        if looks_like_file(text):
            return None
        t = clean_command(text)
        if not t:
            return None
        m = TIMER_RE.match(t)
        if m:
            return self._timer(m.group(2), raw, reminder=False)
        m = REMIND_RE.match(t)
        if m:
            return self._timer(m.group(2), raw, reminder=m.group(1) != "despiertame")
        a = self._timers_query(t)
        if a:
            return a
        a = self._type_rule(raw, t)
        if a:
            return a
        a = self._browser_rule(t)
        if a:
            return a
        m = MEDIA_SITE_PLAY_RE.match(t)
        if m:
            return Action("media", target="play", query=obj_site(m.group(1)))
        m = MEDIA_SITE_RE.search(t)
        bare, site = (t[:m.start()].strip(), obj_site(m.group(1))) if m else (t, "")
        bare = fix_media_verb(bare)
        for rx, what in MEDIA_RULES:
            if rx.match(bare):
                return Action("media", target=what, query=site)
        m = VOLUME_SET_RE.match(words_to_numbers(t))
        if m:
            return Action("volume", target=str(min(100, int(m.group(1)))))
        for rx, what in VOLUME_RULES:
            if rx.match(t):
                return Action("volume", target=what)

        m = SEARCH_RE.match(t)
        if m:
            query, where = m.group(1), m.group(2)
            site = self.find_site(where) if where else self.ccfg.get("search", DEFAULT_SEARCH)
            if where and not site:                 # «busca X en …» desconocido: no es nuestro
                return None
            if site and self.sites()[site].get("search"):
                return self._search(site, query, explicit=bool(where))
            return None

        m = PUT_RE.match(t)
        if m:
            verb = m.group(1)
            what = IN_BROWSER_RE.sub("", m.group(2)).strip()
            mm = re.match(r"^(.+?)\s+en\s+(?:el\s+|la\s+)?(.+)$", what)
            if mm and self.find_site(mm.group(2)):        # «pon lofi en youtube»
                site = self.find_site(mm.group(2))
                if self.sites()[site].get("search"):
                    return self._search(site, mm.group(1), play=True)
            site = self.find_site(what)
            if site:
                return self._site(site)
            if re.fullmatch(r"(?:algo de |un poco de )?musica", what):
                return self._site(MUSIC_SITE)
            mm = re.match(r"^(?:musica|canciones|la cancion|cancion|el disco|el album|"
                          r"algo)\s+(?:de\s+)?(.+)$", what)
            if mm:
                return self._search(MUSIC_SITE, mm.group(1), play=True)
            mm = re.match(r"^(?:el|un|algun)\s+video\s+(?:de\s+)?(.+)$", what)
            if mm:                                      # «pon el vídeo de …» → YouTube
                return self._search("youtube", mm.group(1), play=True)
            if not verb.startswith("pon"):               # «reproduce lofi», «toca Queen»
                return self._search(MUSIC_SITE, what, explicit=False, play=True)
            mm = re.match(r"^a\s+(.+)$", what)          # «ponme a Rosalía»
            if mm:
                return self._search(MUSIC_SITE, mm.group(1), explicit=False, play=True)
            return self._open_target(what, raw)

        m = OPEN_RE.match(t)
        if m:
            return self._open_target(m.group(1), raw)

        m = CLOSE_RE.match(t)
        if m:
            target = strip_articles(m.group(1))
            role = self.role_for(target)
            app = self.default_app(role) if role else None
            if not app:
                app, score = self.index.match(target)
                if score < 75:
                    return None
            return Action("close_app", app=app, label=app.name)
        return None

    def plan_followup(self, text: str) -> Action | None:
        """Referencias a lo de antes que se resuelven sin modelo: «otra vez», «ciérrala».
        None si no es una de ellas o no hay nada a lo que referirse."""
        if not self.ccfg.get("enabled", True):
            return None
        t = clean_command(text)
        if REPEAT_RE.match(t):
            last = self.memory.last_action()
            if last:
                return dataclasses.replace(last, source="memory", voice=False)
            return None
        if CLOSE_IT_RE.match(t):
            app = self.memory.last_app()
            if app:
                return Action("close_app", app=app, label=app.name, source="memory")
        # «la música la tengo en YouTube Music», «no, en YouTube»: la orden de música de
        # antes (aunque saliera mal), en ese sitio
        m = re.search(r"\b(youtube music|youtube)$", t)
        if m and len(t.split()) <= 10 and not self.plan(text):
            for turn in reversed(self.memory.items()[-3:]):
                a = turn.action
                if a.kind in ("media", "player") and a.target != "now_playing":
                    return Action(a.kind, target=a.target, query=obj_site(m.group(1)),
                                  value=a.value, source="memory")
                if a.kind == "reply":                # el modelo dijo «Reproduciendo…»
                    what = next((w for rx, w in REPLY_AS_MEDIA
                                 if rx.match(normalize(a.label))), None)
                    if what:
                        return Action("media", target=what, query=obj_site(m.group(1)),
                                      source="memory")
        return None

    def _reply_as_volume(self, r: str) -> Action | None:
        """«bajando el volumen de youtube music al 50» → la orden «baja el volumen de…».
        Solo para volumen: lo demás que «conteste» el modelo se queda en respuesta."""
        first, _, rest = r.partition(" ")
        verb = REPLY_VOLUME_VERBS.get(first)
        if not verb or not rest:
            return None
        a = self._browser_rule(f"{verb} {rest}")
        if a is None:
            t = words_to_numbers(f"{verb} {rest}")
            m = VOLUME_SET_RE.match(t)
            if m:
                a = Action("volume", target=str(min(100, int(m.group(1)))))
            else:
                a = next((Action("volume", target=w) for rx, w in VOLUME_RULES if rx.match(t)),
                         None)
        if a is None or a.kind not in ("player", "volume") or a.target in (
                "like", "unlike", "dislike", "now_playing"):
            return None
        a.source = "model"
        return a

    def _site(self, key: str) -> Action:
        s = self.sites()[key]
        return Action("open_url", url=s["url"], label=s["name"])

    def _search(self, key: str, query: str, explicit: bool = True, play: bool = False) -> Action:
        s = self.sites()[key]
        query = query.strip()
        url = s["search"].replace("{q}", urllib.parse.quote_plus(query))
        return Action("search", target=key, url=url, label=s["name"], query=query,
                      explicit=explicit, play=play and key in PLAYER_SITES)

    def _open_target(self, target: str, raw: str) -> Action | None:
        target = IN_BROWSER_RE.sub("", target).strip()
        new = bool(NEW_RE.match(target)) or "nueva ventana" in target
        target = NEW_RE.sub("", target)
        target = re.sub(r"\s+en\s+(?:una\s+)?nueva ventana$", "", target)
        target = strip_articles(target)
        if not target:
            return None
        f = self.find_folder(target)
        if f is None:
            m = FOLDER_WORD_RE.match(target)
            if m:                                  # «la carpeta de X»: solo carpetas
                f = self.find_folder(strip_articles(m.group(1)), explicit=True)
                return self._folder(f) if f else None
        elif self.index.match(target)[1] < 100:    # una app que se llama así tiene prioridad
            return self._folder(f)
        site = self.find_site(target)
        if site:
            return self._site(site)
        url = find_domain(raw)
        if url:
            return Action("open_url", url=url, label=url.split("//", 1)[1].rstrip("/"))
        if "blender" in target.split():
            return Action("blender", label="Blender")
        role = self.role_for(target)
        if role:
            app = self.default_app(role)
            if app:
                return Action("open_app", app=app, label=app.name, new=new)
        app, score = self.index.match(target)
        if app and score >= 70:
            return Action("open_app", app=app, label=app.name, new=new)
        return None

    # --------------------------------------------------------- modelo
    def model_schema(self) -> dict:
        return {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["open_app", "open_site", "search", "media",
                                                  "volume", "close_app", "open_folder",
                                                  "timer", "timers", "play", "player", "tab",
                                                  "type", "none"]},
            "target": {"type": "string"},
            "query": {"type": "string"},
            "reply": {"type": "string"}},
            "required": ["action", "target", "query", "reply"]}

    def model_prompt(self) -> str:
        sites = ", ".join(f"{k} ({s['name']})" for k, s in self.sites().items())
        apps = "; ".join(self.index.names()[:250])
        folders = "; ".join(f["name"] for f in self.folders())
        now = self.now().strftime("%A %d/%m/%Y %H:%M")
        return (
            "Conviertes la petición del usuario (español de España, puede venir de un "
            "dictado con errores) en UNA acción para su PC con Linux. Responde solo JSON.\n"
            "Acciones:\n"
            "- open_app: target = nombre EXACTO de una app de la lista.\n"
            "- open_site: target = clave de un sitio de la lista.\n"
            "- search: target = clave de un sitio, query = lo que hay que buscar "
            f"(música → {MUSIC_SITE}).\n"
            "- play: poner una canción o un vídeo (busca y pone el primer resultado). target "
            "= youtube_music (música, por defecto) o youtube (vídeos), query = qué poner.\n"
            "- player: el reproductor de YouTube / YouTube Music en el navegador (no el "
            "volumen del PC). target = volume_up | volume_down | mute | unmute | like (me "
            "gusta) | dislike | unlike (quitar el me gusta) | now_playing (qué suena) o un "
            "número 0-100 (volumen del vídeo). query = youtube_music, youtube o vacío.\n"
            "- tab: pestañas del navegador. target = list (qué pestañas hay) | current (cuál "
            "tengo delante) | focus (ir a una) | play (ir a una y ponerla a reproducir) | "
            "close | close_all; query = cuál, con las palabras del título que diga («gmail», "
            "«la de youtube», «el tutorial de rigging»; vacío = la actual).\n"
            "- type: escribir texto dentro de una app abierta (calculadora, editor de "
            "texto…). target = nombre EXACTO de la app de la lista, o vacío para la última "
            "que se abrió; query = el texto tal cual, sin «escribe». Para pulsar intro al "
            "final, añade «⏎» al final de query.\n"
            "- media: seguir o parar lo que ya está puesto. target = play | pause | toggle | "
            "next | previous | restart (la canción desde el principio). query = youtube_music "
            "o youtube si dice dónde (la pestaña), si no vacío. «Sigue», «continúa», «dale "
            "al play», «no suena», «no oigo nada» → media play (no volumen ni búsqueda).\n"
            "- volume: target = up | down | mute | unmute o un número 0-100.\n"
            "- close_app: target = nombre EXACTO de una app de la lista.\n"
            "- open_folder: target = nombre de una carpeta de la lista.\n"
            "- timer: temporizador, alarma o recordatorio. target = duración en segundos "
            "(«10 minutos» → 600) o una hora «HH:MM» de 24 h, con «mañana » delante si es "
            f"mañana (ahora son las {now}). query = lo que hay que recordar (vacío para un "
            "temporizador sin más).\n"
            "- timers: target = list (qué hay pendiente, cuánto queda) | cancel | "
            "cancel_all; query = cuál («la pasta», «10 minutos»).\n"
            "- none: no es ninguna de estas (borrar o mover archivos, cualquier otra "
            "cosa). reply = una frase corta para el usuario. Si es una pregunta rápida "
            "(una cuenta, un dato sencillo), reply = la respuesta, corta.\n"
            "Antes van las últimas órdenes de esta conversación, con lo que se hizo y "
            "cómo salió (en reply). Úsalas para entender referencias: «otra vez», "
            "«ciérrala», «súbelo más», «y ahora divídelo entre dos» (sobre el resultado "
            "anterior). Si la orden no depende de lo anterior, ignóralo.\n"
            "No inventes apps ni sitios. reply: frase corta en español de España de lo "
            "que vas a hacer.\n"
            "Si la petición es una de estas acciones, elígela: none es solo para lo que no "
            "lo es. Nunca contestes con none diciendo que lo haces («Pausando la música»): "
            "con none no se hace nada.\n"
            "Ejemplos:\n"
            "«reanuda la música» → {\"action\":\"media\",\"target\":\"play\",\"query\":\"\"}\n"
            "«pausa YouTube» → {\"action\":\"media\",\"target\":\"pause\",\"query\":\"youtube\"}\n"
            "«la música la tengo en YouTube Music» (tras pedir que siga) → "
            "{\"action\":\"media\",\"target\":\"play\",\"query\":\"youtube_music\"}\n"
            "«no se oye nada» → {\"action\":\"media\",\"target\":\"play\",\"query\":\"\"}\n"
            "«ponme algo de Queen» → {\"action\":\"play\",\"target\":\"youtube_music\","
            "\"query\":\"Queen\"}\n"
            "«¿qué canción es?» → {\"action\":\"player\",\"target\":\"now_playing\","
            "\"query\":\"\"}\n"
            "«baja la música de YouTube Music al 50 %» → {\"action\":\"player\","
            "\"target\":\"50\",\"query\":\"youtube_music\"}\n"
            "«en la calculadora escribe 1955» → {\"action\":\"type\",\"target\":\"Calculadora\","
            "\"query\":\"1955\"}\n"
            "«escribe dentro que mañana llamo» → {\"action\":\"type\",\"target\":\"\","
            "\"query\":\"que mañana llamo\"}\n"
            "«dime qué pestaña tengo abierta» → {\"action\":\"tab\",\"target\":\"current\","
            "\"query\":\"\"}\n"
            "«ponme a reproducir la pestaña del vídeo de recetas» → {\"action\":\"tab\","
            "\"target\":\"play\",\"query\":\"video de recetas\"}\n"
            f"Sitios: {sites}\nCarpetas: {folders}\nApps instaladas: {apps}")

    def plan_with_model(self, text: str, url: str, sampling: dict | None = None,
                        timeout: float = 60, history: list[dict] | None = None) -> Action:
        """history: mensajes de las órdenes anteriores (por defecto, los de la memoria)."""
        if history is None:
            history = self.memory.messages()
        body = {"messages": [{"role": "system", "content": self.model_prompt()}] + history +
                            [{"role": "user", "content": text.strip()[:500]}],
                "temperature": 0.2, "top_p": 0.9, "max_tokens": 160,
                "chat_template_kwargs": {"enable_thinking": False},
                "response_format": {"type": "json_schema", "json_schema": {
                    "name": "orden", "schema": self.model_schema()}}}
        for k in ("top_k", "min_p"):
            if sampling and k in sampling:
                body[k] = sampling[k]
        try:
            out = self._post(url, body, timeout)
        except urllib.error.HTTPError as e:
            if e.code != 400:
                raise
            body.pop("response_format")            # servidor sin esquemas: se interpreta el texto
            out = self._post(url, body, timeout)
        return self.action_from_model(out)

    @staticmethod
    def _post(url: str, body: dict, timeout: float) -> str:
        req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read())
        msg = (res.get("choices") or [{}])[0].get("message") or {}
        return re.sub(r"<think>.*?</think>", "", msg.get("content") or "", flags=re.S).strip()

    def action_from_model(self, out: str) -> Action:
        """Valida lo que devuelve el modelo: solo acciones de la lista y cosas que existen."""
        m = re.search(r"\{.*\}", out or "", re.S)
        try:
            d = json.loads(m.group(0)) if m else {}
        except json.JSONDecodeError:
            d = {}
        kind = str(d.get("action", "none"))
        target = str(d.get("target", "")).strip()
        query = str(d.get("query", "")).strip()
        reply = " ".join(str(d.get("reply", "")).split())[:200]
        no = Action("reply", label=reply or "No sé hacer eso como orden rápida.", source="model")
        if kind == "none" and reply:              # dice que lo hace, pero no ha elegido nada
            r = normalize(reply)
            a = self._reply_as_volume(r)          # «Bajando el volumen de la música a 50 %»
            if a:
                return a
            for rx, what in REPLY_AS_MEDIA:
                if rx.match(r):
                    mm = re.search(r"\b(youtube music|youtube)\b", r)
                    return Action("media", target=what, source="model",
                                  query=obj_site(mm.group(1)) if mm else "")
        sites = self.sites()
        if kind == "open_app" or kind == "close_app":
            if "blender" in normalize(target).split() and kind == "open_app":
                return Action("blender", label="Blender", source="model")
            app, score = self.index.match(target)
            if not app or score < 60:
                return Action("reply", label=f"No encuentro la app «{target}».", source="model")
            return Action(kind, app=app, label=app.name, source="model")
        if kind == "open_site":
            key = target if target in sites else self.find_site(target)
            if not key:
                return no
            a = self._site(key)
            a.source = "model"
            return a
        if kind == "search":
            key = target if target in sites else (self.find_site(target) or
                                                  self.ccfg.get("search", DEFAULT_SEARCH))
            if not query or not sites.get(key, {}).get("search"):
                return no
            a = self._search(key, query)
            a.source = "model"
            return a
        if kind == "open_folder":
            f = self.find_folder(strip_articles(normalize(target)), explicit=True)
            if not f:
                return Action("reply", label=f"No encuentro la carpeta «{target}».",
                              source="model")
            a = self._folder(f)
            a.source = "model"
            return a
        if kind == "timer":
            t = normalize(target)
            if t.isdigit() and 0 < int(t) <= MAX_SECONDS:
                a = Action("timer", target="reminder" if query else "timer",
                           seconds=int(t), query=query[:200],
                           label=f"temporizador de {fmt_duration(int(t))}", source="model")
                return a
            m = re.fullmatch(r"(?:(pasado manana|manana)\s+)?(\d{1,2})\s+(\d{2})", t)
            if m:
                c = find_clock(f"{m.group(1) or ''} a las {m.group(2)} {m.group(3)}".strip(),
                               self.now())
                if c:
                    kind2 = "reminder" if query else "timer"
                    what = ("recordatorio " if query else "alarma ") + fmt_clock(c[0])
                    return Action("timer", target=kind2, due=c[0], query=query[:200],
                                  label=what, source="model")
            return no
        if kind == "play":
            key = target if target in PLAYER_SITES else MUSIC_SITE
            if not query:
                return no
            a = self._search(key, query, play=True)
            a.source = "model"
            return a
        if kind == "player":
            site = query if query in PLAYER_SITES else ""
            if target in ("volume_up", "volume_down", "mute", "unmute", "like", "dislike",
                          "unlike", "now_playing"):
                return Action("player", target=target, query=site, source="model")
            if target.isdigit():
                return Action("player", target="volume_set", query=site,
                              value=min(100, int(target)), source="model")
            return no
        if kind == "tab" and target in ("focus", "play", "close", "close_all", "list",
                                        "current"):
            if target in ("focus", "play") and not query:
                return no
            return Action("tab", target=target, query=query[:100], source="model")
        if kind == "timers" and target in ("list", "cancel", "cancel_all"):
            return Action("timers", target=target, query=query[:100], source="model")
        if kind == "type":
            text = str(d.get("query", "")).strip()[:500]
            keys = ()
            if text.endswith("⏎"):
                text, keys = text[:-1].rstrip(), ("Return",)
            if not text and not keys:
                return no
            label = ""
            if target:
                app = self._typing_app(target)
                if not app:
                    return Action("reply", label=f"No encuentro la app «{target}».",
                                  source="model")
                label = normalize(app.name)
            return Action("type", query=text, keys=keys, label=label, source="model")
        if kind == "media" and target in ("play", "pause", "toggle", "next", "previous",
                                          "restart"):
            return Action("media", target=target, source="model",
                          query=query if query in PLAYER_SITES else "")
        if kind == "volume":
            if target in ("up", "down", "mute", "unmute"):
                return Action("volume", target=target, source="model")
            if target.isdigit():
                return Action("volume", target=str(min(100, int(target))), source="model")
        return no

    # --------------------------------------------------------- ejecutar
    def windows(self) -> list[Window] | None:
        """Ventanas abiertas (wmctrl, X11). None si no se puede saber."""
        if not self.runner.which("wmctrl"):
            return None
        rc, out = self.runner.run(["wmctrl", "-lx"])
        if rc != 0:
            return None
        wins = []
        for line in out.splitlines():
            parts = line.split(None, 4)
            if len(parts) >= 3:
                wins.append(Window(parts[0], parts[2].lower(),
                                   parts[4] if len(parts) > 4 else ""))
        return wins

    def app_windows(self, app: App, wins: list[Window] | None) -> list[Window]:
        if not wins:
            return []
        classes = app.window_classes()
        return [w for w in wins if any(c in classes for c in w.wm_class.split("."))]

    def focus(self, win: Window) -> None:
        self.runner.run(["wmctrl", "-i", "-a", win.id])

    def launch(self, app: App, args: list[str] | None = None) -> None:
        if app.terminal and self.runner.which("gio"):
            self.runner.spawn(["gio", "launch", app.path] + list(args or []))
        else:
            self.runner.spawn(exec_command(app, args))

    def execute(self, a: Action) -> Result:
        try:
            return self._execute(a)
        except (OSError, ValueError) as e:
            return Result(False, f"No he podido {a.describe()}: {e}")

    def _execute(self, a: Action) -> Result:
        if a.kind == "reply":
            return Result(False, a.label)
        if a.kind == "open_app":
            wins = None if a.new else self.windows()
            mine = self.app_windows(a.app, wins)
            if mine:
                self.focus(mine[-1])
                return Result(True, f"{a.app.name} ya estaba abierto: te lo traigo.")
            self.launch(a.app)
            return Result(True, f"Abriendo {a.app.name}.")
        if a.kind == "open_url":
            return self.open_url(a.url, a.label)
        if a.kind == "search":
            return self.search(a)
        if a.kind == "player":
            return self.player(a)
        if a.kind == "tab":
            return self.tab(a)
        if a.kind == "type":
            return self.type_text(a)
        if a.kind == "media":
            return self.media(a.target, a.query)
        if a.kind == "volume":
            return self.volume(a.target)
        if a.kind == "close_app":
            wins = self.windows()
            if wins is None:
                return Result(False, "Para cerrar ventanas hace falta wmctrl "
                                     "(sudo apt install wmctrl).")
            mine = self.app_windows(a.app, wins)
            if not mine:
                return Result(False, f"{a.app.name} no tiene ninguna ventana abierta.")
            for w in mine:
                self.runner.run(["wmctrl", "-i", "-c", w.id])     # cierre normal (pide guardar)
            n = len(mine)
            return Result(True, f"Cerrando {a.app.name}" + (f" ({n} ventanas)." if n > 1 else "."))
        if a.kind == "blender":
            return Result(False, "Blender se abre desde la pestaña Asistente de Blender.")
        if a.kind == "open_folder":
            return self.open_folder(a.path, a.label)
        if a.kind == "timer":
            return self.add_timer(a)
        if a.kind == "timers":
            return self.timers_action(a)
        return Result(False, "Orden desconocida.")

    # --------------------------------------------------------- escribir en otra app
    def _is_terminal(self, app: App | None, win: Window | None) -> bool:
        if app and (app.terminal or app == self.default_app("terminal")):
            return True
        names = " ".join([app.name if app else "", app.exec_name() if app else "",
                          win.wm_class if win else ""]).lower()
        return bool(re.search(r"terminal|konsole|xterm|kitty|alacritty|tilix|terminator|"
                              r"guake|wezterm|foot|urxvt", names))

    def type_text(self, a: Action) -> Result:
        if os.environ.get("XDG_SESSION_TYPE", "x11") == "wayland":
            return Result(False, "Escribir en otras apps solo funciona en X11 (en Wayland "
                                 "xdotool no puede).")
        if not self.runner.which("xdotool"):
            return Result(False, "Para escribir en otras apps hace falta xdotool "
                                 "(sudo apt install xdotool).")
        wins = self.windows()
        if wins is None:
            return Result(False, "Para escribir en otras apps hace falta wmctrl "
                                 "(sudo apt install wmctrl).")
        app = None
        if a.label:
            app = self._typing_app(a.label)
            if not app:
                return Result(False, f"No encuentro la app «{a.label}».")
        else:
            app = self.memory.last_app()
        win = None
        if app:
            mine = self.app_windows(app, wins)
            if not mine:
                return Result(False, f"{app.name} no tiene ninguna ventana abierta: ábrela "
                                     "primero («abre …»).")
            win = mine[-1]
        else:
            rc, out = self.runner.run(["xdotool", "getactivewindow", "getwindowpid"])
            if rc != 0 or not out.strip() or out.strip().split()[-1] == str(os.getpid()):
                return Result(False, "¿Dónde lo escribo? Dime la app («escribe en el editor "
                                     "de texto: …») o ábrela antes.")
            rc, wid = self.runner.run(["xdotool", "getactivewindow"])
            win = Window(hex(int(wid.strip() or 0)), "", "")
        if self._is_terminal(app, win):
            return Result(False, "En una terminal no escribo: lo que escriba podría "
                                 "ejecutarse como una orden.")
        text = a.query
        if app and "calcul" in normalize(app.name + " " + " ".join(app.names)).replace(" ", ""):
            for rx, rep_ in CALC_WORDS:               # «1955 por 3» → 1955*3
                text = re.sub(rx, rep_, text, flags=re.I)
        cmd = ["xdotool", "windowactivate", "--sync", win.id]
        if text:                                  # «--»: lo que venga después es texto
            cmd += ["type", "--delay", "12" if text.isascii() else "40", "--", text]
        rc, out = self.runner.run(cmd, timeout=20)
        if rc == 0 and a.keys:                    # aparte: tras «type --» todo sería texto
            rc, out = self.runner.run(["xdotool", "key", "--clearmodifiers", *a.keys])
        if rc != 0:
            return Result(False, f"xdotool: {out.strip()[:120]}")
        where = app.name if app else "la ventana activa"
        if not text:
            names = {}
            for k, v in KEY_NAMES.items():
                names.setdefault(v, k)
            return Result(True, f"Pulsado {names.get(a.keys[0], a.keys[0])} en {where}.")
        return Result(True, f"Escrito en {where}: «{_short(text, 60)}»" +
                      (" y pulsado intro." if "Return" in a.keys else "."))

    # --------------------------------------------------------- carpetas
    def open_folder(self, path: str, label: str) -> Result:
        if path != TRASH_URI and not Path(path).is_dir():
            return Result(False, f"La carpeta {label} no existe ({path}).")
        app = self.default_app("files")
        if app:
            self.launch(app, [path])
        else:
            self.runner.spawn(["xdg-open", path])
        return Result(True, f"Abriendo {label}.")

    # --------------------------------------------------------- temporizadores
    NO_TIMERS = ("Los temporizadores y recordatorios necesitan Local AI Manager abierto "
                 "(es quien avisa): ábrelo y vuelve a pedírmelo.")

    def add_timer(self, a: Action) -> Result:
        if self.timers is None:
            return Result(False, self.NO_TIMERS)
        now = time.time()
        due = now + a.seconds if a.seconds else a.due
        if due <= now:
            return Result(False, "Esa hora ya ha pasado.")
        try:
            t = self.timers.add(a.target, due, a.query, a.seconds, a.voice)
        except ValueError as e:
            return Result(False, f"No puedo poner más: {e}.")
        at = fmt_clock(due, now)
        if t.kind == "reminder":
            return Result(True, f"Te lo recordaré {at}: {t.label}.")
        if t.seconds:
            msg = f"Temporizador de {fmt_duration(t.seconds)} en marcha (termina {at})"
        else:
            msg = f"Alarma puesta para {at}"
        return Result(True, msg + (f": {t.label}." if t.label else "."))

    def timers_action(self, a: Action) -> Result:
        if self.timers is None:
            return Result(False, self.NO_TIMERS)
        kind = a.label if a.label in ("timer", "reminder") else ""
        what = {"timer": "temporizadores ni alarmas", "reminder": "recordatorios"}.get(
            kind, "temporizadores ni recordatorios")
        pending = self.timers.pending(kind)
        if not pending:
            return Result(True, f"No tienes {what} pendientes.")
        now = time.time()
        if a.target == "list":
            items = self.timers.match(normalize(a.query), kind) if a.query else pending
            if not items:
                return Result(False, "No encuentro ese temporizador.")
            if len(items) == 1:
                return Result(True, _cap(items[0].describe(now)) + ".")
            return Result(True, f"Tienes {len(items)}: " +
                          "; ".join(t.describe(now) for t in items) + ".")
        if a.target == "cancel_all":
            items = self.timers.match(normalize(a.query), kind) if a.query else pending
            self.timers.remove(items)
            return Result(True, f"Cancelado{'s' if len(items) > 1 else ''}: " +
                          ", ".join(t.title() for t in items) + ".")
        items = self.timers.match(normalize(a.query), kind) if a.query else pending
        if not items:
            return Result(False, "No encuentro ese temporizador.")
        if len(items) > 1:
            return Result(True, f"Tienes {len(items)}: " +
                          "; ".join(t.describe(now) for t in items) +
                          ". Dime cuál («cancela el de …») o «cancela todos».")
        self.timers.remove(items)
        return Result(True, f"Cancelado: {items[0].title()}.")

    def ring(self, t, late: bool = False) -> str:
        """Avisa de un temporizador o recordatorio que ha vencido: notificación del
        escritorio y sonido. Devuelve el mensaje (la pestaña lo pone en el chat y lo lee)."""
        msg = t.done_message(late)
        if self.runner.which("notify-send"):
            self.runner.spawn(["notify-send", "-u", "critical", "-a", "Local AI Manager",
                               "-i", "appointment-soon", "⏰ " + t.title(), msg])
        if not late:
            sound = next((p for p in ALARM_SOUNDS if os.path.isfile(p)), None)
            player = next((p for p in ("pw-play", "paplay") if self.runner.which(p)), None)
            if sound and player:
                self.runner.spawn([player, sound])
        return msg

    def open_url(self, url: str, label: str, reuse: bool = True) -> Result:
        if not url.startswith(("https://", "http://")):
            return Result(False, "Solo abro direcciones web.")
        tabs = self.browser_tabs()
        if tabs is not None:                       # con la extensión: a su pestaña si ya está
            t = tab_for_url(tabs, url) if reuse else None
            try:
                if t:
                    self.browser.call("focus", {"tabId": t["id"]})
                    return Result(True, f"{label} ya estaba abierto: te llevo a su pestaña.")
                self.browser.call("open", {"url": url})
                return Result(True, f"Abriendo {label} en una pestaña nueva.")
            except BrowserError:
                pass                               # se abre como siempre
        br = self.default_app("browser")
        if not br:
            self.runner.spawn(["xdg-open", url])
            return Result(True, f"Abriendo {label}.")
        wins = self.windows()
        open_wins = self.app_windows(br, wins)
        # con el navegador abierto, recibir la URL = pestaña nueva en su ventana
        self.runner.spawn(exec_command(br, [url]))
        if open_wins:
            cls = open_wins[-1].wm_class.split(".")[0]
            self.runner.later(0.7, lambda: self.runner.run(["wmctrl", "-x", "-a", cls]))
            return Result(True, f"{label}: pestaña nueva en {br.name}.")
        if wins is None:
            return Result(True, f"Abriendo {label} en {br.name}.")
        return Result(True, f"Abriendo {br.name} con {label}.")

    # --------------------------------------------------------- navegador
    NO_BROWSER = ("Para eso hace falta conectar el navegador: pestaña Órdenes → «🌐 "
                  "Navegador…».")

    def browser_tabs(self) -> list[dict] | None:
        """Pestañas abiertas, o None si la extensión no está conectada."""
        try:
            return self.browser.tabs()
        except (BrowserError, OSError):
            return None

    def search(self, a: Action) -> Result:
        """Buscar (y con `play`, poner el primer resultado). Con la extensión, en la
        pestaña de ese sitio si ya hay una; si no, en una nueva."""
        label = f"«{a.query}» en {a.label}"
        tabs = self.browser_tabs() if a.target in PLAYER_SITES or a.play else None
        if tabs is not None and a.target in PLAYER_SITES:
            same = [t for t in tabs if site_of(t) == a.target]
            t = player_tab(same, a.target) if same else None
            try:
                r = self.browser.call("search_play", {
                    "tabId": t["id"] if t else None, "site": a.target, "query": a.query,
                    "play": a.play}, timeout=45 if a.play else 10)
            except BrowserError as e:
                if not a.play:
                    return self.open_url(a.url, label, reuse=False)
                return Result(False, f"He buscado {label}, pero no he podido ponerlo ({e}).")
            if not a.play:
                return Result(True, f"Buscando {label}.")
            msg = f"Poniendo «{r.get('title') or a.query}» en {a.label}."
            if r.get("paused"):
                msg += " No ha empezado sola: dale al play (el navegador no deja reproducir sin tocar la página)."
            return Result(True, msg)
        if tabs is not None:
            t = tab_for_url(tabs, a.url)
            if t:
                try:
                    self.browser.call("open", {"url": a.url, "tabId": t["id"]})
                    return Result(True, f"Buscando {label} en su pestaña.")
                except BrowserError:
                    pass
        return self.open_url(a.url, label, reuse=False)

    def player(self, a: Action) -> Result:
        tabs = self.browser_tabs()
        if a.target == "now_playing":
            return self.now_playing(tabs)
        t = player_tab(tabs, a.query) if tabs is not None else None
        if not t and a.pc_fallback and a.target in PC_VOLUME:
            return self.volume(str(a.value) if a.target == "volume_set" else PC_VOLUME[a.target])
        if tabs is None:
            return Result(False, self.NO_BROWSER)
        if not t:
            where = SITE_NAMES.get(a.query, "YouTube ni YouTube Music")
            return Result(False, f"No tienes {where} abierto en el navegador.")
        site = SITE_NAMES[site_of(t)]
        try:
            r = self.browser.call("player", {"tabId": t["id"], "action": a.target,
                                             "value": a.value or None})
        except BrowserError as e:
            return Result(False, browser_error(e, site))
        title = r.get("title") or site
        if a.target.startswith("volume"):
            return Result(True, f"Volumen de {site} al {r.get('volume')} %.")
        if a.target == "mute":
            return Result(True, f"{site} en silencio.")
        if a.target == "unmute":
            return Result(True, f"{site} con sonido (al {r.get('volume')} %).")
        done = bool(r.get("done"))
        msgs = {"like": (f"Me gusta: «{title}».", f"Ya le habías dado a me gusta a «{title}»."),
                "unlike": (f"Quitado el me gusta de «{title}».", f"«{title}» no tenía me gusta."),
                "dislike": (f"No me gusta: «{title}».", f"Ya le habías dado a no me gusta a "
                                                       f"«{title}».")}
        return Result(True, msgs[a.target][0 if done else 1])

    def media_in_tab(self, what: str, site: str, tabs: list[dict]) -> Result | None:
        """None si no hay pestaña de YouTube / YouTube Music a la que aplicarlo (entonces,
        playerctl para otros reproductores)."""
        cands = [t for t in tabs if site_of(t) and (not site or site_of(t) == site)]
        if not cands:
            return None
        audible = [t for t in cands if t.get("audible")]
        if what == "pause" and not site and audible:
            targets = audible                      # «pausa»: todo lo que suena
        elif what in ("play", "toggle") or site:
            targets = [player_tab(cands, site)]
        else:                                      # siguiente, anterior, desde el principio
            targets = [audible[0] if audible else player_tab(cands, site)]
        try:
            res = [self.browser.call("player", {"tabId": t["id"], "action": what})
                   for t in targets]
            r = res[0]
            if r.get("playing") is True or what == "play":
                # que no suenen dos a la vez: lo demás que suene, en pausa
                for t in tabs:
                    if t.get("audible") and site_of(t) and t["id"] not in {x["id"] for x in targets}:
                        self.browser.call("player", {"tabId": t["id"], "action": "pause"})
        except BrowserError as e:
            return Result(False, browser_error(e, SITE_NAMES[site_of(targets[0])]))
        name = SITE_NAMES[site_of(targets[0])]
        title = f"«{r['title']}»" if r.get("title") else name
        msg = {"play": f"Reanudando {title} en {name}.", "pause": f"En pausa ({name}).",
               "next": f"Siguiente en {name}.", "previous": f"Anterior en {name}.",
               "restart": f"Desde el principio: {title}.",
               "toggle": (f"Reanudando {title} en {name}." if r.get("playing")
                          else f"En pausa ({name}).")}[what]
        if what in ("play", "toggle") and r.get("playing") is False:
            msg = (f"Le he dado al play en {name}, pero no empieza: puede que el navegador "
                   "no deje reproducir sin tocar la página. Dale tú al play una vez.")
            return Result(False, msg)
        return Result(True, msg)

    def now_playing(self, tabs: list[dict] | None) -> Result:
        """Qué suena: la pestaña que suena (o la de YouTube Music / YouTube) y, sin la
        extensión, lo que diga playerctl."""
        if tabs:
            t = next((t for t in tabs if t.get("audible")), None) or player_tab(tabs)
            if t:
                try:
                    r = self.browser.call("now_playing", {"tabId": t["id"]})
                except BrowserError:
                    r = {}
                if r.get("title"):
                    who = f" de {r['artist']}" if r.get("artist") else ""
                    head = "Está en pausa" if r.get("paused") else "Suena"
                    return Result(True, f"{head}: «{r['title']}»{who}.")
        if self.runner.which("playerctl"):
            rc, out = self.runner.run(["playerctl", "metadata", "--format",
                                       "{{artist}}\t{{title}}"])
            if rc == 0 and out.strip():
                artist, _, title = out.strip().partition("\t")
                if title or artist:
                    return Result(True, f"Suena: «{title or artist}»" +
                                  (f" de {artist}." if title and artist else "."))
        return Result(False, "No sé qué está sonando." if tabs is not None else
                      "No hay nada sonando que pueda ver.")

    def tab(self, a: Action) -> Result:
        tabs = self.browser_tabs()
        if tabs is None:
            return Result(False, self.NO_BROWSER)
        if a.target == "list":
            if not tabs:
                return Result(True, "No tienes pestañas abiertas.")
            names = [_short(t.get("title") or t.get("url", "")) for t in tabs]
            more = f" y {len(names) - 8} más" if len(names) > 8 else ""
            return Result(True, f"Tienes {len(tabs)} pestaña{'s' if len(tabs) != 1 else ''}: "
                          + "; ".join(names[:8]) + more + ".")
        if a.target == "current":
            cur = next((t for t in tabs if t.get("active") and t.get("focused")), None) or \
                next((t for t in tabs if t.get("active")), None)
            if not cur:
                return Result(True, "No tienes pestañas abiertas.")
            extra = f" (tienes {len(tabs)} abiertas)" if len(tabs) > 1 else ""
            sound = " Está sonando." if cur.get("audible") else ""
            return Result(True, f"Tienes delante «{_short(cur.get('title') or cur.get('url', ''), 80)}»"
                          f"{extra}.{sound}")
        if a.target in ("close", "close_all") and not a.query:
            cur = [t for t in tabs if t.get("active") and t.get("focused")]
            hits = cur[:1]
        else:
            hits = find_tabs(tabs, a.query, normalize)
            if not hits:
                key = self.find_site(a.query)
                t = tab_for_url(tabs, self.sites()[key]["url"]) if key else None
                hits = [t] if t else []
        if not hits:
            return Result(False, f"No encuentro ninguna pestaña de «{a.query}».")
        try:
            if a.target in ("focus", "play"):
                t = next((t for t in hits if t.get("audible")), None) or \
                    next((t for t in hits if t.get("focused")), hits[0])
                self.browser.call("focus", {"tabId": t["id"]})
                name = _short(t.get("title", ""), 60)
                if a.target == "focus":
                    return Result(True, f"Te llevo a «{name}».")
                if not site_of(t):
                    return Result(True, f"Te llevo a «{name}» (no es de YouTube ni de YouTube "
                                        "Music, así que no puedo darle al play).")
                r = self.browser.call("player", {"tabId": t["id"], "action": "play"})
                for o in tabs:                        # que no suenen dos a la vez
                    if o.get("audible") and site_of(o) and o["id"] != t["id"]:
                        self.browser.call("player", {"tabId": o["id"], "action": "pause"})
                if r.get("playing") is False:
                    return Result(False, f"Te llevo a «{name}», pero no empieza: dale tú al "
                                         "play una vez (el navegador no deja sin tocar la página).")
                return Result(True, f"Reproduciendo «{name}».")
            if a.target == "close" and len(hits) > 1:
                return Result(True, f"Hay {len(hits)}: " + "; ".join(
                    _short(t.get("title", "")) for t in hits[:6]) +
                    f". Di «cierra las pestañas de {a.query}» para cerrarlas todas.")
            for t in hits:
                self.browser.call("close", {"tabId": t["id"]})
        except BrowserError as e:
            return Result(False, browser_error(e, "el navegador"))
        if len(hits) == 1:
            return Result(True, f"Cerrada «{_short(hits[0].get('title', ''))}».")
        return Result(True, f"Cerradas {len(hits)} pestañas.")

    def media(self, what: str, site: str = "") -> Result:
        """Play, pausa, siguiente… Con la extensión y YouTube / YouTube Music abiertos, en
        su pestaña (playerctl no distingue pestañas: le daría al último reproductor del
        navegador). Si no, playerctl."""
        tabs = self.browser_tabs()
        if tabs is not None:
            r = self.media_in_tab(what, site, tabs)
            if r is not None:
                return r
        if site and tabs is not None and what == "play":    # no está abierto: se abre
            return self.open_url(self.sites()[site]["url"], SITE_NAMES[site])
        if site:
            return Result(False, self.NO_BROWSER if tabs is None else
                          f"No tienes {SITE_NAMES[site]} abierto en el navegador.")
        if not self.runner.which("playerctl"):
            return Result(False, "Para controlar la música hace falta playerctl "
                                 "(sudo apt install playerctl).")
        cmd = {"toggle": ["play-pause"], "restart": ["position", "0"]}.get(what, [what])
        rc, out = self.runner.run(["playerctl"] + cmd)
        if rc != 0:
            if "No players" in out or "no players" in out.lower():
                return Result(False, "No hay nada reproduciéndose.")
            return Result(False, f"playerctl: {out.strip()[:120]}")
        return Result(True, {"play": "Reanudando.", "pause": "En pausa.",
                             "toggle": "Hecho.", "next": "Siguiente.",
                             "previous": "Anterior.",
                             "restart": "Desde el principio."}.get(what, "Hecho."))

    def volume(self, what: str) -> Result:
        sink_w, sink_p = "@DEFAULT_AUDIO_SINK@", "@DEFAULT_SINK@"
        if self.runner.which("wpctl"):
            cmd = {"up": ["wpctl", "set-volume", "-l", "1.0", sink_w, "10%+"],
                   "down": ["wpctl", "set-volume", sink_w, "10%-"],
                   "mute": ["wpctl", "set-mute", sink_w, "1"],
                   "unmute": ["wpctl", "set-mute", sink_w, "0"]}.get(
                what, ["wpctl", "set-volume", sink_w, f"{what}%"])
        elif self.runner.which("pactl"):
            cmd = {"up": ["pactl", "set-sink-volume", sink_p, "+10%"],
                   "down": ["pactl", "set-sink-volume", sink_p, "-10%"],
                   "mute": ["pactl", "set-sink-mute", sink_p, "1"],
                   "unmute": ["pactl", "set-sink-mute", sink_p, "0"]}.get(
                what, ["pactl", "set-sink-volume", sink_p, f"{what}%"])
        else:
            return Result(False, "No encuentro wpctl ni pactl para cambiar el volumen.")
        rc, out = self.runner.run(cmd)
        if rc != 0:
            return Result(False, f"No he podido cambiar el volumen: {out.strip()[:120]}")
        return Result(True, {"up": "Subo el volumen.", "down": "Bajo el volumen.",
                             "mute": "Silenciado.", "unmute": "Sonido activado."}.get(
            what, f"Volumen al {what} %."))
