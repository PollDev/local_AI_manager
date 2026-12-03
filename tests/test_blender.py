"""Blender (lado de Local AI Manager): clave, cliente, herramientas, plan y extensión.
El puente se simula con un servidor que habla el mismo protocolo."""
import json
import os
import socket
import stat
import threading
import zipfile

import pytest

import nm_blender
from nm_filetools import BLENDER_TOOLS, FileTools, apply_plan, precheck_plan


@pytest.fixture
def bridge_cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(nm_blender, "BRIDGE_CONFIG", tmp_path / "cfg" / "blender_bridge.json")
    monkeypatch.setattr(nm_blender, "EXTENSION_ZIP", tmp_path / "data" / "local_ai_bridge.zip")
    return tmp_path


class FakeBridge:
    """Puente simulado: comprueba la clave y responde a las órdenes."""

    def __init__(self, token):
        self.token, self.calls = token, []
        self.sandboxed = False
        self.bridge = "2.2"
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                buf = b""
                while b"\n" not in buf:
                    buf += conn.recv(65536)
                req = json.loads(buf)
                self.calls.append(req)
                conn.sendall(json.dumps(self.answer(req)).encode() + b"\n")

    def answer(self, req):
        if req["token"] != self.token:
            return {"ok": False, "error": "Clave incorrecta."}
        cmd, a = req["cmd"], req["args"]
        if cmd == "ping":
            return {"ok": True, "result": {"blender": "5.2.5 LTS", "file": "/x/rig.blend",
                                           "mode": "POSE", "sandboxed": self.sandboxed,
                                           "bridge": self.bridge}}
        if cmd == "checkpoint":
            return {"ok": True, "result": {"path": a["directory"] + "/rig_20261127.blend"}}
        if cmd == "armature":
            return {"ok": True, "result": {"armature": a["name"] or "RIG", "total_bones": 3,
                                           "matching": 3, "bones": []}}
        if cmd in ("drivers", "weights", "actions"):
            if getattr(self, "old_bridge", False):
                return {"ok": False, "error": f"Orden desconocida: {cmd!r}"}
            return {"ok": True, "result": {"cmd": cmd, "args": a}}
        if cmd == "run_script":
            if "BLOQUEA" in a["code"]:
                return {"ok": True, "result": {"ok": False, "output": "", "blocked": ["os.system"],
                                               "error": "Acciones bloqueadas por el modo autónomo: os.system"}}
            if "1/0" in a["code"]:
                return {"ok": True, "result": {"ok": False, "output": "",
                                               "error": "ZeroDivisionError: division by zero"}}
            return {"ok": True, "result": {"ok": True, "output": "hecho 3 huesos\n", "error": None}}
        if cmd == "run_operator":
            return {"ok": True, "result": {"result": ["FINISHED"], "output": ""}}
        if cmd == "ops_exist":
            real = {"object.mode_set", "armature.bone_primitive_add"}
            return {"ok": True, "result": {"missing": {
                n: ["armature.bone_primitive_add"] for n in a["names"] if n not in real}}}
        return {"ok": False, "error": f"Orden desconocida: {cmd!r}"}

    def close(self):
        # shutdown() despierta el accept() del hilo; solo con close() el hilo seguiría
        # esperando en ese descriptor, que el sistema puede dar al puente de la prueba
        # siguiente (y respondería con otra clave).
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()
        self.thread.join(2)


@pytest.fixture
def bridge(bridge_cfg):
    cfg = nm_blender.bridge_config()
    fb = FakeBridge(cfg["token"])
    client = nm_blender.BlenderClient({"port": fb.port, "token": cfg["token"]})
    yield fb, client
    fb.close()


def test_clave_privada_y_estable(bridge_cfg):
    a = nm_blender.bridge_config()
    assert len(a["token"]) >= 32 and a["port"] == nm_blender.DEFAULT_PORT
    assert stat.S_IMODE(os.stat(nm_blender.BRIDGE_CONFIG).st_mode) == 0o600
    assert nm_blender.bridge_config() == a
    nm_blender.BRIDGE_CONFIG.write_text("{roto")
    assert nm_blender.bridge_config(create=False) is None


def test_cliente(bridge):
    fb, client = bridge
    assert client.call("ping")["blender"] == "5.2.5 LTS"
    with pytest.raises(nm_blender.BlenderError, match="desconocida"):
        client.call("nada")
    bad = nm_blender.BlenderClient({"port": fb.port, "token": "z" * 32})
    with pytest.raises(nm_blender.BlenderError, match="Clave"):
        bad.call("ping")
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    free = s.getsockname()[1]
    s.close()
    off = nm_blender.BlenderClient({"port": free, "token": "z" * 32})
    with pytest.raises(nm_blender.BlenderOffline, match="Abrir Blender"):
        off.call("ping")
    assert off.online() is None


def test_herramientas_solo_si_esta_activado(sandbox, bridge):
    _fb, client = bridge
    ft = FileTools([str(sandbox)])
    assert not {t["function"]["name"] for t in ft.schema()} & BLENDER_TOOLS
    assert "desactivadas" in ft.call("blender_status", {})["error"]
    ft.blender = client
    names = {t["function"]["name"] for t in ft.schema()}
    assert BLENDER_TOOLS - {"blender_look", "blender_run_script"} <= names
    assert "blender_look" not in names                       # sin visión
    assert "blender_run_script" not in names                 # sin modo autónomo
    assert ft.call("blender_armature", {"name": "RIG_main"})["armature"] == "RIG_main"


