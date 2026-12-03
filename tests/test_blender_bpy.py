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
    (cfgdir / "local-ai-manager").mkdir()
    cfg = {"port": 27599, "token": "t" * 32}
    (cfgdir / "local-ai-manager" / "blender_bridge.json").write_text(json.dumps(cfg))
    spec = importlib.util.spec_from_file_location("local_ai_bridge", BRIDGE,
                                                  submodule_search_locations=[])
    bb = importlib.util.module_from_spec(spec)
    sys.modules["local_ai_bridge"] = bb
    spec.loader.exec_module(bb)
    bb.CONFIG = cfgdir / "local-ai-manager" / "blender_bridge.json"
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
    sd.name, sd.directory = "PREFS", str(tmp_path / "Nube")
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
        assert info["script_dirs"] == [{"name": "PREFS", "path": str(tmp_path / "Nube")}]
        assert info["user_default"].endswith("extensions/user_default")
        target = nm_blender.install_targets(info)[0]
        nm_blender.copy_addon(Path(target["dir"]))
        res = run_script(nm_blender._ENABLE_SCRIPT, "local_ai_bridge")
        assert res == {"disabled": [], "enabled": True, "error": None}
        mod = next(m for m in addon_utils.modules() if m.__name__ == "local_ai_bridge")
        assert addon_utils.module_bl_info(mod)["name"] == "Local AI Bridge"
        assert run_script(nm_blender._INFO_SCRIPT)["enabled"] == ["local_ai_bridge"]
    finally:
        with contextlib.suppress(Exception):
            bpy.ops.preferences.addon_disable(module="local_ai_bridge")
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
    assert not bb._STRICT.is_strict()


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


def _rig_con_drivers(rig):
    """rig de la fixture + un control sin deformar y drivers de varios tipos."""
    bpy.ops.object.mode_set(mode="EDIT")
    eb = rig.data.edit_bones
    c = eb.new("ctrl")
    c.head, c.tail, c.use_deform = (1, 0, 0), (1, 0, 1), False
    bpy.ops.object.mode_set(mode="OBJECT")
    rig["giro"] = 0.0
    fc = rig.pose.bones["chest"].driver_add("rotation_euler", 0)
    v = fc.driver.variables.new()
    v.type = "TRANSFORMS"
    v.targets[0].id, v.targets[0].bone_target = rig, "ctrl"
    v.targets[0].transform_type, v.targets[0].transform_space = "LOC_Z", "LOCAL_SPACE"
    fc.driver.expression = "var * 2"
    fc.keyframe_points[1].co = (1.0, 3.0)                     # curva de mapeo propia
    fc = rig.pose.bones["spine"].driver_add("scale", 1)
    fc.driver.type = "AVERAGE"
    v = fc.driver.variables.new()
    v.type = "SINGLE_PROP"
    v.targets[0].id, v.targets[0].data_path = rig, '["giro"]'
    fc = rig.pose.bones["spine"].driver_add("location", 2)
    v = fc.driver.variables.new()
    v.type = "ROTATION_DIFF"
    for t, b in zip(v.targets, ("spine", "ctrl")):
        t.id, t.bone_target = rig, b
    fc.driver.expression = "no_existe(var)"                   # expresión rota
    return rig


def test_drivers(bridge, rig):
    bb, client = bridge
    _rig_con_drivers(rig)
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
    cube.shape_key_add(name="Basis")
    sk = cube.shape_key_add(name="Sonrisa")
    fc = sk.driver_add("value")
    v = fc.driver.variables.new()
    v.targets[0].id, v.targets[0].data_path = rig, 'pose.bones["ctrl"].location[2]'
    fc.driver.expression = "var"
    bpy.context.view_layer.update()
    res = run(bb, lambda: client.call("drivers", name="RIG"))
    assert res["total_drivers"] == 3 and res["matching"] == 3 and res["invalid"] == 1
    by_path = {(d["path"], d["index"]): d for d in res["drivers"]}
    d = by_path[('pose.bones["chest"].rotation_euler', 0)]
    assert d["bone"] == "chest" and d["expression"] == "var * 2" and d["owner"] == "object"
    assert d["variables"] == [{"name": "var", "type": "TRANSFORMS", "targets": [
        {"id": "RIG", "bone": "ctrl", "transform": "LOC_Z", "space": "LOCAL_SPACE"}]}]
    assert d["curve"] == {"keyframes": 2, "points": [[0.0, 0.0], [1.0, 3.0]]}
    d = by_path[('pose.bones["spine"].scale', 1)]
    assert d["type"] == "AVERAGE" and "expression" not in d and "curve" not in d
    assert d["variables"][0]["targets"] == [{"id": "RIG", "path": '["giro"]'}]
    d = by_path[('pose.bones["spine"].location', 2)]
    assert d["invalid"] and [t["bone"] for t in d["variables"][0]["targets"]] == ["spine", "ctrl"]
    # filter encuentra lo que lee un hueso (en las variables) y lo que lo mueve (la ruta)
    res = run(bb, lambda: client.call("drivers", name="*", filter="ctrl"))
    assert res["object"] == "*" and res["total_drivers"] == 4 and res["matching"] == 3
    sonrisa = next(d for d in res["drivers"] if d["owner"] == "shape_keys")
    assert sonrisa["object"] == "Cube" and sonrisa["path"] == 'key_blocks["Sonrisa"].value'
    assert run(bb, lambda: client.call("drivers", name="RIG", filter="spine"))["matching"] == 2
    assert run(bb, lambda: client.call("drivers", name="Cube"))["total_drivers"] == 1
    with pytest.raises(nm_blender.BlenderError, match="No existe"):
        run(bb, lambda: client.call("drivers", name="NADA"))


