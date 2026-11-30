"""1.20: pestaña Voz con toda la configuración; los asistentes solo la usan."""
import json

import pytest
from PySide6.QtCore import QObject, Signal

import nm_common
import nm_hotkey


class FakeHotkey:
    def __init__(self, on_press, on_release):
        self.on_press, self.on_release = on_press, on_release
        self.seq, self.fail = "", ""

    @property
    def active(self):
        return bool(self.seq)

    def start(self, seq):
        nm_hotkey.parse(seq)
        if self.fail:
            raise nm_hotkey.HotkeyError(self.fail)
        self.seq = seq

    def stop(self):
        self.seq = ""


class FakeRecorder:
    level = None

    def __init__(self, audio_len=32000):
        self.active, self.audio_len = False, audio_len

    def start(self):
        self.active = True
        return True

    def stop(self):
        self.active = False
        return [0.0] * self.audio_len


class FakeStt(QObject):
    done = Signal(str)
    failed = Signal(str)
    finished = Signal()
    made = []

    def __init__(self, model, audio, parent=None):
        super().__init__(parent)
        FakeStt.made.append(model)

    def start(self):
        self.done.emit("hola mundo")
        self.finished.emit()

    def isRunning(self):
        return False


class FakeSpeaker(QObject):
    failed = Signal(str)
    stateChanged = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.voice, self.said, self.stopped = None, [], 0

    def set_voice(self, path):
        self.voice = path

    def say(self, text):
        self.said.append(text)

    def stop(self):
        self.stopped += 1

    def shutdown(self):
        pass


def _models(root):
    a = root / "voz" / "whisper-small"
    a.mkdir(parents=True)
    (a / "model.bin").write_bytes(b"x")
    p = root / "voz" / "piper"
    p.mkdir()
    for n in ("es_ES-davefx-medium", "mi_voz"):
        (p / f"{n}.onnx").write_bytes(b"x")
        (p / f"{n}.onnx.json").write_text("{}")
    return a, p


@pytest.fixture
def make_win(qapp, tmp_path, monkeypatch):
    import local_ai_manager
    import nm_assistant
    import nm_voice_tab
    made = []

    def make(models=True, deps=(), voice=None):
        root = tmp_path / f"m{len(made)}"
        root.mkdir()
        if models:
            _models(root)
        cfg = tmp_path / f"cfg{len(made)}.json"
        cfg.write_text(json.dumps({"models_dir": str(root), "voice": voice or {}}))
        monkeypatch.setattr(nm_common, "CONFIG_PATH", cfg)
        for mod in (nm_voice_tab, nm_assistant):
            monkeypatch.setattr(mod, "voice_deps_missing", lambda: list(deps))
        monkeypatch.setattr(nm_voice_tab, "audio_check", lambda: (True, ""))
        monkeypatch.setattr(nm_voice_tab, "SttWorker", FakeStt)
        monkeypatch.setattr(nm_voice_tab, "Speaker", FakeSpeaker)
        monkeypatch.setattr(nm_hotkey, "GlobalHotkey", FakeHotkey)
        monkeypatch.setattr(local_ai_manager.MainWindow, "_poll_vram", lambda self: None)
        w = local_ai_manager.MainWindow()
        w.cfg_file, w.root = cfg, root
        made.append(w)
        return w
    yield make
    for w in made:
        w.vram_timer.stop()
        w.assistant.shutdown()
        w.blender_assistant.shutdown()
        w.voice.shutdown()
        w.deleteLater()


def test_toda_la_configuracion_en_la_pestana(make_win):
    w = make_win()
    v = w.voice
    assert w.tabs.tabText(w.tabs.indexOf(v)) == "Voz"
    assert [v.tts_combo.itemText(i) for i in range(v.tts_combo.count())] == ["davefx", "mi_voz"]
    assert v.stt_combo.currentText() == "small"
    assert "✓" in v.deps_label.text() and "1 de transcripción, 2 voces" in v.models_label.text()
    v.tts_combo.setCurrentIndex(1)
    v.speak_combo.setCurrentIndex(v.speak_combo.findData("always"))
    saved = json.loads(w.cfg_file.read_text())["voice"]
    assert saved["tts"].endswith("mi_voz.onnx") and saved["speak_mode"] == "always"
    assert saved["stt"].endswith("whisper-small")
    # los asistentes ya no tienen ajustes de voz, solo lo de usarla
    for tab in (w.assistant, w.blender_assistant):
        assert not hasattr(tab, "tts_combo") and not hasattr(tab, "hotkey_btn")
        assert tab.talk_btn.isEnabled()


