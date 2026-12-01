"""Ventana «Actualizar»: qué cambia, descarga, instalador sin preguntas y reinicio."""
from pathlib import Path

from PySide6.QtCore import QProcess, QThread, Signal
from PySide6.QtGui import QFont, QTextCursor
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QMessageBox, QPlainTextEdit,
                               QPushButton, QVBoxLayout)

import nm_update
from nm_common import APP_VERSION, DATA_DIR

STAGE_DIR = DATA_DIR / "update"


def installed_app() -> bool:
    """¿Se está ejecutando la app instalada (y no el repo o el zip)?"""
    return Path(__file__).resolve().parent == (DATA_DIR / "app").resolve()


class Worker(QThread):
    """Ejecuta fn(*args) en otro hilo; done(resultado) o failed(mensaje)."""
    done = Signal(object)
    failed = Signal(str)
    step = Signal(str)

    def __init__(self, fn, *args, with_progress=False):
        super().__init__()
        self.fn, self.args, self.with_progress = fn, args, with_progress

    def run(self):
        try:
            kw = {"progress": self.step.emit} if self.with_progress else {}
            self.done.emit(self.fn(*self.args, **kw))
        except nm_update.UpdateError as e:
            self.failed.emit(str(e))
        except Exception as e:          # noqa: BLE001 — que no tumbe la app
            self.failed.emit(f"{type(e).__name__}: {e}")


class UpdateDialog(QDialog):
    """Enseña la versión nueva y, si se acepta, la instala y reinicia la app."""
    skipped = Signal(str)

    def __init__(self, win, info: dict):
        super().__init__(win)
        self.win, self.info = win, info
        self.worker = None
        self.proc = None
        self.setWindowTitle("Actualizar Local AI Manager")
        self.resize(640, 520)
        lay = QVBoxLayout(self)
        head = QLabel(f"<b>Hay una versión nueva: {info['version']}</b> "
                      f"(tienes la {APP_VERSION}).<br><small>De github.com/{info['repo']}, "
                      f"etiqueta {info['tag']}.</small>")
        lay.addWidget(head)
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setPlainText(info.get("notes") or "(El CHANGELOG no dice qué cambia.)")
        lay.addWidget(self.text, 1)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        self.buttons = QDialogButtonBox()
        self.go_btn = QPushButton("Actualizar y reiniciar")
        self.skip_btn = QPushButton("Saltar esta versión")
        self.later_btn = QPushButton("Ahora no")
        for b, role in ((self.go_btn, QDialogButtonBox.AcceptRole),
                        (self.skip_btn, QDialogButtonBox.DestructiveRole),
                        (self.later_btn, QDialogButtonBox.RejectRole)):
            self.buttons.addButton(b, role)
        self.go_btn.clicked.connect(self.start)
        self.skip_btn.clicked.connect(self._skip)
        self.later_btn.clicked.connect(self.reject)
        lay.addWidget(self.buttons)
        if installed_app():
            self.hint.setText("Se descarga el código de esa versión, se ejecuta su instalador "
                              "(sin preguntas: no toca paquetes del sistema ni la voz) y se "
                              "vuelve a abrir la app. Tus modelos, configuración e historial "
                              "se quedan como están.")
        else:
            self.go_btn.setEnabled(False)
            self.hint.setText("Estás ejecutando la app desde una carpeta que no es la "
                              "instalada (el repo o un zip): actualiza con git pull o con el "
                              "install.sh de la versión nueva.")

    def _skip(self):
        self.skipped.emit(self.info["version"])
        self.reject()

    def _log(self, line: str):
        self.text.moveCursor(QTextCursor.End)
        self.text.insertPlainText(line if line.endswith("\n") else line + "\n")
        self.text.moveCursor(QTextCursor.End)

    def start(self):
        if self.win.proc.state() != QProcess.NotRunning:
            r = QMessageBox.question(self, "Actualizar", "El servidor está en marcha: se parará "
                                     "para actualizar. ¿Seguir?")
            if r != QMessageBox.Yes:
                return
        for b in (self.go_btn, self.skip_btn, self.later_btn):
            b.setEnabled(False)
        self.text.clear()
        mono = QFont("monospace")
        mono.setStyleHint(QFont.Monospace)
        mono.setPointSize(9)
        self.text.setFont(mono)
        self.worker = Worker(nm_update.stage, self.info, STAGE_DIR, with_progress=True)
        self.worker.step.connect(self._log)
        self.worker.done.connect(self._install)
        self.worker.failed.connect(self._fail)
        self.worker.start()

    def _install(self, src):
        self._log(f"→ Ejecutando el instalador de la {self.info['version']}…")
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(
            lambda: self._log(bytes(self.proc.readAllStandardOutput())
                              .decode("utf-8", "replace").rstrip("\n")))
        self.proc.finished.connect(self._installed)
        cmd = nm_update.installer_command(src)
        self.proc.setWorkingDirectory(str(src))
        self.proc.start(cmd[0], cmd[1:])

    def _installed(self, code, _status):
        if code != 0:
            return self._fail(f"El instalador terminó con el código {code}: la app instalada "
                              "puede haber quedado a medias. Vuelve a intentarlo o ejecuta "
                              "install.sh desde el zip de la versión.")
        self._log("✓ Instalada. Reiniciando…")
        self.win.restart_app()

    def _fail(self, msg: str):
        self._log(f"✗ {msg}")
        self.later_btn.setText("Cerrar")
        self.later_btn.setEnabled(True)
        self.go_btn.setEnabled(installed_app())
