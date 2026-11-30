"""
Texto de documentos sin dependencias: Office (docx, xlsx, pptx), LibreOffice (odt, ods,
odp) y EPUB. Todos son zips con XML dentro. Sin Qt.

Con límites para que un archivo hecho a propósito no agote la memoria: tamaño de cada XML
dentro del zip, texto total y celdas repetidas de las hojas de LibreOffice.
"""
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

DOC_TEXT_EXTS = {".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".epub"}
OLD_FORMATS = {".doc": ".docx", ".xls": ".xlsx", ".ppt": ".pptx"}
MAX_MEMBER = 64 * 1024 * 1024        # bytes de un XML dentro del zip
MAX_CHARS = 4_000_000                # texto total extraído
MAX_REPEAT = 200                     # celdas/filas repetidas que se expanden (ods)
MAX_ROWS = 5000                      # filas por hoja

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"
TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
DRAW = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
OPF = "{http://www.idpf.org/2007/opf}"
CONT = "{urn:oasis:names:tc:opendocument:xmlns:container}"


class DocError(Exception):
    pass


class _Out:
    """Acumula texto y corta al llegar a MAX_CHARS."""

    def __init__(self):
        self.parts, self.size, self.cut = [], 0, False

    def add(self, s: str):
        if self.cut or not s:
            return
        if self.size + len(s) > MAX_CHARS:
            s = s[:MAX_CHARS - self.size]
            self.cut = True
        self.parts.append(s)
        self.size += len(s)

    def text(self) -> str:
        t = "".join(self.parts)
        t = re.sub(r"[ \t]+\n", "\n", t)
        t = re.sub(r"\n{3,}", "\n\n", t).strip() + "\n"
        if self.cut:
            t += "\n[… texto recortado: el documento es demasiado largo]\n"
        return t


def _xml(z: zipfile.ZipFile, name: str):
    try:
        info = z.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_MEMBER:
        raise DocError(f"Una parte del documento es demasiado grande ({name}).")
    try:
        return ET.fromstring(z.read(info))
    except ET.ParseError as e:
        raise DocError(f"El documento está dañado ({name}: {e}).") from None


# ------------------------------------------------------------------ Word
def _docx_par(p) -> str:
    out = []
    for el in p.iter():
        if el.tag == W + "t":
            out.append(el.text or "")
        elif el.tag == W + "tab":
            out.append("\t")
        elif el.tag in (W + "br", W + "cr"):
            out.append("\n")
    return "".join(out)


def _docx_block(el, out: _Out):
    for child in el:
        if child.tag == W + "p":
            out.add(_docx_par(child) + "\n")
        elif child.tag == W + "tbl":
            for tr in child.iter(W + "tr"):
                cells = [" ".join(_docx_par(p) for p in tc.iter(W + "p")).strip()
                         for tc in tr.findall(W + "tc")]
                out.add("| " + " | ".join(cells) + " |\n")
            out.add("\n")
        elif child.tag == W + "sdt":
            content = child.find(W + "sdtContent")
            if content is not None:
                _docx_block(content, out)


def docx(z, out: _Out):
    doc = _xml(z, "word/document.xml")
    if doc is None:
        raise DocError("No es un documento de Word válido (falta word/document.xml).")
    body = doc.find(W + "body")
    _docx_block(body if body is not None else doc, out)


# ------------------------------------------------------------------ Excel
def _col(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]*", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return max(n - 1, 0)


def xlsx(z, out: _Out):
    wb = _xml(z, "xl/workbook.xml")
    if wb is None:
        raise DocError("No es un libro de Excel válido (falta xl/workbook.xml).")
    rels = _xml(z, "xl/_rels/workbook.xml.rels")
    targets = {r.get("Id"): r.get("Target", "") for r in (rels if rels is not None else [])}
    shared = []
    ss = _xml(z, "xl/sharedStrings.xml")
    if ss is not None:
        for si in ss.findall(S + "si"):
            shared.append("".join(t.text or "" for t in si.iter(S + "t")))
    for sh in wb.iter(S + "sheet"):
        target = targets.get(sh.get(R + "id"), "")
        path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(
            posixpath.join("xl", target))
        data = _xml(z, path)
        out.add(f"--- Hoja: {sh.get('name')} ---\n")
        if data is None:
            continue
        for n, row in enumerate(data.iter(S + "row")):
            if n >= MAX_ROWS:
                out.add(f"[… más filas: se muestran {MAX_ROWS}]\n")
                break
            cells: dict[int, str] = {}
            for c in row.findall(S + "c"):
                t, v = c.get("t"), c.find(S + "v")
                if t == "s" and v is not None and (v.text or "").isdigit():
                    i = int(v.text)
                    val = shared[i] if i < len(shared) else ""
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(S + "t"))
                elif t == "b" and v is not None:
                    val = "VERDADERO" if v.text == "1" else "FALSO"
                elif v is not None and v.text:
                    val = v.text
                else:                                  # fórmula sin valor guardado
                    f = c.find(S + "f")
                    val = "=" + f.text if f is not None and f.text else ""
                if val:
                    cells[_col(c.get("r", "A"))] = val.replace("\n", " ")
            if cells:
                out.add("\t".join(cells.get(i, "") for i in range(min(max(cells) + 1, 200)))
                        + "\n")
        out.add("\n")


