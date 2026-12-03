#!/usr/bin/env python3
"""
Local AI Manager — gestor gráfico para llama-server (llama.cpp).

Arranca y para llama-server, elige modelo .gguf, parámetros por perfil
(uno por equipo), muestra estado, VRAM y log. Todo en local.
"""
import json
import os
import shlex
import socket
import sys
from pathlib import Path

from PySide6.QtCore import (QObject, QProcess, QProcessEnvironment, Qt, QTimer, QUrl,
                            Signal)
from PySide6.QtGui import QDesktopServices, QFont, QGuiApplication, QTextCursor
from PySide6.QtNetwork import (QLocalServer, QLocalSocket,
                               QNetworkAccessManager, QNetworkRequest)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox,
                               QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QMainWindow,
                               QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QSpinBox, QTabWidget, QToolButton, QVBoxLayout,
                               QWidget)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nm_hotkey  # noqa: E402
from nm_voice_tab import VoiceTab  # noqa: E402


class _HotkeySignals(QObject):
    """El atajo global avisa desde su hilo; las señales lo pasan al de la interfaz."""
    pressed = Signal()
    released = Signal()
from nm_common import (APP_ID, APP_VERSION, app_socket_path, migrate_legacy, describe_sampling,  # noqa: E402
                       engine_lib_dirs, expand, find_mmproj, find_models, load_config,
                       port_in_use, sampling_for, save_config, server_binary,
                       vision_args, LIGHT_PROFILE, light_profile, pick_light_model)
from nm_assistant import AssistantTab  # noqa: E402
from nm_commands_tab import CommandsTab  # noqa: E402
from nm_downloads import DownloadsDialog  # noqa: E402
import nm_update  # noqa: E402
from nm_update_dialog import UpdateDialog, Worker  # noqa: E402

# Estados del servidor
STOPPED, LOADING, READY, ERROR = range(4)
STATE_INFO = {
    STOPPED: ("Parado", "#888888"),
    LOADING: ("Cargando…", "#d9a400"),
    READY: ("Listo", "#2ea043"),
    ERROR: ("Error", "#d73a49"),
}


# ------------------------------------------------------------- ventana
class Collapsible(QWidget):
    """Cabecera ▸/▾ que muestra u oculta un widget."""

    def __init__(self, title: str, content: QWidget, parent=None):
        super().__init__(parent)
        self.content = content
        self.btn = QToolButton(text=f" {title}", checkable=True)
        self.btn.setStyleSheet("QToolButton { border: none; font-weight: bold; }")
        self.btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn.setArrowType(Qt.RightArrow)
        self.btn.toggled.connect(self.set_open)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.btn)
        lay.addWidget(content)
        content.setVisible(False)

    def set_open(self, on: bool):
        if self.btn.isChecked() != on:
            self.btn.setChecked(on)
            return
        self.btn.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
        self.content.setVisible(on)


