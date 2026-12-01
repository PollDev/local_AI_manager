"""Configuración común: cada prueba trabaja en carpetas temporales, nunca en tu HOME."""
import ctypes
import ctypes.util
import http.server
import os
import shutil
import subprocess
import time
import threading
from functools import partial
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def no_real_browser(tmp_path_factory, monkeypatch):
    """Nunca el navegador de verdad: ni sus sockets ni sus carpetas de configuración."""
    import nm_browser
    base = tmp_path_factory.mktemp("browser")
    monkeypatch.setattr(nm_browser, "socket_dir", lambda: base / "run")
    monkeypatch.setattr(nm_browser, "config_home", lambda: base / "config")
    monkeypatch.setattr(nm_browser, "data_dir", lambda: base / "data")
    monkeypatch.setattr(nm_browser, "home_dir", lambda: base / "home")     # ~/.mozilla
    monkeypatch.setattr(nm_browser, "firefox_installed", lambda: False)
    return base


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Carpeta raíz permitida + papelera, undo y backups aislados."""
    import nm_filetools as ft
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(ft, "UNDO_PATH", tmp_path / "undo.json")
    monkeypatch.setattr(ft, "BACKUP_DIR", tmp_path / "backups")
    return root


@pytest.fixture
def qapp():
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def http_dir(tmp_path):
    root = tmp_path / "srv"
    root.mkdir()
    handler = partial(RangeHandler, directory=str(root))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield root, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


class RangeHandler(http.server.SimpleHTTPRequestHandler):
    """SimpleHTTPRequestHandler con soporte mínimo de Range (bytes=N-)."""
    def log_message(self, *a):
        pass

    def do_GET(self):
        rng = self.headers.get("Range")
        path = self.translate_path(self.path)
        if not rng:
            return super().do_GET()
        start = int(rng.split("=")[1].split("-")[0])
        data = open(path, "rb").read()[start:]
        self.send_response(206)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def xserver(monkeypatch):
    """Servidor X de verdad (Xvfb) y una función key(código, pulsada) que simula teclas."""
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
