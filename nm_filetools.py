"""
Herramientas de archivos del asistente.

- Lectura libre dentro de las carpetas permitidas.
- Escritura solo como PROPUESTA: se acumula en un plan que el usuario revisa.
- Aplicar el plan registra cada operación para poder deshacerla.
- Papelera según la especificación freedesktop (recuperable desde Nemo).
"""
import difflib
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from collections import Counter

from nm_common import DATA_DIR, human_size

UNDO_PATH = DATA_DIR / "undo.json"
BACKUP_DIR = DATA_DIR / "backups"
MAX_LIST = 150                  # entradas que se muestran; los totales son siempre reales
MAX_SCAN = 50000
MAX_TEXT_BYTES = 2_000_000      # tamaño máximo para abrir/editar como texto
MAX_READ_CHARS = 12000          # lo que se le pasa al modelo de una vez
MAX_UNDO_BATCHES = 20


class ToolError(Exception):
    pass


def short(p) -> str:
    """Ruta legible: /home/poll/x -> ~/x"""
    s = str(p)
    home = str(Path.home())
    return "~" + s[len(home):] if s == home or s.startswith(home + "/") else s


def read_text(p: Path) -> tuple[str, str]:
    """(texto, codificación). Lanza ToolError si no es texto o es demasiado grande."""
    if not p.is_file():
        raise ToolError(f"No es un archivo: {short(p)}")
    size = p.stat().st_size
    if size > MAX_TEXT_BYTES:
        raise ToolError(f"Demasiado grande para abrirlo como texto ({size // 1024} KB).")
    data = p.read_bytes()
    if b"\0" in data[:8192]:
        raise ToolError("Parece un archivo binario, no de texto.")
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1"


def encode_text(text: str, encoding: str) -> bytes:
    try:
        return text.encode(encoding)
    except UnicodeEncodeError:
        return text.encode("utf-8")


def _int(v, name: str) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        raise ToolError(f"{name} debe ser un número entero (recibido: {v!r}).") from None


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def diff_stats(a: str, b: str) -> tuple[int, int]:
    added = removed = 0
    for line in difflib.unified_diff(a.splitlines(), b.splitlines(), lineterm="", n=0):
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return added, removed


def unified_diff(a: str, b: str, name: str, context=3) -> str:
    return "".join(difflib.unified_diff(a.splitlines(True), b.splitlines(True),
                                        fromfile=f"{name} (actual)",
                                        tofile=f"{name} (propuesto)", n=context))


def within(p: Path, roots) -> bool:
    return any(p == r or r in p.parents for r in roots)


def real_dir(p: Path) -> bool:
    """Carpeta de verdad (no un enlace a una carpeta)."""
    return p.is_dir() and not p.is_symlink()


def canonical(p: Path) -> Path:
    """Padre canónico + nombre (sin seguir el último componente)."""
    return Path(os.path.realpath(p.parent)) / p.name


def atomic_write(p: Path, data: bytes):
    tmp = p.with_name(f".{p.name}.nm-tmp")
    tmp.write_bytes(data)
    try:
        shutil.copymode(p, tmp)
    except OSError:
        pass
    os.replace(tmp, p)


