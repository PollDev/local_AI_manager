"""Pruebas que necesitan PySide6: historial del agente y descargas reales contra un
servidor HTTP local (SHA-256 correcto, corrupto y .part de otra versión)."""
import hashlib
from pathlib import Path
import json

import pytest

pytest.importorskip("PySide6")


# ------------------------------------------------------------- historial
def test_repair_history(qapp):
    from nm_assistant import repair_history
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "a", "function": {"name": "list_dir"}},
                {"id": "b", "function": {"name": "search"}}]},
            {"role": "tool", "tool_call_id": "a", "content": "{}"}]
    repair_history(msgs)
    assert [m.get("tool_call_id") for m in msgs if m["role"] == "tool"] == ["a", "b"]
    n = len(msgs)
    repair_history(msgs)                              # idempotente
    assert len(msgs) == n


def test_worker_con_herramienta_que_falla(qapp, sandbox, monkeypatch):
    """Una llamada con argumentos rotos no debe cortar la tarea ni dejar el historial roto."""
    import nm_assistant
    from nm_filetools import FileTools
    replies = iter([
        {"choices": [{"message": {"content": "", "tool_calls": [
            {"id": "1", "function": {"name": "read_file",
                                     "arguments": json.dumps({"path": "x", "start_line": "abc"})}},
            {"id": "2", "function": {"name": "propose_rename_pattern",
                                     "arguments": json.dumps({"folder": str(sandbox), "pattern": "*",
                                                              "find": "(a)", "replace": r"\9"})}}]}}]},
        {"choices": [{"message": {"content": "Listo."}}]},
    ])
    (sandbox / "a.txt").write_text("x")
    events = []
    w = nm_assistant.AgentWorker("http://127.0.0.1:1/v1/chat/completions",
                                 [{"role": "user", "content": "hola"}],
                                 FileTools([str(sandbox)]), reasoning=True)
    monkeypatch.setattr(w, "_fetch_n_ctx", lambda: 16384)
    monkeypatch.setattr(w, "_complete", lambda extra: next(replies))
    w.event.connect(lambda kind, text: events.append((kind, text)))
    w.run()                                           # en este hilo, sin servidor real
    tools = [json.loads(m["content"]) for m in w.messages if m["role"] == "tool"]
    assert len(tools) == 2 and all("error" in t for t in tools)
    assert not any(k == "error" for k, _ in events)
    assert w.messages[-1]["content"] == "Listo."


# ------------------------------------------------------------- descargas
def run_download(items, tmp_path):
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtNetwork import QNetworkAccessManager
    from nm_downloads import Downloader
    net = QNetworkAccessManager()
    dl = Downloader(net)
    loop, result = QEventLoop(), {}
    dl.finished.connect(lambda ok, msg: (result.update(ok=ok, msg=msg), loop.quit()))
    QTimer.singleShot(20000, loop.quit)
    dl.start(items)
    loop.exec()
    return result


def test_descarga_con_sha_correcto(qapp, http_dir, tmp_path):
    root, url = http_dir
    data = b"GGUF" + b"modelo" * 200_000
    (root / "m.gguf").write_bytes(data)
    dest = tmp_path / "models" / "m.gguf"
    r = run_download([(f"{url}/m.gguf", dest, len(data), hashlib.sha256(data).hexdigest())],
                     tmp_path)
    assert r["ok"] and dest.read_bytes() == data
    assert not (dest.parent / "m.gguf.part").exists()
    assert not (dest.parent / "m.gguf.part.sha256").exists()


def test_descarga_corrupta_se_rechaza(qapp, http_dir, tmp_path):
    root, url = http_dir
    data = b"x" * 100_000
    (root / "m.gguf").write_bytes(data)
    dest = tmp_path / "models" / "m.gguf"
    r = run_download([(f"{url}/m.gguf", dest, len(data), "0" * 64)], tmp_path)
    assert not r["ok"] and "SHA-256" in r["msg"]
    assert not dest.exists() and not (dest.parent / "m.gguf.part").exists()


