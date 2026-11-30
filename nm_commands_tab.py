"""
Pestaña Órdenes: órdenes rápidas estilo Siri (abrir apps y webs, música, volumen).

- Camino rápido por reglas (nm_commands) y, si no encaja y el servidor está listo,
  el modelo elige una acción de una lista cerrada.
- Memoria corta: recuerda las últimas órdenes unos minutos («otra vez», «ciérrala»,
  «y ahora divídelo entre dos»). 🧹 la borra.
- Voz: el botón 🎤, manos libres (🎧) y el atajo de voz (desde Servidor u Órdenes)
  mandan lo dicho aquí. Desde las pestañas de asistente, lo que es claramente una orden
  se ejecuta al momento y lo demás va al asistente.
- Temporizadores y recordatorios: se comprueban cada segundo; al vencer, línea ⏰ en el
  chat, notificación del escritorio, sonido y (si se pidieron hablando o con «Leer
  siempre») en voz alta. Se guardan en timers.json: lo que vence con la app cerrada se
  avisa al abrirla.
- `local-ai-manager --do "pon YouTube Music"` para atajos de teclado.
"""
import html
import json
import shutil
import time
import urllib.error

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
                               QTextBrowser, QVBoxLayout, QWidget)

import nm_common
from nm_common import save_config
from nm_commands import CommandEngine, looks_like_file
from nm_timers import TimerStore, fmt_left


TOOLS_HINT = {"wmctrl": "traer ventanas al frente y cerrarlas",
              "playerctl": "pausar, reanudar y cambiar de canción"}


def timers_path():
    """Junto a config.json: con la configuración se conserva o se borra al desinstalar."""
    return nm_common.CONFIG_PATH.parent / "timers.json"


def missing_tools() -> list[str]:
    return [t for t in TOOLS_HINT if shutil.which(t) is None]


class ModelWorker(QThread):
    done = Signal(object, str)            # Action | None, error

    def __init__(self, engine, text, url, sampling, history=None, parent=None):
        super().__init__(parent)
        self.engine, self.text, self.url, self.sampling = engine, text, url, sampling
        self.history = history or []           # copia: la memoria sigue en el hilo de la UI

    def run(self):
        try:
            self.done.emit(self.engine.plan_with_model(self.text, self.url, self.sampling,
                                                       history=self.history), "")
        except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
            self.done.emit(None, str(e))


