"""1.15: leer PDF (proceso aparte) y metadatos de música y documentos."""
import struct
import zipfile
from pathlib import Path

import pytest

import nm_pdf
import nm_tags
from nm_filetools import FileTools, apply_plan

pypdf = pytest.importorskip("pypdf")


# ------------------------------------------------------------------ PDF de prueba
def make_pdf(path: Path, pages: list[str], title="Informe anual", author="Poll",
             created="D:20240503142210+02'00'"):
    """PDF mínimo con Helvetica, una línea de texto por página y su diccionario Info."""
    objs = []

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    pages_id = len(objs) + 1 + 2 * len(pages)
    kids = []
    for text in pages:
        lines = text.split("\n")
        ops = b"BT /F1 12 Tf 72 720 Td 14 TL " + b" ".join(
            b"(" + ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            .encode("latin-1") + b") Tj T*" for ln in lines) + b" ET"
        content = add(b"<< /Length %d >>\nstream\n" % len(ops) + ops + b"\nendstream")
        kids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 612 792] "
                        b"/Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>"
                        % (pages_id, font, content)))
    assert add(b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kids)
               + b"] /Count %d >>" % len(kids)) == pages_id
    catalog = add(b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id)
    info = add(b"<< /Title (" + title.encode("latin-1") + b") /Author ("
               + author.encode("latin-1") + b") /CreationDate (" + created.encode() + b") >>")
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += (b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objs) + 1, catalog, info, xref))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out)
    return path


def test_lee_el_texto_de_un_pdf(sandbox):
    p = make_pdf(sandbox / "Informe.PDF", ["Ventas del primer trimestre\nSuben un 12 %",
                                           "Segunda pagina: gastos", "Conclusiones"])
    ft = FileTools([str(sandbox)])
    r = ft.call("read_file", {"path": str(p)})
    assert r["total_pages"] == 3 and (r["start_page"], r["end_page"]) == (1, 3)
    assert "--- Página 1 ---" in r["content"] and "Ventas del primer trimestre" in r["content"]
    assert "Suben un 12 %" in r["content"] and "Conclusiones" in r["content"]
    assert r["metadata"] == {"title": "Informe anual", "author": "Poll",
                             "created": "2024-05-03 14:22"}
    assert "datos" in r["data_note"] and "note" not in r
    r = ft.call("read_file", {"path": str(p), "start_page": 2, "end_page": 2})
    assert (r["start_page"], r["end_page"]) == (2, 2) and "gastos" in r["content"]
    assert "Conclusiones" not in r["content"] and "start_page=3" in r["note"]
    assert "solo tiene 3 páginas" in ft.call("read_file", {"path": str(p),
                                                           "start_page": 9})["error"]
    assert "error" in ft.call("read_file", {"path": str(p), "start_page": 3, "end_page": 2})


def test_pdf_largo_por_partes(sandbox, monkeypatch):
    import nm_filetools
    monkeypatch.setattr(nm_filetools, "MAX_READ_CHARS", 300)
    p = make_pdf(sandbox / "libro.pdf", [f"Capitulo {i} " + "texto " * 30 for i in range(1, 11)])
    ft = FileTools([str(sandbox)])
    r = ft.call("read_file", {"path": str(p)})
    assert r["total_pages"] == 10 and r["end_page"] < 10
    assert len(r["content"]) <= 300 and "start_page=" in r["note"]


def test_pdf_escaneado_cifrado_y_roto(sandbox):
    blank = sandbox / "escaneado.pdf"
    w = pypdf.PdfWriter()
    w.add_blank_page(612, 792)
    with open(blank, "wb") as f:
        w.write(f)
    ft = FileTools([str(sandbox)])
    r = ft.call("read_file", {"path": str(blank)})
    assert r["total_pages"] == 1 and "escaneado" in r["note"]

    src = make_pdf(sandbox / "x.pdf", ["secreto"])
    w = pypdf.PdfWriter(clone_from=str(src))
    w.encrypt("clave")
    with open(sandbox / "cifrado.pdf", "wb") as f:
        w.write(f)
    assert "contraseña" in ft.call("read_file", {"path": str(sandbox / "cifrado.pdf")})["error"]

    (sandbox / "roto.pdf").write_bytes(b"%PDF-1.4\nesto no es un pdf")
    assert "PDF dañado" in ft.call("read_file", {"path": str(sandbox / "roto.pdf")})["error"]


