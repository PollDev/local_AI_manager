"""Configuración, rutas y utilidades compartidas de Nemotron Manager."""
import hashlib
import json
import os
import re
import socket
import subprocess
import tarfile
from pathlib import Path

APP_ID = "nemotron-manager"
CONFIG_PATH = Path.home() / ".config" / APP_ID / "config.json"
DATA_DIR = Path.home() / ".local" / "share" / APP_ID
ENGINE_DIR = DATA_DIR / "llama.cpp"      # binarios de llama.cpp descargados
DL_DIR = DATA_DIR / "downloads"          # archivos temporales de descarga

USER_AGENT = b"nemotron-manager/1.0"

CONTEXT_PATH = CONFIG_PATH.parent / "contexto.md"   # contexto personal para el asistente
MAX_CONTEXT_CHARS = 6000

CONTEXT_TEMPLATE = """<!--
  Contexto personal para el asistente de Nemotron Manager.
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


def load_user_context() -> str:
    """Contenido de contexto.md sin comentarios HTML ni secciones vacías."""
    try:
        text = CONTEXT_PATH.read_text(encoding="utf-8")
    except OSError:
        return ""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    # quitar encabezados sin contenido debajo
    blocks = re.split(r"(?m)^(?=#)", text)
    kept = [b.strip() for b in blocks
            if b.strip() and (not b.lstrip().startswith("#") or b.strip().count("\n") > 0)]
    return "\n\n".join(kept)[:MAX_CONTEXT_CHARS]


def ensure_context_file() -> Path:
    if not CONTEXT_PATH.exists():
        CONTEXT_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONTEXT_PATH.write_text(CONTEXT_TEMPLATE, encoding="utf-8")
    return CONTEXT_PATH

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
    "custom_models": [],     # [{repo, pattern}]
    "profiles": {
        "Torre": dict(DEFAULT_PROFILE),
        "Portátil": dict(DEFAULT_PROFILE, ctx=8192),
    },
}

SPLIT_RE = re.compile(r"-(\d{5})-of-\d{5}\.gguf$")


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
        if "mmproj" in p.name.lower():
            continue
        m = SPLIT_RE.search(p.name)
        if m and m.group(1) != "00001":   # modelos partidos: solo la primera parte
            continue
        out.append(p)
    return out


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


# ------------------------------------------------------ integridad / extracción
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
            tf.extractall(dest, members)
