"""Configuración, rutas y utilidades compartidas de Local AI Manager."""
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
from pathlib import Path

APP_ID = "local-ai-manager"


def app_socket_path() -> str:
    """Socket de la instancia única (atajos --talk/--do). En la carpeta privada de ejecución
    del usuario (700), no en /tmp, donde otro usuario del equipo podría conectarse."""
    run = os.environ.get("XDG_RUNTIME_DIR")
    if run and os.path.isdir(run):
        return os.path.join(run, APP_ID + ".sock")
    import tempfile
    return os.path.join(tempfile.gettempdir(), f"{APP_ID}-{os.getuid()}.sock")


def read_version() -> str:
    """Versión de la app (archivo VERSION junto al código; «dev» si no está)."""
    try:
        return (Path(__file__).resolve().parent / "VERSION").read_text().strip() or "dev"
    except OSError:
        return "dev"


APP_VERSION = read_version()
CONFIG_PATH = Path.home() / ".config" / APP_ID / "config.json"
DATA_DIR = Path.home() / ".local" / "share" / APP_ID
ENGINE_DIR = DATA_DIR / "llama.cpp"      # binarios de llama.cpp descargados
DL_DIR = DATA_DIR / "downloads"          # archivos temporales de descarga

USER_AGENT = f"local-ai-manager/{APP_VERSION}".encode()

# Hasta la 1.11 la app se llamaba Nemotron Manager (carpetas «nemotron-manager»).
LEGACY_ID = "nemotron-manager"
LEGACY_CONFIG_DIR = Path.home() / ".config" / LEGACY_ID
LEGACY_DATA_DIR = Path.home() / ".local" / "share" / LEGACY_ID


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except (ValueError, OSError):
        return False


def _rewrite_paths(f: Path, pairs: list[tuple[str, str]]) -> bool:
    """Cambia las rutas antiguas por las nuevas dentro de un archivo de texto."""
    try:
        text = f.read_text(encoding="utf-8")
    except OSError:
        return False
    new = text
    for old, cur in pairs:
        new = new.replace(old, cur)
    if new != text:
        f.write_text(new, encoding="utf-8")
        return True
    return False


def migrate_legacy(drop: tuple[str, ...] = (), legacy_config: Path | None = None,
                   legacy_data: Path | None = None) -> list[str]:
    """Pasa la configuración y los datos de Nemotron Manager a las carpetas nuevas.

    Solo si la carpeta nueva aún no existe (nunca mezcla ni pisa nada). `drop`: subcarpetas
    de los datos que no se conservan (el instalador quita «venv» y «app», que rehace).
    Los datos no se mueven si este mismo Python vive dentro de ellos (lanzador antiguo).
    Devuelve una línea por cada cosa hecha."""
    old_cfg = legacy_config or LEGACY_CONFIG_DIR
    old_data = legacy_data or LEGACY_DATA_DIR
    new_cfg, new_data = CONFIG_PATH.parent, DATA_DIR
    done = []
    if old_cfg.is_dir() and not new_cfg.exists():
        new_cfg.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old_cfg), str(new_cfg))
        done.append(f"Configuración: {old_cfg} → {new_cfg}")
    if old_data.is_dir() and not new_data.exists() and not _inside(Path(sys.prefix), old_data):
        new_data.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old_data), str(new_data))
        done.append(f"Datos (motor, deshacer, copias, restauración): {old_data} → {new_data}")
        for name in drop:
            shutil.rmtree(new_data / name, ignore_errors=True)
    pairs = [(str(old_data), str(new_data)), (str(old_cfg), str(new_cfg)),
             ("~/.local/share/" + LEGACY_ID, "~/.local/share/" + APP_ID),
             ("~/.config/" + LEGACY_ID, "~/.config/" + APP_ID)]
    for f in (CONFIG_PATH, new_data / "undo.json"):
        if f.exists() and _rewrite_paths(f, pairs):
            done.append(f"Rutas actualizadas en {f.name}")
    return done

CONTEXT_PATH = CONFIG_PATH.parent / "contexto.md"   # contexto personal para el asistente
MAX_CONTEXT_CHARS = 6000

CONTEXT_TEMPLATE = """<!--
  Contexto personal para el asistente de Local AI Manager.
  Se añade a sus instrucciones en cada mensaje (no hace falta reiniciar nada).
  Los comentarios como este se ignoran. Sé breve: todo esto ocupa contexto del modelo.
-->

## Sobre mí

## Cómo nombro los archivos
<!-- p. ej.: snake_case, sin espacios ni tildes; versiones con sufijo _v01, _v02 -->

## Cómo organizo las carpetas
<!-- p. ej.: proyectos en ~/Proyectos/<cliente>/<proyecto>/{blend,tex,export,docs} -->

## Reglas para el asistente
<!-- p. ej.: no toques nunca la carpeta X; pregúntame antes de mover .blend -->
"""