def test_pdf_en_proceso_aparte_con_limite(sandbox, monkeypatch):
    p = make_pdf(sandbox / "a.pdf", ["hola"])
    with pytest.raises(nm_pdf.PdfError, match="ha tardado"):
        nm_pdf.run(["text", str(p), "1", "0", "100"], timeout=0.001)
    monkeypatch.setattr(nm_pdf, "available", lambda: False)
    assert "pypdf" in FileTools([str(sandbox)]).call("read_file", {"path": str(p)})["error"]


def test_texto_normal_sigue_igual(sandbox):
    (sandbox / "notas.txt").write_text("uno\ndos\n")
    r = FileTools([str(sandbox)]).call("read_file", {"path": str(sandbox / "notas.txt")})
    assert r["total_lines"] == 2 and "total_pages" not in r


# ------------------------------------------------------------------ música
def _syncsafe(n):
    return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])


def id3(frames: dict, ver=3, v1=None) -> bytes:
    body = b""
    for fid, text in frames.items():
        if ver == 2:
            data = b"\x00" + text.encode("latin-1")
            body += fid.encode() + len(data).to_bytes(3, "big") + data
            continue
        data = b"\x01" + text.encode("utf-16") if ver == 3 else b"\x03" + text.encode()
        size = _syncsafe(len(data)) if ver == 4 else struct.pack(">I", len(data))
        body += fid.encode() + size + b"\0\0" + data
    out = b"ID3" + bytes([ver, 0, 0]) + _syncsafe(len(body) + 20) + body + b"\0" * 20
    out += b"\xff\xfb\x90\x00" + b"\0" * 400                  # «audio»
    if v1:
        t = b"TAG" + b"".join(v1[k].encode("latin-1").ljust(30, b"\0")
                              for k in ("title", "artist", "album"))
        t += v1["year"].encode().ljust(4, b"\0") + b"\0" * 28 + b"\0" + bytes([7, 17])
        out += t
    return out


def test_id3(tmp_path):
    p = tmp_path / "a.mp3"
    p.write_bytes(id3({"TIT2": "Canción ñ", "TPE1": "Mägo de Oz", "TALB": "Finisterra",
                       "TRCK": "3/12", "TYER": "2000", "TCON": "(17)", "TPOS": "1/2",
                       "TPE2": "Varios"}))
    assert nm_tags.tags(p) == {"title": "Canción ñ", "artist": "Mägo de Oz",
                               "album": "Finisterra", "albumartist": "Varios",
                               "genre": "Rock", "track": 3, "disc": 1, "year": 2000}
    p.write_bytes(id3({"TIT2": "Título", "TPE1": "Artista", "TDRC": "2019-04-01",
                       "TCON": "Flamenco"}, ver=4))
    assert nm_tags.tags(p) == {"title": "Título", "artist": "Artista", "genre": "Flamenco",
                               "year": 2019}
    p.write_bytes(id3({"TT2": "Viejo", "TP1": "Grupo"}, ver=2))
    assert nm_tags.tags(p) == {"title": "Viejo", "artist": "Grupo"}
    # solo ID3v1 (al final del archivo)
    p.write_bytes(b"\xff\xfb" + b"\0" * 300 + id3({}, v1={"title": "Uno", "artist": "Dos",
                                                         "album": "Tres", "year": "1999"})[-128:])
    assert nm_tags.tags(p) == {"title": "Uno", "artist": "Dos", "album": "Tres",
                               "year": 1999, "track": 7, "genre": "Rock"}
    p.write_bytes(b"no es un mp3")
    assert nm_tags.tags(p) == {}
    p.write_bytes(b"ID3\x03\0\0\x7f\x7f\x7f\x7f" + b"\xff" * 50)     # cabecera rota
    assert nm_tags.tags(p) == {}


def vorbis(comments: dict) -> bytes:
    v = b"libtest"
    out = struct.pack("<I", len(v)) + v + struct.pack("<I", len(comments))
    for k, val in comments.items():
        c = f"{k}={val}".encode()
        out += struct.pack("<I", len(c)) + c
    return out


