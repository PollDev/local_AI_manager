"""1.14: fecha real de fotos y vídeos (EXIF, mvhd) y duplicados por contenido."""
import os
import struct
from datetime import datetime, timezone
from pathlib import Path

import pytest

import nm_duplicates
import nm_metadata
from nm_filetools import FileTools, apply_plan, precheck_plan


# ----------------------------------------------------------- archivos de prueba
def tiff(original="2023:07:14 18:30:05", datetime_="2020:01:01 00:00:00", order="<"):
    """Bloque TIFF con IFD0 (DateTime + puntero al EXIF) y el IFD EXIF (DateTimeOriginal)."""
    bo = b"II" if order == "<" else b"MM"
    dt0 = datetime_.encode() + b"\0"
    dto = original.encode() + b"\0" if original else None
    ifd0_off = 8
    ifd0_len = 2 + 12 * 2 + 4
    dt0_off = ifd0_off + ifd0_len
    exif_off = dt0_off + len(dt0)
    n_exif = 1 if dto else 0
    exif_len = 2 + 12 * n_exif + 4
    dto_off = exif_off + exif_len
    out = bo + struct.pack(order + "HI", 42, ifd0_off)
    out += struct.pack(order + "H", 2)
    out += struct.pack(order + "HHII", 0x0132, 2, len(dt0), dt0_off)
    out += struct.pack(order + "HHII", 0x8769, 4, 1, exif_off)
    out += struct.pack(order + "I", 0) + dt0
    out += struct.pack(order + "H", n_exif)
    if dto:
        out += struct.pack(order + "HHII", 0x9003, 2, len(dto), dto_off)
    out += struct.pack(order + "I", 0) + (dto or b"")
    return out


def jpeg(path: Path, **kw):
    exif = b"Exif\0\0" + tiff(**kw)
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\0" + b"\x01\x01\0\0\x01\0\x01\0\0"
    app1 = b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xd8" + app0 + app1 + b"\xff\xda\0\x02" + os.urandom(64) + b"\xff\xd9")
    return path


def png(path: Path, **kw):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + b"\0\0\0\0"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", b"\0" * 13)
                     + chunk(b"eXIf", tiff(**kw)) + chunk(b"IEND", b""))
    return path


def webp(path: Path, **kw):
    ex = b"Exif\0\0" + tiff(**kw)
    body = b"WEBP" + b"VP8 " + struct.pack("<I", 4) + b"abcd" + b"EXIF" + \
        struct.pack("<I", len(ex)) + ex + (b"\0" if len(ex) & 1 else b"")
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    return path


def heic(path: Path, **kw):
    path.write_bytes(b"\0\0\0\x18ftypheic" + b"\0" * 12 + os.urandom(300)
                     + b"\0\0\0\x06Exif\0\0" + tiff(order=">", **kw) + os.urandom(100))
    return path


def mp4(path: Path, when: datetime | None, version=0, moov_last=False, big_mdat=False):
    secs = int((when - datetime(1904, 1, 1, tzinfo=timezone.utc)).total_seconds()) if when else 0
    if version == 1:
        mvhd_body = b"\x01\0\0\0" + struct.pack(">QQ", secs, secs) + b"\0" * 80
    else:
        mvhd_body = b"\0\0\0\0" + struct.pack(">II", secs, secs) + b"\0" * 80
    mvhd = struct.pack(">I", len(mvhd_body) + 8) + b"mvhd" + mvhd_body
    trak = struct.pack(">I", 16) + b"trak" + b"\0" * 8
    moov = struct.pack(">I", 8 + len(trak) + len(mvhd)) + b"moov" + trak + mvhd
    ftyp = struct.pack(">I", 16) + b"ftypisom" + b"\0" * 4
    payload = os.urandom(200)
    if big_mdat:                                    # tamaño de 64 bits
        mdat = struct.pack(">I", 1) + b"mdat" + struct.pack(">Q", 16 + len(payload)) + payload
    else:
        mdat = struct.pack(">I", 8 + len(payload)) + b"mdat" + payload
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(ftyp + (mdat + moov if moov_last else moov + mdat))
    return path


