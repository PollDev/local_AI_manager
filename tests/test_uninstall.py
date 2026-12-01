"""1.13: desinstalador (`install.sh --uninstall`) y sus ayudas en Python (nm_uninstall)."""
import json
import os
import subprocess
from pathlib import Path

import pytest

import nm_blender
import nm_uninstall

REPO = Path(__file__).resolve().parent.parent

DUMP = """[/]
custom-list=['custom0', 'custom1', '__dummy__']

[custom-keybindings/custom0]
binding=['<Super>v']
command='/home/usuario/.local/bin/local-ai-manager --talk'
name='Hablar con la IA'

[custom-keybindings/custom1]
binding=['<Super>t']
command='gnome-terminal'
name='Terminal'

[custom-keybindings/custom2]
binding=['<Super>m']
command='/home/usuario/.local/bin/nemotron-manager --do "pon YouTube Music"'
name='Música'
"""


# ------------------------------------------------------------------ atajos
def test_lee_los_atajos_de_cinnamon():
    order, items = nm_uninstall.parse_shortcuts(DUMP)
    assert order == ["custom0", "custom1", "__dummy__"]
    assert items["custom1"]["command"] == "gnome-terminal"
    found = nm_uninstall.app_shortcuts(DUMP)
    assert [(k, n) for k, n, _c in found] == [("custom0", "Hablar con la IA"),
                                             ("custom2", "Música")]
    assert nm_uninstall.app_shortcuts("") == []


def _fake_bin(tmp_path, name, body):
    d = tmp_path / "bin"
    d.mkdir(exist_ok=True)
    f = d / name
    f.write_text("#!/bin/sh\n" + body)
    f.chmod(0o755)
    return d


def test_quita_solo_los_atajos_de_la_app(tmp_path, monkeypatch):
    log = tmp_path / "dconf.txt"
    d = _fake_bin(tmp_path, "dconf", f'printf "%s\\n" "$*" >> {log}\n')
    monkeypatch.setenv("PATH", f"{d}:{os.environ['PATH']}")
    lines = nm_uninstall.remove_shortcuts(DUMP)
    assert lines == ["✓ Quitado el atajo «Hablar con la IA»", "✓ Quitado el atajo «Música»"]
    calls = log.read_text().splitlines()
    assert calls[0] == ("write /org/cinnamon/desktop/keybindings/custom-list "
                        "['custom1', '__dummy__']")
    assert calls[1:] == [
        "reset -f /org/cinnamon/desktop/keybindings/custom-keybindings/custom0/",
        "reset -f /org/cinnamon/desktop/keybindings/custom-keybindings/custom2/"]
    assert nm_uninstall.remove_shortcuts(DUMP.split("[custom-keybindings/custom0]")[0]) == []


# ------------------------------------------------------------------ puente
@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setattr(nm_blender, "DATA_DIR", tmp_path / "data")
    return h


def _info(home):
    return {"version": "5.2.5", "binary": "/opt/blender/blender",
            "script_dirs": [{"name": "Nube", "path": str(home / "Nube/scripts")}],
            "user_scripts": str(home / ".config/blender/5.2/scripts"),
            "user_default": str(home / ".config/blender/5.2/extensions/user_default"),
            "enabled": ["local_ai_bridge"]}


def _copy(d: Path):
    d.mkdir(parents=True)
    (d / "__init__.py").write_text("# puente")
    return d


def test_encuentra_todas_las_copias_del_puente(home):
    nube = _copy(home / "Nube/scripts/addons/local_ai_bridge")
    old = _copy(home / "Nube/scripts/addons/nemotron_bridge")
    ext = _copy(home / ".config/blender/5.2/extensions/user_default/local_ai_bridge")
    flat = _copy(home / ".var/app/org.blender.Blender/config/blender/4.2/scripts/addons/"
                        "local_ai_bridge")
    (home / "Nube/scripts/addons/otro_addon").mkdir()
    (home / "Nube/scripts/addons/local_ai_bridge_vacio").mkdir()
    assert set(nm_uninstall.bridge_copies(_info(home))) == {nube, old, ext, flat}
    # sin Blender no se conoce el directorio de Nube, pero sí los de siempre
    assert set(nm_uninstall.bridge_copies(None)) == {ext, flat}


