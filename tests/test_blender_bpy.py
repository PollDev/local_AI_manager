"""Puente de Blender de punta a punta con el módulo bpy real (pip install bpy).
Se salta si bpy no está instalado (su versión de Python debe coincidir)."""
import importlib.util
import json
import sys
import threading
import time
from pathlib import Path

import pytest

bpy = pytest.importorskip("bpy")

import nm_blender  # noqa: E402

BRIDGE = Path(__file__).resolve().parent.parent / "blender_bridge" / "__init__.py"


@pytest.fixture(scope="module")
def bridge(tmp_path_factory):
    cfgdir = tmp_path_factory.mktemp("cfg")
    (cfgdir / "nemotron-manager").mkdir()
    cfg = {"port": 27599, "token": "t" * 32}
    (cfgdir / "nemotron-manager" / "blender_bridge.json").write_text(json.dumps(cfg))
    spec = importlib.util.spec_from_file_location("nemotron_bridge", BRIDGE,
                                                  submodule_search_locations=[])
    bb = importlib.util.module_from_spec(spec)
    sys.modules["nemotron_bridge"] = bb
    spec.loader.exec_module(bb)
    bb.CONFIG = cfgdir / "nemotron-manager" / "blender_bridge.json"
    bb.register()
    assert bb.start_server() == ""
    yield bb, nm_blender.BlenderClient(cfg)
    bb.unregister()


def run(bb, fn):
    """Lanza fn (que usa el cliente) en otro hilo y atiende la cola en este, como Blender."""
    out = {}

    def target():
        try:
            out["res"] = fn()
        except Exception as e:      # noqa: BLE001
            out["exc"] = e
    t = threading.Thread(target=target)
    t.start()
    while t.is_alive():
        bb.process_jobs()
        time.sleep(0.005)
    if "exc" in out:
        raise out["exc"]
    return out["res"]


@pytest.fixture
def rig():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.object.armature_add()
    rig = bpy.context.active_object
    rig.name = "RIG"
    bpy.ops.object.mode_set(mode="EDIT")
    eb = rig.data.edit_bones
    eb[0].name = "spine"
    c = eb.new("chest")
    c.head, c.tail, c.parent = eb[0].tail, (0, 0, 3), eb[0]
    bpy.ops.object.mode_set(mode="OBJECT")
    rig.pose.bones["chest"].constraints.new("COPY_ROTATION").target = rig
    return rig


def test_consultas(bridge, rig):
    bb, client = bridge
    info = run(bb, lambda: client.call("ping"))
    assert info["blender"].startswith(bpy.app.version_string.split()[0]) and info["active"] == "RIG"
    arm = run(bb, lambda: client.call("armature", detail=True))
    assert arm["total_bones"] == 2 and arm["bones"][1]["parent"] == "spine"
    assert arm["bones"][1]["constraints"][0] == {"type": "COPY_ROTATION", "name": "Copy Rotation",
                                                "target": "RIG"}
    assert run(bb, lambda: client.call("scene", type="armature"))["total"] == 1
    with pytest.raises(nm_blender.BlenderError, match="no ARMATURE|es MESH"):
        bpy.ops.mesh.primitive_cube_add()
        run(bb, lambda: client.call("armature", name="Cube"))
    mesh = run(bb, lambda: client.call("mesh", name="Cube"))
    assert mesh["vertices"] == 8


def test_script_y_operador(bridge, rig):
    bb, client = bridge
    code = ("import bpy\n\nrig = bpy.context.active_object\npBones = rig.pose.bones\n"
            "for pb in pBones:\n    pb.rotation_mode = 'XYZ'\nprint('hecho', len(pBones))\n")
    r = run(bb, lambda: client.call("run_script", code=code, label="rotaciones"))
    assert r["ok"] and r["output"] == "hecho 2\n"
    assert [pb.rotation_mode for pb in rig.pose.bones] == ["XYZ", "XYZ"]
    r = run(bb, lambda: client.call("run_script", code="x = 1/0"))
    assert not r["ok"] and r["error"].endswith("ZeroDivisionError: division by zero")
    assert "nemotron" not in r["error"].lower().split("traceback")[-1].split("\n")[1]
    r = run(bb, lambda: client.call("run_operator", idname="object.select_all",
                                    properties={"action": "DESELECT"}))
    assert r["result"] == ["FINISHED"] and not rig.select_get()
    with pytest.raises(nm_blender.BlenderError, match="No existe el operador"):
        run(bb, lambda: client.call("run_operator", idname="nada.de_nada"))


