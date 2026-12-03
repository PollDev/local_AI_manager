"""Pruebas de nm_filetools: rutas, enlaces, errores de argumentos, aplicar y deshacer."""
import os
from pathlib import Path

from nm_filetools import FileTools, apply_plan, precheck_plan, undo_last


def make(p: Path, text="hola\n"):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


# ------------------------------------------------------------------ rutas
def test_fuera_de_raiz_bloqueado(sandbox, tmp_path):
    make(tmp_path / "fuera.txt")
    ft = FileTools([str(sandbox)])
    assert "error" in ft.call("read_file", {"path": str(tmp_path / "fuera.txt")})
    assert "error" in ft.call("read_file", {"path": str(sandbox / ".." / "fuera.txt")})


def test_symlink_que_sale_de_la_raiz_no_se_lee(sandbox, tmp_path):
    make(tmp_path / "secreto.txt")
    (sandbox / "enlace.txt").symlink_to(tmp_path / "secreto.txt")
    ft = FileTools([str(sandbox)])
    assert "error" in ft.call("read_file", {"path": str(sandbox / "enlace.txt")})


def test_renombrar_symlink_renombra_el_enlace(sandbox):
    real = make(sandbox / "real" / "datos.txt")
    (sandbox / "enlace.txt").symlink_to("real/datos.txt")
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_rename", {"path": str(sandbox / "enlace.txt"), "new_name": "x.txt"})
    assert r["from"] == str(sandbox / "enlace.txt")
    assert r["to"] == str(sandbox / "x.txt")
    done, errors = apply_plan(ft.plan, [sandbox])
    assert not errors
    assert real.exists() and (sandbox / "x.txt").is_symlink()
    assert not os.path.lexists(sandbox / "enlace.txt")


def test_papelera_de_symlink_no_toca_el_destino(sandbox):
    real = make(sandbox / "real" / "datos.txt")
    (sandbox / "enlace.txt").symlink_to("real/datos.txt")
    ft = FileTools([str(sandbox)])
    assert ft.call("propose_trash", {"path": str(sandbox / "enlace.txt")})["planned"]
    done, errors = apply_plan(ft.plan, [sandbox])
    assert not errors and real.exists()
    assert not os.path.lexists(sandbox / "enlace.txt")
    n, errors = undo_last()
    assert n == 1 and not errors and (sandbox / "enlace.txt").is_symlink()


def test_symlink_roto_se_puede_mandar_a_la_papelera(sandbox):
    (sandbox / "roto.txt").symlink_to("no-existe.txt")
    ft = FileTools([str(sandbox)])
    assert ft.call("propose_trash", {"path": str(sandbox / "roto.txt")})["planned"]
    done, errors = apply_plan(ft.plan, [sandbox])
    assert not errors and not os.path.lexists(sandbox / "roto.txt")


def test_patron_mueve_enlaces_sin_seguirlos(sandbox):
    real = make(sandbox / "real" / "a.txt")
    (sandbox / "b.txt").symlink_to("real/a.txt")
    (sandbox / "dest").mkdir()
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_move_pattern", {"folder": str(sandbox), "pattern": "*.txt",
                                         "dest_folder": str(sandbox / "dest")})
    assert r["planned"] == 1
    apply_plan(ft.plan, [sandbox])
    assert (sandbox / "dest" / "b.txt").is_symlink() and real.exists()


# ------------------------------------------------- errores de argumentos
def test_replace_con_grupo_inexistente_no_revienta(sandbox):
    make(sandbox / "doc.txt")
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_rename_pattern", {"folder": str(sandbox), "pattern": "*",
                                           "find": "(d)", "replace": r"\2"})
    assert "error" in r


def test_enteros_no_validos(sandbox):
    make(sandbox / "doc.txt")
    ft = FileTools([str(sandbox)])
    r = ft.call("read_file", {"path": str(sandbox / "doc.txt"), "start_line": "abc"})
    assert "start_line" in r["error"]
    r = ft.call("propose_replace_lines", {"path": str(sandbox / "doc.txt"), "start_line": 1,
                                          "end_line": None, "new_text": "x"})
    assert "error" in r


def test_argumentos_que_no_son_objeto(sandbox):
    ft = FileTools([str(sandbox)])
    assert "error" in ft.call("list_dir", ["no", "es", "dict"])
    assert "error" in ft.call("list_dir", {"path": 123})
    assert "error" in ft.call("list_dir", {"path": str(sandbox), "inventado": 1})
    assert "error" in ft.call("propose_edit", {"path": str(sandbox), "old_text": None,
                                               "new_text": "x"})


# ---------------------------------------------------------- aplicar plan
def test_carpeta_desmarcada_tras_proponer(sandbox, tmp_path):
    docs = tmp_path / "Documentos"
    f = make(docs / "nota.txt")
    ft = FileTools([str(sandbox), str(docs)])
    ft.call("propose_trash", {"path": str(f)})
    assert precheck_plan(ft.plan, [sandbox])          # Documentos ya no está activa
    done, errors = apply_plan(ft.plan, [sandbox])
    assert not done and errors and f.exists()