BLENDER_CONTEXT_PATH = CONFIG_PATH.parent / "contexto_blender.md"   # solo el asistente de Blender

BLENDER_CONTEXT_TEMPLATE = """<!--
  Contexto para el asistente de Blender de Local AI Manager (el de archivos no lo lee).
  El asistente de Blender usa este archivo y también contexto.md, el general.
  Los comentarios como este se ignoran. Sé breve: todo esto ocupa contexto del modelo.
-->

## Cómo trabajo en Blender
<!-- p. ej.: hago rigs de personajes para animación; uso Blender 5.x -->

## Cómo empiezan mis scripts
<!-- El asistente escribirá así el principio de cada script. P. ej.:
import bpy

arm = bpy.context.object
bones = arm.pose.bones
-->

## Cómo nombro huesos y objetos
<!-- p. ej.: deformación con prefijo DEF-, controles con CTRL-, lados con .L / .R -->

## Reglas para el asistente
<!-- p. ej.: no borres nunca huesos; no toques la colección «Referencias» -->
"""


def load_user_context(path: Path | None = None) -> str:
    """Contenido de contexto.md (o del archivo dado) sin comentarios HTML ni secciones vacías."""
    try:
        text = (path or CONTEXT_PATH).read_text(encoding="utf-8")
    except OSError:
        return ""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    # quitar encabezados sin contenido debajo
    blocks = re.split(r"(?m)^(?=#)", text)
    kept = [b.strip() for b in blocks
            if b.strip() and (not b.lstrip().startswith("#") or b.strip().count("\n") > 0)]
    return "\n\n".join(kept)[:MAX_CONTEXT_CHARS]


def ensure_context_file(blender: bool = False) -> Path:
    """Crea con su plantilla, si no existe, contexto.md o (blender=True) contexto_blender.md."""
    path, template = ((BLENDER_CONTEXT_PATH, BLENDER_CONTEXT_TEMPLATE) if blender
                      else (CONTEXT_PATH, CONTEXT_TEMPLATE))
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(template, encoding="utf-8")
    return path

DEFAULT_PROFILE = {
    "hostname": "",          # si coincide con el hostname del equipo, se elige solo
    "model": "",             # ruta al .gguf
    "ngl": 99,               # capas en GPU
    "ctx": 16384,            # contexto
    "port": 8080,
    "reasoning": True,       # razonamiento (thinking) activado
    "extra_args": "",        # argumentos extra para llama-server
}

DEFAULT_CONFIG = {
    "llama_server": "",      # vacío = el instalado por la app
    "models_dir": "~/models",
    "last_profile": "",
    "engine": {},            # {tag, variant, path, lib_dirs}
    "custom_models": [],     # [{repo, pattern, source: hf|ms}]
    "model_source": {},      # id del modelo -> fuente elegida (hf|ms)
    "model_args": {},        # modelo (ruta relativa a models_dir) -> args extra
    "profiles": {
        "Torre": dict(DEFAULT_PROFILE),
        "Portátil": dict(DEFAULT_PROFILE, ctx=8192),
    },
}

SPLIT_RE = re.compile(r"-(\d{5})-of-\d{5}\.gguf$")

# Perfil «Ligero»: un modelo pequeño y poco contexto para tener el asistente abierto junto a
# Blender (o un juego) con la VRAM que dejan libre.
LIGHT_PROFILE = "Ligero"
LIGHT_CTX = 8192
LIGHT_MAX_PARAMS = 5.0          # miles de millones de parámetros (4B sí, 8B/9B no)
LIGHT_MAX_BYTES = 4 * 1024 ** 3  # sin el tamaño en el nombre, lo que ocupe el archivo
_PARAMS_RE = re.compile(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)[bB](?![A-Za-z0-9])")


def model_params(name: str) -> float | None:
    """Miles de millones de parámetros según el nombre («Qwen3.5-4B» → 4.0). En un MoE
    («30B-A3B») cuenta el total, que es lo que ocupa."""
    found = [float(m) for m in _PARAMS_RE.findall(Path(name).name)]
    return max(found) if found else None


def pick_light_model(models: list[Path]) -> Path | None:
    """El mejor modelo pequeño: el de más parámetros sin pasar de LIGHT_MAX_PARAMS (si no
    lo dice el nombre, el archivo más grande que no pase de LIGHT_MAX_BYTES)."""
    best, best_key = None, None
    for p in models:
        try:
            size = p.stat().st_size
        except OSError:
            continue
        n = model_params(p.name)
        if (n is not None and n > LIGHT_MAX_PARAMS) or size > LIGHT_MAX_BYTES:
            continue
        key = (n or 0, size)
        if best_key is None or key > best_key:
            best, best_key = p, key
    return best


