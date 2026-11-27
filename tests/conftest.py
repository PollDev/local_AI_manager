"""Configuración común: cada prueba trabaja en carpetas temporales, nunca en tu HOME."""
import http.server
import os
import threading
from functools import partial
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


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