def test_operadores_del_usuario(bridge, rig):
    bb, client = bridge

    class MIRIG_OT_reset(bpy.types.Operator):
        """Pone el rig en reposo"""
        bl_idname = "mirig.reset_pose"
        bl_label = "Reset pose"
        fuerza: bpy.props.FloatProperty(default=1.0)

        def execute(self, context):
            print("reset", self.fuerza)
            return {"FINISHED"}
    MIRIG_OT_reset.__module__ = __name__          # un módulo de usuario (este archivo)
    bpy.utils.register_class(MIRIG_OT_reset)
    try:
        ops = run(bb, lambda: client.call("operators"))
        assert [o["idname"] for o in ops["operators"]] == ["mirig.reset_pose"]
        assert ops["operators"][0]["properties"] == ["fuerza"]
        r = run(bb, lambda: client.call("run_operator", idname="mirig.reset_pose",
                                        properties={"fuerza": 2.5}))
        assert r["output"] == "reset 2.5\n"
    finally:
        bpy.utils.unregister_class(MIRIG_OT_reset)


def test_scripts_desactivados_y_clave(bridge, rig, monkeypatch):
    bb, client = bridge
    monkeypatch.setattr(bb, "scripts_allowed", lambda: False)
    with pytest.raises(nm_blender.BlenderError, match="desactivado"):
        run(bb, lambda: client.call("run_script", code="print(1)"))
    bad = nm_blender.BlenderClient({"port": 27599, "token": "x" * 32})
    with pytest.raises(nm_blender.BlenderError, match="Clave"):
        run(bb, lambda: bad.call("ping"))


def test_instalar_como_addon_en_directorio_de_scripts(tmp_path, monkeypatch):
    """Los scripts que la app ejecuta dentro de Blender, con bpy real."""
    import addon_utils
    import contextlib
    import io
    p = bpy.context.preferences
    sd = p.filepaths.script_directories.new()
    sd.name, sd.directory = "PREFS", str(tmp_path / "MEGA")
    monkeypatch.setattr(bpy.ops.wm, "save_userpref", lambda: {"FINISHED"})
    try:
        def run_script(code, *args):
            out = io.StringIO()
            monkeypatch.setattr(sys, "argv", ["blender", "--", *args])
            with contextlib.redirect_stdout(out):
                exec(code, {"__name__": "__main__"})
            line = [x for x in out.getvalue().splitlines() if x.startswith("NMJSON:")][-1]
            return json.loads(line[7:])

        info = run_script(nm_blender._INFO_SCRIPT)
        assert info["script_dirs"] == [{"name": "PREFS", "path": str(tmp_path / "MEGA")}]
        assert info["user_default"].endswith("extensions/user_default")
        target = nm_blender.install_targets(info)[0]
        nm_blender.copy_addon(Path(target["dir"]))
        res = run_script(nm_blender._ENABLE_SCRIPT, "nemotron_bridge")
        assert res == {"disabled": [], "enabled": True, "error": None}
        mod = next(m for m in addon_utils.modules() if m.__name__ == "nemotron_bridge")
        assert addon_utils.module_bl_info(mod)["name"] == "Nemotron Bridge"
        assert run_script(nm_blender._INFO_SCRIPT)["enabled"] == ["nemotron_bridge"]
    finally:
        with contextlib.suppress(Exception):
            bpy.ops.preferences.addon_disable(module="nemotron_bridge")
        p.filepaths.script_directories.remove(sd)


def test_api_de_este_blender(bridge, rig):
    bb, client = bridge
    t = run(bb, lambda: client.call("api", name="PoseBone"))
    props = {p["name"]: p for p in t["properties"]}
    assert "QUATERNION" in props["rotation_mode"]["items"]
    assert props["constraints"]["of"] == "Constraint"
    assert any(f["name"] == "evaluate_envelope" for f in t["functions"])
    p = run(bb, lambda: client.call("api", name="bpy.types.PoseBone.rotation_mode"))
    assert p["property"]["type"] == "ENUM"
    op = run(bb, lambda: client.call("api", name="bpy.ops.armature.symmetrize"))
    assert any(x["name"] == "direction" for x in op["properties"])
    s = run(bb, lambda: client.call("api", search="symmetr"))
    assert "armature.symmetrize" in s["operators"]
    with pytest.raises(nm_blender.BlenderError, match="Parecidos: .*PoseBone"):
        run(bb, lambda: client.call("api", name="Posebon"))
    with pytest.raises(nm_blender.BlenderError, match="no tiene la propiedad"):
        run(bb, lambda: client.call("api", name="PoseBone.inventada"))


