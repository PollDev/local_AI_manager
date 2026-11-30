"""
Voz del asistente: pulsar para hablar.

micrófono (QAudioSource) → Whisper (faster-whisper, CPU) → texto
texto en streaming → frases → Piper (CPU) → altavoces (QAudioSink)

Todo local. STT y TTS van en CPU para dejar la VRAM al modelo de texto.
"""
import os
import queue
import re
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QAudioSource, QMediaDevices

from nm_common import expand

try:
    import numpy as np
except ImportError:          # numpy llega con faster-whisper / piper-tts
    np = None

STT_RATE = 16000
MAX_RECORD_SECONDS = 90
THINK_RE = re.compile(r"<think>.*?</think>", re.S)


def voice_deps_missing() -> list[str]:
    missing = []
    for mod, pkg in (("numpy", "numpy"), ("faster_whisper", "faster-whisper"),
                     ("piper", "piper-tts")):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    return missing


_AUDIO_PROBE = """
from PySide6.QtCore import QCoreApplication
from PySide6.QtMultimedia import QMediaDevices
app = QCoreApplication([])
i = QMediaDevices.defaultAudioInput(); o = QMediaDevices.defaultAudioOutput()
print("ok", int(not i.isNull()), int(not o.isNull()))
"""
_audio_state = None


def audio_check() -> tuple[bool, str]:
    """Comprueba el audio de Qt en un proceso aparte (si falla, no tumba la app)."""
    global _audio_state
    if _audio_state is None:
        try:
            p = subprocess.run([sys.executable, "-c", _AUDIO_PROBE], capture_output=True,
                               text=True, timeout=10,
                               env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
            parts = p.stdout.split()
            if p.returncode != 0 or not parts or parts[0] != "ok":
                _audio_state = (False, "El sistema de audio no responde (Qt Multimedia "
                                       f"falló con código {p.returncode}).")
            elif parts[1] == "0":
                _audio_state = (False, "No se encuentra ningún micrófono.")
            elif parts[2] == "0":
                _audio_state = (False, "No se encuentra ninguna salida de audio.")
            else:
                _audio_state = (True, "")
        except (OSError, subprocess.SubprocessError) as e:
            _audio_state = (False, f"No se pudo comprobar el audio: {e}")
    return _audio_state


def voice_dir(cfg) -> Path:
    return Path(expand(cfg["models_dir"])) / "voz"


def find_stt_models(cfg) -> list[Path]:
    d = voice_dir(cfg)
    return sorted(p for p in d.glob("whisper-*") if (p / "model.bin").is_file()) if d.is_dir() else []


def find_tts_voices(cfg) -> list[Path]:
    d = voice_dir(cfg) / "piper"
    return sorted(p for p in d.glob("*.onnx") if p.with_suffix(".onnx.json").is_file()) \
        if d.is_dir() else []


# ============================================================ texto → voz
TABLE_NOTICE = "Te dejo una tabla en el chat."
EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]+")


def clean_for_speech(text: str) -> str:
    t = re.sub(r"```.*?```", " Te dejo el código en el chat. ", text, flags=re.S)
    t = re.sub(r"(?m)^\s*\|.*\|\s*$", " ", t)                   # filas de tabla sueltas
    t = EMOJI_RE.sub(" ", t).replace("|", " ")
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)              # [texto](url)
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"~?/(?:[\w.\-]+/)+([\w.\-]+)/?", r"\1", t)     # rutas → último nombre
    t = re.sub(r"(?m)^\s*(?:#+|>|[-*•]|\d+[.)])\s+", "", t)     # títulos, viñetas
    t = t.replace("**", "").replace("*", "").replace("_", " ")
    t = re.sub(r"\s+", " ", t).strip()
    return t


class SentenceSplitter:
    """Agrupa los trozos que llegan en streaming en frases completas."""
    END = re.compile(r"[.!?…:;]+[\"»)\]]*\s+|\n+")
    MIN = 25        # no mandar frases muy cortas sueltas: suenan entrecortadas

    def __init__(self):
        self.buf = ""
        self.in_table = False

    def _table(self, sentences: list[str]) -> list[str]:
        """Las filas de una tabla Markdown se sustituyen por un único aviso."""
        out = []
        for s in sentences:
            if s.startswith("|") or (self.in_table and s.endswith("|")):
                if not self.in_table:
                    out.append(TABLE_NOTICE)
                self.in_table = True
            else:
                self.in_table = False
                out.append(s)
        return out

    def feed(self, piece: str) -> list[str]:
        self.buf += piece
        if "<think>" in self.buf:
            if "</think>" not in self.buf:
                return []
            self.buf = THINK_RE.sub("", self.buf)
        if self.buf.count("```") % 2 == 1:      # bloque de código sin cerrar: esperar
            return []
        self.buf = re.sub(r"```.*?```", " Te dejo el código en el chat.\n", self.buf, flags=re.S)
        out, start = [], 0
        for m in self.END.finditer(self.buf):
            if m.end() - start >= self.MIN or "\n" in m.group(0):
                s = self.buf[start:m.end()].strip()
                if s:
                    out.append(s)
                start = m.end()
        self.buf = self.buf[start:]
        return self._table(out)

    def flush(self) -> list[str]:
        s = THINK_RE.sub("", self.buf).strip()
        self.buf = ""
        out = self._table([s] if s else [])
        self.in_table = False
        return out


