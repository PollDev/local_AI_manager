"""
Archivos duplicados por contenido: mismo tamaño → mismo hash del principio y del final →
mismo SHA-256 completo. Los enlaces duros (mismo inodo) cuentan como un solo archivo.
Sin Qt.
"""
import hashlib
import os
import re
import time
from pathlib import Path

CHUNK = 1024 * 1024
EDGE = 64 * 1024

# «foto (1).jpg», «foto - copia.jpg», «foto copy 2.jpg», «foto_copia.jpg»…
COPY_RX = re.compile(r"(\s*\(\d+\)|[\s_\-]*(copia|copy|kopie|copie)(\s*\(?\d+\)?)?)$", re.I)
KEEP_MODES = ("auto", "oldest", "newest", "first")


class Cancelled(Exception):
    pass


def _edges(p: Path, size: int) -> bytes:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        h.update(f.read(EDGE))
        if size > 2 * EDGE:
            f.seek(-EDGE, os.SEEK_END)
            h.update(f.read(EDGE))
    return h.digest()


def _full(p: Path, tick) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
            tick(len(chunk))
    return h.hexdigest()


def find(files: list[Path], min_size: int = 1, progress=None,
         cancelled=lambda: False) -> tuple[list[list[Path]], dict]:
    """Grupos de duplicados (cada uno ordenado por ruta; los grupos, de más a menos espacio
    repetido) y estadísticas {scanned, hashed_bytes, errors}."""
    by_size: dict[int, list[Path]] = {}
    seen_inodes = set()
    errors = []
    for p in files:
        try:
            st = p.lstat()
        except OSError as e:
            errors.append(f"{p.name}: {e.strerror or e}")
            continue
        if not os.path.isfile(p) or os.path.islink(p) or st.st_size < max(1, min_size):
            continue
        if (st.st_dev, st.st_ino) in seen_inodes:
            continue
        seen_inodes.add((st.st_dev, st.st_ino))
        by_size.setdefault(st.st_size, []).append(p)
    cands = {s: ps for s, ps in by_size.items() if len(ps) > 1}
    total = sum(s * len(ps) for s, ps in cands.items())
    done = [0]
    last = [time.monotonic()]

    def tick(n):
        done[0] += n
        if cancelled():
            raise Cancelled
        if progress and time.monotonic() - last[0] > 2:
            last[0] = time.monotonic()
            progress(f"Comparando archivos… {done[0] * 100 // max(total, 1)} %")

    groups = []
    for size, ps in cands.items():
        by_edge: dict[bytes, list[Path]] = {}
        for p in ps:
            try:
                by_edge.setdefault(_edges(p, size), []).append(p)
            except OSError as e:
                errors.append(f"{p.name}: {e.strerror or e}")
            tick(0)
        for same in by_edge.values():
            if len(same) < 2:
                continue
            if size <= 2 * EDGE:                    # el hash de los bordes ya es el archivo
                groups.append((size, sorted(same)))
                continue
            by_hash: dict[str, list[Path]] = {}
            for p in same:
                try:
                    by_hash.setdefault(_full(p, tick), []).append(p)
                except OSError as e:
                    errors.append(f"{p.name}: {e.strerror or e}")
            groups += [(size, sorted(g)) for g in by_hash.values() if len(g) > 1]
    groups.sort(key=lambda sg: (-sg[0] * (len(sg[1]) - 1), str(sg[1][0])))
    return [g for _s, g in groups], {"scanned": len(files), "hashed_bytes": done[0], "errors": errors}


def is_copy_name(p: Path) -> bool:
    return bool(COPY_RX.search(p.stem))


def pick_keep(group: list[Path], keep: str = "auto", keep_folder: Path | None = None) -> Path:
    """La copia que se conserva.

    auto: la que no parece una copia por el nombre («(1)», «copia», «copy»), luego la de
    nombre más corto y luego la más antigua. oldest / newest: por fecha de modificación.
    first: la primera por ruta. keep_folder: si alguna está dentro, se elige entre esas."""
    if keep not in KEEP_MODES:
        raise ValueError(f"keep debe ser uno de {', '.join(KEEP_MODES)}")
    pool = group
    if keep_folder is not None:
        inside = [p for p in group if keep_folder == p.parent or keep_folder in p.parents]
        pool = inside or group

    def mtime(p):
        try:
            return p.stat().st_mtime
        except OSError:
            return float("inf")

    if keep == "oldest":
        key = lambda p: (mtime(p), str(p))          # noqa: E731
    elif keep == "newest":
        key = lambda p: (-mtime(p), str(p))         # noqa: E731
    elif keep == "first":
        key = lambda p: str(p)                      # noqa: E731
    else:
        key = lambda p: (is_copy_name(p), len(p.name), mtime(p), str(p))   # noqa: E731
    return min(pool, key=key)


def signature(p: Path) -> list[int]:
    """[tamaño, mtime_ns]: para comprobar antes de aplicar que nada ha cambiado."""
    st = p.lstat()
    return [st.st_size, st.st_mtime_ns]