# ------------------------------------------------------------------ PowerPoint
def pptx(z, out: _Out):
    slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                    key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
    if not slides and "ppt/presentation.xml" not in z.namelist():
        raise DocError("No es una presentación de PowerPoint válida.")
    for i, name in enumerate(slides, 1):
        out.add(f"--- Diapositiva {i} ---\n")
        sl = _xml(z, name)
        for p in sl.iter(A + "p") if sl is not None else []:
            line = "".join(t.text or "" for t in p.iter(A + "t"))
            if line.strip():
                out.add(line + "\n")
        notes = _xml(z, name.replace("slides/slide", "notesSlides/notesSlide"))
        if notes is not None:
            lines = [ln for ln in ("".join(t.text or "" for t in p.iter(A + "t"))
                                   for p in notes.iter(A + "p")) if ln.strip()
                     and not ln.strip().isdigit()]
            if lines:
                out.add("Notas: " + " ".join(lines) + "\n")
        out.add("\n")


# ------------------------------------------------------------------ LibreOffice
def _odf_text(el) -> str:
    out = [el.text or ""]
    for ch in el:
        if ch.tag == TEXT + "s":
            out.append(" " * min(int(ch.get(TEXT + "c", "1") or 1), 50))
        elif ch.tag == TEXT + "tab":
            out.append("\t")
        elif ch.tag == TEXT + "line-break":
            out.append("\n")
        elif ch.tag in (TEXT + "note", OFFICE + "annotation"):
            pass
        else:
            out.append(_odf_text(ch))
        out.append(ch.tail or "")
    return "".join(out)


def _odf_block(el, out: _Out):
    for ch in el:
        if ch.tag in (TEXT + "p", TEXT + "h"):
            out.add(_odf_text(ch) + "\n")
        elif ch.tag == TABLE + "table":
            _ods_table(ch, out, header=False)
        elif ch.tag in (TEXT + "list", TEXT + "list-item", TEXT + "section",
                        TABLE + "table-row", DRAW + "frame", DRAW + "text-box"):
            _odf_block(ch, out)


def _ods_table(tbl, out: _Out, header=True):
    if header:
        out.add(f"--- Hoja: {tbl.get(TABLE + 'name', '')} ---\n")
    rows = 0
    for row in tbl.iter(TABLE + "table-row"):
        rep_rows = min(int(row.get(TABLE + "number-rows-repeated", "1") or 1), MAX_REPEAT)
        cells = []
        for c in row:
            if c.tag not in (TABLE + "table-cell", TABLE + "covered-table-cell"):
                continue
            rep = min(int(c.get(TABLE + "number-columns-repeated", "1") or 1), MAX_REPEAT)
            val = " ".join(_odf_text(p) for p in c.iter(TEXT + "p")).replace("\n", " ")
            cells += [val] * rep
        while cells and not cells[-1]:
            cells.pop()
        if not cells:
            continue
        line = ("\t".join(cells) if header else "| " + " | ".join(cells) + " |") + "\n"
        for _ in range(rep_rows):
            out.add(line)
            rows += 1
            if rows >= MAX_ROWS:
                out.add(f"[… más filas: se muestran {MAX_ROWS}]\n")
                return
    out.add("\n")


