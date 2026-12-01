"""Pruebas de extracción segura y SHA-256 (nm_common, sin Qt)."""
import hashlib
import io
import tarfile

import pytest

import nm_common
from nm_common import UnsafeArchive, safe_extract, sha256_file


def make_tar(path, entries):
    """entries: [(nombre, tipo, datos_o_destino)] con tipo 'file' | 'sym' | 'dir'."""
    with tarfile.open(path, "w:gz") as tf:
        for name, kind, data in entries:
            ti = tarfile.TarInfo(name)
            if kind == "file":
                raw = data.encode()
                ti.size = len(raw)
                ti.mode = 0o755
                tf.addfile(ti, io.BytesIO(raw))
            elif kind == "sym":
                ti.type, ti.linkname = tarfile.SYMTYPE, data
                tf.addfile(ti)
            else:
                ti.type = tarfile.DIRTYPE
                tf.addfile(ti)
    return path


@pytest.fixture(params=["data_filter", "manual"])
def mode(request, monkeypatch):
    """Probar tanto con tarfile.data_filter como con la validación manual."""
    if request.param == "manual":
        monkeypatch.delattr(tarfile, "data_filter", raising=False)
    return request.param


def test_paquete_normal(tmp_path, mode):
    arc = make_tar(tmp_path / "ok.tar.gz", [
        ("build/bin", "dir", None),
        ("build/bin/llama-server", "file", "#!/bin/sh\n"),
        ("build/bin/libllama.so.0", "file", "x"),
        ("build/bin/libllama.so", "sym", "libllama.so.0"),
    ])
    out = tmp_path / "out"
    safe_extract(arc, out)
    assert (out / "build/bin/llama-server").is_file()
    assert (out / "build/bin/libllama.so").is_symlink()


@pytest.mark.parametrize("entries", [
    [("../nm-fuera.txt", "file", "x")],
    [("enlace", "sym", "/etc"), ("enlace/passwd", "file", "x")],
    [("enlace", "sym", "../../.."), ("enlace/x", "file", "x")],
])
def test_paquetes_maliciosos(tmp_path, mode, entries):
    arc = make_tar(tmp_path / "mal.tar.gz", entries)
    out = tmp_path / "out"
    with pytest.raises((UnsafeArchive, tarfile.TarError)):
        safe_extract(arc, out)
    assert not (tmp_path / "nm-fuera.txt").exists()


def test_ruta_absoluta_no_sale_del_destino(tmp_path, mode):
    """data_filter quita la '/' inicial (queda dentro); la validación manual la rechaza."""
    arc = make_tar(tmp_path / "abs.tar.gz", [(str(tmp_path / "nm-abs.txt"), "file", "x")])
    out = tmp_path / "out"
    try:
        safe_extract(arc, out)
    except (UnsafeArchive, tarfile.TarError):
        pass
    assert not (tmp_path / "nm-abs.txt").exists()


def test_sha256(tmp_path):
    f = tmp_path / "f.bin"
    f.write_bytes(b"a" * 10_000_000)
    assert sha256_file(f, chunk=65536) == hashlib.sha256(b"a" * 10_000_000).hexdigest()
    assert sha256_file(f, chunk=65536, cancelled=lambda: True) is None


def test_modulo_sin_qt():
    assert "PySide6" not in nm_common.__dict__


def test_permisos_corregidos(tmp_path, mode):
    """Una carpeta sin permiso de entrada o un archivo setuid en el paquete no pasan tal
    cual (como root no se nota lo de la carpeta: hay que mirar el modo)."""
    arc = tmp_path / "modos.tar.gz"
    with tarfile.open(arc, "w:gz") as tf:
        d = tarfile.TarInfo("bin")
        d.type, d.mode = tarfile.DIRTYPE, 0o644
        tf.addfile(d)
        f = tarfile.TarInfo("bin/llama-server")
        f.size, f.mode = 2, 0o4777
        tf.addfile(f, io.BytesIO(b"#!"))
    out = tmp_path / "out"
    safe_extract(arc, out)
    assert (out / "bin").stat().st_mode & 0o700 == 0o700
    m = (out / "bin/llama-server").stat().st_mode
    assert m & 0o4000 == 0 and m & 0o022 == 0 and m & 0o100