def _cubo_con_pesos(rig):
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
    cube.modifiers.new("Armature", "ARMATURE").object = rig
    vg = {n: cube.vertex_groups.new(name=n) for n in ("spine", "extra", "vacio")}
    vg["spine"].add([0, 1, 2], 1.0, "REPLACE")
    vg["spine"].add([3], 0.5, "REPLACE")
    vg["extra"].add([3], 0.2, "REPLACE")
    for i in range(5):                                         # vértice 4: 5 influencias
        g = cube.vertex_groups.new(name=f"b{i}")
        g.add([4], 0.2, "REPLACE")
    return cube


def test_pesos(bridge, rig):
    bb, client = bridge
    bpy.ops.object.mode_set(mode="EDIT")
    for i in range(5):
        b = rig.data.edit_bones.new(f"b{i}")
        b.head, b.tail = (i, 1, 0), (i, 1, 1)
    bpy.ops.object.mode_set(mode="OBJECT")
    cube = _cubo_con_pesos(rig)
    res = run(bb, lambda: client.call("weights", name=cube.name))
    assert res["vertices"] == 8 and res["armature_modifier"] and res["vertex_groups_total"] == 8
    groups = {g["name"]: g for g in res["groups"]}
    assert groups["spine"] == {"name": "spine", "vertices": 4, "min": 0.5, "max": 1.0, "avg": 0.875}
    assert groups["extra"]["deform_bone"] is False and groups["vacio"]["vertices"] == 0
    pr = res["problems"]
    assert pr["without_deform_weight"] == {"count": 3, "sample": [5, 6, 7]}
    assert pr["not_normalized"]["sample"] == [3]
    assert pr["over_4_influences"] == {"count": 1, "sample": [4]} and pr["max_influences"] == 5
    assert pr["empty_groups"] == ["vacio"]
    assert pr["groups_without_deform_bone"] == ["extra", "vacio"]
    assert pr["deform_bones_without_group"] == ["chest"]
    v = run(bb, lambda: client.call("weights", name=cube.name, vertex=3))
    assert v["groups"] == [{"group": "spine", "weight": 0.5},
                           {"group": "extra", "weight": 0.2, "deform": False}]
    assert v["total_deform"] == 0.5
    g = run(bb, lambda: client.call("weights", name=cube.name, group="spine"))
    assert g["vertices"] == 4 and g["deform_bone"] and g["sample"][0] == {"vertex": 0, "weight": 1.0}
    assert g["bounds"]["min"][0] == g["bounds"]["max"][0] == -1.0
    with pytest.raises(nm_blender.BlenderError, match="Parecidos: spine"):
        run(bb, lambda: client.call("weights", name=cube.name, group="spin"))
    with pytest.raises(nm_blender.BlenderError, match="entre 0 y 7"):
        run(bb, lambda: client.call("weights", name=cube.name, vertex=99))
    with pytest.raises(nm_blender.BlenderError, match="no MESH"):
        run(bb, lambda: client.call("weights", name="RIG"))
    # selección en modo edición: se lee del bmesh, sin salir del modo
    bpy.context.view_layer.objects.active = cube
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="DESELECT")
    bpy.ops.object.mode_set(mode="OBJECT")
    cube.data.vertices[3].select = cube.data.vertices[4].select = True
    bpy.ops.object.mode_set(mode="EDIT")
    s = run(bb, lambda: client.call("weights", name=cube.name, selected=True))
    assert s["selected_vertices"] == 2 and [d["vertex"] for d in s["selected"]] == [3, 4]
    assert {g["name"] for g in s["groups"]} == {"spine", "extra", "b0", "b1", "b2", "b3", "b4"}
    assert s["problems"]["over_4_influences"]["count"] == 1
    bpy.ops.object.mode_set(mode="OBJECT")
    # sin modificador Armature, todos los grupos cuentan como deformantes
    cube.modifiers.clear()
    res = run(bb, lambda: client.call("weights", name=cube.name))
    assert not res["armature_modifier"] and "groups_without_deform_bone" not in res["problems"]
    assert res["problems"]["not_normalized"]["sample"] == [3]       # 0,5 + 0,2 de «extra»


