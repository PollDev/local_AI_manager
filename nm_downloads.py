"""
Descargas de Local AI Manager: motor llama.cpp (binarios oficiales) y modelos GGUF.

- Motor: última release de ggml-org/llama.cpp en GitHub, variante CUDA 12/13,
  Vulkan o CPU. Se instala en ~/.local/share/local-ai-manager/llama.cpp/.
- Modelos: repos GGUF de Hugging Face o ModelScope, enlaces directos o archivos
  locales, guardados en la carpeta de modelos. Se muestra siempre la procedencia
  (oficial / llama.cpp / comunidad), ver nm_sources.
- Descargas reanudables (.part + cabecera Range).
- Integridad: SHA-256 cuando el origen lo publica (lfs.oid en Hugging Face, Sha256
  en ModelScope, digest en las releases de GitHub). Si el archivo remoto cambia entre
  sesiones, el .part a medias se descarta en vez de mezclar dos versiones. Si el mismo
  archivo está en dos fuentes con hashes distintos, se avisa antes de descargar.
  Los .gguf se comprueban además por su cabecera.
"""
import hashlib
import json
import os
import re
import shutil
import tarfile
import time
from pathlib import Path

from PySide6.QtCore import (QObject, QProcess, QProcessEnvironment, Qt, QThread, QTimer,
                            QUrl, Signal)
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QProgressBar, QPushButton, QVBoxLayout, QWidget)

import nm_sources as src
from nm_common import (DL_DIR, ENGINE_DIR, SPLIT_RE, USER_AGENT, UnsafeArchive, expand,
                       gpu_info, human_size, is_gguf, is_mmproj, mmproj_rank, safe_extract,
                       save_config, sha256_file)

GITHUB_API = os.environ.get("NM_GITHUB_API", "https://api.github.com")
LLAMA_REPO = "ggml-org/llama.cpp"

# Q4_K_M normal (no el «UD-Q4_K_M» de unsloth), entero o partido
Q4KM = r"(?<!UD)-Q4_K_M(-\d{5}-of-\d{5})?\.gguf$"

# sources: fuentes en orden de preferencia; si hay varias, son espejos de los mismos
# archivos (mismo nombre y mismo SHA-256). creator: dueño del repo que se considera
# «oficial». rec: entra en la recomendación por VRAM.
CATALOG = [
    {"id": "nemotron-nano-9b-v2", "name": "Nemotron Nano 9B v2", "quant": "Q4_K_M",
     "creator": "nvidia", "pattern": r"Q4_K_M\.gguf$", "min_vram": 7000, "rec": True,
     "sources": [("hf", "bartowski/nvidia_NVIDIA-Nemotron-Nano-9B-v2-GGUF")],
     "note": "Para GPUs de 8 GB"},
    {"id": "nemotron-3-nano-4b", "name": "Nemotron 3 Nano 4B", "quant": "Q4_K_M",
     "creator": "nvidia", "pattern": r"Q4_K_M\.gguf$", "min_vram": 4000, "rec": True,
     "sources": [("hf", "nvidia/NVIDIA-Nemotron-3-Nano-4B-GGUF")],
     "note": "Para GPUs de 6 GB"},
    {"id": "nemotron-3-nano-30b-a3b", "name": "Nemotron 3 Nano 30B-A3B", "quant": "Q4_K_M",
     "creator": "nvidia", "pattern": r"Q4_K_M(-\d{5}-of-\d{5})?\.gguf$", "min_vram": 0,
     "sources": [("hf", "bartowski/nvidia_Nemotron-3-Nano-30B-A3B-GGUF")],
     "note": "Avanzado: VRAM + RAM con --n-cpu-moe"},
    {"id": "qwen3-4b", "name": "Qwen3 4B", "quant": "Q4_K_M",
     "creator": "Qwen", "pattern": Q4KM, "min_vram": 4000,
     "sources": [("hf", "Qwen/Qwen3-4B-GGUF"), ("ms", "Qwen/Qwen3-4B-GGUF")],
     "note": "Generación anterior, GGUF publicado por Qwen · 6 GB"},
    {"id": "qwen3-8b", "name": "Qwen3 8B", "quant": "Q4_K_M",
     "creator": "Qwen", "pattern": Q4KM, "min_vram": 7000,
     "sources": [("hf", "Qwen/Qwen3-8B-GGUF"), ("ms", "Qwen/Qwen3-8B-GGUF")],
     "note": "Generación anterior, GGUF publicado por Qwen · 8 GB"},
    {"id": "qwen3.5-4b", "name": "Qwen3.5 4B", "quant": "Q4_K_M",
     "creator": "Qwen", "pattern": Q4KM, "min_vram": 4000,
     "sources": [("hf", "unsloth/Qwen3.5-4B-GGUF"), ("ms", "unsloth/Qwen3.5-4B-GGUF")],
     "note": "Qwen no publica GGUF de la 3.5 · 6 GB · visión · motor de 2026"},
    {"id": "qwen3.5-9b", "name": "Qwen3.5 9B", "quant": "Q4_K_M",
     "creator": "Qwen", "pattern": Q4KM, "min_vram": 7000,
     "sources": [("hf", "unsloth/Qwen3.5-9B-GGUF"), ("ms", "unsloth/Qwen3.5-9B-GGUF")],
     "note": "Qwen no publica GGUF de la 3.5 · 8 GB · visión · motor de 2026"},
    {"id": "qwen3.6-35b-a3b", "name": "Qwen3.6 35B-A3B", "quant": "Q4_K_M",
     "creator": "Qwen", "pattern": Q4KM, "min_vram": 0,
     "sources": [("hf", "unsloth/Qwen3.6-35B-A3B-GGUF"), ("ms", "unsloth/Qwen3.6-35B-A3B-GGUF")],
     "note": "Avanzado: VRAM + RAM con --n-cpu-moe (~22 GB)"},
    {"id": "nemotron-3-nano-omni-30b-a3b", "name": "Nemotron 3 Nano Omni 30B-A3B", "quant": "Q4_K_M",
     "creator": "nvidia", "pattern": Q4KM, "min_vram": 0,
     "sources": [("hf", "ggml-org/NVIDIA-Nemotron-3-Nano-Omni-30B-A3B-GGUF")],
     "note": "Avanzado con visión: VRAM + RAM con --n-cpu-moe"},
]

# Modelos de voz (se ejecutan en CPU). "local" es relativo a la carpeta de modelos.
VOICE_CATALOG = [
    {"name": "Whisper small", "quant": "transcripción",
     "repo": "Systran/faster-whisper-small", "creator": "Systran", "pattern": r"^[^/.][^/]*\.(bin|json|txt)$",
     "local": "voz/whisper-small", "note": "Rápido en CPU · recomendado para empezar"},
    {"name": "Whisper medium", "quant": "transcripción",
     "repo": "Systran/faster-whisper-medium", "creator": "Systran", "pattern": r"^[^/.][^/]*\.(bin|json|txt)$",
     "local": "voz/whisper-medium", "note": "Más preciso, algo más lento"},
    {"name": "Piper davefx", "quant": "voz es_ES",
     "repo": "rhasspy/piper-voices", "subpath": "es/es_ES", "creator": "rhasspy",
     "pattern": r"es_ES-davefx-medium\.onnx(\.json)?$",
     "local": "voz/piper", "note": "Voz masculina, español de España"},
    {"name": "Piper sharvard", "quant": "voz es_ES",
     "repo": "rhasspy/piper-voices", "subpath": "es/es_ES", "creator": "rhasspy",
     "pattern": r"es_ES-sharvard-medium\.onnx(\.json)?$",
     "local": "voz/piper", "note": "Otra voz de español de España"},
]