# ------------------------------------------------------------------ fechas
def test_exif_jpeg_tiff_png_webp_heic(tmp_path):
    want = datetime(2023, 7, 14, 18, 30, 5)
    assert nm_metadata.media_date(jpeg(tmp_path / "a.jpg")) == (want, "EXIF")
    assert nm_metadata.media_date(jpeg(tmp_path / "b.JPEG", order=">")) == (want, "EXIF")
    (tmp_path / "c.tif").write_bytes(tiff())
    assert nm_metadata.media_date(tmp_path / "c.tif")[0] == want
    (tmp_path / "d.dng").write_bytes(tiff(order=">"))
    assert nm_metadata.media_date(tmp_path / "d.dng")[0] == want
    assert nm_metadata.media_date(png(tmp_path / "e.png"))[0] == want
    assert nm_metadata.media_date(webp(tmp_path / "f.webp"))[0] == want
    assert nm_metadata.media_date(heic(tmp_path / "g.heic"))[0] == want


def test_exif_sin_original_usa_datetime_y_fechas_vacias(tmp_path):
    p = jpeg(tmp_path / "a.jpg", original=None, datetime_="2019:12:31 23:59:59")
    assert nm_metadata.media_date(p)[0] == datetime(2019, 12, 31, 23, 59, 59)
    p = jpeg(tmp_path / "b.jpg", original="0000:00:00 00:00:00", datetime_="    ")
    assert nm_metadata.media_date(p) == (None, "")
    p = jpeg(tmp_path / "c.jpg", original="1903:01:01 00:00:00", datetime_="")
    assert nm_metadata.media_date(p) == (None, "")


def test_archivos_rotos_o_sin_metadatos(tmp_path):
    for name, data in (("a.jpg", b"\xff\xd8\xff"), ("b.jpg", b"no es jpeg"), ("c.png", b""),
                       ("d.mp4", b"\0\0\0\x08moov"), ("e.heic", os.urandom(500)),
                       ("f.tif", b"II*\0\xff\xff\xff\x7f"), ("g.webp", b"RIFF\0\0\0\0WEBP"),
                       ("h.txt", b"2023:07:14 18:30:05")):
        (tmp_path / name).write_bytes(data)
        assert nm_metadata.media_date(tmp_path / name) == (None, ""), name


def test_fecha_de_videos(tmp_path):
    when = datetime(2022, 3, 9, 10, 0, 0, tzinfo=timezone.utc)
    local = when.astimezone().replace(tzinfo=None)
    assert nm_metadata.media_date(mp4(tmp_path / "a.mp4", when)) == (local, "vídeo")
    assert nm_metadata.media_date(mp4(tmp_path / "b.MOV", when, version=1))[0] == local
    assert nm_metadata.media_date(mp4(tmp_path / "c.mp4", when, moov_last=True))[0] == local
    assert nm_metadata.media_date(mp4(tmp_path / "d.mp4", when, big_mdat=True,
                                      moov_last=True))[0] == local
    assert nm_metadata.media_date(mp4(tmp_path / "e.mp4", None)) == (None, "")


def test_fecha_de_modificacion_solo_si_se_pide(tmp_path):
    p = tmp_path / "descarga.jpg"
    p.write_bytes(b"\xff\xd8\xff\xd9")
    os.utime(p, (1_600_000_000, 1_600_000_000))
    assert nm_metadata.file_date(p) == (None, "")
    assert nm_metadata.file_date(p, use_mtime=True) == \
        (datetime.fromtimestamp(1_600_000_000), "modificación")