# ===================================================================== tools
class FileTools:
    def __init__(self, roots: list[str]):
        self.roots = [Path(os.path.realpath(os.path.expanduser(r))) for r in roots]
        self.plan: list[dict] = []
        self.lock = threading.Lock()
        self._next_id = 1

    # ------------------------------------------------------------ rutas
    def resolve(self, path: str, must_exist=True, follow=True) -> Path:
        """Ruta canónica dentro de las raíces.

        follow=False canonicaliza solo la carpeta padre y conserva el último
        componente: si es un enlace simbólico, se opera sobre el ENLACE y no sobre
        su destino (renombrar, mover o mandar a la papelera un enlace)."""
        if not isinstance(path, str) or not path:
            raise ToolError("Ruta vacía o no válida.")
        p = Path(os.path.expanduser(path))
        if not p.is_absolute():
            if len(self.roots) == 1:
                p = self.roots[0] / p
            else:
                raise ToolError("Usa rutas absolutas (hay varias carpetas permitidas).")
        p = Path(os.path.abspath(p))
        if follow or p.name in ("", ".", ".."):
            p = Path(os.path.realpath(p))
        else:
            p = Path(os.path.realpath(p.parent)) / p.name
        if not within(p, self.roots):
            raise ToolError(f"Fuera de las carpetas permitidas: {short(p)}")
        if must_exist and not os.path.lexists(p):
            raise ToolError(f"No existe: {short(p)}")
        return p

    def _check_not_root(self, p: Path):
        if p in self.roots:
            raise ToolError("No se puede modificar una carpeta raíz permitida.")

    # ---------------------------------------------------------- lectura
    @staticmethod
    def _hidden(rel: Path) -> bool:
        return any(part.startswith(".") for part in rel.parts) or rel.name.endswith(".part")

    def list_dir(self, path: str, pattern: str = "*", recursive: bool = False):
        d = self.resolve(path)
        if not d.is_dir():
            raise ToolError(f"No es una carpeta: {short(d)}")
        pat = (pattern or "*").lower()
        found = []
        for p in (d.rglob("*") if recursive else d.iterdir()):
            rel = p.relative_to(d)
            if self._hidden(rel) or not fnmatch.fnmatch(p.name.lower(), pat):
                continue
            found.append((p, rel))
            if len(found) >= MAX_SCAN:
                break
        found.sort(key=lambda x: str(x[1]).lower())
        n_files = n_dirs = 0
        by_ext = Counter()
        entries = []
        for p, rel in found:
            try:
                is_dir = p.is_dir()
                st = p.stat()
            except OSError:
                continue
            if is_dir:
                n_dirs += 1
            else:
                n_files += 1
                by_ext[p.suffix.lower() or "(sin extensión)"] += 1
            if len(entries) < MAX_LIST:
                date_s = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")
                entries.append(f"{rel}/" if is_dir else
                               f"{rel}  ({human_size(st.st_size)}, {date_s})")
        res = {"folder": str(d), "total_files": n_files, "total_folders": n_dirs,
               "files_by_extension": dict(by_ext.most_common(20)),
               "showing": len(entries), "entries": entries}
        if len(entries) < n_files + n_dirs:
            res["note"] = (f"Solo se muestran {len(entries)} de {n_files + n_dirs}. Los totales son "
                           "exactos. Filtra con pattern (p. ej. '*.py') para ver otros.")
        return res

    def file_info(self, path: str):
        p = self.resolve(path)
        st = p.stat()
        return {"path": str(p), "type": "dir" if p.is_dir() else "file",
                "size": human_size(st.st_size),
                "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                "extension": p.suffix.lower()}

    def search(self, path: str, pattern: str, max_results: int = 100):
        """Búsqueda recursiva sin distinguir mayúsculas. Sin comodines, busca 'contiene'."""
        d = self.resolve(path)
        pat = (pattern or "*").lower()
        if not any(c in pat for c in "*?["):
            pat = f"*{pat}*"
        sep = re.compile(r"[\s_\-.]+")
        # "nodal rig builder" también encuentra nodal_rig_builder, Nodal-Rig-Builder…
        pat_alt = sep.sub(" ", pat) if re.search(r"[\s_\-]", pat.strip("*")) else None
        matches, total = [], 0
        for root, dirs, files in os.walk(d):
            dirs[:] = [x for x in dirs if not x.startswith(".")]
            for name in dirs + files:
                low = name.lower()
                if fnmatch.fnmatch(low, pat) or (pat_alt and fnmatch.fnmatch(sep.sub(" ", low), pat_alt)):
                    total += 1
                    if len(matches) < int(max_results):
                        full = Path(root, name)
                        matches.append(str(full) + ("/" if full.is_dir() else ""))
            if total >= MAX_SCAN:
                break
        res = {"folder": str(d), "pattern": pat, "total_matches": total,
               "showing": len(matches), "matches": matches}
        if total > len(matches):
            res["note"] = f"Hay {total} coincidencias; solo se muestran {len(matches)}."
        return res

    # -------------------------------------------------------- propuestas
    def _planned_dirs(self):
        return {Path(e["dst"]) for e in self.plan if e["op"] == "mkdir"}

    def _planned_targets(self):
        return {Path(e["dst"]) for e in self.plan if e.get("dst")}

    def _planned_sources(self):
        return {Path(e["src"]) for e in self.plan if e.get("src")}

    def _add(self, op, src=None, dst=None):
        with self.lock:
            entry = {"id": self._next_id, "op": op,
                     "src": str(src) if src else None,
                     "dst": str(dst) if dst else None, "enabled": True}
            self._next_id += 1
            self.plan.append(entry)
            return entry

    def _validate_move(self, src: Path, dst: Path):
        self._check_not_root(src)
        if src in self._planned_sources():
            raise ToolError(f"{short(src)} ya tiene un cambio en el plan.")
        if os.path.lexists(dst) or dst in self._planned_targets():
            raise ToolError(f"Ya existe (o está planeado) un elemento en {short(dst)}")
        if not (dst.parent.is_dir() or dst.parent in self._planned_dirs()):
            raise ToolError(f"La carpeta destino no existe: {short(dst.parent)}. "
                            "Propón crearla antes con propose_mkdir.")
        if real_dir(src) and (dst == src or src in dst.parents):
            raise ToolError("No se puede mover una carpeta dentro de sí misma.")
        if not within(canonical(dst), self.roots):
            raise ToolError(f"Fuera de las carpetas permitidas: {short(dst)}")

    def propose_rename(self, path: str, new_name: str):
        src = self.resolve(path, follow=False)
        if not isinstance(new_name, str) or not new_name or "/" in new_name \
                or "\0" in new_name or new_name in (".", ".."):
            raise ToolError("new_name debe ser solo un nombre, sin '/'.")
        dst = src.with_name(new_name)
        if dst == src:
            raise ToolError("El nombre nuevo es igual al actual.")
        self._validate_move(src, dst)
        e = self._add("move", src, dst)
        return {"planned": True, "id": e["id"], "from": str(src), "to": str(dst)}

    def propose_move(self, path: str, dest_folder: str):
        src = self.resolve(path, follow=False)
        folder = self.resolve(dest_folder, must_exist=False)
        if not (folder.is_dir() or folder in self._planned_dirs()):
            raise ToolError(f"La carpeta destino no existe: {short(folder)}. "
                            "Propón crearla antes con propose_mkdir.")
        dst = folder / src.name
        self._validate_move(src, dst)
        e = self._add("move", src, dst)
        return {"planned": True, "id": e["id"], "from": str(src), "to": str(dst)}

    def propose_mkdir(self, path: str):
        p = self.resolve(path, must_exist=False)
        if p.exists():
            return {"planned": False, "note": f"Ya existe: {p}"}
        if p in self._planned_dirs():
            return {"planned": False, "note": "Ya estaba en el plan."}
        if not (p.parent.is_dir() or p.parent in self._planned_dirs()):
            raise ToolError(f"Crea primero la carpeta padre: {short(p.parent)}")
        e = self._add("mkdir", None, p)
        return {"planned": True, "id": e["id"], "create": str(p)}

    def propose_trash(self, path: str):
        src = self.resolve(path, follow=False)
        self._check_not_root(src)
        if src in self._planned_sources():
            raise ToolError(f"{short(src)} ya tiene un cambio en el plan.")
        e = self._add("trash", src, None)
        return {"planned": True, "id": e["id"], "trash": str(src)}

    def _pattern_files(self, folder: str, pattern: str):
        d = self.resolve(folder)
        if not d.is_dir():
            raise ToolError(f"No es una carpeta: {short(d)}")
        pat = (pattern or "*").lower()
        return d, sorted(p for p in d.iterdir()
                         if (p.is_file() or p.is_symlink()) and not real_dir(p)
                         and not p.name.startswith(".")
                         and fnmatch.fnmatch(p.name.lower(), pat))

    def propose_rename_pattern(self, folder: str, pattern: str, find: str, replace: str):
        d, files = self._pattern_files(folder, pattern)
        try:
            rx = re.compile(find)
        except re.error as e:
            raise ToolError(f"Regex no válida: {e}")
        ok, errors = [], []
        for p in files:
            try:
                new = rx.sub(replace, p.name)
            except (re.error, IndexError) as e:
                raise ToolError(f"replace no válido para esa regex: {e}")
            if new == p.name:
                continue
            try:
                ok.append(self.propose_rename(str(p), new))
            except ToolError as e:
                errors.append(f"{p.name}: {e}")
        return {"planned": len(ok), "examples": [f"{Path(r['from']).name} -> "
                                                f"{Path(r['to']).name}" for r in ok[:5]],
                "errors": errors[:10]}

    def propose_move_pattern(self, folder: str, pattern: str, dest_folder: str):
        d, files = self._pattern_files(folder, pattern)
        ok, errors = 0, []
        for p in files:
            try:
                self.propose_move(str(p), dest_folder)
                ok += 1
            except ToolError as e:
                errors.append(f"{p.name}: {e}")
        return {"planned": ok, "errors": errors[:10]}

    # ------------------------------------------------- leer / editar texto
    def read_file(self, path: str, start_line: int = 1, end_line: int | None = None,
                  line_numbers: bool = False):
        p = self.resolve(path)
        text, _ = read_text(p)
        lines = text.splitlines(keepends=True)
        total = len(lines)
        s = max(1, _int(start_line or 1, "start_line"))
        e = min(total, _int(end_line, "end_line")) if end_line else total
        if total and s > total:
            raise ToolError(f"El archivo solo tiene {total} líneas.")
        chunk = lines[s - 1:e]
        if line_numbers:
            body = "".join(f"{i:>5}| {line}" for i, line in enumerate(chunk, s))
        else:
            body = "".join(chunk)
        res = {"path": str(p), "total_lines": total, "start_line": s}
        if len(body) > MAX_READ_CHARS:
            body = body[:MAX_READ_CHARS]
            shown_end = s + body.count("\n") - 1
            res["note"] = (f"Recortado. Para seguir leyendo usa start_line={shown_end + 1}.")
        else:
            shown_end = e
        res["end_line"] = shown_end
        res["content"] = body
        if self._text_entry(p):
            res["plan_note"] = ("Hay ediciones propuestas pendientes para este archivo; "
                                "esto es el contenido actual en disco, sin ellas.")
        return res

    def _text_entry(self, p: Path):
        sp = str(p)
        return next((e for e in self.plan
                     if (e["op"] == "edit" and e["src"] == sp) or
                     (e["op"] == "create" and e["dst"] == sp)), None)

    def _edit_base(self, p: Path):
        """(entrada existente o None, texto base sobre el que editar)."""
        entry = self._text_entry(p)
        if entry:
            return entry, entry["new"]
        if any(e["src"] == str(p) and e["op"] in ("move", "trash") for e in self.plan):
            raise ToolError(f"{short(p)} ya tiene un movimiento o papelera en el plan.")
        text, _ = read_text(p)
        return None, text

    def _store_edit(self, p: Path, entry, base_new: str):
        if entry is None:
            orig, enc = read_text(p)
            if orig == base_new:
                raise ToolError("La edición no cambia nada.")
            entry = self._add("edit", p, None)
            entry.update(orig=orig, new=base_new, encoding=enc)
        else:
            entry["new"] = base_new
        before = entry["orig"] or ""
        a, r = diff_stats(before, entry["new"])
        diff = unified_diff(before, entry["new"], p.name, context=1)
        res = {"planned": True, "id": entry["id"], "path": str(p),
               "lines_added": a, "lines_removed": r,
               "diff": diff[:2000] + ("\n…" if len(diff) > 2000 else "")}
        enc = entry.get("encoding", "utf-8")
        try:
            entry["new"].encode(enc)
            entry.pop("encoding_change", None)
        except UnicodeEncodeError:
            entry["encoding_change"] = True
            res["note"] = (f"El archivo está en {enc} y el texto nuevo tiene caracteres que no "
                           "caben: al aplicar se guardará entero en UTF-8.")
        return res

    def propose_edit(self, path: str, old_text: str, new_text: str):
        p = self.resolve(path)
        entry, base = self._edit_base(p)
        if not isinstance(old_text, str) or not isinstance(new_text, str):
            raise ToolError("old_text y new_text deben ser texto.")
        if not old_text:
            raise ToolError("old_text vacío. Para archivos nuevos usa propose_create_file.")
        n = base.count(old_text)
        if n == 0:
            raise ToolError("No encuentro old_text exactamente en el archivo. Léelo con read_file "
                            "(sin line_numbers) y copia el texto exacto, con sus espacios.")
        if n > 1:
            raise ToolError(f"old_text aparece {n} veces; añade más líneas de contexto "
                            "para que sea único.")
        return self._store_edit(p, entry, base.replace(old_text, new_text, 1))

    def propose_replace_lines(self, path: str, start_line: int, end_line: int, new_text: str):
        p = self.resolve(path)
        entry, base = self._edit_base(p)
        lines = base.splitlines(keepends=True)
        s, e = _int(start_line, "start_line"), _int(end_line, "end_line")
        if not isinstance(new_text, str):
            raise ToolError("new_text debe ser texto.")
        if not (1 <= s <= e <= len(lines)):
            raise ToolError(f"Rango no válido: el archivo tiene {len(lines)} líneas.")
        if new_text and not new_text.endswith("\n") and lines[e - 1].endswith("\n"):
            new_text += "\n"
        new = "".join(lines[:s - 1]) + new_text + "".join(lines[e:])
        res = self._store_edit(p, entry, new)
        res["note"] = "Los números de línea posteriores pueden haber cambiado."
        return res

    def propose_create_file(self, path: str, content: str):
        if not isinstance(content, str):
            raise ToolError("content debe ser texto.")
        p = self.resolve(path, must_exist=False)
        if os.path.lexists(p) or p in self._planned_targets():
            raise ToolError(f"Ya existe {short(p)}. Para modificarlo usa propose_edit.")
        if not (p.parent.is_dir() or p.parent in self._planned_dirs()):
            raise ToolError(f"La carpeta no existe: {short(p.parent)}. Propón crearla con propose_mkdir.")
        entry = self._add("create", None, p)
        entry.update(orig=None, new=content, encoding="utf-8")
        return {"planned": True, "id": entry["id"], "create": str(p),
                "lines": len(content.splitlines())}

    def show_plan(self):
        out = []
        for e in self.plan:
            item = {"id": e["id"], "op": e["op"], "from": e["src"], "to": e["dst"]}
            if e["op"] in ("edit", "create"):
                item["lines_added"], item["lines_removed"] = diff_stats(e["orig"] or "", e["new"])
            out.append(item)
        return {"changes": out}

    def remove_from_plan(self, id: int):
        with self.lock:
            before = len(self.plan)
            self.plan = [e for e in self.plan if e["id"] != _int(id, "id")]
            return {"removed": before != len(self.plan)}

    # ------------------------------------------------------- despachador
    def call(self, name: str, args: dict):
        fn = TOOL_FUNCS.get(name)
        if fn is None:
            return {"error": f"Herramienta desconocida: {name}"}
        if not isinstance(args, dict):
            return {"error": "Los argumentos deben ser un objeto JSON."}
        try:
            return getattr(self, fn)(**args)
        except ToolError as e:
            return {"error": str(e)}
        except (TypeError, ValueError, re.error) as e:
            return {"error": f"Argumentos incorrectos: {e}"}
        except OSError as e:
            return {"error": f"Error del sistema: {e}"}
        except Exception as e:          # noqa: BLE001 — una herramienta nunca tumba al agente
            return {"error": f"Error interno en {name}: {type(e).__name__}: {e}"}


TOOL_FUNCS = {
    "list_dir": "list_dir", "file_info": "file_info", "search": "search",
    "propose_rename": "propose_rename", "propose_move": "propose_move",
    "propose_mkdir": "propose_mkdir", "propose_trash": "propose_trash",
    "propose_rename_pattern": "propose_rename_pattern",
    "propose_move_pattern": "propose_move_pattern",
    "show_plan": "show_plan", "remove_from_plan": "remove_from_plan",
    "read_file": "read_file", "propose_edit": "propose_edit",
    "propose_replace_lines": "propose_replace_lines",
    "propose_create_file": "propose_create_file",
}


def _fn(name, desc, props, required):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props, "required": required}}}