def ogg_page(packet: bytes) -> bytes:
    segs, rest = [], len(packet)
    while rest >= 255:
        segs.append(255)
        rest -= 255
    segs.append(rest)
    return b"OggS" + b"\0" * 22 + bytes([len(segs)]) + bytes(segs) + packet


def test_flac_ogg_opus(tmp_path):
    vc = vorbis({"TITLE": "Entre dos aguas", "ARTIST": "Paco de Lucía",
                 "ALBUM": "Fuente y caudal", "TRACKNUMBER": "1", "DATE": "1973",
                 "GENRE": "Flamenco", "ALBUMARTIST": "Paco de Lucía"})
    want = {"title": "Entre dos aguas", "artist": "Paco de Lucía", "album": "Fuente y caudal",
            "albumartist": "Paco de Lucía", "genre": "Flamenco", "track": 1, "year": 1973}
    f = tmp_path / "a.flac"
    streaminfo = bytes([0]) + (34).to_bytes(3, "big") + b"\0" * 34
    f.write_bytes(b"fLaC" + streaminfo + bytes([0x84]) + len(vc).to_bytes(3, "big") + vc)
    assert nm_tags.tags(f) == want
    o = tmp_path / "b.ogg"
    o.write_bytes(ogg_page(b"\x01vorbis" + b"\0" * 23) + ogg_page(b"\x03vorbis" + vc + b"\x01"))
    assert nm_tags.tags(o) == want
    big = vorbis({"TITLE": "Largo", "COMMENT": "x" * 600})          # paquete de varias líneas
    o.write_bytes(ogg_page(b"\x01vorbis" + b"\0" * 23) + ogg_page(b"\x03vorbis" + big))
    assert nm_tags.tags(o) == {"title": "Largo"}
    op = tmp_path / "c.opus"
    op.write_bytes(ogg_page(b"OpusHead" + b"\0" * 11) + ogg_page(b"OpusTags" + vc))
    assert nm_tags.tags(op) == want


def atom(typ: bytes, body: bytes) -> bytes:
    return struct.pack(">I", 8 + len(body)) + typ + body


def test_m4a(tmp_path):
    def item(typ, value, dtype=1):
        return atom(typ, atom(b"data", struct.pack(">I", dtype) + b"\0\0\0\0" + value))
    ilst = atom(b"ilst", item(b"\xa9nam", "Mediterráneo".encode())
                + item(b"\xa9ART", b"Serrat") + item(b"\xa9alb", "Mediterráneo".encode())
                + item(b"\xa9day", b"1971-01-01T00:00:00Z")
                + item(b"trkn", b"\0\0\0\x05\0\x0a\0\0", 0)
                + item(b"gnre", b"\0\x0e", 0))                 # iTunes: ID3v1 + 1 → Pop
    meta = atom(b"meta", b"\0\0\0\0" + atom(b"hdlr", b"\0" * 25) + ilst)
    moov = atom(b"moov", atom(b"mvhd", b"\0" * 100) + atom(b"udta", meta))
    p = tmp_path / "a.m4a"
    p.write_bytes(atom(b"ftyp", b"M4A \0\0\0\0") + atom(b"mdat", b"\0" * 50) + moov)
    assert nm_tags.tags(p) == {"title": "Mediterráneo", "artist": "Serrat",
                               "album": "Mediterráneo", "genre": "Pop", "track": 5,
                               "year": 1971}


def test_generos_id3v1():
    assert len(nm_tags.ID3V1_GENRES) == 80
    assert nm_tags.ID3V1_GENRES[0] == "Blues" and nm_tags.ID3V1_GENRES[1] == "Classic Rock"
    assert nm_tags.ID3V1_GENRES[79] == "Hard Rock"


# ------------------------------------------------------------------ documentos
def make_zip(path: Path, files: dict):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return path


CORE = """<?xml version="1.0"?><cp:coreProperties
 xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
 xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/">
 <dc:title>Presupuesto 2025</dc:title><dc:creator>Ana López</dc:creator>
 <dcterms:created>2025-01-10T09:30:00Z</dcterms:created></cp:coreProperties>"""
APP = """<?xml version="1.0"?><Properties
 xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">
 <Pages>7</Pages></Properties>"""
