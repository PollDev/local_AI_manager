"""1.19: atajo global de la propia app (X11), sin depender del escritorio."""
import json
import threading
import time

import pytest

import nm_common
import nm_hotkey

SUPER, H, CTRL, NUMLOCK = 133, 43, 37, 77


def wait(pred, secs=2.0):
    end = time.monotonic() + secs
    while not pred() and time.monotonic() < end:
        time.sleep(0.02)
    return pred()


# ------------------------------------------------------------------ combinaciones
def test_combinaciones():
    assert nm_hotkey.parse("Ctrl+Alt+Space") == (4 | 8, "space")
    assert nm_hotkey.parse("Meta+H") == (64, "h")
    assert nm_hotkey.parse("Shift+Meta+PgDown") == (1 | 64, "Next")
    assert nm_hotkey.parse("F9") == (0, "F9")
    assert nm_hotkey.parse("Pause") == (0, "Pause")
    assert nm_hotkey.parse("Ctrl++") == (4, "plus")
    for bad, why in (("", "vacío"), ("H", "modificador"), ("Ctrl+", "Falta la tecla"),
                     ("Hyper+H", "desconocido"), ("Meta", "Falta la tecla")):
        with pytest.raises(nm_hotkey.HotkeyError, match=why):
            nm_hotkey.parse(bad)


