"""1.22: modo manos libres (detección de voz con Silero o por energía)."""
import json

import numpy as np
import pytest
from PySide6.QtCore import QObject, Signal

import nm_common
import nm_hotkey
import nm_vad

F = nm_vad.FRAME


class ScriptVad:
    """Detector de prueba: voz si el trozo tiene amplitud > 0.1."""
    name = "prueba"

    def __init__(self):
        self.resets = 0

    def reset(self):
        self.resets += 1

    def prob(self, frame):
        return 0.9 if np.abs(frame).max() > 0.1 else 0.0


def audio(*parts):
    """("v", ms) voz / ("s", ms) silencio → float32 16 kHz."""
    out = []
    for kind, ms in parts:
        n = int(16 * ms)
        out.append(np.full(n, 0.5 if kind == "v" else 0.001, np.float32))
    return np.concatenate(out)


def run(seg, a, step=1600):
    ev = []
    for i in range(0, len(a), step):
        ev += seg.feed(a[i:i + step])
    return ev


# ------------------------------------------------------------------ frases
def test_frase_con_audio_previo_y_cola():
    seg = nm_vad.Segmenter(ScriptVad(), silence_ms=800, preroll_ms=300, min_speech_ms=250)
    ev = run(seg, audio(("s", 1000), ("v", 1500), ("s", 1200)))
    kinds = [e[0] for e in ev]
    assert kinds == ["start", "end"]
    secs = len(ev[1][1]) / 16000
    assert 1.5 + 0.25 < secs < 1.5 + 0.3 + 0.25         # voz + audio previo + cola corta
    assert not seg.in_speech


def test_pausa_corta_no_corta_la_frase_y_la_larga_si():
    seg = nm_vad.Segmenter(ScriptVad(), silence_ms=800)
    ev = run(seg, audio(("s", 500), ("v", 800), ("s", 400), ("v", 800), ("s", 1000),
                        ("v", 600), ("s", 1000)))
    assert [e[0] for e in ev] == ["start", "end", "start", "end"]


def test_ruidos_cortos_se_descartan():
    seg = nm_vad.Segmenter(ScriptVad(), silence_ms=500, min_speech_ms=250)
    ev = run(seg, audio(("s", 500), ("v", 96), ("s", 800), ("v", 64), ("s", 800)))
    assert [e[0] for e in ev] == ["discard", "discard"]


def test_frase_demasiado_larga_se_corta():
    seg = nm_vad.Segmenter(ScriptVad(), max_seconds=2)
    ev = run(seg, audio(("v", 5000)))
    ends = [e for e in ev if e[0] == "end"]
    assert len(ends) == 2 and abs(len(ends[0][1]) / 16000 - 2) < 0.05


def test_trozos_de_cualquier_tamano_y_reset():
    a = audio(("s", 600), ("v", 1000), ("s", 1000))
    for step in (100, 511, 512, 513, 7777, len(a)):
        seg = nm_vad.Segmenter(ScriptVad())
        assert [e[0] for e in run(seg, a, step)] == ["start", "end"], step
    vad = ScriptVad()
    seg = nm_vad.Segmenter(vad)
    seg.feed(audio(("v", 500)))
    assert seg.in_speech
    seg.reset()
    assert not seg.in_speech and vad.resets == 2 and seg.rest.size == 0


# ------------------------------------------------------------------ detectores
def test_detector_por_energia():
    rng = np.random.default_rng(0)
    vad = nm_vad.EnergyVad()
    noise = lambda: (0.004 * rng.standard_normal(F)).astype(np.float32)   # noqa: E731
    assert vad.prob(noise()) == 0.0                     # aprendiendo el ambiente
    for _ in range(40):
        vad.prob(noise())
    assert vad.prob(noise()) < 0.2
    t = np.arange(F) / 16000
    assert vad.prob((0.2 * np.sin(2 * np.pi * 200 * t)).astype(np.float32)) > 0.9
    # el ruido sube (p. ej. un ventilador): se adapta
    for _ in range(200):
        vad.prob(noise() * 8)
    assert vad.prob(noise() * 8) < 0.3


class FakeSession:
    def __init__(self, names, prob=0.8):
        self.names, self.prob, self.calls = names, prob, []

    def run(self, _outs, feed):
        self.calls.append({k: np.asarray(v).shape for k, v in feed.items()})
        out = np.array([[self.prob]], np.float32)
        if "state" in feed:
            return out, feed["state"] + 1
        return out, feed["h"] + 1, feed["c"] + 1


@pytest.mark.parametrize("names,kind,width", [
    ({"input", "h", "c"}, "v6", 576), ({"input", "state", "sr"}, "v5", 576),
    ({"input", "sr", "h", "c"}, "v4", 512)])