def test_cambiar_la_voz_llega_a_los_asistentes(make_win):
    w = make_win()
    sp = FakeSpeaker()
    w.assistant.speaker = sp
    w.voice.tts_combo.setCurrentIndex(1)
    assert sp.voice.endswith("mi_voz.onnx")
    w.assistant.speaker = None


def test_sin_modelos_ni_programas(make_win):
    w = make_win(models=False)
    v = w.voice
    assert "descarga los que falten" in v.models_label.text()
    assert not v.mic_btn.isEnabled() and not v.play_btn.isEnabled()
    assert not w.assistant.talk_btn.isEnabled()
    assert "pestaña Voz" in w.assistant.voice_status.text()
    w2 = make_win(deps=("piper-tts",))
    assert "pip install piper-tts" in w2.voice.deps_label.text()
    assert not w2.blender_assistant.talk_btn.isEnabled()


def test_migra_el_ajuste_antiguo(make_win):
    w = make_win(voice={"speak": False})
    assert w.voice.speak_combo.currentData() == "never"
    saved = json.loads(w.cfg_file.read_text())["voice"]
    assert saved["speak_mode"] == "never" and "speak" not in saved


def test_probar_microfono_y_voz(make_win):
    w = make_win()
    v = w.voice
    v.recorder = FakeRecorder()
    FakeStt.made.clear()
    v._mic_start()
    assert v.mic_btn.text().startswith("🔴")
    v._mic_stop()
    assert v.mic_result.text() == "hola mundo" and FakeStt.made[0].endswith("whisper-small")
    assert v.mic_btn.isEnabled()
    v.recorder = FakeRecorder(audio_len=100)
    v._mic_start()
    v._mic_stop()
    assert "Demasiado corto" in v.mic_result.text()
    v._play_sample()
    assert v.speaker.said and v.speaker.voice.endswith("davefx-medium.onnx")
    v._hush()
    assert v.speaker.stopped == 1


def test_salir_de_la_pestana_corta_la_prueba(make_win):
    w = make_win()
    v = w.voice
    v.recorder = FakeRecorder()
    w.tabs.setCurrentWidget(v)
    v._mic_start()
    w.tabs.setCurrentWidget(w.assistant)
    assert not v.recorder.active


def test_boton_voz_de_los_asistentes(make_win):
    w = make_win()
    w.tabs.setCurrentWidget(w.blender_assistant)
    w.blender_assistant.voice_cfg_btn.click()
    assert w.tabs.currentWidget() is w.voice


def test_atajo_en_la_pestana(make_win):
    from PySide6.QtGui import QKeySequence
    w = make_win(voice={"hotkey": "Meta+H"})
    v = w.voice
    assert v.key_edit.keySequence().toString(QKeySequence.PortableText) == "Meta+H"
    w.apply_hotkey()
    v.show_hotkey_state("")
    assert "Atajo activo: Meta+H" in v.key_status.text()
    v.key_edit.setKeySequence(QKeySequence("Ctrl+Alt+Space"))
    assert v.save_hotkey()
    assert w.hotkey.seq == "Ctrl+Alt+Space"
    assert json.loads(w.cfg_file.read_text())["voice"]["hotkey"] == "Ctrl+Alt+Space"
    # ocupada: se dice, no se guarda y sigue la de antes
    v.key_edit.setKeySequence(QKeySequence("Ctrl+H"))
    w.hotkey.fail = "Esa combinación ya la usa otro programa"
    assert not v.save_hotkey()
    assert "ya la usa" in v.key_status.text()
    assert w.cfg["voice"]["hotkey"] == "Ctrl+Alt+Space"
    w.hotkey.fail = ""
    assert v.clear_hotkey() and not w.hotkey.active and w.cfg["voice"]["hotkey"] == ""
    v.show_hotkey_state("No hay pantalla X11.")
    assert "No hay pantalla" in v.key_status.text()
