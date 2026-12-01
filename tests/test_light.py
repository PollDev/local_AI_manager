"""Perfil Ligero: elegir el modelo pequeño y cambiar de perfil (y reiniciar el servidor)."""
import json
from pathlib import Path

import pytest

import nm_common
from nm_common import LIGHT_CTX, LIGHT_PROFILE, light_profile, model_params, pick_light_model


def gguf(p: Path, size: int = 4) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "wb") as f:
        f.write(b"GGUF")
        if size > 4:
            f.truncate(size)                      # archivo disperso: no ocupa disco
    return p


def test_parametros_por_el_nombre():
    assert model_params("Qwen3.5-4B-Q4_K_M.gguf") == 4.0
    assert model_params("NVIDIA-Nemotron-Nano-9B-v2-Q4_K_M.gguf") == 9.0
    assert model_params("Nemotron-3-Nano-30B-A3B-Q4_K_M.gguf") == 30.0     # MoE: el total
    assert model_params("Qwen3.6-35B-A3B-UD-Q4_K_XL.gguf") == 35.0
    assert model_params("qwen3-1.7b-q8_0.gguf") == 1.7
    assert model_params("mmproj-BF16.gguf") is None
    assert model_params("mi-modelo-Q4_K_M.gguf") is None


def test_elige_el_mejor_modelo_pequeno(tmp_path):
    g = 1024 ** 3
    big = gguf(tmp_path / "Qwen3.5-9B-Q4_K_M.gguf", int(5.5 * g))
    moe = gguf(tmp_path / "Nemotron-3-Nano-30B-A3B-Q4_K_M.gguf", 4 * 1024)  # pequeño solo de prueba
    tiny = gguf(tmp_path / "Qwen3-1.7B-Q4_K_M.gguf", int(1.1 * g))
    four = gguf(tmp_path / "Nemotron-3-Nano-4B-Q4_K_M.gguf", int(2.6 * g))
    assert pick_light_model([big, moe, tiny, four]) == four             # el mayor que cabe
    assert pick_light_model([big, moe, tiny]) == tiny
    assert pick_light_model([big, moe]) is None
    # sin tamaño en el nombre: el archivo más grande que no pase de 4 GB
    a = gguf(tmp_path / "x" / "mio-Q4.gguf", int(3 * g))
    b = gguf(tmp_path / "x" / "otro-Q8.gguf", int(6 * g))
    assert pick_light_model([a, b]) == a
    assert pick_light_model([tmp_path / "no-existe-2B.gguf"]) is None


def test_perfil_ligero():
    p = light_profile("/m/a.gguf", {"port": 8090, "ctx": 32768})
    assert p["model"] == "/m/a.gguf" and p["ngl"] == -1 and p["ctx"] == LIGHT_CTX
    assert p["port"] == 8090 and p["reasoning"] is False and p["hostname"] == ""


# --------------------------------------------------------------- ventana
@pytest.fixture
def win(qapp, tmp_path, monkeypatch):
    models = tmp_path / "models"
    big = gguf(models / "Qwen3.5-9B-Q4_K_M.gguf")
    cfg_path = tmp_path / "cfg" / "config.json"
    cfg_path.parent.mkdir()
    cfg_path.write_text(json.dumps({"models_dir": str(models), "profiles": {
        "Sobremesa": {"model": str(big), "ctx": 32768, "port": 8091}}}))
    monkeypatch.setattr(nm_common, "CONFIG_PATH", cfg_path)
    import local_ai_manager
    monkeypatch.setattr(local_ai_manager.MainWindow, "_poll_vram", lambda self: None)
    w = local_ai_manager.MainWindow()
    yield w, models, cfg_path
    w.vram_timer.stop()
    w.assistant.shutdown()
    w.blender_assistant.shutdown()
    w.hotkey.stop()
    w.voice.shutdown()
    w.deleteLater()


def test_sin_modelo_pequeno_ofrece_descargas(win, monkeypatch):
    w, models, _ = win
    from PySide6.QtWidgets import QMessageBox
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2])
                        or QMessageBox.No)
    w.light_btn.click()
    assert asked and "4B" in asked[0]
    assert not w.light_btn.isChecked() and w.current_profile == "Sobremesa"
    assert LIGHT_PROFILE not in w.cfg["profiles"]


def test_entrar_y_salir_del_perfil_ligero(win):
    w, models, cfg_path = win
    small = gguf(models / "Nemotron-3-Nano-4B-Q4_K_M.gguf")
    seen = []
    w.lightChanged.connect(seen.append)
    w.blender_assistant.light_btn.click()                    # desde el asistente de Blender
    assert w.current_profile == LIGHT_PROFILE and w.light_btn.isChecked()
    assert w.blender_assistant.light_btn.isChecked() and seen[-1] is True
    assert w.model_combo.currentData() == str(small)
    assert (w.ctx_spin.value(), w.ngl_spin.value(), w.port_spin.value()) == (LIGHT_CTX, -1, 8091)
    assert not w.reasoning_chk.isChecked()
    assert w.profile_combo.findText(LIGHT_PROFILE) >= 0
    w.ctx_spin.setValue(12288)                               # se puede ajustar como cualquiera
    w.light_btn.click()
    assert w.current_profile == "Sobremesa" and not w.light_btn.isChecked() and seen[-1] is False
    assert w.ctx_spin.value() == 32768
    saved = json.loads(cfg_path.read_text())
    assert saved["profiles"][LIGHT_PROFILE]["ctx"] == 12288 and saved["light_return"] == "Sobremesa"
    w.light_btn.click()
    assert w.ctx_spin.value() == 12288                        # recuerda lo ajustado
    # elegir Ligero en el desplegable también marca el botón
    w.profile_combo.setCurrentText("Sobremesa")
    assert not w.blender_assistant.light_btn.isChecked()


def test_reinicia_el_servidor_si_estaba_en_marcha(win, monkeypatch):
    w, models, _ = win
    gguf(models / "Qwen3.5-4B-Q4_K_M.gguf")
    from PySide6.QtCore import QProcess
    calls = []

    class Proc:
        def state(self):
            return QProcess.Running

    monkeypatch.setattr(w, "proc", Proc())
    monkeypatch.setattr(w, "stop_server", lambda blocking=False: calls.append(("stop", blocking)))
    monkeypatch.setattr(w, "start_server",
                        lambda: calls.append(("start", w.current_profile, w.ctx_spin.value())))
    assert w.set_light(True)
    assert calls == [("stop", True), ("start", LIGHT_PROFILE, LIGHT_CTX)]
    assert "Reiniciando" in w.statusBar().currentMessage()
    import local_ai_manager
    w.state = local_ai_manager.LOADING                        # cargando: no se cambia
    assert not w.set_light(False) and w.current_profile == LIGHT_PROFILE


def test_repara_el_perfil_si_su_modelo_ya_no_esta(win):
    w, models, _ = win
    gone = gguf(models / "Qwen3-4B-Q4_K_M.gguf")
    w.set_light(True)
    w.set_light(False)
    gone.unlink()
    new = gguf(models / "Nemotron-3-Nano-4B-Q4_K_M.gguf")
    w._refresh_models()
    assert w.set_light(True)
    assert w.model_combo.currentData() == str(new)