def light_profile(model: str, base: dict | None = None) -> dict:
    """Perfil Ligero: GPU en Auto (llama.cpp usa la VRAM que quede), 8K y sin razonar."""
    return dict(DEFAULT_PROFILE, model=model, ngl=-1, ctx=LIGHT_CTX, reasoning=False,
                port=int((base or {}).get("port", DEFAULT_PROFILE["port"])))


def expand(p: str) -> str:
    return os.path.expanduser(os.path.expandvars(p or ""))


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if CONFIG_PATH.exists():
        try:
            user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            cfg.update({k: v for k, v in user.items() if k != "profiles"})
            if user.get("profiles"):
                cfg["profiles"] = {
                    name: dict(DEFAULT_PROFILE, **prof)
                    for name, prof in user["profiles"].items()
                }
        except (OSError, json.JSONDecodeError) as e:
            print(f"[{APP_ID}] config ilegible, uso valores por defecto: {e}")
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(CONFIG_PATH)


def server_binary(cfg: dict) -> str:
    """Ruta a llama-server: la manual si está puesta, si no la instalada por la app."""
    manual = expand(cfg.get("llama_server", ""))
    if manual:
        return manual
    return cfg.get("engine", {}).get("path", "")


def engine_lib_dirs(cfg: dict, binary: str) -> list[str]:
    """Carpetas a añadir a LD_LIBRARY_PATH para lanzar llama-server."""
    dirs = []
    if binary:
        dirs.append(str(Path(binary).parent))
    eng = cfg.get("engine", {})
    if eng.get("path") and binary == eng["path"]:
        dirs += [d for d in eng.get("lib_dirs", []) if d not in dirs]
    return dirs


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", port)) == 0


def find_models(models_dir: str) -> list[Path]:
    root = Path(expand(models_dir))
    if not root.is_dir():
        return []
    out = []
    for p in sorted(root.rglob("*.gguf")):
        if is_mmproj(p.name):
            continue
        m = SPLIT_RE.search(p.name)
        if m and m.group(1) != "00001":   # modelos partidos: solo la primera parte
            continue
        out.append(p)
    return out


# Proyector de visión (mmproj): F16 es el estándar y va bien en GPU y en CPU; Q8_0
# ocupa menos; BF16 es lento si el proyector acaba en la CPU; F32 ocupa el doble.
MMPROJ_PREF = ("f16", "q8_0", "bf16", "f32")


def is_mmproj(name: str) -> bool:
    return "mmproj" in Path(name).name.lower() and name.lower().endswith(".gguf")


def mmproj_rank(name: str) -> int:
    low = Path(name).name.lower()
    for i, tag in enumerate(MMPROJ_PREF):
        if re.search(rf"(?<![a-z0-9]){re.escape(tag)}(?![a-z0-9])", low):
            return i
    return len(MMPROJ_PREF)


def find_mmproj(model: str | Path) -> list[Path]:
    """Proyectores de visión en la carpeta del modelo, el preferido primero."""
    if not model:
        return []
    d = Path(model).parent
    if not d.is_dir():
        return []
    return sorted((p for p in d.glob("*.gguf") if is_mmproj(p.name)),
                  key=lambda p: (mmproj_rank(p.name), p.name.lower()))


MMPROJ_FLAGS = {"--mmproj", "-mm", "--no-mmproj", "--mmproj-url", "-mmu", "--mmproj-auto"}


def vision_args(mmproj: str | Path | None, enabled: bool, on_cpu: bool,
                extra_args: list[str] | None = None) -> list[str]:
    """Argumentos de llama-server para la visión. Si «Args extra» ya trae algo de
    mmproj, manda lo del usuario y no se añade nada."""
    given = {a.split("=", 1)[0] for a in (extra_args or [])}
    if not enabled or not mmproj or given & MMPROJ_FLAGS or not Path(mmproj).is_file():
        return []
    args = ["--mmproj", str(mmproj)]
    if on_cpu and "--no-mmproj-offload" not in given:
        args.append("--no-mmproj-offload")
    return args