S = {"type": "string"}
TOOLS_SCHEMA = [
    _fn("list_dir", "List files and folders in a folder. Returns exact totals "
        "(total_files, files_by_extension) even when the list is truncated. Pattern is case-insensitive.",
        {"path": S, "pattern": {"type": "string", "description": "glob, default *"},
         "recursive": {"type": "boolean"}}, ["path"]),
    _fn("file_info", "Size, type and modification date of one file or folder.",
        {"path": S}, ["path"]),
    _fn("search", "Recursively find files/folders by name (case-insensitive). A pattern without "
        "wildcards means 'name contains'. Returns total_matches (exact).",
        {"path": S, "pattern": S}, ["path", "pattern"]),
    _fn("propose_rename", "Propose renaming one file/folder (same folder). Not executed until the user approves.",
        {"path": S, "new_name": {"type": "string", "description": "name only, no slashes"}},
        ["path", "new_name"]),
    _fn("propose_move", "Propose moving one file/folder into another folder.",
        {"path": S, "dest_folder": S}, ["path", "dest_folder"]),
    _fn("propose_mkdir", "Propose creating a folder. Needed before moving files into a new folder.",
        {"path": S}, ["path"]),
    _fn("propose_trash", "Propose sending a file/folder to the trash (recoverable).",
        {"path": S}, ["path"]),
    _fn("propose_rename_pattern",
        "Propose renaming many files at once: for files in folder matching the glob pattern, "
        "new name = re.sub(find, replace, old name). Prefer this for bulk renames.",
        {"folder": S, "pattern": S, "find": {"type": "string", "description": "Python regex"},
         "replace": S}, ["folder", "pattern", "find", "replace"]),
    _fn("propose_move_pattern",
        "Propose moving all files directly in folder matching the glob pattern "
        "(case-insensitive) into dest_folder.",
        {"folder": S, "pattern": S, "dest_folder": S}, ["folder", "pattern", "dest_folder"]),
    _fn("read_file",
        "Read a text file (code, scripts, txt, config...). Long files are returned in parts: "
        "use start_line/end_line to read more. line_numbers=true adds 'N| ' prefixes "
        "(never copy those prefixes into propose_edit).",
        {"path": S, "start_line": {"type": "integer"}, "end_line": {"type": "integer"},
         "line_numbers": {"type": "boolean"}}, ["path"]),
    _fn("propose_edit",
        "Propose replacing old_text with new_text in a text file. old_text must match the "
        "file exactly (including spaces/indentation) and appear only once. Several "
        "propose_edit calls on the same file accumulate.",
        {"path": S, "old_text": S, "new_text": S}, ["path", "old_text", "new_text"]),
    _fn("propose_replace_lines",
        "Propose replacing lines start_line..end_line (inclusive, 1-based) of a text file "
        "with new_text. Use read_file with line_numbers=true first.",
        {"path": S, "start_line": {"type": "integer"}, "end_line": {"type": "integer"},
         "new_text": S}, ["path", "start_line", "end_line", "new_text"]),
    _fn("propose_create_file", "Propose creating a new text file with the given content.",
        {"path": S, "content": S}, ["path", "content"]),
    _fn("show_plan", "Show the current list of proposed changes.", {}, []),
    _fn("remove_from_plan", "Remove one proposed change by id.",
        {"id": {"type": "integer"}}, ["id"]),
]