class MainWindow(QMainWindow):
    lightChanged = Signal(bool)        # se ha entrado o salido del perfil Ligero

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Local AI Manager {APP_VERSION}")
        self.cfg = load_config()
        self.state = STOPPED
        self.active_port = None
        self.stopping = False
        self.health_pending = False
        self.current_profile = None
        self._args_model = None       # modelo cuyos args muestra ahora «Args extra»
        self.vision_started = False   # se arrancó con --mmproj
        self.vision_ok = False        # el servidor confirma que acepta imágenes

        # proceso llama-server
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read_output)
        self.proc.finished.connect(self._on_finished)
        self.proc.errorOccurred.connect(self._on_proc_error)

        # sondeo de salud
        self.net = QNetworkAccessManager(self)
        self.health_timer = QTimer(self, interval=1000)
        self.health_timer.timeout.connect(self._poll_health)

        # sondeo de VRAM
        self.vram_proc = QProcess(self)
        self.vram_proc.finished.connect(self._on_vram)
        self.vram_proc.errorOccurred.connect(self._on_vram_error)
        self.vram_timer = QTimer(self, interval=2000)
        self.vram_timer.timeout.connect(self._poll_vram)

        self._build_ui()
        self._fill_profiles()
        self._refresh_models()
        self._load_profile(self.profile_combo.currentText())
        self._set_state(STOPPED)

        self._poll_vram()
        self.vram_timer.start()
        self._update_info = None
        self._update_worker = None
        if nm_update.due(self.cfg):
            QTimer.singleShot(4000, self.check_updates)

    # ---------------------------------------------------------------- UI
    def _build_ui(self):
        central = QWidget()
        root = QVBoxLayout(central)

        # perfil + estado
        top = QHBoxLayout()
        top.addWidget(QLabel("Perfil:"))
        self.profile_combo = QComboBox()
        self.profile_combo.currentTextChanged.connect(self._on_profile_changed)
        top.addWidget(self.profile_combo)
        self.light_btn = QPushButton("🪶 Ligero", checkable=True, toolTip=(
            "Cambia al perfil Ligero: un modelo pequeño (4B), 8K de contexto y GPU en Auto, "
            "para tener el asistente abierto junto a Blender. Si el servidor está en marcha, "
            "lo reinicia con él. Vuelve a pulsarlo para volver a tu perfil."))
        self.light_btn.clicked.connect(self.set_light)
        top.addWidget(self.light_btn)
        self.dl_btn = QPushButton("Descargas…")
        self.dl_btn.clicked.connect(self.open_downloads)
        top.addWidget(self.dl_btn)
        top.addStretch()
        self.update_btn = QPushButton(visible=False, toolTip="Hay una versión nueva")
        self.update_btn.clicked.connect(lambda: self._show_update(self._update_info))
        top.addWidget(self.update_btn)
        self.state_label = QLabel()
        f = self.state_label.font()
        f.setBold(True)
        self.state_label.setFont(f)
        top.addWidget(self.state_label)
        root.addLayout(top)

        # parámetros
        self.params_box = QGroupBox("Modelo")
        form = QFormLayout(self.params_box)

        model_row = QHBoxLayout()
        self.model_combo = QComboBox()
        self.model_combo.setMinimumWidth(320)
        model_row.addWidget(self.model_combo, 1)
        refresh = QToolButton(text="⟳", toolTip="Volver a buscar modelos")
        refresh.clicked.connect(self._refresh_models)
        model_row.addWidget(refresh)
        form.addRow("Modelo:", model_row)

        self.ngl_spin = QSpinBox(minimum=-1, maximum=999,
                                 toolTip="Capas en GPU (-ngl). 99 = todas. "
                                         "Auto = llama.cpp ajusta según la VRAM libre")
        self.ngl_spin.setSpecialValueText("Auto")
        self.ctx_spin = QSpinBox(minimum=512, maximum=1_048_576, singleStep=1024,
                                 toolTip="Tamaño de contexto (-c)")
        nums = QHBoxLayout()
        nums.addWidget(self.ngl_spin)
        nums.addWidget(QLabel("   Contexto:"))
        nums.addWidget(self.ctx_spin)
        nums.addStretch()
        form.addRow("GPU (ngl):", nums)

        self.port_spin = QSpinBox(minimum=1024, maximum=65535)
        self.reasoning_chk = QCheckBox("Razonamiento",
                                       toolTip="Desactivado añade --reasoning-budget 0")
        port_row = QHBoxLayout()
        port_row.addWidget(self.port_spin)
        port_row.addSpacing(16)
        port_row.addWidget(self.reasoning_chk)
        port_row.addStretch()
        form.addRow("Puerto:", port_row)

        self.extra_edit = QLineEdit(placeholderText="p. ej. --n-cpu-moe 30 -fa on")
        self.extra_edit.setToolTip("Se guardan con cada modelo: al cambiar de modelo se "
                                   "cargan los suyos")
        form.addRow("Args extra:", self.extra_edit)

        vis_row = QHBoxLayout()
        self.vision_chk = QCheckBox("Activar", toolTip=(
            "Arranca con el proyector de visión (--mmproj) para que el asistente pueda ver "
            "imágenes. Ocupa VRAM extra (unos 0,6–0,9 GB)."))
        self.mmproj_combo = QComboBox(toolTip="Proyector de visión (mmproj) de este modelo")
        self.mmproj_cpu_chk = QCheckBox("Proyector en CPU", toolTip=(
            "--no-mmproj-offload: no ocupa VRAM, pero cada imagen tarda más"))
        self.vision_hint = QLabel()
        self.vision_hint.setStyleSheet("color: #888;")
        vis_row.addWidget(self.vision_chk)
        vis_row.addWidget(self.mmproj_combo)
        vis_row.addSpacing(12)
        vis_row.addWidget(self.mmproj_cpu_chk)
        vis_row.addWidget(self.vision_hint)
        vis_row.addStretch()
        form.addRow("Visión:", vis_row)
        for w in (self.vision_chk, self.mmproj_cpu_chk):
            w.toggled.connect(self._store_vision)
        self.mmproj_combo.currentIndexChanged.connect(self._store_vision)
        self.sampling_label = QLabel()
        self.sampling_label.setToolTip(
            "Valores que envía el asistente en cada petición, según el modelo y el "
            "razonamiento.\nSi pones --temp, --top-p, --top-k, --min-p o "
            "--presence-penalty en Args extra, se usa tu valor.")
        form.addRow("Muestreo:", self.sampling_label)
        self.model_combo.currentIndexChanged.connect(self._sync_model_args)
        self.model_combo.currentIndexChanged.connect(self._update_sampling)
        self.model_combo.currentIndexChanged.connect(self._sync_vision)
        self.reasoning_chk.toggled.connect(self._update_sampling)
        self.extra_edit.textChanged.connect(self._update_sampling)
        root.addWidget(self.params_box)

        # VRAM
        vram_row = QHBoxLayout()
        vram_row.addWidget(QLabel("VRAM"))
        self.vram_bar = QProgressBar(textVisible=True)
        self.vram_bar.setValue(0)
        self.vram_bar.setFormat("—")
        vram_row.addWidget(self.vram_bar, 1)
        root.addLayout(vram_row)

        # botones
        btns = QHBoxLayout()
        self.start_btn = QPushButton()
        self.start_btn.setMinimumWidth(110)
        self.start_btn.clicked.connect(self._toggle_server)
        self.web_btn = QPushButton("Abrir chat web")
        self.web_btn.clicked.connect(self._open_web)
        self.api_btn = QPushButton("Copiar API")
        self.api_btn.clicked.connect(self._copy_api)
        btns.addWidget(self.start_btn)
        btns.addWidget(self.web_btn)
        btns.addWidget(self.api_btn)
        btns.addStretch()
        root.addLayout(btns)

        # ajustes de rutas
        paths = QWidget()
        pform = QFormLayout(paths)
        pform.setContentsMargins(12, 0, 0, 0)
        self.bin_edit = QLineEdit(self.cfg["llama_server"])
        self.bin_edit.setPlaceholderText("vacío = el instalado desde Descargas")
        self.dir_edit = QLineEdit(self.cfg["models_dir"])
        pform.addRow("llama-server manual:", self._with_browse(self.bin_edit, folder=False))
        pform.addRow("Carpeta modelos:", self._with_browse(self.dir_edit, folder=True))
        self.bin_edit.editingFinished.connect(self._paths_changed)
        self.dir_edit.editingFinished.connect(self._paths_changed)
        upd = QHBoxLayout()
        self.check_btn = QPushButton("Buscar actualizaciones")
        self.check_btn.clicked.connect(lambda: self.check_updates(manual=True))
        self.auto_update_chk = QCheckBox("Comprobar al abrir (una vez al día)", toolTip=(
            "Pregunta a GitHub si hay una versión nueva al abrir la app, como mucho una vez "
            "al día. Desactivado, la app no se conecta a nada por su cuenta."))
        self.auto_update_chk.setChecked(bool(self.cfg.get("update", {}).get("auto")))
        self.auto_update_chk.toggled.connect(self._set_auto_update)
        self.update_label = QLabel(f"Versión {APP_VERSION}")
        self.update_label.setStyleSheet("color: #888;")
        upd.addWidget(self.check_btn)
        upd.addWidget(self.auto_update_chk)
        upd.addWidget(self.update_label, 1)
        pform.addRow("Actualizaciones:", upd)
        root.addWidget(Collapsible("Ajustes", paths))

        # log
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMaximumBlockCount(5000)
        self.log.setMinimumHeight(180)
        mono = QFont("monospace")
        mono.setStyleHint(QFont.Monospace)
        mono.setPointSize(9)
        self.log.setFont(mono)
        self.log_section = Collapsible("Log", self.log)
        root.addWidget(self.log_section)

        root.addStretch()
        self.assistant = AssistantTab(self, mode="files")
        self.blender_assistant = AssistantTab(self, mode="blender")
        self.system_assistant = AssistantTab(self, mode="system")
        self.tabs = QTabWidget()
        self.tabs.addTab(central, "Servidor")
        self.tabs.addTab(self.assistant, "Asistente de archivos")
        self.tabs.addTab(self.blender_assistant, "Asistente de Blender")
        self.tabs.addTab(self.system_assistant, "Sistemas")
        self.commands = CommandsTab(self)
        # atajo global de la propia app (X11): mantener pulsado para hablar
        self._hk_signals = _HotkeySignals(self)
        self._hk_signals.pressed.connect(self._hotkey_pressed)
        self._hk_signals.released.connect(self._hotkey_released)
        self.hotkey = nm_hotkey.GlobalHotkey(self._hk_signals.pressed.emit,
                                             self._hk_signals.released.emit)
        self._hk_tab = None
        self.tabs.addTab(self.commands, "Órdenes")
        self.voice = VoiceTab(self)                  # toda la configuración de la voz
        self.voice.changed.connect(self.assistant.on_voice_changed)
        self.voice.changed.connect(self.blender_assistant.on_voice_changed)
        self.voice.changed.connect(self.system_assistant.on_voice_changed)
        self.tabs.addTab(self.voice, "Voz")
        self.tabs.currentChanged.connect(
            lambda _i: self.voice.stop_test() if self.tabs.currentWidget() is not self.voice
            else self.voice.refresh())
        self.setCentralWidget(self.tabs)
        self.resize(820, 680)
        self.statusBar()

    def _with_browse(self, edit: QLineEdit, folder: bool) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(edit, 1)
        b = QToolButton(text="…")

        def browse():
            start = expand(edit.text()) or str(Path.home())
            if folder:
                p = QFileDialog.getExistingDirectory(self, "Carpeta de modelos", start)
            else:
                p, _ = QFileDialog.getOpenFileName(self, "Ejecutable llama-server", start)
            if p:
                edit.setText(p)
                self._paths_changed()

        b.clicked.connect(browse)
        lay.addWidget(b)
        return w

    # ----------------------------------------------------------- perfiles
    def _fill_profiles(self):
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        names = list(self.cfg["profiles"])
        self.profile_combo.addItems(names)
        host = socket.gethostname()
        pick = next((n for n, p in self.cfg["profiles"].items()
                     if p.get("hostname") and p["hostname"] == host), None)
        pick = pick or (self.cfg.get("last_profile") if self.cfg.get("last_profile") in names
                        else names[0] if names else None)
        if pick:
            self.profile_combo.setCurrentText(pick)
        self.profile_combo.blockSignals(False)

    def _on_profile_changed(self, name: str):
        if self.current_profile:
            self._save_profile()
        self._load_profile(name)

    def _load_profile(self, name: str):
        prof = self.cfg["profiles"].get(name)
        if prof is None:
            return
        self.current_profile = name
        self._sync_light_btn()
        self.ngl_spin.setValue(int(prof["ngl"]))
        self.ctx_spin.setValue(int(prof["ctx"]))
        self.port_spin.setValue(int(prof["port"]))
        self.reasoning_chk.setChecked(bool(prof["reasoning"]))
        # guardar lo que se mostraba y forzar a recargar los args del modelo del perfil
        self._store_model_args()
        self._args_model = None
        # hasta la 1.3 los args iban en el perfil: pasan al modelo de ese perfil
        margs = self.cfg.setdefault("model_args", {})
        key = self._model_key(prof["model"])
        if key and prof.get("extra_args") and key not in margs:
            margs[key] = prof["extra_args"]
        idx = self.model_combo.findData(prof["model"])
        if idx >= 0:
            self.model_combo.setCurrentIndex(idx)
        self._sync_model_args()
        self._update_sampling()

    # ------------------------------------------------------- actualizaciones
    def _set_auto_update(self, on: bool):
        self.cfg.setdefault("update", {})["auto"] = bool(on)
        self._save_profile()

    def check_updates(self, manual: bool = False):
        if self._update_worker is not None and self._update_worker.isRunning():
            return
        self.check_btn.setEnabled(False)
        self.update_label.setText("Buscando…")
        w = Worker(nm_update.check, self.cfg)
        w.done.connect(lambda info: self._on_update_check(info, manual))
        w.failed.connect(lambda msg: self._on_update_failed(msg, manual))
        w.finished.connect(lambda: self.check_btn.setEnabled(True))
        self._update_worker = w
        w.start()

    def _on_update_check(self, info, manual: bool):
        import time
        self.cfg.setdefault("update", {})["last_check"] = time.time()
        self._save_profile()
        skip = self.cfg["update"].get("skip")
        if info is None:
            self.update_label.setText(f"Versión {APP_VERSION}: es la más reciente.")
            if manual:
                self.statusBar().showMessage("Tienes la versión más reciente.", 5000)
            return
        self._update_info = info
        self.update_label.setText(f"Versión {APP_VERSION} · hay una nueva: {info['version']}")
        self.update_btn.setText(f"⬆ {info['version']}")
        self.update_btn.setVisible(True)
        if manual:
            self._show_update(info)
        elif info["version"] != skip:
            self.statusBar().showMessage(f"Hay una versión nueva de Local AI Manager: "
                                         f"{info['version']} (botón ⬆).", 10000)
        else:
            self.update_btn.setVisible(False)          # la saltó: solo en Ajustes

    def _on_update_failed(self, msg: str, manual: bool):
        self.update_label.setText(f"Versión {APP_VERSION} · no se pudo comprobar")
        if manual:
            QMessageBox.warning(self, "Actualizaciones", msg)

    def _show_update(self, info):
        if not info:
            return
        dlg = UpdateDialog(self, info)
        dlg.skipped.connect(self._skip_update)
        self._update_dialog = dlg
        dlg.open()

    def _skip_update(self, version: str):
        self.cfg.setdefault("update", {})["skip"] = version
        self.update_btn.setVisible(False)
        self._save_profile()

    def restart_app(self):
        """Tras actualizar: para el servidor, deja lanzada la app nueva y se cierra."""
        self.stop_server(blocking=True)
        launcher = Path.home() / ".local" / "bin" / "local-ai-manager"
        log = Path.home() / ".local" / "share" / APP_ID / "app.log"
        QProcess.startDetached("sh", ["-c", nm_update.relaunch_script(), "sh",
                                      app_socket_path(), str(launcher), str(log)])
        self.close()
        QApplication.instance().quit()

    # ------------------------------------------------------- perfil Ligero
    def is_light(self) -> bool:
        return self.current_profile == LIGHT_PROFILE

    def _sync_light_btn(self):
        on = self.is_light()
        self.light_btn.blockSignals(True)
        self.light_btn.setChecked(on)
        self.light_btn.blockSignals(False)
        self.lightChanged.emit(on)

    def _ensure_light_profile(self) -> bool:
        """Crea (o repara) el perfil Ligero con el mejor modelo pequeño que haya."""
        prof = self.cfg["profiles"].get(LIGHT_PROFILE)
        if prof and prof.get("model") and os.path.isfile(prof["model"]):
            return True
        model = pick_light_model(find_models(self.cfg["models_dir"]))
        if model is None:
            r = QMessageBox.question(
                self, "Perfil Ligero",
                "No tienes ningún modelo pequeño (de 4B o menos) en la carpeta de modelos.\n\n"
                "Para usar el asistente junto a Blender, descarga Nemotron 3 Nano 4B o "
                "Qwen3.5 4B (Q4_K_M, unos 2,5 GB). ¿Abrir Descargas?")
            if r == QMessageBox.Yes:
                self.open_downloads()
            return False
        base = self.cfg["profiles"].get(self.current_profile, {})
        if prof:
            prof["model"] = str(model)
        else:
            self.cfg["profiles"][LIGHT_PROFILE] = light_profile(str(model), base)
            self.profile_combo.blockSignals(True)
            self.profile_combo.addItem(LIGHT_PROFILE)
            self.profile_combo.blockSignals(False)
        self._refresh_models()
        return True

    def set_light(self, on: bool) -> bool:
        """Entra o sale del perfil Ligero; reinicia el servidor si estaba en marcha."""
        on = bool(on)
        if on == self.is_light():
            self._sync_light_btn()
            return True
        if self.state == LOADING:
            self.statusBar().showMessage("Espera a que termine de cargar el modelo.", 4000)
            self._sync_light_btn()
            return False
        if on:
            if not self._ensure_light_profile():
                self._sync_light_btn()
                return False
            self.cfg["light_return"] = self.current_profile
            target = LIGHT_PROFILE
        else:
            back = self.cfg.get("light_return")
            names = [n for n in self.cfg["profiles"] if n != LIGHT_PROFILE]
            if not names:
                self._sync_light_btn()
                return False
            target = back if back in names else names[0]
        was_running = self.proc.state() != QProcess.NotRunning
        if was_running:
            self.stop_server(blocking=True)
        self.profile_combo.setCurrentText(target)      # guarda el actual y carga el otro
        if was_running:
            self.start_server()
        model = Path(self.model_combo.currentData() or "").name
        self.statusBar().showMessage(
            (f"Perfil Ligero: {model}, {self.ctx_spin.value() // 1024}K de contexto."
             if on else f"De vuelta al perfil {target}.")
            + (" Reiniciando el servidor…" if was_running else ""), 6000)
        return True

    def _save_profile(self):
        if not self.current_profile:
            return
        prof = self.cfg["profiles"][self.current_profile]
        prof.update(
            model=self.model_combo.currentData() or prof.get("model", ""),
            ngl=self.ngl_spin.value(),
            ctx=self.ctx_spin.value(),
            port=self.port_spin.value(),
            reasoning=self.reasoning_chk.isChecked(),
            extra_args=self.extra_edit.text().strip(),
        )
        self._store_model_args()
        self.cfg["last_profile"] = self.current_profile
        try:
            save_config(self.cfg)
        except OSError as e:
            self.statusBar().showMessage(f"No se pudo guardar la config: {e}", 5000)

    def _paths_changed(self):
        self.cfg["llama_server"] = self.bin_edit.text().strip()
        self.cfg["models_dir"] = self.dir_edit.text().strip()
        self._refresh_models()
        self._save_profile()

    def _refresh_models(self):
        keep = self.model_combo.currentData()
        if not keep and self.current_profile:
            keep = self.cfg["profiles"][self.current_profile].get("model")
        self.model_combo.blockSignals(True)        # sin guardar args a medias
        self.model_combo.clear()
        root = Path(expand(self.cfg["models_dir"]))
        for p in find_models(self.cfg["models_dir"]):
            size = p.stat().st_size / 1024 ** 3
            try:
                label = str(p.relative_to(root))
            except ValueError:
                label = p.name
            self.model_combo.addItem(f"{label}  ({size:.1f} GB)", str(p))
        if self.model_combo.count() == 0:
            self.model_combo.addItem("— No hay .gguf en la carpeta de modelos —", None)
        idx = self.model_combo.findData(keep)
        if idx >= 0:
            self.model_combo.setCurrentIndex(idx)
        self.model_combo.blockSignals(False)
        self._sync_model_args()
        self._update_sampling()
        self._sync_vision()

    # ------------------------------------------------------- args por modelo
    def _model_key(self, path) -> str:
        """Clave del modelo en model_args: ruta relativa a la carpeta de modelos si está
        dentro (sobrevive a cambiar la carpeta de sitio), absoluta si no."""
        if not path:
            return ""
        p = Path(path)
        try:
            return str(p.relative_to(Path(expand(self.cfg["models_dir"]))))
        except ValueError:
            return str(p)

    def _store_model_args(self):
        """Guarda lo que hay en «Args extra» como args del modelo que se está mostrando."""
        if self._args_model:
            margs = self.cfg.setdefault("model_args", {})
            text = self.extra_edit.text().strip()
            if text:
                margs[self._args_model] = text
            else:
                margs.pop(self._args_model, None)

    def _sync_model_args(self, *_):
        """Al cambiar de modelo: guarda los args del anterior y carga los del nuevo."""
        key = self._model_key(self.model_combo.currentData())
        if key == self._args_model:
            return
        changed = bool(self._args_model)
        self._store_model_args()
        self._args_model = key or None
        if key:
            self.extra_edit.setText(self.cfg.get("model_args", {}).get(key, ""))
        if changed:
            try:
                save_config(self.cfg)
            except OSError as e:
                self.statusBar().showMessage(f"No se pudo guardar la config: {e}", 5000)

    # --------------------------------------------------------------- visión
    def _sync_vision(self, *_):
        """Rellena la fila Visión con los mmproj de la carpeta del modelo elegido."""
        model = self.model_combo.currentData()
        found = find_mmproj(model) if model else []
        saved = self.cfg.get("model_vision", {}).get(self._model_key(model), {})
        widgets = (self.vision_chk, self.mmproj_combo, self.mmproj_cpu_chk)
        for w in widgets:
            w.blockSignals(True)
        self.mmproj_combo.clear()
        for p in found:
            self.mmproj_combo.addItem(p.name, str(p))
        idx = self.mmproj_combo.findText(saved.get("mmproj", ""))
        self.mmproj_combo.setCurrentIndex(max(idx, 0))
        self.vision_chk.setChecked(bool(found) and saved.get("enabled", True))
        self.mmproj_cpu_chk.setChecked(bool(saved.get("cpu", False)))
        for w in widgets:
            w.setVisible(bool(found))
            w.blockSignals(False)
        self.mmproj_combo.setEnabled(len(found) > 1)
        self.vision_hint.setVisible(not found)
        self.vision_hint.setText("Sin proyector de visión (Descargas → «＋ Visión», o pon el "
                                 "mmproj en la carpeta del modelo)")

    def _store_vision(self, *_):
        key = self._model_key(self.model_combo.currentData())
        if not key or self.mmproj_combo.count() == 0:
            return
        self.cfg.setdefault("model_vision", {})[key] = {
            "enabled": self.vision_chk.isChecked(),
            "mmproj": self.mmproj_combo.currentText(),
            "cpu": self.mmproj_cpu_chk.isChecked()}

    def vision_ready(self) -> bool:
        return self.state == READY and self.vision_ok

    # ------------------------------------------------------------ servidor
    def _toggle_server(self):
        if self.proc.state() == QProcess.NotRunning:
            self.start_server()
        else:
            self.stop_server()

    def start_server(self):
        binary = server_binary(self.cfg)
        if not (binary and os.path.isfile(binary) and os.access(binary, os.X_OK)):
            self._fail("No hay motor llama.cpp instalado.\n\n"
                       "Instálalo desde Descargas (o indica uno manual en Ajustes).")
            return self.open_downloads()
        model = self.model_combo.currentData()
        if not model or not os.path.isfile(model):
            self._fail("No hay ningún modelo seleccionado.\n\nDescarga uno desde Descargas.")
            return self.open_downloads()
        port = self.port_spin.value()
        if port_in_use(port):
            return self._fail(f"El puerto {port} ya está en uso.\n"
                              "¿Hay otro llama-server u Ollama en marcha?")
        try:
            extra = shlex.split(self.extra_edit.text())
        except ValueError as e:
            return self._fail(f"Args extra mal formados: {e}")
        if "--host" in [a.split("=")[0] for a in extra]:
            if QMessageBox.question(
                    self, "Local AI Manager",
                    "Los argumentos extra incluyen --host, que sustituye a 127.0.0.1.\n\n"
                    "Si usas 0.0.0.0 u otra IP, la API quedará accesible desde la red "
                    "sin contraseña. ¿Arrancar igualmente?") != QMessageBox.Yes:
                return

        self._save_profile()
        args = ["-m", model]
        if self.ngl_spin.value() >= 0:
            args += ["-ngl", str(self.ngl_spin.value())]
        args += ["-c", str(self.ctx_spin.value()),
                "--host", "127.0.0.1", "--port", str(port),
                "--jinja"]
        if not ({"-np", "--parallel"} & set(extra)):
            args += ["-np", "1"]          # un solo usuario: menos VRAM en cachés
        if not self.reasoning_chk.isChecked():
            args += ["--reasoning-budget", "0"]
        vis = vision_args(self.mmproj_combo.currentData(), self.vision_chk.isChecked()
                          and self.mmproj_combo.count() > 0,
                          self.mmproj_cpu_chk.isChecked(), extra)
        args += vis
        args += extra
        # con un --mmproj puesto a mano en Args extra, la visión también cuenta
        self.vision_started = bool(vis) or any(a.split("=", 1)[0] in ("--mmproj", "-mm")
                                               for a in extra)
        self.vision_ok = False

        self.log.clear()
        self._log("$ " + " ".join(shlex.quote(a) for a in [binary, *args]) + "\n")
        self.active_port = port
        self.stopping = False
        env = QProcessEnvironment.systemEnvironment()
        libs = engine_lib_dirs(self.cfg, binary)
        old = env.value("LD_LIBRARY_PATH", "")
        env.insert("LD_LIBRARY_PATH", ":".join(libs + ([old] if old else [])))
        self.proc.setProcessEnvironment(env)
        self._set_state(LOADING)
        self.proc.start(binary, args)
        self.health_timer.start()

    def stop_server(self, blocking: bool = False):
        if self.proc.state() == QProcess.NotRunning:
            return
        self.stopping = True
        self.statusBar().showMessage("Parando servidor…")
        self.proc.terminate()
        if blocking:
            if not self.proc.waitForFinished(5000):
                self.proc.kill()
                self.proc.waitForFinished(2000)
        else:
            QTimer.singleShot(5000, self._force_kill)

    def _force_kill(self):
        if self.proc.state() != QProcess.NotRunning:
            self._log("\n[manager] No respondió a SIGTERM, forzando cierre.\n")
            self.proc.kill()

    def _on_finished(self, code: int, status):
        self.health_timer.stop()
        self.health_pending = False
        if self.stopping:
            self._set_state(STOPPED)
            self.statusBar().showMessage("Servidor parado. VRAM liberada.", 4000)
        else:
            self._set_state(ERROR)
            self._log(f"\n[manager] llama-server terminó (código {code}).\n")
            if "out of memory" in self.log.toPlainText():
                tip = ", marcar «Proyector en CPU»" if self.vision_started else ""
                self._log("[manager] Falta VRAM. Prueba: bajar el contexto, poner GPU en Auto"
                          f"{tip} o cerrar programas que usen la GPU.\n")
                self.statusBar().showMessage("Sin VRAM suficiente — baja el contexto o pon GPU en Auto.")
            else:
                self.statusBar().showMessage("llama-server se cerró inesperadamente — mira el log.")
            self.log_section.set_open(True)
        self.stopping = False
        self.active_port = None
        self.vision_ok = False
        QTimer.singleShot(300, self._poll_vram)

    def _on_proc_error(self, err):
        if err == QProcess.FailedToStart:
            self.health_timer.stop()
            self._set_state(ERROR)
            self._log(f"[manager] No se pudo lanzar: {self.proc.errorString()}\n")
            self.log_section.set_open(True)

    def _read_output(self):
        text = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        self._log(text)

    def _log(self, text: str):
        bar = self.log.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        cur = self.log.textCursor()
        cur.movePosition(QTextCursor.End)
        cur.insertText(text)
        if at_bottom:
            bar.setValue(bar.maximum())

    # -------------------------------------------------------------- salud
    def _poll_health(self):
        if self.health_pending or self.active_port is None:
            return
        self.health_pending = True
        req = QNetworkRequest(QUrl(f"http://127.0.0.1:{self.active_port}/health"))
        req.setTransferTimeout(900)
        reply = self.net.get(req)
        reply.finished.connect(lambda r=reply: self._on_health(r))

    def _on_health(self, reply):
        self.health_pending = False
        code = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
        reply.deleteLater()
        if self.proc.state() != QProcess.Running or self.stopping:
            return
        if code == 200 and self.state != READY:
            self._set_state(READY)
            self.vision_ok = self.vision_started
            self.statusBar().showMessage(
                f"Modelo cargado — API en http://127.0.0.1:{self.active_port}/v1", 6000)
            req = QNetworkRequest(QUrl(f"http://127.0.0.1:{self.active_port}/props"))
            req.setTransferTimeout(3000)
            props = self.net.get(req)
            props.finished.connect(lambda r=props: self._on_props(r))

    def _on_props(self, reply):
        """El servidor dice si acepta imágenes (modalities.vision en /props)."""
        try:
            data = json.loads(bytes(reply.readAll()).decode("utf-8", "replace"))
            mods = data.get("modalities")
            if isinstance(mods, dict) and "vision" in mods:
                self.vision_ok = bool(mods["vision"])
        except (ValueError, AttributeError):
            pass
        finally:
            reply.deleteLater()
        if self.vision_started and not self.vision_ok:
            self._log("[manager] Se pasó --mmproj pero el servidor no acepta imágenes: "
                      "¿el proyector es de otro modelo?\n")
        if self.vision_ok and self.state == READY:
            self.state_label.setText("● Listo · 👁 visión")

    # --------------------------------------------------------------- VRAM
    def _poll_vram(self):
        if self.vram_proc.state() != QProcess.NotRunning:
            return
        self.vram_proc.start("nvidia-smi", ["--query-gpu=memory.used,memory.total",
                                            "--format=csv,noheader,nounits"])

    def _on_vram(self, *_):
        out = bytes(self.vram_proc.readAllStandardOutput()).decode().strip().splitlines()
        try:
            used, total = (int(x) for x in out[0].split(","))
        except (IndexError, ValueError):
            self.vram_bar.setFormat("No disponible")
            return
        self.vram_bar.setMaximum(total)
        self.vram_bar.setValue(used)
        self.vram_bar.setFormat(f"{used / 1024:.1f} / {total / 1024:.1f} GB")

    def _on_vram_error(self, err):
        if err == QProcess.FailedToStart:
            self.vram_timer.stop()
            self.vram_bar.setFormat("nvidia-smi no encontrado")

    # ---------------------------------------------------------- acciones
    def _base_url(self) -> str:
        return f"http://127.0.0.1:{self.active_port or self.port_spin.value()}"

    def _open_web(self):
        QDesktopServices.openUrl(QUrl(self._base_url()))

    def _copy_api(self):
        url = self._base_url() + "/v1"
        QGuiApplication.clipboard().setText(url)
        self.statusBar().showMessage(f"Copiado: {url}", 3000)

    # ------------------------------------------------------------ estado
    def _set_state(self, state: int):
        self.state = state
        text, color = STATE_INFO[state]
        self.state_label.setText(f"● {text}")
        self.state_label.setStyleSheet(f"color: {color};")
        running = state in (LOADING, READY)
        self.start_btn.setText("■ Parar" if running else "▶ Arrancar")
        self.params_box.setEnabled(not running)
        self.profile_combo.setEnabled(not running)
        self.light_btn.setEnabled(state != LOADING)
        self.dl_btn.setEnabled(not running)
        self.web_btn.setEnabled(state == READY)
        self.api_btn.setEnabled(state == READY)

    def _fail(self, msg: str):
        self._set_state(ERROR)
        QMessageBox.warning(self, "Local AI Manager", msg)

    # -------------------------------------------------- para el asistente
    def server_ready(self) -> bool:
        return self.state == READY

    def api_url(self) -> str:
        return self._base_url() + "/v1"

    def reasoning_enabled(self) -> bool:
        return self.reasoning_chk.isChecked()

    def _extra_args(self) -> list[str]:
        try:
            return shlex.split(self.extra_edit.text())
        except ValueError:
            return []

    def sampling_params(self, reasoning: bool) -> dict:
        return sampling_for(self.model_combo.currentData() or "", reasoning, self._extra_args())

    def _update_sampling(self, *_):
        self.sampling_label.setText("<small>" + describe_sampling(
            self.model_combo.currentData() or "", self.reasoning_chk.isChecked(),
            self._extra_args()) + "</small>")

    # --------------------------------------------------------- descargas
    def open_downloads(self):
        if getattr(self, "dl_dialog", None) and self.dl_dialog.isVisible():
            self.dl_dialog.raise_()
            self.dl_dialog.activateWindow()
            return
        self._save_profile()
        self.dl_dialog = DownloadsDialog(self.cfg, self.net, self)
        self.dl_dialog.modelsChanged.connect(self._on_models_downloaded)
        self.dl_dialog.modelsChanged.connect(self.voice.refresh)
        self.dl_dialog.engineChanged.connect(
            lambda: self.statusBar().showMessage("Motor llama.cpp listo.", 4000))
        self.dl_dialog.show()

    def _on_models_downloaded(self):
        self._refresh_models()
        prof = self.cfg["profiles"].get(self.current_profile, {})
        current = prof.get("model", "")
        if (not current or not os.path.isfile(current)) and self.model_combo.currentData():
            self._save_profile()

    def needs_setup(self) -> bool:
        binary = server_binary(self.cfg)
        return not (binary and os.path.isfile(binary)) or not find_models(self.cfg["models_dir"])

    def bring_to_front(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        if self.proc.state() != QProcess.NotRunning:
            r = QMessageBox.question(
                self, "Salir",
                "El servidor está en marcha.\n¿Pararlo y salir?",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            if r != QMessageBox.Yes:
                event.ignore()
                return
            self.stop_server(blocking=True)
        self.assistant.shutdown()
        self.blender_assistant.shutdown()
        self.system_assistant.shutdown()
        self.hotkey.stop()
        self.voice.shutdown()
        self._save_profile()
        event.accept()

    # ------------------------------------------------------------ atajo global
    def hotkey_seq(self) -> str:
        return (self.cfg.get("voice") or {}).get("hotkey", "")

    def apply_hotkey(self) -> str:
        """Se queda la combinación guardada; devuelve el error ("" si va bien o no hay)."""
        seq = self.hotkey_seq()
        if not seq:
            self.hotkey.stop()
            return ""
        try:
            self.hotkey.start(seq)
        except nm_hotkey.HotkeyError as e:
            return str(e)
        return ""

    def _hotkey_pressed(self):
        """Pulsado: escucha en la pestaña de asistente abierta (o para las órdenes)."""
        tab = self.tabs.currentWidget()
        if isinstance(tab, AssistantTab):
            self._hk_tab, target = tab, None
        else:
            self._hk_tab, target = self.assistant, "commands"
        self._hk_tab.start_talk(target)

    def _hotkey_released(self):
        if self._hk_tab is not None:
            self._hk_tab.stop_talk()
            self._hk_tab = None

    def toggle_talk(self):
        """Atajo global --talk: a la pestaña de asistente abierta; desde Servidor u
        Órdenes, a las órdenes rápidas."""
        tab = self.tabs.currentWidget()
        if isinstance(tab, AssistantTab):
            tab.toggle_talk()
        else:
            self.assistant.toggle_talk(target="commands")

    def current_assistant(self):
        """La pestaña de asistente abierta (la de archivos si se está en Servidor)."""
        tab = self.tabs.currentWidget()
        return tab if isinstance(tab, AssistantTab) else self.assistant


# ------------------------------------------------------------------ main
def command_arg(argv: list[str]) -> str | None:
    """Texto de `--do "orden"` (o `--do=orden`), o None."""
    for i, a in enumerate(argv):
        if a == "--do":
            return " ".join(argv[i + 1:]).strip()
        if a.startswith("--do="):
            return a.split("=", 1)[1].strip()
    return None


def run_command_headless(text: str) -> int:
    """`--do` con la app cerrada: reglas y, si el servidor está en marcha, el modelo."""
    import urllib.request
    from nm_commands import CommandEngine
    cfg = load_config()
    engine = CommandEngine(cfg)
    action = engine.plan(text)
    if action is None:
        prof = cfg.get("profiles", {}).get(cfg.get("last_profile", ""), {})
        base = f"http://127.0.0.1:{prof.get('port', 8080)}"
        try:
            with urllib.request.urlopen(base + "/health", timeout=1) as r:
                ok = r.status == 200
        except OSError:
            ok = False
        if not ok:
            print("No es una orden que conozca (y el servidor no está en marcha).")
            return 1
        try:
            action = engine.plan_with_model(text, base + "/v1/chat/completions")
        except OSError as e:
            print(f"El modelo no ha respondido: {e}")
            return 1
    if action.kind == "blender":
        print("Blender se abre desde la pestaña Asistente de Blender.")
        return 1
    r = engine.execute(action)
    print(r.message)
    return 0 if r.ok else 1


def main() -> int:
    if "--version" in sys.argv:
        print(f"Local AI Manager {APP_VERSION}")
        return 0
    if "--uninstall" in sys.argv:                # lo hace install.sh (va con la app)
        script = Path(__file__).resolve().parent / "install.sh"
        if not script.is_file():
            print(f"No encuentro {script}: usa «bash install.sh --uninstall» desde el zip.")
            return 1
        os.execvp("bash", ["bash", str(script), "--uninstall"])
        return 1                                 # execvp no vuelve
    for line in migrate_legacy():                # antes se llamaba Nemotron Manager
        print(f"[{APP_ID}] {line}")
    if command_arg(sys.argv) == "":
        print('Uso: local-ai-manager --do "abre la calculadora"')
        return 2
    app = QApplication(sys.argv)
    app.setApplicationName("Local AI Manager")
    app.setApplicationVersion(APP_VERSION)
    app.setDesktopFileName(APP_ID)

    # instancia única: si ya hay una abierta, la trae al frente y sale
    sock = QLocalSocket()
    sock.connectToServer(app_socket_path())
    do_text = command_arg(sys.argv)
    if sock.waitForConnected(300):
        if do_text is not None:
            sock.write(b"do:" + do_text.encode("utf-8"))
        else:
            sock.write(b"talk" if "--talk" in sys.argv else b"show")
        sock.waitForBytesWritten(300)
        return 0
    if do_text is not None:                  # sin la app abierta: se ejecuta y se sale
        return run_command_headless(do_text)

    QLocalServer.removeServer(app_socket_path())
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)   # solo tu usuario
    server.listen(app_socket_path())

    win = MainWindow()
    err = win.apply_hotkey()
    win.voice.show_hotkey_state(err)
    if err:
        win.assistant._set_voice_status(f"⚠ Atajo {win.hotkey_seq()}: {err} (pestaña Voz)")

    def on_conn():
        c = server.nextPendingConnection()
        if not c:
            return
        c.waitForReadyRead(300)
        msg = bytes(c.readAll())
        c.deleteLater()
        if msg == b"talk":
            win.toggle_talk()                       # sin traer la ventana al frente
        elif msg.startswith(b"do:"):
            win.commands.run(msg[3:].decode("utf-8", "replace"))
        else:
            win.bring_to_front()

    server.newConnection.connect(on_conn)
    win.show()
    if win.needs_setup():
        QTimer.singleShot(300, win.open_downloads)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