def gpu_info() -> dict | None:
    """{'name', 'driver', 'driver_major', 'vram_mb'} de la primera GPU NVIDIA, o None."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,driver_version,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5).stdout.strip().splitlines()
        name, driver, vram = (x.strip() for x in out[0].split(","))
        return {"name": name, "driver": driver,
                "driver_major": int(driver.split(".")[0]), "vram_mb": int(vram)}
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return None


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit in ("GB", "MB") else f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


# ------------------------------------------------------------------ muestreo
# Valores que la app envía en cada petición del asistente, según la familia del
# modelo (por el nombre del archivo) y si razona o no. Lo que pongas en «Args extra»
# (--temp, --top-p…) manda: ese parámetro deja de enviarse y se usa el del servidor.
SAMPLING_PRESETS = {
    # Lo que usaba la app hasta la 1.2 (recomendación de NVIDIA para Nemotron)
    "nemotron": {True: {"temperature": 0.6, "top_p": 0.95},
                 False: {"temperature": 0.6, "top_p": 0.95}},
    # Qwen3 / Qwen3.5 / Qwen3.6: razonando, el perfil «preciso» de Qwen (código y
    # herramientas); sin razonar, el perfil general de instrucciones.
    "qwen": {True: {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "min_p": 0.0,
                    "presence_penalty": 0.0},
             False: {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0,
                     "presence_penalty": 1.5}},
}
FAMILY_NAMES = {"nemotron": "Nemotron", "qwen": "Qwen", "": "Genérico"}
# parámetro de la petición -> opciones equivalentes de llama-server
SAMPLING_FLAGS = {
    "temperature": ("--temp",), "top_p": ("--top-p",), "top_k": ("--top-k",),
    "min_p": ("--min-p",), "presence_penalty": ("--presence-penalty",),
    "repeat_penalty": ("--repeat-penalty",),
}


def model_family(model_path: str) -> str:
    name = Path(model_path or "").name.lower()
    if "qwen" in name:
        return "qwen"
    if "nemotron" in name:
        return "nemotron"
    return ""


def sampling_for(model_path: str, reasoning: bool, extra_args: list[str] | None = None) -> dict:
    """Parámetros de muestreo para la petición. Sin familia conocida se usan los de
    Nemotron (el comportamiento de siempre)."""
    fam = model_family(model_path) or "nemotron"
    params = dict(SAMPLING_PRESETS[fam][bool(reasoning)])
    given = {a.split("=", 1)[0] for a in (extra_args or [])}
    for key, flags in SAMPLING_FLAGS.items():
        if given & set(flags):
            params.pop(key, None)
    return params


def describe_sampling(model_path: str, reasoning: bool, extra_args: list[str] | None = None) -> str:
    fam = model_family(model_path)
    params = sampling_for(model_path, reasoning, extra_args)
    short = {"temperature": "temp", "presence_penalty": "presence"}
    vals = " · ".join(f"{short.get(k, k)} {v:g}" for k, v in params.items())
    mode = "razonando" if reasoning else "sin razonar"
    return f"{FAMILY_NAMES[fam]} ({mode}): {vals or 'los de Args extra'}"


# ------------------------------------------------------ integridad / extracción
def is_gguf(path: Path) -> bool:
    """True si el archivo empieza por la cabecera mágica de GGUF."""
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"GGUF"
    except OSError:
        return False


def sha256_file(path: Path, chunk: int = 4 * 1024 * 1024, cancelled=lambda: False) -> str | None:
    """SHA-256 de un archivo por bloques. None si se cancela."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            if cancelled():
                return None
            h.update(block)
    return h.hexdigest()


class UnsafeArchive(Exception):
    pass


def _check_member(m: tarfile.TarInfo, dest: Path):
    """Validación manual para Pythons sin tarfile.data_filter."""
    name = Path(m.name)
    if name.is_absolute() or ".." in name.parts:
        raise UnsafeArchive(f"ruta no permitida: {m.name}")
    if not (m.isfile() or m.isdir() or m.issym() or m.islnk()):
        raise UnsafeArchive(f"tipo de entrada no permitido: {m.name}")
    target = Path(os.path.realpath(dest / name))
    if dest != target and dest not in target.parents:
        raise UnsafeArchive(f"sale de la carpeta: {m.name}")
    if m.issym() or m.islnk():
        link = Path(m.linkname)
        base = (dest / name).parent if m.issym() else dest
        real = Path(os.path.realpath(base / link))
        if link.is_absolute() or (dest != real and dest not in real.parents):
            raise UnsafeArchive(f"enlace que apunta fuera: {m.name} -> {m.linkname}")


def safe_extract(archive: Path, dest: Path):
    """Extrae un .tar(.gz) rechazando rutas absolutas, '..', enlaces que salen de
    dest y archivos especiales. Lanza UnsafeArchive o tarfile.TarError."""
    dest = Path(os.path.realpath(dest))
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:*") as tf:
        if hasattr(tarfile, "data_filter"):          # Python 3.12 / 3.11.4 / 3.10.12+
            try:
                tf.extractall(dest, filter="data")
            except tarfile.FilterError as e:
                raise UnsafeArchive(str(e)) from None
        else:
            members = tf.getmembers()
            for m in members:
                _check_member(m, dest)
                # Permisos como los deja el filtro «data»: carpetas en las que se puede
                # entrar, y nada de setuid ni de escritura para el grupo y los demás.
                if m.isdir():
                    m.mode = 0o755
                elif m.isreg():
                    m.mode = (m.mode & 0o755) | 0o600
            tf.extractall(dest, members)