class SitesDialog(QDialog):
    def __init__(self, sites: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sitios propios")
        self.resize(620, 420)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            "Sitios que se suman a los de serie (JSON). Ejemplo:<br><code>"
            "{\"sketchfab\": {\"name\": \"Sketchfab\", \"url\": \"https://sketchfab.com\", "
            "\"search\": \"https://sketchfab.com/search?q={q}\", "
            "\"aliases\": [\"sketchfab\"]}}</code><br>Solo se aceptan direcciones https/http."))
        self.edit = QPlainTextEdit(json.dumps(sites, indent=2, ensure_ascii=False))
        lay.addWidget(self.edit, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.value = sites

    def _ok(self):
        try:
            v = json.loads(self.edit.toPlainText() or "{}")
            if not isinstance(v, dict):
                raise ValueError("tiene que ser un objeto {…}")
        except (json.JSONDecodeError, ValueError) as e:
            QMessageBox.warning(self, "Sitios", f"JSON no válido: {e}")
            return
        self.value = v
        self.accept()


class CommandsTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.cfg = win.cfg
        self.engine = CommandEngine(self.cfg, timers=TimerStore(timers_path()))
        self.worker = None
        self._pending_voice = False
        self._pending_speaker = None
        self._pending_text = ""
        self._started = time.time()        # lo vencido antes: la app estaba cerrada
        self._build_ui()
        self.refresh_info()
        self.timer_clock = QTimer(self)
        self.timer_clock.setInterval(1000)
        self.timer_clock.timeout.connect(self.check_timers)
        self.timer_clock.start()
        QTimer.singleShot(0, self.check_timers)

    # ------------------------------------------------------------ UI
    def _build_ui(self):
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.enabled_chk = QCheckBox("⚡ Órdenes rápidas", checked=self.enabled)
        self.enabled_chk.setToolTip(
            "Activadas: en las pestañas de asistente, lo que es claramente una orden\n"
            "(«abre la calculadora», «pon YouTube Music», «pausa la música») se ejecuta\n"
            "al momento en vez de ir al modelo.")
        self.enabled_chk.toggled.connect(self._toggle)
        self.info = QLabel()
        self.info.setStyleSheet("color:#888")
        sites_btn = QPushButton("Sitios…")
        sites_btn.clicked.connect(self._edit_sites)
        reload_btn = QPushButton("⟳ Apps")
        reload_btn.setToolTip("Volver a leer las apps instaladas y el navegador por defecto")
        reload_btn.clicked.connect(lambda: self.refresh_info(force=True))
        self.forget_btn = QPushButton("🧹")
        self.forget_btn.setToolTip(
            "Olvidar las órdenes anteriores.\nSe recuerdan las últimas para entender «otra "
            "vez», «ciérrala» o «y ahora divídelo entre dos»;\nsolo mientras la app está "
            "abierta y se olvidan solas tras unos minutos sin hablar.")
        self.forget_btn.clicked.connect(self.forget)
        top.addWidget(self.enabled_chk)
        top.addWidget(self.info, 1)
        top.addWidget(self.forget_btn)
        top.addWidget(sites_btn)
        top.addWidget(reload_btn)
        lay.addLayout(top)
        trow = QHBoxLayout()
        self.timers_lbl = QLabel()
        self.timers_lbl.setToolTip("Temporizadores y recordatorios pendientes.\n«¿Cuánto "
                                   "queda?», «cancela el temporizador», «cancela todos».")
        self.timers_cancel = QPushButton("⏹ Cancelar todos")
        self.timers_cancel.clicked.connect(self._cancel_all)
        trow.addWidget(self.timers_lbl, 1)
        trow.addWidget(self.timers_cancel)
        lay.addLayout(trow)
        self.warn = QLabel()
        self.warn.setStyleSheet("color:#d9a400")
        self.warn.setWordWrap(True)
        lay.addWidget(self.warn)

        self.log = QTextBrowser()
        self.log.setOpenExternalLinks(False)
        self.log.setHtml(
            "<p style='color:#888'><i>Ejemplos: «abre la calculadora», «abre el editor de "
            "texto», «pon YouTube Music», «busca lofi en YouTube Music», «ponme música de "
            "Queen», «pausa la música», «siguiente canción», «sube el volumen», «volumen al "
            "30», «cierra la calculadora», «abre github punto com», «abre Descargas», «pon un "
            "temporizador de 10 minutos», «recuérdame en media hora sacar la pizza», "
            "«despiértame mañana a las 7», «¿cuánto queda?».<br>Si no es una orden que "
            "conozca y el servidor está listo, decide el modelo (solo entre estas acciones)."
            "<br>Se acuerda de las últimas órdenes: «otra vez», «ciérrala», «repite la "
            "canción»."
            "</i></p>")
        lay.addWidget(self.log, 1)
        self.voice_status = QLabel("")
        self.voice_status.setStyleSheet("color:#888")
        lay.addWidget(self.voice_status)

        row = QHBoxLayout()
        self.talk_btn = QPushButton("🎤")
        self.talk_btn.setToolTip("Mantén pulsado mientras hablas (la voz se configura en la "
                                 "pestaña Voz)")
        self.talk_btn.pressed.connect(lambda: self.win.assistant.start_talk(target="commands"))
        self.talk_btn.released.connect(self.win.assistant.stop_talk)
        self.hf_btn = QPushButton("🎧", checkable=True)
        self.hf_btn.setToolTip("Manos libres: di las órdenes sin pulsar nada («pausa la "
                               "música», «sube el volumen»…).\nSensibilidad y pausa para "
                               "enviar: pestaña Voz")
        self.hf_btn.toggled.connect(
            lambda on: self.win.assistant.start_handsfree("commands") if on
            else self.win.assistant.stop_handsfree())
        self.input = QLineEdit(placeholderText="Escribe una orden y pulsa Intro…")
        self.input.returnPressed.connect(self._send)
        send = QPushButton("Ejecutar")
        send.clicked.connect(self._send)
        row.addWidget(self.talk_btn)
        row.addWidget(self.hf_btn)
        row.addWidget(self.input, 1)
        row.addWidget(send)
        lay.addLayout(row)

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.setdefault("commands", {}).get("enabled", True))

    def _toggle(self, on: bool):
        self.cfg["commands"]["enabled"] = on
        save_config(self.cfg)

    def refresh_info(self, force: bool = False):
        self.engine.index.load(force=force)
        br = self.engine.default_app("browser")
        self.info.setText(f"Navegador por defecto: {br.name if br else '— (se usará xdg-open)'}"
                          f" · {len(self.engine.index.apps)} apps")
        miss = missing_tools()
        self.warn.setText("Para " + " y ".join(TOOLS_HINT[t] for t in miss) +
                          " hace falta: sudo apt install " + " ".join(miss) if miss else "")
        self.warn.setVisible(bool(miss))
        talk = getattr(self.win.assistant, "talk_btn", None)
        self.talk_btn.setEnabled(bool(talk and talk.isEnabled()))
        self.hf_btn.setEnabled(bool(talk and talk.isEnabled()))

    # ------------------------------------------------------------ temporizadores
    def check_timers(self):
        """Avisa de lo que ha vencido y pone al día la cuenta atrás."""
        store = self.engine.timers
        now = time.time()
        for t in store.pop_due(now):
            late = t.due < self._started - 5      # con el equipo en suspensión, sí suena
            msg = self.engine.ring(t, late)
            self._line("⏰", msg, "#d9a400" if late else "")
            if not late:
                self._say(msg, t.voice)
        self.update_timers_label(now)

    def update_timers_label(self, now: float | None = None):
        pending = self.engine.timers.pending()
        self.timers_lbl.setVisible(bool(pending))
        self.timers_cancel.setVisible(bool(pending))
        if not pending:
            return
        now = time.time() if now is None else now
        parts = []
        for t in pending[:4]:
            name = t.label or ("temporizador" if t.seconds else "alarma")
            left = t.due - now
            when = fmt_left(left) if left < 24 * 3600 else time.strftime(
                "%d/%m %H:%M", time.localtime(t.due))
            parts.append(f"{name} {when}")
        more = f" · y {len(pending) - 4} más" if len(pending) > 4 else ""
        self.timers_lbl.setText("⏳ " + " · ".join(parts) + more)

    def _cancel_all(self):
        pending = self.engine.timers.pending()
        if pending:
            self.engine.timers.remove(pending)
            self._line("⏹", f"Cancelados {len(pending)} temporizadores y recordatorios."
                       if len(pending) > 1 else f"Cancelado: {pending[0].title()}.", "#888")
        self.update_timers_label()

    def forget(self):
        self.engine.memory.clear()
        self._line("🧹", "Olvido las órdenes anteriores.", "#888")

    def _edit_sites(self):
        d = SitesDialog(self.cfg["commands"].get("sites", {}), self)
        if d.exec():
            self.cfg["commands"]["sites"] = d.value
            save_config(self.cfg)

    def _line(self, who: str, text: str, color: str = ""):
        t = html.escape(text)
        style = f" style='color:{color}'" if color else ""
        self.log.append(f"<p{style}><b>{who}</b> {t}</p>")
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def _send(self):
        text = self.input.text().strip()
        if text:
            self.input.clear()
            self.run(text)

    # ------------------------------------------------------------ ejecutar
    def _say(self, text: str, voice: bool, speaker=None):
        from nm_assistant import speak_mode, wants_speech
        if not wants_speech(speak_mode(self.cfg.get("voice", {})), voice):
            return
        sp = speaker() if callable(speaker) else speaker
        if sp is None:
            sp = self.win.assistant._ensure_speaker()
        if sp:
            sp.say(text)

    def _do(self, action, voice: bool, speaker=None, text: str = "") -> str:
        if action.kind == "blender":
            self.win.blender_assistant.open_blender()
            msg = "Abriendo Blender."
            ok = True
        else:
            action.voice = voice
            r = self.engine.execute(action)
            msg, ok = r.message, r.ok
            if action.kind in ("timer", "timers"):
                self.update_timers_label()
        tag = {"model": " (modelo)", "memory": " (lo de antes)"}.get(action.source, "")
        if action.kind == "reply":                   # respuesta del modelo: no es un error
            self._line("💬", msg + tag)
        else:
            self._line("⚡" if ok else "⚠", msg + tag, "" if ok else "#d73a49")
        if text:
            self.engine.memory.add(text, action, msg, ok)
        self._say(msg, voice, speaker)
        return msg

    def run(self, text: str, voice: bool = False, speaker=None):
        """Orden completa: reglas y, si no encaja, el modelo."""
        self._line("🎤 Tú:" if voice else "Tú:", text)
        if not self.enabled:
            self._line("⚠", "Las órdenes rápidas están desactivadas.", "#d73a49")
            return
        action = self.engine.plan_followup(text) or self.engine.plan(text)
        if action:
            self._do(action, voice, speaker, text)
            return
        if looks_like_file(text):
            self._line("⚠", "Eso parece un archivo: pídeselo al asistente de archivos.",
                       "#d73a49")
            return
        if not self.win.server_ready():
            msg = ("No es una orden que conozca. Con el servidor arrancado, el modelo puede "
                   "interpretar órdenes más libres.")
            self._line("⚠", msg, "#d73a49")
            self._say("No te he entendido.", voice, speaker)
            return
        if self.worker and self.worker.isRunning():
            return
        self._line("…", "Lo interpreta el modelo…", "#888")
        self._pending_voice, self._pending_speaker, self._pending_text = voice, speaker, text
        self.worker = ModelWorker(self.engine, text, self.win.api_url() + "/chat/completions",
                                  self.win.sampling_params(False),
                                  self.engine.memory.messages(), self)
        self.worker.done.connect(self._model_done)
        self.worker.start()

    def _model_done(self, action, err: str):
        voice, speaker = self._pending_voice, self._pending_speaker
        if err or action is None:
            self._line("⚠", f"El modelo no ha respondido: {err}", "#d73a49")
            return
        self._do(action, voice, speaker, self._pending_text)

    def try_fast(self, text: str, voice: bool = False, speaker=None) -> str | None:
        """Para las pestañas de asistente: si es claramente una orden, la ejecuta y devuelve
        el mensaje; si no, None y el texto sigue hacia el asistente."""
        if not self.enabled:
            return None
        action = self.engine.plan(text)
        if not action or (action.kind == "search" and not action.explicit):
            return None
        self._line("🎤 Tú:" if voice else "Tú:", text)
        return self._do(action, voice, speaker, text)
