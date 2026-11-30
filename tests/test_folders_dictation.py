"""Carpetas frente a archivos, nombres dictados y recorte de resultados antiguos.

Reproduce una conversación real que salió mal: una carpeta de descargas con muchos
archivos .patch y unas cuantas carpetas; el usuario dicta «patch barra baja local» y el
asistente acabó confundiendo archivos con carpetas y proponiendo crear una carpeta nueva
en vez de usar la que ya existía.
"""
import json
from pathlib import Path

import pytest

from nm_assistant import AgentWorker, compact_result, COMPACT_MARK, normalize_dictation
from nm_filetools import FileTools, name_score, norm_name, similar_dirs

FOLDERS = ["patch_local_ai", "fotos", "facturas", "musica", "proyectos", "videos",
           "libros", "juegos", "plantillas", "scripts", "temporal"]


@pytest.fixture
def descargas(sandbox):
    d = sandbox / "Descargas"
    for f in FOLDERS:
        (d / f).mkdir(parents=True)
    for i in range(6):
        (d / f"000{i}-cambio-{i}.patch").write_text("diff\n")
    for i in range(34):
        (d / f"archivo_{i:02}.txt").write_text("x\n")
    return d


# ------------------------------------------------------------------ list_dir
def test_list_dir_separa_carpetas_y_archivos(sandbox, descargas):
    r = FileTools([str(sandbox)]).call("list_dir", {"path": str(descargas)})
    assert r["total_folders"] == 11 and r["total_files"] == 40
    assert r["folders"] == sorted(f + "/" for f in FOLDERS)
    assert len(r["files"]) == 40 and not any(f.endswith("/") for f in r["files"])
    assert r["files_by_extension"] == {".txt": 34, ".patch": 6}
    # las carpetas van antes que los archivos en la respuesta
    keys = list(r)
    assert keys.index("folders") < keys.index("files")


def test_list_dir_solo_carpetas(sandbox, descargas):
    r = FileTools([str(sandbox)]).call("list_dir", {"path": str(descargas), "kind": "folders"})
    assert r["total_folders"] == 11 and len(r["folders"]) == 11
    assert "files" not in r and r["total_files"] == 40


def test_list_dir_solo_archivos_y_patron(sandbox, descargas):
    ft = FileTools([str(sandbox)])
    r = ft.call("list_dir", {"path": str(descargas), "pattern": "*.patch", "kind": "files"})
    assert r["total_files"] == 6 and len(r["files"]) == 6 and "folders" not in r
    assert "error" in ft.call("list_dir", {"path": str(descargas), "kind": "directorios"})


# ------------------------------------------------------------------ nombres parecidos
def test_norm_name_quita_simbolos_dichos():
    assert norm_name("patch barra baja local") == "patchlocal"
    assert norm_name("Patch_Local") == "patchlocal"
    assert norm_name("Canción Ñ") == "cancionn"


def test_name_score():
    assert name_score("patch_local_ai", "patch local") == 0.9
    assert name_score("fotos", "Fotos") == 1.0
    assert name_score("fotos", "facturas") < 0.6


def test_similar_dirs_solo_carpetas(descargas):
    near = similar_dirs(descargas, "patch barra baja local")
    assert [p.name for p in near] == ["patch_local_ai"]      # los .patch son archivos


def test_search_solo_carpetas(sandbox, descargas):
    ft = FileTools([str(sandbox)])
    r = ft.call("search", {"path": str(descargas), "pattern": "patch", "kind": "folders"})
    assert r["total_matches"] == 1 and r["matches"] == [str(descargas / "patch_local_ai") + "/"]
    r = ft.call("search", {"path": str(descargas), "pattern": "patch", "kind": "files"})
    assert r["total_matches"] == 6


def test_search_ignora_simbolos_dichos(sandbox, descargas):
    ft = FileTools([str(sandbox)])
    r = ft.call("search", {"path": str(descargas), "pattern": "patch barra baja local"})
    assert str(descargas / "patch_local_ai") + "/" in r["matches"]


def test_search_sin_resultados_sugiere_parecidos(sandbox, descargas):
    ft = FileTools([str(sandbox)])
    r = ft.call("search", {"path": str(descargas), "pattern": "plantilas", "kind": "folders"})
    assert r["total_matches"] == 0
    assert r["similar"][0] == str(descargas / "plantillas") + "/"


def test_mkdir_con_nombre_parecido_no_se_propone(sandbox, descargas):
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_mkdir", {"path": str(descargas / "patch_local")})
    assert r["planned"] is False and r["similar_existing"] == [str(descargas / "patch_local_ai")]
    assert not ft.plan
    r = ft.call("propose_mkdir", {"path": str(descargas / "patch_local"), "force": True})
    assert r["planned"] is True and len(ft.plan) == 1


def test_mkdir_nombre_distinto_se_propone(sandbox, descargas):
    ft = FileTools([str(sandbox)])
    assert ft.call("propose_mkdir", {"path": str(descargas / "recetas")})["planned"] is True


def test_mover_a_carpeta_inexistente_sugiere_la_parecida(sandbox, descargas):
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_move", {"path": str(descargas / "0000-cambio-0.patch"),
                                 "dest_folder": str(descargas / "patch_local")})
    assert "error" in r and str(descargas / "patch_local_ai") in r["error"]


# ------------------------------------------------------------------ dictado
@pytest.mark.parametrize("dicho, escrito", [
    ("Mételos todos en la carpeta patch barra baja local", "Mételos todos en la carpeta patch_local"),
    ("renombra a mi guión bajo nombre", "renombra a mi_nombre"),
    ("mueve los punto patch", "mueve los .patch"),
    ("cuántos punto ZIP hay", "cuántos .zip hay"),
    ("el punto de partida", "el punto de partida"),
    ("sin nada que cambiar", "sin nada que cambiar"),
])
def test_normalize_dictation(dicho, escrito):
    assert normalize_dictation(dicho) == escrito


# ------------------------------------------------------------------ recorte de contexto
def test_compact_result_conserva_estructura_y_nombres():
    data = {"folder": "/home/usuario/Descargas", "total_folders": 11,
            "folders": [f + "/" for f in FOLDERS],
            "total_files": 400, "files": [f"archivo_{i:03}.txt  (1 KB, 2026-01-01)" for i in range(400)]}
    out = compact_result(json.dumps(data), 1200)
    assert len(out) <= 1200 + len(COMPACT_MARK) + 1 and out.endswith(COMPACT_MARK)
    small = json.loads(out[: -len(COMPACT_MARK) - 1])
    assert small["total_files"] == 400 and small["total_folders"] == 11
    assert small["folders"][0] == "patch_local_ai/"
    assert small["files"][-1].startswith("… (+")


def test_compact_result_texto_plano():
    out = compact_result("x" * 5000, 300)
    assert out.startswith("x" * 300) and out.endswith(COMPACT_MARK)


def test_compact_no_recorta_dos_veces():
    w = AgentWorker.__new__(AgentWorker)
    big = json.dumps({"files": [f"f{i}" for i in range(2000)]})
    w.messages = [{"role": "user", "content": "a"}, {"role": "tool", "content": big},
                  {"role": "user", "content": "b"}]
    w.n_ctx, w.max_tokens, w.scale = 10**6, 100, 1.0
    w.tools = FileTools([str(Path("/tmp"))])
    w._compact()
    once = w.messages[1]["content"]
    assert once.endswith(COMPACT_MARK)
    w._compact()
    assert w.messages[1]["content"] == once
