"""Política «solo bpy»: qué se ejecuta solo en modo autónomo y qué avisa en el plan."""
import pytest

from nm_policy import analyze, describe

RIGGING = '''import bpy
import math
from mathutils import Vector, Matrix
import bmesh

rig = bpy.context.active_object
pBones = rig.pose.bones
eBones = rig.data.edit_bones
bpy.ops.object.mode_set(mode='EDIT')
for i, v in enumerate(bpy.data.objects['Cube'].data.vertices):
    b = eBones.new(f"v_{i:03d}")
    b.head = v.co
    b.tail = v.co + Vector((0, 0, 0.1))
bpy.ops.object.mode_set(mode='POSE')
c = pBones[0].constraints.new('COPY_ROTATION')
d = pBones[0].driver_add('location', 0).driver
d.expression = 'var * 2'
print(len(eBones), math.pi, getattr(rig, "name"))
'''


def test_script_de_rigging_pasa():
    assert analyze(RIGGING) == []


@pytest.mark.parametrize("code, what", [
    ("import os", "import os"),
    ("import subprocess as sp", "import subprocess"),
    ("from pathlib import Path", "from pathlib"),
    ("from . import x", "from ."),
    ("open('/x', 'w')", "open()"),
    ("eval('1')", "eval()"),
    ("exec('x=1')", "exec()"),
    ("__import__('os')", "__import__()"),
    ("x = ().__class__.__base__.__subclasses__()", ".__subclasses__"),
    ("f.__globals__['os']", ".__globals__"),
    ("print(__builtins__)", "__builtins__"),
    ("getattr(o, n)", "getattr(…, <texto variable>)"),
    ("getattr(o, '__dict__')", "getattr(…, '__dict__')"),
    ("import bpy\nbpy.ops.wm.save_as_mainfile(filepath='/x')", "bpy.ops.wm.save_as_mainfile"),
    ("import bpy\nbpy.ops.preferences.addon_install(filepath='/x.zip')", "bpy.ops.preferences.addon_install"),
    ("import bpy\nbpy.ops.export_scene.fbx(filepath='/x')", "bpy.ops.export_scene.fbx"),
    ("import bpy\nbpy.ops.script.python_file_run(filepath='/x')", "bpy.ops.script.python_file_run"),
    ("import bpy\nbpy.context.preferences.filepaths.use_scripts_auto_execute = True", "bpy.context.preferences"),
    ("import bpy\nbpy.app.handlers.load_post.append(f)", "bpy.app.handlers"),
    ("import bpy\nbpy.app.timers.register(f)", "bpy.app.timers"),
    ("import bpy\nbpy.data.libraries.write('/x.blend', set())", "bpy.data.libraries.write"),
    ("import bpy\nbpy.data.texts['a'].use_module = True", "use_module"),
    ("img.save()", "img.save"),
    ("import bpy\nbpy.context.scene.render.filepath = '/tmp/x'", "render.filepath = …"),
    ("from bpy.utils import execfile", "execfile"),
    ("breakpoint()", "breakpoint()"),
    ("def x(:", "sintaxis"),
])
def test_se_detecta(code, what):
    found = analyze(code)
    assert any(what in f["what"] for f in found), found


def test_descripcion_con_lineas():
    text = describe(analyze("import bpy\nimport os\nopen('/x','w')\n"))
    assert "línea 2: import os" in text and "línea 3: open()" in text
    assert "y 2 más" in describe(analyze("import os\nimport sys\nimport socket\n"), limit=1)


def test_exit_esta_permitido():
    # el puente lo convierte en «terminar el script»
    assert analyze("import bpy\nif not bpy.data.objects:\n    exit()\nquit()") == []


@pytest.mark.parametrize("code, what", [
    # código para más tarde escrito de otra forma
    ("import bpy\ngetattr(bpy.app, 'timers').register(f)", "getattr(…, 'timers')"),
    ("from bpy.app import timers\ntimers.register(f)", "from bpy.app import timers"),
    ("from bpy.app import handlers", "from bpy.app import handlers"),
    ("import bpy\na = bpy.app\na.timers.register(f)", "a.timers"),
    ("import bpy\nbpy.app.driver_namespace['f'] = f", "driver_namespace"),
    ("import bpy.app.timers as t", "import bpy.app.timers"),
    # operadores por alias
    ("from bpy.ops import wm\nwm.quit_blender()", "from bpy.ops import wm"),
    ("import bpy\nw = bpy.ops.wm\nw.quit_blender()", "bpy.ops.wm"),
    ("from bpy import ops\nops.render.render()", "bpy.ops.render"),
    ("import bpy\ngetattr(bpy.ops, 'wm').quit_blender()", "getattr(…, 'wm')"),
    # módulos permitidos que llevan a os o sys
    ("import fnmatch\nfnmatch.os.system('x')", "fnmatch.os"),
    ("import typing\ntyping.sys.modules", "typing.sys"),
    ("import enum\nenum.bltns.open", "enum.bltns"),
    ("import random\nrandom._os.urandom", "random._os"),
    ("import bpy\nbpy.utils._os", "bpy.utils._os"),
    ("import dataclasses\ndataclasses.inspect.currentframe()", "dataclasses.inspect"),
    ("import fnmatch\ngetattr(fnmatch, 'os')", "getattr(…, 'os')"),
    ("from fnmatch import os", "from fnmatch import os"),
    ("import operator\noperator.attrgetter('os')", "operator.attrgetter"),
    ("import fnmatch\nvars(fnmatch)['o' + 's']", "vars()"),
])
def test_se_detectan_los_rodeos(code, what):
    found = analyze(code)
    assert any(what in f["what"] for f in found), found


def test_sin_falsos_positivos_en_rigging():
    code = '''import bpy
import bmesh
from mathutils import Vector
from bpy.props import FloatProperty
import numpy as np

rig = bpy.context.active_object
pBones = rig.pose.bones
self_like = rig.data
bm = bmesh.new()
bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.001)
bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
bpy.ops.object.mode_set(mode='POSE')
arr = np.zeros(3)
for pb in pBones:
    pb["_peso"] = 1.0
    c = pb.constraints.get("COPY_ROTATION")
print(getattr(rig, "name"), Vector((0, 0, 1)).length, rig.data.bones[0].name)
'''
    assert analyze(code) == [], describe(analyze(code))