def test_file_dates(sandbox):
    jpeg(sandbox / "fotos/a.jpg")
    jpeg(sandbox / "fotos/b.jpg", original="2024:01:02 08:00:00")
    mp4(sandbox / "fotos/v.mp4", datetime(2024, 5, 1, 12, tzinfo=timezone.utc))
    (sandbox / "fotos/sin.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (sandbox / "fotos/.oculta.jpg").write_bytes(b"")
    jpeg(sandbox / "fotos/sub/c.jpg", original="2021:06:06 06:06:06")
    ft = FileTools([str(sandbox)])
    r = ft.call("file_dates", {"folder": str(sandbox / "fotos")})
    assert r["total_files"] == 4 and r["with_date"] == 3 and r["without_date"] == 1
    assert r["by_source"] == {"EXIF": 2, "vídeo": 1}
    assert r["by_year"] == {2023: 1, 2024: 2}
    assert r["without_date_examples"] == ["sin.png"] and "use_mtime" in r["note"]
    assert r["range"].startswith("2023-07-14")
    r = ft.call("file_dates", {"folder": str(sandbox / "fotos"), "recursive": True,
                               "use_mtime": True})
    assert r["total_files"] == 5 and r["without_date"] == 0
    assert r["by_source"]["modificación"] == 1 and 2021 in r["by_year"]


def test_renombrar_por_fecha(sandbox):
    d = sandbox / "fotos"
    jpeg(d / "IMG_0001.jpg")
    jpeg(d / "IMG_0002.jpg")                                  # misma fecha: _2
    jpeg(d / "2023-07-14_18-30-05_3.jpg", original="2023:07:14 18:30:05")
    jpeg(d / "otra.JPG", original="2024:02:29 09:15:00")
    (d / "sin_fecha.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_rename_by_date", {"folder": str(d)})
    names = {Path(e["src"]).name: Path(e["dst"]).name for e in ft.plan}
    assert names["otra.JPG"] == "2024-02-29_09-15-00.JPG"
    assert sorted(names[n] for n in ("IMG_0001.jpg", "IMG_0002.jpg")) == \
        ["2023-07-14_18-30-05.jpg", "2023-07-14_18-30-05_2.jpg"]
    assert "2023-07-14_18-30-05_3.jpg" not in names          # ya tenía su nombre
    assert r["planned"] == 3 and r["already_named"] == 1 and r["without_date"] == 1
    done, errors = apply_plan(ft.plan, [sandbox])
    assert not errors and (d / "2024-02-29_09-15-00.JPG").exists()
    # otra vez: nada que hacer
    ft2 = FileTools([str(sandbox)])
    r = ft2.call("propose_rename_by_date", {"folder": str(d)})
    assert r["planned"] == 0 and r["already_named"] == 4


def test_renombrar_por_fecha_con_nombre_y_formato(sandbox):
    jpeg(sandbox / "boda.jpg")
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_rename_by_date", {"folder": str(sandbox), "format": "%Y%m%d",
                                           "keep_name": True})
    assert r["examples"] == ["boda.jpg -> 20230714_boda.jpg"]
    for bad in ("%Y/%m", "%Y %x", "", "%s"):
        assert "error" in ft.call("propose_rename_by_date", {"folder": str(sandbox),
                                                             "format": bad}), bad


def test_ordenar_por_fecha(sandbox):
    d = sandbox / "fotos"
    jpeg(d / "a.jpg")
    jpeg(d / "b.jpg", original="2024:05:03 10:00:00")
    mp4(d / "c.mp4", datetime(2024, 5, 20, 12, tzinfo=timezone.utc))
    (d / "sin.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_sort_by_date", {"folder": str(d), "by": "year/month"})
    assert r["planned_moves"] == {"2023/07": 1, "2024/05": 2}
    assert r["without_date"] == 1 and r["without_date_examples"] == ["sin.jpg"]
    mk = [Path(e["dst"]).relative_to(d).as_posix() for e in ft.plan if e["op"] == "mkdir"]
    assert mk == ["2023", "2023/07", "2024", "2024/05"]
    done, errors = apply_plan(ft.plan, [sandbox])
    assert not errors
    assert (d / "2024/05/b.jpg").exists() and (d / "2024/05/c.mp4").exists()
    assert (d / "2023/07/a.jpg").exists() and (d / "sin.jpg").exists()
    # ya ordenadas: recursivo no mueve nada
    r = FileTools([str(sandbox)]).call("propose_sort_by_date",
                                       {"folder": str(d), "by": "year/month", "recursive": True})
    assert r["planned_moves"] == {} and r["already_in_place"] == 3
    assert "error" in ft.call("propose_sort_by_date", {"folder": str(d), "by": "week"})


def test_ordenar_por_anio_con_carpeta_existente(sandbox):
    jpeg(sandbox / "a.jpg")
    (sandbox / "2023").mkdir()
    (sandbox / "2024").write_text("soy un archivo")
    jpeg(sandbox / "b.jpg", original="2024:01:01 00:00:00")
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_sort_by_date", {"folder": str(sandbox)})
    assert r["planned_moves"] == {"2023": 1}
    assert "2024: ya existe y no es una carpeta" in r["errors"]
    assert not any(e["op"] == "mkdir" for e in ft.plan)


# --------------------------------------------------------------- duplicados
def make(p: Path, data: bytes, mtime=None):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    if mtime:
        os.utime(p, (mtime, mtime))
    return p