VARIANTS = {
    "auto": "Automático",
    "cuda-12": "CUDA 12",
    "cuda-13": "CUDA 13",
    "vulkan": "Vulkan",
    "cpu": "Solo CPU",
}


# ------------------------------------------------------------- helpers red
def _request(url: str) -> QNetworkRequest:
    req = QNetworkRequest(QUrl(url))
    req.setRawHeader(b"User-Agent", USER_AGENT)
    req.setAttribute(QNetworkRequest.RedirectPolicyAttribute,
                     QNetworkRequest.NoLessSafeRedirectPolicy)
    return req


def get_json(net, url: str, callback):
    """GET asíncrono; callback(data, error_str)."""
    req = _request(url)
    req.setRawHeader(b"Accept", b"application/json")
    req.setTransferTimeout(20000)
    reply = net.get(req)

    def done():
        if reply.error() != QNetworkReply.NoError:
            code = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
            callback(None, f"HTTP {code}" if code else reply.errorString())
        else:
            try:
                callback(json.loads(bytes(reply.readAll())), None)
            except ValueError as e:
                callback(None, f"Respuesta no válida: {e}")
        reply.deleteLater()

    reply.finished.connect(done)


def head_size(net, url: str, callback):
    """HEAD asíncrono siguiendo redirecciones; callback(tamaño o 0, error_str o None)."""
    req = _request(url)
    req.setTransferTimeout(20000)
    reply = net.head(req)

    def done():
        if reply.error() != QNetworkReply.NoError:
            code = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
            callback(0, f"HTTP {code}" if code else reply.errorString())
        else:
            try:
                size = int(reply.header(QNetworkRequest.ContentLengthHeader) or 0)
            except (TypeError, ValueError):
                size = 0
            callback(size, None)
        reply.deleteLater()

    reply.finished.connect(done)


def free_space(path: Path) -> int:
    p = path
    while not p.exists():
        p = p.parent
    return shutil.disk_usage(p).free


def preselect(quants, vram: int, exclude=()) -> int | None:
    """Fila a marcar de entrada: Q4_K_M; si no hay, la mayor que cabe en la GPU; si no,
    la más pequeña."""
    rows = [(i, q, s) for i, (q, s, _n) in enumerate(quants) if q not in exclude]
    if not rows:
        return None
    for i, q, _s in rows:
        if q == "Q4_K_M":
            return i
    fitting = [i for i, _q, s in rows if vram and s < vram * 0.85]
    return fitting[-1] if fitting else rows[0][0]


# ------------------------------------------------------------------ hilos
# Patrón común: el hilo no tiene padre, deja el resultado en self.result y quien lo
# usa se engancha a QThread.finished (se emite cuando el hilo ya ha terminado del todo),
# así nunca se destruye un QThread vivo.
class HashWorker(QThread):
    """Calcula el SHA-256 de un archivo grande sin bloquear la interfaz."""

    def __init__(self, path: Path):
        super().__init__()
        self.path = path
        self.cancelled = False
        self.result = None           # hex o None si se canceló / falló

    def run(self):
        try:
            self.result = sha256_file(self.path, cancelled=lambda: self.cancelled)
        except OSError:
            self.result = None


class ExtractWorker(QThread):
    """Extrae los archivos del motor con validación de rutas (safe_extract)."""

    def __init__(self, archives, dest: Path):
        super().__init__()
        self.archives, self.dest = list(archives), dest
        self.result = "sin terminar"  # "" si todo bien; mensaje de error si no

    def run(self):
        for arc in self.archives:
            try:
                safe_extract(arc, self.dest)
            except UnsafeArchive as e:
                self.result = f"{arc.name}: archivo rechazado por seguridad ({e})"
                return
            except (OSError, tarfile.TarError) as e:
                self.result = f"{arc.name}: {e}"
                return
        self.result = ""


class CopyWorker(QThread):
    """Copia archivos (importar modelos) calculando su SHA-256 a la vez.
    result: {destino: sha256}; error: mensaje o ""."""
    progress = Signal(object, object)      # bytes copiados, total

    def __init__(self, pairs):
        super().__init__()
        self.pairs = list(pairs)           # [(origen, destino)]
        self.cancelled = False
        self.result, self.error = {}, "sin terminar"

    def run(self):
        total = sum(s.stat().st_size for s, _d in self.pairs)
        done = 0
        for s, d in self.pairs:
            d.parent.mkdir(parents=True, exist_ok=True)
            tmp = d.with_name(d.name + ".part")
            h = hashlib.sha256()
            try:
                with open(s, "rb") as fi, open(tmp, "wb") as fo:
                    while block := fi.read(8 * 1024 * 1024):
                        if self.cancelled:
                            raise InterruptedError
                        fo.write(block)
                        h.update(block)
                        done += len(block)
                        self.progress.emit(done, total)
                tmp.replace(d)
                self.result[d] = h.hexdigest()
            except InterruptedError:
                tmp.unlink(missing_ok=True)
                self.error = "Cancelado"
                return
            except OSError as e:
                tmp.unlink(missing_ok=True)
                self.error = f"{s.name}: {e}"
                return
        self.error = ""


def _sidecar(part: Path) -> Path:
    return part.with_name(part.name + ".sha256")


