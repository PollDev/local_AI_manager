"""Documentación de Blender incluida (buscador de Blender Lab) y la herramienta blender_docs."""
import pytest

pytest.importorskip("docutils")

import blender_docs  # noqa: E402
from nm_filetools import FileTools  # noqa: E402


def test_buscar_en_el_manual():
    r = blender_docs.search("inverse kinematics pole", scope="manual")
    assert r["hits"]
    assert any(k in r["hits"][0]["path"] for k in ("inverse_kinematics", "ik_solver"))
    assert all(len(h["text"]) <= blender_docs.MAX_HIT_CHARS + 60 for h in r["hits"])
    r2 = blender_docs.search("inverse kinematics pole", scope="manual", index=0)
    assert len(r2["hits"]) == 1 and len(r2["hits"][0]["text"]) >= len(r["hits"][0]["text"])
    assert blender_docs.search("the how to", scope="manual")["hits"] == []      # solo palabras vacías


def test_buscar_en_la_api():
    r = blender_docs.search("bmesh verts", scope="api")
    assert any(h["path"].startswith("api/bmesh") for h in r["hits"])
    with pytest.raises(blender_docs.DocsError):
        blender_docs.search("x", scope="otro")
    with pytest.raises(blender_docs.DocsError):
        blender_docs.search("   ")


def test_consultar_identificadores():
    r = blender_docs.lookup("bpy.types.PoseBone.rotation_mode")        # atributo dentro de la clase
    assert r["kind"] == "definition" and "rotation_mode" in r["content"]
    assert r["identifier"] == "bpy.types.PoseBone.rotation_mode"
    r = blender_docs.lookup("mathutils.Matrix.to_euler")
    assert r["found"] and "Euler" in r["content"]
    r = blender_docs.lookup("bpy.types.PoseBone")
    assert r["kind"] == "exact" and len(r["content"]) <= blender_docs.MAX_CONTENT_CHARS + 80
    r = blender_docs.lookup("bpy.types.*")
    assert r["kind"] == "namespace" and len(r["submodules"]) == blender_docs.MAX_LIST
    assert r["submodules_total"] > 1000
    assert not blender_docs.lookup("bpy.types.PoseBone.inventada")["found"]
    assert not blender_docs.lookup("nada_de_nada")["found"]


def test_sin_docutils(monkeypatch):
    import builtins
    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "docutils":
            raise ImportError
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", fake)
    with pytest.raises(blender_docs.DocsError, match="docutils"):
        blender_docs.search("bake", "manual")


def test_herramienta(sandbox):
    ft = FileTools([str(sandbox)])
    assert "desactivadas" in ft.call("blender_docs", {"query": "bake"})["error"]
    ft.blender = object()              # no necesita Blender abierto, solo tenerlo activado
    r = ft.call("blender_docs", {"query": "bendy bones ease", "scope": "manual"})
    assert r["hits"] and "bendy_bones" in r["hits"][0]["path"]
    assert ft.call("blender_docs", {"identifier": "bmesh.ops"})["found"]
    assert "error" in ft.call("blender_docs", {})
    assert "error" in ft.call("blender_docs", {"query": "x", "index": "1"})