# ================================================================ papelera
def _trash_dirs():
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "Trash"
    return base, base / "files", base / "info"


def trash_path(p: Path):
    """Mueve p a la papelera. Devuelve (archivo_en_papelera, trashinfo) o None si usó gio."""
    base, files, info = _trash_dirs()
    files.mkdir(parents=True, exist_ok=True)
    info.mkdir(parents=True, exist_ok=True)
    if os.lstat(p).st_dev != os.stat(files).st_dev:
        # otra partición: que lo gestione gio (sin deshacer automático)
        try:
            subprocess.run(["gio", "trash", str(p)], check=True, capture_output=True)
        except subprocess.CalledProcessError as e:
            raise OSError(f"gio trash falló: {e.stderr.decode(errors='replace').strip()}")
        return None
    name, n = p.name, 1
    while os.path.lexists(files / name) or (info / f"{name}.trashinfo").exists():
        name = f"{p.stem}.{n}{p.suffix}"
        n += 1
    info_file = info / f"{name}.trashinfo"
    with open(info_file, "x", encoding="utf-8") as f:
        f.write("[Trash Info]\n"
                f"Path={quote(str(p), safe='/')}\n"
                f"DeletionDate={datetime.now().strftime('%Y-%m-%dT%H:%M:%S')}\n")
    try:
        os.rename(p, files / name)
    except OSError:
        info_file.unlink(missing_ok=True)
        raise
    return files / name, info_file