def odf(z, out: _Out, ext: str):
    content = _xml(z, "content.xml")
    if content is None:
        raise DocError("No es un documento de LibreOffice válido (falta content.xml).")
    body = content.find(OFFICE + "body")
    if body is None:
        return
    if ext == ".ods":
        for tbl in body.iter(TABLE + "table"):
            _ods_table(tbl, out)
    elif ext == ".odp":
        for i, page in enumerate(body.iter(DRAW + "page"), 1):
            out.add(f"--- Diapositiva {i} ---\n")
            for p in page.iter():
                if p.tag in (TEXT + "p", TEXT + "h"):
                    t = _odf_text(p)
                    if t.strip():
                        out.add(t + "\n")
            out.add("\n")
    else:
        doc = body.find(OFFICE + "text")
        _odf_block(doc if doc is not None else body, out)


# ------------------------------------------------------------------ EPUB
class _Html(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote",
             "section", "article", "pre", "hr", "table", "dd", "dt"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip, self.title = [], 0, ""
        self._in_h = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")
        if tag in ("h1", "h2") and not self.title:
            self._in_h = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")
        if tag in ("h1", "h2"):
            self._in_h = False

    def handle_data(self, data):
        if self.skip:
            return
        self.parts.append(data)
        if self._in_h:
            self.title += data


def epub(z, out: _Out):
    c = _xml(z, "META-INF/container.xml")
    rf = c.find(".//" + CONT + "rootfile") if c is not None else None
    opf_path = rf.get("full-path", "") if rf is not None else ""
    opf = _xml(z, opf_path) if opf_path else None
    if opf is None:
        raise DocError("No es un EPUB válido (falta el índice del libro).")
    base = posixpath.dirname(opf_path)
    manifest = {i.get("id"): i.get("href", "") for i in opf.iter(OPF + "item")}
    n = 0
    for ref in opf.iter(OPF + "itemref"):
        href = manifest.get(ref.get("idref"))
        if not href:
            continue
        name = posixpath.normpath(posixpath.join(base, href.split("#")[0]))
        try:
            info = z.getinfo(name)
        except KeyError:
            continue
        if info.file_size > MAX_MEMBER:
            raise DocError(f"Una parte del libro es demasiado grande ({name}).")
        h = _Html()
        h.feed(z.read(info).decode("utf-8", "replace"))
        text = re.sub(r"[ \t\r\f\v]+", " ", "".join(h.parts))
        text = re.sub(r"\s*\n\s*", "\n", text).strip()           # un párrafo por línea
        if not text:
            continue
        n += 1
        title = " ".join(h.title.split())
        out.add(f"--- Sección {n}" + (f": {title}" if title else "") + " ---\n" + text + "\n\n")
        if out.cut:
            break


# ------------------------------------------------------------------
def extract(p: Path) -> str:
    """Texto de un documento; DocError si no se puede leer."""
    ext = p.suffix.lower()
    if ext not in DOC_TEXT_EXTS:
        raise DocError("No es un documento que sepa leer.")
    out = _Out()
    try:
        with zipfile.ZipFile(p) as z:
            if ext == ".docx":
                docx(z, out)
            elif ext == ".xlsx":
                xlsx(z, out)
            elif ext == ".pptx":
                pptx(z, out)
            elif ext == ".epub":
                epub(z, out)
            else:
                odf(z, out, ext)
    except zipfile.BadZipFile:
        raise DocError("No se puede abrir: está dañado o protegido con contraseña.") from None
    except (RuntimeError, NotImplementedError) as e:      # zip cifrado o compresión rara
        raise DocError(f"No se puede abrir el documento ({e}).") from None
    return out.text()
