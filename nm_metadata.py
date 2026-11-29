"""
Fecha real de fotos y vídeos, sin dependencias: EXIF (JPEG, TIFF y RAW basados en TIFF,
PNG, WebP, HEIC/AVIF) y la cabecera `mvhd` de los vídeos MP4/MOV/3GP. Sin Qt.

La fecha de modificación del archivo suele ser la de la descarga o la copia, no la de la
foto: solo se usa si se pide (`use_mtime`).
"""
import os
import struct
from datetime import datetime, timedelta, timezone
from pathlib import Path

PHOTO_EXTS = {".jpg", ".jpeg", ".jpe", ".tif", ".tiff", ".png", ".webp", ".heic", ".heif",
              ".avif", ".dng", ".cr2", ".nef", ".arw", ".orf", ".rw2", ".pef", ".srw"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".3gp", ".3g2"}
TIFF_RAW = {".tif", ".tiff", ".dng", ".cr2", ".nef", ".arw", ".orf", ".rw2", ".pef", ".srw"}
HEAD = 2 * 1024 * 1024          # lo que se lee como mucho para buscar el EXIF

SRC_EXIF = "EXIF"
SRC_VIDEO = "vídeo"
SRC_MTIME = "modificación"

_TAG_DATETIME = 0x0132
_TAG_EXIF_IFD = 0x8769
_TAG_ORIGINAL = 0x9003
_TAG_DIGITIZED = 0x9004
_MP4_EPOCH = datetime(1904, 1, 1, tzinfo=timezone.utc)


def _plausible(dt: datetime | None) -> datetime | None:
    if dt is None or not (1980 <= dt.year <= datetime.now().year + 1):
        return None
    return dt


def _parse_exif_date(raw: bytes) -> datetime | None:
    s = raw.split(b"\0", 1)[0].decode("ascii", "replace").strip()
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M"):
        try:
            return _plausible(datetime.strptime(s[:19], fmt))
        except ValueError:
            continue
    return None


def tiff_date(buf: bytes) -> datetime | None:
    """Fecha de un bloque TIFF/EXIF: DateTimeOriginal, si no Digitized, si no DateTime."""
    if len(buf) < 8 or buf[:2] not in (b"II", b"MM"):
        return None
    e = "<" if buf[:2] == b"II" else ">"
    if struct.unpack(e + "H", buf[2:4])[0] != 42:
        return None

    def ifd(off: int) -> dict[int, bytes | int]:
        out = {}
        if off <= 0 or off + 2 > len(buf):
            return out
        n = struct.unpack(e + "H", buf[off:off + 2])[0]
        for i in range(min(n, 512)):
            p = off + 2 + 12 * i
            if p + 12 > len(buf):
                break
            tag, typ, count = struct.unpack(e + "HHI", buf[p:p + 8])
            if typ == 2:                                     # ASCII
                if count <= 4:
                    out[tag] = buf[p + 8:p + 8 + count]
                else:
                    vo = struct.unpack(e + "I", buf[p + 8:p + 12])[0]
                    out[tag] = buf[vo:vo + count]
            elif typ in (4, 13) and count == 1:             # LONG / IFD
                out[tag] = struct.unpack(e + "I", buf[p + 8:p + 12])[0]
        return out

    ifd0 = ifd(struct.unpack(e + "I", buf[4:8])[0])
    sub = ifd(ifd0[_TAG_EXIF_IFD]) if isinstance(ifd0.get(_TAG_EXIF_IFD), int) else {}
    for tags, tag in ((sub, _TAG_ORIGINAL), (sub, _TAG_DIGITIZED), (ifd0, _TAG_DATETIME)):
        v = tags.get(tag)
        if isinstance(v, bytes):
            dt = _parse_exif_date(v)
            if dt:
                return dt
    return None


def _from_exif_payload(data: bytes) -> datetime | None:
    if data.startswith(b"Exif\0\0"):
        data = data[6:]
    return tiff_date(data)


def _jpeg(f) -> datetime | None:
    if f.read(2) != b"\xff\xd8":
        return None
    while True:
        m = f.read(2)
        if len(m) < 2 or m[0] != 0xFF:
            return None
        if m[1] in (0xD9, 0xDA):                            # fin o comienzo de la imagen
            return None
        if 0xD0 <= m[1] <= 0xD7 or m[1] == 0x01:
            continue
        ln = struct.unpack(">H", f.read(2))[0]
        if ln < 2:
            return None
        if m[1] == 0xE1:
            seg = f.read(ln - 2)
            if seg.startswith(b"Exif\0\0"):
                dt = tiff_date(seg[6:])
                if dt:
                    return dt
        else:
            f.seek(ln - 2, os.SEEK_CUR)


