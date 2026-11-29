"""
Metadatos sin dependencias: etiquetas de música (ID3 de MP3, Vorbis de FLAC/OGG/Opus,
iTunes de M4A) y título/autor de documentos (Office, LibreOffice, EPUB). Los PDF van con
nm_pdf (proceso aparte). Sin Qt.

Todos devuelven un dict con los campos que haya de: title, artist, album, albumartist,
track, disc, year, genre, author, subject, created, modified, pages.
"""
import re
import struct
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

AUDIO_EXTS = {".mp3", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".m4b", ".aac", ".alac"}
DOC_EXTS = {".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".epub"}
HEAD = 1024 * 1024
MAX_XML = 2 * 1024 * 1024        # tamaño máximo de un XML dentro de un zip

ID3V1_GENRES = (
    "Blues Classic Rock|Country|Dance|Disco|Funk|Grunge|Hip-Hop|Jazz|Metal|New Age|Oldies|"
    "Other|Pop|R&B|Rap|Reggae|Rock|Techno|Industrial|Alternative|Ska|Death Metal|Pranks|"
    "Soundtrack|Euro-Techno|Ambient|Trip-Hop|Vocal|Jazz+Funk|Fusion|Trance|Classical|"
    "Instrumental|Acid|House|Game|Sound Clip|Gospel|Noise|AlternRock|Bass|Soul|Punk|Space|"
    "Meditative|Instrumental Pop|Instrumental Rock|Ethnic|Gothic|Darkwave|"
    "Techno-Industrial|Electronic|Pop-Folk|Eurodance|Dream|Southern Rock|Comedy|Cult|"
    "Gangsta|Top 40|Christian Rap|Pop/Funk|Jungle|Native American|Cabaret|New Wave|"
    "Psychedelic|Rave|Showtunes|Trailer|Lo-Fi|Tribal|Acid Punk|Acid Jazz|Polka|Retro|"
    "Musical|Rock & Roll|Hard Rock").replace("Blues Classic", "Blues|Classic").split("|")


def _clean(v) -> str:
    s = str(v if v is not None else "").replace("\x00", " ").strip()
    return " ".join(s.split())[:300]


def _num(v) -> int | None:
    m = re.match(r"\s*(\d+)", str(v or ""))
    return int(m.group(1)) if m else None


def _year(v) -> int | None:
    m = re.search(r"(1[89]\d\d|20\d\d)", str(v or ""))
    return int(m.group(1)) if m else None


def _genre(v: str) -> str:
    """ID3: «(17)», «17» o «(17)Rock» → «Rock»."""
    m = re.fullmatch(r"\(?(\d{1,3})\)?(.*)", v.strip())
    if m:
        if m.group(2).strip():
            return m.group(2).strip()
        n = int(m.group(1))
        return ID3V1_GENRES[n] if n < len(ID3V1_GENRES) else ""
    return v


def _finish(d: dict) -> dict:
    out = {}
    for k in ("title", "artist", "album", "albumartist", "genre", "author", "subject",
              "created", "modified"):
        v = _clean(d.get(k))
        if v:
            out[k] = v
    for k, f in (("track", _num), ("disc", _num), ("year", _year), ("pages", _num)):
        v = f(d.get(k))
        if v:
            out[k] = v
    if "genre" in out:
        out["genre"] = _genre(out["genre"]) or out.pop("genre")
    return out


# ------------------------------------------------------------------ ID3 (MP3)
def _id3_text(data: bytes) -> str:
    if not data:
        return ""
    enc, body = data[0], data[1:]
    codec = {0: "latin-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}.get(enc)
    if codec is None:
        return ""
    s = body.decode(codec, "replace")
    return s.split("\x00")[0] if enc in (0, 3) else s.replace("\x00", "/").strip("/")


def _unsync(b: bytes) -> bytes:
    return b.replace(b"\xff\x00", b"\xff")


def _syncsafe(b: bytes) -> int:
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


ID3_MAP = {"TIT2": "title", "TPE1": "artist", "TALB": "album", "TPE2": "albumartist",
           "TRCK": "track", "TPOS": "disc", "TYER": "year", "TDRC": "year",
           "TORY": "year", "TCON": "genre",
           "TT2": "title", "TP1": "artist", "TAL": "album", "TP2": "albumartist",
           "TRK": "track", "TPA": "disc", "TYE": "year", "TCO": "genre"}


def id3v2(buf: bytes) -> dict:
    if len(buf) < 10 or buf[:3] != b"ID3":
        return {}
    ver, flags = buf[3], buf[5]
    size = _syncsafe(buf[6:10])
    tag = buf[10:10 + size]
    if flags & 0x80 and ver < 4:
        tag = _unsync(tag)
    pos = 0
    if flags & 0x40:                                    # cabecera extendida
        ext = _syncsafe(tag[:4]) if ver == 4 else struct.unpack(">I", tag[:4])[0] + 4
        pos = ext
    out = {}
    idlen, hdr = (3, 6) if ver == 2 else (4, 10)
    while pos + hdr <= len(tag):
        fid = tag[pos:pos + idlen]
        if not fid.strip(b"\0") or not fid.isalnum():
            break
        if ver == 2:
            fsize = int.from_bytes(tag[pos + 3:pos + 6], "big")
            fflags = 0
        else:
            raw = tag[pos + 4:pos + 8]
            fsize = _syncsafe(raw) if ver == 4 else struct.unpack(">I", raw)[0]
            fflags = struct.unpack(">H", tag[pos + 8:pos + 10])[0]
        data = tag[pos + hdr:pos + hdr + fsize]
        pos += hdr + fsize
        key = ID3_MAP.get(fid.decode("latin-1"))
        if not key or key in out and key != "year":
            continue
        if ver == 4 and fflags & 0x0002:                # desincronizado
            data = _unsync(data)
        if fflags & (0x0008 | 0x0004 if ver == 4 else 0x0080 | 0x0040):
            continue                                    # comprimido o cifrado
        if ver == 4 and fflags & 0x0001:                # indicador de longitud
            data = data[4:]
        val = _id3_text(data)
        if val and key not in out:
            out[key] = val
    return out


def id3v1(tail: bytes) -> dict:
    if len(tail) < 128 or tail[-128:-125] != b"TAG":
        return {}
    t = tail[-128:]

    def s(a, b):
        return t[a:b].split(b"\0")[0].decode("latin-1", "replace").strip()
    out = {"title": s(3, 33), "artist": s(33, 63), "album": s(63, 93), "year": s(93, 97)}
    if t[125] == 0 and t[126]:
        out["track"] = str(t[126])
    if t[127] < len(ID3V1_GENRES):
        out["genre"] = ID3V1_GENRES[t[127]]
    return {k: v for k, v in out.items() if v}


# ------------------------------------------------------------------ Vorbis
VORBIS_MAP = {"title": "title", "artist": "artist", "album": "album",
              "albumartist": "albumartist", "album artist": "albumartist",
              "tracknumber": "track", "discnumber": "disc", "date": "year",
              "year": "year", "genre": "genre"}


def vorbis_comments(b: bytes) -> dict:
    out = {}
    vlen = struct.unpack("<I", b[:4])[0]
    pos = 4 + vlen
    n = struct.unpack("<I", b[pos:pos + 4])[0]
    pos += 4
    for _ in range(min(n, 1000)):
        ln = struct.unpack("<I", b[pos:pos + 4])[0]
        c = b[pos + 4:pos + 4 + ln].decode("utf-8", "replace")
        pos += 4 + ln
        if "=" in c:
            k, v = c.split("=", 1)
            key = VORBIS_MAP.get(k.strip().lower())
            if key and key not in out and v.strip():
                out[key] = v
    return out


def flac(f) -> dict:
    if f.read(4) != b"fLaC":
        return {}
    while True:
        h = f.read(4)
        if len(h) < 4:
            return {}
        last, typ, ln = h[0] & 0x80, h[0] & 0x7F, int.from_bytes(h[1:], "big")
        if typ == 4:
            return vorbis_comments(f.read(ln))
        if last:
            return {}
        f.seek(ln, 1)


def ogg(f) -> dict:
    """Junta los paquetes de las primeras páginas Ogg y lee el de comentarios."""
    packets, cur = [], b""
    for _ in range(64):
        h = f.read(27)
        if len(h) < 27 or h[:4] != b"OggS":
            break
        segs = f.read(h[26])
        for s in segs:
            cur += f.read(s)
            if s < 255:
                packets.append(cur)
                cur = b""
        if len(packets) >= 2:
            break
    for p in packets[1:2]:
        if p.startswith(b"\x03vorbis"):
            return vorbis_comments(p[7:])
        if p.startswith(b"OpusTags"):
            return vorbis_comments(p[8:])
    return {}


# ------------------------------------------------------------------ M4A
M4A_MAP = {b"\xa9nam": "title", b"\xa9ART": "artist", b"\xa9alb": "album",
           b"aART": "albumartist", b"\xa9day": "year", b"\xa9gen": "genre",
           b"trkn": "track", b"disk": "disc", b"gnre": "genre"}


def _atoms(f, end):
    while f.tell() + 8 <= end:
        pos = f.tell()
        size, typ = struct.unpack(">I4s", f.read(8))
        hdr = 8
        if size == 1:
            size, hdr = struct.unpack(">Q", f.read(8))[0], 16
        elif size == 0:
            size = end - pos
        if size < hdr:
            return
        yield typ, pos + hdr, pos + size
        f.seek(pos + size)


def m4a(f) -> dict:
    end = f.seek(0, 2)
    f.seek(0)

    def find(path, start, stop):
        f.seek(start)
        for typ, s, e in _atoms(f, stop):
            if typ == path[0]:
                if len(path) == 1:
                    return s, e
                if typ == b"meta":
                    s += 4                              # versión y flags
                return find(path[1:], s, e)
        return None

    ilst = find([b"moov", b"udta", b"meta", b"ilst"], 0, end)
    if not ilst:
        return {}
    out = {}
    f.seek(ilst[0])
    items = list(_atoms(f, ilst[1]))
    for typ, s, e in items:
        key = M4A_MAP.get(typ)
        if not key:
            continue
        f.seek(s)
        for t2, s2, e2 in _atoms(f, e):
            if t2 != b"data":
                continue
            f.seek(s2)
            body = f.read(e2 - s2)
            dtype, val = int.from_bytes(body[1:4], "big"), body[8:]
            if typ in (b"trkn", b"disk") and len(val) >= 4:
                out[key] = str(struct.unpack(">H", val[2:4])[0])
            elif typ == b"gnre" and len(val) >= 2:
                n = struct.unpack(">H", val[:2])[0] - 1
                if 0 <= n < len(ID3V1_GENRES):
                    out.setdefault(key, ID3V1_GENRES[n])
            elif dtype == 1:
                out.setdefault(key, val.decode("utf-8", "replace"))
            break
    return out


def audio_tags(p: Path) -> dict:
    ext = p.suffix.lower()
    with open(p, "rb") as f:
        if ext == ".flac":
            return _finish(flac(f))
        if ext in (".ogg", ".oga", ".opus"):
            return _finish(ogg(f))
        if ext in (".m4a", ".m4b", ".alac"):
            return _finish(m4a(f))
        head = f.read(10)
        tags = {}
        if head[:3] == b"ID3":
            f.seek(0)
            size = _syncsafe(head[6:10]) + 10
            tags = id3v2(f.read(min(size, 16 * 1024 * 1024)))
        size = f.seek(0, 2)
        if size >= 128:
            f.seek(size - 128)
            for k, v in id3v1(f.read(128)).items():
                tags.setdefault(k, v)
        return _finish(tags)


# ------------------------------------------------------------------ documentos
def _xml(z: zipfile.ZipFile, name: str):
    try:
        info = z.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_XML:
        return None
    try:
        return ET.fromstring(z.read(info))
    except ET.ParseError:
        return None


def _text(root, *tags):
    for t in tags:
        el = root.find(".//" + t)
        if el is not None and (el.text or "").strip():
            return el.text
    return ""


DC = "{http://purl.org/dc/elements/1.1/}"
DCT = "{http://purl.org/dc/terms/}"
ODF_META = "{urn:oasis:names:tc:opendocument:xmlns:meta:1.0}"
OPF = "{http://www.idpf.org/2007/opf}"
CONT = "{urn:oasis:names:tc:opendocument:xmlns:container}"


def doc_meta(p: Path) -> dict:
    ext = p.suffix.lower()
    with zipfile.ZipFile(p) as z:
        if ext in (".docx", ".xlsx", ".pptx"):
            core = _xml(z, "docProps/core.xml")
            out = {}
            if core is not None:
                out = {"title": _text(core, DC + "title"),
                       "author": _text(core, DC + "creator"),
                       "subject": _text(core, DC + "subject"),
                       "created": _text(core, DCT + "created")[:16].replace("T", " "),
                       "modified": _text(core, DCT + "modified")[:16].replace("T", " ")}
            app = _xml(z, "docProps/app.xml")
            if app is not None:
                ns = "{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}"
                out["pages"] = _text(app, ns + "Pages", ns + "Slides")
            return _finish(out)
        if ext in (".odt", ".ods", ".odp"):
            m = _xml(z, "meta.xml")
            if m is None:
                return {}
            stats = m.find(".//" + ODF_META + "document-statistic")
            return _finish({
                "title": _text(m, DC + "title"),
                "author": _text(m, ODF_META + "initial-creator", DC + "creator"),
                "subject": _text(m, DC + "subject"),
                "created": _text(m, ODF_META + "creation-date")[:16].replace("T", " "),
                "modified": _text(m, DC + "date")[:16].replace("T", " "),
                "pages": stats.get(ODF_META + "page-count") if stats is not None else ""})
        if ext == ".epub":
            c = _xml(z, "META-INF/container.xml")
            rf = c.find(".//" + CONT + "rootfile") if c is not None else None
            opf = _xml(z, rf.get("full-path", "")) if rf is not None else None
            if opf is None:
                return {}
            return _finish({"title": _text(opf, DC + "title"),
                            "author": _text(opf, DC + "creator"),
                            "subject": _text(opf, DC + "subject"),
                            "created": _text(opf, DC + "date")[:10]})
    return {}


def kind(p: Path) -> str:
    ext = p.suffix.lower()
    if ext in AUDIO_EXTS:
        return "audio"
    if ext == ".pdf":
        return "pdf"
    if ext in DOC_EXTS:
        return "documento"
    return ""


def tags(p: Path) -> dict:
    """Metadatos de música o documento (no PDF); {} si no tiene o no se entiende."""
    k = kind(p)
    try:
        if k == "audio":
            return audio_tags(p)
        if k == "documento":
            return doc_meta(p)
    except (OSError, struct.error, ValueError, IndexError, zipfile.BadZipFile,
            UnicodeDecodeError, OverflowError, KeyError, RuntimeError):
        return {}
    return {}