def test_resumen_del_archivo(bridge, rig, tmp_path):
    bb, client = bridge
    img = bpy.data.images.new("textura", 4, 4)
    img.source, img.filepath = "FILE", str(tmp_path / "no_existe.png")
    bpy.data.materials.new("huerfano")
    f = run(bb, lambda: client.call("file"))
    assert f["datablocks"]["armatures"] == 1
    assert {"type": "images", "name": "textura", "path": str(tmp_path / "no_existe.png")} in f["missing_files"]
    assert "huerfano" in f["orphans"]["materials"]


def test_filtro_de_scripts(bridge, rig):
    bb, client = bridge
    r = run(bb, lambda: client.call("run_script", code="import sys\nsys.exit(3)"))
    assert not r["ok"] and "sys.exit() no está permitido" in r["error"]
    r = run(bb, lambda: client.call("run_script", code="raise SystemExit"))
    assert not r["ok"] and "SystemExit" in r["error"]
    r = run(bb, lambda: client.call("run_script", code="import bpy\nbpy.ops.wm.read_factory_settings()"))
    assert not r["ok"] and "no está permitido" in r["error"]
    with pytest.raises(nm_blender.BlenderError, match="no está permitido"):
        run(bb, lambda: client.call("run_operator", idname="wm.quit_blender"))
    # el filtro se retira después: bpy.ops y sys.exit vuelven a ser los originales
    assert sys.exit.__name__ == "exit"
    assert run(bb, lambda: client.call("ping"))["active"] == "RIG"


def test_orden_de_terminal_solo_lectura(bridge, rig, capsys):
    bb, _client = bridge
    assert bb._cli(["armature", json.dumps({"name": "RIG"})]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1][7:])
    assert out["ok"] and out["result"]["total_bones"] == 2
    assert bb._cli(["run_script", json.dumps({"code": "print(1)"})]) == 1
    assert "no válida" in capsys.readouterr().out
    assert bb._cli(["armature", "[1]"]) == 1


def test_temporizador_adaptativo(bridge, monkeypatch):
    bb, client = bridge
    monkeypatch.setattr(bb, "_last_work", 0.0)
    assert bb.process_jobs() == bb.TIMER_IDLE           # en reposo, despacio
    assert run(bb, lambda: client.call("ping"))
    assert bb.process_jobs() == bb.TIMER_ACTIVE         # tras trabajar, rápido


def test_capturas_eleccion_de_area(bridge, rig):
    bb, client = bridge
    win, area = bb._find_area("VIEW_3D")
    assert area is not None and area.ui_type == "VIEW_3D"
    assert bb._find_area("GRAPH_EDITOR") == (None, None)
    with pytest.raises(nm_blender.BlenderError, match="sin interfaz"):     # bpy de pip no tiene pantalla
        run(bb, lambda: client.call("screenshot", area="VIEW_3D"))


def test_ops_exist_y_api_sin_ruido(bridge, rig):
    bb, client = bridge
    r = run(bb, lambda: client.call("ops_exist", names=["object.mode_set", "armature.edit_bone_add"]))
    assert list(r["missing"]) == ["armature.edit_bone_add"]
    assert r["missing"]["armature.edit_bone_add"]           # algún parecido de armature.*
    assert all(s.startswith("armature.") for s in r["missing"]["armature.edit_bone_add"])
    t = run(bb, lambda: client.call("api", name="bone"))     # minúsculas → Bone
    assert t["type"] == "Bone"
    with pytest.raises(nm_blender.BlenderError) as e:
        run(bb, lambda: client.call("api", name="EditBon"))
    assert "EditBone" in str(e.value) and "_OT_" not in str(e.value)
    s = run(bb, lambda: client.call("api", search="bone"))
    assert not any("_OT_" in x or "_PT_" in x for x in s["types"])