def test_quita_el_puente_de_las_preferencias_y_los_archivos(home, tmp_path):
    log = tmp_path / "blender.txt"
    fake = tmp_path / "blender"
    fake.write_text(f"""#!/bin/sh
for a in "$@"; do case "$a" in *_blender_task.py)
  grep -q NM_UNINSTALL "$a" && grep -q addon_disable "$a" && echo disable >> {log}
  echo 'NMJSON:{{"disabled": ["local_ai_bridge"], "error": null}}' ;;
esac; done
""")
    fake.chmod(0o755)
    nube = _copy(home / "Nube/scripts/addons/local_ai_bridge")
    state = {"cmd": [str(fake)], "info": _info(home), "enabled": ["local_ai_bridge"],
             "copies": nm_uninstall.bridge_copies(_info(home))}
    lines = nm_uninstall.remove_bridge(state)
    assert log.read_text() == "disable\n"
    assert not nube.exists()
    assert lines == ["✓ Desactivado en las preferencias de Blender: local_ai_bridge",
                     f"✓ Quitado {nube}"]
    # Blender que falla: se dice, y los archivos se quitan igual
    fake.write_text("#!/bin/sh\necho 'Error: roto'\nexit 1\n")
    nube = _copy(home / "Nube/scripts/addons/local_ai_bridge")
    state["copies"] = [nube]
    lines = nm_uninstall.remove_bridge(state)
    assert lines[0].startswith("⚠ No se pudo desactivar en Blender") and not nube.exists()


def test_cli_lista_sin_blender(home, monkeypatch, capsys):
    monkeypatch.setattr(nm_uninstall, "_blender_cmd", lambda: None)
    assert nm_uninstall.main(["bridge-list"]) == 1
    ext = _copy(home / ".config/blender/5.2/scripts/addons/local_ai_bridge")
    assert nm_uninstall.main(["bridge-list"]) == 0
    out = capsys.readouterr().out
    assert "no encuentro Blender" in out and str(ext) in out
    assert nm_uninstall.main(["nada"]) == 2


# ------------------------------------------------------------------ install.sh
@pytest.fixture
def installed(tmp_path):
    """Una instalación completa en un HOME falso."""
    h = tmp_path / "home"
    base = h / ".local/share/local-ai-manager"
    for d in ("app", "venv/bin", "llama.cpp/b9000", "downloads", "backups",
              "blender_checkpoints", "run"):
        (base / d).mkdir(parents=True)
    (base / "app/VERSION").write_text("1.13\n")
    (base / "llama.cpp/b9000/llama-server").write_text("bin")
    (base / "undo.json").write_text("[]")
    (base / "blender_checkpoints/rig.blend").write_text("blend")
    (base / "local_ai_bridge.zip").write_text("zip")
    (base / "app.log").write_text("log")
    cfg = h / ".config/local-ai-manager"
    cfg.mkdir(parents=True)
    (cfg / "config.json").write_text(json.dumps({"models_dir": "~/modelos"}))
    (cfg / "contexto.md").write_text("Soy Ana")
    (h / "modelos/voz").mkdir(parents=True)
    (h / "modelos/qwen.gguf").write_text("GGUF")
    (h / ".local/bin").mkdir(parents=True)
    (h / ".local/bin/local-ai-manager").write_text("#!/bin/sh\n")
    (h / ".local/bin/nemotron-manager").write_text('exec "$HOME/.local/bin/local-ai-manager"\n')
    (h / ".local/share/applications").mkdir(parents=True)
    (h / ".local/share/applications/local-ai-manager.desktop").write_text("[Desktop Entry]")
    _copy(h / ".config/blender/5.2/scripts/addons/local_ai_bridge")
    nmh = h / ".config/BraveSoftware/Brave-Browser/NativeMessagingHosts"
    nmh.mkdir(parents=True)
    (nmh / "com.localaimanager.browser.json").write_text("{}")
    (nmh / "otro.programa.json").write_text("{}")             # de otra extensión: se queda
    (base / "browser_host").write_text("#!/bin/sh\n")
    (base / "browser_ext").mkdir()
    return h


def _apt_stubs(stub, installed=(), drags=None):
    """dpkg-query, apt-get y sudo de mentira: `installed` son los paquetes instalados,
    `drags` lo que se llevaría cada uno al quitarlo; sudo apunta lo que se le pide."""
    drags = drags or {}
    lines = "".join(f"{p}|ii \n" for p in installed)
    sim = "\n".join(f'  {p}) printf "Remv {p} [1]\\n' + "".join(f"Remv {d} [1]\\n"
                                                                 for d in drags.get(p, []))
                    + '" ;;' for p in installed)
    files = {
        "dpkg-query": f"printf '{lines}'\n",
        "apt-get": f'[ "$1" = "-s" ] || exit 9\ncase "$3" in\n{sim}\n  *) exit 100 ;;\nesac\n',
        "sudo": f'printf "%s\\n" "$*" >> {stub}/sudo.log\n',
    }
    for name, body in files.items():
        (stub / name).write_text("#!/bin/sh\n" + body)
        (stub / name).chmod(0o755)