# ============================================================ aplicar/undo
def precheck_plan(entries: list[dict], roots) -> dict:
    """Valida de nuevo el plan justo antes de aplicarlo.

    Devuelve {id: motivo} con las entradas que NO deben ejecutarse:
    - alguna ruta ha quedado fuera de las carpetas activas (se desmarcó una carpeta);
    - el destino acabaría dentro de algo que también va a la papelera.
    """
    roots = [Path(os.path.realpath(r)) for r in roots]
    todo = [e for e in entries if e["enabled"]]
    trashed = [Path(e["src"]) for e in todo if e["op"] == "trash"]
    bad = {}
    for e in todo:
        paths = [Path(x) for x in (e.get("src"), e.get("dst")) if x]
        out = next((p for p in paths if not within(canonical(p), roots)), None)
        if out is not None:
            bad[e["id"]] = f"{short(out)} ya no está en una carpeta permitida activa"
            continue
        if e["op"] in ("move", "mkdir", "create"):
            dst = Path(e["dst"])
            t = next((t for t in trashed if t in dst.parents), None)
            if t is not None:
                bad[e["id"]] = f"el destino está dentro de {short(t)}, que va a la papelera"
        if e["op"] in ("move", "trash") and Path(e["src"]) in roots:
            bad[e["id"]] = "no se puede modificar una carpeta raíz permitida"
    return bad


