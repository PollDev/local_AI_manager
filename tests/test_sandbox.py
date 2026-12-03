"""Sandbox de Blender con bubblewrap: la orden y, si bwrap funciona aquí, el aislamiento real."""
import subprocess
import sys

import pytest

import nm_sandbox


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home" / "usuario"
    (home / ".config" / "blender").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(nm_sandbox.Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(nm_sandbox, "CHECKPOINT_DIR", tmp_path / "ckpt")
    monkeypatch.setattr(nm_sandbox, "runtime_dir", lambda: tmp_path / "run")
    (tmp_path / "run").mkdir()
    return home


def _pairs(cmd, flag):
    return [(cmd[i + 1], cmd[i + 2]) for i, x in enumerate(cmd[:cmd.index("--")]) if x == flag]


def test_orden_de_bwrap(fake_home, tmp_path, monkeypatch):
    monkeypatch.setattr(nm_sandbox, "bwrap", lambda: "/usr/bin/bwrap")
    blender_dir = tmp_path / "BlenderBuilds" / "blender-5.2"
    blender_dir.mkdir(parents=True)
    exe = blender_dir / "blender"
    exe.write_text("#!/bin/sh\n")
    link = tmp_path / "BlenderBuilds" / "blenderCurrent"
    link.symlink_to(blender_dir)
    work = tmp_path / "trabajo"
    work.mkdir()
    scripts = tmp_path / "Nube" / "scripts"
    scripts.mkdir(parents=True)
    cmd = nm_sandbox.build_cmd([str(link / "blender")], rw_dirs=[str(work)],
                               ro_dirs=[str(scripts)], blend=str(work / "rig.blend"))
    sep = cmd.index("--")
    assert cmd[sep + 1] == str(exe) and cmd[-1] == str(work / "rig.blend")
    ro = dict(_pairs(cmd, "--ro-bind-try"))
    assert str(blender_dir) in ro and str(scripts) in ro and str(fake_home / ".config/blender") in ro
    rw = [a for a, _ in _pairs(cmd, "--bind")]
    assert str(work) in rw and str(tmp_path / "ckpt") in rw and str(tmp_path / "run") in rw
    assert str(scripts) not in rw and str(fake_home) not in rw
    head = cmd[:sep]
    for flag in ("--unshare-net", "--unshare-pid", "--new-session"):
        assert flag in head
    assert head[head.index("--tmpfs") + 1] == "/tmp" and "/home" in head
    env = {head[i + 1]: head[i + 2] for i, x in enumerate(head) if x == "--setenv"}
    assert env["LOCAL_AI_SANDBOX"] == "1" and env["LOCAL_AI_BRIDGE_SOCKET"].endswith("bridge.sock")
    assert ("--symlink", str(exe), str(link / "blender")) == tuple(
        head[head.index("--symlink"):head.index("--symlink") + 3])
    with pytest.raises(RuntimeError, match="Flatpak"):
        nm_sandbox.build_cmd(["flatpak", "run", "org.blender.Blender"])


def test_orden_de_consulta_sin_escritura_ni_gpu(fake_home, tmp_path, monkeypatch):
    monkeypatch.setattr(nm_sandbox, "bwrap", lambda: "/usr/bin/bwrap")
    exe = tmp_path / "b" / "blender"
    exe.parent.mkdir()
    exe.write_text("")
    blend = tmp_path / "descargas" / "raro.blend"
    blend.parent.mkdir()
    blend.write_bytes(b"BLENDER")
    cmd = nm_sandbox.inspect_cmd([str(exe)], str(blend), ro_dirs=[], extra_args=["--command", "x"])
    head = cmd[:cmd.index("--")]
    assert "--bind" not in head and "--dev-bind-try" not in head
    assert ("--ro-bind", str(blend), str(blend)) == tuple(head[-3:])
    assert cmd[cmd.index("--") + 1:] == [str(exe), "-b", str(blend), "--command", "x"]


bwrap_ok = nm_sandbox.check()[0]


@pytest.mark.skipif(not bwrap_ok, reason="bwrap no puede crear sandboxes aquí")
def test_aislamiento_real(fake_home, tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_prueba")
    monkeypatch.setenv("MI_SERVICIO_API_KEY", "sk-prueba")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "nada"))
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    work = tmp_path / "trabajo"
    work.mkdir()
    secret = tmp_path / "secreto.txt"
    secret.write_text("clave")
    probe = tmp_path / "probe.py"
    probe.write_text(f'''
import os, socket, json
r = {{}}
r["secreto_visible"] = os.path.exists({str(secret)!r})
open({str(work / "ok.txt")!r}, "w").write("hecho")
try:
    open({str(fake_home / ".config/blender/x")!r}, "w"); r["config_escribible"] = True
except OSError: r["config_escribible"] = False
try:
    socket.create_connection(("1.1.1.1", 80), timeout=2); r["red"] = True
except OSError: r["red"] = False
r["procesos"] = len([p for p in os.listdir("/proc") if p.isdigit()])
r["sandbox"] = os.environ.get("LOCAL_AI_SANDBOX")
r["entorno"] = sorted(k for k in ("GITHUB_TOKEN", "MI_SERVICIO_API_KEY", "PYTHONPATH",
                                  "LC_ALL", "PATH") if k in os.environ)
print(json.dumps(r))
''')
    cmd = nm_sandbox.build_cmd([sys.executable], rw_dirs=[str(work)],
                               ro_dirs=[str(probe), sys.prefix], gui=False,
                               extra_args=[str(probe)])
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    import json
    assert out.stdout.strip(), out.stderr
    r = json.loads(out.stdout.strip().splitlines()[-1])
    assert r == {"secreto_visible": False, "config_escribible": False, "red": False,
                 "procesos": r["procesos"], "sandbox": "1", "entorno": ["LC_ALL", "PATH"]}
    assert r["procesos"] <= 3
    assert (work / "ok.txt").read_text() == "hecho"


