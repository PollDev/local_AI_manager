"""
Descargas de Nemotron Manager: motor llama.cpp (binarios oficiales) y modelos GGUF.

- Motor: última release de ggml-org/llama.cpp en GitHub, variante CUDA 12/13,
  Vulkan o CPU. Se instala en ~/.local/share/nemotron-manager/llama.cpp/.
- Modelos: repos GGUF de Hugging Face, guardados en la carpeta de modelos.
- Descargas reanudables (.part + cabecera Range).
- Integridad: SHA-256 cuando el origen lo publica (lfs.oid en Hugging Face,
  digest en las releases de GitHub). Si el archivo remoto cambia entre sesiones,
  el .part a medias se descarta en vez de mezclar dos versiones.
"""
import json
import os
import re
import shutil
import tarfile
import time
from pathlib import Path

from PySide6.QtCore import (QObject, QProcess, QProcessEnvironment, Qt, QThread, QTimer,
                            QUrl, Signal)
from PySide6.QtNetwork import QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (QComboBox, QDialog, QGridLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QProgressBar, QPushButton, QVBoxLayout, QWidget)

from nm_common import (DL_DIR, ENGINE_DIR, USER_AGENT, UnsafeArchive, expand, gpu_info,
                       human_size, safe_extract, save_config, sha256_file)

GITHUB_API = os.environ.get("NM_GITHUB_API", "https://api.github.com")
HF_BASE = os.environ.get("NM_HF_BASE", "https://huggingface.co")
LLAMA_REPO = "ggml-org/llama.cpp"

CATALOG = [
    {"name": "Nemotron Nano 9B v2", "quant": "Q4_K_M",
     "repo": "bartowski/nvidia_NVIDIA-Nemotron-Nano-9B-v2-GGUF",
     "pattern": r"Q4_K_M\.gguf$", "min_vram": 7000,
     "note": "Para GPUs de 8 GB"},
    {"name": "Nemotron 3 Nano 4B", "quant": "Q4_K_M",
     "repo": "nvidia/NVIDIA-Nemotron-3-Nano-4B-GGUF",
     "pattern": r"Q4_K_M\.gguf$", "min_vram": 4000,
     "note": "Para GPUs de 6 GB"},
    {"name": "Nemotron 3 Nano 30B-A3B", "quant": "Q4_K_M",
     "repo": "bartowski/nvidia_Nemotron-3-Nano-30B-A3B-GGUF",
     "pattern": r"Q4_K_M(-\d{5}-of-\d{5})?\.gguf$", "min_vram": 0,
     "note": "Avanzado: VRAM + RAM con --n-cpu-moe"},
]

