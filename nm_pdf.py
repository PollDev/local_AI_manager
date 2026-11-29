"""
PDF: texto por páginas y metadatos (título, autor, páginas…) con pypdf. Sin Qt.

Un PDF descargado puede estar mal formado a propósito (bucles, memoria), así que nunca se
abre dentro de la app: `run()` lanza este mismo archivo como proceso aparte, con límite de
memoria y de tiempo, y recibe el resultado en JSON.

    python -I nm_pdf.py text <pdf> <página inicial> <página final> <límite de caracteres>
    python -I nm_pdf.py meta <pdf> [<pdf>…]
"""
import json
import subprocess
import sys
from pathlib import Path

TIMEOUT = 60                      # s por llamada
MEM_LIMIT = 1536 * 1024 * 1024    # bytes de memoria virtual del proceso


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


def _main(argv):
    _limit()
    try:
        if argv[0] == "text":
            out = _cmd_text(argv[1], int(argv[2]), int(argv[3]), int(argv[4]))
        elif argv[0] == "meta":
            out = _cmd_meta(argv[1:])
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
