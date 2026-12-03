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
    "vars": "lee las variables internas de un objeto o módulo",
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
# atributos que llevan, desde un módulo permitido, a otro que no lo está (fnmatch.os,
# typing.sys, enum.bltns…) o que sacan atributos por un nombre escrito como texto
ESCAPE_ATTRS = {
    "os", "sys", "posixpath", "posix", "builtins", "bltns", "inspect", "copyreg", "codecs",
    "io", "modules", "subprocess", "shutil", "importlib", "ctypes", "gc", "threading",
    "socket", "attrgetter", "methodcaller",
}
LATER_ATTRS = ("handlers", "timers", "msgbus", "driver_namespace")
RISKY_ATTRS["driver_namespace"] = "deja funciones que los drivers ejecutarán más tarde"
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

    # nombres que el script enlaza a módulos (import x, import x as y, from x import y)
    modules = {"bpy"}
    parents = {}                    # id(bpy.ops.wm) → «quit_blender» en bpy.ops.wm.quit_blender
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute):
            parents[id(node.value)] = node.attr
        if isinstance(node, ast.Import):
            modules.update(a.asname or a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.update(a.asname or a.name for a in node.names)

    def check_name(node, root: str, attr: str, label: str):
        """Atributo (o getattr con texto fijo) que sale de lo permitido."""
        if attr in ESCAPE_ATTRS:
            add(node, label, "lleva a un módulo fuera de bpy y de la lista segura")
        elif attr.startswith("_") and not attr.startswith("__") and root in modules:
            add(node, label, "parte interna de un módulo (puede llevar a os o sys)")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] not in ALLOWED_MODULES:
                    add(node, f"import {a.name}", "módulo fuera de bpy y de la lista segura")
                for part in a.name.split(".")[1:]:
                    if part in RISKY_ATTRS or part in BLOCKED_OP_MODULES:
                        add(node, f"import {a.name}", RISKY_ATTRS.get(part)
                            or BLOCKED_OP_MODULES[part])
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".")[0]
            if node.level or mod not in ALLOWED_MODULES:
                add(node, f"from {node.module or '.'} import …",
                    "módulo fuera de bpy y de la lista segura")
            else:
                for a in node.names:
                    if a.name in RISKY_ATTRS and (mod == "bpy" or a.name in LATER_ATTRS
                                                  or a.name == "execfile"):
                        add(node, f"from {node.module} import {a.name}", RISKY_ATTRS[a.name])
                    elif node.module == "bpy.ops" and a.name in BLOCKED_OP_MODULES:
                        add(node, f"from bpy.ops import {a.name}", BLOCKED_OP_MODULES[a.name])
                    elif a.name in ESCAPE_ATTRS or a.name.startswith("_"):
                        add(node, f"from {node.module} import {a.name}",
                            "lleva a un módulo fuera de bpy y de la lista segura")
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
            # bpy.ops.wm.x, y también w = bpy.ops.wm o «from bpy import ops» + ops.wm.x
            if len(chain) >= 2 and chain[-2] == "ops" and chain[-1] in BLOCKED_OP_MODULES \
                    and (len(chain) >= 3 or "ops" in modules):
                op = chain[-1] + ("." + parents[id(node)] if id(node) in parents else "")
                if op not in ALLOWED_OPS:
                    add(node, "bpy.ops." + op, BLOCKED_OP_MODULES[chain[-1]])
            check_name(node, chain[0], node.attr, ".".join(chain))
            if node.attr in RISKY_ATTRS and (chain[0] in ("bpy", "()") or node.attr in (
                    "use_module", "as_module", "save_render", "unpack", "pack")
                    or node.attr in LATER_ATTRS):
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
            else:
                obj = node.args[0]
                root = _chain(obj)[0] if isinstance(obj, (ast.Attribute, ast.Name)) else ""
                label = f"{node.func.id}(…, {name.value!r})"
                check_name(node, root, name.value, label)
                if name.value in RISKY_ATTRS and name.value in LATER_ATTRS + ("preferences",):
                    add(node, label, RISKY_ATTRS[name.value])
                elif name.value in BLOCKED_OP_MODULES and _chain(obj)[-1:] == ["ops"]:
                    add(node, label, BLOCKED_OP_MODULES[name.value])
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
