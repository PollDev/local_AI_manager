"""Escribir dentro de otra app de verdad: Xvfb + un gestor de ventanas (openbox) + xdotool
y wmctrl reales, contra un editor de texto hecho con Qt que guarda lo que recibe."""
import os
import shutil
import subprocess
import sys
import time

import pytest

import nm_commands as nc

NEEDED = ("Xvfb", "openbox", "xdotool", "wmctrl")
pytestmark = pytest.mark.skipif(not all(shutil.which(t) for t in NEEDED),
                                reason="hace falta " + ", ".join(NEEDED))

EDITOR = """
import sys
from PySide6.QtWidgets import QApplication, QPlainTextEdit
app = QApplication(sys.argv)
app.setApplicationName("editorprueba")
w = QPlainTextEdit(); w.setWindowTitle("Editor de prueba")
w.textChanged.connect(lambda: open(sys.argv[1], "w").write(w.toPlainText()))
w.show(); app.exec()
"""


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    disp = ":%d" % (90 + os.getpid() % 50)
    procs = [subprocess.Popen(["Xvfb", disp, "-nolisten", "tcp"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)]
    time.sleep(0.8)
    env = dict(os.environ, DISPLAY=disp, QT_QPA_PLATFORM="xcb")
    procs.append(subprocess.Popen(["openbox"], env=env, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL))
    (tmp_path / "editor.py").write_text(EDITOR)
    out = tmp_path / "out.txt"
    procs.append(subprocess.Popen([sys.executable, str(tmp_path / "editor.py"), str(out)],
                                  env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    apps = tmp_path / "apps"
    apps.mkdir()
    (apps / "editorprueba.desktop").write_text(
        f"[Desktop Entry]\nName=Editor de prueba\nExec={sys.executable} editor.py\n"
        "StartupWMClass=editorprueba\nType=Application\n")
    monkeypatch.setenv("DISPLAY", disp)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    for _ in range(50):
        if "Editor de prueba" in subprocess.run(["wmctrl", "-l"], capture_output=True,
                                                text=True, env=env).stdout:
            break
        time.sleep(0.2)
    else:
        pytest.skip("el editor de prueba no ha abierto ventana (¿falta libxcb-cursor0?)")
    yield nc.CommandEngine({}, index=nc.AppIndex([apps])), out
    for p in reversed(procs):
        p.terminate()
        p.wait(5)


def test_escribe_de_verdad(desktop):
    e, out = desktop

    def say(text):
        return e.execute(e.plan(text)).message

    assert say("En el editor de prueba escribe -n Hola, ¿qué tal? esto mola mucho.") == \
        "Escrito en Editor de prueba: «-n Hola, ¿qué tal? esto mola mucho»."
    assert say("pulsa intro en el editor de prueba") == "Pulsado intro en Editor de prueba."
    say("escribe en el editor de prueba: segunda línea y pulsa intro")
    time.sleep(0.5)
    assert out.read_text() == "-n Hola, ¿qué tal? esto mola mucho\nsegunda línea\n"