def test_part_de_otra_version_se_descarta(qapp, http_dir, tmp_path):
    root, url = http_dir
    new = b"GGUF" + b"N" * 100_000
    (root / "m.gguf").write_bytes(new)
    dest = tmp_path / "models" / "m.gguf"
    dest.parent.mkdir(parents=True)
    (dest.parent / "m.gguf.part").write_bytes(b"O" * 40_000)          # mitad de la versión vieja
    (dest.parent / "m.gguf.part.sha256").write_text("1" * 64)
    r = run_download([(f"{url}/m.gguf", dest, len(new), hashlib.sha256(new).hexdigest())],
                     tmp_path)
    assert r["ok"] and dest.read_bytes() == new


def test_reanudar_misma_version(qapp, http_dir, tmp_path):
    root, url = http_dir
    data = b"GGUF" + bytes(range(256)) * 1000
    (root / "m.gguf").write_bytes(data)
    dest = tmp_path / "models" / "m.gguf"
    dest.parent.mkdir(parents=True)
    digest = hashlib.sha256(data).hexdigest()
    (dest.parent / "m.gguf.part").write_bytes(data[:100_000])
    (dest.parent / "m.gguf.part.sha256").write_text(digest)
    r = run_download([(f"{url}/m.gguf", dest, len(data), digest)], tmp_path)
    assert r["ok"] and dest.read_bytes() == data


# ------------------------------------------------------------- motor
def _fake_engine(path, version="1", ok=True):
    import io
    import tarfile
    script = f"#!/bin/sh\necho 'version: {version}'\nexit {0 if ok else 1}\n".encode()
    with tarfile.open(path, "w:gz") as tf:
        ti = tarfile.TarInfo("build/bin/llama-server")
        ti.size, ti.mode = len(script), 0o755
        tf.addfile(ti, io.BytesIO(script))
    return path


def _install(dlg, tag, arc):
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    orig = dlg._set_busy

    def busy(b):
        orig(b)
        if not b:
            loop.quit()
    dlg._set_busy = busy
    QTimer.singleShot(15000, loop.quit)
    dlg._extract_engine(tag, "cpu", [arc])
    loop.exec()
    dlg._set_busy = orig
    return dlg.status.text()


def test_instalacion_motor(qapp, tmp_path, monkeypatch):
    import nm_downloads
    from PySide6.QtNetwork import QNetworkAccessManager
    eng = tmp_path / "llama.cpp"
    eng.mkdir()
    monkeypatch.setattr(nm_downloads, "ENGINE_DIR", eng)
    monkeypatch.setattr(nm_downloads, "save_config", lambda cfg: None)
    monkeypatch.setattr(nm_downloads, "gpu_info", lambda: None)
    monkeypatch.setattr(nm_downloads.DownloadsDialog, "_fetch_remote_all", lambda self: None)
    cfg = {"models_dir": str(tmp_path / "models"), "custom_models": []}
    dlg = nm_downloads.DownloadsDialog(cfg, QNetworkAccessManager())

    assert "instalado" in _install(dlg, "b1", _fake_engine(tmp_path / "a.tgz", "b1"))
    assert cfg["engine"]["tag"] == "b1" and "engine_prev" not in cfg

    assert "instalado" in _install(dlg, "b2", _fake_engine(tmp_path / "b.tgz", "b2"))
    assert cfg["engine"]["tag"] == "b2" and cfg["engine_prev"]["tag"] == "b1"
    assert Path(cfg["engine_prev"]["path"]).is_file()           # la anterior se conserva

    # reinstalar la misma versión no pisa la carpeta en uso
    used = cfg["engine"]["path"]
    assert "instalado" in _install(dlg, "b2", _fake_engine(tmp_path / "c.tgz", "b2"))
    assert cfg["engine"]["path"] != used and "b2-cpu-2" in cfg["engine"]["path"]
    assert len([d for d in eng.iterdir()]) == 2                  # activa + anterior

    # una versión que no arranca no sustituye a la buena
    good = cfg["engine"]["path"]
    msg = _install(dlg, "b3", _fake_engine(tmp_path / "d.tgz", "b3", ok=False))
    assert "no arranca" in msg and cfg["engine"]["path"] == good
    assert not (eng / "b3-cpu").exists()

    # volver a la anterior
    monkeypatch.setattr(nm_downloads.QMessageBox, "question",
                        lambda *a, **k: nm_downloads.QMessageBox.Yes)
    prev_tag = cfg["engine_prev"]["tag"]
    dlg.use_previous_engine()
    assert cfg["engine"]["tag"] == prev_tag


