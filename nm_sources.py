"""
Fuentes de descarga de modelos (sin Qt, para poder probarlo aislado).

- hf: Hugging Face  (API /api/models/<repo>/tree/main, SHA-256 en lfs.oid)
- ms: ModelScope    (API /api/v1/models/<repo>/repo/files, SHA-256 en Sha256)
- url: enlace directo (el SHA-256 lo pone el usuario, si el autor lo publica)
- local: archivo que ya tienes (USB, otro equipo…)

Confianza de un repo: «oficial» si lo publica quien creó el modelo, «llama.cpp» si
lo publica ggml-org (el equipo de llama.cpp, a partir de los pesos oficiales) y
«comunidad» en el resto de casos (unsloth, bartowski…). El SHA-256 solo garantiza
que el archivo es el que publicó ese repo, no que el repo sea de fiar: por eso la
procedencia se muestra siempre y, si el mismo archivo está en dos fuentes, se
comparan sus hashes.
"""
import os
import re
from urllib.parse import quote

HF_BASE = os.environ.get("NM_HF_BASE", "https://huggingface.co")
MS_BASE = os.environ.get("NM_MS_BASE", "https://modelscope.cn")

SOURCE_NAMES = {"hf": "Hugging Face", "ms": "ModelScope"}

# Organizaciones que crean modelos (dueño del repo en minúsculas -> nombre)
CREATORS = {
    "qwen": "Qwen", "nvidia": "NVIDIA", "google": "Google", "meta-llama": "Meta",
    "mistralai": "Mistral AI", "microsoft": "Microsoft", "ibm-granite": "IBM",
    "deepseek-ai": "DeepSeek", "openai": "OpenAI", "zai-org": "Z.ai",
    "moonshotai": "Moonshot", "liquidai": "Liquid AI", "allenai": "Ai2",
    "huggingfacetb": "Hugging Face",
}
LLAMACPP_ORG = "ggml-org"

TRUST_LABEL = {"oficial": "oficial", "llama.cpp": "llama.cpp", "comunidad": "comunidad"}
TRUST_COLOR = {"oficial": "#2ea043", "llama.cpp": "#3b82c4", "comunidad": "#d9822b"}


def owner(repo: str) -> str:
    return repo.split("/", 1)[0]


def trust(repo: str, creator: str = "") -> str:
    """'oficial' | 'llama.cpp' | 'comunidad' según quién publica el repo."""
    who = owner(repo).lower()
    if (creator and who == creator.lower()) or (not creator and who in CREATORS):
        return "oficial"
    if who == LLAMACPP_ORG:
        return "llama.cpp"
    return "comunidad"


def parse_repo(text: str) -> tuple[str, str] | None:
    """Acepta 'usuario/repo' o una URL de HF / ModelScope. -> (fuente, repo) o None.
    Sin URL, la fuente es '' (la decide quien llama)."""
    t = text.strip().strip("/")
    m = re.match(r"^https?://(?:www\.)?(huggingface\.co|hf\.co|modelscope\.cn)/"
                 r"(?:models/)?([^/\s]+/[^/\s?#]+)", t)
    if m:
        src = "ms" if "modelscope" in m.group(1) else "hf"
        return src, m.group(2)
    if re.fullmatch(r"[\w.\-]+/[\w.\-]+", t):
        return "", t
    return None


# --------------------------------------------------------------- listados
def files_api_url(source: str, repo: str, subpath: str = "") -> str:
    if source == "hf":
        path = f"/{subpath}" if subpath else ""
        return f"{HF_BASE}/api/models/{repo}/tree/main{path}?recursive=true"
    if source == "ms":
        return f"{MS_BASE}/api/v1/models/{repo}/repo/files?Revision=master&Recursive=true"
    raise ValueError(f"fuente desconocida: {source}")


def _get(d: dict, *keys, default=None):
    """Lee la primera clave que exista, sin distinguir mayúsculas."""
    low = {k.lower(): v for k, v in d.items()}
    for k in keys:
        if k.lower() in low and low[k.lower()] not in (None, ""):
            return low[k.lower()]
    return default


