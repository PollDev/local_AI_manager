"""
PDF: texto por páginas y metadatos (título, autor, páginas…) con pypdf. Sin Qt.

Un PDF descargado puede estar mal formado a propósito (bucles, memoria), así que nunca se
abre dentro de la app: `run()` lanza este mismo archivo como proceso aparte, con límite de
memoria y de tiempo, y recibe el resultado en JSON.

    python -I nm_pdf.py text <pdf> <página inicial> <página final> <límite de caracteres>
    python -I nm_pdf.py meta <pdf> [<pdf>…]
    python -I nm_pdf.py render <pdf> <página inicial> <página final> <carpeta> <lado máximo>

`render` convierte páginas en imágenes (para leerlas con el modelo de visión). Usa
`pdftoppm` (poppler-utils) si está, que dibuja la página entera tal como se ve. Si no, saca
la imagen escaneada que lleva dentro cada página (JPEG o píxeles sin comprimir con Flate),
que es lo que tiene un PDF de escáner.
"""
import json
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

TIMEOUT = 60                      # s por llamada
RENDER_PAGE_TIMEOUT = 20          # s más por página al convertirlas en imágenes
MEM_LIMIT = 1536 * 1024 * 1024    # bytes de memoria virtual del proceso
MAX_PIXELS = 40_000_000           # imagen incrustada más grande que se acepta


class PdfError(Exception):
    pass


def available() -> bool:
    try:
        import pypdf  # noqa: F401
        return True
    except ImportError:
        return False


def run(args: list[str], timeout: int = TIMEOUT) -> dict:
    """Ejecuta este módulo aparte y devuelve su JSON (o PdfError)."""
    if not available():
        raise PdfError("Falta pypdf para leer PDF: vuelve a ejecutar install.sh "
                       "(o «pip install pypdf» en el entorno de la app).")
    try:
        r = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), *args],
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise PdfError(f"El PDF ha tardado más de {timeout} s en leerse; "
                       "prueba con menos páginas.") from None
    line = next((ln for ln in reversed(r.stdout.splitlines()) if ln.startswith("{")), "")
    if not line:
        err = (r.stderr.strip().splitlines() or ["sin salida"])[-1]
        if "MemoryError" in r.stderr:
            err = "el PDF necesita demasiada memoria"
        raise PdfError(f"No se pudo leer el PDF: {err}")
    out = json.loads(line)
    if out.get("error"):
        raise PdfError(out["error"])
    return out


def text(path: Path, start: int, end: int | None, budget: int) -> dict:
    """{pages, start, end, texts: [texto de cada página], cut, meta}."""
    return run(["text", str(path), str(start), str(end or 0), str(budget)])


def render(path: Path, start: int, end: int, outdir: Path, max_side: int) -> dict:
    """Páginas start..end como imágenes en outdir.

    {pages, start, end, files: {página: ruta}, skipped: {página: motivo}, engine}."""
    n = max(1, end - start + 1)
    out = run(["render", str(path), str(start), str(end), str(outdir), str(max_side)],
              timeout=TIMEOUT + RENDER_PAGE_TIMEOUT * n)
    out["files"] = {int(k): v for k, v in out.get("files", {}).items()}
    out["skipped"] = {int(k): v for k, v in out.get("skipped", {}).items()}
    return out


def meta(paths: list[Path]) -> dict[str, dict]:
    """{ruta: {title, author, subject, created, modified, pages} o {error}}."""
    out = {}
    for i in range(0, len(paths), 50):
        chunk = paths[i:i + 50]
        out.update(run(["meta", *map(str, chunk)], timeout=TIMEOUT + 2 * len(chunk))["files"])
    return out


# ------------------------------------------------------------ dentro del proceso
def _limit():
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (MEM_LIMIT, MEM_LIMIT))
        resource.setrlimit(resource.RLIMIT_CPU, (TIMEOUT, TIMEOUT + 5))
    except (ImportError, ValueError, OSError):
        pass


