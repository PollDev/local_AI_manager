"""Actualizar desde la app: versiones, GitHub simulado (etiquetas, CHANGELOG y tar.gz),
paquete descargado, instalador sin preguntas, reinicio y la ventana."""
import io
import json
import socket
import subprocess
import tarfile
import time
from pathlib import Path

import pytest

import nm_update
from nm_update import changes_since, latest_tag, newer, parse_version

ROOT = Path(__file__).resolve().parents[1]
REPO = "usuario/app"

CHANGELOG = """# Cambios

### 1.32
- Actualizar desde la app.

### 1.31.1
- Arreglo pequeño.

### 1.31
- Perfil Ligero.

## 1.30
- OCR.
"""


# --------------------------------------------------------------- sin red
def test_versiones():
    assert parse_version("v1.29.1") == (1, 29, 1) and parse_version("1.30") == (1, 30)
    assert parse_version("v1.30-rc1") is None and parse_version("latest") is None
    assert newer("1.30", "1.29.1") and newer("1.29.10", "1.29.9") and newer("2", "1.99")
    assert not newer("1.30", "1.30.0") and not newer("1.30.0", "1.30")
    assert not newer("dev", "1.30") and not newer("1.30", "dev")
    tags = [{"name": "v1.9"}, {"name": "v1.30"}, {"name": "v1.29.1"}, {"name": "beta"},
            {"name": 3}, "x", {"name": "v1.4"}]
    assert latest_tag(tags) == ("1.30", "v1.30")
    assert latest_tag([]) is None and latest_tag({"message": "error"}) is None


def test_cambios_desde_la_version_instalada():
    text = changes_since(CHANGELOG, "1.31")
    assert text.startswith("### 1.32") and "1.31.1" in text and "Perfil Ligero" not in text
    assert changes_since(CHANGELOG, "1.32") == ""
    assert "OCR" in changes_since(CHANGELOG, "1.29")
    long = "### 9.0\n" + "- línea\n" * 2000
    assert len(changes_since(long, "1.0", limit=500)) <= 502


def test_repo_y_cuando_comprobar():
    assert nm_update.repo_of({}) == nm_update.REPO
    assert nm_update.repo_of({"update": {"repo": "https://github.com/otro/fork.git"}}) == "otro/fork"
    with pytest.raises(nm_update.UpdateError):
        nm_update.repo_of({"update": {"repo": "../../etc"}})
    now = 1_000_000
    assert not nm_update.due({}, now)                                     # por defecto, nunca
    assert nm_update.due({"update": {"auto": True}}, now)
    assert not nm_update.due({"update": {"auto": True, "last_check": now - 3600}}, now)
    assert nm_update.due({"update": {"auto": True, "last_check": now - 90000}}, now)
    assert nm_update.due({"update": {"auto": True, "last_check": "roto"}}, now)


def test_instalador_sin_preguntas():
    out = subprocess.run(["bash", str(ROOT / "install.sh"), "--nada"], capture_output=True,
                         text=True)
    assert out.returncode == 2 and "--update" in out.stdout
    # las funciones ask/ask_no del instalador con UPDATE=1 dicen que no aunque se responda sí
    src = (ROOT / "install.sh").read_text()
    funcs = src[src.index("UPDATE=0"):src.index("# grep sin -q")]
    funcs += src[src.index("ask_no() {"):src.index("# Hasta la 1.11")]
    script = funcs + '\nUPDATE=1\nask "¿apt?" && echo SI || echo NO\nask_no "¿x?" && echo SI || echo NO\n'
    r = subprocess.run(["bash", "-c", script], input="s\ns\n", capture_output=True, text=True)
    assert r.stdout.count("NO") == 2 and "SI" not in r.stdout and "hazlo con install.sh" in r.stdout
    script = funcs + '\nask "¿apt?" && echo SI || echo NO\n'
    r = subprocess.run(["bash", "-c", script], input="s\n", capture_output=True, text=True)
    assert "SI" in r.stdout                                              # sin --update, pregunta


def test_reinicio_espera_a_que_se_cierre(tmp_path):
    sock_path = tmp_path / "app.sock"
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(sock_path))
    launcher = tmp_path / "lanzador"
    launcher.write_text(f"#!/bin/sh\ndate +%s.%N > {tmp_path / 'abierta'}\n")
    launcher.chmod(0o755)
    t0 = time.time()
    p = subprocess.Popen(["sh", "-c", nm_update.relaunch_script(), "sh", str(sock_path),
                          str(launcher), str(tmp_path / "log")])
    time.sleep(0.6)
    assert not (tmp_path / "abierta").exists()              # la app vieja sigue abierta
    s.close()
    sock_path.unlink()
    p.wait(5)
    opened = float((tmp_path / "abierta").read_text())
    assert opened - t0 >= 0.6