def test_scripts_y_operadores_van_al_plan(sandbox, bridge):
    fb, client = bridge
    ft = FileTools([str(sandbox)])
    ft.blender = client
    r = ft.call("blender_propose_script", {"code": "def x(:\n  pass", "description": "roto"})
    assert "sintaxis" in r["error"]
    assert "error" in ft.call("blender_propose_operator", {"idname": "nada"})
    assert "error" in ft.call("blender_propose_operator", {"idname": "a.b", "properties": [1]})
    ok = ft.call("blender_propose_script", {"code": "import bpy\nprint('hecho')",
                                            "description": "rotaciones XYZ"})
    bad = ft.call("blender_propose_script", {"code": "x = 1/0", "description": "falla"})
    op = ft.call("blender_propose_operator", {"idname": "mirig.reset_pose",
                                              "properties": {"fuerza": 2}})
    assert ok["planned"] and bad["planned"] and op["planned"]
    assert not any(c["cmd"] == "run_script" for c in fb.calls)       # nada ejecutado aún
    assert ft.call("show_plan", {})["changes"][0]["op"] == "blender_script"
    assert precheck_plan(ft.plan, [sandbox]) == {}

    report = []
    done, errors = apply_plan(ft.plan, [sandbox], blender=client, report=report)
    assert done == []
    assert "hecho 3 huesos" in report[0] and "ERROR" in report[1] and "ZeroDivision" in report[1]
    assert report[2] == "Operador mirig.reset_pose: FINISHED"
    assert len(errors) == 1 and "falló" in errors[0]
    run = [c for c in fb.calls if c["cmd"] == "run_operator"][0]
    assert run["args"]["properties"] == {"fuerza": 2}


def test_aplicar_sin_blender(sandbox):
    ft = FileTools([str(sandbox)])
    ft.blender = object()
    ft.call("blender_propose_script", {"code": "print(1)", "description": "x"})
    report = []
    _done, errors = apply_plan(ft.plan, [sandbox], blender=None, report=report)
    assert "desactivadas" in errors[0]


def test_abrir_blender(sandbox, bridge, monkeypatch):
    _fb, client = bridge
    launched = []
    monkeypatch.setattr(nm_blender, "launch_blender",
                        lambda cmd, blend=None, sandbox=None: launched.append((cmd, blend)))
    ft = FileTools([str(sandbox)])
    ft.blender = client
    assert "No encuentro" in ft.call("blender_open", {})["error"]
    ft.blender_cmd = ["/usr/bin/blender"]
    (sandbox / "rig.blend").write_bytes(b"BLENDER")
    (sandbox / "nota.txt").write_text("x")
    assert ft.call("blender_open", {"path": str(sandbox / "rig.blend")})["launched"]
    assert "error" in ft.call("blender_open", {"path": str(sandbox / "nota.txt")})
    assert "error" in ft.call("blender_open", {"path": "/etc/passwd"})
    assert launched == [(["/usr/bin/blender"], str(sandbox / "rig.blend"))]


def test_extension_y_busqueda(bridge_cfg, tmp_path, monkeypatch):
    zp = nm_blender.build_extension_zip()
    with zipfile.ZipFile(zp) as z:
        assert sorted(z.namelist()) == ["__init__.py", "blender_manifest.toml"]
        manifest = z.read("blender_manifest.toml").decode()
    assert 'id = "local_ai_bridge"' in manifest and "network" in manifest

    fake = tmp_path / "blender"
    fake.write_text("#!/bin/sh\nexit 0\n")
    fake.chmod(0o755)
    assert nm_blender.find_blender(str(fake)) == [str(fake)]
    assert nm_blender.find_blender(str(tmp_path / "no")) is None


INFO = {"version": "5.2.5 LTS", "binary": "/opt/blender-5.2/blender",
        "script_dirs": [{"name": "PREFS", "path": "{sd}"}],
        "user_scripts": "{us}", "user_default": "{ud}", "enabled": []}


def _fake_blender(tmp_path, enable_error=""):
    """Blender falso: registra las órdenes y contesta como los scripts reales."""
    log = tmp_path / "calls.txt"
    fake = tmp_path / "blender"
    res = json.dumps({"disabled": [], "enabled": not enable_error, "error": enable_error or None})
    fake.write_text(f"""#!/bin/sh
echo "$@" >> {log}
case "$*" in
  *--command*) exit 0 ;;
esac
for a in "$@"; do
  case "$a" in *_blender_task.py)
    if grep -q addon_enable "$a"; then echo 'NMJSON:{res}'; else
    echo 'NMJSON:{json.dumps(INFO)}' | sed "s#{{sd}}#{tmp_path}/Nube/scripts#; s#{{us}}#{tmp_path}/cfg/scripts#; s#{{ud}}#{tmp_path}/cfg/ext/user_default#"; fi ;;
  esac
done
""")
    fake.chmod(0o755)
    return [str(fake)], log