def apply_plan(entries: list[dict], roots=None):
    """Ejecuta las entradas activas. Devuelve (hechas, errores). Registra el lote para deshacer.

    Si se pasa roots, cada entrada se valida de nuevo contra las carpetas activas."""
    todo = [e for e in entries if e["enabled"]]
    errors = []
    if roots is not None:
        bad = precheck_plan(entries, roots)
        for e in todo:
            if e["id"] in bad:
                errors.append(f"{e['op']} {short(e['src'] or e['dst'])}: {bad[e['id']]}")
        todo = [e for e in todo if e["id"] not in bad]
    # primero carpetas (de menos a más profundas), luego movimientos, luego papelera
    order = (sorted((e for e in todo if e["op"] == "mkdir"), key=lambda e: len(e["dst"])) +
             [e for e in todo if e["op"] in ("create", "edit")] +
             [e for e in todo if e["op"] == "move"] +
             [e for e in todo if e["op"] == "trash"])
    done_ops = []
    for e in order:
        try:
            if e["op"] == "mkdir":
                Path(e["dst"]).mkdir()
                done_ops.append({"op": "mkdir", "path": e["dst"]})
            elif e["op"] == "move":
                src, dst = Path(e["src"]), Path(e["dst"])
                if not os.path.lexists(src):
                    raise OSError(f"ya no existe {short(src)}")
                if os.path.lexists(dst):
                    raise OSError(f"ya existe {short(dst)}")
                shutil.move(str(src), str(dst))
                done_ops.append({"op": "move", "src": e["src"], "dst": e["dst"]})
            elif e["op"] == "create":
                p = Path(e["dst"])
                data = encode_text(e["new"], "utf-8")
                with open(p, "xb") as f:
                    f.write(data)
                done_ops.append({"op": "create", "path": e["dst"], "sha": sha(data)})
            elif e["op"] == "edit":
                p = Path(e["src"])
                try:
                    current, _ = read_text(p)
                except ToolError as ex:
                    raise OSError(str(ex))
                if current != e["orig"]:
                    raise OSError("el archivo ha cambiado desde que se propuso la edición")
                BACKUP_DIR.mkdir(parents=True, exist_ok=True)
                backup = BACKUP_DIR / f"{time.time_ns()}-{p.name}"
                backup.write_bytes(p.read_bytes())
                data = encode_text(e["new"], e.get("encoding", "utf-8"))
                atomic_write(p, data)
                done_ops.append({"op": "edit", "path": e["src"], "backup": str(backup),
                                 "sha": sha(data)})
            elif e["op"] == "trash":
                if not os.path.lexists(e["src"]):
                    raise OSError(f"ya no existe {short(e['src'])}")
                res = trash_path(Path(e["src"]))
                done_ops.append({"op": "trash", "src": e["src"],
                                 "trashed": str(res[0]) if res else None,
                                 "info": str(res[1]) if res else None})
        except OSError as ex:
            errors.append(f"{e['op']} {short(e['src'] or e['dst'])}: {ex}")
    if done_ops:
        batches = load_undo()
        batches.append({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "ops": done_ops})
        for old in batches[:-MAX_UNDO_BATCHES]:          # limpiar copias de lotes viejos
            for op in old["ops"]:
                if op.get("backup"):
                    Path(op["backup"]).unlink(missing_ok=True)
        save_undo(batches[-MAX_UNDO_BATCHES:])
    return done_ops, errors