# --------------------------------------------------------------- GitHub simulado
def tarball(path: Path, version: str, top="app-1.32", files=None, evil=False):
    files = files if files is not None else {
        "install.sh": "#!/bin/bash\necho instalado\n", "VERSION": version + "\n",
        "local_ai_manager.py": "print('hola')\n", "CHANGELOG.md": CHANGELOG}
    with tarfile.open(path, "w:gz") as tf:
        for name, text in files.items():
            data = text.encode()
            ti = tarfile.TarInfo(f"{top}/{name}")
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        if evil:
            ti = tarfile.TarInfo("../fuera.txt")
            ti.size = 1
            tf.addfile(ti, io.BytesIO(b"x"))
    return path


@pytest.fixture
def github(http_dir, monkeypatch):
    root, base = http_dir
    monkeypatch.setattr(nm_update, "TAGS_URL", base + "/{repo}/tags.json")
    monkeypatch.setattr(nm_update, "TARBALL_URL", base + "/{repo}/{tag}.tar.gz")
    monkeypatch.setattr(nm_update, "CHANGELOG_URL", base + "/{repo}/{tag}/CHANGELOG.md")
    d = root / REPO
    (d / "v1.32").mkdir(parents=True)
    (d / "tags.json").write_text(json.dumps([{"name": "v1.31"}, {"name": "v1.32"},
                                             {"name": "v1.30"}]))
    (d / "v1.32" / "CHANGELOG.md").write_text(CHANGELOG)
    tarball(d / "v1.32.tar.gz", "1.32")
    return d


CFG = {"update": {"repo": REPO}}


def test_comprobar_y_preparar(github, tmp_path):
    info = nm_update.check(CFG, "1.31")
    assert info["version"] == "1.32" and info["tag"] == "v1.32" and info["repo"] == REPO
    assert info["notes"].startswith("### 1.32") and "Perfil Ligero" not in info["notes"]
    assert nm_update.check(CFG, "1.32") is None and nm_update.check(CFG, "1.33") is None
    steps = []
    src = nm_update.stage(info, tmp_path / "up", progress=steps.append)
    assert (src / "install.sh").is_file() and src.name == "app-1.32"
    assert steps == ["Descargando v1.32…", "Extrayendo…"]
    assert not list((tmp_path / "up").glob("*.tar.gz"))                 # el paquete se borra
    assert nm_update.installer_command(src) == ["bash", str(src / "install.sh"), "--update"]


def test_sin_changelog_sigue(github):
    (github / "v1.32" / "CHANGELOG.md").unlink()
    assert nm_update.check(CFG, "1.31")["notes"] == ""


def test_paquetes_que_no_valen(github, tmp_path):
    info = nm_update.check(CFG, "1.31")
    tarball(github / "v1.32.tar.gz", "1.31")
    with pytest.raises(nm_update.UpdateError, match="dice ser la versión 1.31"):
        nm_update.stage(info, tmp_path / "a")
    tarball(github / "v1.32.tar.gz", "1.32", files={"VERSION": "1.32", "README.md": "x"})
    with pytest.raises(nm_update.UpdateError, match="no trae install.sh"):
        nm_update.stage(info, tmp_path / "b")
    tarball(github / "v1.32.tar.gz", "1.32", evil=True)
    with pytest.raises(nm_update.UpdateError, match="no es válido"):
        nm_update.stage(info, tmp_path / "c")
    assert not (tmp_path / "fuera.txt").exists()
    (github / "v1.32.tar.gz").write_bytes(b"<html>no</html>")
    with pytest.raises(nm_update.UpdateError, match="no es válido"):
        nm_update.stage(info, tmp_path / "d")


def test_errores_de_red(github, monkeypatch):
    with pytest.raises(nm_update.UpdateError, match="No existe"):
        nm_update.check({"update": {"repo": "nadie/nada"}}, "1.0")
    (github / "tags.json").write_text("no es json")
    with pytest.raises(nm_update.UpdateError, match="JSON"):
        nm_update.check(CFG, "1.0")
    monkeypatch.setattr(nm_update, "TAGS_URL", "http://127.0.0.1:9/{repo}")
    with pytest.raises(nm_update.UpdateError, match="No se pudo contactar"):
        nm_update.check(CFG, "1.0")