def test_motor_malicioso_rechazado(qapp, tmp_path, monkeypatch):
    import io
    import tarfile
    import nm_downloads
    from PySide6.QtNetwork import QNetworkAccessManager
    eng = tmp_path / "llama.cpp"
    eng.mkdir()
    monkeypatch.setattr(nm_downloads, "ENGINE_DIR", eng)
    monkeypatch.setattr(nm_downloads, "gpu_info", lambda: None)
    monkeypatch.setattr(nm_downloads.DownloadsDialog, "_fetch_remote_all", lambda self: None)
    arc = tmp_path / "mal.tgz"
    with tarfile.open(arc, "w:gz") as tf:
        ti = tarfile.TarInfo("../../escapado")
        ti.size = 1
        tf.addfile(ti, io.BytesIO(b"x"))
    dlg = nm_downloads.DownloadsDialog({"models_dir": str(tmp_path), "custom_models": []},
                                       QNetworkAccessManager())
    msg = _install(dlg, "bX", arc)
    assert "seguridad" in msg or "Error" in msg
    assert not (tmp_path / "escapado").exists() and not any(eng.iterdir())


# ------------------------------------------------------------- args por modelo
def test_args_extra_por_modelo(qapp, tmp_path, monkeypatch):
    import json as _json
    import nm_common
    models = tmp_path / "models"
    (models / "mistral").mkdir(parents=True)
    a = models / "mistral" / "Ministral-3-8B-Instruct-2512-Q4_K_M.gguf"
    b = models / "Qwen3.5-4B-Q4_K_M.gguf"
    for m in (a, b):
        m.write_bytes(b"GGUF")
    cfg_path = tmp_path / "cfg" / "config.json"
    cfg_path.parent.mkdir()
    # config de la 1.3: args en el perfil
    cfg_path.write_text(_json.dumps({"models_dir": str(models), "profiles": {
        "Torre": {"model": str(b), "extra_args": "--n-cpu-moe 4"}}}))
    monkeypatch.setattr(nm_common, "CONFIG_PATH", cfg_path)
    import nemotron_manager
    monkeypatch.setattr(nemotron_manager.MainWindow, "_poll_vram", lambda self: None)
    w = nemotron_manager.MainWindow()
    try:
        assert w.extra_edit.text() == "--n-cpu-moe 4"            # migrado al modelo del perfil
        w.model_combo.setCurrentIndex(w.model_combo.findData(str(a)))
        assert w.extra_edit.text() == ""                         # Ministral aún no tiene args
        w.extra_edit.setText("--temp 0.15 --top-p 1")
        w.model_combo.setCurrentIndex(w.model_combo.findData(str(b)))
        assert w.extra_edit.text() == "--n-cpu-moe 4"
        w.model_combo.setCurrentIndex(w.model_combo.findData(str(a)))
        assert w.extra_edit.text() == "--temp 0.15 --top-p 1"
        assert "los de Args extra" in w.sampling_label.text()       # sus valores mandan
        w._refresh_models()                                      # recargar la lista no los pierde
        assert w.extra_edit.text() == "--temp 0.15 --top-p 1"
        saved = _json.loads(cfg_path.read_text())["model_args"]
        assert saved == {"mistral/Ministral-3-8B-Instruct-2512-Q4_K_M.gguf": "--temp 0.15 --top-p 1",
                         "Qwen3.5-4B-Q4_K_M.gguf": "--n-cpu-moe 4"}
        w.extra_edit.setText("")                                 # vaciar = olvidar
        w._save_profile()
        assert "mistral/Ministral-3-8B-Instruct-2512-Q4_K_M.gguf" not in w.cfg["model_args"]
    finally:
        w.vram_timer.stop()
        w.assistant.shutdown()
        w.blender_assistant.shutdown()
        w.deleteLater()