def test_entorno_minimo():
    env = {"PATH": "/usr/bin", "LANG": "es_ES.UTF-8", "LC_TIME": "es_ES.UTF-8",
           "DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0", "XDG_RUNTIME_DIR": "/run/user/1000",
           "BLENDER_USER_SCRIPTS": "/x", "__NV_PRIME_RENDER_OFFLOAD": "1", "HOME": "/h",
           "GITHUB_TOKEN": "t", "OPENAI_API_KEY": "k", "AWS_SECRET_ACCESS_KEY": "s",
           "LD_PRELOAD": "/x.so", "LD_LIBRARY_PATH": "/x", "PYTHONPATH": "/x",
           "PYTHONHOME": "/x", "DBUS_SESSION_BUS_ADDRESS": "unix:x", "SSH_AUTH_SOCK": "/s",
           "GPG_AGENT_INFO": "/g", "SESSION_MANAGER": "x", "MI_PROGRAMA_CONFIG": "/c"}
    assert nm_sandbox.env_to_drop(env) == sorted([
        "GITHUB_TOKEN", "OPENAI_API_KEY", "AWS_SECRET_ACCESS_KEY", "LD_PRELOAD",
        "LD_LIBRARY_PATH", "PYTHONPATH", "PYTHONHOME", "DBUS_SESSION_BUS_ADDRESS",
        "SSH_AUTH_SOCK", "GPG_AGENT_INFO", "SESSION_MANAGER", "MI_PROGRAMA_CONFIG"])


def test_ayuda_de_apparmor_si_bwrap_falla(monkeypatch):
    monkeypatch.setattr(nm_sandbox, "bwrap", lambda: "/usr/bin/bwrap")

    class R:
        returncode, stdout = 1, ""
        stderr = "bwrap: setting up uid map: Permission denied"
    monkeypatch.setattr(nm_sandbox.subprocess, "run", lambda *a, **k: R())
    ok, why = nm_sandbox.check()
    assert not ok and "apparmor_parser" in why
    monkeypatch.setattr(nm_sandbox, "bwrap", lambda: None)
    assert "Falta bubblewrap" in nm_sandbox.check()[1]