# --------------------------------------------------------------- ventana
def _wait(qapp, cond, secs=10):
    t = time.time()
    while not cond() and time.time() - t < secs:
        qapp.processEvents()
        time.sleep(0.02)
    assert cond()


@pytest.fixture
def win(qapp, tmp_path, monkeypatch, github):
    import nm_common
    cfg_path = tmp_path / "cfg" / "config.json"
    cfg_path.parent.mkdir()
    cfg_path.write_text(json.dumps({"models_dir": str(tmp_path / "models"),
                                    "update": {"repo": REPO}}))
    monkeypatch.setattr(nm_common, "CONFIG_PATH", cfg_path)
    import local_ai_manager
    import nm_update_dialog
    monkeypatch.setattr(local_ai_manager, "APP_VERSION", "1.31")
    monkeypatch.setattr(nm_update_dialog, "APP_VERSION", "1.31")
    monkeypatch.setattr(nm_update, "APP_VERSION", "1.31")
    monkeypatch.setattr(nm_update_dialog, "STAGE_DIR", tmp_path / "stage")
    monkeypatch.setattr(local_ai_manager.MainWindow, "_poll_vram", lambda self: None)
    w = local_ai_manager.MainWindow()
    yield w, cfg_path
    w.vram_timer.stop()
    w.assistant.shutdown()
    w.blender_assistant.shutdown()
    w.hotkey.stop()
    w.voice.shutdown()
    w.deleteLater()


def test_ventana_buscar_saltar_y_desde_el_repo(win, qapp):
    w, cfg_path = win
    assert not w.update_btn.isVisible() and not w.auto_update_chk.isChecked()
    w.check_updates(manual=True)
    _wait(qapp, lambda: getattr(w, "_update_dialog", None) is not None)
    dlg = w._update_dialog
    assert "1.32" in dlg.findChildren(type(w.update_label))[0].text()
    assert dlg.text.toPlainText().startswith("### 1.32")
    assert not dlg.go_btn.isEnabled() and "git pull" in dlg.hint.text()   # se ejecuta desde el repo
    assert w.update_btn.text() == "⬆ 1.32" and not w.update_btn.isHidden()
    dlg.skip_btn.click()
    assert w.update_btn.isHidden()
    saved = json.loads(cfg_path.read_text())["update"]
    assert saved["skip"] == "1.32" and saved["last_check"] > 0
    w.auto_update_chk.setChecked(True)
    assert json.loads(cfg_path.read_text())["update"]["auto"] is True
    # automática con la versión saltada: no molesta
    w._update_dialog = None
    w.check_updates()
    _wait(qapp, lambda: not w._update_worker.isRunning() and "1.32" in w.update_label.text())
    assert w._update_dialog is None and w.update_btn.isHidden()


def test_ventana_actualiza_y_reinicia(win, qapp, monkeypatch, github):
    w, _ = win
    import nm_update_dialog
    monkeypatch.setattr(nm_update_dialog, "installed_app", lambda: True)
    restarted = []
    monkeypatch.setattr(w, "restart_app", lambda: restarted.append(True))
    info = nm_update.check({"update": {"repo": REPO}}, "1.31")
    w._show_update(info)
    dlg = w._update_dialog
    assert dlg.go_btn.isEnabled() and "configuración" in dlg.hint.text()
    dlg.go_btn.click()
    _wait(qapp, lambda: restarted)
    log = dlg.text.toPlainText()
    assert "Descargando v1.32" in log and "instalado" in log and "Reiniciando" in log

    # el instalador falla: se dice y no se reinicia
    tarball(github / "v1.32.tar.gz", "1.32", files={
        "install.sh": "echo roto; exit 3\n", "VERSION": "1.32", "local_ai_manager.py": ""})
    restarted.clear()
    w._show_update(info)
    dlg = w._update_dialog
    dlg.go_btn.click()
    _wait(qapp, lambda: "código 3" in dlg.text.toPlainText())
    assert not restarted and dlg.later_btn.text() == "Cerrar" and dlg.go_btn.isEnabled()


def test_ventana_sin_conexion(win, qapp, monkeypatch):
    w, _ = win
    from PySide6.QtWidgets import QMessageBox
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[2]))
    monkeypatch.setattr(nm_update, "TAGS_URL", "http://127.0.0.1:9/{repo}")
    w.check_updates()                                               # automática: en silencio
    _wait(qapp, lambda: "no se pudo" in w.update_label.text())
    assert not warned
    w.check_updates(manual=True)
    _wait(qapp, lambda: warned)
    assert "No se pudo contactar" in warned[0]