def test_encuentra_duplicados_por_contenido(sandbox):
    big = os.urandom(300_000)
    other = bytearray(big)
    other[150_000] ^= 0xFF                                    # mismo principio y final
    make(sandbox / "a/foto.jpg", b"igual")
    make(sandbox / "b/otra_cosa.jpg", b"igual")
    make(sandbox / "a/foto (1).jpg", b"igual")
    make(sandbox / "x.bin", big)
    make(sandbox / "y.bin", big)
    make(sandbox / "z.bin", bytes(other))                     # no es duplicado
    make(sandbox / "mismo_tamano.txt", b"IGUAL")
    make(sandbox / "vacio1", b"")
    make(sandbox / "vacio2", b"")
    os.link(sandbox / "x.bin", sandbox / "enlace_duro.bin")   # mismo archivo, no copia
    (sandbox / "simbolico.jpg").symlink_to("a/foto.jpg")
    make(sandbox / ".oculto/foto.jpg", b"igual")
    ft = FileTools([str(sandbox)])
    r = ft.call("find_duplicates", {"folder": str(sandbox)})
    assert r["groups"] == 2 and r["duplicate_files"] == 3
    first = r["duplicates"][0]                                # el que más espacio repite
    assert first["copies"] == 2 and "y.bin" in first["files"] and "z.bin" not in first["files"]
    g = r["duplicates"][1]
    assert g["copies"] == 3 and g["keep_auto"] == "a/foto.jpg"
    assert r["space_wasted"] and r["files_scanned"] == 10
    r = ft.call("find_duplicates", {"folder": str(sandbox), "min_size": 1000})
    assert r["groups"] == 1
    r = ft.call("find_duplicates", {"folder": str(sandbox / "a"), "recursive": False})
    assert r["groups"] == 1 and r["duplicate_files"] == 1


def test_elegir_la_copia_que_se_queda(tmp_path):
    a = make(tmp_path / "f/IMG_1.jpg", b"x", mtime=2_000)
    b = make(tmp_path / "f/IMG_1 (1).jpg", b"x", mtime=1_000)
    c = make(tmp_path / "f/IMG_1 - copia.jpg", b"x", mtime=500)
    d = make(tmp_path / "copias/IMG_1_copy 2.jpg", b"x", mtime=3_000)
    g = [a, b, c, d]
    assert all(nm_duplicates.is_copy_name(p) for p in (b, c, d))
    assert not nm_duplicates.is_copy_name(a)
    assert nm_duplicates.pick_keep(g) == a
    assert nm_duplicates.pick_keep(g, "oldest") == c
    assert nm_duplicates.pick_keep(g, "newest") == d
    assert nm_duplicates.pick_keep(g, "first") == d             # «copias/» va antes que «f/»
    assert nm_duplicates.pick_keep(g, "auto", tmp_path / "copias") == d
    with pytest.raises(ValueError):
        nm_duplicates.pick_keep(g, "grande")


def test_proponer_y_aplicar_papelera_de_duplicados(sandbox):
    keep = make(sandbox / "Fotos/playa.jpg", b"playa" * 100)
    c1 = make(sandbox / "Descargas/playa (1).jpg", b"playa" * 100)
    c2 = make(sandbox / "Descargas/playa - copia.jpg", b"playa" * 100)
    make(sandbox / "Descargas/unica.jpg", b"solo una")
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_trash_duplicates", {"folder": str(sandbox)})
    assert r["planned_trash"] == 2 and r["space_freed"]
    assert {e["src"] for e in ft.plan} == {str(c1), str(c2)}
    assert all(e["op"] == "trash" and e["dup_of"] == str(keep) for e in ft.plan)
    assert "se queda Fotos/playa.jpg" in r["examples"][0]
    assert precheck_plan(ft.plan, [sandbox]) == {}
    done, errors = apply_plan(ft.plan, [sandbox])
    assert not errors and keep.exists() and not c1.exists() and not c2.exists()
    # otra vez: ya no quedan duplicados
    assert FileTools([str(sandbox)]).call("propose_trash_duplicates",
                                          {"folder": str(sandbox)})["planned_trash"] == 0


