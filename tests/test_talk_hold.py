"""1.18: atajo de voz «mantener pulsado para hablar» y cliente rápido de los atajos."""
import ctypes
import ctypes.util
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import nm_common
import nm_keys

REPO = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ teclado (X11)
@pytest.fixture
def xserver(monkeypatch):
    if not shutil.which("Xvfb") or not ctypes.util.find_library("Xtst"):
        pytest.skip("hace falta Xvfb y libXtst")
    disp = ":%d" % (90 + os.getpid() % 9)
    proc = subprocess.Popen(["Xvfb", disp, "-nolisten", "tcp"], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    monkeypatch.setenv("DISPLAY", disp)
    x11 = ctypes.CDLL(ctypes.util.find_library("X11"))
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XFlush.argtypes = [ctypes.c_void_p]
    x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    dpy = None
    for _ in range(50):
        dpy = x11.XOpenDisplay(disp.encode())
        if dpy:
            break
        time.sleep(0.1)
    assert dpy, "Xvfb no arranca"
    xtst = ctypes.CDLL(ctypes.util.find_library("Xtst"))
    xtst.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int,
                                       ctypes.c_ulong]

    def key(code, down):
        xtst.XTestFakeKeyEvent(dpy, code, 1 if down else 0, 0)
        x11.XSync(dpy, 0)
    yield key
    x11.XCloseDisplay(dpy)
    proc.terminate()
    proc.wait()


def test_teclas_pulsadas_en_x11(xserver):
    kb = nm_keys.Keyboard()
    assert kb.available and kb.pressed() == set()
    xserver(133, True)                    # Super izquierda
    xserver(43, True)                     # H
    assert {133, 43} <= kb.pressed()
    xserver(43, False)
    assert 43 not in kb.pressed() and 133 in kb.pressed()
    xserver(133, False)
    assert kb.pressed() == set()
    kb.close()
    assert kb.pressed() == set()