def load_undo() -> list:
    try:
        return json.loads(UNDO_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def save_undo(batches: list):
    UNDO_PATH.parent.mkdir(parents=True, exist_ok=True)
    UNDO_PATH.write_text(json.dumps(batches, indent=1, ensure_ascii=False), encoding="utf-8")


def undo_last():
    """Revierte el último lote. Devuelve (revertidas, errores)."""
    batches = load_undo()
    if not batches:
        return 0, ["No hay nada que deshacer."]
    batch = batches.pop()
    n, errors = 0, []
    for op in reversed(batch["ops"]):
        try:
            if op["op"] == "move":
                if os.path.lexists(op["src"]):
                    raise OSError(f"el origen {short(op['src'])} vuelve a existir")
                if not os.path.lexists(op["dst"]):
                    raise OSError(f"{short(op['dst'])} ya no está ahí")
                shutil.move(op["dst"], op["src"])
            elif op["op"] == "mkdir":
                Path(op["path"]).rmdir()          # solo si quedó vacía
            elif op["op"] == "create":
                p = Path(op["path"])
                if p.exists() and sha(p.read_bytes()) != op["sha"]:
                    raise OSError(f"{short(p)} se modificó después; no lo borro")
                p.unlink(missing_ok=True)
            elif op["op"] == "edit":
                p = Path(op["path"])
                if not p.exists() or sha(p.read_bytes()) != op["sha"]:
                    raise OSError(f"{short(p)} se modificó después de aplicar; "
                                  f"copia original en {short(op['backup'])}")
                atomic_write(p, Path(op["backup"]).read_bytes())
                Path(op["backup"]).unlink(missing_ok=True)
            elif op["op"] == "trash":
                if not op.get("trashed"):
                    raise OSError("se envió con gio (otra partición): recupéralo desde la papelera")
                if os.path.lexists(op["src"]):
                    raise OSError(f"{short(op['src'])} ya existe")
                if not os.path.lexists(op["trashed"]):
                    raise OSError("ya no está en la papelera (¿se vació o se restauró?)")
                os.rename(op["trashed"], op["src"])
                Path(op["info"]).unlink(missing_ok=True)
            n += 1
        except OSError as ex:
            errors.append(f"{op['op']}: {ex}")
    save_undo(batches)
    return n, errors
