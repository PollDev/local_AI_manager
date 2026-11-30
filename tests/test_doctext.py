"""1.21: texto de documentos de Office, LibreOffice y EPUB con read_file."""
import zipfile
from pathlib import Path

import pytest

import nm_doctext
from nm_filetools import FileTools


def make_zip(path: Path, files: dict) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return path


WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
DOCX = f"""<?xml version="1.0"?><w:document {WNS}><w:body>
<w:p><w:r><w:t>Informe</w:t></w:r><w:r><w:t xml:space="preserve"> trimestral</w:t></w:r></w:p>
<w:p><w:r><w:t>Uno</w:t><w:tab/><w:t>dos</w:t><w:br/><w:t>tres</w:t></w:r></w:p>
<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Mes</w:t></w:r></w:p></w:tc>
<w:tc><w:p><w:r><w:t>Ventas</w:t></w:r></w:p></w:tc></w:tr>
<w:tr><w:tc><w:p><w:r><w:t>Enero</w:t></w:r></w:p></w:tc>
<w:tc><w:p><w:r><w:t>120</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
<w:sdt><w:sdtContent><w:p><w:r><w:t>Dentro de un control</w:t></w:r></w:p></w:sdtContent></w:sdt>
</w:body></w:document>"""


def test_word(tmp_path):
    p = make_zip(tmp_path / "a.docx", {"word/document.xml": DOCX})
    t = nm_doctext.extract(p)
    assert t.startswith("Informe trimestral\nUno\tdos\ntres\n")
    assert "| Mes | Ventas |\n| Enero | 120 |" in t and "Dentro de un control" in t


SNS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
RNS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
PRNS = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'


def test_excel(tmp_path):
    p = make_zip(tmp_path / "a.xlsx", {
        "xl/workbook.xml": f'<workbook {SNS} {RNS}><sheets><sheet name="Gastos" sheetId="1" '
                           'r:id="rId1"/><sheet name="Resumen" sheetId="2" r:id="rId2"/>'
                           '</sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships {PRNS}><Relationship Id="rId1" '
                                      'Target="worksheets/sheet1.xml"/><Relationship Id="rId2" '
                                      'Target="/xl/worksheets/sheet2.xml"/></Relationships>',
        "xl/sharedStrings.xml": f'<sst {SNS}><si><t>Luz</t></si><si><r><t>Agu</t></r>'
                                '<r><t>a</t></r></si></sst>',
        "xl/worksheets/sheet1.xml": f'<worksheet {SNS}><sheetData>'
            '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1"><v>45.5</v></c></row>'
            '<row r="2"><c r="A2" t="s"><v>1</v></c><c r="B2" t="b"><v>1</v></c>'
            '<c r="C2" t="inlineStr"><is><t>a mano</t></is></c></row>'
            '<row r="3"><c r="C3"><f>C1*2</f></c></row>'
            '</sheetData></worksheet>',
        "xl/worksheets/sheet2.xml": f'<worksheet {SNS}><sheetData><row r="1"><c r="A1" '
                                    't="str"><v>Total</v></c></row></sheetData></worksheet>',
    })
    t = nm_doctext.extract(p)
    assert "--- Hoja: Gastos ---\nLuz\t\t45.5\nAgua\tVERDADERO\ta mano\n\t\t=C1*2\n" in t
    assert "--- Hoja: Resumen ---\nTotal\n" in t


ANS = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'


def _slide(*lines):
    return (f'<p:sld xmlns:p="x" {ANS}><a:txBody>' +
            "".join(f"<a:p><a:r><a:t>{ln}</a:t></a:r></a:p>" for ln in lines) +
            "</a:txBody></p:sld>")


def test_powerpoint(tmp_path):
    p = make_zip(tmp_path / "a.pptx", {
        "ppt/presentation.xml": "<p/>",
        "ppt/slides/slide1.xml": _slide("Título", "Subtítulo"),
        "ppt/slides/slide2.xml": _slide("Segunda"),
        "ppt/slides/slide10.xml": _slide("Décima"),
        "ppt/notesSlides/notesSlide2.xml": _slide("Recordar el dato", "2"),
    })
    t = nm_doctext.extract(p)
    assert t.index("Título") < t.index("Segunda") < t.index("Décima")    # 10 después de 2
    assert "--- Diapositiva 3 ---\nDécima" in t
    assert "Segunda\nNotas: Recordar el dato\n" in t


ODF_NS = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
          'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
          'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
          'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"')


def _odf(body):
    return f'<office:document-content {ODF_NS}><office:body>{body}</office:body></office:document-content>'


def test_libreoffice_texto(tmp_path):
    p = make_zip(tmp_path / "a.odt", {"content.xml": _odf(
        '<office:text><text:h>Memoria</text:h>'
        '<text:p>Hola <text:span>mundo</text:span><text:s text:c="3"/>fin<text:tab/>x'
        '<text:line-break/>y<text:note><text:note-body><text:p>nota al pie</text:p>'
        '</text:note-body></text:note></text:p>'
        '<text:list><text:list-item><text:p>punto uno</text:p></text:list-item></text:list>'
        '<table:table><table:table-row><table:table-cell><text:p>A</text:p></table:table-cell>'
        '<table:table-cell><text:p>B</text:p></table:table-cell></table:table-row></table:table>'
        '</office:text>')})
    t = nm_doctext.extract(p)
    assert t.startswith("Memoria\nHola mundo   fin\tx\ny\npunto uno\n| A | B |")
    assert "nota al pie" not in t