def test_sin_pantalla_no_hay_teclas(monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    kb = nm_keys.Keyboard()
    assert not kb.available and kb.pressed() == set()


# ------------------------------------------------------------------ en la pestaña
class FakeKeys:
    def __init__(self):
        self.down = set()

    def pressed(self):
        return set(self.down)


class FakeRecorder:
    def __init__(self):
        self.active, self.starts, self.stops = False, 0, 0

    def start(self):
        self.active, self.starts = True, self.starts + 1
        return True

    def stop(self):
        self.active, self.stops = False, self.stops + 1
        return None                                         # «Demasiado corto»


@pytest.fixture
def tab(qapp, tmp_path, monkeypatch):
    import json
    cfg = tmp_path / "cfg" / "config.json"
    cfg.parent.mkdir()
    cfg.write_text(json.dumps({"models_dir": str(tmp_path)}))
    monkeypatch.setattr(nm_common, "CONFIG_PATH", cfg)
    import local_ai_manager
    import nm_assistant
    monkeypatch.setattr(local_ai_manager.MainWindow, "_poll_vram", lambda self: None)
    monkeypatch.setattr(nm_assistant, "audio_check", lambda: (True, ""))
    keys = FakeKeys()
    monkeypatch.setattr(nm_keys, "keyboard", lambda: keys)
    w = local_ai_manager.MainWindow()
    t = w.assistant
    t.recorder = FakeRecorder()
    t.talk_btn.setEnabled(True)
    t.keys = keys
    yield t
    w.vram_timer.stop()
    w.assistant.shutdown()
    w.blender_assistant.shutdown()
    w.deleteLater()


def test_mantener_pulsado_y_soltar(tab):
    tab.keys.down = {133, 43}
    tab.toggle_talk()
    assert tab.recorder.active and tab._hold_timer.isActive()
    assert "suelta el atajo" in tab.voice_status.text()
    tab.toggle_talk()                                       # repetición del teclado
    tab.toggle_talk()
    assert tab.recorder.active and tab.recorder.starts == 1
    tab._check_hold()
    assert tab.recorder.active                              # sigue pulsado
    tab.keys.down = {133}                                   # suelta la H
    tab._check_hold()
    assert not tab.recorder.active and tab.recorder.stops == 1
    assert not tab._hold_timer.isActive() and tab._hold_keys == set()


def test_sin_teclas_vuelve_a_pulsar_dos_veces(tab):
    tab.keys.down = set()                                   # Wayland, o toque rapidísimo
    tab.toggle_talk()
    assert tab.recorder.active and not tab._hold_timer.isActive()
    assert "pulsa el atajo otra vez" in tab.voice_status.text()
    tab.toggle_talk()
    assert not tab.recorder.active


def test_el_boton_sigue_igual_y_corta_el_modo_mantener(tab):
    tab.keys.down = {64, 65}
    tab.toggle_talk()
    tab.stop_talk()                                         # p. ej. el botón 🎤
    assert not tab.recorder.active and tab._hold_keys == set()
    tab.start_talk()
    assert tab.recorder.active and not tab._hold_timer.isActive()


def test_temporizador_de_verdad(tab, qapp):
    tab.keys.down = {133, 43}
    tab.toggle_talk()
    tab.keys.down = set()
    deadline = time.monotonic() + 2
    while tab.recorder.active and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert not tab.recorder.active


# ------------------------------------------------------------------ cliente rápido
def test_ruta_del_socket(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert nm_common.app_socket_path() == str(tmp_path / "local-ai-manager.sock")
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    p = nm_common.app_socket_path()
    assert p.endswith(f"local-ai-manager-{os.getuid()}.sock")


def test_mensajes():
    sys.path.insert(0, str(REPO))
    import nm_talk
    assert nm_talk.message(["--talk"]) == b"talk"
    assert nm_talk.message(["--do", "pausa", "la", "música"]) == "do:pausa la música".encode()
    assert nm_talk.message(["--do=sube el volumen"]) == b"do:sube el volumen"
    assert nm_talk.message([]) is None


def _server(path):
    got = []
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(1)

    def loop():
        conn, _ = srv.accept()
        with conn:
            got.append(conn.recv(1024))
    threading.Thread(target=loop, daemon=True).start()
    return srv, got


def _run_client(env_dir, *args, cwd_app=REPO):
    env = {**os.environ, "XDG_RUNTIME_DIR": str(env_dir)}
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, "-I", "-S", str(cwd_app / "nm_talk.py"), *args],
                       capture_output=True, text=True, env=env, timeout=30)
    return r, time.monotonic() - t0


def test_cliente_avisa_a_la_app_abierta(tmp_path):
    srv, got = _server(str(tmp_path / "local-ai-manager.sock"))
    r, secs = _run_client(tmp_path, "--do", "pausa la música")
    srv.close()
    assert r.returncode == 0 and got == ["do:pausa la música".encode()]
    assert secs < 2                                          # sin cargar Qt


def test_cliente_arranca_la_app_si_esta_cerrada(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    for f in ("nm_talk.py", "nm_common.py"):
        shutil.copy(REPO / f, app / f)
    (app / "local_ai_manager.py").write_text("import sys; print('APP', sys.argv[1:])\n")
    r, _ = _run_client(tmp_path, "--talk", cwd_app=app)
    assert r.returncode == 0 and "APP ['--talk']" in r.stdout


def test_cliente_y_servidor_qt_de_verdad(qapp, tmp_path, monkeypatch):
    from PySide6.QtNetwork import QLocalServer
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    path = nm_common.app_socket_path()
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    assert server.listen(path)
    assert (os.stat(path).st_mode & 0o077) == 0              # solo tu usuario
    got = []

    def on_conn():
        c = server.nextPendingConnection()
        c.waitForReadyRead(500)
        got.append(bytes(c.readAll()))
    server.newConnection.connect(on_conn)
    proc = subprocess.Popen([sys.executable, "-I", "-S", str(REPO / "nm_talk.py"), "--talk"],
                            env={**os.environ, "XDG_RUNTIME_DIR": str(tmp_path)})
    deadline = time.monotonic() + 5
    while not got and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    proc.wait(5)
    server.close()
    assert got == [b"talk"] and proc.returncode == 0