def test_silero_en_streaming(names, kind, width):
    assert nm_vad.silero_kind(names) == kind
    sess = FakeSession(names)
    v = nm_vad.SileroVad(sess, kind)
    frame = np.linspace(0, 1, F, dtype=np.float32)
    assert v.prob(frame) == pytest.approx(0.8)
    assert sess.calls[0]["input"] == (1, width)
    assert np.allclose(v.context, frame[-64:])          # contexto para el trozo siguiente
    state = v.state if kind == "v5" else v.h
    assert state.max() == 1                             # el estado se conserva
    v.reset()
    assert (v.state if kind == "v5" else v.h).max() == 0
    assert nm_vad.silero_kind({"x"}) is None


def test_sin_silero_usa_energia(monkeypatch):
    monkeypatch.setattr(nm_vad, "_SESSION", None)
    monkeypatch.setattr(nm_vad, "model_path", lambda: None)
    assert isinstance(nm_vad.load(), nm_vad.EnergyVad)


def test_grabador_en_modo_continuo(qapp):
    from PySide6.QtMultimedia import QAudioFormat

    import nm_voice
    rec = nm_voice.Recorder()
    fmt = QAudioFormat()
    fmt.setSampleRate(16000)
    fmt.setChannelCount(1)
    fmt.setSampleFormat(QAudioFormat.Int16)
    rec.fmt, rec.stream = fmt, True
    data = (np.arange(1001, dtype=np.int16) * 10).tobytes()

    class Dev:
        def __init__(self, parts):
            self.parts = parts

        def readAll(self):
            return self.parts.pop(0)
    got = []
    rec.chunk.connect(got.append)
    rec.dev = Dev([data[:1001], data[1001:]])           # corte a mitad de muestra
    rec._read()
    rec._read()
    assert [len(g) for g in got] == [500, 501] and rec._rest == b""
    assert np.allclose(np.concatenate(got) * 32768, np.arange(1001) * 10)
    assert rec.buf == bytearray()                       # no acumula


# ------------------------------------------------------------------ en la ventana
class FakeRecorder(QObject):
    level = Signal(float)
    error = Signal(str)
    chunk = Signal(object)

    def __init__(self):
        super().__init__()
        self.active, self.stream = False, None

    def start(self, stream=False):
        self.active, self.stream = True, stream
        return True

    def stop(self):
        self.active = False
        return None


class FakeStt(QObject):
    done = Signal(str)
    failed = Signal(str)
    finished = Signal()
    text = "busca mis fotos"

    def __init__(self, model, audio, parent=None):
        super().__init__(parent)
        self.audio = audio

    def start(self):
        self.done.emit(FakeStt.text)
        self.finished.emit()

    def isRunning(self):
        return False


class FakeHotkey:
    def __init__(self, *a):
        self.seq = ""

    active = False

    def start(self, seq):
        self.seq = seq

    def stop(self):
        pass


@pytest.fixture
def win(qapp, tmp_path, monkeypatch):
    import local_ai_manager
    import nm_assistant
    import nm_voice_tab
    root = tmp_path / "m"
    (root / "voz" / "whisper-small").mkdir(parents=True)
    (root / "voz" / "whisper-small" / "model.bin").write_bytes(b"x")
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"models_dir": str(root)}))
    monkeypatch.setattr(nm_common, "CONFIG_PATH", cfg)
    for mod in (nm_assistant, nm_voice_tab):
        monkeypatch.setattr(mod, "voice_deps_missing", lambda: [])
        monkeypatch.setattr(mod, "audio_check", lambda: (True, ""))
    monkeypatch.setattr(nm_assistant, "SttWorker", FakeStt)
    monkeypatch.setattr(nm_vad, "load", lambda: ScriptVad())
    monkeypatch.setattr(nm_hotkey, "GlobalHotkey", FakeHotkey)
    monkeypatch.setattr(local_ai_manager.MainWindow, "_poll_vram", lambda self: None)
    w = local_ai_manager.MainWindow()
    sent = []
    for t in (w.assistant, w.blender_assistant):
        t.recorder = FakeRecorder()
        t.recorder.chunk.connect(t._hf_chunk)
        t.send = lambda voice=False, t=t: sent.append((t, t.input.text(), voice))
        t.refresh_voice_state()
    w.sent, w.cfg_file = sent, cfg
    yield w
    w.vram_timer.stop()
    w.assistant.shutdown()
    w.blender_assistant.shutdown()
    w.voice.shutdown()
    w.deleteLater()


def test_manos_libres_de_punta_a_punta(win):
    tab = win.assistant
    assert tab.hf_btn.isEnabled()
    tab.hf_btn.setChecked(True)
    assert tab._hf_seg is not None and tab.recorder.active and tab.recorder.stream is True
    assert "Te escucho" in tab.voice_status.text()
    tab.recorder.chunk.emit(audio(("s", 500), ("v", 300)))
    assert "Te oigo" in tab.voice_status.text()
    tab.recorder.chunk.emit(audio(("v", 700), ("s", 1000)))
    assert win.sent == [(tab, "busca mis fotos", True)]
    # pulsar para hablar no abre otra grabación
    tab.start_talk()
    assert "Manos libres activo" in tab.voice_status.text()
    tab.hf_btn.setChecked(False)
    assert tab._hf_seg is None and not tab.recorder.active