def test_instalar_en_directorio_de_scripts(bridge_cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(nm_blender, "DATA_DIR", tmp_path / "data")
    cmd, log = _fake_blender(tmp_path)
    info = nm_blender.blender_info(cmd)
    assert info["version"] == "5.2.5 LTS"
    targets = nm_blender.install_targets(info)
    assert [t["kind"] for t in targets] == ["addon", "extension", "addon"]
    assert targets[0] == {"kind": "addon", "name": "PREFS",
                          "dir": str(tmp_path / "Nube/scripts/addons/local_ai_bridge")}
    # una copia antigua como extensión: se quita al instalar en los scripts
    old = tmp_path / "cfg/ext/user_default/local_ai_bridge"
    old.mkdir(parents=True)
    (old / "__init__.py").write_text("# viejo")
    summary = nm_blender.install_bridge(cmd, info, targets[0])
    init = tmp_path / "Nube/scripts/addons/local_ai_bridge/__init__.py"
    src = init.read_text()
    assert src.startswith("bl_info = {\n") and "def register():" in src
    import ast
    ast.parse(src)
    assert not old.exists()
    assert "Instalado en" in summary and "5.2.5" in summary and "copias antiguas" in summary
    calls = log.read_text().splitlines()
    assert calls[-1].endswith("-- local_ai_bridge")
    assert not any("--command" in c for c in calls)
    assert nm_blender.BRIDGE_CONFIG.exists()


def test_instalar_como_extension(bridge_cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(nm_blender, "DATA_DIR", tmp_path / "data")
    cmd, log = _fake_blender(tmp_path)
    info = nm_blender.blender_info(cmd)
    legacy = tmp_path / "Nube/scripts/addons/local_ai_bridge"
    nm_blender.copy_addon(legacy)
    nm_blender.install_bridge(cmd, info, nm_blender.install_targets(info)[1])
    calls = log.read_text().splitlines()
    assert any(c.startswith("--command extension install-file -r user_default -e ") for c in calls)
    assert calls[-1].endswith("-- bl_ext.user_default.local_ai_bridge")
    assert not legacy.exists()


def test_instalar_y_no_activa(bridge_cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(nm_blender, "DATA_DIR", tmp_path / "data")
    cmd, _ = _fake_blender(tmp_path, enable_error="RuntimeError: roto")
    info = nm_blender.blender_info(cmd)
    with pytest.raises(nm_blender.BlenderError, match="no pudo activarlo: RuntimeError"):
        nm_blender.install_bridge(cmd, info, nm_blender.install_targets(info)[0])


def test_blender_que_no_responde(bridge_cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(nm_blender, "DATA_DIR", tmp_path / "data")
    fake = tmp_path / "blender"
    fake.write_text("#!/bin/sh\necho 'Error: unknown option'\nexit 1\n")
    fake.chmod(0o755)
    with pytest.raises(nm_blender.BlenderError, match="unknown option"):
        nm_blender.blender_info([str(fake)])


def test_prompt_y_resumen(qapp):
    import nm_assistant
    p = nm_assistant.system_prompt(["/tmp"], blender=True)
    assert "BLENDER" in p and "edit_bones.new()" in p
    assert "pBones" not in p and "rigger" not in p             # nada de un usuario concreto
    assert "BLENDER" not in nm_assistant.system_prompt(["/tmp"])
    assert nm_assistant.summarize("blender_propose_script", {}, {"lines": 12}) == \
        "propone script de Blender (12 líneas)"


def test_consultar_blend_en_segundo_plano(sandbox, bridge, tmp_path):
    _fb, client = bridge
    log = tmp_path / "args.txt"
    fake = tmp_path / "blender"
    fake.write_text(f"""#!/bin/sh
echo "$@" > {log}
case "$*" in
  *roto.blend*) echo 'Error: Command "local_ai_bridge" not found' ; exit 1 ;;
  *) echo 'NMJSON:{{"ok": true, "result": {{"datablocks": {{"armatures": 2}}}}}}' ;;
esac
""")
    fake.chmod(0o755)
    ft = FileTools([str(sandbox)])
    ft.blender, ft.blender_cmd = client, [str(fake)]
    (sandbox / "rig.blend").write_bytes(b"BLENDER")
    (sandbox / "roto.blend").write_bytes(b"BLENDER")
    r = ft.call("blender_inspect_file", {"path": str(sandbox / "rig.blend"), "query": "armature",
                                         "name": "RIG", "filter": "hand"})
    assert r["datablocks"] == {"armatures": 2} and r["path"] == str(sandbox / "rig.blend")
    assert log.read_text().split()[:5] == ["-b", str(sandbox / "rig.blend"), "--command",
                                           "local_ai_bridge", "armature"]
    assert json.loads(log.read_text().split(" ", 5)[5]) == {"name": "RIG", "filter": "hand"}
    assert "Instalar en Blender" in ft.call("blender_inspect_file",
                                            {"path": str(sandbox / "roto.blend")})["error"]
    assert "error" in ft.call("blender_inspect_file", {"path": str(sandbox / "rig.blend"),
                                                       "query": "run_script"})
    assert "error" in ft.call("blender_inspect_file", {"path": "/etc/hosts"})


def test_operadores_inexistentes_se_rechazan_al_proponer(sandbox, bridge):
    _fb, client = bridge
    ft = FileTools([str(sandbox)])
    ft.blender = client
    code = ("import bpy\nbpy.ops.object.mode_set(mode='EDIT')\n"
            "bpy.ops.armature.edit_bone_add()\n")
    r = ft.call("blender_propose_script", {"code": code, "description": "huesos"})
    assert "bpy.ops.armature.edit_bone_add (parecidos: armature.bone_primitive_add)" in r["error"]
    assert "edit_bones.new" in r["error"] and not ft.plan
    ok = "import bpy\nbpy.ops.object.mode_set(mode='EDIT')\nrig = bpy.context.object\n"
    assert ft.call("blender_propose_script", {"code": ok, "description": "x"})["planned"]


def test_sin_blender_conectado_no_se_comprueba(sandbox, bridge_cfg):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    free = s.getsockname()[1]
    s.close()
    ft = FileTools([str(sandbox)])
    ft.blender = nm_blender.BlenderClient({"port": free, "token": "z" * 32})
    r = ft.call("blender_propose_script", {"code": "import bpy\nbpy.ops.foo.bar()",
                                           "description": "x"})
    assert r["planned"]


@pytest.mark.parametrize("text, ok", [
    ("si", True), ("sí", True), ("Sí.", True), ("vale", True), ("¡adelante!", True),
    ("aplícalo", True), ("sí, aplica los cambios", True), ("ejecútalo", True), ("ok", True),
    ("si pero cambia el nombre", False), ("no", False), ("¿sí?", True),
    ("añade un hueso", False), ("sigue", False)])
def test_aprobacion_por_chat(qapp, text, ok):
    import nm_assistant
    assert nm_assistant.is_approval(text) is ok


def test_si_en_el_chat_aplica_y_el_fallo_vuelve_al_modelo(qapp, sandbox, bridge, tmp_path, monkeypatch):
    import nm_common
    from PySide6.QtWidgets import QMessageBox
    _fb, client = bridge
    cfg_path = tmp_path / "cfgw" / "config.json"
    cfg_path.parent.mkdir()
    cfg_path.write_text(json.dumps({"models_dir": str(tmp_path)}))
    monkeypatch.setattr(nm_common, "CONFIG_PATH", cfg_path)
    import local_ai_manager
    monkeypatch.setattr(local_ai_manager.MainWindow, "_poll_vram", lambda self: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    w = local_ai_manager.MainWindow()
    try:
        tab = w.blender_assistant
        tab.tools.blender = client
        tab.tools.call("blender_propose_script", {"code": "x = 1/0", "description": "huesos"})
        tab.messages = [{"role": "system", "content": "…"}]
        turns = []
        monkeypatch.setattr(tab, "_start_turn", lambda text, voice=False, shown=None:
                            turns.append((text, shown)))
        tab.input.setText("sí")
        tab.send()
        assert not tab.tools.plan                                   # se aplicó
        text, shown = turns[0]
        assert "ZeroDivisionError" in text and "corrige el script" in text
        assert shown.startswith("Enviando el error al asistente")
        chat = tab.chat.toPlainText()
        assert "el error está justo encima" in chat and "detalle en el chat" not in chat
        # sin nada pendiente, «sí» es un mensaje normal para el modelo
        turns.clear()
        tab.input.setText("sí")
        tab.send()
        assert turns == [("sí", None)]
    finally:
        w.vram_timer.stop()
        w.assistant.shutdown()
        w.blender_assistant.shutdown()
        w.deleteLater()


GOOD = "import bpy\nrig = bpy.context.active_object\nprint('hecho')\n"


def test_modo_autonomo(sandbox, bridge):
    fb, client = bridge
    ft = FileTools([str(sandbox)])
    ft.blender = client
    assert "Solo en modo autónomo" in ft.call("blender_run_script", {"code": GOOD, "description": "x"})["error"]
    ft.autonomous = True
    assert "blender_run_script" in {t["function"]["name"] for t in ft.schema()}
    # fuera de bpy: no se ejecuta, se explica y se sugiere el plan
    r = ft.call("blender_run_script", {"code": "import os\nos.system('ls')", "description": "x"})
    assert "fuera de bpy" in r["error"] and "línea 1: import os" in r["error"]
    assert "blender_propose_script" in r["error"]
    # Blender sin aislar: no se ejecuta
    r = ft.call("blender_run_script", {"code": GOOD, "description": "x"})
    assert "no está aislado" in r["error"]
    assert not any(c["cmd"] == "run_script" for c in fb.calls)
    # puente anterior a la vigilancia actual: no se ejecuta solo
    fb.sandboxed, fb.bridge = True, "2.1"
    r = ft.call("blender_run_script", {"code": GOOD, "description": "x"})
    assert "versión anterior" in r["error"] and "blender_propose_script" in r["error"]
    fb.bridge = "2.2"
    # aislado: se ejecuta vigilado, con límite de tiempo y punto de restauración (una vez)
    fb.sandboxed = True
    r = ft.call("blender_run_script", {"code": GOOD, "description": "rotaciones"})
    assert r["ok"] and r["output"] == "hecho 3 huesos" and r["run"] == "1/30"
    assert r["restore_point"].endswith("rig_20261127.blend")
    run = [c for c in fb.calls if c["cmd"] == "run_script"][-1]["args"]
    assert run["strict"] is True and run["time_limit"] == 60
    r = ft.call("blender_run_script", {"code": GOOD, "description": "otra"})
    assert "restore_point" not in r and sum(c["cmd"] == "checkpoint" for c in fb.calls) == 1
    # lo que la vigilancia bloquea vuelve al modelo
    r = ft.call("blender_run_script", {"code": "import bpy\nprint('BLOQUEA')", "description": "x"})
    assert not r["ok"] and r["blocked"] == ["os.system"]
    # límite por tarea
    ft.auto_used = ft.auto_budget
    assert "Límite de 30" in ft.call("blender_run_script", {"code": GOOD, "description": "x"})["error"]
    # sin exigir aislamiento
    ft.auto_used, fb.sandboxed, ft.require_sandbox = 0, False, False
    assert ft.call("blender_run_script", {"code": GOOD, "description": "x"})["ok"]


def test_autonomo_cierra_blender_si_el_script_no_se_deja_parar(sandbox, bridge, monkeypatch):
    fb, client = bridge
    ft = FileTools([str(sandbox)])
    ft.blender, ft.autonomous, fb.sandboxed = client, True, True
    real_call = client.call

    def call(cmd, timeout=nm_blender.QUERY_TIMEOUT, **args):
        if cmd == "run_script":
            raise nm_blender.BlenderTimeout("Blender no ha terminado a tiempo.")
        return real_call(cmd, timeout=timeout, **args)
    monkeypatch.setattr(client, "call", call)
    killed = []
    monkeypatch.setattr(nm_blender, "kill_sandboxed", lambda: killed.append(1) or 1)
    r = ft.call("blender_run_script", {"code": GOOD, "description": "bucle"})
    assert killed and "se ha cerrado el Blender aislado" in r["error"]
    assert "rig_20261127.blend" in r["error"] and not ft.activity[-1]["ok"]
    monkeypatch.setattr(nm_blender, "kill_sandboxed", lambda: 0)
    r = ft.call("blender_run_script", {"code": GOOD, "description": "bucle"})
    assert "No se pudo cerrar Blender" in r["error"]


def test_kill_sandboxed_cierra_todo_el_arbol(monkeypatch):
    import subprocess
    import time
    p = subprocess.Popen(["sh", "-c", "sleep 60 & sleep 60 & wait"], start_new_session=True)
    monkeypatch.setattr(nm_blender, "_SANDBOXED", [p])
    for _ in range(50):
        kids = nm_blender._descendants(p.pid)
        if len(kids) >= 2:
            break
        time.sleep(0.05)
    assert len(kids) >= 2
    assert nm_blender.kill_sandboxed() == 1
    time.sleep(0.2)

    def running(pid):
        try:
            with open(f"/proc/{pid}/stat") as f:
                return f.read().rsplit(")", 1)[1].split()[0] != "Z"
        except OSError:
            return False
    alive = [k for k in kids if running(k)]
    assert p.poll() is not None and not alive and nm_blender._SANDBOXED == []


def test_advertencias_en_el_plan_y_aplicar_con_limite(sandbox, bridge):
    fb, client = bridge
    ft = FileTools([str(sandbox)])
    ft.blender = client
    r = ft.call("blender_propose_script", {"code": "import os\nprint(os.getcwd())",
                                           "description": "mira la carpeta"})
    assert r["planned"] and "línea 1: import os" in r["warnings"]
    assert ft.plan[0]["warnings"][0]["what"] == "import os"
    ft.call("blender_propose_script", {"code": GOOD, "description": "limpio"})
    assert ft.plan[1]["warnings"] == []
    apply_plan(ft.plan, [sandbox], blender=client, report=[])
    runs = [c["args"] for c in fb.calls if c["cmd"] == "run_script"]
    assert all(x.get("time_limit") == 300 and not x.get("strict") for x in runs)


def test_dialogo_de_aplicar_avisa_y_casillas(qapp, sandbox, bridge, tmp_path, monkeypatch):
    import nm_common
    from PySide6.QtWidgets import QMessageBox
    _fb, client = bridge
    cfg_path = tmp_path / "cfgw" / "config.json"
    cfg_path.parent.mkdir()
    cfg_path.write_text(json.dumps({"models_dir": str(tmp_path)}))
    monkeypatch.setattr(nm_common, "CONFIG_PATH", cfg_path)
    import local_ai_manager
    monkeypatch.setattr(local_ai_manager.MainWindow, "_poll_vram", lambda self: None)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.No)
    w = local_ai_manager.MainWindow()
    try:
        tab = w.blender_assistant
        assert tab.sandbox_chk.isChecked() and not tab.auto_chk.isChecked()   # por defecto
        tab.tools.blender = client
        tab.tools.call("blender_propose_script", {"code": "import os\nos.remove('/x')",
                                                  "description": "borra algo"})
        tab._refresh_plan()
        assert tab.table.item(0, 1).text().startswith("⚠ Script Blender")
        assert "import os" in tab.table.item(0, 1).toolTip()
        tab.apply()
        assert "FUERA de bpy" in asked[0] and "línea 1: import os" in asked[0]
        assert tab.tools.plan                     # dijo que no: no se aplica
        assert w.assistant.tools.plan == []       # cada pestaña tiene su plan
        tab.auto_chk.setChecked(True)
        assert json.loads(cfg_path.read_text())["blender"]["autonomous"] is True
    finally:
        w.vram_timer.stop()
        w.assistant.shutdown()
        w.blender_assistant.shutdown()
        w.deleteLater()


def test_prompt_autonomo(qapp):
    import nm_assistant
    assert "MODO AUTÓNOMO" in nm_assistant.system_prompt(["/tmp"], blender=True, autonomous=True)
    assert "MODO AUTÓNOMO" not in nm_assistant.system_prompt(["/tmp"], blender=True)
    assert "MODO AUTÓNOMO" not in nm_assistant.system_prompt(["/tmp"], autonomous=True)


def test_autonomo_ejecuta_aunque_lo_proponga(sandbox, bridge):
    import nm_assistant
    fb, client = bridge
    ft = FileTools([str(sandbox)])
    ft.blender, ft.autonomous = client, True
    fb.sandboxed = True
    r = ft.call("blender_propose_script", {"code": GOOD, "description": "huesos"})
    assert r["ran"] and r["ok"] and "error" not in r and not ft.plan
    assert nm_assistant.summarize("blender_propose_script", {"description": "huesos"}, r) == \
        "Blender ✓ «huesos» (1/30)"
    # un fallo del script no es un fallo de la herramienta: se ve el error del script
    r = ft.call("blender_run_script", {"code": "x = 1/0", "description": "roto"})
    assert "error" not in r and not r["ok"] and "ZeroDivision" in r["script_error"]
    assert nm_assistant.summarize("blender_run_script", {"description": "roto"}, r).endswith(
        "ZeroDivisionError: division by zero")
    # sin aislar no puede ejecutarlo: entonces sí va al plan, explicando por qué
    fb.sandboxed = False
    r = ft.call("blender_propose_script", {"code": GOOD, "description": "huesos"})
    assert r["planned"] and "no está aislado" in r["why_not_run"] and len(ft.plan) == 1
    # lo que sale de bpy nunca se ejecuta solo
    fb.sandboxed = True
    r = ft.call("blender_propose_script", {"code": "import os\nprint(1)", "description": "x"})
    assert r["planned"] and r["warnings"]


def test_prompt_autonomo_sin_contradicciones(qapp):
    import nm_assistant
    auto = nm_assistant.system_prompt(["/tmp"], blender=True, autonomous=True)
    normal = nm_assistant.system_prompt(["/tmp"], blender=True)
    assert "TÚ NO EJECUTAS NADA" not in auto and "Nada se ejecuta hasta" not in auto
    assert "EJECUTA EN EL ACTO" in auto and "view_layer.objects.active = rig" in auto
    assert "TÚ NO EJECUTAS NADA" in normal and "Nada se ejecuta hasta" in normal
    assert "blender_run_script" not in normal and "blender_propose_script" in normal
    assert "{how}" not in auto + normal and "{after}" not in auto + normal


def test_aviso_de_plan_inventado(qapp, tmp_path, monkeypatch):
    import nm_common
    cfg_path = tmp_path / "cfgw" / "config.json"
    cfg_path.parent.mkdir()
    cfg_path.write_text(json.dumps({"models_dir": str(tmp_path)}))
    monkeypatch.setattr(nm_common, "CONFIG_PATH", cfg_path)
    import local_ai_manager
    monkeypatch.setattr(local_ai_manager.MainWindow, "_poll_vram", lambda self: None)
    w = local_ai_manager.MainWindow()
    try:
        tab = w.assistant
        tab._plan_before = set()
        tab.messages = [{"role": "assistant", "content": "He corregido el script. ¿Aprobar el plan?"}]
        tab._worker_done()
        assert "el plan está vacío" in tab.chat.toPlainText()
    finally:
        w.vram_timer.stop()
        w.assistant.shutdown()
        w.blender_assistant.shutdown()
        w.deleteLater()



def _window(tmp_path, monkeypatch, extra=None):
    import nm_common
    cfg_path = tmp_path / "cfgw" / "config.json"
    cfg_path.parent.mkdir(exist_ok=True)
    cfg_path.write_text(json.dumps({"models_dir": str(tmp_path), **(extra or {})}))
    monkeypatch.setattr(nm_common, "CONFIG_PATH", cfg_path)
    import local_ai_manager
    monkeypatch.setattr(local_ai_manager.MainWindow, "_poll_vram", lambda self: None)
    return local_ai_manager.MainWindow(), cfg_path


def _close(w):
    w.vram_timer.stop()
    w.assistant.shutdown()
    w.blender_assistant.shutdown()
    w.deleteLater()


def test_dos_pestanas_con_herramientas_y_prompt_propios(qapp, sandbox, tmp_path, monkeypatch):
    import nm_assistant
    w, cfg_path = _window(tmp_path, monkeypatch, {"blender": {"work_dirs": [str(sandbox)]}})
    try:
        names = [w.tabs.tabText(i) for i in range(w.tabs.count())]
        assert names == ["Servidor", "Asistente de archivos", "Asistente de Blender", "Sistemas",
                         "Órdenes", "Voz"]
        files, blender = w.assistant, w.blender_assistant
        f_tools = {t["function"]["name"] for t in files.tools.schema()}
        blender.tools.blender = object()
        b_tools = {t["function"]["name"] for t in blender.tools.schema()}
        assert not f_tools & BLENDER_TOOLS and "propose_rename" in f_tools
        assert "blender_armature" in b_tools and "list_dir" in b_tools
        assert "propose_rename" not in b_tools and "propose_trash" not in b_tools
        assert not hasattr(blender, "folder_list") and hasattr(files, "folder_list")
        assert blender._enabled_roots() == [str(sandbox)]
        assert blender._sandbox_spec()["rw_dirs"] == [str(sandbox)]
        assert str(sandbox).split("/")[-1] in blender.work_label.text()
        p = nm_assistant.blender_system_prompt([str(sandbox)], autonomous=True)
        assert "asistente de rigging" in p and "6. MODO AUTÓNOMO" in p and "5. BLENDER" in p
        assert "organiza archivos" not in p and "propose_rename" not in p
        assert "BLENDER" not in nm_assistant.system_prompt(["/tmp"])
        # el atajo de voz va a la pestaña abierta
        w.tabs.setCurrentWidget(blender)
        assert w.current_assistant() is blender
        w.tabs.setCurrentIndex(0)
        assert w.current_assistant() is files
        # modo: radio Propuestas / Autónomo guardado en la configuración
        blender.auto_chk.setChecked(True)
        assert json.loads(cfg_path.read_text())["blender"]["autonomous"] is True
        blender.propose_radio.setChecked(True)
        assert json.loads(cfg_path.read_text())["blender"]["autonomous"] is False
    finally:
        _close(w)


def test_pestana_actividad(qapp, sandbox, bridge, tmp_path, monkeypatch):
    fb, client = bridge
    fb.sandboxed = True
    w, _ = _window(tmp_path, monkeypatch)
    try:
        tab = w.blender_assistant
        tab.tools.blender, tab.tools.autonomous = client, True
        tab.tools.call("blender_run_script", {"code": GOOD, "description": "huesos"})
        tab.tools.call("blender_run_script", {"code": "x = 1/0", "description": "roto"})
        tab.tools.call("blender_run_script", {"code": "import bpy\nprint('BLOQUEA')",
                                              "description": "bloqueado"})
        tab._refresh_plan()
        texts = [tab.activity_list.item(i).text() for i in range(tab.activity_list.count())]
        assert [t.split("  ", 1)[1] for t in texts] == ["✓  huesos", "✗  roto", "⛔  bloqueado"]
        assert tab.bottom_tabs.tabText(1) == "Actividad (3, 2 ✗)"
        shown = []
        import nm_assistant
        monkeypatch.setattr(nm_assistant.CodeDialog, "exec",
                            lambda self: shown.append(self.findChild(nm_assistant.QPlainTextEdit).toPlainText()))
        tab._show_activity(tab.activity_list.item(1))
        assert "x = 1/0" in shown[0] and "ZeroDivisionError" in shown[0]
    finally:
        _close(w)



def test_autonomo_sigue_sin_preguntar(qapp, tmp_path, monkeypatch):
    w, _ = _window(tmp_path, monkeypatch)
    try:
        tab = w.blender_assistant
        tab.tools.autonomous = True
        turns = []
        monkeypatch.setattr(tab, "_start_turn", lambda text, voice=False, shown=None:
                            turns.append((text, shown)))
        tab._plan_before = set()

        def done(answer):
            tab.messages = [{"role": "assistant", "content": answer}]
            tab._worker_done()
            from PySide6.QtWidgets import QApplication
            QApplication.processEvents()

        done("He creado la armadura.\n\n**Plan:**\n1. Asignar pesos.\n\n¿Procedemos con la asignación?")
        assert len(turns) == 1 and "MODO AUTÓNOMO" in turns[0][0]
        assert turns[0][1].startswith("🤖 Sigo sin preguntarte") and "1/3" in turns[0][1]
        assert "el plan está vacío" not in tab.chat.toPlainText()
        done("¿Aceptas la propuesta?")
        done("¿Quieres que continúe con los pesos?")
        done("¿Procedo?")                                  # cuarta vez: ya no insiste
        assert len(turns) == 3
        # una pregunta de verdad (falta información) o una tarea terminada no se fuerzan
        tab._auto_continues = 0
        done("Listo: el cubo se deforma con los 8 huesos.")
        done("¿Cómo quieres que se llamen los huesos?")
        done("Hay dos armatures. ¿Cuál de los dos quieres que use?")
        assert len(turns) == 3
        # en modo Propuestas nunca
        tab.tools.autonomous = False
        done("¿Procedemos?")
        assert len(turns) == 3
    finally:
        _close(w)


def test_prompt_pide_no_confirmar_y_da_receta_de_skinning(qapp):
    import nm_assistant
    p = nm_assistant.blender_system_prompt(["/tmp"], autonomous=True)
    assert "NUNCA termines tu respuesta con «¿procedemos?»" in p
    assert "mesh.vertex_groups.new(name=bone_name)" in p and "modifiers.new(\"Armature\"" in p



@pytest.mark.parametrize("text, ok", [
    ("¿Procedemos con la regeneración de pesos?", True), ("¿Aceptas la propuesta?", True),
    ("¿Quieres que continúe?", True), ("¿Continúo?", True), ("¿Te parece bien?", True),
    ("Plan:\n1. x\n\n¿Procedo con el paso 1?", True), ("¿Lo aplico?", True),
    ("¿Quieres que asigne los pesos a mano?", True),
    ("¿Cómo quieres que se llamen?", False), ("¿Qué armature uso?", False),
    ("Hecho.", False), ("¿Quieres que te explique cómo funciona?", False)])
def test_que_cuenta_como_pedir_permiso(qapp, text, ok):
    import nm_assistant
    q = text[text.rindex("¿"):] if "¿" in text else text
    assert bool(nm_assistant.AssistantTab._CONFIRM_Q.search(q)) is ok


def test_drivers_pesos_y_acciones(sandbox, bridge):
    import nm_assistant
    fb, client = bridge
    ft = FileTools([str(sandbox)])
    ft.blender = client
    names = {t["function"]["name"] for t in ft.schema()}
    assert {"blender_drivers", "blender_weights", "blender_actions"} <= names
    r = ft.call("blender_drivers", {"name": "*", "filter": "hand.L"})
    assert r == {"cmd": "drivers", "args": {"name": "*", "filter": "hand.L"}}
    r = ft.call("blender_weights", {"name": "Body", "vertex": 12})
    assert r["args"] == {"name": "Body", "group": "", "selected": False, "vertex": 12}
    assert "vertex" not in ft.call("blender_weights", {"selected": True})["args"]
    assert "entero" in ft.call("blender_weights", {"vertex": "12"})["error"]
    assert "entero" in ft.call("blender_weights", {"vertex": True})["error"]
    assert ft.call("blender_actions", {"filter": "walk"})["args"] == {"name": "", "filter": "walk"}
    # un argumento con un tipo que no es no llega al puente como tal
    assert ft.call("blender_actions", {"name": 3})["args"]["name"] == ""
    # puente antiguo (de antes de la 1.29): se pide actualizarlo, no un error raro
    fb.old_bridge = True
    err = ft.call("blender_drivers", {})["error"]
    assert "Instalar en Blender" in err and "desconocida" not in err
    # resúmenes del chat
    s = nm_assistant.summarize
    assert s("blender_drivers", {}, {"object": "RIG", "matching": 3, "total_drivers": 9,
                                     "invalid": 1}) == "Blender: drivers de RIG (3 de 9, 1 rotos)"
    assert "todos los objetos" in s("blender_drivers", {}, {"object": "*", "matching": 0,
                                                             "total_drivers": 0, "invalid": 0})
    assert s("blender_weights", {}, {"object": "Body", "problems": {
        "without_deform_weight": {"count": 4}, "not_normalized": {"count": 0},
        "over_4_influences": {"count": 2}}}) == "Blender: pesos de Body → 4 sin peso, 2 con más de 4"
    assert s("blender_weights", {}, {"object": "Body", "problems": {}}).endswith("sin problemas")
    assert s("blender_weights", {}, {"object": "Body", "vertex": 7}) == \
        "Blender: pesos del vértice 7 de Body"
    assert "grupo spine" in s("blender_weights", {}, {"object": "Body", "group": "spine",
                                                       "vertices": 40})
    assert s("blender_actions", {}, {"matching": 2, "total": 5}) == "Blender: 2 de 5 acciones"
    assert "12 claves" in s("blender_actions", {}, {"name": "walk", "channels": 3,
                                                    "keyframes": 12, "channel_list": []})
    p = nm_assistant.system_prompt(["/tmp"], blender=True)
    assert "blender_drivers" in p and "blender_weights" in p and "blender_actions" in p


def test_consultar_drivers_de_un_blend_en_segundo_plano(sandbox, bridge, tmp_path):
    _fb, client = bridge
    log = tmp_path / "args.txt"
    fake = tmp_path / "blender"
    fake.write_text(f"""#!/bin/sh
echo "$@" > {log}
case "$*" in
  *viejo.blend*) echo 'NMJSON:{{"ok": false, "error": "Consulta no válida. Opciones: ping"}}' ; exit 1 ;;
  *) echo 'NMJSON:{{"ok": true, "result": {{"total_drivers": 4}}}}' ;;
esac
""")
    fake.chmod(0o755)
    ft = FileTools([str(sandbox)])
    ft.blender, ft.blender_cmd = client, [str(fake)]
    for n in ("rig.blend", "viejo.blend"):
        (sandbox / n).write_bytes(b"BLENDER")
    for query, args in (("drivers", {"name": "*", "filter": "hand"}),
                        ("weights", {"name": "Body"}), ("actions", {"name": "", "filter": "walk"})):
        r = ft.call("blender_inspect_file", {"path": str(sandbox / "rig.blend"), "query": query,
                                             "name": args["name"], "filter": args.get("filter", "x")})
        assert r["total_drivers"] == 4
        assert log.read_text().split()[4] == query
        assert json.loads(log.read_text().split(" ", 5)[5]) == args
    assert "Instalar en Blender" in ft.call("blender_inspect_file", {
        "path": str(sandbox / "viejo.blend"), "query": "weights"})["error"]
    assert "actions" in ft.call("blender_inspect_file", {"path": str(sandbox / "rig.blend"),
                                                         "query": "nada"})["error"]