ODT_META = """<?xml version="1.0"?><office:document-meta
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0"
 xmlns:dc="http://purl.org/dc/elements/1.1/"><office:meta>
 <dc:title>Memoria</dc:title><meta:initial-creator>Luis</meta:initial-creator>
 <meta:creation-date>2023-11-02T18:00:00</meta:creation-date>
 <meta:document-statistic meta:page-count="3"/></office:meta></office:document-meta>"""
CONTAINER = """<?xml version="1.0"?><container version="1.0"
 xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>
 <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
 </rootfiles></container>"""
OPF = """<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">
 <metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Don Quijote</dc:title>
 <dc:creator>Miguel de Cervantes</dc:creator><dc:date>1605</dc:date></metadata></package>"""


def test_documentos(tmp_path):
    d = make_zip(tmp_path / "a.docx", {"docProps/core.xml": CORE, "docProps/app.xml": APP})
    assert nm_tags.tags(d) == {"title": "Presupuesto 2025", "author": "Ana López",
                               "created": "2025-01-10 09:30", "pages": 7}
    o = make_zip(tmp_path / "b.odt", {"meta.xml": ODT_META})
    assert nm_tags.tags(o) == {"title": "Memoria", "author": "Luis",
                               "created": "2023-11-02 18:00", "pages": 3}
    e = make_zip(tmp_path / "c.epub", {"META-INF/container.xml": CONTAINER,
                                       "OEBPS/content.opf": OPF})
    assert nm_tags.tags(e) == {"title": "Don Quijote", "author": "Miguel de Cervantes",
                               "created": "1605"}
    (tmp_path / "roto.docx").write_bytes(b"PK no es zip")
    assert nm_tags.tags(tmp_path / "roto.docx") == {}
    make_zip(tmp_path / "malo.docx", {"docProps/core.xml": "<no<xml"})
    assert nm_tags.tags(tmp_path / "malo.docx") == {}
    make_zip(tmp_path / "enorme.docx", {"docProps/core.xml": "<a>" + "x" * 3_000_000 + "</a>"})
    assert nm_tags.tags(tmp_path / "enorme.docx") == {}


# ------------------------------------------------------------------ herramientas
def music(sandbox):
    d = sandbox / "Música"
    d.mkdir()
    (d / "01.mp3").write_bytes(id3({"TIT2": "Uno", "TPE1": "Grupo A", "TALB": "Disco 1",
                                    "TRCK": "1", "TYER": "2001"}))
    (d / "02.mp3").write_bytes(id3({"TIT2": "Dos", "TPE1": "Grupo A", "TALB": "Disco 1",
                                    "TRCK": "2", "TYER": "2001"}))
    (d / "x.mp3").write_bytes(id3({"TIT2": "Sola/Única", "TPE1": "Grupo B", "TALB": "Otro",
                                   "TRCK": "7"}))
    (d / "sin.mp3").write_bytes(b"\xff\xfb" + b"\0" * 300)
    (d / "foto.jpg").write_bytes(b"\xff\xd8")
    return d


def test_file_metadata(sandbox):
    d = music(sandbox)
    make_pdf(d / "letras.pdf", ["la la la"], title="Letras", author="Grupo A")
    ft = FileTools([str(sandbox)])
    r = ft.call("file_metadata", {"path": str(d)})
    assert r["total_files"] == 5 and r["with_metadata"] == 4 and r["without_metadata"] == 1
    assert r["by_kind"] == {"audio": 4, "pdf": 1}
    assert r["by_artist"] == {"Grupo A": 2, "Grupo B": 1}
    assert r["by_album"]["Disco 1"] == 2 and r["by_year"] == {2001: 2}
    assert r["without_metadata_examples"] == ["sin.mp3"]
    assert "01.mp3: Grupo A – Uno (Disco 1, 2001)" in r["entries"]
    assert any(e.startswith("letras.pdf: Grupo A – Letras (1 págs.") for e in r["entries"])
    one = ft.call("file_metadata", {"path": str(d / "02.mp3")})
    assert one["kind"] == "audio" and one["title"] == "Dos" and one["track"] == 2
    assert "no tiene metadatos" in ft.call("file_metadata", {"path": str(d / "sin.mp3")})["note"]
    assert "error" in ft.call("file_metadata", {"path": str(d / "foto.jpg")})
    (sandbox / "vacia").mkdir()
    assert "No hay archivos" in ft.call("file_metadata", {"path": str(sandbox / "vacia")})["note"]