# Modelos de voz (se ejecutan en CPU). "local" es relativo a la carpeta de modelos.
VOICE_CATALOG = [
    {"name": "Whisper small", "quant": "transcripción",
     "repo": "Systran/faster-whisper-small", "pattern": r"^[^/.][^/]*\.(bin|json|txt)$",
     "local": "voz/whisper-small", "note": "Rápido en CPU · recomendado para empezar"},
    {"name": "Whisper medium", "quant": "transcripción",
     "repo": "Systran/faster-whisper-medium", "pattern": r"^[^/.][^/]*\.(bin|json|txt)$",
     "local": "voz/whisper-medium", "note": "Más preciso, algo más lento"},
    {"name": "Piper davefx", "quant": "voz es_ES",
     "repo": "rhasspy/piper-voices", "subpath": "es/es_ES",
     "pattern": r"es_ES-davefx-medium\.onnx(\.json)?$",
     "local": "voz/piper", "note": "Voz masculina, español de España"},
    {"name": "Piper sharvard", "quant": "voz es_ES",
     "repo": "rhasspy/piper-voices", "subpath": "es/es_ES",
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
            callback(None, reply.errorString())
        else:
            try:
                callback(json.loads(bytes(reply.readAll())), None)
            except ValueError as e:
                callback(None, f"Respuesta no válida: {e}")
        reply.deleteLater()

    reply.finished.connect(done)


def free_space(path: Path) -> int:
    p = path
    while not p.exists():
        p = p.parent
    return shutil.disk_usage(p).free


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


def _hf_files(data) -> list[tuple[str, int, str]]:
    """[(ruta, tamaño, sha256)] de la respuesta de /api/models/<repo>/tree.
    El SHA-256 solo existe para archivos LFS (los grandes); los pequeños llevan ""."""
    out = []
    for f in data:
        if f.get("type") != "file":
            continue
        lfs = f.get("lfs") or {}
        out.append((f["path"], int(lfs.get("size") or f.get("size") or 0), lfs.get("oid") or ""))
    return out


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
        self.on_dl_ok = None
        self.remote = {}          # clave -> [(path, size, sha256)] o None si falló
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
        self.repo_edit = QLineEdit(placeholderText="usuario/repo-GGUF de Hugging Face")
        self.pat_edit = QLineEdit(placeholderText="Q4_K_M")
        self.pat_edit.setMaximumWidth(110)
        add = QPushButton("Añadir")
        add.clicked.connect(self._add_custom)
        custom.addWidget(QLabel("Otro:"))
        custom.addWidget(self.repo_edit, 1)
        custom.addWidget(self.pat_edit)
        custom.addWidget(add)
        ml.addLayout(custom)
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
    def _entries(self):
        out = []
        for e in CATALOG:
            out.append(dict(e))
        for c in self.cfg.get("custom_models", []):
            out.append({"name": c["repo"].split("/")[-1], "quant": c["pattern"],
                        "repo": c["repo"], "pattern": re.escape(c["pattern"]) + r".*\.gguf$",
                        "min_vram": 0, "note": "Añadido por ti", "custom": True})
        return out

    def _recommended_repo(self):
        if not self.gpu:
            return None
        fits = [e for e in CATALOG if 0 < e["min_vram"] <= self.gpu["vram_mb"]]
        return max(fits, key=lambda e: e["min_vram"])["repo"] if fits else None

    @staticmethod
    def _key(entry) -> str:
        return entry["repo"] + "::" + entry.get("subpath", "")

    def _local_dir(self, entry) -> Path:
        return Path(expand(self.cfg["models_dir"])) / (entry.get("local")
                                                       or entry["repo"].split("/")[-1])

    def _matching(self, entry, files):
        rx = re.compile(entry["pattern"], re.IGNORECASE)
        return [f for f in files if rx.search(f[0]) and "mmproj" not in f[0].lower()]

    def _model_state(self, entry):
        """(estado, archivos_remotos, tamaño_total)."""
        local = self._local_dir(entry)
        remote = self.remote.get(self._key(entry))
        if remote:
            files = self._matching(entry, remote)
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
            rx = re.compile(entry["pattern"], re.IGNORECASE)
            if any(rx.search(p.name) for p in local.glob("*") if not p.name.endswith(".part")):
                return "done", [], 0
        return "unknown" if remote is None and self._key(entry) in self.remote else "loading", [], 0

    def _rebuild_models(self):
        self._fill_grid(self.models_grid, self._entries(), self._recommended_repo())
        self._fill_grid(self.voice_grid, [dict(e) for e in VOICE_CATALOG], None)

    def _fill_grid(self, grid, entries, rec):
        while grid.count():
            w = grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        for row, e in enumerate(entries):
            state, files, total = self._model_state(e)
            star = "★ " if e["repo"] == rec else ""
            name = QLabel(f"{star}<b>{e['name']}</b> · {e['quant']}<br>"
                          f"<small>{e['note']}{' · recomendado para tu GPU' if star else ''}</small>")
            size = QLabel(human_size(total) if total else "")
            size.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            label_txt = {"done": "Descargado ✓", "partial": "Incompleto", "absent": "",
                         "missing": "Sin archivos", "unknown": "Sin conexión",
                         "loading": "Consultando…"}[state]
            st = QLabel(label_txt)
            btns = QWidget()
            bl = QHBoxLayout(btns)
            bl.setContentsMargins(0, 0, 0, 0)
            if state in ("absent", "partial"):
                b = QPushButton("Reanudar" if state == "partial" else "Descargar")
                b.clicked.connect(lambda _=False, e=e, f=files: self.download_model(e, f))
                bl.addWidget(b)
            if state in ("done", "partial"):
                b = QPushButton("Borrar")
                b.clicked.connect(lambda _=False, e=e: self.delete_model(e))
                bl.addWidget(b)
            if e.get("custom"):
                b = QPushButton("✕")
                b.setToolTip("Quitar de la lista")
                b.setMaximumWidth(28)
                b.clicked.connect(lambda _=False, e=e: self._remove_custom(e))
                bl.addWidget(b)
            for col, w in enumerate((name, size, st, btns)):
                grid.addWidget(w, row, col)

    def _fetch_remote_all(self):
        for e in self._entries() + VOICE_CATALOG:
            if self._key(e) not in self.remote and self._key(e) not in self.fetching:
                self.fetching.add(self._key(e))
                self._fetch_remote(e)

    def _fetch_remote(self, entry):
        key, repo, sub = self._key(entry), entry["repo"], entry.get("subpath", "")

        def cb(data, err):
            self.fetching.discard(key)
            if err or not isinstance(data, list):
                self.remote[key] = None
            else:
                self.remote[key] = _hf_files(data)
            self._rebuild_models()
        path = f"/{sub}" if sub else ""
        get_json(self.net, f"{HF_BASE}/api/models/{repo}/tree/main{path}?recursive=true", cb)

    def download_model(self, entry, files):
        local = self._local_dir(entry)
        items = [(f"{HF_BASE}/{entry['repo']}/resolve/main/{p}", local / Path(p).name, s, h)
                 for p, s, h in files]
        pending = sum(s - (d.with_name(d.name + ".part").stat().st_size
                           if d.with_name(d.name + ".part").exists() else 0)
                      for _, d, s, _h in items if not d.exists())
        if free_space(local) < pending + 512 * 1024 ** 2:
            return self._say(f"No hay espacio suficiente: faltan {human_size(pending)}.",
                             error=True)
        self._set_busy(True)
        self._say(f"Descargando {entry['name']} {entry['quant']}…")

        def ok():
            self._say(f"{entry['name']} descargado ✓")
            self._set_busy(False)
            self._rebuild_models()
            self.modelsChanged.emit()

        self.on_dl_ok = ok
        self.dl.start(items)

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
        if local.is_dir() and not any(local.iterdir()):
            local.rmdir()
        self._rebuild_models()
        self.modelsChanged.emit()

    def _add_custom(self):
        repo = self.repo_edit.text().strip().strip("/")
        repo = repo.removeprefix("https://huggingface.co/")
        pat = self.pat_edit.text().strip() or "Q4_K_M"
        if repo.count("/") != 1:
            return self._say("El repo debe tener la forma usuario/nombre.", error=True)
        self.cfg.setdefault("custom_models", []).append({"repo": repo, "pattern": pat})
        save_config(self.cfg)
        self.repo_edit.clear()
        self._rebuild_models()
        self._fetch_remote({"repo": repo})

    def _remove_custom(self, entry):
        self.cfg["custom_models"] = [c for c in self.cfg.get("custom_models", [])
                                     if c["repo"] != entry["repo"]]
        save_config(self.cfg)
        self._rebuild_models()

    # ------------------------------------------------------------ progreso
    def _on_progress(self, done, total, speed):
        if total:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(done * 1000 / total))
        self.bar.setFormat(f"{human_size(done)} / {human_size(total)} · "
                           f"{human_size(speed)}/s")

    def _on_dl_finished(self, ok, msg):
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
        if self.dl.busy:
            self.dl.cancel()

    def closeEvent(self, event):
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