def test_vigilancia_del_modo_autonomo(bridge, rig, tmp_path):
    bb, client = bridge
    target = tmp_path / "x.txt"
    cases = {
        "open escribir": f"open({str(target)!r}, 'w').write('x')",
        "__import__": "__import__('o' + 's').system('true')",
        "subclasses": ("c = [x for x in ().__class__.__base__.__subclasses__() "
                       "if x.__name__ == '_wrap_close'][0]\nc.__init__.__globals__['system']('true')"),
        "red": "import socket\nsocket.create_connection(('127.0.0.1', 9), timeout=1)",
        "borrar": f"import os\nos.remove({str(BRIDGE)!r})",
        "operador wm": "import bpy\nbpy.ops.wm.save_as_mainfile(filepath='/tmp/x.blend')",
        "except tragado": "try:\n    __import__('os').system('true')\nexcept Exception:\n    pass\nprint('sigo')",
    }
    for name, code in cases.items():
        r = run(bb, lambda c=code: client.call("run_script", code=c, strict=True, time_limit=5))
        assert not r["ok"] and r["blocked"], name
    assert not target.exists() and BRIDGE.exists()
    # leer sí se puede, bpy funciona y, sin strict (aprobado por el usuario), no se vigila
    r = run(bb, lambda: client.call("run_script", strict=True,
                                    code=f"import bpy\nprint(open({str(BRIDGE)!r}).read(3), len(bpy.data.objects))"))
    assert r["ok"] and "blocked" not in r
    r = run(bb, lambda: client.call("run_script", code=f"open({str(target)!r}, 'w').write('x')"))
    assert r["ok"] and target.exists()
    assert bb._GUARD["on"] is False


def test_limite_de_tiempo(bridge, rig):
    bb, client = bridge
    import time
    for code in ("while True:\n    pass", "while True:\n    try:\n        x = 1\n    except Exception:\n        pass"):
        t = time.monotonic()
        r = run(bb, lambda c=code: client.call("run_script", code=c, strict=True, time_limit=1))
        assert not r["ok"] and "Tiempo agotado" in r["error"]
        assert time.monotonic() - t < 5
    assert run(bb, lambda: client.call("run_script", code="print('vivo')"))["output"] == "vivo\n"


def test_punto_de_restauracion(bridge, rig, tmp_path):
    bb, client = bridge
    d = tmp_path / "ckpt"
    paths = []
    for _ in range(3):
        paths.append(run(bb, lambda: client.call("checkpoint", directory=str(d), keep=2))["path"])
        time.sleep(1.05)
    left = sorted(p.name for p in d.glob("*.blend"))
    assert len(left) == 2 and Path(paths[-1]).name in left


def test_puente_dentro_del_sandbox(tmp_path):
    """El bpy real dentro de bwrap, con el puente por socket de archivo."""
    import subprocess
    import nm_sandbox
    if not nm_sandbox.check()[0]:
        pytest.skip("bwrap no puede crear sandboxes aquí")
    import glob as _glob
    work = tmp_path / "trabajo"
    work.mkdir()
    site = _glob.glob(sys.prefix + "/lib/python3*/site-packages")[0]
    server = tmp_path / "server.py"
    server.write_text(f"""
import sys, time, importlib.util
sys.path.insert(0, {site!r})
import bpy
spec = importlib.util.spec_from_file_location("nb2", {str(BRIDGE)!r}, submodule_search_locations=[])
bb = importlib.util.module_from_spec(spec); sys.modules["nb2"] = bb; spec.loader.exec_module(bb)
print("start:", repr(bb.start_server()), flush=True)
t0 = time.time()
while time.time() - t0 < 30:
    bb.process_jobs(); time.sleep(0.01)
""")
    cfg = nm_blender.bridge_config()
    cmd = nm_sandbox.build_cmd([sys.executable, str(server)], rw_dirs=[str(work)],
                               ro_dirs=[sys.prefix, str(BRIDGE.parent), str(server)], gui=False)
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        line = ""
        for _ in range(200):
            line = p.stdout.readline()
            if line.startswith("start:") or not line:
                break
        assert line.strip() == "start: ''"
        c = nm_blender.BlenderClient(cfg)
        assert c.call("ping")["sandboxed"] is True
        r = c.call("run_script", code=f"open({str(work / 'ok.txt')!r}, 'w').write('hecho')")
        assert r["ok"] and (work / "ok.txt").read_text() == "hecho"
        r = c.call("run_script", code="import os\nprint(os.path.exists(os.path.expanduser('~/.ssh')))")
        assert r["output"].strip() == "False"
        r = c.call("run_script", code=f"import os\nos.remove({str(BRIDGE)!r})")
        assert not r["ok"] and "Read-only" in r["error"]
    finally:
        p.terminate()
        p.wait(10)


