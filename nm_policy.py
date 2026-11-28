"""
Política «solo bpy» para los scripts de Blender del asistente. Sin Qt ni bpy.

analyze(code) devuelve los motivos por los que un script NO debe ejecutarse sin que el
usuario lo apruebe: imports fuera de la lista, funciones de Python que tocan el sistema
(open, exec, eval, __import__…), trucos de introspección (__subclasses__, __globals__…)
y partes de bpy que escriben archivos, cambian preferencias o dejan código para después.

Es un análisis del texto: ayuda a avisar y a decidir, pero se puede esquivar. Por eso
en el modo autónomo el puente vigila además lo que el script hace de verdad (audit
hooks) y Blender corre aislado.
"""
import ast

# módulos que un script de rigging puede importar sin preguntar
ALLOWED_MODULES = {
    "bpy", "bpy_extras", "mathutils", "bmesh", "gpu_extras",
    "math", "cmath", "random", "re", "itertools", "collections", "functools", "operator",
    "json", "copy", "string", "enum", "dataclasses", "typing", "statistics", "fractions",
    "decimal", "colorsys", "heapq", "bisect", "time", "datetime", "textwrap", "fnmatch",
    "numbers", "abc", "numpy", "difflib", "pprint",
}
BLOCKED_BUILTINS = {
    "open": "abre archivos del disco",
    "exec": "ejecuta código escrito como texto",
    "eval": "ejecuta código escrito como texto",
    "compile": "prepara código escrito como texto",
    "__import__": "importa módulos sin «import»",
    "globals": "accede a las variables globales del intérprete",
    "breakpoint": "congela Blender esperando un depurador",
    "help": "puede congelar Blender esperando en la terminal",
    "input": "congela Blender esperando en la terminal",
    "memoryview": "acceso a memoria en bruto",
}
SAFE_DUNDERS = {"__name__", "__doc__", "__init__", "__len__", "__iter__", "__contains__",
                "__repr__", "__str__", "__eq__", "__hash__", "__lt__"}
# operadores que salen de la escena (archivos, preferencias, otras ventanas, otro código)
BLOCKED_OP_MODULES = {
    "wm": "abre, guarda o cierra archivos, o toca la aplicación",
    "preferences": "cambia las preferencias o instala addons",
    "extensions": "instala o actualiza extensiones",
    "script": "ejecuta otros scripts",
    "text": "ejecuta o guarda bloques de texto",
    "file": "empaqueta, desempaqueta o cambia rutas de archivos",
    "render": "renderiza y puede escribir archivos (y tardar mucho)",
    "image": "guarda o empaqueta imágenes",
    "sound": "lee o escribe archivos de sonido",
    "screen": "toca la interfaz o hace capturas",
    "console": "ejecuta código en la consola",
    "export_scene": "escribe archivos", "export_mesh": "escribe archivos",
    "export_anim": "escribe archivos", "export_curve": "escribe archivos",
    "import_scene": "lee archivos del disco", "import_mesh": "lee archivos del disco",
    "import_anim": "lee archivos del disco", "import_curve": "lee archivos del disco",
}
ALLOWED_OPS = {"wm.redraw_timer"}   # no hay ninguno de wm que haga falta; se deja el hueco
# atributos de bpy que dejan código para después o escriben archivos
RISKY_ATTRS = {
    "preferences": "cambia las preferencias de Blender",
    "handlers": "deja código que se ejecutará más tarde (bpy.app.handlers)",
    "timers": "deja código que se ejecutará más tarde (bpy.app.timers)",
    "msgbus": "deja código que se ejecutará más tarde (bpy.msgbus)",
    "execfile": "ejecuta otro archivo de Python",
    "use_module": "hace que un bloque de texto se ejecute al abrir el archivo",
    "as_module": "ejecuta un bloque de texto como módulo",
    "save_render": "escribe imágenes en el disco",
    "unpack": "escribe archivos empaquetados en el disco",
    "pack": "cambia los archivos empaquetados",
}
RISKY_ASSIGN = {"filepath": "cambia una ruta de archivo (salida o imagen)",
                "filepath_raw": "cambia una ruta de archivo",
                "directory": "cambia una carpeta de salida"}


