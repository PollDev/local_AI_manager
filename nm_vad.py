"""
Detección de voz para el modo manos libres. Sin Qt.

- Silero VAD, el modelo ONNX que trae faster-whisper, usado en streaming: trozos de
  512 muestras (32 ms a 16 kHz) conservando su estado entre trozos. Se reconoce la versión
  del modelo por sus entradas (v6 de faster-whisper ≥ 1.1, v5 y v4 oficiales).
- Si no está (o no hay onnxruntime): detector por energía con un umbral de ruido que se
  adapta al ambiente.

Segmenter convierte la probabilidad de voz de cada trozo en frases: guarda un poco de audio
de antes (para no cortar el principio), descarta ruidos cortos, da la frase por terminada
tras una pausa y corta las demasiado largas.
"""
import glob
import os
from collections import deque

import numpy as np

RATE = 16000
FRAME = 512                          # 32 ms
FRAME_MS = FRAME * 1000 / RATE
SENSITIVITY = {"low": 0.7, "normal": 0.5, "high": 0.35}   # umbral para empezar


# ------------------------------------------------------------------ detectores
class SileroVad:
    name = "Silero"

    def __init__(self, session, kind: str):
        self.session, self.kind = session, kind
        self.reset()

    def reset(self):
        if self.kind == "v6":
            self.h = np.zeros((1, 1, 128), np.float32)
            self.c = np.zeros((1, 1, 128), np.float32)
        elif self.kind == "v5":
            self.state = np.zeros((2, 1, 128), np.float32)
        else:                                            # v4
            self.h = np.zeros((2, 1, 64), np.float32)
            self.c = np.zeros((2, 1, 64), np.float32)
        self.context = np.zeros(64, np.float32)

    def prob(self, frame: np.ndarray) -> float:
        frame = frame.astype(np.float32)
        if self.kind == "v6":
            x = np.concatenate([self.context, frame])[None, :]
            out, self.h, self.c = self.session.run(None, {"input": x, "h": self.h, "c": self.c})
        elif self.kind == "v5":
            x = np.concatenate([self.context, frame])[None, :]
            out, self.state = self.session.run(
                None, {"input": x, "state": self.state, "sr": np.array(RATE, np.int64)})
        else:
            out, self.h, self.c = self.session.run(
                None, {"input": frame[None, :], "sr": np.array(RATE, np.int64),
                       "h": self.h, "c": self.c})
        self.context = frame[-64:]
        return float(np.asarray(out).reshape(-1)[-1])


class EnergyVad:
    """Respaldo sin modelo: compara la energía de cada trozo con el ruido de fondo, que es el
    percentil 10 de los últimos 5 s (entre sílabas siempre hay valles, así que sigue al ruido
    y no a la voz)."""
    name = "energía"

    def __init__(self):
        self.hist: deque = deque(maxlen=round(5000 / FRAME_MS))
        self.reset()

    def reset(self):
        self.hist.clear()

    def prob(self, frame: np.ndarray) -> float:
        rms = float(np.sqrt(np.mean(np.square(frame, dtype=np.float64)))) + 1e-9
        db = 20 * np.log10(rms)
        self.hist.append(db)
        if len(self.hist) < 8:
            return 0.0                                    # aún aprendiendo el ambiente
        floor = float(np.percentile(self.hist, 10))
        return float(np.clip((db - floor - 8) / 10, 0.0, 1.0))


_SESSION = None


def silero_kind(names: set[str]) -> str | None:
    if {"input", "h", "c"} <= names and "sr" not in names:
        return "v6"
    if {"input", "state", "sr"} <= names:
        return "v5"
    if {"input", "sr", "h", "c"} <= names:
        return "v4"
    return None


def model_path() -> str | None:
    try:
        import faster_whisper
    except ImportError:
        return None
    base = os.path.join(os.path.dirname(faster_whisper.__file__), "assets")
    found = sorted(glob.glob(os.path.join(base, "silero*.onnx")))
    return found[-1] if found else None


def load() -> SileroVad | EnergyVad:
    """El mejor detector disponible (Silero si se puede; si no, por energía)."""
    global _SESSION
    try:
        if _SESSION is None:
            path = model_path()
            if not path:
                return EnergyVad()
            import onnxruntime
            opts = onnxruntime.SessionOptions()
            opts.inter_op_num_threads = opts.intra_op_num_threads = 1
            opts.log_severity_level = 4
            sess = onnxruntime.InferenceSession(path, sess_options=opts,
                                                providers=["CPUExecutionProvider"])
            kind = silero_kind({i.name for i in sess.get_inputs()})
            if kind is None:
                return EnergyVad()
            _SESSION = (sess, kind)
        return SileroVad(*_SESSION)
    except Exception:                                     # onnxruntime ausente o roto
        return EnergyVad()


# ------------------------------------------------------------------ frases
class Segmenter:
    """feed(audio) → [("start",), ("end", audio), ("discard",)]."""

    def __init__(self, vad, threshold: float = 0.5, silence_ms: int = 800,
                 min_speech_ms: int = 250, preroll_ms: int = 300, max_seconds: float = 30):
        self.vad = vad
        self.on, self.off = threshold, max(0.15, threshold - 0.15)
        self.silence_frames = max(1, round(silence_ms / FRAME_MS))
        self.min_frames = max(1, round(min_speech_ms / FRAME_MS))
        self.max_frames = round(max_seconds * 1000 / FRAME_MS)
        self.pre = deque(maxlen=max(1, round(preroll_ms / FRAME_MS)))
        self.reset()

    def reset(self):
        self.rest = np.zeros(0, np.float32)
        self.frames: list[np.ndarray] = []
        self.voiced = self.silent = 0
        self.started = False
        self.pre.clear()
        self.vad.reset()

    @property
    def in_speech(self) -> bool:
        return bool(self.frames)

    def feed(self, audio: np.ndarray) -> list[tuple]:
        events = []
        a = np.concatenate([self.rest, np.asarray(audio, np.float32)])
        n = len(a) // FRAME
        self.rest = a[n * FRAME:]
        for i in range(n):
            frame = a[i * FRAME:(i + 1) * FRAME]
            p = self.vad.prob(frame)
            if not self.frames:
                if p >= self.on:
                    self.frames = list(self.pre) + [frame]
                    self.voiced, self.silent = 1, 0
                else:
                    self.pre.append(frame)
                continue
            self.frames.append(frame)
            if p >= self.off:
                self.voiced += 1 if p >= self.on else 0
                self.silent = 0
                if not self.started and self.voiced >= self.min_frames:
                    self.started = True
                    events.append(("start",))
            else:
                self.silent += 1
            too_long = len(self.frames) >= self.max_frames
            if self.silent >= self.silence_frames or too_long:
                if self.started:
                    keep = len(self.frames) - max(0, self.silent - 5)   # ~160 ms de cola
                    events.append(("end", np.concatenate(self.frames[:keep])))
                else:
                    events.append(("discard",))
                self.frames, self.voiced, self.silent, self.started = [], 0, 0, False
                self.pre.clear()
        return events