def test_receta_del_prompt_hueso_por_vertice(bridge):
    """La receta que el prompt da al modelo funciona de verdad, en modo vigilado."""
    bb, client = bridge
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add()
    bpy.ops.object.mode_set(mode="EDIT")          # el cubo en modo edición, como en la vida real
    code = """import bpy
cube = bpy.data.objects['Cube']
if bpy.context.object and bpy.context.object.mode != 'OBJECT':
    bpy.ops.object.mode_set(mode='OBJECT')
verts = [cube.matrix_world @ v.co for v in cube.data.vertices]
arm = bpy.data.armatures.new("VertexRig")
rig = bpy.data.objects.new("VertexRig", arm)
bpy.context.collection.objects.link(rig)
bpy.context.view_layer.objects.active = rig
rig.select_set(True)
bpy.ops.object.mode_set(mode='EDIT')
for i, co in enumerate(verts):
    b = arm.edit_bones.new(f"v_{i:02d}")
    b.head, b.tail = co, (co.x, co.y, co.z + 0.1)
bpy.ops.object.mode_set(mode='OBJECT')
print(len(arm.bones), "huesos")
"""
    r = run(bb, lambda: client.call("run_script", code=code, strict=True, time_limit=10))
    assert r["ok"], r
    assert r["output"].strip() == "8 huesos" and "blocked" not in r


def test_exit_termina_el_script_sin_error(bridge, rig):
    bb, client = bridge
    r = run(bb, lambda: client.call("run_script", strict=True,
                                    code="print('antes')\nexit()\nprint('después')"))
    assert r["ok"] and r["output"] == "antes\n" and "blocked" not in r


def test_armature_en_modo_edicion_se_lee_bien(bridge, rig):
    bb, client = bridge
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    rig.data.edit_bones.new("nuevo").tail = (0, 0, 1)      # aún no está en rig.data.bones
    a = run(bb, lambda: client.call("armature", name="RIG"))
    assert a["total_bones"] == 3 and "nuevo" in [b["name"] for b in a["bones"]]
    bpy.ops.object.mode_set(mode="OBJECT")


def test_receta_de_skinning_deforma_de_verdad(bridge):
    bb, client = bridge
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add()
    code = """import bpy
cube = bpy.data.objects['Cube']
verts = [cube.matrix_world @ v.co for v in cube.data.vertices]
arm = bpy.data.armatures.new("Rig")
rig = bpy.data.objects.new("Rig", arm)
bpy.context.collection.objects.link(rig)
bpy.context.view_layer.objects.active = rig
rig.select_set(True)
bpy.ops.object.mode_set(mode='EDIT')
for i, co in enumerate(verts):
    b = arm.edit_bones.new(f"v_{i}")
    b.head, b.tail = co, (co.x, co.y, co.z + 0.2)
bpy.ops.object.mode_set(mode='OBJECT')
cube.parent = rig
mod = cube.modifiers.get("Armature") or cube.modifiers.new("Armature", 'ARMATURE')
mod.object = rig
for i in range(len(verts)):
    vg = cube.vertex_groups.get(f"v_{i}") or cube.vertex_groups.new(name=f"v_{i}")
    vg.add([i], 1.0, 'REPLACE')
print(len(cube.vertex_groups), "grupos")
"""
    r = run(bb, lambda: client.call("run_script", code=code, strict=True, time_limit=10))
    assert r["ok"] and r["output"].strip() == "8 grupos", r
    m = run(bb, lambda: client.call("mesh", name="Cube"))
    assert m["vertex_groups_total"] == 8 and m["modifiers"][0]["object"] == "Rig"
    # mover un hueso mueve su vértice (y solo ese)
    cube, rig = bpy.data.objects["Cube"], bpy.data.objects["Rig"]
    dg = bpy.context.evaluated_depsgraph_get()
    before = [v.co.copy() for v in cube.evaluated_get(dg).data.vertices]
    rig.pose.bones["v_0"].location = (0, 1, 0)
    dg.update()
    after = [v.co.copy() for v in cube.evaluated_get(dg).data.vertices]
    moved = [i for i in range(8) if (after[i] - before[i]).length > 0.5]
    assert moved == [0]