def test_acciones(bridge, rig):
    bb, client = bridge
    pb = rig.pose.bones["chest"]
    for f, x in ((1, 0.0), (24, 1.0)):
        pb.location.x = x
        pb.keyframe_insert("location", index=0, frame=f)
    walk = rig.animation_data.action
    walk.name = "walk"
    walk["meta"] = {"prop": "abrir", "min": 0.0}
    pose = bpy.data.actions.new("mano_abierta")
    pose.use_fake_user = True
    slot = pose.slots.new("OBJECT", "RIG")
    bag = pose.layers.new("L").strips.new(type="KEYFRAME").channelbag(slot, ensure=True)
    fc = bag.fcurves.new('pose.bones["spine"].rotation_euler', index=1)
    fc.keyframe_points.insert(0, 0.0)
    fc.keyframe_points.insert(10, 1.5)
    pb.constraints.new("ACTION").action = pose
    tr = rig.animation_data.nla_tracks.new()
    tr.strips.new("tira", 30, walk).mute = True
    res = run(bb, lambda: client.call("actions"))
    assert res["total"] == res["matching"] == 2
    a = {d["name"]: d for d in res["actions"]}
    w = a["walk"]
    assert w["frames"] == [1.0, 24.0] and w["channels"] == 1 and w["keyframes"] == 2
    assert w["bones"] == ["chest"] and w["custom_props"] == {"meta": {"prop": "abrir", "min": 0.0}}
    assert {"active": "RIG", "slot": w["slots"][0]} in w["used_by"]
    assert {"nla": "RIG", "track": tr.name, "strip": "tira", "muted": True} in w["used_by"]
    m = a["mano_abierta"]
    assert m["fake_user"] and m["bones"] == ["spine"] and m["frames"] == [0.0, 10.0]
    assert m["used_by"] == [{"constraint": "RIG:chest", "name": "Action"}]
    assert run(bb, lambda: client.call("actions", filter="MANO"))["matching"] == 1
    d = run(bb, lambda: client.call("actions", name="mano_abierta"))
    assert d["channel_list"] == [{"path": 'pose.bones["spine"].rotation_euler', "index": 1,
                                  "keyframes": 2, "range": [0.0, 10.0], "values": [0.0, 1.5]}]
    assert "bones" not in d and d["matching_channels"] == 1
    assert run(bb, lambda: client.call("actions", name="walk", filter="rotation"))[
        "matching_channels"] == 0
    with pytest.raises(nm_blender.BlenderError, match="Parecidas: mano_abierta"):
        run(bb, lambda: client.call("actions", name="mano"))


def test_consultas_nuevas_desde_la_terminal(bridge, rig, capsys):
    bb, _client = bridge
    _rig_con_drivers(rig)
    for query in ("drivers", "actions"):
        assert bb._cli([query, json.dumps({"name": "RIG"} if query == "drivers" else {})]) == 0
    out = [json.loads(line[7:]) for line in capsys.readouterr().out.splitlines()
           if line.startswith("NMJSON:")]
    assert out[0]["result"]["total_drivers"] == 3 and out[1]["ok"]
    assert set(nm_blender.INSPECT_QUERIES) <= set(bb.READ_ONLY)


def _strict(bb, client, code, limit=5):
    return run(bb, lambda: client.call("run_script", code=code, strict=True, time_limit=limit))


def test_la_vigilancia_no_se_puede_apagar(bridge, rig, tmp_path):
    """El script autónomo no puede desactivar la vigilancia desde dentro: el estado no
    está en ninguna variable que pueda cambiar (antes bastaba sys._local_ai_guard)."""
    bb, client = bridge
    target = tmp_path / "x.txt"
    code = ("import typing\n"
            "s = typing.sys\n"
            "s.__dict__.get('_local_ai_guard', {})['on'] = False\n"
            f"s.modules['builtins'].open({str(target)!r}, 'w').write('x')")
    r = _strict(bb, client, code)
    assert not r["ok"] and r["blocked"] and not target.exists()