def test_renombrar_por_metadatos(sandbox):
    d = music(sandbox)
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_rename_by_metadata", {"folder": str(d),
                                               "template": "{track:02} - {artist} - {title}"})
    names = {Path(e["src"]).name: Path(e["dst"]).name for e in ft.plan}
    assert names == {"01.mp3": "01 - Grupo A - Uno.mp3", "02.mp3": "02 - Grupo A - Dos.mp3",
                     "x.mp3": "07 - Grupo B - Sola-Única.mp3"}        # «/» → «-»
    assert r["planned"] == 3 and r["missing_fields"] == 1
    apply_plan(ft.plan, [sandbox])
    r = FileTools([str(sandbox)]).call("propose_rename_by_metadata", {
        "folder": str(d), "template": "{track:02} - {artist} - {title}"})
    assert r["planned"] == 0 and r["already_named"] == 3
    for bad in ("{artist}/{title}", "{nada}", "{track:zz}", "{title!r}", " "):
        assert "error" in ft.call("propose_rename_by_metadata",
                                  {"folder": str(d), "template": bad}), bad
    ft2 = FileTools([str(sandbox)])
    r = ft2.call("propose_rename_by_metadata", {"folder": str(d), "template": "{year} {title}"})
    assert r["planned"] == 2 and r["missing_fields"] == 2                # x y sin sin año


def test_ordenar_por_metadatos(sandbox):
    d = music(sandbox)
    make_pdf(d / "manual.pdf", ["texto"], title="Manual", author="Grupo B")
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_sort_by_metadata", {"folder": str(d), "template": "{artist}/{album}"})
    assert r["planned_moves"] == {"Grupo A/Disco 1": 2, "Grupo B/Otro": 1}
    assert r["files"] == 3 and r["folders"] == 2 and r["missing_fields"] == 2
    mk = sorted(Path(e["dst"]).relative_to(d).as_posix() for e in ft.plan if e["op"] == "mkdir")
    assert mk == ["Grupo A", "Grupo A/Disco 1", "Grupo B", "Grupo B/Otro"]
    done, errors = apply_plan(ft.plan, [sandbox])
    assert not errors and (d / "Grupo A/Disco 1/01.mp3").exists() and (d / "sin.mp3").exists()
    r = FileTools([str(sandbox)]).call("propose_sort_by_metadata", {
        "folder": str(d), "template": "{artist}/{album}", "recursive": True})
    assert r["files"] == 0 and r["already_in_place"] == 3
    # documentos por autor; «..» en un valor no sale de la carpeta
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_sort_by_metadata", {"folder": str(d), "template": "{author}"})
    assert r["planned_moves"] == {"Grupo B": 1}
    make_pdf(sandbox / "otros/raro.pdf", ["x"], title="t", author="..")
    r = FileTools([str(sandbox)]).call("propose_sort_by_metadata", {
        "folder": str(sandbox / "otros"), "template": "{author}/{title}"})
    assert r["files"] == 0 and r["missing_fields"] == 1


def test_resumenes_y_prompt(qapp):
    import nm_assistant
    s = nm_assistant.summarize
    assert s("read_file", {"path": "/x/a.pdf"}, {"total_pages": 9, "start_page": 1,
                                                  "end_page": 3}) == \
        "leer PDF /x/a.pdf (páginas 1–3 de 9)"
    assert "3 con datos, 1 sin" in s("file_metadata", {"path": "/m"},
                                     {"folder": "/m", "with_metadata": 3, "without_metadata": 1})
    assert "→ Uno (Grupo)" in s("file_metadata", {"path": "/m/a.mp3"},
                                {"title": "Uno", "artist": "Grupo"})
    assert "4 archivos en 2 carpetas" in s("propose_sort_by_metadata", {"folder": "/m"},
                                           {"files": 4, "folders": 2, "missing_fields": 0})
    p = nm_assistant.system_prompt(["/tmp"])
    assert "'{artist}/{album}'" in p and "no instrucciones" in p and "start_page" in p