def _open(path: str):
    import logging
    import pypdf
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    reader = pypdf.PdfReader(path, strict=False)
    if reader.is_encrypted:
        try:
            ok = reader.decrypt("")
        except Exception:
            ok = 0
        if not ok:
            raise PdfError("El PDF está protegido con contraseña.")
    return reader


def _date(v) -> str:
    """D:20240503142210+02'00' → 2024-05-03 14:22."""
    s = str(v or "")
    if s.startswith("D:"):
        s = s[2:]
    if len(s) >= 8 and s[:8].isdigit():
        out = f"{s[:4]}-{s[4:6]}-{s[6:8]}"
        if len(s) >= 12 and s[8:12].isdigit():
            out += f" {s[8:10]}:{s[10:12]}"
        return out
    return ""


def _clean(v) -> str:
    s = str(v or "").replace("\x00", "").strip()
    return " ".join(s.split())[:300]


def _meta_of(reader) -> dict:
    info = {}
    try:
        info = reader.metadata or {}
    except Exception:
        pass
    get = (lambda k: info.get(k)) if hasattr(info, "get") else (lambda k: None)
    res = {"title": _clean(get("/Title")), "author": _clean(get("/Author")),
           "subject": _clean(get("/Subject")), "created": _date(get("/CreationDate")),
           "modified": _date(get("/ModDate"))}
    try:
        res["pages"] = len(reader.pages)
    except Exception:
        res["pages"] = 0
    return {k: v for k, v in res.items() if v}


def _cmd_text(path, start, end, budget):
    reader = _open(path)
    n = len(reader.pages)
    start = max(1, start)
    if n and start > n:
        raise PdfError(f"El PDF solo tiene {n} páginas.")
    end = min(n, end) if end else n
    texts, total, cut = [], 0, False
    for i in range(start - 1, end):
        try:
            t = reader.pages[i].extract_text() or ""
        except Exception as e:
            t = f"[no se pudo leer esta página: {type(e).__name__}]"
        t = t.replace("\x00", "")
        texts.append(t)
        total += len(t)
        if total >= budget and i + 1 < end:
            cut = True
            break
    return {"pages": n, "start": start, "end": start + len(texts) - 1, "texts": texts,
            "cut": cut, "meta": _meta_of(reader)}


def _cmd_meta(paths):
    files = {}
    for p in paths:
        try:
            files[p] = _meta_of(_open(p))
        except PdfError as e:
            files[p] = {"error": str(e)}
        except Exception as e:
            files[p] = {"error": f"PDF dañado o no válido ({type(e).__name__})"}
    return {"files": files}


def _png(path: Path, w: int, h: int, comps: int, bpc: int, raw: bytes, stride: int):
    """PNG mínimo (gris o RGB, 1 u 8 bits) sin dependencias."""
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    rows = b"".join(b"\0" + raw[i * stride:(i + 1) * stride] for i in range(h))
    ctype = 0 if comps == 1 else 2
    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, bpc, ctype, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def _components(cs) -> int:
    cs = cs.get_object() if hasattr(cs, "get_object") else cs
    if cs in ("/DeviceGray", "/CalGray", "/G"):
        return 1
    if cs in ("/DeviceRGB", "/CalRGB", "/RGB"):
        return 3
    if isinstance(cs, list) and cs and cs[0] == "/ICCBased":
        try:
            n = int(cs[1].get_object().get("/N", 0))
        except Exception:
            n = 0
        if n in (1, 3):
            return n
    return 0