def test_codigo_diferido_del_script_sigue_vigilado(bridge, rig, tmp_path):
    """Una función del script guardada para después (drivers, timers…) se ejecuta con
    la vigilancia puesta aunque el script haya terminado."""
    bb, client = bridge
    target = tmp_path / "carpeta"
    code = ("import bpy, fnmatch\n"
            f"def f():\n    fnmatch.os.mkdir({str(target)!r})\n"
            "def g():\n    bpy.ops.wm.redraw_timer(type='DRAW', iterations=1)\n"
            "bpy.app.driver_namespace['local_ai_f'] = f\n"
            "bpy.app.driver_namespace['local_ai_g'] = g\n")
    r = _strict(bb, client, code)
    assert r["ok"], r
    ns = bpy.app.driver_namespace
    try:
        with pytest.raises(PermissionError):
            ns["local_ai_f"]()
        with pytest.raises(RuntimeError, match="modo autónomo"):
            ns["local_ai_g"]()
    finally:
        ns.pop("local_ai_f", None)
        ns.pop("local_ai_g", None)
    assert not target.exists()


def test_no_deja_callables_de_fuera_para_despues(bridge, rig, tmp_path):
    """functools.partial(os.mkdir, …) no tiene marcos del script: no se puede registrar."""
    bb, client = bridge
    target = tmp_path / "carpeta"
    p = f"functools.partial(fnmatch.os.mkdir, {str(target)!r})"
    cases = {
        "timer": f"bpy.app.timers.register({p}, first_interval=0.0)",
        "msgbus": (f"bpy.msgbus.subscribe_rna(key=(bpy.types.Object, 'location'), "
                   f"owner=object(), args=(), notify={p})"),
        "draw handler": f"bpy.types.SpaceView3D.draw_handler_add({p}, (), 'WINDOW', 'POST_VIEW')",
        "propiedad": f"bpy.types.Object.local_ai_x = bpy.props.FloatProperty(update={p})",
        "clase": "class P(bpy.types.PropertyGroup):\n    pass\nbpy.utils.register_class(P)",
    }
    for name, line in cases.items():
        r = _strict(bb, client, f"import bpy, fnmatch, functools\n{line}")
        assert not r["ok"] and r["blocked"], name
    before = list(bpy.app.handlers.depsgraph_update_post)
    r = _strict(bb, client, "import bpy, fnmatch, functools\n"
                f"bpy.app.handlers.depsgraph_update_post.append({p})\n"
                f"bpy.app.driver_namespace['local_ai_p'] = {p}\n")
    assert not r["ok"] and r["blocked"]
    assert list(bpy.app.handlers.depsgraph_update_post) == before
    assert "local_ai_p" not in bpy.app.driver_namespace
    assert not target.exists()
    # y lo que es del propio script sí se puede usar
    r = _strict(bb, client, "import bpy\ndef t():\n    return None\n"
                "bpy.app.timers.register(t, first_interval=100.0)\n"
                "bpy.app.timers.unregister(t)\n")
    assert r["ok"], r


def test_ni_hilos_ni_gc_ni_codigo_nuevo(bridge, rig):
    bb, client = bridge
    cases = {
        "hilo": "import typing\ntyping.sys.modules['_thread'].start_new_thread(print, ('x',))",
        "gc": "import typing\ntyping.sys.modules['gc'].get_objects()",
        "code.replace": "f = lambda: 1\nf.__code__.replace(co_filename='x')",
        "compile": "import typing\ntyping.sys.modules['builtins'].compile('1', 'x', 'eval')",
        "_getframe": "import typing\ntyping.sys._getframe(0)",
    }
    for name, code in cases.items():
        r = _strict(bb, client, code)
        assert not r["ok"] and r["blocked"], name
    # pero los módulos que miran la pila por dentro siguen funcionando
    r = _strict(bb, client, "import enum, collections, dataclasses\n"
                "class C(enum.Enum):\n    A = 1\n"
                "P = collections.namedtuple('P', 'x y')\n"
                "@dataclasses.dataclass\nclass D:\n    x: int = 0\n"
                "print(C.A.name, P(1, 2).y, D().x)")
    assert r["ok"] and r["output"] == "A 2 0\n", r


def test_limite_de_tiempo_aunque_se_atrape(bridge, rig):
    """Un script que atrapa la interrupción («except BaseException») la recibe otra vez."""
    bb, client = bridge
    code = ("for _ in range(2):\n"
            "    try:\n        while True:\n            pass\n"
            "    except BaseException:\n        pass\n"
            "while True:\n    pass\n")
    t = time.monotonic()
    r = _strict(bb, client, code, limit=1)
    assert not r["ok"] and "Tiempo agotado" in r["error"]
    assert time.monotonic() - t < 10
    assert run(bb, lambda: client.call("run_script", code="print('vivo')"))["output"] == "vivo\n"
