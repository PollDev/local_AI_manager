# Nemotron Manager

Aplicación de escritorio para Linux (PySide6/Qt) que gestiona un modelo de lenguaje local (pensada para **NVIDIA Nemotron**, compatible con **Qwen** y cualquier GGUF) ejecutado **en local y sin internet** con `llama.cpp`, y que incluye un **asistente** capaz de organizar, leer y editar archivos del PC. Siempre propone los cambios y el usuario los aprueba antes de aplicarlos. También admite **conversación por voz** (pulsar para hablar).

Internet solo hace falta para la instalación y para descargar el motor y los modelos. Después todo funciona sin conexión.

---

## Índice

1. [Objetivo](#objetivo)
2. [Funcionalidades](#funcionalidades)
3. [Arquitectura](#arquitectura)
4. [Instalación](#instalación)
5. [Uso](#uso)
6. [Rutas y archivos](#rutas-y-archivos)
7. [Decisiones de diseño](#decisiones-de-diseño)
8. [Hardware y modelos](#hardware-y-modelos) (y [muestreo por modelo](#muestreo-por-modelo))
9. [Problemas encontrados y soluciones](#problemas-encontrados-y-soluciones)
10. [Estado de las pruebas](#estado-de-las-pruebas)
11. [Cambios](#cambios)
12. [Hoja de ruta](#hoja-de-ruta)

---

## Objetivo

Tener un asistente de IA propio, privado y local que:

- funcione sin conexión una vez instalado;
- reordene, renombre, mueva y mande a la papelera archivos;
- lea y edite archivos de texto (código, scripts, notas, configuración);
- no haga nunca cambios sin que el usuario los revise;
- se pueda usar hablando y escuchando.

## Funcionalidades

### Pestaña Servidor
- Arranca y para `llama-server` (llama.cpp) como proceso hijo de la app: no queda nada en segundo plano al cerrarla.
- Selección de modelo `.gguf` desde la carpeta de modelos (detecta modelos partidos e ignora `mmproj`).
- **Perfiles** (Torre, Portátil…) con modelo, capas en GPU, contexto, puerto y razonamiento. Se elige el perfil automáticamente por `hostname`.
- Capas en GPU con opción **Auto**: llama.cpp las ajusta según la VRAM libre.
- Estado del servidor (Parado / Cargando / Listo / Error), consultando `/health`.
- Monitor de **VRAM** con `nvidia-smi`.
- Log plegable de `llama-server` y aviso específico cuando falta VRAM.
- **Args extra por modelo**: cada modelo recuerda los suyos (p. ej. `--temp 0.15 --top-p 1` para Ministral, `--n-cpu-moe 30` para un MoE); al cambiar de modelo se cargan solos. Dejarlos vacíos los olvida.
- Línea **Muestreo**: muestra los parámetros que enviará el asistente según el modelo elegido y el razonamiento (ver [Muestreo por modelo](#muestreo-por-modelo)).
- Botones para abrir el chat web de llama.cpp y copiar la URL de la API.
- **Instancia única**: si se abre otra vez, se trae al frente la ventana existente.
- Aviso antes de arrancar si los argumentos extra incluyen `--host` (la API, que no tiene contraseña, quedaría accesible desde la red).

### Ventana Descargas
- **Motor llama.cpp**: descarga los binarios oficiales de `ggml-org/llama.cpp` en GitHub.
  - Variantes: CUDA 12, CUDA 13, Vulkan y CPU. En modo automático elige según la versión del driver (≥ 570 → CUDA 12).
  - Recorre las 30 releases más recientes y usa la primera que tenga binarios de la variante elegida.
  - Descarga también las librerías CUDA que corresponden al binario (`cudart-*`), así que no hace falta el toolkit de CUDA ni `sudo`.
  - **Extracción segura** con `tarfile` (filtro `data`): se rechazan rutas absolutas, `..`, enlaces que salen de la carpeta y archivos especiales.
  - Comprueba que el binario arranca (`llama-server --version`) antes de darlo por instalado. Si no arranca, se borra lo nuevo y **el motor anterior sigue activo**.
  - **Se conserva la versión anterior** y el botón «Usar anterior» vuelve a ella. Reinstalar la misma versión no pisa la carpeta en uso.
- **Modelos de texto**: catálogo de Nemotron y Qwen con tamaño real (consultado en la API de la fuente) y recomendación según la VRAM de la GPU (solo entre los Nemotron).
- **Fuentes**: Hugging Face y **ModelScope**. Si un modelo está en las dos, un desplegable por fila permite elegir de dónde bajarlo; la elección se recuerda.
- **Procedencia** visible en cada fila: *oficial* (lo publica quien creó el modelo, p. ej. `Qwen/…` o `nvidia/…`), *llama.cpp* (`ggml-org`) o *comunidad* (unsloth, bartowski…). Botón ↗ para abrir la página del repositorio.
- **Comparación entre fuentes**: si el mismo archivo tiene un SHA-256 distinto en Hugging Face y en ModelScope, se avisa antes de descargar (puede ser una actualización a medias o un archivo modificado).
- **Añadir otro repo**: `usuario/repo` o su URL de Hugging Face / ModelScope (la URL decide la fuente). La app consulta el repo y muestra una **lista de sus cuantizaciones** con el tamaño y si caben en la GPU (Q4_K_M marcada de entrada; el `mmproj` no aparece). Si una fila se queda sin archivos, el botón **Elegir…** vuelve a abrir la lista. Si no lo publica el creador del modelo, se avisa.
- **Desde URL…**: descarga un `.gguf` desde un enlace directo (por ejemplo, la web del creador). SHA-256 opcional; si no se da, se calcula al terminar para compararlo con el publicado. Aviso si la URL es `http://`.
- **Importar archivo…**: copia a `~/models/importados/` un `.gguf` que ya tienes (USB, otro equipo), comprueba que estén todas las partes de un modelo partido y muestra su SHA-256.
- **Cabecera GGUF**: todo `.gguf` descargado o importado se comprueba por su cabecera; una página de error o de inicio de sesión guardada como `.gguf` se rechaza.
- **Modelos de voz**: Whisper (transcripción) y voces Piper en español de España.
- Descargas **reanudables** (`.part` + cabecera `Range`), comprobación de espacio libre, barra de progreso con velocidad y botón de cancelar.
- **Integridad SHA-256** cuando el origen la publica: `lfs.oid` en Hugging Face (los GGUF y demás archivos grandes) y `digest` en las releases de GitHub. Se verifica en un hilo aparte al terminar; si no coincide, se borra y se avisa.
- Si el archivo remoto ha cambiado desde que se empezó un `.part` (otro SHA-256), el `.part` se descarta en vez de mezclar dos versiones.

### Pestaña Asistente
- Chat con el modelo mediante *tool calling* (API compatible con OpenAI de `llama-server`).
- **Carpetas permitidas**: unas por defecto (Descargas activada; Documentos, Imágenes y Escritorio desactivadas) y otras que añade el usuario. Se pueden activar y desactivar en cada momento. No se permite ni `/` ni la carpeta personal completa.
- **Herramientas de lectura** (el modelo las usa libremente):
  - `list_dir`: listado con totales exactos y recuento por extensión, aunque la lista se muestre recortada.
  - `search`: búsqueda recursiva que no distingue mayúsculas y trata espacios, `_`, `-` y `.` como equivalentes.
  - `file_info` y `read_file` (archivos de texto; los largos, por partes).
- **Herramientas de escritura** (solo **proponen**, no ejecutan):
  - `propose_rename`, `propose_move`, `propose_mkdir` y `propose_trash`.
  - `propose_rename_pattern` y `propose_move_pattern` para operaciones en lote.
  - `propose_edit` (sustituir un fragmento exacto), `propose_replace_lines` (sustituir un rango de líneas) y `propose_create_file`.
  - `show_plan` y `remove_from_plan`.
- **Enlaces simbólicos**: renombrar, mover o mandar a la papelera un enlace actúa sobre el **enlace**, nunca sobre el archivo al que apunta. Un enlace que sale de las carpetas permitidas no se puede leer.
- **Argumentos validados**: un argumento mal formado (tipo incorrecto, regex o grupo inexistente, número no válido) se devuelve al modelo como error y la tarea continúa. Si una llamada a herramienta se queda sin respuesta, el historial se repara para el siguiente turno.
- **Plan de cambios**: tabla con una casilla por cambio. Con doble clic sobre una edición se ve el *diff* coloreado. Al aplicar se pide confirmación.
  - Justo antes de aplicar, el plan **se valida de nuevo** contra las carpetas activas en ese momento: si se ha desmarcado una carpeta, sus cambios no se aplican. Tampoco se mueve nada a una carpeta que va a la papelera en el mismo plan.
  - Los cambios desmarcados se quedan en el plan.
  - Si un plan se aplica a medias, se ofrece deshacer en el momento lo que sí se aplicó.
- **Papelera recuperable** según la especificación freedesktop, así que los archivos se pueden restaurar desde Nemo. Si el archivo está en otra partición, se usa `gio trash`.
- **Deshacer último**: revierte la última tanda (movimientos, carpetas creadas, papelera, ediciones y archivos creados). Guarda las 20 últimas. Antes de revertir cada operación se comprueba que nada haya cambiado después (hash de ediciones y archivos creados, existencia de origen y destino).
- **Ediciones seguras**: se guarda una copia del original y se mantienen la codificación y los permisos (un `.sh` sigue siendo ejecutable). Si el archivo ha cambiado desde que se propuso la edición, no se sobrescribe. Si un archivo latin-1 va a pasar a UTF-8 porque el texto nuevo no cabe en latin-1, se avisa.
- **Muestreo por modelo**: temperatura y demás parámetros según la familia (Nemotron, Qwen) y el modo, y `enable_thinking` explícito en cada petición.
- **Contexto personal** (`contexto.md`) editable con el botón «Mi contexto…».
- **Gestión del contexto del modelo**: recorta los resultados antiguos, olvida los turnos más viejos si hace falta y, si el servidor rechaza la petición por tamaño, recalibra su estimación y reintenta.
- Respuestas en *streaming* (SSE), con vuelta automática al modo normal si el servidor no lo admite.

### Voz (pulsar para hablar)
- Grabación desde el micrófono (Qt Multimedia) con medidor de nivel.
- Transcripción con **Whisper** (`faster-whisper`, en CPU, int8), en español.
- Respuesta leída en voz alta con **Piper** (CPU), **frase a frase** según llega del modelo.
- **Cuándo leer** (desplegable junto al micrófono):
  - *No leer*.
  - *Leer al hablar* (por defecto): solo cuando le has hablado por micrófono.
  - *Leer siempre*: también las respuestas a lo que escribes. Solo hace falta `piper-tts` y una voz; Whisper no.
- En modo voz, el modelo no razona, responde con frases cortas y sin Markdown, y no lee rutas completas. Al escribir mantiene su formato normal (el que ves en el chat) y la lectura lo adapta.
- Limpieza del texto antes de leerlo: Markdown, emojis, rutas reducidas al nombre final, bloques de código y tablas sustituidos por un aviso («Te dejo el código / una tabla en el chat»). Si el razonamiento llega dentro del texto (`<think>`), no se lee.
- Botón **Callar**. Ponerse a hablar o enviar un mensaje nuevo también interrumpe la lectura.
- **Atajo global**: `nemotron-manager --talk` (una pulsación para empezar y otra para terminar).
- El audio se comprueba antes en un proceso aparte: si falla, la voz se desactiva y el resto de la app sigue funcionando.

## Arquitectura

```
nemotron_manager.py   Ventana principal, pestaña Servidor, instancia única, --talk
nm_common.py          Config, rutas, perfiles, contexto.md, utilidades (GPU, tamaños,
                      SHA-256, extracción segura). Sin Qt.
nm_downloads.py       Ventana Descargas: motor llama.cpp, modelos GGUF, URL, importar y voz
nm_sources.py         Fuentes (Hugging Face, ModelScope, URL), procedencia y hashes. Sin Qt.
nm_assistant.py       Pestaña Asistente: chat, worker del modelo (tools + streaming), plan, voz
nm_filetools.py       Herramientas de archivos, validación, aplicar plan, papelera, deshacer
nm_voice.py           Grabación, Whisper, Piper, reproducción, troceado en frases
install.sh            Instalación para el usuario actual (venv propio)
tests/                Pruebas pytest (archivos, extracción, descargas, motor, agente)
```

Flujo del asistente:

```
usuario (texto o voz)
   │
   ▼
AgentWorker (QThread) ──► llama-server /v1/chat/completions (stream + tools)
   │       ▲
   │       └── resultados de herramientas (FileTools)
   ▼
plan de cambios ──► revisión del usuario ──► precheck_plan() ──► apply_plan() ──► undo.json + backups
```

Flujo de voz:

```
micrófono → Recorder (16 kHz mono) → Whisper (CPU) → texto → AgentWorker
                                                                   │ frases en streaming
                                                                   ▼
                                       altavoces ← Player ← Piper (CPU)
```

## Instalación

Requisitos: Linux Mint / Ubuntu, Python 3.10+ y una GPU NVIDIA con driver ≥ 570 (para CUDA 12). Si el driver es más antiguo, se usa Vulkan.

```bash
bash install.sh
```

El instalador:
1. Comprueba que esté el módulo `venv` de Python y, si falta, ofrece instalar `python3-venv` con `sudo apt`.
2. Crea un **entorno virtual propio** en `~/.local/share/nemotron-manager/venv/`. No toca el Python del sistema (ya no usa `--break-system-packages`).
3. Instala PySide6 en el entorno virtual.
4. Ofrece instalar el soporte de voz (`faster-whisper` y `piper-tts`, unos 300 MB).
5. Comprueba que esté `libxcb-cursor0` (Qt la necesita en X11) y ofrece instalarla.
6. Copia la app a `~/.local/share/nemotron-manager/app/`.
7. Crea el lanzador `~/.local/bin/nemotron-manager` y la entrada del menú; los errores de arranque se guardan en `app.log` y se avisa con una notificación.
8. Comprueba que la app importa bien.

Si venías de la versión anterior (pip `--user`), el instalador indica cómo quitar esos paquetes de `~/.local/lib/python3*/`.

Después, la primera vez que se abre la app:
1. **Descargas → Motor** → Instalar (Automático).
2. **Descargas → Modelos** → descargar el modelo recomendado (o uno de Qwen, ver [Hardware y modelos](#hardware-y-modelos)).
3. (Opcional) **Descargas → Voz** → Whisper small y Piper davefx.
4. **Servidor → ▶ Arrancar**.

## Uso

- **Pedir tareas**, por ejemplo: *"ordena las imágenes de Descargas en carpetas por año"*, *"¿cuántos .py hay en Descargas?"* o *"añade un docstring a la función X de rig.py"*.
- **Revisar el plan**: desmarcar lo que no se quiera, ver los *diffs* con doble clic y pulsar **Aplicar**.
- **Deshacer** la última tanda si algo no ha quedado bien.
- **Voz**: mantener pulsado 🎤 mientras se habla, o usar el atajo global.

Atajo global en Cinnamon (*Teclado → Atajos → Atajos personalizados*):

```
/home/<usuario>/.local/bin/nemotron-manager --talk
```

## Rutas y archivos

| Ruta | Contenido |
|---|---|
| `~/.config/nemotron-manager/config.json` | Configuración, perfiles, args extra de cada modelo (`model_args`), carpetas permitidas, voz, motor activo y anterior |
| `~/.config/nemotron-manager/contexto.md` | Contexto personal para el asistente |
| `~/.local/bin/nemotron-manager` | Lanzador (usa el Python del entorno virtual) |
| `~/.local/share/nemotron-manager/app/` | Código instalado |
| `~/.local/share/nemotron-manager/venv/` | Entorno virtual con PySide6 y la voz |
| `~/.local/share/nemotron-manager/llama.cpp/` | Motor descargado (versión activa + anterior) |
| `~/.local/share/nemotron-manager/undo.json` | Historial para deshacer |
| `~/.local/share/nemotron-manager/backups/` | Copias de archivos editados |
| `~/.local/share/nemotron-manager/app.log` | Errores al arrancar desde el menú |
| `~/models/` | Modelos GGUF (los `.part.sha256` guardan el hash esperado de una descarga a medias) |
| `~/models/importados/` | Modelos copiados con «Importar archivo…» |
| `~/models/voz/` | Modelos de Whisper y voces de Piper |

Argumentos con los que se lanza `llama-server`:

```
-m <modelo> [-ngl N] -c <contexto> --host 127.0.0.1 --port <puerto> --jinja -np 1
[--reasoning-budget 0] [args extra]
```

## Decisiones de diseño

- **llama.cpp directo en lugar de Ollama**: no deja ningún servicio de systemd en segundo plano, da control total sobre los parámetros y libera la VRAM en cuanto se para.
- **Interfaz en PySide6**: Python, como el resto de las herramientas del autor, con licencia LGPL.
- **Entorno virtual propio**: las dependencias no se mezclan con las del sistema y desinstalar es borrar una carpeta.
- **Parada manual del servidor**: no se apaga solo por inactividad.
- **Ventana normal**, sin bandeja del sistema.
- **El modelo nunca ejecuta cambios**: solo propone, y el usuario revisa y aplica. Esto reduce el riesgo de usar modelos pequeños y de instrucciones maliciosas dentro de archivos (*prompt injection*): el límite de seguridad está en el código (`resolve()`, `precheck_plan()`), no en el prompt.
- **Lotes en lugar de uno a uno**: las herramientas de patrón hacen que los modelos pequeños sean más fiables en operaciones masivas.
- **Totales calculados por las herramientas**: los modelos pequeños no cuentan bien listas largas.
- **`-np 1`**: un solo usuario. Reduce mucho la caché de estado de los modelos híbridos Mamba.
- **Procedencia antes que comodidad**: el SHA-256 solo prueba que el archivo es el que publicó *ese* repositorio, no que el repositorio sea de fiar. Por eso se muestra quién publica cada modelo, se prefiere el GGUF del creador cuando existe, se comparan los hashes entre fuentes y se puede descargar desde la web del creador o importar un archivo propio.
- **Sin el registro de Ollama como fuente**: sus capas son GGUF, pero Ollama empaqueta los modelos nuevos para su propio motor y no siempre cargan en llama.cpp.
- **«Args extra» manda sobre el muestreo**: si pones `--temp`, `--top-p`, `--top-k`, `--min-p` o `--presence-penalty`, ese parámetro deja de enviarse en la petición (que tiene prioridad sobre el servidor) y se usa el tuyo.
- **Voz en CPU**: la VRAM queda entera para el modelo de texto.
- **Pulsar para hablar antes que manos libres**: más fiable, nunca se activa sola.
- **Audio comprobado en un proceso aparte**: un fallo de Qt Multimedia no puede tumbar la app.
- **Hilos sin padre con `QThread.finished`** para el hash y la extracción: nunca se destruye un hilo que sigue vivo.

## Hardware y modelos

Equipos de referencia:
- **Torre**: Ryzen 7 5800X, RTX 3070 (8 GB), 32 GB de RAM, Linux Mint (Cinnamon).
- **Portátil**: i7-11375H, RTX 3060 Max-Q (6 GB), 32 GB de RAM, Linux Mint (Cinnamon).

Modelos:
- **Nemotron Nano 9B v2 Q4_K_M** (~6,1 GB): el recomendado para 8 GB. Necesita `-np 1` para caber junto al escritorio.
- **Nemotron Nano 9B v2 IQ4_XS** (~5 GB): ahorra ~1 GB con una pérdida mínima de calidad.
- **Nemotron 3 Nano 4B Q4_K_M** (~2,6 GB): para el portátil o para tenerlo abierto junto a Blender. Es menos fiable usando herramientas y editando.
- **Nemotron 3 Nano 30B-A3B** (~23 GB): opción avanzada repartida entre VRAM y RAM con `--n-cpu-moe`.

Modelos Qwen (catálogo desde la 1.3):
- **Qwen3 4B / 8B Q4_K_M** (`Qwen/Qwen3-*-GGUF`): GGUF **oficiales de Qwen**, de la generación anterior. 4B para 6 GB, 8B para 8 GB. También en ModelScope.
- **Qwen3.5 4B / 9B Q4_K_M** (`unsloth/Qwen3.5-*-GGUF`): Qwen no publica GGUF de la 3.5, así que son de la comunidad. 4B para el portátil, 9B para la torre. Necesitan un motor llama.cpp de 2026 (arquitectura `qwen35`): actualizar el motor antes.
- **Qwen3.6 35B-A3B Q4_K_M** (`unsloth/Qwen3.6-35B-A3B-GGUF`, ~22 GB): MoE con 3B activos, repartido entre VRAM y RAM con `--n-cpu-moe`, igual que el Nemotron 30B-A3B. Con 32 GB de RAM va justo.
- El `mmproj` (visión) se ignora al descargar: el asistente solo usa texto.

Contexto: 16K funciona; se recomienda probar 32K si sobra VRAM (los modelos híbridos tienen poca caché KV).

### Muestreo por modelo

La familia se deduce del nombre del archivo (`qwen`, `nemotron`). Valores que envía el asistente:

| Familia | Razonando | Sin razonar |
|---|---|---|
| Nemotron / otros | temp 0.6, top_p 0.95 | temp 0.6, top_p 0.95 |
| Qwen | temp 0.6, top_p 0.95, top_k 20, min_p 0, presence 0 | temp 0.7, top_p 0.8, top_k 20, min_p 0, presence 1.5 |

Los Qwen3.5 pequeños no razonan si no se pide: con la casilla *Razonamiento* marcada, la app envía `enable_thinking: true`. En modo voz nunca razona.

## Problemas encontrados y soluciones

| Problema | Causa | Solución |
|---|---|---|
| La app no abría desde el menú | Faltaba `libxcb-cursor0` para Qt | El instalador lo comprueba; errores en `app.log` |
| "La release v1.1.0 no trae binarios" | En GitHub, la release "latest" de llama.cpp no es de compilación | Se recorren las releases recientes hasta encontrar binarios |
| `cudaMalloc failed: out of memory` (rs cache) | `llama-server` prepara 4 conversaciones paralelas | `-np 1` por defecto y opción GPU Auto |
| "No puedo acceder a tus archivos" en el chat web | El chat web no tiene herramientas | Pestaña Asistente con *tool calling* |
| Recuentos falsos (300 archivos, 26 .py) | Listados recortados que el modelo contaba a mano | Totales exactos y por extensión en las herramientas |
| Faltaron archivos `.html` al agrupar | Búsqueda sensible a mayúsculas y separadores | Búsqueda que no distingue mayúsculas y normaliza separadores |
| `exceeds the available context size` | Los listados se acumulaban en el historial | Listados compactos, recorte del historial y reintento calibrado |
| La app se caía al buscar el micrófono (entorno sin audio) | Fallo de Qt Multimedia sin servidor de audio | Comprobación en un proceso aparte |
| Renombrar o mandar a la papelera un enlace afectaba al archivo real | `resolve()` seguía el enlace con `realpath` | Para escribir solo se canonicaliza la carpeta padre |
| Una regex con un grupo inexistente cortaba toda la tarea | `re.sub` sin proteger; el error salía del bucle del agente | `call()` captura cualquier error; reparación del historial |
| Un plan se aplicaba en una carpeta ya desmarcada | Solo se validaba al proponer | `precheck_plan()` justo antes de aplicar |
| El instalador decía que faltaba `libxcb-cursor0` estando instalada | `grep -q` + `pipefail` → SIGPIPE en `ldconfig` | `grep` sin `-q` |
| Cierre brusco posible al terminar una verificación SHA-256 | Se liberaba el `QThread` mientras aún terminaba | Hilos sin padre y resultado en `QThread.finished` |

## Estado de las pruebas

**Probado en el equipo real:**
- Instalación, motor CUDA 12, descarga de modelos y arranque del servidor.
- Asistente: listados, búsquedas, propuestas, aplicar y deshacer con el modelo real.
- Lectura y edición de archivos.
- `contexto.md`.

**Pruebas automáticas (`pytest`, 92):**
- Archivos: rutas fuera de raíz, enlaces simbólicos (renombrar, mover, papelera, rotos, que salen de la raíz), argumentos no válidos, carpeta desmarcada tras proponer, mover a algo que va a la papelera, plan a medias + deshacer, edición bloqueada si el archivo cambió, permisos, cambio de codificación.
- Extracción: paquete normal y paquetes maliciosos (`..`, rutas absolutas, enlaces fuera), con `data_filter` y con la validación manual.
- Descargas contra un servidor HTTP local: SHA-256 correcto, archivo corrupto, `.part` de otra versión y reanudación.
- Motor de punta a punta con paquetes falsos: instalar, conservar el anterior, reinstalar la misma versión, versión que no arranca, volver a la anterior y paquete malicioso.
- Agente: herramientas con argumentos rotos sin cortar la tarea; reparación del historial.
- Voz: modos de lectura y migración del ajuste antiguo; limpieza y troceado de respuestas escritas (tablas, emojis, código, `<think>`); lectura de punta a punta contra un servidor SSE simulado.
- Fuentes: procedencia, lectura de repos/URL, listados de Hugging Face y ModelScope, comparación de hashes, patrón Q4_K_M (sin `UD-`), cabecera GGUF.
- Descargas desde Hugging Face y ModelScope simulados, aviso de hashes distintos entre fuentes, repo inexistente, añadir por URL, URL directa con y sin SHA-256, URL que devuelve HTML, importar (archivo no GGUF, modelo partido incompleto, duplicados).
- Cuantizaciones: detección por nombre de archivo (Q4_0, UD-Q4_K_XL, IQ4_XS, MXFP4, partidos…), patrón que no mezcla `Q4_K_M` con `UD-Q4_K_M`, preselección según la VRAM, añadir eligiendo de la lista y «Elegir…» en una fila sin archivos.
- Args extra por modelo: migración desde el perfil, cambio de modelo, recarga de la lista y borrado.
- Muestreo: valores por familia y modo, «Args extra» que sustituyen valores, petición con `enable_thinking` explícito.
- Instalador en un HOME vacío (venv, PySide6, lanzador, entrada del menú).

```bash
~/.local/share/nemotron-manager/venv/bin/python -m pip install pytest
QT_QPA_PLATFORM=offscreen ~/.local/share/nemotron-manager/venv/bin/python -m pytest -q tests
```

**Pendiente en el equipo real:**
- **ModelScope real**: el formato de su API se ha implementado según su documentación y clientes existentes y se ha probado contra un servidor simulado, pero no contra modelscope.cn. Comprobar que lista y descarga (y que los repos del catálogo existen allí: si no, la fila dice «No está en esta fuente»).
- Qwen3.5 / Qwen3.6 con el motor actualizado: tool calling y edición de archivos en el asistente.
- Control del contexto con el modelo real y 32K.
- Toda la parte de voz: grabación, reproducción, Whisper y Piper con modelos reales, latencia, atajo `--talk` en Cinnamon.
- Instalar un motor real con la extracción nueva (`tarfile`) y comprobar que la verificación SHA-256 de un GGUF de varios GB no se hace pesada.

## Cambios

### 1.3.2
- «Añadir…» ya no pide un patrón: consulta el repo y deja elegir la cuantización de una lista (tamaño y si cabe en la GPU). Botón «Elegir…» en las filas sin archivos.
- El patrón de las cuantizaciones añadidas a mano ya no confunde `Q4_K_M` con `UD-Q4_K_M`.

### 1.3.1
- «Args extra» se guarda con cada modelo y se carga al elegirlo. Los args que tuviera cada perfil pasan a su modelo la primera vez.

### 1.3
- Qwen en el catálogo: Qwen3 4B/8B (GGUF oficiales), Qwen3.5 4B/9B y Qwen3.6 35B-A3B.
- Fuentes de descarga: Hugging Face y ModelScope, con desplegable por modelo; añadir repos por URL.
- Procedencia visible (oficial / llama.cpp / comunidad) y aviso al añadir repos de terceros.
- Aviso si el mismo archivo tiene SHA-256 distinto en dos fuentes.
- «Desde URL…» (enlace directo, SHA-256 opcional o calculado) e «Importar archivo…».
- Comprobación de la cabecera GGUF de todo lo descargado o importado.
- Muestreo según el modelo y el modo, visible en la pestaña Servidor; los parámetros de «Args extra» mandan. `enable_thinking` explícito en cada petición.

### 1.2
- Lectura en voz alta también de las respuestas escritas: desplegable *No leer / Leer al hablar / Leer siempre* (sustituye a la casilla «Leer respuestas»; el ajuste antiguo se migra solo).
- La lectura salta tablas (un aviso por tabla) y emojis; enviar un mensaje nuevo corta la lectura anterior.
- Aviso si se pide leer y falta la voz.

### 1.1
- Seguridad de archivos: los enlaces simbólicos se tratan como enlaces; el plan se valida otra vez al aplicar; nada se mueve a una carpeta que va a la papelera; se comprueba la existencia de origen y destino al deshacer; los errores de `gio trash` se capturan.
- Agente: ningún argumento mal formado corta la tarea; historial reparado si una llamada se queda sin respuesta.
- Plan: los cambios desmarcados se conservan; al aplicar a medias se ofrece deshacer; aviso de cambio de codificación.
- Descargas: SHA-256 (Hugging Face y GitHub) verificado en un hilo aparte; un `.part` de otra versión se descarta.
- Motor: extracción segura con `tarfile`; se conserva la versión anterior («Usar anterior»); una versión que no arranca no sustituye a la buena; reinstalar la misma versión no pisa la que está en uso.
- Servidor: aviso si los argumentos extra cambian `--host`.
- Instalador: entorno virtual propio, lanzador `nemotron-manager`, corrección del falso «falta libxcb-cursor0» y comprobación final de importación.
- Batería de pruebas `pytest`.

## Hoja de ruta

- [ ] Probar la voz de principio a fin en la torre y ajustar la latencia.
- [ ] Probar la voz **Kokoro** como alternativa más natural a Piper.
- [ ] Modo **manos libres** con detección de voz (Silero VAD).
- [ ] Mostrar en el chat la respuesta según llega (*streaming* visual).
- [x] Batería de pruebas automatizadas (`pytest`).
- [ ] Repositorio git, versionado y changelog.
- [ ] Empaquetado (`.deb` o AppImage) y actualización desde la propia app.
- [ ] Perfil "Ligero" (4B) para usar el asistente junto a Blender.
- [ ] Verificar ModelScope real y, si hace falta, ajustar el formato de su API.
- [ ] Firmas: comprobar los GGUF con la firma del creador cuando la publique (hoy solo SHA-256).
- [ ] Más herramientas: renombrado por fecha EXIF o por metadatos, deduplicación por hash.
- [ ] Desinstalador (`install.sh --uninstall`).

---

*Proyecto personal. Uso local; ningún dato sale del equipo una vez descargados el motor y los modelos.*