# --------------------------------------------------------------- downloader
class Downloader(QObject):
    """Descarga una lista de archivos en serie, reanudable."""
    progress = Signal(object, object, float)   # bytes hechos, total, velocidad B/s
    finished = Signal(bool, str)               # ok, mensaje
    status = Signal(str)                       # mensajes intermedios (verificando…)

    def __init__(self, net, parent=None):
        super().__init__(parent)
        self.net = net
        self.reply = None
        self.fh = None
        self.queue = []
        self.cancelled = False
        self.hasher = None

    @property
    def busy(self) -> bool:
        return self.reply is not None or bool(self.queue) or self.hasher is not None

    def start(self, items):
        """items: [(url, Path destino, tamaño_esperado o 0[, sha256 hex o ""])]"""
        self.queue = list(items)
        self.total = sum(i[2] for i in items)
        self.done_prev = 0
        self.cancelled = False
        self._samples = [(time.monotonic(), 0)]
        self._last_emit = 0.0
        QTimer.singleShot(0, self._next)

    def cancel(self):
        self.cancelled = True
        self.queue.clear()
        if self.reply:
            self.reply.abort()
        if self.hasher:
            self.hasher.cancelled = True
        self.finished.emit(False, "Cancelado")

    def _next(self):
        if self.cancelled:
            return
        if not self.queue:
            self.finished.emit(True, "")
            return
        item = self.queue.pop(0)
        url, dest, size = item[:3]
        expected = (item[3] if len(item) > 3 else "") or ""
        self.cur_url, self.cur_dest, self.cur_size, self.cur_sha = url, dest, size, expected.lower()
        dest.parent.mkdir(parents=True, exist_ok=True)

        if dest.exists() and (size == 0 or dest.stat().st_size == size):
            self.done_prev += dest.stat().st_size
            QTimer.singleShot(0, self._next)
            return

        self.part = dest.with_name(dest.name + ".part")
        side = _sidecar(self.part)
        if self.part.exists():
            # el .part se empezó con otra versión del archivo remoto: no mezclar
            prev = side.read_text().strip() if side.exists() else ""
            if prev != self.cur_sha:
                self.part.unlink()
        if self.cur_sha:
            side.write_text(self.cur_sha)
        else:
            side.unlink(missing_ok=True)
        self.offset = self.part.stat().st_size if self.part.exists() else 0
        if size and self.offset > size:
            self.part.unlink()
            self.offset = 0
        if size and self.offset == size:
            self._finish_file()
            return

        req = _request(url)
        if self.offset:
            req.setRawHeader(b"Range", f"bytes={self.offset}-".encode())
        self.fh = open(self.part, "ab")
        self.checked = False
        self.reply = self.net.get(req)
        self.reply.readyRead.connect(self._on_ready)
        self.reply.finished.connect(self._on_done)

    def _on_ready(self):
        r = self.reply
        if r is None:
            return
        if not self.checked:
            code = r.attribute(QNetworkRequest.HttpStatusCodeAttribute)
            if self.offset and code == 200:      # el servidor ignoró el Range
                self.fh.seek(0)
                self.fh.truncate()
                self.offset = 0
            self.checked = True
        data = bytes(r.readAll())
        if data:
            self.fh.write(data)
            self.offset += len(data)
            self._emit_progress()

    def _emit_progress(self, force=False):
        now = time.monotonic()
        if not force and now - self._last_emit < 0.2:
            return
        self._last_emit = now
        done = self.done_prev + self.offset
        self._samples.append((now, done))
        self._samples = [s for s in self._samples if now - s[0] <= 3] or [(now, done)]
        t0, b0 = self._samples[0]
        speed = (done - b0) / (now - t0) if now > t0 else 0.0
        self.progress.emit(done, self.total, speed)

    def _on_done(self):
        r = self.reply
        if r.bytesAvailable():
            self._on_ready()
        self.reply = None
        if self.fh:
            self.fh.close()
            self.fh = None
        err, err_str = r.error(), r.errorString()
        r.deleteLater()
        if self.cancelled:
            return
        if err != QNetworkReply.NoError:
            self.queue.clear()
            self.finished.emit(False, f"{self.cur_dest.name}: {err_str}")
            return
        if self.cur_size and self.part.stat().st_size != self.cur_size:
            self.queue.clear()
            self.finished.emit(False, f"{self.cur_dest.name}: tamaño incorrecto, "
                                      "vuelve a intentarlo para reanudar")
            return
        self._finish_file()

    def _finish_file(self):
        if not self.cur_sha:
            return self._commit_file()
        self.status.emit(f"Verificando {self.cur_dest.name} (SHA-256)…")
        self.hasher = HashWorker(self.part)

        def done():
            digest = self.hasher.result
            self.hasher = None
            if self.cancelled:
                return
            if digest is None:
                self.queue.clear()
                return self.finished.emit(False, f"{self.cur_dest.name}: no se pudo verificar")
            if digest != self.cur_sha:
                self.part.unlink(missing_ok=True)
                _sidecar(self.part).unlink(missing_ok=True)
                self.queue.clear()
                return self.finished.emit(
                    False, f"{self.cur_dest.name}: el SHA-256 no coincide (archivo corrupto). "
                           "Se ha borrado; vuelve a descargarlo.")
            self._commit_file()

        self.hasher.finished.connect(done)
        self.hasher.start()

    def _commit_file(self):
        if self.cur_dest.suffix.lower() == ".gguf" and not is_gguf(self.part):
            # una página de error o de inicio de sesión guardada como .gguf
            self.part.unlink(missing_ok=True)
            _sidecar(self.part).unlink(missing_ok=True)
            self.queue.clear()
            return self.finished.emit(False, f"{self.cur_dest.name}: lo descargado no es un "
                                             "modelo GGUF (¿enlace caducado o que pide sesión?)")
        _sidecar(self.part).unlink(missing_ok=True)
        self.part.replace(self.cur_dest)
        self.done_prev += self.cur_dest.stat().st_size
        self.offset = 0
        self._emit_progress(force=True)
        QTimer.singleShot(0, self._next)


# ------------------------------------------------------- selección de motor
def _gh_digest(asset: dict) -> str:
    """GitHub publica 'digest': 'sha256:<hex>' en los assets de las releases."""
    d = asset.get("digest") or ""
    return d.split(":", 1)[1] if d.startswith("sha256:") else ""


def resolve_variant(choice: str, gpu: dict | None) -> str:
    if choice != "auto":
        return choice
    if gpu is None:
        return "cpu"
    if gpu["driver_major"] >= 570:     # CUDA 12.8 necesita driver >= 570
        return "cuda-12"
    return "vulkan"


def pick_engine_assets(assets: list[dict], variant: str) -> list[dict]:
    """Binario principal (+ librerías CUDA a juego) de una release, o [] si no hay."""
    main_pat = {
        "cuda-12": r"^llama-.+-bin-ubuntu-cuda-(12[\d.]*)-x64\.tar\.gz$",
        "cuda-13": r"^llama-.+-bin-ubuntu-cuda-(13[\d.]*)-x64\.tar\.gz$",
        "vulkan": r"^llama-.+-bin-ubuntu-vulkan-x64\.tar\.gz$",
        "cpu": r"^llama-.+-bin-ubuntu-x64\.tar\.gz$",
    }[variant]
    mains = sorted((a for a in assets if re.match(main_pat, a["name"])),
                   key=lambda a: a["name"])
    if not mains:
        return []
    main = mains[-1]
    out = [main]
    if variant.startswith("cuda"):
        ver = re.match(main_pat, main["name"]).group(1)
        cudart = [a for a in assets
                  if a["name"].startswith("cudart-") and f"-cuda-{ver}-x64" in a["name"]]
        if cudart:
            out.append(sorted(cudart, key=lambda a: a["name"])[-1])
    return out


def pick_engine_release(releases: list[dict], variant: str):
    """Primera release (de la más nueva a la más antigua) con binarios de la variante."""
    for rel in releases:
        if rel.get("draft"):
            continue
        assets = pick_engine_assets(rel.get("assets", []), variant)
        if assets:
            return rel.get("tag_name", "?"), assets
    return None, []