def test_mover_dentro_de_algo_que_va_a_la_papelera(sandbox):
    f = make(sandbox / "a.txt")
    (sandbox / "vieja").mkdir()
    ft = FileTools([str(sandbox)])
    ft.call("propose_move", {"path": str(f), "dest_folder": str(sandbox / "vieja")})
    ft.call("propose_trash", {"path": str(sandbox / "vieja")})
    done, errors = apply_plan(ft.plan, [sandbox])
    assert f.exists(), "el archivo no debe acabar en la papelera con la carpeta"
    assert len(errors) == 1 and "papelera" in errors[0]


def test_plan_a_medias_se_puede_deshacer(sandbox):
    a, b = make(sandbox / "a.txt"), make(sandbox / "b.txt")
    (sandbox / "dest").mkdir()
    ft = FileTools([str(sandbox)])
    ft.call("propose_move", {"path": str(a), "dest_folder": str(sandbox / "dest")})
    ft.call("propose_move", {"path": str(b), "dest_folder": str(sandbox / "dest")})
    b.unlink()                                        # cambia el disco entre proponer y aplicar
    done, errors = apply_plan(ft.plan, [sandbox])
    assert len(done) == 1 and len(errors) == 1
    n, errors = undo_last()
    assert n == 1 and a.exists()


def test_edicion_bloqueada_si_el_archivo_cambio(sandbox):
    f = make(sandbox / "s.py", "x = 1\n")
    ft = FileTools([str(sandbox)])
    ft.call("propose_edit", {"path": str(f), "old_text": "x = 1", "new_text": "x = 2"})
    f.write_text("x = 1\ny = 3\n")
    done, errors = apply_plan(ft.plan, [sandbox])
    assert errors and f.read_text() == "x = 1\ny = 3\n"


def test_edicion_y_deshacer_conservan_permisos(sandbox):
    f = make(sandbox / "run.sh", "echo a\n")
    f.chmod(0o755)
    ft = FileTools([str(sandbox)])
    ft.call("propose_edit", {"path": str(f), "old_text": "echo a", "new_text": "echo b"})
    apply_plan(ft.plan, [sandbox])
    assert f.read_text() == "echo b\n" and os.access(f, os.X_OK)
    undo_last()
    assert f.read_text() == "echo a\n"


def test_edicion_no_sigue_un_temporal_trampa(sandbox, tmp_path):
    """Un enlace con el nombre del antiguo temporal fijo (.x.nm-tmp) no desvía la
    escritura ni el deshacer fuera de la carpeta permitida."""
    fuera = make(tmp_path / "fuera" / "victima.txt", "intacto\n")
    fuera.chmod(0o600)
    f = make(sandbox / "notas.txt", "uno\n")
    trampa = sandbox / ".notas.txt.nm-tmp"
    trampa.symlink_to(fuera)
    ft = FileTools([str(sandbox)])
    ft.call("propose_edit", {"path": str(f), "old_text": "uno", "new_text": "dos"})
    done, errors = apply_plan(ft.plan, [sandbox])
    assert not errors and f.read_text() == "dos\n"
    assert fuera.read_text() == "intacto\n"
    assert (fuera.stat().st_mode & 0o777) == 0o600
    assert not f.is_symlink() and trampa.is_symlink()
    undo_last()
    assert f.read_text() == "uno\n" and fuera.read_text() == "intacto\n"
    # sin temporales olvidados
    assert sorted(p.name for p in sandbox.iterdir()) == [".notas.txt.nm-tmp", "notas.txt"]


def test_atomic_write_no_deja_temporal_si_falla(tmp_path, monkeypatch):
    import nm_filetools
    f = make(tmp_path / "a.txt", "a\n")

    def falla(*_a):
        raise OSError("disco lleno")
    monkeypatch.setattr(nm_filetools.os, "replace", falla)
    try:
        nm_filetools.atomic_write(f, b"b\n")
    except OSError:
        pass
    assert [p.name for p in tmp_path.iterdir()] == ["a.txt"] and f.read_text() == "a\n"


def test_aviso_de_cambio_de_codificacion(sandbox):
    f = sandbox / "viejo.txt"
    f.write_bytes("año\n".encode("latin-1"))
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_edit", {"path": str(f), "old_text": "año", "new_text": "año — €"})
    assert "UTF-8" in r.get("note", "")
    assert ft.plan[0].get("encoding_change")
    apply_plan(ft.plan, [sandbox])
    assert f.read_text(encoding="utf-8") == "año — €\n"


def test_no_se_modifica_una_raiz(sandbox):
    ft = FileTools([str(sandbox)])
    assert "error" in ft.call("propose_trash", {"path": str(sandbox)})
    assert "error" in ft.call("propose_rename", {"path": str(sandbox), "new_name": "x"})