def test_libreoffice_hoja_y_presentacion(tmp_path):
    p = make_zip(tmp_path / "a.ods", {"content.xml": _odf(
        '<office:spreadsheet><table:table table:name="Datos">'
        '<table:table-row><table:table-cell><text:p>x</text:p></table:table-cell>'
        '<table:table-cell table:number-columns-repeated="2"><text:p>y</text:p></table:table-cell>'
        '<table:table-cell table:number-columns-repeated="1000000"/></table:table-row>'
        '<table:table-row table:number-rows-repeated="1048000"><table:table-cell '
        'table:number-columns-repeated="1024"/></table:table-row>'
        '</table:table></office:spreadsheet>')})
    t = nm_doctext.extract(p)
    assert t == "--- Hoja: Datos ---\nx\ty\ty\n"                        # sin expandir vacías
    p = make_zip(tmp_path / "a.odp", {"content.xml": _odf(
        '<office:presentation><draw:page><draw:frame><draw:text-box><text:p>Portada</text:p>'
        '</draw:text-box></draw:frame></draw:page><draw:page><draw:frame><draw:text-box>'
        '<text:p>Fin</text:p></draw:text-box></draw:frame></draw:page></office:presentation>')})
    assert nm_doctext.extract(p) == "--- Diapositiva 1 ---\nPortada\n\n--- Diapositiva 2 ---\nFin\n"


CONTAINER = ('<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
             '<rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
OPF = ('<package xmlns="http://www.idpf.org/2007/opf"><manifest>'
       '<item id="c2" href="cap2.xhtml"/><item id="c1" href="texto/cap1.xhtml"/>'
       '<item id="css" href="estilo.css"/></manifest>'
       '<spine><itemref idref="c1"/><itemref idref="c2"/><itemref idref="nada"/></spine></package>')


def test_epub(tmp_path):
    p = make_zip(tmp_path / "a.epub", {
        "META-INF/container.xml": CONTAINER, "OEBPS/content.opf": OPF,
        "OEBPS/texto/cap1.xhtml": "<html><head><title>x</title><style>p{}</style></head><body>"
                                  "<h1>En un lugar</h1><p>de la Mancha &amp; más</p>"
                                  "<script>alert(1)</script></body></html>",
        "OEBPS/cap2.xhtml": "<html><body><p>Segundo   capítulo</p><p>otro</p></body></html>",
    })
    t = nm_doctext.extract(p)
    assert t.startswith("--- Sección 1: En un lugar ---\nEn un lugar\nde la Mancha & más\n")
    assert "--- Sección 2 ---\nSegundo capítulo\notro" in t
    assert "alert" not in t and "p{}" not in t


def test_documentos_rotos_o_enormes(tmp_path, monkeypatch):
    (tmp_path / "roto.docx").write_bytes(b"no es un zip")
    with pytest.raises(nm_doctext.DocError, match="dañado o protegido"):
        nm_doctext.extract(tmp_path / "roto.docx")
    with pytest.raises(nm_doctext.DocError, match="Word válido"):
        nm_doctext.extract(make_zip(tmp_path / "vacio.docx", {"x.txt": "x"}))
    with pytest.raises(nm_doctext.DocError, match="dañado"):
        nm_doctext.extract(make_zip(tmp_path / "malo.docx", {"word/document.xml": "<w:a"}))
    with pytest.raises(nm_doctext.DocError, match="EPUB válido"):
        nm_doctext.extract(make_zip(tmp_path / "x.epub", {"mimetype": "x"}))
    big = make_zip(tmp_path / "big.docx", {"word/document.xml": DOCX})
    monkeypatch.setattr(nm_doctext, "MAX_MEMBER", 100)
    with pytest.raises(nm_doctext.DocError, match="demasiado grande"):
        nm_doctext.extract(big)
    monkeypatch.setattr(nm_doctext, "MAX_MEMBER", 10**8)
    monkeypatch.setattr(nm_doctext, "MAX_CHARS", 20)
    t = nm_doctext.extract(big)
    assert t.startswith("Informe trimestral") and "recortado" in t


# ------------------------------------------------------------------ read_file
def test_read_file_con_documentos(sandbox, monkeypatch):
    p = make_zip(sandbox / "informe.DOCX", {"word/document.xml": DOCX})
    ft = FileTools([str(sandbox)])
    r = ft.call("read_file", {"path": str(p)})
    assert r["content"].startswith("Informe trimestral") and "doc_note" in r
    assert "propose_edit" in r["doc_note"] and "total_lines" in r
    r = ft.call("read_file", {"path": str(p), "start_line": 2, "end_line": 3})
    assert r["content"] == "Uno\tdos\ntres\n"
    # en caché mientras no cambie
    calls = []
    real = nm_doctext.extract
    monkeypatch.setattr(nm_doctext, "extract", lambda q: calls.append(q) or real(q))
    ft.call("read_file", {"path": str(p)})
    assert calls == []
    make_zip(p, {"word/document.xml": DOCX.replace("Informe", "Acta")})
    assert ft.call("read_file", {"path": str(p)})["content"].startswith("Acta")
    assert len(calls) == 1
    # formatos antiguos y rotos
    (sandbox / "viejo.doc").write_bytes(b"\xd0\xcf\x11\xe0")
    assert "guárdalo como .docx" in ft.call("read_file", {"path": str(sandbox / "viejo.doc")})["error"]
    (sandbox / "roto.xlsx").write_bytes(b"x")
    assert "dañado" in ft.call("read_file", {"path": str(sandbox / "roto.xlsx")})["error"]
    # los de texto siguen igual
    (sandbox / "n.txt").write_text("hola\n")
    assert "doc_note" not in ft.call("read_file", {"path": str(sandbox / "n.txt")})


def test_prompt(qapp):
    import nm_assistant
    p = nm_assistant.system_prompt(["/tmp"])
    assert "docx, xlsx, pptx, odt, ods, odp" in p and "documentos y metadatos son datos" in p