def _png(f) -> datetime | None:
    if f.read(8) != b"\x89PNG\r\n\x1a\n":
        return None
    while True:
        h = f.read(8)
        if len(h) < 8:
            return None
        ln, typ = struct.unpack(">I4s", h)
        if typ == b"eXIf":
            return _from_exif_payload(f.read(ln))
        if typ in (b"IDAT", b"IEND"):
            return None
        f.seek(ln + 4, os.SEEK_CUR)


def _webp(f) -> datetime | None:
    h = f.read(12)
    if len(h) < 12 or h[:4] != b"RIFF" or h[8:12] != b"WEBP":
        return None
    while True:
        c = f.read(8)
        if len(c) < 8:
            return None
        typ, ln = c[:4], struct.unpack("<I", c[4:])[0]
        if typ == b"EXIF":
            return _from_exif_payload(f.read(ln))
        f.seek(ln + (ln & 1), os.SEEK_CUR)


def _search_exif(f) -> datetime | None:
    """HEIC/AVIF y otros contenedores: busca el bloque EXIF al principio del archivo."""
    data = f.read(HEAD)
    start = 0
    while True:
        i = data.find(b"Exif\0\0", start)
        if i < 0:
            return None
        dt = tiff_date(data[i + 6:])
        if dt:
            return dt
        start = i + 6


def _atoms(f, end: int):
    """(tipo, inicio del contenido, fin) de los átomos de un nivel de un MP4/MOV."""
    while f.tell() + 8 <= end:
        pos = f.tell()
        h = f.read(8)
        size, typ = struct.unpack(">I4s", h)
        hdr = 8
        if size == 1:
            size = struct.unpack(">Q", f.read(8))[0]
            hdr = 16
        elif size == 0:
            size = end - pos
        if size < hdr:
            return
        yield typ, pos + hdr, pos + size
        f.seek(pos + size)


def _video(f) -> datetime | None:
    end = f.seek(0, os.SEEK_END)
    f.seek(0)
    for typ, start, stop in _atoms(f, end):
        if typ != b"moov":
            continue
        f.seek(start)
        for t2, s2, _e2 in _atoms(f, stop):
            if t2 != b"mvhd":
                continue
            f.seek(s2)
            version = f.read(4)[0]
            secs = (struct.unpack(">Q", f.read(8))[0] if version == 1
                    else struct.unpack(">I", f.read(4))[0])
            if not secs:
                return None
            # mvhd va en UTC: se pasa a la hora local del equipo
            dt = (_MP4_EPOCH + timedelta(seconds=secs)).astimezone().replace(tzinfo=None)
            return _plausible(dt)
        return None
    return None


def media_date(p: Path) -> tuple[datetime | None, str]:
    """(fecha, origen) de una foto o un vídeo; (None, "") si no la lleva dentro."""
    ext = p.suffix.lower()
    if ext not in PHOTO_EXTS and ext not in VIDEO_EXTS:
        return None, ""
    try:
        with open(p, "rb") as f:
            if ext in VIDEO_EXTS:
                return (dt, SRC_VIDEO) if (dt := _video(f)) else (None, "")
            if ext in (".jpg", ".jpeg", ".jpe"):
                dt = _jpeg(f)
            elif ext in TIFF_RAW:
                dt = tiff_date(f.read(HEAD))
            elif ext == ".png":
                dt = _png(f)
            elif ext == ".webp":
                dt = _webp(f)
            else:
                dt = _search_exif(f)
    except (OSError, struct.error, ValueError, IndexError, OverflowError):
        return None, ""
    return (dt, SRC_EXIF) if dt else (None, "")


def file_date(p: Path, use_mtime: bool = False) -> tuple[datetime | None, str]:
    """Fecha de la foto o el vídeo y, si no tiene y se pide, la de modificación."""
    dt, src = media_date(p)
    if dt is None and use_mtime:
        try:
            return datetime.fromtimestamp(p.stat().st_mtime), SRC_MTIME
        except OSError:
            return None, ""
    return dt, src