def _chain(node) -> list[str]:
    """bpy.ops.wm.save_mainfile → ['bpy', 'ops', 'wm', 'save_mainfile']."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    elif isinstance(node, ast.Call):
        parts.append("()")
    return parts[::-1]


def analyze(code: str) -> list[dict]:
    """Lista de {'line', 'what', 'why'}; vacía = el script solo usa bpy y Python inocuo."""
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [{"line": e.lineno or 0, "what": "sintaxis", "why": f"error de sintaxis: {e.msg}"}]
    found = []

    def add(node, what, why):
        found.append({"line": getattr(node, "lineno", 0), "what": what, "why": why})

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] not in ALLOWED_MODULES:
                    add(node, f"import {a.name}", "módulo fuera de bpy y de la lista segura")
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".")[0]
            if node.level or mod not in ALLOWED_MODULES:
                add(node, f"from {node.module or '.'} import …",
                    "módulo fuera de bpy y de la lista segura")
            elif node.module == "bpy.utils" and any(a.name == "execfile" for a in node.names):
                add(node, "execfile", RISKY_ATTRS["execfile"])
        elif isinstance(node, ast.Name):
            if node.id in BLOCKED_BUILTINS:
                add(node, node.id + "()", BLOCKED_BUILTINS[node.id])
            elif node.id.startswith("__") and node.id.endswith("__") and node.id not in SAFE_DUNDERS:
                add(node, node.id, "acceso interno del intérprete")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__") \
                    and node.attr not in SAFE_DUNDERS:
                add(node, "." + node.attr, "introspección que permite salir de bpy")
            chain = _chain(node)
            if len(chain) == 4 and chain[:2] == ["bpy", "ops"]:
                op = f"{chain[2]}.{chain[3]}"
                if chain[2] in BLOCKED_OP_MODULES and op not in ALLOWED_OPS:
                    add(node, f"bpy.ops.{op}", BLOCKED_OP_MODULES[chain[2]])
            if node.attr in RISKY_ATTRS and (chain[0] in ("bpy", "()") or node.attr in (
                    "use_module", "as_module", "save_render", "unpack", "pack")):
                add(node, ".".join(chain), RISKY_ATTRS[node.attr])
            if node.attr in ("write", "load") and len(chain) >= 2 and chain[-2] == "libraries":
                add(node, ".".join(chain), "lee o escribe archivos .blend")
            if node.attr in ("save", "save_as") and chain[0] != "bpy":
                add(node, ".".join(chain), "puede escribir archivos (imagen o texto)")
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                if isinstance(t, ast.Attribute) and t.attr in RISKY_ASSIGN:
                    add(node, ".".join(_chain(t)) + " = …", RISKY_ASSIGN[t.attr])
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id in ("getattr", "setattr", "delattr", "hasattr") \
                and len(node.args) >= 2:
            name = node.args[1]
            if not (isinstance(name, ast.Constant) and isinstance(name.value, str)):
                add(node, f"{node.func.id}(…, <texto variable>)",
                    "acceso a atributos por un nombre calculado (puede esquivar el análisis)")
            elif name.value.startswith("__"):
                add(node, f"{node.func.id}(…, {name.value!r})", "introspección que permite salir de bpy")
    # sin repetir el mismo aviso en la misma línea
    seen, out = set(), []
    for f in sorted(found, key=lambda f: f["line"]):
        k = (f["line"], f["what"])
        if k not in seen:
            seen.add(k)
            out.append(f)
    return out


def describe(findings: list[dict], limit: int = 8) -> str:
    lines = [f"línea {f['line']}: {f['what']} — {f['why']}" for f in findings[:limit]]
    if len(findings) > limit:
        lines.append(f"… y {len(findings) - limit} más")
    return "\n".join(lines)