def test_no_escucha_mientras_habla_o_piensa(win):
    tab = win.assistant
    tab.start_handsfree()
    tab._on_speaking(True)
    tab.recorder.chunk.emit(audio(("v", 1000), ("s", 1000)))
    tab._on_speaking(False)
    tab.recorder.chunk.emit(audio(("v", 1000), ("s", 1000)))   # eco justo al acabar
    assert win.sent == []
    tab._quiet_until = 0
    tab.recorder.chunk.emit(audio(("s", 300), ("v", 1000), ("s", 1000)))
    assert len(win.sent) == 1


def test_un_solo_asistente_a_la_vez(win):
    win.assistant.start_handsfree()
    win.blender_assistant.hf_btn.setChecked(True)
    assert win.blender_assistant._hf_seg is not None
    assert win.assistant._hf_seg is None and not win.assistant.hf_btn.isChecked()


def test_silencio_y_ruido_no_envian(win):
    tab = win.assistant
    tab.start_handsfree()
    FakeStt.text = "   "
    tab.recorder.chunk.emit(audio(("s", 300), ("v", 800), ("s", 1000)))
    tab.recorder.chunk.emit(audio(("v", 64), ("s", 1000)))     # golpe corto
    FakeStt.text = "busca mis fotos"
    assert win.sent == [] and "Te escucho" in tab.voice_status.text()


def test_ajustes_de_la_pestana_voz(win):
    v = win.voice
    assert "energía" in v.vad_label.text() or "Silero" in v.vad_label.text()
    tab = win.assistant
    tab.start_handsfree()
    v.hf_pause.setCurrentIndex(v.hf_pause.findData(1600))
    v.hf_sens.setCurrentIndex(v.hf_sens.findData("high"))
    saved = json.loads(win.cfg_file.read_text())["voice"]
    assert saved["hf_silence_ms"] == 1600 and saved["hf_sensitivity"] == "high"
    assert tab._hf_seg.silence_frames == round(1600 / nm_vad.FRAME_MS)
    assert tab._hf_seg.on == nm_vad.SENSITIVITY["high"]
    # sin modelo de transcripción se apaga
    win.cfg["voice"]["stt"] = ""
    tab.refresh_voice_state()
    assert not tab.hf_btn.isEnabled() and tab._hf_seg is None


def test_error_de_audio_lo_apaga(win):
    tab = win.assistant
    tab.start_handsfree()
    tab._voice_error("No se pudo abrir el micrófono.")
    assert tab._hf_seg is None and not tab.hf_btn.isChecked()


# ------------------------------------------------------------------ Órdenes
def test_manos_libres_en_ordenes(win):
    cmds, tab = win.commands, win.assistant
    ran = []
    cmds.run = lambda text, voice=False, speaker=None: ran.append((text, voice))
    tab.refresh_voice_state()
    assert cmds.hf_btn.isEnabled()
    cmds.hf_btn.setChecked(True)
    assert tab._hf_seg is not None and tab._hf_target == "commands"
    assert not tab.hf_btn.isChecked()                  # no es el del asistente
    assert "Te escucho" in cmds.voice_status.text()   # el estado se ve en Órdenes
    FakeStt.text = "pausa la música"
    tab.recorder.chunk.emit(audio(("s", 300), ("v", 800), ("s", 1000)))
    FakeStt.text = "busca mis fotos"
    assert ran == [("pausa la música", True)] and win.sent == []
    assert "Te escucho" in cmds.voice_status.text()
    cmds.hf_btn.setChecked(False)
    assert tab._hf_seg is None and tab._hf_target is None and cmds.voice_status.text() == ""


def test_ordenes_y_asistentes_se_relevan(win):
    cmds, tab = win.commands, win.assistant
    cmds.hf_btn.setChecked(True)
    tab.hf_btn.setChecked(True)                        # el asistente se queda el micrófono
    assert tab._hf_target is None and tab.hf_btn.isChecked() and not cmds.hf_btn.isChecked()
    cmds.hf_btn.setChecked(True)
    assert tab._hf_target == "commands" and not tab.hf_btn.isChecked()
    win.blender_assistant.start_handsfree()            # otro asistente: Órdenes se apaga
    assert tab._hf_seg is None and not cmds.hf_btn.isChecked()


def test_no_escucha_mientras_el_modelo_decide_la_orden(win):
    cmds, tab = win.commands, win.assistant
    ran = []
    cmds.run = lambda text, voice=False, speaker=None: ran.append(text)

    class Busy:
        def isRunning(self):
            return True
    cmds.worker = Busy()
    cmds.hf_btn.setChecked(True)
    tab.recorder.chunk.emit(audio(("s", 300), ("v", 800), ("s", 1000)))
    assert ran == []
    cmds.worker = None
    tab.recorder.chunk.emit(audio(("s", 300), ("v", 800), ("s", 1000)))
    assert len(ran) == 1


def test_ordenes_sin_voz_configurada(win):
    win.cfg["voice"]["stt"] = ""
    win.assistant.refresh_voice_state()
    assert not win.commands.hf_btn.isEnabled() and not win.commands.talk_btn.isEnabled()