# ============================================================== grabación
def pcm_to_float16k(data: bytes, fmt: QAudioFormat):
    """Bytes PCM en el formato del micrófono → float32 mono 16 kHz."""
    sf, ch, sr = fmt.sampleFormat(), max(1, fmt.channelCount()), fmt.sampleRate()
    if sf == QAudioFormat.Int16:
        a = np.frombuffer(data, np.int16).astype(np.float32) / 32768.0
    elif sf == QAudioFormat.Int32:
        a = np.frombuffer(data, np.int32).astype(np.float32) / 2147483648.0
    elif sf == QAudioFormat.Float:
        a = np.frombuffer(data, np.float32).copy()
    elif sf == QAudioFormat.UInt8:
        a = (np.frombuffer(data, np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"Formato de audio no soportado: {sf}")
    a = a[: len(a) // ch * ch].reshape(-1, ch).mean(axis=1)
    if sr != STT_RATE and len(a):
        n = int(len(a) * STT_RATE / sr)
        a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a)
    return a.astype(np.float32)


class Recorder(QObject):
    level = Signal(float)          # 0..1 para el medidor
    error = Signal(str)
    chunk = Signal(object)         # modo continuo: audio float32 16 kHz según llega

    def __init__(self, parent=None):
        super().__init__(parent)
        self.source = None
        self.dev = None
        self.buf = bytearray()
        self.fmt = None
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(lambda: self.error.emit("Grabación demasiado larga"))
        self.stream = False
        self._rest = b""

    @property
    def active(self) -> bool:
        return self.source is not None

    def start(self, stream: bool = False) -> bool:
        """stream=True: no acumula; emite chunk() con cada trozo (manos libres)."""
        device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            self.error.emit("No se encuentra ningún micrófono.")
            return False
        fmt = QAudioFormat()
        fmt.setSampleRate(STT_RATE)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.Int16)
        if not device.isFormatSupported(fmt):
            fmt = device.preferredFormat()
        self.fmt = fmt
        self.buf = bytearray()
        self.source = QAudioSource(device, fmt, self)
        self.dev = self.source.start()
        if self.dev is None:
            self.error.emit("No se pudo abrir el micrófono.")
            self.source = None
            return False
        self.dev.readyRead.connect(self._read)
        self.stream, self._rest = stream, b""
        if not stream:
            self.timer.start(MAX_RECORD_SECONDS * 1000)
        return True

    def _read(self):
        if not self.dev:
            return
        chunk = bytes(self.dev.readAll())
        if self.stream:
            data = self._rest + chunk
            n = len(data) // max(1, self.fmt.bytesPerFrame()) * max(1, self.fmt.bytesPerFrame())
            self._rest = data[n:]
            if n and np is not None:
                self.chunk.emit(pcm_to_float16k(data[:n], self.fmt))
        else:
            self.buf += chunk
        if np is not None and chunk and self.fmt.sampleFormat() == QAudioFormat.Int16:
            a = np.frombuffer(chunk[: len(chunk) // 2 * 2], np.int16)
            if len(a):
                self.level.emit(min(1.0, float(np.sqrt(np.mean((a / 32768.0) ** 2))) * 6))

    def stop(self):
        """Para y devuelve el audio como float32 16 kHz (o None)."""
        self.timer.stop()
        if not self.source:
            return None
        self._read()
        self.source.stop()
        self.source.deleteLater()
        self.source = self.dev = None
        self.level.emit(0.0)
        if np is None or len(self.buf) == 0:
            return None
        return pcm_to_float16k(bytes(self.buf), self.fmt)


# ============================================================ transcribir
_STT_CACHE = {}


class SttWorker(QThread):
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, model_dir: str, audio, parent=None):
        super().__init__(parent)
        self.model_dir = model_dir
        self.audio = audio

    def run(self):
        try:
            from faster_whisper import WhisperModel  # pyright: ignore[reportMissingImports]
            model = _STT_CACHE.get(self.model_dir)
            if model is None:
                model = WhisperModel(self.model_dir, device="cpu", compute_type="int8",
                                     local_files_only=True)
                _STT_CACHE.clear()
                _STT_CACHE[self.model_dir] = model
            segments, _info = model.transcribe(
                self.audio, language="es", beam_size=1, vad_filter=True,
                condition_on_previous_text=False,
                initial_prompt="Conversación en español de España sobre archivos, carpetas, "
                               "scripts y Blender.")
            self.done.emit(" ".join(s.text.strip() for s in segments).strip())
        except Exception as e:                     # noqa: BLE001
            self.failed.emit(f"Transcripción: {type(e).__name__}: {e}")


# ============================================================== sintetizar
class TtsThread(QThread):
    """Hilo persistente: recibe frases, devuelve audio int16."""
    audio = Signal(int, bytes, int)       # generación, pcm int16 mono, sample rate
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.q = queue.Queue()
        self.voice_path = None
        self._voice = None
        self._loaded = None
        self.running = True

    def say(self, gen: int, text: str):
        self.q.put((gen, text))

    def clear(self):
        try:
            while True:
                self.q.get_nowait()
        except queue.Empty:
            pass

    def shutdown(self):
        self.running = False
        self.q.put(None)
        self.wait(2000)

    def run(self):
        while self.running:
            item = self.q.get()
            if item is None:
                break
            gen, text = item
            try:
                if self._voice is None or self._loaded != self.voice_path:
                    from piper import PiperVoice  # pyright: ignore[reportMissingImports]
                    self._voice = PiperVoice.load(self.voice_path)
                    self._loaded = self.voice_path
                pcm = bytearray()
                rate = 22050
                for chunk in self._voice.synthesize(text):
                    pcm += chunk.audio_int16_bytes
                    rate = chunk.sample_rate
                if pcm:
                    self.audio.emit(gen, bytes(pcm), rate)
            except Exception as e:                 # noqa: BLE001
                self.failed.emit(f"Voz: {type(e).__name__}: {e}")


# ============================================================ reproducción
class Player(QObject):
    """Reproduce PCM int16 mono en cola, en modo push."""
    finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.sink = None
        self.io = None
        self.rate = None
        self.pending = bytearray()
        self.timer = QTimer(self, interval=20)
        self.timer.timeout.connect(self._pump)

    @property
    def playing(self) -> bool:
        return self.timer.isActive()

    def feed(self, pcm: bytes, rate: int):
        if self.sink is None or rate != self.rate:
            self._close()
            fmt = QAudioFormat()
            fmt.setSampleRate(rate)
            fmt.setChannelCount(1)
            fmt.setSampleFormat(QAudioFormat.Int16)
            self.sink = QAudioSink(QMediaDevices.defaultAudioOutput(), fmt, self)
            self.sink.setBufferSize(rate)          # ~0,5 s
            self.io = self.sink.start()
            self.rate = rate
        self.pending += pcm
        if not self.timer.isActive():
            self.timer.start()

    def _pump(self):
        if not self.sink or not self.io:
            self.timer.stop()
            return
        free = self.sink.bytesFree()
        if self.pending and free > 0:
            n = min(free, len(self.pending))
            written = self.io.write(bytes(self.pending[:n]))
            if written > 0:
                del self.pending[:written]
        if not self.pending and self.sink.bytesFree() >= self.sink.bufferSize():
            self.timer.stop()
            self.finished.emit()

    def stop(self):
        self.pending.clear()
        self.timer.stop()
        self._close()

    def _close(self):
        if self.sink:
            self.sink.stop()
            self.sink.deleteLater()
        self.sink = self.io = None
        self.rate = None


class Speaker(QObject):
    """Frases → TTS → reproducción, con 'callar' inmediato."""
    stateChanged = Signal(bool)          # hablando sí/no
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.gen = 0
        self.outstanding = 0
        self.tts = TtsThread(self)
        self.tts.audio.connect(self._on_audio)
        self.tts.failed.connect(self._on_fail)
        self.player = Player(self)
        self.player.finished.connect(self._check_idle)
        self.tts.start()

    def set_voice(self, path: str):
        self.tts.voice_path = path

    def say(self, text: str):
        text = clean_for_speech(text)
        if not text or not self.tts.voice_path:
            return
        self.outstanding += 1
        if self.outstanding == 1 and not self.player.playing:
            self.stateChanged.emit(True)
        self.tts.say(self.gen, text)

    def stop(self):
        self.gen += 1
        self.tts.clear()
        self.player.stop()
        if self.outstanding:
            self.outstanding = 0
            self.stateChanged.emit(False)

    def _on_audio(self, gen: int, pcm: bytes, rate: int):
        if gen != self.gen:
            return
        self.outstanding = max(0, self.outstanding - 1)
        self.player.feed(pcm, rate)

    def _on_fail(self, msg: str):
        self.outstanding = max(0, self.outstanding - 1)
        self.failed.emit(msg)
        self._check_idle()

    def _check_idle(self):
        if self.outstanding == 0 and not self.player.playing:
            self.stateChanged.emit(False)

    def shutdown(self):
        self.stop()
        self.tts.shutdown()