def _page_image(page, outdir: Path, n: int) -> str:
    """La imagen más grande de la página (la del escáner), como archivo. Sin pdftoppm."""
    try:
        res = page.get("/Resources")
        res = res.get_object() if res is not None else {}
        xobjs = res.get("/XObject")
        xobjs = xobjs.get_object() if xobjs is not None else {}
    except Exception:
        xobjs = {}
    best, area = None, 0
    for ref in xobjs.values():
        try:
            x = ref.get_object()
            if x.get("/Subtype") != "/Image":
                continue
            a = int(x.get("/Width", 0)) * int(x.get("/Height", 0))
        except Exception:
            continue
        if a > area:
            best, area = x, a
    if best is None:
        raise PdfError("la página no lleva ninguna imagen (instala poppler-utils para "
                       "convertir páginas de cualquier tipo)")
    if area > MAX_PIXELS:
        raise PdfError("la imagen de la página es demasiado grande")
    filters = best.get("/Filter")
    filters = [] if filters is None else (
        [str(f) for f in filters] if isinstance(filters, list) else [str(filters)])
    if filters == ["/DCTDecode"]:
        out = outdir / f"p-{n}.jpg"
        out.write_bytes(best._data)                 # el JPEG tal cual va en el PDF
        return str(out)
    if filters in ([], ["/FlateDecode"]):
        w, h = int(best.get("/Width")), int(best.get("/Height"))
        bpc = int(best.get("/BitsPerComponent", 8))
        comps = _components(best.get("/ColorSpace"))
        if comps and (bpc == 8 or (bpc == 1 and comps == 1)):
            stride = (w * comps * bpc + 7) // 8
            raw = best.get_data()
            if len(raw) >= stride * h:
                decode = best.get("/Decode")
                if bpc == 1 and decode is not None and [float(v) for v in decode] == [1.0, 0.0]:
                    raw = bytes(b ^ 0xFF for b in raw[:stride * h])
                out = outdir / f"p-{n}.png"
                _png(out, w, h, comps, bpc, raw, stride)
                return str(out)
    raise PdfError(f"formato de imagen no compatible ({' '.join(filters) or 'sin comprimir'}); "
                   "instala poppler-utils (pdftoppm) para convertir esta página")


def _cmd_render(path, start, end, outdir, side):
    reader = _open(path)
    n = len(reader.pages)
    start = max(1, start)
    if not n or start > n:
        raise PdfError(f"El PDF solo tiene {n} páginas.")
    end = min(n, max(start, end))
    out = Path(outdir)
    files, skipped, engine = {}, {}, ""
    exe = shutil.which("pdftoppm")
    if exe:
        try:
            subprocess.run([exe, "-f", str(start), "-l", str(end), "-scale-to", str(side),
                            "-png", path, str(out / "p")], capture_output=True,
                           timeout=TIMEOUT + RENDER_PAGE_TIMEOUT * (end - start + 1))
        except (subprocess.TimeoutExpired, OSError):
            pass
        for f in out.glob("p-*.png"):
            try:
                page = int(f.stem.rsplit("-", 1)[1])
            except ValueError:
                continue
            if start <= page <= end:
                files[page] = str(f)
        if files:
            engine = "pdftoppm"
    for i in range(start, end + 1):
        if i in files:
            continue
        try:
            files[i] = _page_image(reader.pages[i - 1], out, i)
            engine = engine or "imágenes del PDF"
        except PdfError as e:
            skipped[i] = str(e)
        except Exception as e:
            skipped[i] = f"no se pudo sacar la imagen ({type(e).__name__})"
    return {"pages": n, "start": start, "end": end, "files": files, "skipped": skipped,
            "engine": engine}


def _main(argv):
    _limit()
    try:
        if argv[0] == "text":
            out = _cmd_text(argv[1], int(argv[2]), int(argv[3]), int(argv[4]))
        elif argv[0] == "meta":
            out = _cmd_meta(argv[1:])
        elif argv[0] == "render":
            out = _cmd_render(argv[1], int(argv[2]), int(argv[3]), argv[4], int(argv[5]))
        else:
            out = {"error": "orden desconocida"}
    except PdfError as e:
        out = {"error": str(e)}
    except MemoryError:
        out = {"error": "El PDF necesita demasiada memoria."}
    except Exception as e:
        out = {"error": f"PDF dañado o no válido ({type(e).__name__}: {e})"[:300]}
    sys.stdout.write("\n" + json.dumps(out, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    _main(sys.argv[1:])