def test_sin_x11(monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    with pytest.raises(nm_hotkey.HotkeyError, match="Wayland"):
        nm_hotkey.GlobalHotkey(lambda: None, lambda: None).start("Meta+H")
    monkeypatch.delenv("WAYLAND_DISPLAY")
    with pytest.raises(nm_hotkey.HotkeyError, match="X11"):
        nm_hotkey.GlobalHotkey(lambda: None, lambda: None).start("Meta+H")


# ------------------------------------------------------------------ con un servidor X
def test_pulsar_mantener_y_soltar(xserver):
    ev = []
    hk = nm_hotkey.GlobalHotkey(lambda: ev.append("press"), lambda: ev.append("release"))
    hk.start("Meta+H")
    try:
        assert hk.active and hk.seq == "Meta+H"
        xserver(SUPER, True)
        xserver(H, True)
        for _ in range(5):                                  # repeticiones del teclado
            xserver(H, True)
        assert wait(lambda: ev == ["press"])
        time.sleep(0.2)
        assert ev == ["press"]
        xserver(H, False)
        xserver(SUPER, False)
        assert wait(lambda: ev == ["press", "release"])
        # soltando primero el modificador
        xserver(SUPER, True)
        xserver(H, True)
        xserver(SUPER, False)
        assert wait(lambda: len(ev) == 3)
        xserver(H, False)
        assert wait(lambda: ev[-1] == "release" and len(ev) == 4)
        # con Bloq Num activado también va
        xserver(NUMLOCK, True)
        xserver(NUMLOCK, False)
        xserver(SUPER, True)
        xserver(H, True)
        xserver(H, False)
        xserver(SUPER, False)
        xserver(NUMLOCK, True)
        xserver(NUMLOCK, False)
        assert wait(lambda: len(ev) == 6)
        # otra combinación no cuenta
        xserver(CTRL, True)
        xserver(H, True)
        xserver(H, False)
        xserver(CTRL, False)
        time.sleep(0.3)
        assert len(ev) == 6
    finally:
        hk.stop()
    assert not hk.active and hk.seq == ""


def test_combinacion_ocupada_y_liberada(xserver):
    a = nm_hotkey.GlobalHotkey(lambda: None, lambda: None)
    b = nm_hotkey.GlobalHotkey(lambda: None, lambda: None)
    a.start("Ctrl+Alt+Space")
    try:
        with pytest.raises(nm_hotkey.HotkeyError, match="ya la usa otro programa"):
            b.start("Ctrl+Alt+Space")
        assert not b.active
        b.start("Ctrl+Alt+F9")                             # otra sí
        assert b.active
    finally:
        a.stop()
        b.stop()
    b.start("Ctrl+Alt+Space")                              # libre tras soltarla
    b.stop()


def test_parar_con_la_tecla_pulsada_suelta(xserver):
    ev = []
    hk = nm_hotkey.GlobalHotkey(lambda: ev.append("press"), lambda: ev.append("release"))
    hk.start("Meta+H")
    xserver(SUPER, True)
    xserver(H, True)
    assert wait(lambda: ev == ["press"])
    hk.stop()                                               # no se queda escuchando
    assert ev == ["press", "release"]
    xserver(H, False)
    xserver(SUPER, False)


def test_tecla_que_no_existe(xserver):
    with pytest.raises(nm_hotkey.HotkeyError, match="No encuentro la tecla"):
        nm_hotkey.GlobalHotkey(lambda: None, lambda: None).start("Ctrl+NoEsUnaTecla")


# ------------------------------------------------------------------ en la ventana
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
    def __init__(self):
        self.active, self.starts = False, 0

    def start(self):
        self.active, self.starts = True, self.starts + 1
        return True

    def stop(self):
        self.active = False


@pytest.fixture
def win(qapp, tmp_path, monkeypatch):
    cfg = tmp_path / "cfg" / "config.json"
    cfg.parent.mkdir()
    cfg.write_text(json.dumps({"models_dir": str(tmp_path), "voice": {"hotkey": "Meta+H"}}))
    monkeypatch.setattr(nm_common, "CONFIG_PATH", cfg)
    import local_ai_manager
    import nm_assistant
    monkeypatch.setattr(local_ai_manager.MainWindow, "_poll_vram", lambda self: None)
    monkeypatch.setattr(nm_hotkey, "GlobalHotkey", FakeHotkey)
    monkeypatch.setattr(nm_assistant, "audio_check", lambda: (True, ""))
    w = local_ai_manager.MainWindow()
    for t in (w.assistant, w.blender_assistant):
        t.recorder = FakeRecorder()
        t.talk_btn.setEnabled(True)
    w.cfg_file = cfg
    yield w
    w.vram_timer.stop()
    w.assistant.shutdown()
    w.blender_assistant.shutdown()
    w.deleteLater()


def test_la_ventana_se_queda_el_atajo_guardado(win):
    assert win.apply_hotkey() == "" and win.hotkey.seq == "Meta+H"
    win.hotkey.fail = "Esa combinación ya la usa otro programa"
    assert "ya la usa" in win.apply_hotkey()
    win.cfg["voice"]["hotkey"] = ""
    win.hotkey.fail = ""
    assert win.apply_hotkey() == "" and not win.hotkey.active


def test_pulsar_y_soltar_van_a_la_pestana_abierta(win, qapp):
    win.tabs.setCurrentWidget(win.blender_assistant)
    win._hotkey_pressed()
    assert win.blender_assistant.recorder.active and not win.assistant.recorder.active
    win._hotkey_released()
    assert not win.blender_assistant.recorder.active
    win.tabs.setCurrentIndex(0)                                  # Servidor → órdenes
    win._hotkey_pressed()
    assert win.assistant.recorder.active and win.assistant._talk_target == "commands"
    win._hotkey_released()
    assert not win.assistant.recorder.active
    win._hotkey_released()                                       # suelta sin pulsar: nada


def test_senales_desde_el_hilo_del_atajo(win, qapp):
    win.apply_hotkey()
    win.tabs.setCurrentWidget(win.assistant)
    threading.Thread(target=win.hotkey.on_press).start()       # como el hilo de Xlib
    end = time.monotonic() + 2
    while not win.assistant.recorder.active and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert win.assistant.recorder.active
    threading.Thread(target=win.hotkey.on_release).start()
    end = time.monotonic() + 2
    while win.assistant.recorder.active and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert not win.assistant.recorder.active


def test_dialogo_guardar_error_y_cancelar(win):
    import nm_assistant
    from PySide6.QtGui import QKeySequence
    win.apply_hotkey()
    d = nm_assistant.HotkeyDialog(win)
    assert not win.hotkey.active                                # suelta mientras eliges
    assert d.edit.keySequence().toString(QKeySequence.PortableText) == "Meta+H"
    d.edit.setKeySequence(QKeySequence("Ctrl+Alt+Space"))
    d._save()
    assert d.result() == d.DialogCode.Accepted and win.hotkey.seq == "Ctrl+Alt+Space"
    assert json.loads(win.cfg_file.read_text())["voice"]["hotkey"] == "Ctrl+Alt+Space"
    # combinación ocupada: se dice y no se guarda
    d = nm_assistant.HotkeyDialog(win)
    d.edit.setKeySequence(QKeySequence("Ctrl+H"))
    win.hotkey.fail = "Esa combinación ya la usa otro programa"
    d._save()
    assert "ya la usa" in d.status.text() and win.cfg["voice"]["hotkey"] == "Ctrl+Alt+Space"
    win.hotkey.fail = ""
    d.reject()                                                  # cancelar: vuelve la de antes
    assert win.hotkey.seq == "Ctrl+Alt+Space"
    # quitarla
    d = nm_assistant.HotkeyDialog(win)
    d.edit.clear()
    d._save()
    assert not win.hotkey.active and win.cfg["voice"]["hotkey"] == ""