# ------------------------------------------------------------------ diálogo
class DownloadsDialog(QDialog):
    engineChanged = Signal()
    modelsChanged = Signal()

    def __init__(self, cfg: dict, net, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Descargas")
        self.setMinimumWidth(620)
        self.cfg = cfg
        self.net = net
        self.gpu = gpu_info()
        self.dl = Downloader(net, self)
        self.dl.progress.connect(self._on_progress)
        self.dl.finished.connect(self._on_dl_finished)
        self.dl.status.connect(self._say)
        self.extractor = None
        self.copier = None
        self.hasher = None        # SHA-256 informativo tras descargar desde URL
        self.on_dl_ok = None
        self.remote = {}          # clave de listado -> [(path, size, sha256)] o None si falló
        self.remote_err = {}      # clave de listado -> error ("HTTP 404"…)
        self.fetching = set()
        self._build_ui()
        self._refresh_engine()
        self._rebuild_models()
        self._fetch_remote_all()

    # ---------------------------------------------------------------- UI
    def _build_ui(self):
        lay = QVBoxLayout(self)

        if self.gpu:
            g = self.gpu
            gpu_txt = (f"GPU: {g['name']} · {g['vram_mb'] / 1024:.1f} GB · "
                       f"driver {g['driver']}")
        else:
            gpu_txt = "No se detecta GPU NVIDIA (nvidia-smi no responde)"
        lay.addWidget(QLabel(gpu_txt))

        # motor
        eng = QGroupBox("Motor (llama.cpp)")
        el = QVBoxLayout(eng)
        self.engine_label = QLabel()
        self.engine_label.setWordWrap(True)
        el.addWidget(self.engine_label)
        row = QHBoxLayout()
        row.addWidget(QLabel("Variante:"))
        self.variant_combo = QComboBox()
        for k, v in VARIANTS.items():
            if k == "auto":
                v += f" ({VARIANTS[resolve_variant('auto', self.gpu)]})"
            self.variant_combo.addItem(v, k)
        row.addWidget(self.variant_combo)
        row.addStretch()
        self.prev_btn = QPushButton("Usar anterior")
        self.prev_btn.setToolTip("Volver a la versión de llama.cpp instalada antes")
        self.prev_btn.clicked.connect(self.use_previous_engine)
        row.addWidget(self.prev_btn)
        self.engine_btn = QPushButton()
        self.engine_btn.clicked.connect(self.install_engine)
        row.addWidget(self.engine_btn)
        el.addLayout(row)
        lay.addWidget(eng)

        # modelos
        mod = QGroupBox("Modelos")
        ml = QVBoxLayout(mod)
        self.models_grid_host = QWidget()
        self.models_grid = QGridLayout(self.models_grid_host)
        self.models_grid.setContentsMargins(0, 0, 0, 0)
        self.models_grid.setColumnStretch(0, 1)
        ml.addWidget(self.models_grid_host)
        custom = QHBoxLayout()
        self.src_combo = QComboBox()
        for k, v in src.SOURCE_NAMES.items():
            self.src_combo.addItem(v, k)
        self.repo_edit = QLineEdit(placeholderText="usuario/repo-GGUF o su URL "
                                                   "(luego eliges la cuantización)")
        self.repo_edit.returnPressed.connect(self._add_custom)
        self.add_btn = QPushButton("Añadir…")
        self.add_btn.clicked.connect(self._add_custom)
        custom.addWidget(QLabel("Otro:"))
        custom.addWidget(self.src_combo)
        custom.addWidget(self.repo_edit, 1)
        custom.addWidget(self.add_btn)
        ml.addLayout(custom)
        other = QHBoxLayout()
        other.addWidget(QLabel("<small>Sin repositorio:</small>"))
        self.url_btn = QPushButton("Desde URL…")
        self.url_btn.setToolTip("Descargar un .gguf desde un enlace directo, p. ej. la web "
                                "del creador del modelo")
        self.url_btn.clicked.connect(self.download_from_url)
        self.import_btn = QPushButton("Importar archivo…")
        self.import_btn.setToolTip("Copiar a la carpeta de modelos un .gguf que ya tienes "
                                   "(USB, otro equipo…)")
        self.import_btn.clicked.connect(self.import_files)
        other.addWidget(self.url_btn)
        other.addWidget(self.import_btn)
        other.addStretch()
        legend = QLabel("<small>Procedencia: "
                        f"<span style='color:{src.TRUST_COLOR['oficial']}'>oficial</span> = "
                        "lo publica quien creó el modelo · "
                        f"<span style='color:{src.TRUST_COLOR['llama.cpp']}'>llama.cpp</span>"
                        " = equipo de llama.cpp · "
                        f"<span style='color:{src.TRUST_COLOR['comunidad']}'>comunidad</span>"
                        " = terceros</small>")
        legend.setWordWrap(True)
        ml.addLayout(other)
        ml.addWidget(legend)
        lay.addWidget(mod)

        vox = QGroupBox("Voz (transcripción y síntesis, en CPU)")
        vl = QVBoxLayout(vox)
        self.voice_grid_host = QWidget()
        self.voice_grid = QGridLayout(self.voice_grid_host)
        self.voice_grid.setContentsMargins(0, 0, 0, 0)
        self.voice_grid.setColumnStretch(0, 1)
        vl.addWidget(self.voice_grid_host)
        lay.addWidget(vox)

        # progreso
        prow = QHBoxLayout()
        self.bar = QProgressBar(textVisible=True)
        self.bar.setValue(0)
        self.bar.setFormat("")
        prow.addWidget(self.bar, 1)
        self.cancel_btn = QPushButton("Cancelar")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel)
        prow.addWidget(self.cancel_btn)
        lay.addLayout(prow)
        self.status = QLabel(" ")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        close = QPushButton("Cerrar")
        close.clicked.connect(self.close)
        brow = QHBoxLayout()
        brow.addStretch()
        brow.addWidget(close)
        lay.addLayout(brow)

    def _set_busy(self, busy: bool):
        self.engine_btn.setEnabled(not busy)
        self.prev_btn.setEnabled(not busy)
        self.variant_combo.setEnabled(not busy)
        self.models_grid_host.setEnabled(not busy)
        self.voice_grid_host.setEnabled(not busy)
        self.url_btn.setEnabled(not busy)
        self.add_btn.setEnabled(not busy)
        self.import_btn.setEnabled(not busy)
        self.cancel_btn.setEnabled(busy)
        if not busy:
            self.bar.setValue(0)
            self.bar.setFormat("")

    def _say(self, text: str, error=False):
        self.status.setStyleSheet("color: #d73a49;" if error else "")
        self.status.setText(text)

    # -------------------------------------------------------------- motor
    def _refresh_engine(self):
        eng = self.cfg.get("engine", {})
        manual = expand(self.cfg.get("llama_server", ""))
        if eng.get("path") and Path(eng["path"]).is_file():
            txt = f"Instalado: <b>{eng['tag']}</b> · {VARIANTS.get(eng['variant'], eng['variant'])}"
            self.engine_btn.setText("Actualizar")
        else:
            txt = "No instalado."
            self.engine_btn.setText("Instalar")
        if manual:
            txt += f"<br><i>Ahora se usa un llama-server manual: {manual}</i>"
        prev = self.cfg.get("engine_prev", {})
        has_prev = bool(prev.get("path") and Path(prev["path"]).is_file())
        if has_prev:
            txt += f"<br><small>Anterior disponible: {prev.get('tag', '?')}</small>"
        self.prev_btn.setVisible(has_prev)
        self.engine_label.setText(txt)

    def install_engine(self):
        variant = resolve_variant(self.variant_combo.currentData(), self.gpu)
        self._set_busy(True)
        self._say("Consultando la última versión de llama.cpp…")
        get_json(self.net, f"{GITHUB_API}/repos/{LLAMA_REPO}/releases?per_page=30",
                 lambda d, e: self._engine_release(d, e, variant))

    def _engine_release(self, data, err, variant):
        if err:
            self._set_busy(False)
            return self._say(f"No se pudo consultar GitHub: {err}", error=True)
        tag, assets = pick_engine_release(data if isinstance(data, list) else [data], variant)
        if not assets:
            self._set_busy(False)
            return self._say(f"Ninguna release reciente de llama.cpp trae binarios "
                             f"{VARIANTS[variant]} para Linux. Prueba otra variante.",
                             error=True)
        items = [(a["browser_download_url"], DL_DIR / a["name"], a["size"], _gh_digest(a))
                 for a in assets]
        need = sum(a["size"] for a in assets) * 3     # archivo + extraído, con margen
        if free_space(DL_DIR) < need:
            self._set_busy(False)
            return self._say(f"No hay espacio suficiente (necesito ~{human_size(need)}).",
                             error=True)
        self._say(f"Descargando llama.cpp {tag} ({VARIANTS[variant]})…")
        self.on_dl_ok = lambda: self._extract_engine(tag, variant, [i[1] for i in items])
        self.dl.start(items)

    def _extract_engine(self, tag, variant, archives):
        target = ENGINE_DIR / f"{tag}-{variant}"
        n = 2
        while target.exists():                    # reinstalar la misma versión: no pisar la que funciona
            target = ENGINE_DIR / f"{tag}-{variant}-{n}"
            n += 1
        tmp = target.with_name(target.name + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        self._say("Extrayendo…")
        self.bar.setRange(0, 0)
        self.extractor = ExtractWorker(archives, tmp)

        def done():
            err = self.extractor.result
            self.extractor = None
            self.bar.setRange(0, 100)
            if err:
                self._set_busy(False)
                shutil.rmtree(tmp, ignore_errors=True)
                return self._say(f"Error extrayendo {err}", error=True)
            self._finish_engine(tag, variant, tmp, target, archives)

        self.extractor.finished.connect(done)
        self.extractor.start()

    def _finish_engine(self, tag, variant, tmp, target, archives):
        tmp.rename(target)
        servers = [p for p in target.rglob("llama-server") if p.is_file()]
        if not servers:
            self._set_busy(False)
            shutil.rmtree(target, ignore_errors=True)
            return self._say("El paquete descargado no contiene llama-server.", error=True)
        server = servers[0]
        server.chmod(server.stat().st_mode | 0o111)
        lib_dirs = sorted({str(p.parent) for p in target.rglob("*.so*")})
        dirs = [str(server.parent)] + [d for d in lib_dirs if d != str(server.parent)]

        # comprobar que arranca (librerías, glibc…)
        self._say("Comprobando el binario…")
        p = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("LD_LIBRARY_PATH", ":".join(dirs + [env.value("LD_LIBRARY_PATH", "")]).rstrip(":"))
        p.setProcessEnvironment(env)
        p.setProcessChannelMode(QProcess.MergedChannels)

        def done(code, _st):
            out = bytes(p.readAll()).decode("utf-8", "replace").strip()
            p.deleteLater()
            self._set_busy(False)
            if code != 0:
                shutil.rmtree(target, ignore_errors=True)   # la instalada sigue intacta
                return self._say("llama-server no arranca en este sistema "
                                 "(se mantiene el motor anterior):\n"
                                 f"{out[-400:]}", error=True)
            prev = self.cfg.get("engine", {})
            if prev.get("path") and Path(prev["path"]).is_file():
                self.cfg["engine_prev"] = prev
            self.cfg["engine"] = {"tag": tag, "variant": variant,
                                  "path": str(server), "lib_dirs": dirs}
            save_config(self.cfg)
            for a in archives:
                a.unlink(missing_ok=True)
            self._prune_engines()
            self._refresh_engine()
            version = out.splitlines()[0] if out else tag
            self._say(f"Motor instalado ✓  {version}")
            self.engineChanged.emit()

        p.finished.connect(done)
        p.errorOccurred.connect(lambda e: e == QProcess.FailedToStart and done(127, None))
        p.start(str(server), ["--version"])

    @staticmethod
    def _engine_root(eng: dict) -> Path | None:
        """Carpeta de primer nivel dentro de ENGINE_DIR que contiene ese motor."""
        try:
            return ENGINE_DIR / Path(eng["path"]).relative_to(ENGINE_DIR).parts[0]
        except (KeyError, ValueError, IndexError):
            return None

    def _prune_engines(self):
        """Conserva el motor activo y el anterior; borra el resto."""
        keep = {self._engine_root(self.cfg.get(k, {})) for k in ("engine", "engine_prev")}
        for d in ENGINE_DIR.iterdir():
            if d.is_dir() and d not in keep:
                shutil.rmtree(d, ignore_errors=True)

    def use_previous_engine(self):
        prev = self.cfg.get("engine_prev", {})
        if not (prev.get("path") and Path(prev["path"]).is_file()):
            return
        r = QMessageBox.question(self, "Motor anterior",
                                 f"¿Volver a llama.cpp {prev.get('tag', '?')}?\n\n"
                                 "Si el servidor está en marcha, páralo y vuelve a arrancarlo.")
        if r != QMessageBox.Yes:
            return
        self.cfg["engine"], self.cfg["engine_prev"] = prev, self.cfg.get("engine", {})
        save_config(self.cfg)
        self._refresh_engine()
        self._say(f"Motor activo: {prev.get('tag', '?')}")
        self.engineChanged.emit()

    # ------------------------------------------------------------- modelos
    @staticmethod
    def _norm(e: dict) -> dict:
        """Entrada con 'id' y 'sources' aunque venga en el formato antiguo (repo/subpath)."""
        e = dict(e)
        if "sources" not in e:
            e["sources"] = [("hf", e["repo"])]
        e["sources"] = [tuple(s) for s in e["sources"]]
        e.setdefault("id", f"{e['sources'][0][1]}::{e.get('subpath', '')}::{e['pattern']}")
        return e

    def _entries(self):
        out = [self._norm(e) for e in CATALOG]
        # cuantización elegida a mano para una fila del catálogo («Elegir…»)
        for e in out:
            q = self.cfg.get("catalog_quant", {}).get(e["id"])
            if q:
                e.update(quant=q, pattern=src.quant_pattern(q), chosen_quant=True)
        for c in self.cfg.get("custom_models", []):
            s = c.get("source", "hf")
            out.append(self._norm({
                "id": f"custom:{s}:{c['repo']}:{c['pattern']}",
                "name": c["repo"].split("/")[-1], "quant": c["pattern"],
                "sources": [(s, c["repo"])],
                "pattern": src.quant_pattern(c["pattern"]),
                "min_vram": 0, "note": "Añadido por ti", "custom": True,
                "custom_ref": c}))
        return out

    def _voice_entries(self):
        return [self._norm(e) for e in VOICE_CATALOG]

    def _recommended_id(self):
        if not self.gpu:
            return None
        fits = [e for e in CATALOG if e.get("rec") and 0 < e["min_vram"] <= self.gpu["vram_mb"]]
        return max(fits, key=lambda e: e["min_vram"])["id"] if fits else None

    def _chosen(self, e) -> tuple[str, str]:
        """(fuente, repo) elegidos para esta entrada."""
        want = self.cfg.get("model_source", {}).get(e["id"])
        for s in e["sources"]:
            if s[0] == want:
                return s
        return e["sources"][0]

    @staticmethod
    def _rkey(source: str, repo: str, sub: str = "") -> str:
        return f"{source}:{repo}::{sub}"

    def _local_dir(self, e) -> Path:
        return Path(expand(self.cfg["models_dir"])) / (e.get("local")
                                                       or e["sources"][0][1].split("/")[-1])

    def _matching(self, e, files):
        rx = re.compile(e["pattern"], re.IGNORECASE)
        return [f for f in files if rx.search(f[0]) and "mmproj" not in f[0].lower()]

    def _mmproj_info(self, e):
        """(archivo remoto preferido o None, ruta local si ya está descargado o None)."""
        local = self._local_dir(e)
        have = sorted((p for p in local.glob("*.gguf") if is_mmproj(p.name)),
                      key=lambda p: mmproj_rank(p.name)) if local.is_dir() else []
        remote = self.remote.get(self._rkey(*self._chosen(e), e.get("subpath", ""))) or []
        cands = sorted((f for f in remote if is_mmproj(f[0])),
                       key=lambda f: (mmproj_rank(f[0]), f[0]))
        return (cands[0] if cands else None), (have[0] if have else None)

    def _model_state(self, e):
        """(estado, archivos_remotos, tamaño_total)."""
        local = self._local_dir(e)
        key = self._rkey(*self._chosen(e), e.get("subpath", ""))
        remote = self.remote.get(key)
        if remote:
            files = self._matching(e, remote)
            total = sum(f[1] for f in files)
            if not files:
                return "missing", [], 0
            have = [local / Path(f[0]).name for f in files]
            if all(h.exists() and h.stat().st_size == f[1] for h, f in zip(have, files)):
                return "done", files, total
            parts = [h.with_name(h.name + ".part") for h in have]
            if any(p.exists() for p in parts) or any(h.exists() for h in have):
                return "partial", files, total
            return "absent", files, total
        # sin datos remotos: mirar solo en disco
        if local.is_dir():
            rx = re.compile(e["pattern"], re.IGNORECASE)
            if any(rx.search(p.name) for p in local.glob("*") if not p.name.endswith(".part")):
                return "done", [], 0
        if key in self.remote:          # la consulta terminó sin datos
            if remote == [] or self.remote_err.get(key) == "HTTP 404":
                return "notfound", [], 0
            return "unknown", [], 0
        return "loading", [], 0

    def _rebuild_models(self):
        self._fill_grid(self.models_grid, self._entries(), self._recommended_id())
        self._fill_grid(self.voice_grid, self._voice_entries(), None)

    def _source_label(self, e, s) -> str:
        name = src.SOURCE_NAMES.get(s[0], s[0])
        return f"{name} · {src.owner(s[1])}"

    def _fill_grid(self, grid, entries, rec):
        while grid.count():
            w = grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        for row, e in enumerate(entries):
            state, files, total = self._model_state(e)
            chosen = self._chosen(e)
            level = src.trust(chosen[1], e.get("creator", ""))
            star = "★ " if e["id"] == rec else ""
            badge = (f"<span style='color:{src.TRUST_COLOR[level]}'>"
                     f"{src.TRUST_LABEL[level]}</span>")
            name = QLabel(f"{star}<b>{e['name']}</b> · {e['quant']}<br>"
                          f"<small>{badge} · {e['note']}"
                          f"{' · recomendado para tu GPU' if star else ''}</small>")
            name.setToolTip(src.page_url(*chosen))
            if len(e["sources"]) > 1:
                where = QComboBox()
                for s in e["sources"]:
                    where.addItem(self._source_label(e, s), s[0])
                where.setCurrentIndex(where.findData(chosen[0]))
                where.setToolTip("Fuente de descarga (los mismos archivos en dos sitios; "
                                 "si sus SHA-256 no coinciden se avisa)")
                where.currentIndexChanged.connect(
                    lambda _i, e=e, w=where: self._set_source(e, w.currentData()))
            else:
                where = QLabel(f"<small>{self._source_label(e, chosen)}</small>")
            size = QLabel(human_size(total) if total else "")
            size.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            label_txt = {"done": "Descargado ✓", "partial": "Incompleto", "absent": "",
                         "missing": "Sin archivos", "unknown": "Sin conexión",
                         "notfound": "No está en esta fuente",
                         "loading": "Consultando…"}[state]
            mm_remote, mm_local = self._mmproj_info(e)
            if state == "done" and mm_local:
                label_txt += " · 👁 visión"
            st = QLabel(label_txt)
            if mm_local:
                st.setToolTip(f"Proyector de visión: {mm_local.name}")
            btns = QWidget()
            bl = QHBoxLayout(btns)
            bl.setContentsMargins(0, 0, 0, 0)
            if state in ("absent", "partial"):
                b = QPushButton("Reanudar" if state == "partial" else "Descargar")
                b.clicked.connect(lambda _=False, e=e, f=files: self.download_model(e, f))
                bl.addWidget(b)
            if state == "done" and mm_remote and not mm_local:
                b = QPushButton("＋ Visión")
                b.setToolTip(f"Descargar el proyector de visión ({Path(mm_remote[0]).name}, "
                             f"{human_size(mm_remote[1])}) para que el asistente pueda ver "
                             "imágenes")
                b.clicked.connect(lambda _=False, e=e, f=mm_remote: self.download_mmproj(e, f))
                bl.addWidget(b)
            if state in ("done", "partial"):
                b = QPushButton("Borrar")
                b.clicked.connect(lambda _=False, e=e: self.delete_model(e))
                bl.addWidget(b)
            web = QPushButton("↗")
            web.setToolTip(f"Abrir la página del repositorio\n{src.page_url(*chosen)}")
            web.setMaximumWidth(28)
            web.clicked.connect(lambda _=False, c=chosen:
                                QDesktopServices.openUrl(QUrl(src.page_url(*c))))
            bl.addWidget(web)
            if state == "missing" or (e.get("chosen_quant") and state == "absent"):
                b = QPushButton("Elegir…")
                b.setToolTip("Este repo no tiene esa cuantización: elige otra de la lista")
                b.clicked.connect(lambda _=False, e=e: self._rechoose_quant(e))
                bl.addWidget(b)
            if e.get("custom"):
                b = QPushButton("✕")
                b.setToolTip("Quitar de la lista")
                b.setMaximumWidth(28)
                b.clicked.connect(lambda _=False, e=e: self._remove_custom(e))
                bl.addWidget(b)
            for col, w in enumerate((name, where, size, st, btns)):
                grid.addWidget(w, row, col)

    def _set_source(self, e, source):
        if not source:
            return
        self.cfg.setdefault("model_source", {})[e["id"]] = source
        save_config(self.cfg)
        QTimer.singleShot(0, self._rebuild_models)     # no destruir el combo en su señal

    def _fetch_remote_all(self):
        """Consulta todas las fuentes (también las no elegidas, para comparar hashes)."""
        for e in self._entries() + self._voice_entries():
            for s, repo in e["sources"]:
                self._fetch_remote(s, repo, e.get("subpath", ""))

    def _fetch_remote(self, source, repo, sub=""):
        key = self._rkey(source, repo, sub)
        if key in self.remote or key in self.fetching:
            return
        self.fetching.add(key)

        def cb(data, err):
            self.fetching.discard(key)
            files = None if err else src.parse_files(source, data, sub)
            self.remote[key] = files
            if err or files is None:
                # ModelScope contesta 200 con un error en el JSON si el repo no existe
                self.remote_err[key] = err or "HTTP 404"
            self._rebuild_models()
        get_json(self.net, src.files_api_url(source, repo, sub), cb)

    def _mirror_conflicts(self, e, files) -> list[str]:
        chosen = self._chosen(e)
        out = []
        for s in e["sources"]:
            if s == chosen:
                continue
            other = self.remote.get(self._rkey(*s, e.get("subpath", "")))
            if other:
                out += [f"{n} ({src.SOURCE_NAMES.get(s[0], s[0])})"
                        for n in src.hash_conflicts(files, self._matching(e, other))]
        return out

    def download_model(self, entry, files):
        source, repo = self._chosen(entry)
        conflicts = self._mirror_conflicts(entry, files)
        if conflicts:
            r = QMessageBox.warning(
                self, "Los hashes no coinciden",
                "El mismo archivo tiene un SHA-256 distinto en la otra fuente:\n\n  "
                + "\n  ".join(conflicts) +
                "\n\nPuede ser una actualización que aún no se ha copiado, o que uno de los "
                "dos esté modificado. Compruébalo en la página del repositorio antes de "
                "seguir.\n\n¿Descargar igualmente desde "
                f"{src.SOURCE_NAMES.get(source, source)}?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if r != QMessageBox.Yes:
                return
        local = self._local_dir(entry)
        mm_remote, mm_local = self._mmproj_info(entry)
        if mm_remote and not mm_local:
            r = QMessageBox.question(
                self, "Visión",
                f"{entry['name']} puede ver imágenes si se descarga también su proyector de "
                f"visión ({Path(mm_remote[0]).name}, {human_size(mm_remote[1])}).\n\n"
                "¿Descargarlo también? (Se puede añadir después con «＋ Visión».)",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.Yes)
            if r == QMessageBox.Cancel:
                return
            if r == QMessageBox.Yes:
                files = list(files) + [mm_remote]
        items = [(src.file_url(source, repo, p), local / Path(p).name, s, h)
                 for p, s, h in files]
        pending = sum(s - (d.with_name(d.name + ".part").stat().st_size
                           if d.with_name(d.name + ".part").exists() else 0)
                      for _, d, s, _h in items if not d.exists())
        if free_space(local) < pending + 512 * 1024 ** 2:
            return self._say(f"No hay espacio suficiente: faltan {human_size(pending)}.",
                             error=True)
        self._set_busy(True)
        self._say(f"Descargando {entry['name']} {entry['quant']} desde "
                  f"{src.SOURCE_NAMES.get(source, source)} ({src.owner(repo)})…")

        def ok():
            nosha = [Path(p).name for p, _s, h in files if not h and p.endswith(".gguf")]
            extra = (" · Sin SHA-256 publicado para: " + ", ".join(nosha)) if nosha else ""
            self._say(f"{entry['name']} descargado ✓{extra}")
            self._set_busy(False)
            self._rebuild_models()
            self.modelsChanged.emit()

        self.on_dl_ok = ok
        self.dl.start(items)

    def download_mmproj(self, entry, f):
        source, repo = self._chosen(entry)
        local = self._local_dir(entry)
        dest = local / Path(f[0]).name
        if free_space(local) < f[1] + 256 * 1024 ** 2:
            return self._say(f"No hay espacio suficiente: faltan {human_size(f[1])}.", error=True)
        self._set_busy(True)
        self._say(f"Descargando el proyector de visión de {entry['name']}…")

        def ok():
            self._say(f"Visión de {entry['name']} descargada ✓ · Arranca el servidor con "
                      "«Visión» marcada.")
            self._set_busy(False)
            self._rebuild_models()
            self.modelsChanged.emit()

        self.on_dl_ok = ok
        self.dl.start([(src.file_url(source, repo, f[0]), dest, f[1], f[2])])

    def delete_model(self, entry):
        local = self._local_dir(entry)
        r = QMessageBox.question(self, "Borrar modelo",
                                 f"¿Borrar {entry['name']} {entry['quant']} de\n{local}?")
        if r != QMessageBox.Yes:
            return
        rx = re.compile(entry["pattern"], re.IGNORECASE)
        for p in list(local.glob("*")):
            if rx.search(p.name.removesuffix(".sha256").removesuffix(".part")):
                p.unlink(missing_ok=True)
        # sin modelo en la carpeta, su proyector de visión ya no sirve
        if local.is_dir() and not any(p.suffix == ".gguf" and not is_mmproj(p.name)
                                      for p in local.iterdir()):
            for p in list(local.iterdir()):
                if is_mmproj(p.name.removesuffix(".sha256").removesuffix(".part")):
                    p.unlink(missing_ok=True)
        if local.is_dir() and not any(local.iterdir()):
            local.rmdir()
        self._rebuild_models()
        self.modelsChanged.emit()

    def _add_custom(self):
        parsed = src.parse_repo(self.repo_edit.text())
        if not parsed:
            return self._say("El repo debe tener la forma usuario/nombre "
                             "(o pega su URL de Hugging Face o ModelScope).", error=True)
        source, repo = parsed
        source = source or self.src_combo.currentData()
        self._say(f"Consultando {repo} en {src.SOURCE_NAMES[source]}…")
        self.add_btn.setEnabled(False)

        def got(files, err):
            self.add_btn.setEnabled(True)
            if files is None:
                return self._say(f"No se pudo consultar {repo}: "
                                 + ("no existe en esta fuente" if err == "HTTP 404" else err),
                                 error=True)
            quants = src.list_quants(files)
            if not quants:
                return self._say(f"{repo} no tiene archivos .gguf.", error=True)
            lst = self.cfg.setdefault("custom_models", [])
            have = {c["pattern"] for c in lst
                    if c["repo"] == repo and c.get("source", "hf") == source}
            quant = self._ask_quant(repo, quants, exclude=have)
            if not quant:
                return self._say("")
            lst.append({"repo": repo, "pattern": quant, "source": source})
            save_config(self.cfg)
            self.repo_edit.clear()
            level = src.trust(repo)
            self._say(f"Añadido {repo} · {quant} ({src.SOURCE_NAMES[source]}) · "
                      f"procedencia: {level}"
                      + ("" if level != "comunidad" else
                         ". No lo publica el creador del modelo: revisa quién lo sube."))
            self._rebuild_models()
        self._list_repo(source, repo, got)

    def _list_repo(self, source, repo, callback):
        """Listado de un repo (de la caché si ya se consultó). callback(files|None, err)."""
        key = self._rkey(source, repo)
        if self.remote.get(key):
            return callback(self.remote[key], None)

        def cb(data, err):
            files = None if err else src.parse_files(source, data)
            if files is None:
                err = err or "HTTP 404"
                self.remote_err[key] = err
            self.remote[key] = files
            callback(files, err)
        get_json(self.net, src.files_api_url(source, repo), cb)

    def _rechoose_quant(self, entry):
        source, repo = (entry["sources"][0] if entry.get("custom")
                        else self._chosen(entry))

        def got(files, err):
            if files is None:
                return self._say(f"No se pudo consultar {repo}: {err}", error=True)
            quants = src.list_quants(files)
            if not quants:
                return self._say(f"{repo} no tiene archivos .gguf.", error=True)
            if not entry.get("custom"):
                quant = self._ask_quant(repo, quants)
                if quant:
                    self.cfg.setdefault("catalog_quant", {})[entry["id"]] = quant
                    save_config(self.cfg)
                    self._rebuild_models()
                return
            ref = entry["custom_ref"]
            others = {c["pattern"] for c in self.cfg.get("custom_models", [])
                      if c is not ref and c["repo"] == repo and c.get("source", "hf") == source}
            quant = self._ask_quant(repo, quants, exclude=others)
            if quant:
                ref["pattern"] = quant
                save_config(self.cfg)
                self._rebuild_models()
        self._list_repo(source, repo, got)

    def _ask_quant(self, repo: str, quants, exclude=()) -> str | None:
        """Lista de cuantizaciones del repo para elegir una. None si se cancela."""
        dlg = QDialog(self)
        dlg.setWindowTitle("Elegir cuantización")
        lay = QVBoxLayout(dlg)
        vram = self.gpu["vram_mb"] * 1024 ** 2 if self.gpu else 0
        info = QLabel(f"<b>{repo}</b><br><small>Cada opción es el mismo modelo con otra "
                      "compresión: más bits = más calidad y más tamaño. "
                      "<b>Q4_K_M</b> suele ser el mejor equilibrio."
                      + (f" Tu GPU tiene {vram / 1024 ** 3:.0f} GB: lo que no quepa irá más "
                         "lento (parte en CPU)." if vram else "") + "</small>")
        info.setWordWrap(True)
        lay.addWidget(info)
        lw = QListWidget()
        for q, size, n in quants:
            fits = vram and size < vram * 0.85
            txt = f"{q}    {human_size(size)}"
            if n > 1:
                txt += f"  ·  {n} archivos"
            if q in exclude:
                txt += "  ·  ya añadido"
            elif vram:
                txt += "  ·  cabe en tu GPU" if fits else "  ·  no cabe entero en la GPU"
            it = QListWidgetItem(txt)
            it.setData(Qt.UserRole, q)
            if q in exclude:
                it.setFlags(it.flags() & ~Qt.ItemIsEnabled)
            lw.addItem(it)
        lw.setMinimumWidth(420)
        row = preselect(quants, vram, exclude)
        if row is not None:
            lw.setCurrentRow(row)
        lay.addWidget(lw)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Añadir")
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lw.itemDoubleClicked.connect(lambda _it: dlg.accept())
        lay.addWidget(bb)
        if dlg.exec() != QDialog.Accepted or not lw.currentItem():
            return None
        q = lw.currentItem().data(Qt.UserRole)
        return None if q in exclude else q

    def _remove_custom(self, entry):
        ref = entry["custom_ref"]
        self.cfg["custom_models"] = [c for c in self.cfg.get("custom_models", []) if c != ref]
        save_config(self.cfg)
        self._rebuild_models()

    # --------------------------------------------------------- URL directa
    def download_from_url(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Descargar desde URL")
        form = QFormLayout(dlg)
        info = QLabel("Enlace directo a un archivo <b>.gguf</b>, por ejemplo desde la web "
                      "del creador del modelo. Si publica el SHA-256, pégalo para "
                      "comprobar el archivo; si no, se calcula al terminar para que lo "
                      "puedas comparar.")
        info.setWordWrap(True)
        url_edit = QLineEdit(placeholderText="https://…/modelo-Q4_K_M.gguf")
        url_edit.setMinimumWidth(420)
        sha_edit = QLineEdit(placeholderText="opcional")
        form.addRow(info)
        form.addRow("URL:", url_edit)
        form.addRow("SHA-256:", sha_edit)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Descargar")
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec() != QDialog.Accepted:
            return
        self.start_url_download(url_edit.text().strip(), sha_edit.text())

    def start_url_download(self, url: str, sha_text: str = ""):
        """Valida y lanza la descarga de un .gguf desde un enlace directo."""
        if not re.match(r"^https?://", url, re.I):
            return self._say("La URL debe empezar por https://", error=True)
        name = src.url_filename(url)
        if not name:
            return self._say("La URL no apunta a un archivo .gguf.", error=True)
        try:
            sha = src.valid_sha256(sha_text)
        except ValueError as e:
            return self._say(str(e), error=True)
        if url.lower().startswith("http://") and QMessageBox.question(
                self, "Conexión sin cifrar",
                "La URL usa http:// (sin cifrar): el archivo podría alterarse por el "
                "camino. ¿Continuar?") != QMessageBox.Yes:
            return
        stem = SPLIT_RE.sub("", name).removesuffix(".gguf")
        dest = Path(expand(self.cfg["models_dir"])) / stem / name
        if dest.exists():
            return self._say(f"Ya tienes {name} en la carpeta de modelos.", error=True)
        self._set_busy(True)
        self._say(f"Consultando {name}…")

        def got_size(size, _err):
            part = dest.with_name(dest.name + ".part")
            pending = size - (part.stat().st_size if part.exists() else 0)
            if size and free_space(dest.parent) < pending + 512 * 1024 ** 2:
                self._set_busy(False)
                return self._say(f"No hay espacio suficiente: faltan {human_size(pending)}.",
                                 error=True)
            self._say(f"Descargando {name}…")
            self.on_dl_ok = lambda: self._url_done(dest, sha)
            self.dl.start([(url, dest, size, sha)])
        head_size(self.net, url, got_size)

    def _url_done(self, dest: Path, sha: str):
        self._set_busy(False)
        self.modelsChanged.emit()
        if sha:
            return self._say(f"{dest.name} descargado ✓ · SHA-256 comprobado")
        self._say(f"{dest.name} descargado ✓ · calculando su SHA-256…")
        self.hasher = HashWorker(dest)

        def done():
            digest, self.hasher = self.hasher.result, None
            if digest:
                self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
                self._say(f"{dest.name} descargado ✓\nSHA-256: {digest}\n"
                          "Compáralo con el que publique el creador del modelo.")
        self.hasher.finished.connect(done)
        self.hasher.start()

    # ----------------------------------------------------- archivo local
    def import_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Importar modelos GGUF",
                                                str(Path.home()), "Modelos GGUF (*.gguf)")
        if paths:
            self.start_import([Path(p) for p in paths])

    def start_import(self, paths: list[Path]):
        """Copia .gguf a <modelos>/importados/ comprobando cabecera y partes."""
        root = Path(expand(self.cfg["models_dir"]))
        bad = [p.name for p in paths if not is_gguf(p)]
        if bad:
            return self._say("No son modelos GGUF: " + ", ".join(bad), error=True)
        inside = [p.name for p in paths if root.resolve() in p.resolve().parents]
        if inside:
            return self._say("Ya están en la carpeta de modelos: " + ", ".join(inside), error=True)
        # modelos partidos: tienen que venir todas las partes
        for p in paths:
            m = re.search(r"-\d{5}-of-(\d{5})\.gguf$", p.name)
            if m:
                base = p.name[:m.start()]
                got = [q for q in paths if q.name.startswith(base + "-")
                       and re.search(r"-\d{5}-of-\d{5}\.gguf$", q.name)]
                if len(got) != int(m.group(1)):
                    return self._say(f"{base}: es un modelo partido en {int(m.group(1))} "
                                     f"archivos y has elegido {len(got)}. Selecciónalos todos.",
                                     error=True)
        dest_dir = root / "importados"
        pairs = [(p, dest_dir / p.name) for p in paths]
        clash = [d.name for _s, d in pairs if d.exists()]
        if clash:
            return self._say("Ya existe en importados: " + ", ".join(clash), error=True)
        need = sum(p.stat().st_size for p in paths)
        if free_space(root) < need + 512 * 1024 ** 2:
            return self._say(f"No hay espacio suficiente: necesito {human_size(need)}.",
                             error=True)
        self._set_busy(True)
        self._say(f"Copiando {len(paths)} archivo(s) a {dest_dir}…")
        self.copier = CopyWorker(pairs)
        self.copier.progress.connect(lambda d, t: self._on_progress(d, t, 0.0))

        def done():
            w, self.copier = self.copier, None
            self._set_busy(False)
            if w.error:
                return self._say("Importación cancelada." if w.error == "Cancelado"
                                 else f"Error importando: {w.error}", error=w.error != "Cancelado")
            self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lines = [f"{d.name}: {h}" for d, h in w.result.items()]
            self._say("Importado ✓  SHA-256 (compáralo con el que publique el creador):\n"
                      + "\n".join(lines))
            self.modelsChanged.emit()
        self.copier.finished.connect(done)
        self.copier.start()

    # ------------------------------------------------------------ progreso
    def _on_progress(self, done, total, speed):
        if total:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(done * 1000 / total))
            txt = f"{human_size(done)} / {human_size(total)}"
        else:                                   # tamaño desconocido (algunas URL)
            self.bar.setRange(0, 0)
            txt = human_size(done)
        self.bar.setFormat(txt + (f" · {human_size(speed)}/s" if speed else ""))

    def _on_dl_finished(self, ok, msg):
        self.bar.setRange(0, 100)
        cb, self.on_dl_ok = self.on_dl_ok, None
        if ok and cb:
            cb()
            return
        self._set_busy(False)
        self._rebuild_models()
        if msg == "Cancelado":
            self._say("Cancelado. Lo descargado se conserva para reanudar.")
        else:
            self._say(f"Error de descarga: {msg}", error=True)

    def _cancel(self):
        if self.copier is not None:
            self.copier.cancelled = True
        if self.dl.busy:
            self.dl.cancel()

    def closeEvent(self, event):
        if self.copier is not None:
            if QMessageBox.question(self, "Importación en curso",
                                    "Se están copiando modelos. ¿Cancelar y cerrar?") \
                    != QMessageBox.Yes:
                event.ignore()
                return
            self.copier.cancelled = True
            self.copier.wait()
        if self.hasher is not None:
            self.hasher.cancelled = True
            self.hasher.wait()
        if self.extractor is not None:
            QMessageBox.information(self, "Descargas", "Espera a que termine la instalación del motor.")
            event.ignore()
            return
        if self.dl.busy:
            r = QMessageBox.question(self, "Descarga en curso",
                                     "Hay una descarga en curso. ¿Cancelarla y cerrar?\n"
                                     "Podrás reanudarla después.")
            if r != QMessageBox.Yes:
                event.ignore()
                return
            self.dl.cancel()
            if self.dl.hasher is not None:
                self.dl.hasher.wait()
        event.accept()
