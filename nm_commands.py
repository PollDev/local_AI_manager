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
- Las webs se abren en el navegador por defecto (xdg-settings). Si ya está abierto, la
  página sale en una pestaña nueva de su ventana (así funcionan Chromium, Brave y
  Firefox al recibir una URL) y se trae la ventana al frente.

Sin Qt: se usa desde la pestaña Órdenes, desde las pestañas de asistente y desde
`local-ai-manager --do "…"`.
"""
import configparser
import difflib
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
              "carpeta personal", "mis archivos", "nemo"],
    "text": ["editor de texto", "editor de textos", "bloc de notas", "editor"],
    "terminal": ["terminal", "consola", "la terminal", "una terminal"],
}
ROLE_MIME = {"files": "inode/directory", "text": "text/plain"}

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


def _locale_values(sec, key: str) -> list[str]:
    vals = []
    for k in (f"{key}[es_ES]", f"{key}[es]", key):
        v = sec.get(k)
        if v and v not in vals:
            vals.append(v)
    return vals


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

    def describe(self) -> str:
        return {"open_app": f"abrir {self.label}", "open_url": f"abrir {self.label}",
                "search": f"buscar «{self.query}» en {self.label}",
                "media": f"música: {self.target}", "volume": f"volumen: {self.target}",
                "close_app": f"cerrar {self.label}", "blender": "abrir Blender",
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
                r"reproduce|quita la pausa)(?:\s+(?:la|el)?\s*(?:musica|cancion|"
                r"reproduccion|video|audio))?$"), "play"),
    (re.compile(r"^(?:la\s+)?(?:siguiente|proxima)(?:\s+(?:cancion|tema|pista|video))?$|"
                r"^(?:pasa|salta|cambia)(?:\s+(?:de|la|el))?\s*(?:cancion|tema|pista)?"
                r"(?:\s+siguiente)?$|^otra cancion$"), "next"),
    (re.compile(r"^(?:la\s+)?(?:anterior)(?:\s+(?:cancion|tema|pista))?$|"
                r"^(?:cancion|tema|pista)\s+anterior$|^vuelve a la (?:cancion )?anterior$"),
     "previous"),
]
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
VOLUME_SET_RE = re.compile(r"^(?:pon\s+)?(?:el\s+)?(?:volumen|sonido)\s+(?:al|a|en)\s+"
                           r"(\d{1,3})(?:\s*(?:por ciento|%))?$")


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


def action_json(a: Action, result: str) -> dict:
    """Una acción hecha, en el formato del esquema del modelo; reply = lo que pasó."""
    kind = {"open_url": "open_site", "reply": "none", "blender": "open_app"}.get(a.kind, a.kind)
    if a.kind in ("open_app", "close_app"):
        target = a.app.name if a.app else a.label
    elif a.kind in ("open_url", "search", "blender"):
        target = a.label
    else:
        target = a.target
    return {"action": kind, "target": target, "query": a.query, "reply": result}


class CommandEngine:
    def __init__(self, cfg: dict | None = None, index: AppIndex | None = None,
                 runner: Runner | None = None):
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
        for rx, what in MEDIA_RULES:
            if rx.match(t):
                return Action("media", target=what)
        m = VOLUME_SET_RE.match(t)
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
                    return self._search(site, mm.group(1))
            site = self.find_site(what)
            if site:
                return self._site(site)
            if re.fullmatch(r"(?:algo de |un poco de )?musica", what):
                return self._site(MUSIC_SITE)
            mm = re.match(r"^(?:musica|canciones|la cancion|cancion|el disco|el album|"
                          r"algo)\s+(?:de\s+)?(.+)$", what)
            if mm:
                return self._search(MUSIC_SITE, mm.group(1))
            if not verb.startswith("pon"):               # «reproduce lofi», «toca Queen»
                return self._search(MUSIC_SITE, what, explicit=False)
            mm = re.match(r"^a\s+(.+)$", what)          # «ponme a Rosalía»
            if mm:
                return self._search(MUSIC_SITE, mm.group(1), explicit=False)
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
                return Action(last.kind, target=last.target, query=last.query, app=last.app,
                              url=last.url, label=last.label, explicit=last.explicit,
                              source="memory")
            return None
        if CLOSE_IT_RE.match(t):
            app = self.memory.last_app()
            if app:
                return Action("close_app", app=app, label=app.name, source="memory")
        return None

    def _site(self, key: str) -> Action:
        s = self.sites()[key]
        return Action("open_url", url=s["url"], label=s["name"])

    def _search(self, key: str, query: str, explicit: bool = True) -> Action:
        s = self.sites()[key]
        query = query.strip()
        url = s["search"].replace("{q}", urllib.parse.quote_plus(query))
        return Action("search", url=url, label=s["name"], query=query, explicit=explicit)

    def _open_target(self, target: str, raw: str) -> Action | None:
        target = IN_BROWSER_RE.sub("", target).strip()
        new = bool(NEW_RE.match(target)) or "nueva ventana" in target
        target = NEW_RE.sub("", target)
        target = re.sub(r"\s+en\s+(?:una\s+)?nueva ventana$", "", target)
        target = strip_articles(target)
        if not target:
            return None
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
                                                  "volume", "close_app", "none"]},
            "target": {"type": "string"},
            "query": {"type": "string"},
            "reply": {"type": "string"}},
            "required": ["action", "target", "query", "reply"]}

    def model_prompt(self) -> str:
        sites = ", ".join(f"{k} ({s['name']})" for k, s in self.sites().items())
        apps = "; ".join(self.index.names()[:250])
        return (
            "Conviertes la petición del usuario (español de España, puede venir de un "
            "dictado con errores) en UNA acción para su PC con Linux. Responde solo JSON.\n"
            "Acciones:\n"
            "- open_app: target = nombre EXACTO de una app de la lista.\n"
            "- open_site: target = clave de un sitio de la lista.\n"
            "- search: target = clave de un sitio, query = lo que hay que buscar "
            f"(música → {MUSIC_SITE}).\n"
            "- media: target = play | pause | toggle | next | previous | restart (la canción "
            "desde el principio).\n"
            "- volume: target = up | down | mute | unmute o un número 0-100.\n"
            "- close_app: target = nombre EXACTO de una app de la lista.\n"
            "- none: no es ninguna de estas (borrar o mover archivos, cualquier otra "
            "cosa). reply = una frase corta para el usuario. Si es una pregunta rápida "
            "(una cuenta, un dato sencillo), reply = la respuesta, corta.\n"
            "Antes van las últimas órdenes de esta conversación, con lo que se hizo y "
            "cómo salió (en reply). Úsalas para entender referencias: «otra vez», "
            "«ciérrala», «súbelo más», «y ahora divídelo entre dos» (sobre el resultado "
            "anterior). Si la orden no depende de lo anterior, ignóralo.\n"
            "No inventes apps ni sitios. reply: frase corta en español de España de lo "
            "que vas a hacer.\n"
            f"Sitios: {sites}\nApps instaladas: {apps}")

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
        if kind == "media" and target in ("play", "pause", "toggle", "next", "previous",
                                          "restart"):
            return Action("media", target=target, source="model")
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
        if a.kind in ("open_url", "search"):
            return self.open_url(a.url, a.label if a.kind == "open_url"
                                 else f"«{a.query}» en {a.label}")
        if a.kind == "media":
            return self.media(a.target)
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
        return Result(False, "Orden desconocida.")

    def open_url(self, url: str, label: str) -> Result:
        if not url.startswith(("https://", "http://")):
            return Result(False, "Solo abro direcciones web.")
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

    def media(self, what: str) -> Result:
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
