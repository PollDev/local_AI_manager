"""
Pestaña Voz: toda la configuración de la voz en un sitio (transcripción, voz de lectura,
cuándo leer, atajo de teclado) con pruebas de micrófono y de voz, y el estado de lo que
falta. Los asistentes solo tienen lo de usarla: 🎤, el nivel y «Callar».
"""
import subprocess
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QKeySequenceEdit,
                               QLabel, QLineEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget)

import nm_vad
from nm_assistant import SPEAK_MODES, speak_mode
from nm_common import save_config
from nm_voice import (Recorder, Speaker, SttWorker, audio_check, find_stt_models,
                      find_tts_voices, voice_deps_missing, voice_dir)

SAMPLE = "Hola, así suena esta voz. ¿Te gusta cómo leo las respuestas?"
OK, BAD = "color:#2a9d4b", "color:#d73a49"


def voice_label(p: Path, kind: str) -> str:
    return p.name.removeprefix("whisper-") if kind == "stt" else \
        p.stem.replace("es_ES-", "").replace("-medium", "")


class VoiceTab(QWidget):
    changed = Signal()          # la configuración de voz ha cambiado

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.cfg = win.cfg
        self.cfg.setdefault("voice", {"stt": "", "tts": ""})
        self.speaker = None
        self.stt_worker = None
        lay = QVBoxLayout(self)

        # ------------------------------------------------ estado
        box = QGroupBox("Estado")
        form = QFormLayout(box)
        self.deps_label = QLabel()
        self.audio_label = QLabel()
        self.models_label = QLabel()
        for w in (self.deps_label, self.audio_label, self.models_label):
            w.setWordWrap(True)
        form.addRow("Programas:", self.deps_label)
        form.addRow("Audio:", self.audio_label)
        form.addRow("Modelos:", self.models_label)
        btns = QHBoxLayout()
        dl = QPushButton("⬇ Descargar modelos de voz…")
        dl.clicked.connect(self.win.open_downloads)
        folder = QPushButton("📁 Carpeta de voces")
        folder.setToolTip("Pon aquí tus voces de Piper (.onnx con su .onnx.json), "
                          "en la subcarpeta «piper»")
        folder.clicked.connect(self._open_folder)
        refresh = QPushButton("↻ Actualizar")
        refresh.clicked.connect(self.refresh)
        for b in (dl, folder, refresh):
            btns.addWidget(b)
        btns.addStretch(1)
        form.addRow(btns)
        lay.addWidget(box)

        # ------------------------------------------------ escuchar
        box = QGroupBox("Escuchar (transcripción con Whisper)")
        form = QFormLayout(box)
        self.stt_combo = QComboBox(toolTip="Modelo de transcripción (en CPU)")
        self.stt_combo.currentIndexChanged.connect(self._save)
        form.addRow("Modelo:", self.stt_combo)
        row = QHBoxLayout()
        self.mic_btn = QPushButton("🎤 Mantén para probar el micrófono")
        self.mic_btn.pressed.connect(self._mic_start)
        self.mic_btn.released.connect(self._mic_stop)
        self.mic_level = QProgressBar(textVisible=False, maximum=100)
        self.mic_level.setFixedHeight(10)
        row.addWidget(self.mic_btn)
        row.addWidget(self.mic_level, 1)
        form.addRow(row)
        self.mic_result = QLabel("")
        self.mic_result.setWordWrap(True)
        form.addRow("Has dicho:", self.mic_result)
        lay.addWidget(box)
        self.recorder = Recorder(self)
        self.recorder.level.connect(lambda v: self.mic_level.setValue(int(v * 100)))
        self.recorder.error.connect(lambda m: self._mic_text(f"⚠ {m}", BAD))

        # ------------------------------------------------ hablar
        box = QGroupBox("Hablar (lectura con Piper)")
        form = QFormLayout(box)
        self.tts_combo = QComboBox(toolTip="Voz de lectura (en CPU)")
        self.tts_combo.currentIndexChanged.connect(self._save)
        form.addRow("Voz:", self.tts_combo)
        self.speak_combo = QComboBox(toolTip="· Leer al hablar: solo si le has hablado por "
                                     "micrófono\n· Leer siempre: también cuando escribes")
        for k, v in SPEAK_MODES.items():
            self.speak_combo.addItem(v, k)
        self.speak_combo.setCurrentIndex(
            max(0, self.speak_combo.findData(speak_mode(self.cfg["voice"]))))
        self.speak_combo.currentIndexChanged.connect(self._save)
        form.addRow("Cuándo leer:", self.speak_combo)
        row = QHBoxLayout()
        self.play_btn = QPushButton("▶ Escuchar esta voz")
        self.play_btn.clicked.connect(self._play_sample)
        self.hush_btn = QPushButton("⏹ Callar")
        self.hush_btn.clicked.connect(self._hush)
        row.addWidget(self.play_btn)
        row.addWidget(self.hush_btn)
        row.addStretch(1)
        form.addRow(row)
        self.tts_status = QLabel("")
        form.addRow(self.tts_status)
        lay.addWidget(box)

        # ------------------------------------------------ manos libres
        box = QGroupBox("Manos libres")
        form = QFormLayout(box)
        info = QLabel("Con «🎧 Manos libres» en un asistente, escucha sin pulsar nada y envía "
                      "lo que dices cuando terminas de hablar. No escucha mientras el "
                      "asistente piensa o lee en voz alta.")
        info.setWordWrap(True)
        form.addRow(info)
        vcfg = self.cfg["voice"]
        self.hf_sens = QComboBox(toolTip="Baja: ignora más el ruido de fondo. Alta: capta una "
                                         "voz baja o lejana.")
        for k, t in (("low", "Baja (ambiente con ruido)"), ("normal", "Normal"),
                     ("high", "Alta (voz baja o micrófono lejos)")):
            self.hf_sens.addItem(t, k)
        self.hf_sens.setCurrentIndex(max(0, self.hf_sens.findData(
            vcfg.get("hf_sensitivity", "normal"))))
        self.hf_sens.currentIndexChanged.connect(self._save)
        form.addRow("Sensibilidad:", self.hf_sens)
        self.hf_pause = QComboBox(toolTip="Silencio que da la frase por terminada")
        for ms, t in ((600, "0,6 s (rápido)"), (800, "0,8 s"), (1200, "1,2 s"),
                      (1600, "1,6 s (con calma)")):
            self.hf_pause.addItem(t, ms)
        self.hf_pause.setCurrentIndex(max(0, self.hf_pause.findData(
            int(vcfg.get("hf_silence_ms") or 800))))
        self.hf_pause.currentIndexChanged.connect(self._save)
        form.addRow("Pausa para enviar:", self.hf_pause)
        self.vad_label = QLabel("")
        self.vad_label.setWordWrap(True)
        form.addRow("Detector de voz:", self.vad_label)
        lay.addWidget(box)

        # ------------------------------------------------ atajo
        box = QGroupBox("Atajo para hablar")
        form = QFormLayout(box)
        form.addRow(QLabel("Mientras mantengas pulsada la combinación, la app escucha; al "
                           "soltarla, transcribe. Funciona en cualquier aplicación mientras "
                           "Local AI Manager esté abierto (X11)."))
        row = QHBoxLayout()
        self.key_edit = QKeySequenceEdit(QKeySequence(self.win.hotkey_seq()))
        if hasattr(self.key_edit, "setMaximumSequenceLength"):
            self.key_edit.setMaximumSequenceLength(1)
        line = self.key_edit.findChild(QLineEdit)
        if line is not None:                     # Qt no trae su texto en español
            line.setPlaceholderText("Haz clic y pulsa la combinación…")
        self.key_edit.editingFinished.connect(self._key_edited)
        save = QPushButton("Guardar")
        save.clicked.connect(self.save_hotkey)
        clear = QPushButton("Quitar")
        clear.clicked.connect(self.clear_hotkey)
        row.addWidget(self.key_edit, 1)
        row.addWidget(save)
        row.addWidget(clear)
        form.addRow("Combinación:", row)
        self.key_status = QLabel("")
        self.key_status.setWordWrap(True)
        form.addRow(self.key_status)
        form.addRow(QLabel("<span style='color:#888'>En Wayland ninguna app puede tener un "
                           "atajo global: crea uno en el escritorio con "
                           "<code>local-ai-manager --talk</code>.</span>"))
        lay.addWidget(box)
        lay.addStretch(1)
        self.refresh()

    # ------------------------------------------------------------ estado y listas
    def refresh(self):
        vcfg = self.cfg["voice"]
        missing = voice_deps_missing()
        if missing:
            self.deps_label.setText("✗ Falta: <code>pip install " + " ".join(missing) +
                                    "</code> (o vuelve a ejecutar install.sh y acepta la voz)")
            self.deps_label.setStyleSheet(BAD)
        else:
            self.deps_label.setText("✓ faster-whisper y piper-tts instalados")
            self.deps_label.setStyleSheet(OK)
        ok, why = audio_check()
        self.audio_label.setText("✓ Micrófono y altavoces disponibles" if ok else f"✗ {why}")
        self.audio_label.setStyleSheet(OK if ok else BAD)
        stt, tts = find_stt_models(self.cfg), find_tts_voices(self.cfg)
        self.models_label.setText(
            f"{len(stt)} de transcripción, {len(tts)} {'voz' if len(tts) == 1 else 'voces'}"
            + ("" if stt and tts else " — descarga los que falten"))
        self.models_label.setStyleSheet(OK if stt and tts else BAD)
        for combo, items, key in ((self.stt_combo, stt, "stt"), (self.tts_combo, tts, "tts")):
            combo.blockSignals(True)
            combo.clear()
            for p in items:
                combo.addItem(voice_label(p, key), str(p))
            if not items:
                combo.addItem("—", None)
            combo.setCurrentIndex(max(0, combo.findData(vcfg.get(key))))
            combo.blockSignals(False)
        vad = nm_vad.load()
        if isinstance(vad, nm_vad.SileroVad):
            self.vad_label.setText(f"✓ Silero ({vad.kind}, el que trae faster-whisper)")
            self.vad_label.setStyleSheet(OK)
        else:
            self.vad_label.setText("Por energía: no encuentro Silero (viene con faster-whisper). "
                                   "Funciona, pero con ruido de fondo se equivoca más.")
            self.vad_label.setStyleSheet("color:#b08800")
        self.mic_btn.setEnabled(not missing and ok and bool(self.stt_combo.currentData()))
        self.play_btn.setEnabled(not missing and ok and bool(self.tts_combo.currentData()))
        self._save()

    def _save(self, *_):
        vcfg = self.cfg["voice"]
        vcfg.pop("speak", None)
        vcfg.update(speak_mode=self.speak_combo.currentData() or "voice",
                    stt=self.stt_combo.currentData() or "",
                    tts=self.tts_combo.currentData() or "",
                    hf_sensitivity=self.hf_sens.currentData() or "normal",
                    hf_silence_ms=int(self.hf_pause.currentData() or 800))
        save_config(self.cfg)
        if self.speaker:
            self.speaker.set_voice(vcfg["tts"])
        self.changed.emit()

    def _open_folder(self):
        d = voice_dir(self.cfg) / "piper"
        d.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["xdg-open", str(d)], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)

    # ------------------------------------------------------------ probar micrófono
    def _mic_text(self, text: str, style: str = ""):
        self.mic_result.setText(text)
        self.mic_result.setStyleSheet(style)

    def _mic_start(self):
        if self.recorder.active:
            return
        if self.recorder.start():
            self.mic_btn.setText("🔴 Escuchando…")
            self._mic_text("")

    def _mic_stop(self):
        if not self.recorder.active:
            return
        audio = self.recorder.stop()
        self.mic_btn.setText("🎤 Mantén para probar el micrófono")
        self.mic_level.setValue(0)
        if audio is None or len(audio) < 16000 * 0.4:
            self._mic_text("Demasiado corto: mantén pulsado mientras hablas.", BAD)
            return
        self._mic_text("Transcribiendo…")
        self.mic_btn.setEnabled(False)
        self.stt_worker = SttWorker(self.cfg["voice"]["stt"], audio, self)
        self.stt_worker.done.connect(lambda t: self._mic_text(t or "(nada)", ""))
        self.stt_worker.failed.connect(lambda m: self._mic_text(f"⚠ {m}", BAD))
        self.stt_worker.finished.connect(lambda: self.mic_btn.setEnabled(True))
        self.stt_worker.start()

    # ------------------------------------------------------------ probar voz
    def _play_sample(self):
        if self.speaker is None:
            self.speaker = Speaker(self)
            self.speaker.failed.connect(lambda m: (self.tts_status.setText(f"⚠ {m}"),
                                                   self.tts_status.setStyleSheet(BAD)))
        self.speaker.set_voice(self.cfg["voice"]["tts"])
        self.tts_status.setText("")
        self.speaker.say(SAMPLE)

    def _hush(self):
        if self.speaker:
            self.speaker.stop()
        for tab in (self.win.assistant, self.win.blender_assistant):
            tab.stop_speaking()

    # ------------------------------------------------------------ atajo
    def _key_status(self, text: str, style: str = ""):
        self.key_status.setText(text)
        self.key_status.setStyleSheet(style)

    def _key_edited(self):
        if self.key_edit.keySequence().toString(QKeySequence.PortableText) != \
                self.win.hotkey_seq():
            self._key_status("Pulsa «Guardar» para usar esta combinación.")

    def save_hotkey(self):
        seq = self.key_edit.keySequence().toString(QKeySequence.PortableText)
        old = self.win.hotkey_seq()
        voice = self.cfg["voice"]
        voice["hotkey"] = seq
        err = self.win.apply_hotkey()
        if err:
            voice["hotkey"] = old
            self.win.apply_hotkey()
            self._key_status(f"⚠ {err}", BAD)
            return False
        save_config(self.cfg)
        self._key_status(f"✓ Atajo activo: {seq}" if seq else "Sin atajo.", OK if seq else "")
        return True

    def clear_hotkey(self):
        self.key_edit.clear()
        return self.save_hotkey()

    def show_hotkey_state(self, err: str = ""):
        """Al abrir la app: si el atajo guardado no se ha podido usar, se dice aquí."""
        seq = self.win.hotkey_seq()
        if err:
            self._key_status(f"⚠ {seq}: {err}", BAD)
        elif seq and self.win.hotkey.active:
            self._key_status(f"✓ Atajo activo: {seq}", OK)

    def stop_test(self):
        """Antes de cambiar de pestaña o cerrar: nada se queda grabando ni hablando."""
        if self.recorder.active:
            self.recorder.stop()
        if self.speaker:
            self.speaker.stop()

    def shutdown(self):
        self.stop_test()
        if self.speaker:
            self.speaker.shutdown()
        if self.stt_worker and self.stt_worker.isRunning():
            self.stt_worker.wait(3000)