def test_quedarse_con_los_de_una_carpeta(sandbox):
    a = make(sandbox / "Fotos/a.jpg", b"1234")
    b = make(sandbox / "Copia de seguridad/a.jpg", b"1234")
    ft = FileTools([str(sandbox)])
    ft.call("propose_trash_duplicates", {"folder": str(sandbox),
                                         "keep_folder": str(sandbox / "Copia de seguridad")})
    assert [e["src"] for e in ft.plan] == [str(a)] and ft.plan[0]["dup_of"] == str(b)
    assert "error" in ft.call("propose_trash_duplicates", {"folder": str(sandbox),
                                                           "keep": "mayor"})


def test_no_aplica_si_algo_ha_cambiado(sandbox):
    keep = make(sandbox / "a.jpg", b"datos")
    dup = make(sandbox / "b.jpg", b"datos")
    ft = FileTools([str(sandbox)])
    ft.call("propose_trash_duplicates", {"folder": str(sandbox)})
    (eid,) = [e["id"] for e in ft.plan]
    # 1) la copia que se queda cambia
    keep.write_bytes(b"otros")
    assert "ha cambiado" in precheck_plan(ft.plan, [sandbox])[eid]
    keep.write_bytes(b"datos")
    os.utime(keep, ns=tuple(ft.plan[0]["dup_sig"][str(keep)][1:] * 2))
    assert precheck_plan(ft.plan, [sandbox]) == {}
    # 2) la copia que se queda también va a la papelera
    ft.call("propose_trash", {"path": str(keep)})
    assert "también va a la papelera" in precheck_plan(ft.plan, [sandbox])[eid]
    done, errors = apply_plan(ft.plan, [sandbox])
    assert dup.exists() and len(errors) == 1                   # el duplicado se salva
    # 3) la copia que se queda ya no existe
    ft2 = FileTools([str(sandbox)])
    make(sandbox / "c.jpg", b"datos")
    ft2.call("propose_trash_duplicates", {"folder": str(sandbox)})
    keep_path = Path(ft2.plan[0]["dup_of"])
    keep_path.unlink()
    assert "ya no existe la copia" in precheck_plan(ft2.plan, [sandbox])[ft2.plan[0]["id"]]


def test_respeta_lo_que_ya_esta_en_el_plan(sandbox):
    a = make(sandbox / "a.jpg", b"z")
    make(sandbox / "b.jpg", b"z")
    ft = FileTools([str(sandbox)])
    ft.call("propose_rename", {"path": str(a), "new_name": "a2.jpg"})
    r = ft.call("propose_trash_duplicates", {"folder": str(sandbox)})
    assert r["planned_trash"] == 0 and "ya tienen cambios" in r["note"]


def test_detener_y_avance(sandbox):
    make(sandbox / "a.bin", b"q" * 300_000)
    make(sandbox / "b.bin", b"q" * 300_000)
    ft = FileTools([str(sandbox)])
    ft.cancelled = lambda: True
    assert "detenida" in ft.call("find_duplicates", {"folder": str(sandbox)})["error"]
    msgs = []
    groups, stats = nm_duplicates.find([sandbox / "a.bin", sandbox / "b.bin"],
                                       progress=msgs.append)
    assert len(groups) == 1 and stats["hashed_bytes"] == 600_000


# ------------------------------------------------------------- en el asistente
def test_herramientas_solo_en_la_pestana_de_archivos(qapp):
    import nm_assistant
    from nm_filetools import TOOLS_SCHEMA
    names = {t["function"]["name"] for t in TOOLS_SCHEMA}
    new = {"file_dates", "propose_rename_by_date", "propose_sort_by_date",
           "find_duplicates", "propose_trash_duplicates"}
    assert new <= names
    assert not new & nm_assistant.BLENDER_TAB_TOOLS
    p = nm_assistant.system_prompt(["/tmp"])
    assert "propose_sort_by_date" in p and "propose_trash_duplicates" in p
    s = nm_assistant.summarize
    assert s("find_duplicates", {"folder": "/x"}, {"duplicate_files": 3, "groups": 2,
                                                   "space_wasted": "1 MB"}) == \
        "buscar duplicados en /x → 3 copias en 2 grupos (1 MB)"
    assert "2024: 2" in s("file_dates", {"folder": "/x"},
                          {"with_date": 2, "without_date": 1, "by_year": {2024: 2}})
    assert "2 a 2024" in s("propose_sort_by_date", {"folder": "/x"},
                           {"planned_moves": {"2024": 2}, "without_date": 0})
