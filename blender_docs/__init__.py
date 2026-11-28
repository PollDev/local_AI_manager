"""
Documentación de Blender incluida (referencia de la API de Python y manual), con el
buscador de Blender Lab MCP 1.0.3 (© 2026 Blender Authors, GPL-3.0-or-later).

Funciona sin Blender abierto y sin internet. Las respuestas se recortan para el
contexto de un modelo local (el servidor original admite hasta 32 KB por respuesta,
unos 10.000 tokens).
"""
import os

MAX_HITS = 6
MAX_HIT_CHARS = 700
MAX_CONTENT_CHARS = 7000
MAX_EXAMPLES = 2
MAX_EXAMPLE_CHARS = 1500
MAX_LIST = 80


class DocsError(Exception):
    pass


def available() -> str | None:
    """None si todo está bien; si no, el motivo."""
    try:
        import docutils  # noqa: F401
    except ImportError:
        return "Falta docutils en el entorno de la app (vuelve a ejecutar install.sh)."
    from .rst_parse_docs import data_dir
    if not os.path.isdir(os.path.join(data_dir(), "api")):
        return "No está la documentación de Blender en la instalación."
    return None


def _cut(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n].rstrip() + f"\n… (recortado, {len(text)} caracteres)"


def search(query: str, scope: str = "api", index: int | None = None,
           max_results: int = MAX_HITS) -> dict:
    """Búsqueda de texto completo en la API (scope="api") o en el manual ("manual")."""
    if scope not in ("api", "manual"):
        raise DocsError("scope debe ser «api» o «manual».")
    if not isinstance(query, str) or not query.strip():
        raise DocsError("query vacía.")
    why = available()
    if why:
        raise DocsError(why)
    from .rst_doc_search import search as rst_search
    res = rst_search(query=query, scope=scope, max_results=max(1, min(max_results, 15)),
                     context=0, index=index)
    limit = MAX_CONTENT_CHARS if index is not None else MAX_HIT_CHARS
    hits = [{"index": h["index"], "path": h["path"], "section": h.get("breadcrumb", ""),
             "text": _cut(h["text"], limit), "score": round(h.get("score", 0), 2)}
            for h in res.get("hits", [])]
    out = {"scope": scope, "query": query, "hits": hits}
    if res.get("truncated"):
        out["note"] = "Hay más resultados: afina la búsqueda."
    if hits and index is None:
        out["tip"] = "Para leer un resultado entero, repite la búsqueda con su index."
    return out


def lookup(identifier: str) -> dict:
    """Documentación de un identificador (bpy.types.PoseBone, mathutils.Matrix.to_euler,
    bmesh.ops…). «*» lista los módulos; «X.*», los hijos de X."""
    if not isinstance(identifier, str) or not identifier.strip():
        raise DocsError("identifier vacío.")
    why = available()
    if why:
        raise DocsError(why)
    from .api_lookup import lookup as rst_lookup
    ident = identifier.strip()
    res = rst_lookup(ident)
    # bpy.types.X.attr: en el RST el atributo está dentro de «.. class:: X», así que
    # se busca como bpy.types.X.X.attr
    parent = res.get("parent", "")
    cls = parent.rsplit(".", 1)[-1]
    if res.get("kind") == "partial" and res.get("available") == [cls]:
        tail = ident[len(parent) + 1:]
        nested = rst_lookup(f"{parent}.{cls}.{tail}")
        if nested.get("found"):
            res = dict(nested, identifier=ident)
    if "content" in res:
        res["content"] = _cut(res["content"], MAX_CONTENT_CHARS)
    if res.get("examples"):
        res["examples"] = [{"path": e["path"], "content": _cut(e["content"], MAX_EXAMPLE_CHARS)}
                           for e in res["examples"][:MAX_EXAMPLES]]
    for key in ("submodules", "available", "suggestions"):
        if isinstance(res.get(key), list) and len(res[key]) > MAX_LIST:
            res[key + "_total"] = len(res[key])
            res[key] = res[key][:MAX_LIST]
    return res
