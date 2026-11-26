"""Configuración común: cada prueba trabaja en carpetas temporales, nunca en tu HOME."""
import os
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
