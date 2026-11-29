"""1.12: la app pasa de Nemotron Manager a Local AI Manager (migración de carpetas y puente)."""
import json
import sys
from pathlib import Path

import pytest

import nm_blender
import nm_common


@pytest.fixture
def homes(tmp_path, monkeypatch):
    old_cfg = tmp_path / ".config" / "nemotron-manager"
    old_data = tmp_path / ".local" / "share" / "nemotron-manager"
    new_cfg = tmp_path / ".config" / "local-ai-manager"
    new_data = tmp_path / ".local" / "share" / "local-ai-manager"
    (old_data / "llama.cpp" / "b9000").mkdir(parents=True)
    (old_data / "llama.cpp" / "b9000" / "llama-server").write_text("bin")
    (old_data / "venv" / "bin").mkdir(parents=True)
    (old_data / "app").mkdir()
    (old_data / "backups").mkdir()
    (old_data / "undo.json").write_text(json.dumps(
        [{"backup": str(old_data / "backups" / "a.py")}]))
    old_cfg.mkdir(parents=True)
    (old_cfg / "config.json").write_text(json.dumps({
        "engine": {"active": str(old_data / "llama.cpp" / "b9000")},
        "notes": "~/.local/share/nemotron-manager/blender_checkpoints",
        "models_dir": "~/models"}))
    (old_cfg / "blender_bridge.json").write_text('{"port": 27560, "key": "k"}')
    monkeypatch.setattr(nm_common, "CONFIG_PATH", new_cfg / "config.json")
    monkeypatch.setattr(nm_common, "DATA_DIR", new_data)
    return old_cfg, old_data, new_cfg, new_data


def _migrate(homes, **kw):
    old_cfg, old_data, *_ = homes
    return nm_common.migrate_legacy(legacy_config=old_cfg, legacy_data=old_data, **kw)


def test_migra_configuracion_y_datos(homes):
    old_cfg, old_data, new_cfg, new_data = homes
    done = _migrate(homes, drop=("venv", "app"))
    assert not old_cfg.exists() and not old_data.exists()
    assert (new_cfg / "blender_bridge.json").exists()                 # la clave del puente
    assert (new_data / "llama.cpp" / "b9000" / "llama-server").exists()   # el motor se queda
    assert not (new_data / "venv").exists() and not (new_data / "app").exists()
    cfg = json.loads((new_cfg / "config.json").read_text())
    assert cfg["engine"]["active"] == str(new_data / "llama.cpp" / "b9000")
    assert cfg["notes"] == "~/.local/share/local-ai-manager/blender_checkpoints"
    assert cfg["models_dir"] == "~/models"
    assert json.loads((new_data / "undo.json").read_text())[0]["backup"] == \
        str(new_data / "backups" / "a.py")
    assert len(done) == 4
    assert _migrate(homes) == []                                      # la segunda vez, nada


def test_no_pisa_carpetas_nuevas(homes):
    old_cfg, old_data, new_cfg, new_data = homes
    new_cfg.mkdir(parents=True)
    (new_cfg / "config.json").write_text("{}")
    new_data.mkdir(parents=True)
    _migrate(homes)
    assert old_cfg.exists() and old_data.exists()
    assert (new_cfg / "config.json").read_text() == "{}"


def test_no_mueve_los_datos_si_se_ejecuta_desde_ellos(homes, monkeypatch):
    old_cfg, old_data, new_cfg, new_data = homes
    monkeypatch.setattr(sys, "prefix", str(old_data / "venv"))       # lanzador antiguo
    _migrate(homes)
    assert old_data.exists() and not new_data.exists()
    assert new_cfg.exists()                                           # la configuración sí


def test_sin_instalacion_antigua(tmp_path, monkeypatch):
    monkeypatch.setattr(nm_common, "CONFIG_PATH", tmp_path / "n" / "config.json")
    monkeypatch.setattr(nm_common, "DATA_DIR", tmp_path / "d")
    assert nm_common.migrate_legacy(legacy_config=tmp_path / "x",
                                    legacy_data=tmp_path / "y") == []


def test_puente_antiguo_se_retira(tmp_path):
    scripts = tmp_path / "Nube" / "scripts"
    old = scripts / "addons" / "nemotron_bridge"
    old.mkdir(parents=True)
    (old / "__init__.py").write_text("# viejo")
    info = {"script_dirs": [{"name": "Nube", "path": str(scripts)}],
            "user_scripts": str(tmp_path / "cfg" / "scripts"), "user_default": ""}
    targets = nm_blender.install_targets(info)
    assert all(Path(t["dir"]).name == "local_ai_bridge" for t in targets)
    keep = Path(targets[0]["dir"])
    assert old in nm_blender._old_copies(info, keep)
    assert "nemotron_bridge" in nm_blender._ENABLE_SCRIPT
    assert "nemotron_bridge" in nm_blender._INFO_SCRIPT


def test_nombres_nuevos():
    assert nm_common.APP_ID == "local-ai-manager"
    src = (Path(nm_blender.__file__).parent / "blender_bridge" / "__init__.py").read_text()
    assert 'bl_category = "Local AI"' in src and "nemotron-manager" not in src
    man = (Path(nm_blender.__file__).parent / "blender_bridge" / "blender_manifest.toml").read_text()
    assert 'id = "local_ai_bridge"' in man
