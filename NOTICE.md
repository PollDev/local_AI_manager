# Local AI Manager — licencia y componentes de terceros

Local AI Manager se distribuye con licencia **GNU General Public License v3.0 o
posterior** (GPL-3.0-or-later). El texto completo está en [`LICENSE`](LICENSE).

Si compartes la app (aunque sea gratis), la GPL pide que el código fuente esté
disponible para quien la reciba y que se mantenga esta misma licencia, también en las
versiones modificadas.

## Código de terceros incluido

### Blender Lab MCP 1.0.3 — © 2026 Blender Authors, GPL-3.0-or-later
<https://projects.blender.org/lab/blender_mcp>

- `blender_docs/data/api/` y `blender_docs/data/manual/`: referencia de la API de
  Python y manual de Blender en RST, tal como los incluye el servidor MCP.
- `blender_docs/rst_parse_docs.py` y `blender_docs/rst_doc_search.py`: copiados sin
  cambios, salvo la ruta de los datos y una importación relativa.
- `blender_docs/api_lookup.py`: adaptado de `tools/get_python_api_docs.py` (la misma
  lógica como función normal en lugar de herramienta MCP).
- `blender_bridge/__init__.py`: partes adaptadas del add-on (filtro de operadores y de
  `sys.exit`, salida duplicada a la consola, temporizador adaptativo, orden de terminal
  en segundo plano y elección de área para las capturas).

## Dependencias (se instalan aparte, no van incluidas)

- PySide6 (LGPL-3.0), docutils (dominio público / BSD / GPL según módulo),
  faster-whisper (MIT) y piper-tts (MIT), opcionales para la voz.
- llama.cpp (MIT) y los modelos GGUF se descargan desde sus fuentes; cada modelo tiene
  su propia licencia.