def parse_files(source: str, data, subpath: str = "") -> list[tuple[str, int, str]] | None:
    """[(ruta, tamaño, sha256)] o None si la respuesta no tiene el formato esperado.
    Las rutas son relativas al repo (como las que acepta file_url)."""
    out = []
    if source == "hf":
        if not isinstance(data, list):
            return None
        for f in data:
            if f.get("type") != "file":
                continue
            lfs = f.get("lfs") or {}
            out.append((f["path"], int(lfs.get("size") or f.get("size") or 0),
                        (lfs.get("oid") or "").lower()))
        return out
    if source == "ms":
        if not isinstance(data, dict):
            return None
        body = _get(data, "Data", default={}) or {}
        files = _get(body, "Files", default=None) if isinstance(body, dict) else None
        if not isinstance(files, list):
            return None
        prefix = subpath.strip("/") + "/" if subpath else ""
        for f in files:
            if str(_get(f, "Type", default="blob")).lower() == "tree":
                continue
            path = _get(f, "Path", "Name", default="")
            if not path or (prefix and not path.startswith(prefix)):
                continue
            sha = str(_get(f, "Sha256", "sha256", default="") or "").lower()
            if not re.fullmatch(r"[0-9a-f]{64}", sha):
                sha = ""
            out.append((path, int(_get(f, "Size", default=0) or 0), sha))
        return out
    raise ValueError(f"fuente desconocida: {source}")


def file_url(source: str, repo: str, path: str) -> str:
    p = quote(path)
    if source == "hf":
        return f"{HF_BASE}/{repo}/resolve/main/{p}"
    if source == "ms":
        return f"{MS_BASE}/models/{repo}/resolve/master/{p}"
    raise ValueError(f"fuente desconocida: {source}")


def page_url(source: str, repo: str) -> str:
    return f"https://huggingface.co/{repo}" if source == "hf" else \
        f"https://modelscope.cn/models/{repo}"


# ------------------------------------------------------- comparar fuentes
def hash_conflicts(a: list, b: list) -> list[str]:
    """Archivos con el mismo nombre y SHA-256 distinto en dos listados."""
    hb = {os.path.basename(p): h for p, _s, h in b if h}
    return [os.path.basename(p) for p, _s, h in a
            if h and hb.get(os.path.basename(p)) not in (None, h)]


# ------------------------------------------------------- cuantizaciones
_SPLIT = r"-\d{5}-of-\d{5}"
_QUANT_RE = re.compile(
    r"(?:^|[-_.])((?:UD-)?(?:I?Q\d(?:_[A-Z0-9]+)*|BF16|F16|F32|MXFP4(?:_MOE)?|TQ\d_\d))"
    rf"(?:{_SPLIT})?\.gguf$", re.IGNORECASE)


def quant_of(path: str) -> str:
    """Cuantización de un archivo GGUF por su nombre ('Q4_K_M', 'UD-Q4_K_XL', 'Q4_0'…).
    Si el nombre no la indica, el nombre del archivo sin la parte de modelo partido."""
    name = os.path.basename(path)
    m = _QUANT_RE.search(name)
    if m:
        return m.group(1).upper()
    return re.sub(rf"(?:{_SPLIT})?\.gguf$", "", name, flags=re.IGNORECASE)


def quant_pattern(quant: str) -> str:
    """Regex que encuentra los archivos de esa cuantización (y solo esos: 'Q4_K_M' no
    coge 'UD-Q4_K_M')."""
    m = _QUANT_RE.search("x-" + quant + ".gguf")
    if m and m.group(1).upper() == quant.upper():
        guard = "" if quant.upper().startswith("UD-") else "(?<!UD)"
        return guard + r"(?:^|[-_./])" + re.escape(quant) + rf"(?:{_SPLIT})?\.gguf$"
    # sin etiqueta reconocible: el nombre exacto del archivo
    return r"(?:^|/)" + re.escape(quant) + rf"(?:{_SPLIT})?\.gguf$"


def list_quants(files) -> list[tuple[str, int, int]]:
    """[(cuantización, tamaño total, nº de archivos)] de los .gguf de un listado,
    sin el mmproj (visión), de menor a mayor tamaño."""
    out: dict[str, list[int]] = {}
    for path, size, _sha in files:
        low = path.lower()
        if not low.endswith(".gguf") or "mmproj" in os.path.basename(low):
            continue
        q = quant_of(path)
        acc = out.setdefault(q, [0, 0])
        acc[0] += size
        acc[1] += 1
    return sorted(((q, s, n) for q, (s, n) in out.items()), key=lambda x: (x[1], x[0]))


# ------------------------------------------------------------- URL directa
def url_filename(url: str) -> str:
    """Nombre de archivo de una URL de descarga ('' si no parece un .gguf)."""
    from urllib.parse import unquote, urlparse
    name = os.path.basename(unquote(urlparse(url).path))
    return name if name.lower().endswith(".gguf") and "/" not in name else ""


def valid_sha256(text: str) -> str:
    """El hash en minúsculas si es un SHA-256 válido; '' si está vacío. ValueError si no."""
    t = text.strip().lower().removeprefix("sha256:")
    if not t:
        return ""
    if not re.fullmatch(r"[0-9a-f]{64}", t):
        raise ValueError("El SHA-256 debe tener 64 caracteres hexadecimales.")
    return t