def _uninstall(home, tmp_path, answers: str, running=False, apt=None):
    stub = tmp_path / "stub"
    stub.mkdir(exist_ok=True)
    (stub / "pgrep").write_text(f"#!/bin/sh\nexit {0 if running else 1}\n")
    (stub / "pgrep").chmod(0o755)
    _apt_stubs(stub, **(apt or {}))
    env = {"HOME": str(home), "PATH": f"{stub}:/usr/bin:/bin", "LANG": "C.UTF-8"}
    return subprocess.run(["bash", str(REPO / "install.sh"), "--uninstall"], input=answers,
                          capture_output=True, text=True, env=env, timeout=60)


def test_desinstala_todo(installed, tmp_path):
    # seguir, puente, motor, deshacer, restauración, configuración, modelos
    r = _uninstall(installed, tmp_path, "s\ns\ns\ns\ns\ns\ns\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (installed / ".local/share/local-ai-manager").exists()
    assert not (installed / ".config/local-ai-manager").exists()
    assert not (installed / "modelos").exists()
    assert not (installed / ".local/bin/local-ai-manager").exists()
    assert not (installed / ".local/bin/nemotron-manager").exists()
    assert not (installed / ".local/share/applications/local-ai-manager.desktop").exists()
    assert not (installed / ".config/blender/5.2/scripts/addons/local_ai_bridge").exists()
    nmh = installed / ".config/BraveSoftware/Brave-Browser/NativeMessagingHosts"
    assert not (nmh / "com.localaimanager.browser.json").exists()
    assert (nmh / "otro.programa.json").exists()
    assert "✓ Local AI Manager desinstalado." in r.stdout
    assert "Se queda en tu equipo" not in r.stdout


def test_por_defecto_conserva_tus_datos(installed, tmp_path):
    r = _uninstall(installed, tmp_path, "\n" * 10)
    assert r.returncode == 0, r.stdout + r.stderr
    base = installed / ".local/share/local-ai-manager"
    for gone in ("app", "venv", "llama.cpp", "downloads", "run", "app.log",
                 "local_ai_bridge.zip"):
        assert not (base / gone).exists(), gone
    assert (base / "undo.json").exists() and (base / "backups").is_dir()
    assert (base / "blender_checkpoints/rig.blend").exists()
    assert (installed / ".config/local-ai-manager/contexto.md").read_text() == "Soy Ana"
    assert (installed / "modelos/qwen.gguf").exists()
    assert not (installed / ".local/bin/local-ai-manager").exists()
    assert not (installed / ".config/blender/5.2/scripts/addons/local_ai_bridge").exists()
    assert "Se queda en tu equipo" in r.stdout and str(installed / "modelos") in r.stdout


def test_instalacion_recien_hecha_sin_motor_ni_datos(tmp_path):
    """Solo app, venv, lanzador y menú: antes se cortaba al no tener nada que medir."""
    h = tmp_path / "home"
    base = h / ".local/share/local-ai-manager"
    (base / "app").mkdir(parents=True)
    (base / "venv").mkdir()
    (h / ".local/bin").mkdir(parents=True)
    (h / ".local/bin/local-ai-manager").write_text("#!/bin/sh\n")
    r = _uninstall(h, tmp_path, "\n" * 10)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "✓ Local AI Manager desinstalado." in r.stdout
    assert not base.exists() and not (h / ".local/bin/local-ai-manager").exists()
    assert "Se queda en tu equipo" not in r.stdout


def test_no_quita_nada_si_no_sigues(installed, tmp_path):
    r = _uninstall(installed, tmp_path, "n\n")
    assert r.returncode == 0 and "No se ha quitado nada" in r.stdout
    assert (installed / ".local/share/local-ai-manager/app").is_dir()
    assert (installed / ".local/bin/local-ai-manager").exists()


def test_no_desinstala_con_la_app_abierta(installed, tmp_path):
    r = _uninstall(installed, tmp_path, "s\n" * 8, running=True)
    assert r.returncode == 1 and "Cierra Local AI Manager" in r.stdout
    assert (installed / ".local/share/local-ai-manager/app").is_dir()


def test_respeta_otro_nemotron_manager_y_la_carpeta_personal(installed, tmp_path):
    (installed / ".local/bin/nemotron-manager").write_text("#!/bin/sh\necho otra cosa\n")
    (installed / ".config/local-ai-manager/config.json").write_text(
        json.dumps({"models_dir": "~"}))
    r = _uninstall(installed, tmp_path, "s\ns\ns\nn\nn\nn\ns\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (installed / ".local/bin/nemotron-manager").exists()
    assert "es tu carpeta personal: no la borro" in r.stdout
    assert installed.is_dir() and (installed / "modelos").exists()


def test_argumento_desconocido_y_install_sh_de_la_app(installed, tmp_path):
    r = subprocess.run(["bash", str(REPO / "install.sh"), "--algo"], capture_output=True,
                       text=True, env={"HOME": str(installed), "PATH": "/usr/bin:/bin"})
    assert r.returncode == 2 and "--uninstall" in r.stdout
    app = installed / ".local/share/local-ai-manager/app"
    (app / "install.sh").write_bytes((REPO / "install.sh").read_bytes())
    r = subprocess.run(["bash", str(app / "install.sh")], capture_output=True, text=True,
                       env={"HOME": str(installed), "PATH": "/usr/bin:/bin"})
    assert r.returncode == 1 and "solo sirve para --uninstall" in r.stdout


def test_la_app_lanza_el_desinstalador(monkeypatch, qapp):
    import local_ai_manager
    called = {}
    monkeypatch.setattr(local_ai_manager.os, "execvp",
                        lambda f, args: called.setdefault("args", args))
    monkeypatch.setattr(local_ai_manager.sys, "argv", ["local-ai-manager", "--uninstall"])
    local_ai_manager.main()
    assert called["args"] == ["bash", str(REPO / "install.sh"), "--uninstall"]


# ------------------------------------------------------------------ paquetes de sistema
APT = {"installed": ["libxcb-cursor0", "wmctrl", "xdotool", "bubblewrap", "python3.12-venv",
                     "python3-venv"],
       "drags": {"bubblewrap": ["flatpak"], "python3.12-venv": ["python3-venv"]}}


def test_plan_de_paquetes(home, tmp_path, monkeypatch):
    monkeypatch.setattr(nm_uninstall, "VENV_PACKAGE", "python3.12-venv")
    stub = tmp_path / "stub"
    stub.mkdir()
    _apt_stubs(stub, **APT)
    monkeypatch.setenv("PATH", f"{stub}:/usr/bin:/bin")
    rec = nm_uninstall.packages_record()
    rec.parent.mkdir(parents=True, exist_ok=True)
    rec.write_text("xdotool\nwmctrl\npython3.12-venv\n")
    plan = {p["pkg"]: p for p in nm_uninstall.package_plan()}
    assert list(plan) == APT["installed"]
    assert plan["xdotool"]["ours"] and not plan["libxcb-cursor0"]["ours"]
    assert plan["bubblewrap"]["blocked"] == ["flatpak"]          # flatpak no es de la app
    assert plan["python3.12-venv"]["also"] == ["python3-venv"]
    assert plan["python3.12-venv"]["blocked"] == []
    assert "Órdenes" in plan["xdotool"]["why"]
    assert "entorno virtual" in plan["python3.12-venv"]["why"]


def test_sin_dpkg_no_hay_paquetes(home, tmp_path, monkeypatch):
    empty = tmp_path / "vacio"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    assert nm_uninstall.package_plan() == []
    assert nm_uninstall.main(["packages-list"]) == 1


def test_pregunta_por_cada_paquete(installed, tmp_path):
    cfg = installed / ".config/local-ai-manager"
    (cfg / "system-packages.txt").write_text("xdotool\nwmctrl\n")
    # seguir, puente, motor, deshacer, restauración, configuración (no), modelos (no);
    # paquetes: libxcb-cursor0 no, wmctrl no, xdotool sí, python3.12-venv no, python3-venv sí
    r = _uninstall(installed, tmp_path, "s\ns\ns\nn\nn\nn\nn\n" + "n\nn\ns\nn\ns\n",
                   apt=APT)
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout
    assert "PySide6" in out and "entorno virtual" in out
    assert "· xdotool: escribir dentro de otras apps (Órdenes)." in out
    assert out.count("Lo instaló el instalador de Local AI Manager.") == 2
    assert "seguramente ya lo tenías" in out
    assert "✗ No lo ofrezco: con él se quitaría también flatpak." in out
    assert out.count("No lo ofrezco") == 1
    assert "Con él se quitaría también python3-venv." in out
    assert (tmp_path / "stub/sudo.log").read_text() == "apt-get remove xdotool python3-venv\n"
    assert (cfg / "system-packages.txt").read_text() == "wmctrl\n"   # xdotool ya no está


def test_por_defecto_no_quita_paquetes(installed, tmp_path):
    r = _uninstall(installed, tmp_path, "\n" * 20, apt=APT)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "· xdotool: escribir dentro de otras apps (Órdenes)." in r.stdout
    assert not (tmp_path / "stub/sudo.log").exists()


def test_sin_paquetes_que_quitar(installed, tmp_path):
    r = _uninstall(installed, tmp_path, "s\n" * 7)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "→ Paquetes de sistema…" in r.stdout and "✓ Ninguno que quitar" in r.stdout
    assert not (tmp_path / "stub/sudo.log").exists()
