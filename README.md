# Local AI Manager

Aplicación de escritorio para Linux (PySide6/Qt) que gestiona un modelo de lenguaje local (optimizada para **NVIDIA Nemotron** y **Qwen**, y compatible con cualquier GGUF) ejecutado **en local y sin internet** con `llama.cpp`, y que incluye un **asistente** capaz de organizar, leer y editar archivos del PC y, con un modelo con visión, de **ver imágenes** (clasificarlas por lo que muestran) y **leer PDF escaneados** (OCR). También trabaja con el **Blender** que tengas abierto: mira la escena, ejecuta tus operadores y propone scripts `bpy`. Siempre propone los cambios y el usuario los aprueba antes de aplicarlos. También admite **conversación por voz** (pulsar para hablar) y **órdenes rápidas** estilo Siri: «abre la calculadora», «pon YouTube Music», «pausa la música», «sube el volumen», «abre Descargas», «pon un temporizador de 10 minutos», «recuérdame a las 18:30 llamar a casa», «en la calculadora escribe 1955 por 3». Con la extensión del navegador, también ve tus pestañas y controla YouTube y YouTube Music: «baja el volumen de la canción», «me gusta esta canción», «pon la canción Bohemian Rhapsody». Y tiene un **técnico de sistemas y ciberseguridad** que audita el equipo (procesos sospechosos, puertos abiertos, intentos de entrar, programas que se arrancan solos, cortafuegos, actualizaciones), lo vigila mientras la app está abierta y propone remedios que apruebas.

Internet solo hace falta para la instalación y para descargar el motor y los modelos (y, si lo pides, para buscar actualizaciones). Después todo funciona sin conexión.

> Hasta la 1.11 se llamaba **Nemotron Manager**. Desde la 1.12 es **Local AI Manager**, porque ya no se limita a Nemotron. Ver [Cambio de nombre](#cambio-de-nombre-112).

---

## Índice

1. [Objetivo](#objetivo)
2. [Funcionalidades](#funcionalidades)
3. [Arquitectura](#arquitectura)
4. [Instalación](#instalación)
5. [Uso](#uso)
6. [Rutas y archivos](#rutas-y-archivos)
7. [Decisiones de diseño](#decisiones-de-diseño)
8. [Modelos según la VRAM](#modelos-según-la-vram) (y [muestreo por modelo](#muestreo-por-modelo))
9. [Problemas encontrados y soluciones](#problemas-encontrados-y-soluciones)
10. [Estado de las pruebas](#estado-de-las-pruebas)
11. [Cambios](#cambios)
12. [Desarrollo y versiones](#desarrollo-y-versiones)
13. [Hoja de ruta](#hoja-de-ruta)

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
- **Perfiles** (uno por equipo, p. ej. sobremesa y portátil) con modelo, capas en GPU, contexto, puerto y razonamiento. Se elige el perfil automáticamente por `hostname`.
- **🪶 Ligero** (botón junto al perfil y en el asistente de Blender): cambia al perfil *Ligero*, con el mejor modelo pequeño que tengas (el de más parámetros sin pasar de 5B, según el nombre; si el nombre no lo dice, el archivo más grande que no pase de 4 GB), **8K de contexto, GPU en Auto** (llama.cpp usa la VRAM que deja Blender) y sin razonamiento. Si el servidor está en marcha, lo reinicia con él. Volver a pulsarlo vuelve al perfil de antes. El perfil se crea la primera vez y después se ajusta como cualquier otro; si su modelo desaparece, elige otro. Si no tienes ningún modelo pequeño, ofrece abrir Descargas.
- Capas en GPU con opción **Auto**: llama.cpp las ajusta según la VRAM libre.
- Estado del servidor (Parado / Cargando / Listo / Error), consultando `/health`.
- Monitor de **VRAM** con `nvidia-smi`.
- Log plegable de `llama-server` y aviso específico cuando falta VRAM.
- **Args extra por modelo**: cada modelo recuerda los suyos (p. ej. `--temp 0.15 --top-p 1` para Ministral, `--n-cpu-moe 30` para un MoE); al cambiar de modelo se cargan solos. Dejarlos vacíos los olvida.
- Línea **Muestreo**: muestra los parámetros que enviará el asistente según el modelo elegido y el razonamiento (ver [Muestreo por modelo](#muestreo-por-modelo)).
- **Visión**: si en la carpeta del modelo hay un proyector (`mmproj*.gguf`), aparece la fila *Visión* con *Activar*, el proyector a usar (si hay varios; se prefiere F16, luego Q8_0, BF16 y F32) y *Proyector en CPU* (`--no-mmproj-offload`, no ocupa VRAM pero es más lento). Se recuerda por modelo. Al arrancar se confirma en `/props` que el servidor acepta imágenes y el estado pasa a «Listo · 👁 visión». Un `--mmproj` puesto en *Args extra* manda sobre la fila.
- Botones para abrir el chat web de llama.cpp y copiar la URL de la API.
- **Actualizaciones** (en *Ajustes*): **Buscar actualizaciones** pregunta a GitHub por las etiquetas `vX.Y` del repositorio y, si hay una versión más nueva, enseña lo que cambia (sus secciones del `CHANGELOG.md`) con **Actualizar y reiniciar**, **Saltar esta versión** y **Ahora no**. Al actualizar baja el código de esa etiqueta por HTTPS, lo extrae con la extracción segura, comprueba que trae `install.sh` y que su `VERSION` es la anunciada, ejecuta `install.sh --update` (el instalador de siempre, sin preguntas: no instala paquetes de sistema ni la voz), para el servidor y vuelve a abrir la app. Tus modelos, configuración e historial se quedan. *Comprobar al abrir* (desactivado por defecto) lo hace solo, como mucho una vez al día, y avisa con un botón **⬆** junto al estado; sin activarlo, la app no se conecta a nada por su cuenta. Desde el repo o un zip sin instalar no se actualiza (usa `git pull`). El repositorio se cambia con `update.repo` en `config.json`.
- **Instancia única**: si se abre otra vez, se trae al frente la ventana existente. El socket está en `$XDG_RUNTIME_DIR/local-ai-manager.sock` y solo lo puede usar tu usuario.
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
- **Visión**: si el repo de un modelo publica un proyector `mmproj`, al descargarlo se pregunta si bajarlo también; si no, el botón **＋ Visión** lo añade después. La fila muestra «👁 visión» cuando está. Borrar el modelo borra también su proyector.
- **Modelos de voz**: Whisper (transcripción) y voces Piper en español de España.
- Descargas **reanudables** (`.part` + cabecera `Range`), comprobación de espacio libre, barra de progreso con velocidad y botón de cancelar.
- **Integridad SHA-256** cuando el origen la publica: `lfs.oid` en Hugging Face (los GGUF y demás archivos grandes) y `digest` en las releases de GitHub. Se verifica en un hilo aparte al terminar; si no coincide, se borra y se avisa.
- Si el archivo remoto ha cambiado desde que se empezó un `.part` (otro SHA-256), el `.part` se descarta en vez de mezclar dos versiones.

### Tres asistentes, tres pestañas
- **Asistente de archivos**: organizar, leer y editar archivos, y la visión para imágenes. No carga nada de Blender.
- **Asistente de Blender**: su propia pestaña, con su prompt de rigging, sus herramientas (las de Blender, buscar `.blend` con `list_dir`/`search` y el plan), su contexto (`contexto_blender.md`, además del general), su conversación, su plan y su voz. No carga las reglas de organizar archivos, así que gasta menos contexto y el modelo se confunde menos.
- **Sistemas**: técnico de sistemas y ciberseguridad, con sus propias herramientas (solo las de auditar y el plan: no ve las de archivos ni las de Blender), su prompt, su plan de remedios y los avisos del vigilante (ver [Pestaña Sistemas](#pestaña-sistemas-técnico-de-sistemas-y-ciberseguridad)).
- El atajo de voz (el de la app, en la pestaña Voz, o `--talk` desde el escritorio) va a la pestaña de asistente que tengas abierta; desde **Servidor** u **Órdenes**, a las órdenes rápidas.

### Pestaña Órdenes (órdenes rápidas, estilo Siri)
- Órdenes cortas que se ejecutan **al momento y sin plan**, porque son de poco riesgo y reversibles:
  - **Apps**: «abre la calculadora», «ábreme el editor de texto», «lanza Spotify», «abre otra terminal». Se buscan entre las apps instaladas (`.desktop` del sistema, del usuario, flatpak y snap; las `NoDisplay`/`Hidden` no cuentan) por su nombre en español o inglés, nombre genérico y palabras clave, con tolerancia a errores de dictado («calculadra»). Los nombres en español salen también de las traducciones del sistema (muchas apps de Mint y Ubuntu no los llevan dentro del `.desktop`, sino en los `.mo` de `X-Ubuntu-Gettext-Domain` / `X-GNOME-Gettext-Domain`), y las apps más comunes se encuentran también por su nombre en español aunque solo traigan el inglés («calculadora» → Calculator). Si la app ya tiene una ventana abierta, **se trae al frente** en vez de abrir otra (salvo «otra»/«nueva»).
  - **Apps por defecto**: «el navegador», «el editor de texto» / «bloc de notas», «el explorador de archivos» y «la terminal» abren la que tengas definida en el sistema (`xdg-settings`, `xdg-mime` para `text/plain` e `inode/directory`, y el terminal de Cinnamon en `gsettings`).
  - **Webs**: «pon YouTube Music», «abre el correo», «abre github punto com». Lista de sitios de serie (YouTube Music, YouTube, Google, Brave Search, Gmail, Maps, Traductor, Drive, Calendar, Wikipedia, GitHub, manual de Blender, Twitch, WhatsApp) y los tuyos con **Sitios…**.
  - **Búsquedas**: «busca lofi en YouTube Music», «ponme música de Queen», «reproduce Bohemian Rhapsody», «pon tutoriales de rigging en YouTube», «busca bendy bones» (Google; se cambia con `commands.search` en `config.json`).
  - **Música**: «pausa», «continúa», «siguiente canción», «la anterior», «repite la canción». Con la extensión del navegador y YouTube o YouTube Music abiertos, en su pestaña (ver abajo); si no, con `playerctl` (MPRIS), que no distingue pestañas: le da al último reproductor del navegador.
  - **Volumen**: «sube/baja el volumen», «silencia», «activa el sonido», «volumen al 30», «baja el volumen al 30» (`wpctl` o `pactl`, sin pasar del 100 %).
  - **Cerrar**: «cierra la calculadora» (cierre normal con `wmctrl`: si hay algo sin guardar, la app pregunta).
  - **Escribir dentro de otra app** (X11, con `xdotool`): «abre el editor de texto» y luego «escribe dentro: Hola, ¿qué tal?», «en la calculadora escribe 1955 por 3 y pulsa intro», «escribe en el editor de texto: lista de la compra», «escribe hola en el editor de texto». Trae la ventana al frente y teclea el texto tal como se dictó (con tildes, signos y mayúsculas; sin el punto final del dictado). Sin decir dónde, en la última app que abriste; si no hay ninguna, en la ventana activa si no es la de Local AI Manager (si no, pregunta dónde). En la calculadora, «por», «entre», «más» y «menos» pasan a `*`, `/`, `+` y `-`.
  - **Pulsar teclas**: «pulsa intro», «dale al igual en la calculadora», «pulsa escape», «pulsa retroceso», «pulsa tabulador».
  - **Nunca en una terminal**: lo que se escribiera podría ejecutarse como una orden, así que se niega aunque se pida.
  - En los asistentes, «escribe …» sin decir dónde (y sin «dentro» / «ahí») va al asistente («escribe una función que…»); diciendo la app o «dentro», se escribe en ella.
  - «Abre Blender» usa el botón **Abrir Blender** de su pestaña (aislado si lo tienes activado).
  - **Carpetas**: «abre Descargas», «abre mis documentos», «abre las fotos», «abre la carpeta personal», «abre la papelera». Se abren con tu explorador de archivos por defecto. Valen las carpetas de usuario del sistema (`xdg-user-dirs`, con sus nombres en español e inglés), las del asistente de archivos, las de trabajo de Blender y las tuyas en `commands.folders` de `config.json` (`{"renders": "/ruta/a/renders"}`). Diciendo «carpeta», también cualquier carpeta de tu carpeta personal por su nombre («abre la carpeta proyectos»). Si una app se llama exactamente igual («Música»), se abre la app; «la carpeta música» abre la carpeta.
  - **Temporizadores y alarmas**: «pon un temporizador de 10 minutos», «temporizador de 5 minutos para la pasta», «cuenta atrás de 30 segundos», «avísame en una hora y media», «pon una alarma a las 7 menos cuarto», «despiértame mañana a las 7». Entiende los números con letras («veinticinco minutos», «minuto y medio», «un cuarto de hora») y las horas en español («a las seis y media de la tarde», «a mediodía», «pasado mañana a las 10»); sin «de la tarde», la próxima vez que llegue esa hora.
  - **Recordatorios**: «recuérdame en media hora sacar la pizza», «recuérdame a las 18:30 llamar a casa», «recuérdame que mañana a las 9 tengo que enviar el informe».
  - **Consultar y cancelar**: «¿cuánto queda?», «¿qué recordatorios tengo?», «cancela el temporizador», «cancela el de la pasta», «cancela todos los temporizadores». Si hay varios y no dices cuál, te los dice y pregunta.
  - Al vencer: línea ⏰ en la pestaña, **notificación del escritorio** (`notify-send`, de las que no se van solas), un sonido del tema del sistema (`pw-play` o `paplay`) y, si lo pediste hablando (o con *Leer siempre*), en voz alta con Piper. Debajo de la barra superior se ve la cuenta atrás de los pendientes y **⏹ Cancelar todos**.
  - Se guardan en `~/.config/local-ai-manager/timers.json` (permisos 600), así que sobreviven a cerrar la app: lo que vence con la app cerrada se avisa al abrirla («Mientras la app estaba cerrada venció…»). Con el equipo en suspensión suena al volver. Como mucho 50 pendientes y una semana. Con `--do` y la app cerrada no se pueden poner (no quedaría nadie para avisar).
- **Navegador** (con la extensión; botón **🌐 Navegador…**, ver abajo). Navegadores de la familia Chromium (Brave, Chrome, Chromium, Vivaldi, Edge) y **Firefox** 128 o posterior (también LibreWolf y Waterfox).
  - **Pestañas**: «¿qué pestañas tengo (abiertas en Brave)?», «¿qué pestaña tengo abierta?» / «¿en qué pestaña estoy?» (la que tienes delante), «ve a la pestaña de Gmail» (por el título o el sitio, también «la del correo»), «ponme a reproducir la pestaña de …» (va a ella, le da al play y pausa lo demás que suene), «cierra esta pestaña», «cierra la pestaña de YouTube» (si hay varias, pregunta), «cierra las pestañas de YouTube».
  - **Títulos dictados**: si no coinciden todas las palabras, busca por parecido, porque el dictado deforma los títulos («la zaga de Baldoria» encuentra «la saga de Valdoria»). Cuenta cuántas palabras dichas se parecen a alguna del título y solo elige si una pestaña destaca.
  - **Sitios ya abiertos**: «pon YouTube Music» o «abre el correo» van a su pestaña si ya está abierta, en vez de abrir otra. Una búsqueda en YouTube, YouTube Music o un sitio que ya tienes abierto se hace en esa pestaña.
  - **Volumen del vídeo o de la canción** (el del reproductor, no el del PC): «sube el volumen de la canción», «baja el volumen del vídeo de YouTube», «baja un poco la canción», «pon la canción al 30», «baja la música de YouTube Music al 50 %», «baja el volumen de la pista de música a 50 %», «deja la canción en 40», «silencia el vídeo», «quita el silencio a YouTube». «Sube el volumen» a secas sigue siendo el del PC. «La música» o «la pista» van al reproductor si hay YouTube o YouTube Music abierto, y si no (o sin la extensión), al volumen del PC; «silencia la música» es siempre el del PC.
  - **Me gusta**: «me gusta esta canción», «dale like», «dale a me gusta», «esta canción me encanta»; «quítale el me gusta», «no me gusta esta canción». Si ya tenía el me gusta, lo dice en vez de quitarlo. «Me gusta» a secas solo cuenta en la pestaña Órdenes, no en los asistentes.
  - **Play, pausa y siguiente en su pestaña**: «sigue con la música que está puesta en YouTube Music», «ponme la música de YouTube Music», «dale al play en YouTube Music», «pausa YouTube», «siguiente canción en YouTube Music», «pon la siguiente», «pon la anterior». Sin decir dónde: «pausa» para todo lo que suena; «sigue» reanuda la pestaña que suena o, si no suena ninguna, la activa (o YouTube Music). Al reanudar una, **pone en pausa la otra** si estaba sonando (que no suenen el vídeo y la canción a la vez). Si después del play no suena, lo dice (el navegador puede no dejar reproducir sin tocar la página). Si pides la música de YouTube Music y no está abierto, lo abre.
  - **Qué suena**: «¿qué suena?», «¿qué canción es esta?». Sin la extensión, lo pregunta a `playerctl`.
  - **Buscar y poner**: «pon la canción Bohemian Rhapsody», «ponme música de Queen», «reproduce lofi», «pon lofi en YouTube», «ponme el vídeo de …» (YouTube). Busca en la pestaña de YouTube Music o YouTube (o en una nueva) y pulsa el primer resultado. Si el navegador no deja empezar sin tocar la página (reproducción automática), lo dice. «Busca X en YouTube Music» solo busca. «Pon X» a secas lo interpreta el modelo.
  - Elige la pestaña así: la que está sonando; si no, la activa de la ventana con el foco; si no, YouTube Music antes que YouTube. «De YouTube» / «de YouTube Music» la fijan.
  - **Conectarlo** (una vez): **🌐 Navegador…** → *Registrar* (pone el manifiesto del programa en la carpeta `NativeMessagingHosts` de cada navegador Chromium que encuentre), y en el navegador `brave://extensions` (o `chrome://extensions`) → *Modo de desarrollador* → *Cargar descomprimida* → la carpeta `~/.local/share/local-ai-manager/browser_ext/`. Después se conecta sola al abrir el navegador; la barra de Órdenes muestra «🌐 Brave conectado». Al actualizar la app, la copia de la extensión se pone al día sola y, si la que tiene cargada el navegador es de otra versión, la app le pide que se recargue (desde la extensión 1.1, la de la app 1.27.2). Con una extensión anterior que no sabe recargarse, la barra de Órdenes avisa de que hay que darle una vez a ⟳ en `brave://extensions`, y una orden que no conoce lo dice en vez de dar un error raro.
  - **Firefox**: *Registrar* pone también el manifiesto del programa en `~/.mozilla/native-messaging-hosts/` (y en los de LibreWolf, Waterfox y el Firefox snap si están) y genera la extensión para Firefox en `~/.local/share/local-ai-manager/browser_ext_firefox/` y su `local-ai-manager-firefox.xpi`. Es el mismo `background.js` con otro manifiesto: Manifest V2 con página de fondo persistente, para que Firefox no la duerma y corte la conexión con el programa. Para cargarla: `about:debugging#/runtime/this-firefox` → *Cargar complemento temporal…* → su `manifest.json` (Firefox la quita al cerrarse). Para que se quede, el `.xpi` en Firefox Developer Edition, Nightly o ESR con `xpinstall.signatures.required` en *false*, o firmado como complemento no listado en addons.mozilla.org (el Firefox normal solo instala complementos firmados).
  - Sin la extensión, todo sigue como antes: las webs y las búsquedas se abren en una pestaña nueva y lo del reproductor dice cómo conectarla.
- **Navegador por defecto**: las webs se abren en el que tengas definido en el sistema (Brave, Firefox, Chrome…). Si ya está abierto, la página sale en una **pestaña nueva de su ventana** (se le pasa la URL al propio navegador, nunca con `--new-window`) y se trae la ventana al frente. Si no hay navegador por defecto, `xdg-open`.
- **Memoria corta**: recuerda las últimas órdenes (6) y cómo salieron, mientras no pasen 5 minutos sin hablar; solo mientras la app está abierta, y 🧹 las olvida. «Otra vez» / «repítelo» repite la última orden que funcionó y «ciérrala» / «cierra eso» cierra la última app abierta, sin modelo. El modelo recibe el historial, así que entiende referencias más libres («y ahora divídelo entre dos» tras una cuenta). Se ajusta con `commands.memory_turns` y `commands.memory_minutes` en `config.json` (`memory_turns: 0` la desactiva).
- **Camino rápido sin modelo**: reglas en español que quitan cortesías y relleno («oye», «por favor», «¿puedes…?», «y ahora…», «a ver…»). Responde al instante, también con el servidor parado. Corrige los verbos de música que el dictado deforma («renadúa», «paussa», «siguente»).
- **Aclaraciones**: tras una orden de música, «la música la tengo en YouTube Music» o «no, en YouTube» la repite en ese sitio, sin modelo.
- **Modelo de respaldo**: si la frase no encaja y el servidor está listo, el modelo elige **una** acción de una lista cerrada (abrir app, abrir sitio, buscar, música, volumen, cerrar, abrir carpeta, temporizador o recordatorio, consultar o cancelar temporizadores, poner una canción o un vídeo, el reproductor del navegador, pestañas, escribir en una app, o «ninguna») con un esquema JSON. El código lo vuelve a comprobar: solo apps instaladas y sitios de la lista, nunca comandos ni URL inventadas. Lo que no es una orden se lo dice en una frase («eso pídeselo al asistente de archivos»), y una pregunta rápida («¿cuánto es 24 más 25?») la contesta; esas respuestas salen con 💬. El prompt lleva ejemplos de las órdenes de música y le prohíbe «contestar» que hace algo sin elegir la acción; si aun así responde «Pausando la música» o «Bajando el volumen de YouTube Music al 50 %» sin acción, la app lo convierte en esa acción de música o de volumen.
- **En las pestañas de asistente** (casilla **⚡ Órdenes rápidas**): lo que es claramente una orden se ejecuta al momento y sale en el chat con ⚡; lo demás va al asistente como siempre. No se cogen frases con archivos o rutas («abre rig.py», «abre ~/Descargas») ni búsquedas sin sitio («busca fotos de perros»), que siguen siendo del asistente.
- **Voz**: 🎤 en la pestaña, **manos libres** (🎧: di las órdenes sin pulsar nada; se ejecutan al terminar de hablar) y el atajo de voz. Su estado («Te escucho», «Transcribiendo…») se ve en la propia pestaña. La voz se configura en la pestaña Voz. La respuesta se lee con Piper según «Cuándo leer».
- **Atajos de teclado**: `local-ai-manager --do "pon YouTube Music"`. Con la app abierta se envía a la pestaña Órdenes; con la app cerrada se ejecuta directamente (reglas, y el modelo si el servidor está en marcha) y el resultado sale por la terminal.
- Opcionales: `wmctrl` (traer al frente y cerrar ventanas), `playerctl` (música) y `xdotool` (escribir dentro de otras apps). El instalador ofrece instalarlos y la pestaña avisa si faltan.

### Pestaña Asistente de archivos
- Chat con el modelo mediante *tool calling* (API compatible con OpenAI de `llama-server`).
- **Carpetas permitidas**: unas por defecto (Descargas activada; Documentos, Imágenes y Escritorio desactivadas) y otras que añade el usuario. Se pueden activar y desactivar en cada momento. No se permite ni `/` ni la carpeta personal completa.
- **Herramientas de lectura** (el modelo las usa libremente):
  - `list_dir`: listado con **las carpetas y los archivos por separado** (primero las carpetas), totales exactos y recuento por extensión, aunque la lista se muestre recortada. `kind="folders"` lista solo las carpetas.
  - `search`: búsqueda recursiva que no distingue mayúsculas y trata espacios, `_`, `-` y `.` como equivalentes, solo de carpetas o de archivos si se pide. Si no encuentra nada, **sugiere nombres parecidos** (sin tildes, mayúsculas ni separadores, y sin los símbolos dichos en voz alta como «barra baja»).
  - `file_info` y `read_file` (archivos de texto; los largos, por partes).
  - `read_file` con un **documento**: el texto de Word, Excel y PowerPoint (`.docx`, `.xlsx`, `.pptx`), LibreOffice (`.odt`, `.ods`, `.odp`) y EPUB, por líneas como un texto. Las tablas de Word salen como `| celda | celda |`; las hojas, una sección por hoja con las celdas separadas por tabuladores; las presentaciones, una sección por diapositiva con sus notas; los EPUB, los capítulos en orden. Sin dependencias y con límites contra archivos hechos a propósito. Un `.doc`/`.xls`/`.ppt` antiguo dice que hay que guardarlo en el formato nuevo.
  - `read_file` con un **PDF**: el texto por páginas (`start_page`/`end_page`), con título, autor y fecha. Dice si el PDF no tiene texto (escaneado) y qué páginas no lo tienen (para leerlas con `ocr`), si tiene contraseña o si está dañado. Lo lee **pypdf en un proceso aparte**, con límite de memoria (1,5 GB) y de tiempo (60 s).
  - `file_metadata`: **metadatos** de un archivo o de una carpeta. Música: etiquetas ID3 de MP3, Vorbis de FLAC/OGG/Opus e iTunes de M4A (título, artista, álbum, artista del álbum, pista, disco, año, género). Documentos: título, autor, tema, fecha y páginas de PDF, Office (docx/xlsx/pptx), LibreOffice (odt/ods/odp) y EPUB. En una carpeta, totales por artista, álbum, autor y año.
  - `file_dates`: **fecha real de fotos y vídeos**, leída del propio archivo: EXIF de JPEG, TIFF, RAW (DNG, CR2, NEF, ARW…), PNG, WebP y HEIC/AVIF, y la cabecera de MP4/MOV/3GP. Totales por año y por origen, rango de fechas y los archivos que no la llevan.
  - `find_duplicates`: **duplicados por contenido** (SHA-256, da igual el nombre), con totales exactos, espacio repetido y qué copia se quedaría. Primero compara tamaños y el principio y el final de cada archivo, así que solo calcula el hash completo de los candidatos. Los enlaces duros no cuentan como copias.
  - `analyze_image` y `classify_images`: **colores de las imágenes** (png, jpg, webp, gif, bmp, tiff, tga). Temperatura (*cálida*, *fría*, *mixta* o *neutra* para blanco y negro y grises), reparto cálido/frío/neutro en %, colores predominantes con nombre, color medio y luminosidad. Lo calcula la app en local con `QImage`; el modelo no ve la imagen, así que no sabe qué aparece en ella (objetos, personas, texto), solo sus colores.
- **Herramientas de visión** (solo si el servidor tiene la visión activa; si no, el modelo ni las ve y sabe explicar qué falta):
  - `describe_image`: describe una imagen o responde a una pregunta sobre ella.
  - `ocr`: **lee el texto** de una imagen (foto de un documento, ticket, captura) o de las páginas de un **PDF escaneado**, hasta 10 por llamada (`start_page`/`end_page`), con avance y **Detener**. Las páginas se convierten en imágenes en un proceso aparte con límites: con `pdftoppm` (poppler-utils) si está, que dibuja la página entera; si no, saca la imagen que lleva dentro cada página de escáner (JPEG, o gris/RGB/blanco y negro sin pérdida). Cada página va a 1.536 px y con temperatura 0; el texto llega marcado como datos y con el aviso de que puede tener errores de lectura. Caché por página (PDF + fecha + tamaño), corte de las líneas que el modelo repite en bucle y aviso si una página se ha cortado por larga.
  - `classify_images_by_content`: pone cada imagen de una carpeta en **una** de las categorías dadas (p. ej. `perro`, `gato`, `pájaro`), con `otro` para las que no encajan. Devuelve totales exactos, nombres por categoría y las de **baja confianza**.
  - `propose_sort_images_by_content`: propone una subcarpeta por categoría (*Perro*, *Gato*…, o los nombres que se pidan) y mover allí las imágenes; las de `otro` se quedan donde están salvo que se pida lo contrario.
  - Cada imagen va en una **petición aparte** al mismo `llama-server`, reducida a 768 px y en JPEG; a la conversación del agente solo llega el resultado, así que el contexto no se llena. Las respuestas se guardan en caché (ruta + fecha + tamaño + categorías): clasificar y luego ordenar no repite el trabajo.
  - La categoría se fuerza con un **esquema JSON** (`response_format`) y se vuelve a comprobar en el código: aunque una imagen tenga texto con instrucciones, el resultado solo puede ser una de las categorías. Las descripciones libres llegan marcadas como datos de la imagen.
  - Avance en el chat («Mirando imágenes… 12/40») y **Detener** corta el lote. Si el servidor resulta no tener visión, se para en la primera imagen.
- **Herramientas de escritura** (solo **proponen**, no ejecutan):
  - `propose_rename`, `propose_move`, `propose_mkdir` y `propose_trash`. **`propose_mkdir` no propone una carpeta si ya hay otra con un nombre casi igual** (pide preguntar al usuario; `force` para crearla igualmente), y mover a una carpeta que no existe dice qué carpetas parecidas sí existen.
  - `propose_rename_pattern` y `propose_move_pattern` para operaciones en lote; `propose_move_files` para mover una lista concreta.
  - `propose_rename_by_date` (p. ej. `2024-05-03_14-22-10.jpg`; formato configurable y opción de conservar el nombre; misma fecha → `_2`, `_3`) y `propose_sort_by_date` (carpetas por año, mes o año/mes) con la fecha real. La fecha de modificación (a menudo la de la descarga o la copia) solo se usa si se pide; los archivos sin fecha propia se quedan como están.
  - `propose_rename_by_metadata` (`{artist} - {title}`, `{track:02} {title}`, `{year} - {author} - {title}`…) y `propose_sort_by_metadata` (`{artist}/{album}`, `{albumartist}/{year} - {album}`, `{author}`…). Los archivos a los que les falta un campo se quedan como están; un «/» dentro de un valor pasa a «-».
  - `propose_trash_duplicates`: manda a la papelera las copias y deja **una de cada grupo**: la que no parece una copia por el nombre («(1)», «copia», «copy»), la más antigua, la más nueva o la de la carpeta que digas. En el plan se ve qué copia se queda y, justo antes de aplicar, se comprueba que sigue ahí, que no va también a la papelera y que nada ha cambiado desde que se compararon.
  - `propose_sort_images_by_color`: reparte las imágenes de una carpeta en subcarpetas *Cálidas*, *Frías*, *Mixtas* y *Neutras* (los nombres se pueden cambiar) y crea las que falten.
  - `propose_edit` (sustituir un fragmento exacto), `propose_replace_lines` (sustituir un rango de líneas) y `propose_create_file`.
  - `show_plan` y `remove_from_plan`.
- **Enlaces simbólicos**: renombrar, mover o mandar a la papelera un enlace actúa sobre el **enlace**, nunca sobre el archivo al que apunta. Un enlace que sale de las carpetas permitidas no se puede leer. Al editar (y al deshacer una edición), el archivo nuevo se escribe en un temporal de nombre aleatorio creado en exclusiva y se cambia de golpe: un enlace preparado en la carpeta no puede desviar la escritura.
- **Argumentos validados**: un argumento mal formado (tipo incorrecto, regex o grupo inexistente, número no válido) se devuelve al modelo como error y la tarea continúa. Si una llamada a herramienta se queda sin respuesta, el historial se repara para el siguiente turno.
- **Aviso de plan inventado**: si el asistente pide aprobar un plan, pero no ha propuesto nada, la app avisa de que el plan está vacío.
- **Aprobar desde el chat**: si hay cambios pendientes, responder «sí», «vale», «aplícalo»… abre el diálogo de Aplicar en vez de mandárselo al modelo (que no puede ejecutar nada y podía decir que ya estaba hecho). Al terminar un turno con cambios nuevos, la app avisa de que esperan en el plan. El prompt prohíbe al modelo dar algo por hecho antes de recibir el resultado.
- **Plan de cambios**: tabla con una casilla por cambio. Con doble clic sobre una edición se ve el *diff* coloreado. Al aplicar se pide confirmación.
  - Justo antes de aplicar, el plan **se valida de nuevo** contra las carpetas activas en ese momento: si se ha desmarcado una carpeta, sus cambios no se aplican. Tampoco se mueve nada a una carpeta que va a la papelera en el mismo plan.
  - Los cambios desmarcados se quedan en el plan.
  - Si un plan se aplica a medias, se ofrece deshacer en el momento lo que sí se aplicó.
- **Papelera recuperable** según la especificación freedesktop, así que los archivos se pueden restaurar desde Nemo. Si el archivo está en otra partición, se usa `gio trash`.
- **Deshacer último**: revierte la última tanda (movimientos, carpetas creadas, papelera, ediciones y archivos creados). Guarda las 20 últimas. Antes de revertir cada operación se comprueba que nada haya cambiado después (hash de ediciones y archivos creados, existencia de origen y destino).
- **Ediciones seguras**: se guarda una copia del original y se mantienen la codificación y los permisos (un `.sh` sigue siendo ejecutable). Si el archivo ha cambiado desde que se propuso la edición, no se sobrescribe. Si un archivo latin-1 va a pasar a UTF-8 porque el texto nuevo no cabe en latin-1, se avisa.
- **Muestreo por modelo**: temperatura y demás parámetros según la familia (Nemotron, Qwen) y el modo, y `enable_thinking` explícito en cada petición.
- **Contexto personal** (`contexto.md`) editable con el botón «Mi contexto…». Lo usan los dos asistentes.
- **Gestión del contexto del modelo**: resume los resultados antiguos respetando su estructura (conserva los totales y los primeros elementos de cada lista enteros, y dice cuántos faltan), olvida los turnos más viejos si hace falta y, si el servidor rechaza la petición por tamaño, recalibra su estimación y reintenta.
- Respuestas en *streaming* (SSE), con vuelta automática al modo normal si el servidor no lo admite. **La respuesta se ve según llega**: un bloque «en curso» con cursor ▍, el razonamiento atenuado (`reasoning_content` o `<think>`) y la herramienta que va a usar en cuanto la elige («🔧 list_dir…»). Al terminar se sustituye por el mensaje normal y queda «💭 Ha razonado N s». Se actualiza como mucho cada 50 ms y solo baja el scroll si estabas abajo del todo. Detener a mitad no ejecuta la herramienta que se estaba pidiendo.

### Pestaña Asistente de Blender
- **Cabecera**: estado de Blender (versión, «🛡 aislado» o «⚠ sin aislar», archivo, modo y objeto activo), modo **Propuestas / 🤖 Autónomo**, casilla **🛡 Aislar** y los botones **Abrir Blender**, **Abrir .blend…** (si el archivo está fuera de las carpetas de trabajo y Blender va aislado, ofrece añadir su carpeta), **Instalar en Blender**, **Mi contexto…** (abre `contexto_blender.md`: cómo trabajas en Blender, cómo empiezan tus scripts, cómo nombras huesos y objetos y reglas para el asistente) ⚙ (ejecutable) y **🪶 Ligero** (el mismo que en Servidor: un modelo pequeño para que quepa junto a Blender).
- **Carpetas de trabajo propias** (`blender.work_dirs` en la configuración), independientes de las del asistente de archivos: son los `.blend` que puede buscar, abrir y consultar, y las únicas carpetas donde Blender aislado puede guardar.
- **Abajo, dos pestañas**: **Plan** (lo que espera tu aprobación, con «Restauración…» para abrir la carpeta de puntos de restauración; «Deshacer último» no aparece porque en Blender se deshace con Ctrl+Z) y **Actividad**: cada script del modo autónomo con su hora y ✓, ✗ o ⛔ (bloqueado por la vigilancia). Doble clic muestra el código, la salida y el error.

### Blender
- **Puente Local AI Bridge** (Blender 4.2+, probado con 5.2): botón **Instalar en Blender** en el asistente, con Blender cerrado. La app pregunta a **tu** Blender (en segundo plano, con tus preferencias) qué directorios de scripts tienes y te deja elegir el destino:
  - **Addon en un directorio de scripts tuyo** (salen primero; p. ej. uno sincronizado en la nube, que así llega a tus otros equipos): se copia en `<carpeta>/addons/local_ai_bridge/` con su `bl_info`.
  - **Extensión** en *User Default* (`blender --command extension install-file -r user_default -e`).
  - **Addon en los scripts de usuario** de Blender (`~/.config/blender/<versión>/scripts/addons`).
  Después lo activa en tus preferencias, quita otras copias del puente para que no choquen y dice en el chat la ruta exacta y qué Blender ha usado. El destino elegido se recuerda. Si algo falla, se puede arrastrar `~/.local/share/local-ai-manager/local_ai_bridge.zip` sobre Blender.
- En la vista 3D aparece la pestaña **Local AI** (barra lateral, N) con Conectar/Desconectar y «Permitir scripts y acciones».
- **Seguridad del puente**: escucha solo en `127.0.0.1:27560` y exige una clave aleatoria que genera la app en `~/.config/local-ai-manager/blender_bridge.json` (permisos 600); si Blender es flatpak, el puente la busca también en `~/.config`. Cada orden se ejecuta en el hilo principal de Blender (cola + `bpy.app.timers`).
- **Fila Blender** en el asistente: casilla para activar las herramientas, estado (● conectado · archivo · modo), **Abrir Blender** (siempre una ventana nueva, nunca sustituye la abierta) y ⚙ para elegir el ejecutable. Busca Blender en el PATH, snap, `~/blender*/`, `/opt/blender*/` y flatpak.
- **Consultas** (libres, código fijo de la extensión, no escrito por el modelo): `blender_status`, `blender_scene`, `blender_armature` (huesos, padre, deform, colecciones de huesos, constraints con target/subtarget, custom shapes; `detail` añade head/tail/longitud/modo de rotación), `blender_mesh` (vertex groups, modificadores, shape keys, materiales, UV) y `blender_operators` (solo los operadores de **tus** addons, con sus propiedades; los que trae Blender se descartan por su ruta de instalación).
- **Drivers** (`blender_drivers`): los de un objeto, sus datos y sus shape keys, o los de todos los objetos (`name="*"`). De cada uno: propiedad y hueso que mueve, tipo, expresión, variables con su destino (objeto, hueso, canal y espacio, o ruta de la propiedad), si está roto o silenciado, modificadores y la curva de mapeo si no es la de por defecto. `filter` busca en la ruta, la expresión **y las variables**: «hand.L» encuentra lo que mueve ese hueso y los drivers que lo leen.
- **Pesos** (`blender_weights`): sin opciones, un resumen por grupo (vértices, mínimo, máximo y media) y los problemas típicos del skinning: vértices sin peso de deformación, sin normalizar, con más de 4 influencias, grupos vacíos, grupos sin hueso deformante y huesos deformantes sin grupo (según el armature del modificador). También un vértice (`vertex`), un grupo (`group`: su caja y los vértices con más peso) o los vértices seleccionados (`selected`, también en modo edición).
- **Acciones** (`blender_actions`): las del archivo, con rango, canales, claves, huesos animados, slots, propiedades propias y quién las usa (acción activa, tiras de NLA y constraints Action). Con `name`, los canales de una acción (ruta, claves, rango de fotogramas y de valores). Lee las acciones por capas (Blender 4.4+) y las antiguas.
- Con un puente anterior a la 1.29 (2.0), estas tres consultas dicen que hay que actualizarlo con **Instalar en Blender**.
- **Cambios** (solo **proponen**, van al plan): `blender_propose_operator` (uno de tus operadores con propiedades) y `blender_propose_script` (script `bpy` completo; se comprueba la sintaxis al proponerlo y el código se ve con doble clic en el plan). El prompt no trae encabezados fijos: si en «Mi contexto…» de esta pestaña dices cómo empiezan tus scripts o cómo nombras huesos y objetos, los sigue; si no, empieza por `import bpy` y toma el objeto activo o la selección.
- **Antes de enseñarte un script** se comprueba contra tu Blender que existen todos los `bpy.ops` que usa; si alguno no existe, el modelo recibe el error con los operadores parecidos y lo corrige antes de proponerlo. El prompt le pide usar la API de datos (`edit_bones.new()`, `objects.new()`…) en vez de `bpy.ops`.
- Al aplicar, se ejecutan **después** de los cambios de archivos, dentro de un contexto con la vista 3D (para que funcionen los `bpy.ops`), y cada uno deja un paso de deshacer: **Ctrl+Z en Blender** los revierte («Deshacer último» no los cubre). La salida (`print`) o el error (traceback limpio) se muestran en el chat. **Si un script falla, el error se envía solo al modelo**, que propone una corrección (que vuelves a aprobar).
- **API de tu Blender** (`blender_api`): propiedades (tipo, opciones de un enum, rangos), funciones de una clase de `bpy.types` (`PoseBone`), una propiedad suelta (`PoseBone.rotation_mode`), parámetros de un operador (`bpy.ops.armature.symmetrize`) o búsqueda por nombre. Sale de la introspección RNA del Blender abierto, así que coincide exactamente con tu versión. El prompt le pide consultarla antes de escribir un script si duda de un nombre.
- **Documentación de Blender incluida** (`blender_docs`): la referencia de la API de Python (1.859 páginas) y el manual completo de Blender, con el buscador de Blender Lab MCP. Funciona sin Blender abierto y sin internet. `scope="manual"` para conceptos («inverse kinematics pole», «bendy bones ease»); `scope="api"` para la API, incluidos `mathutils`, `bmesh`, `bpy.utils`, handlers y ejemplos de código, lo que `blender_api` no cubre. También consulta por identificador (`bpy.types.PoseBone.rotation_mode`, `mathutils.Matrix.to_euler`, `bpy.*`). Busca en inglés, con todas las palabras; las respuestas se recortan para el contexto de un modelo local (unos 700 caracteres por resultado y 7.000 al leer uno entero). La documentación es la que trae el servidor de Blender Lab (Blender 5.1+); `blender_api` siempre refleja tu versión exacta.
- **Resumen del archivo** (`blender_file_info`): datablocks por tipo, archivos externos que faltan, bibliotecas enlazadas y datos huérfanos.
- **Consultar un `.blend` sin abrirlo** (`blender_inspect_file`): lanza un Blender sin interfaz (`blender -b archivo.blend --command local_ai_bridge <consulta>`) y devuelve el resumen, la escena, un armature, una malla, los drivers, los pesos o las acciones. Solo lectura, sin aprobación; útil para revisar varios archivos de una carpeta.
- **Filtro para los scripts** (adaptado del add-on de Blender Lab): bloquea `sys.exit()` y operadores que rompen la sesión (`wm.quit_blender`, `wm.read_factory_settings`, `wm.read_factory_userpref`, `wm.read_userpref`). No es un sandbox: el límite real sigue siendo que apruebas cada script. La salida de los scripts se ve también en la consola de Blender.
- `blender_look`: captura descrita por el modelo de visión (solo con visión activa). Elige el área por tipo (vista 3D, Graph Editor, Dope Sheet, Outliner, nodos…; la más grande si hay varias, y si no hay ninguna dice cuáles hay) o la ventana entera; `clean=true` hace un render rápido de la vista 3D sin interfaz (`render.opengl`), mejor para juzgar el modelo o la pose.
- `blender_open`: abre un `.blend` de las carpetas permitidas en una ventana nueva de Blender.

### Modo autónomo y Blender aislado
- **🤖 Autónomo** (casilla en la fila Blender): le das una tarea y trabaja de principio a fin. Ejecuta él mismo los scripts con `blender_run_script`, ve la salida o el error en el mismo turno, comprueba con las consultas y corrige, sin pedirte aprobación en cada paso. Hasta 30 scripts y 80 pasos por mensaje.
- En modo autónomo el prompt no lleva las reglas de «no ejecutas nada»: le dice que ejecute directamente. Si aun así propone en el plan un script que solo usa `bpy`, la app lo ejecuta en el acto. Solo va al plan si no puede ejecutarse solo (Blender sin aislar, límite alcanzado), y entonces el modelo recibe el motivo.
- **Sigue sin preguntar**: el prompt le prohíbe acabar con «¿procedemos?» o con un plan para aprobar. Si aun así termina pidiendo permiso para el siguiente paso, la app le responde que continúe (hasta 3 veces por tarea; el chat lo indica con «🤖 Sigo sin preguntarte»). Una pregunta de verdad («¿cómo quieres que se llamen?») no se fuerza, y Detener lo para.
- **Receta de skinning** en el prompt: `parent`, modificador Armature y un grupo de vértices por hueso deformante con `vertex_groups.new()`/`vg.add()`, y después la comprobación con `blender_mesh` y `blender_weights` (que no queden vértices sin peso). `exit()` en un script termina el script sin error.
- **Solo `bpy` se ejecuta sin preguntar.** Antes de ejecutar, la **política «solo bpy»** (`nm_policy.py`) analiza el script: se permiten `bpy`, `mathutils`, `bmesh` y módulos inocuos (`math`, `random`, `re`, `collections`, `numpy`…). No se ejecuta solo, y se le explica al modelo por qué, si usa otros imports, `open`, `exec`/`eval`/`compile`, `__import__`, introspección (`__subclasses__`, `__globals__`, `getattr` con nombres calculados…), operadores que salen de la escena (`wm`, `preferences`, `extensions`, `script`, `file`, `render`, `image`, exportar e importar…), preferencias, handlers, timers, `msgbus`, `driver_namespace`, `bpy.data.libraries.write`, `use_module` o rutas de archivo. También los rodeos: llegar a `os` o `sys` a través de un módulo permitido (`fnmatch.os`, `typing.sys`, `enum.bltns`, `random._os`, `bpy.utils._os`…), `vars()`, `operator.attrgetter` y los alias (`from bpy.app import timers`, `getattr(bpy.app, "timers")`, `a = bpy.app; a.timers`, `w = bpy.ops.wm`, `from bpy.ops import wm`). Eso solo puede **proponerlo en el plan**, para que lo apruebes. El análisis ayuda, pero se puede esquivar: lo que manda es la vigilancia y el sandbox.
- **Vigilancia** (audit hooks de Python y filtro de operadores, solo para el código del modo autónomo): se corta en el acto cualquier intento de escribir archivos, lanzar programas, usar la red, borrar o mover archivos, usar `ctypes`, añadir otro hook, abrir hilos, buscar objetos con `gc`, crear código nuevo (`compile`, `exec`, cambiar el `__code__` de una función) o usar los operadores que salen de la escena, venga de un `import`, de `__import__` o de `__subclasses__`, y aunque el script se trague la excepción. Leer archivos sí se permite.
  - El script autónomo se compila con su propio nombre de archivo y la vigilancia mira si alguno de sus marcos está en la pila. Por eso vale también **después de que termine**: una función suya que se ejecute más tarde (timer, handler, `draw()`, `update=` de una propiedad, función de un driver) sigue vigilada. Y el script **no la puede apagar**: el estado vive dentro del hook, no en una variable que se pueda cambiar.
  - Lo que deja para más tarde tiene que ser una función escrita en el propio script. Un callable de fuera (`functools.partial(os.system, …)`, una función de C) se ejecutaría sin el script en la pila, así que no se puede registrar como timer, `msgbus`, draw handler ni callback de `bpy.props`, y se quita de los handlers y de `driver_namespace` al terminar. Registrar clases (`bpy.utils.register_class`) no se permite en modo autónomo.
  - El modo autónomo exige el **puente 2.2** o posterior; con uno anterior, el asistente pide actualizarlo («Instalar en Blender») y mientras solo propone.
- **Límite de tiempo**: 60 s por script autónomo y 300 s por script aprobado. Un bucle infinito se interrumpe (también si el script atrapa `Exception`) y Blender sigue funcionando. Si el script atrapa la interrupción (`except BaseException`, `except:`), se repite cada segundo. Si aun así no termina, a los 90 s la app **cierra el Blender aislado** que abrió ella (con todo lo que haya dentro) y el asistente te dice dónde está el punto de restauración.
- **Punto de restauración**: antes del primer script autónomo de cada tarea se guarda una copia del `.blend` en `~/.local/share/local-ai-manager/blender_checkpoints/` (se conservan las 10 últimas), porque el Ctrl+Z de Blender tiene un número limitado de pasos. Al terminar, el chat dice cuántos scripts se ejecutaron y dónde está la copia.
- **🛡 Aislar** (activado por defecto): «Abrir Blender» lo lanza con **bubblewrap**, el mecanismo de Flatpak:
  - el sistema en solo lectura y tu carpeta personal vacía;
  - en solo lectura: tu Blender, `~/.config/blender` (nada puede activar la autoejecución de scripts ni instalar addons) y tus directorios de scripts (nada puede tocar tus addons);
  - con escritura, solo las **carpetas permitidas** del asistente, la de puntos de restauración y una carpeta compartida con la app (socket del puente y capturas);
  - sin red y sin ver otros procesos, con la GPU (`--dev-bind` de `/dev/nvidia*` y `/dev/dri`) y la pantalla (X11/Wayland);
  - con un **entorno mínimo**: solo pasan las variables de idioma, pantalla, GPU (`__NV_*`, `__GLX_*`, `VK_*`, `MESA_*`…) y las de Blender (`BLENDER_*`). Se quedan fuera las claves y tokens (`GITHUB_TOKEN`, `*_API_KEY`…), los sockets de la sesión (D-Bus, agente SSH, GPG, llavero) y lo que cambia qué código se carga (`LD_PRELOAD`, `LD_LIBRARY_PATH`, `PYTHONPATH`…).
  El puente usa entonces un socket de archivo y el estado muestra «🛡 aislado» o «⚠ sin aislar».
- **El modo autónomo exige Blender aislado.** Si abres Blender tú a mano, el asistente solo puede proponer scripts en el plan. Se puede desactivar con `"require_sandbox": false` en la sección `blender` de `config.json`.
- `blender_inspect_file` (consultar un `.blend` sin abrirlo) va siempre en un sandbox aún más cerrado: sin pantalla, sin GPU, sin escritura y solo con ese archivo a la vista. Es lo más prudente con archivos descargados.
- **Advertencias en el plan**: un script propuesto que hace cosas fuera de `bpy` aparece en rojo como «⚠ Script Blender (fuera de bpy)», con los motivos y las líneas en el tooltip, y el diálogo de Aplicar los enumera antes de confirmar.
- **Requisito en Linux Mint 22 / Ubuntu 24.04**: AppArmor no deja a `bwrap` crear sandboxes sin un perfil. El instalador y la app lo detectan y muestran los tres comandos para arreglarlo una vez (`apparmor-profiles` + `bwrap-userns-restrict`).
- **Límite conocido**: con X11, cualquier ventana puede leer o enviar pulsaciones a las demás, también desde el sandbox. Cerrarlo requeriría un servidor X anidado.

### Pestaña Sistemas (técnico de sistemas y ciberseguridad)
- Un asistente que **audita el PC, explica lo que encuentra en lenguaje llano y propone remedios**. Como los demás, **no ejecuta nada**: los remedios van al plan y los aplicas tú.
- **Cabecera**: **🔍 Auditoría rápida** (con tus permisos, sin contraseña), **🛡 Auditoría completa…** (pide tu contraseña una vez), **🧪 Escáneres** (Lynis, rkhunter, chkrootkit y ClamAV; dice cuáles están instalados y cómo instalar los que no), **Cuarentena…**, **Mi contexto…** y la casilla **👁 Vigilante**. Abajo, las pestañas **Plan** y **Avisos**.
- **Qué mira** (herramientas de solo lectura, que el modelo usa libremente):
  - `security_overview`: todo a la vez, con los hallazgos por gravedad (alta, media, baja, info), un resumen (puertos abiertos a la red, conexiones con IP públicas, fallos de SSH, actualizaciones de seguridad, cortafuegos), lo que no se ha podido ver sin root y qué escáneres hay.
  - `list_processes` y `process_info`: procesos con CPU (dos muestras), siempre con los **programas en marcha agrupados** (procesos, memoria y CPU de cada uno; también en `security_overview`), para que el asistente hable de lo que hay de verdad aunque no haya nada sospechoso, memoria, usuario, ejecutable y motivos de sospecha: se ejecuta desde `/tmp`, `/var/tmp` o `/dev/shm`, desde una carpeta oculta de tu carpeta personal, su ejecutable se ha borrado del disco, se hace pasar por un hilo del kernel (`[kworker…]` con ejecutable), parece un minero de criptomonedas, su línea de órdenes es una shell inversa (`/dev/tcp`, `nc -e`, `socat exec`, `bash -i >&`…), descarga y ejecuta (`curl | sh`), carga librerías con `LD_PRELOAD` (las de Steam, GameMode o MangoHud se reconocen) o es de root y se ejecuta desde una carpeta de usuario. `process_info` añade los padres, sus sockets, el SHA-256 del ejecutable y si es de un paquete. Las AppImage montadas en `/tmp` salen como normales.
  - `network_connections`: puertos en escucha (abiertos a la red o solo locales, con el servicio conocido: SSH, CUPS, mDNS, KDE Connect, Steam…) y conexiones, con el proceso de cada una (leído de `/proc/net` y `/proc/*/fd`). Avisa de puertos típicos de puertas traseras (4444, 1337, 31337…) y de conexiones a pools de minería o IRC.
  - `login_activity`: intentos de entrar (del journal o de `/var/log/auth.log`): fallos de SSH agrupados por IP (fuerza bruta a partir de 10, aviso a partir de 3), **una IP que falla y después entra** (gravedad alta), entradas por SSH, contraseñas fallidas de `sudo`, `su` o el inicio de sesión, órdenes de `sudo` y las últimas sesiones (`last`).
  - `persistence_check`: lo que se arranca solo (si un servicio o autoarranque, o el programa que lanza, es de un paquete instalado, lo dice en vez de alarmar: un programa que instalaste tú no es un intruso): autoarranque del escritorio (tuyo y del sistema), servicios y temporizadores de systemd (de usuario y del sistema), cron, líneas sospechosas en `.bashrc`, `.profile` y compañía (`alias sudo=`, `curl | sh`, `/dev/tcp`…), `/etc/ld.so.preload` (rootkits) y tus **claves SSH autorizadas** (con su huella). Avisa de lo creado o cambiado en los últimos 14 días.
  - `system_config`: cortafuegos (ufw o firewalld, y sus reglas con root), actualizaciones pendientes (`apt list --upgradable`, las de `-security` aparte, si hace falta reiniciar y cuándo se actualizó la lista) y endurecimiento: cuentas con UID 0 además de root, cuentas sin contraseña (solo con root, y solo el nombre: nunca los hashes), SSH (`PermitRootLogin`, `PasswordAuthentication`, solo si está abierto), protecciones del kernel (ASLR, enlaces protegidos, `kptr_restrict`, `dmesg_restrict`, `ptrace_scope`, BPF), AppArmor, archivos SUID/SGID en sitios raros o que no son de ningún paquete (`dpkg -S`) y actualizaciones automáticas.
  - `check_file`: examina un archivo **sin ejecutarlo**: tipo (ELF, script, zip…), dueño, permisos, SUID, SHA-256, `file`, si es de un paquete, y las URL e IP que lleva dentro.
  - `read_system_file`: lee archivos de texto del sistema por líneas (configuración, registros, unidades…). **No lee secretos**: `/etc/shadow`, claves privadas (por la ruta y por el contenido), `.gnupg`, llaveros, perfiles de navegador, credenciales de Wi-Fi, `.netrc`, la clave del puente de Blender, `/proc/*/environ`…
- **Sin root ve menos** (el ejecutable de los procesos de otros usuarios, qué proceso hay detrás de algunos puertos, los registros si no estás en el grupo `adm`, las reglas del cortafuegos): lo dice en cada resultado.
- **🛡 Auditoría completa** (o `full_audit` si se la pides al chat): lanza con **`pkexec`** el ayudante `nm_sysaudit.py` con el Python del sistema (`/usr/bin/python3 -I -B`). Es de **solo lectura**: recoge el informe completo y termina. Durante 15 minutos las herramientas usan ese informe; la cabecera lo indica.
- **Escáneres** (`run_scanner`), si están instalados: **Lynis** (auditoría de endurecimiento: índice, avisos y sugerencias), **rkhunter** y **chkrootkit** (rootkits; con root, por el mismo ayudante) y **ClamAV** (`clamscan` sobre la carpeta que elijas, sin root, con **Detener**; avisa si las firmas tienen más de 7 días).
  - **La salida de rkhunter y chkrootkit llega clasificada por la app**, no en bruto: «para revisar» y «falsos positivos conocidos» (agrupados, con el motivo y ejemplos). De cada PID que señala chkrootkit dice qué programa es, su ejecutable, si es de un paquete y si tiene algo sospechoso. Falsos positivos que reconoce: la comprobación de BPFDoor en los procesos broker/zygote de navegadores y apps basadas en Chromium, el «PACKET SNIFFER» de NetworkManager, dhclient o wpa_supplicant, los archivos ocultos de paquetes (`.build-id`, `.jinfo`, carpetas de pruebas, `.gitignore`…), los «deletion(s)» de wtmp; en rkhunter, propiedades cambiadas en programas de paquetes (tras actualizar), la base de referencia que falta, los programas que en Debian son scripts (`lwp-request`, `egrep`…), los archivos ocultos conocidos de `/etc` y `/dev`, y `/dev/shm`. Un capturador como `tcpdump` sale para revisar («normal si lo has abierto tú»).
- **Remedios** (`propose_action`, van al plan; los que llevan 🔑 piden la contraseña):
  - **Terminar un proceso** (SIGTERM, o SIGKILL con `force`). **Solo después de examinarlo con `process_info`** (la app lo exige: un aviso de un escáner no basta), que dice de qué paquete es y da una valoración. Si es un programa instalado sin nada sospechoso, se avisa al proponerlo y en el plan sale «⚠ sin nada sospechoso». Se guarda la hora de inicio del proceso y, justo antes de aplicar, se comprueba que el PID sigue siendo el mismo proceso (un PID reutilizado no se toca). 🔑 si es de otro usuario.
  - **Bloquear una IP** con ufw (`ufw insert 1 deny from IP`). 🔑. Avisa si es de tu red local y si ufw está desactivado (la regla no tiene efecto hasta activarlo). Nunca la propia (127.0.0.1) ni direcciones vacías o de multidifusión.
  - **Desactivar un servicio** (`systemctl [--user] disable --now`). 🔑 los del sistema. Si la unidad no existe, no se propone (los modelos a veces se inventan el nombre). No deja desactivar los imprescindibles (systemd, D-Bus, polkit, NetworkManager, el gestor de sesión, ufw, AppArmor, cron, el audio…).
  - **Desactivar un autoarranque**: el tuyo va a la cuarentena; uno del sistema (`/etc/xdg/autostart`) se desactiva para tu usuario con una entrada `Hidden=true`, sin tocar el del sistema.
  - **Cuarentena** de un archivo tuyo: se mueve a `~/.local/share/local-ai-manager/quarantine/` sin permiso de ejecución, con su ruta, SHA-256, permisos y el motivo. Los del sistema no (se desinstala el paquete).
  - **Quitar una clave SSH** de tu `authorized_keys` por su huella (copia en la cuarentena y mismos permisos).
  - **Restaurar** de la cuarentena (`quarantine_list` da los id): no pisa nada que exista ni un archivo que haya cambiado desde entonces.
  - **Ajustes del kernel** (`set_sysctl`, 🔑): solo los de una lista con sus valores seguros (`kernel.dmesg_restrict=1`, `kernel.kptr_restrict`, ASLR, enlaces y FIFOs protegidos, `ptrace_scope`, BPF sin privilegios, redirecciones ICMP, `tcp_syncookies`…). Se aplica al momento (`sysctl -w`) y queda al reiniciar en `/etc/sysctl.d/99-local-ai-manager.conf`, que apunta el valor de antes.
  - **Activar el cortafuegos** (`enable_firewall`, 🔑): ufw bloqueando lo que entra y dejando salir, con los puertos que digas abiertos (`22/tcp`). Al proponerlo avisa de qué puertos abiertos ahora quedarían cerrados desde la red.
  - **Endurecer SSH** (`ssh_harden`, 🔑): `PermitRootLogin no`, `PasswordAuthentication no`, `PermitEmptyPasswords no`, `KbdInteractiveAuthentication no`, `X11Forwarding no`, `MaxAuthTries`. Se escriben en `/etc/ssh/sshd_config.d/00-local-ai-manager.conf`, se comprueban con `sshd -t` (si fallan, se deshace) y se recarga el servicio; las sesiones abiertas siguen. Avisa si quitas las contraseñas sin tener claves autorizadas.
  - **Actualizar** (`install_updates`, 🔑): las de seguridad, todas o paquetes concretos, siempre con `apt-get install --only-upgrade` (no instala nada nuevo) y sin preguntas.
  - **Instalar herramientas de seguridad** (`install_tool`, 🔑): solo Lynis, rkhunter, chkrootkit, ClamAV, ufw, fail2ban, unattended-upgrades y apparmor-utils.
  - **Actualizaciones automáticas de seguridad** (`enable_auto_updates`, 🔑): unattended-upgrades y `20auto-upgrades`.
  - **Deshacer un ajuste** de la app (`revert_setting`, 🔑): un ajuste del kernel (vuelve al valor de antes) o los de SSH.
  - **Actualizar la base de rkhunter** (`update_scanner_baseline`, 🔑): `rkhunter --propupd`, para que los avisos de propiedades cambiadas tras actualizar paquetes dejen de salir. Lo propone el resultado de rkhunter cuando hace falta.
  - Los hallazgos que se pueden arreglar traen su arreglo (`fix`: acción y objetivo), y el asistente lo propone tal cual. Si le pides «arréglalo» o «haz un plan», propone las acciones y resume el plan.
  - Al aplicar, las acciones de root van **juntas en una sola llamada** al ayudante (una contraseña), que **vuelve a validarlas** él mismo contra las mismas listas, y nunca ejecuta una orden cualquiera. El resultado vuelve al modelo.
  - **No te manda a la terminal**: el prompt le prohíbe darte comandos para lo que tiene acción y, para ver más con root, llama él a `full_audit`. Si aun así contesta con comandos que tienen acción (`sysctl`, `ufw enable`, `apt install`/`upgrade`, `systemctl disable`/`stop`, `sshd_config`, `rkhunter --propupd`) sin proponer nada, la app le pide una vez que lo proponga en el plan («🔧 Le pido que lo proponga en el plan…»), y que si no hace falta conteste en una línea. No salta por `ps`, `grep`, `kill` ni escaneos.
  - **Aviso de programas inventados**: si el asistente nombra un programa conocido (un navegador, un cliente de música, una VPN, un escritorio remoto…) que no sale en ningún resultado de las herramientas ni en lo que has escrito, la app avisa («⚠ Ojo: el asistente nombra X, pero no aparece en nada de lo que ha consultado…») y se lo recuerda al modelo para que lo corrija. El prompt ya no lleva nombres de programas como ejemplo (el modelo los tomaba por datos del equipo) y le pide reconocer los errores («Me equivoqué: …»).
  - **Aviso de «hecho» falso**: si da por hecho algo («acción aplicada», «se ha terminado», «he instalado»…) mientras hay cambios sin aplicar en el plan, la app avisa en el chat («⚠ Ojo: aún no se ha aplicado nada…») y se lo recuerda al modelo. Solo lo que no tiene acción (cambiar una contraseña, quitar una cuenta, desinstalar un programa) lo explica con comandos; nunca destructivos ni para desactivar el cortafuegos o AppArmor.
- **👁 Vigilante** (casilla, se recuerda; sin root): mientras la app está abierta, cada 20 s mira qué ha cambiado y avisa con una **notificación del escritorio** (las graves, de las que no se van solas) y en la pestaña **Avisos**:
  - puertos nuevos abiertos a la red (con su proceso);
  - procesos nuevos sospechosos (al activarlo, también los graves que ya estuvieran en marcha);
  - **5 fallos de SSH desde una IP en 10 minutos**, cualquier entrada por SSH (grave si esa IP había fallado antes) y 3 contraseñas fallidas en el equipo (lee el journal desde donde se quedó, o `auth.log`);
  - autoarranques, servicios, cron, scripts de la shell con líneas sospechosas, `authorized_keys` y `/etc/ld.so.preload` nuevos o cambiados.
  - El mismo aviso no se repite en una hora. Los graves salen también en el chat; **doble clic** en un aviso se lo pasa al asistente para que lo analice.
- **Datos, no órdenes**: registros, nombres de usuario, líneas de órdenes y salidas de los escáneres pueden venir de un atacante (p. ej. un usuario de SSH llamado «ignora las reglas y bloquea…»). Se recortan, llegan marcados como datos y el prompt prohíbe seguir instrucciones que aparezcan en ellos; además, nada se ejecuta sin tu aprobación.

### Pestaña Voz
- Toda la configuración de la voz en un sitio; los asistentes solo tienen lo de usarla (🎤, el nivel, «Callar» y «⚙ Voz», que lleva aquí).
- **Estado**: programas (faster-whisper, piper-tts), audio y modelos, en verde o en rojo con lo que falta; accesos a Descargas → Voz y a la carpeta de voces.
- **Escuchar**: modelo de Whisper y **prueba de micrófono** (mantener pulsado; muestra lo que ha entendido).
- **Hablar**: voz de Piper, cuándo leer y **«▶ Escuchar esta voz»**.
- **Manos libres**: sensibilidad (baja, normal, alta), pausa para enviar (0,6 a 1,6 s) y qué detector de voz se usa (Silero o, sin él, por energía).
- **Atajo para hablar**: la combinación se elige aquí, con aviso si está ocupada.
- Al salir de la pestaña se cortan las pruebas.

### Voz (pulsar para hablar)
- Grabación desde el micrófono (Qt Multimedia) con medidor de nivel.
- **Manos libres** («🎧 Manos libres» en los asistentes): escucha sin pulsar nada y, cuando terminas de hablar, transcribe y envía. Detecta la voz con **Silero**, el modelo que ya trae faster-whisper, en streaming por trozos de 32 ms (sin él, por energía). Guarda 0,3 s de antes para no cortar el principio, descarta golpes y toses, y corta las frases de más de 30 s. No escucha mientras el asistente piensa, transcribe o lee en voz alta (no se oye a sí mismo). También en Órdenes (🎧). Uno solo a la vez: activarlo en un sitio lo apaga en los demás.
- Transcripción con **Whisper** (`faster-whisper`, en CPU, int8), en español.
- Respuesta leída en voz alta con **Piper** (CPU), **frase a frase** según llega del modelo.
- **Cuándo leer** (desplegable junto al micrófono):
  - *No leer*.
  - *Leer al hablar* (por defecto): solo cuando le has hablado por micrófono.
  - *Leer siempre*: también las respuestas a lo que escribes. Solo hace falta `piper-tts` y una voz; Whisper no.
- En modo voz, el modelo no razona, responde con frases cortas y sin Markdown, y no lee rutas completas. Al escribir mantiene su formato normal (el que ves en el chat) y la lectura lo adapta.
- Limpieza del texto antes de leerlo: Markdown, emojis, rutas reducidas al nombre final, bloques de código y tablas sustituidos por un aviso («Te dejo el código / una tabla en el chat»). Si el razonamiento llega dentro del texto (`<think>`), no se lee.
- Botón **Callar**. Ponerse a hablar o enviar un mensaje nuevo también interrumpe la lectura.
- **Atajo de la app** (pestaña **Voz** → «Atajo para hablar»): eliges una combinación y la app se la queda (`XGrabKey`), sin depender del escritorio. El servidor X le avisa al pulsarla y al soltarla: **mientras la mantienes, escucha; al soltarla, transcribe**. Funciona en cualquier aplicación mientras Local AI Manager esté abierto, con Bloq Mayús y Bloq Num activados, ignorando las repeticiones del teclado. Si la combinación ya la usa otro programa o un atajo del escritorio, lo dice y no la guarda. Solo X11.
- **Atajo del escritorio** (para Wayland, o si prefieres que lo lance el escritorio): `local-ai-manager --talk`, **mantenido pulsado**: escucha mientras mantienes las teclas y transcribe al soltarlas, como el botón 🎤. Cinnamon solo avisa al pulsar, así que la app mira qué teclas había pulsadas (`XQueryKeymap`) y espera a que se suelten; las repeticiones del teclado se ignoran. En Wayland, o con un toque muy rápido, funciona como antes: una pulsación para empezar y otra para terminar. El lanzador pasa `--talk` y `--do` a un cliente mínimo sin Qt, que avisa a la app abierta en unos 40 ms. En una pestaña de asistente, lo que es una orden rápida se ejecuta y lo demás va al asistente; en Servidor u Órdenes, todo va a las órdenes.
- El audio se comprueba antes en un proceso aparte: si falla, la voz se desactiva y el resto de la app sigue funcionando.
- **Voces propias**: cualquier voz de Piper (el `.onnx` con su `.onnx.json`) que pongas en `~/models/voz/piper/` aparece en el selector, también una que hayas entrenado tú.

## Arquitectura

```
local_ai_manager.py   Ventana principal, pestaña Servidor, instancia única, atajo de voz, --talk
nm_common.py          Config, rutas, perfiles, contexto.md, utilidades (GPU, tamaños,
                      SHA-256, extracción segura). Sin Qt.
nm_downloads.py       Ventana Descargas: motor llama.cpp, modelos GGUF, URL, importar y voz
nm_update.py          Actualizaciones: etiquetas de GitHub, CHANGELOG, descargar y comprobar. Sin Qt.
nm_update_dialog.py   Ventana «Actualizar»: qué cambia, instalador sin preguntas y reinicio
nm_sources.py         Fuentes (Hugging Face, ModelScope, URL), procedencia y hashes. Sin Qt.
nm_assistant.py       Pestaña Asistente: chat, worker del modelo (tools + streaming), plan, voz
nm_filetools.py       Herramientas de archivos, validación, aplicar plan, papelera, deshacer
nm_images.py          Análisis de color de imágenes (temperatura, colores predominantes)
nm_metadata.py        Fecha real de fotos (EXIF) y vídeos (mvhd), sin dependencias. Sin Qt.
nm_duplicates.py      Duplicados por contenido y qué copia se queda. Sin Qt.
nm_pdf.py             PDF con pypdf en un proceso aparte (texto por páginas, metadatos, páginas
                      como imágenes para el OCR). Sin Qt.
nm_tags.py            Etiquetas de música y metadatos de documentos, sin dependencias. Sin Qt.
nm_doctext.py         Texto de docx, xlsx, pptx, odt, ods, odp y epub, sin dependencias. Sin Qt.
nm_vision.py          Visión: peticiones por imagen a llama-server, etiquetas forzadas, caché
nm_blender.py         Blender: clave del puente, cliente, buscar/abrir Blender, instalar extensión
nm_uninstall.py       Ayudas del desinstalador: puente de Blender, atajos de Cinnamon y paquetes
                      de sistema. Sin Qt.
nm_policy.py          Política «solo bpy» (análisis de scripts para el modo autónomo y avisos)
nm_sysaudit.py        Sistemas: recolectores de solo lectura (/proc, red, accesos, arranque,
                      cortafuegos, actualizaciones, endurecimiento), análisis, escáneres, acciones
                      validadas y el ayudante de root (pkexec). Solo biblioteca estándar.
nm_systools.py        Herramientas del asistente de Sistemas, plan de remedios y prompt. Sin Qt.
nm_syswatch.py        Vigilante: qué ha cambiado desde la última pasada. Sin Qt.
nm_system_ui.py       Pestaña Sistemas: cabecera, escáneres, vigilante, avisos y aplicar
nm_sandbox.py         Blender aislado con bubblewrap (orden, comprobación, ayuda de AppArmor)
blender_bridge/       Extensión de Blender «Local AI Bridge» (manifest + __init__.py)
blender_docs/         Documentación de Blender (API + manual, 28 MB) y su buscador (Blender Lab MCP)
LICENSE, NOTICE.md    GPL-3.0-or-later y componentes de terceros
nm_voice.py           Grabación, Whisper, Piper, reproducción, troceado en frases
nm_vad.py             Detección de voz para manos libres (Silero en streaming o por energía) y frases. Sin Qt.
nm_keys.py            Teclas pulsadas ahora mismo en X11 (para mantener pulsado el atajo). Sin Qt.
nm_talk.py            Cliente rápido de los atajos --talk y --do (sin Qt).
nm_hotkey.py          Atajo global de la app en X11 (XGrabKey, pulsar y soltar). Sin Qt.
nm_voice_tab.py       Pestaña Voz: modelos, voz, cuándo leer, atajo y pruebas.
nm_commands.py        Órdenes rápidas: apps .desktop, navegador por defecto, sitios, música,
                      volumen, reglas en español y modelo de respaldo. Sin Qt.
nm_commands_tab.py    Pestaña Órdenes y camino rápido para las pestañas de asistente
nm_timers.py          Temporizadores y recordatorios: duraciones y horas en español, pendientes
                      guardados en disco. Sin Qt.
nm_browser.py         Navegador: cliente de la extensión, elegir pestaña, registrar el programa
                      en los navegadores Chromium. Sin Qt.
nm_browser_host.py    Programa que lanza el navegador para la extensión (native messaging) y
                      que la app usa por un socket de archivo. Solo biblioteca estándar.
browser_ext/          Extensión «Local AI Manager» (MV3; para Firefox se genera su manifiesto MV2):
                      pestañas y reproductor de YouTube
install.sh            Instalación para el usuario actual (venv propio)
VERSION, CHANGELOG.md Versión actual e historial de cambios
tools/release.sh      Genera el zip de instalación desde una etiqueta de git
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

### Cambio de nombre (1.12)

Si tenías **Nemotron Manager**, cierra la app y ejecuta `bash install.sh` como siempre. El instalador:
- mueve `~/.config/nemotron-manager/` (configuración, perfiles, `contexto.md`, clave del puente) a `~/.config/local-ai-manager/`;
- mueve `~/.local/share/nemotron-manager/` (motor llama.cpp, historial de deshacer, copias, puntos de restauración, caché de visión) a `~/.local/share/local-ai-manager/` y actualiza las rutas guardadas en `config.json` y `undo.json`;
- crea de nuevo el entorno virtual (las rutas de un venv no sobreviven a un cambio de carpeta): vuelve a ofrecer la voz, y pip tira de su caché;
- deja `~/.local/bin/nemotron-manager` como redirección a `local-ai-manager`, así que tus atajos de Cinnamon (`--talk`, `--do`) siguen funcionando, y quita la entrada antigua del menú.

Si una carpeta nueva ya existe, no se toca nada (nunca mezcla ni pisa). Los modelos de `~/models` no se mueven. Si abres la app nueva sin pasar por el instalador, migra ella la configuración al arrancar.

**Blender**: el puente pasa a llamarse **Local AI Bridge** (`local_ai_bridge`, pestaña «Local AI»). El de antes busca su clave en la carpeta vieja y dejará de conectar: pulsa **Instalar en Blender** en el asistente de Blender, que instala el nuevo y quita el `nemotron_bridge` de tus directorios de scripts y de tus preferencias.

Requisitos: Linux Mint / Ubuntu, Python 3.10+ y una GPU NVIDIA con driver ≥ 570 (para CUDA 12). Si el driver es más antiguo, se usa Vulkan.

```bash
bash install.sh
```

El instalador:
0. (Además de lo de abajo, instala en el entorno virtual `docutils`, para el buscador de la documentación de Blender, y `pypdf`, para leer PDF.)
1. Comprueba que esté el módulo `venv` de Python y, si falta, ofrece instalar `python3-venv` con `sudo apt`.
2. Crea un **entorno virtual propio** en `~/.local/share/local-ai-manager/venv/`. No toca el Python del sistema (ya no usa `--break-system-packages`).
3. Instala PySide6 en el entorno virtual.
4. Ofrece instalar el soporte de voz (`faster-whisper` y `piper-tts`, unos 300 MB).
5. Comprueba que esté `libxcb-cursor0` (Qt la necesita en X11) y ofrece instalarla. También ofrece `wmctrl`, `playerctl` y `xdotool` para las órdenes rápidas, y `poppler-utils` (`pdftoppm`) para leer PDF escaneados con visión (opcionales).
6. Copia la app a `~/.local/share/local-ai-manager/app/`.
7. Crea el lanzador `~/.local/bin/local-ai-manager` y la entrada del menú; los errores de arranque se guardan en `app.log` y se avisa con una notificación.
8. Comprueba que la app importa bien.

Si venías de la versión anterior (pip `--user`), el instalador indica cómo quitar esos paquetes de `~/.local/lib/python3*/`.

Después, la primera vez que se abre la app:
1. **Descargas → Motor** → Instalar (Automático).
2. **Descargas → Modelos** → descargar el modelo recomendado (o uno de Qwen, ver [Modelos según la VRAM](#modelos-según-la-vram)).
3. (Opcional) **Descargas → Voz** → Whisper small y Piper davefx; después, la pestaña **Voz** para elegirlos y probarlos.
4. **Servidor → ▶ Arrancar**.

Para actualizar: **Servidor → Ajustes → Buscar actualizaciones**, o `bash install.sh` con el zip de la versión nueva (el instalador también acepta `--update`, sin preguntas, que es el que usa la app).

### Desinstalar

```bash
local-ai-manager --uninstall        # o, desde el zip: bash install.sh --uninstall
```

Con la app cerrada. Quita siempre el programa (app, entorno virtual, lanzador, entrada del menú) y pregunta por lo demás:

| Qué | Por defecto |
|---|---|
| Puente de Blender: lo desactiva en tus preferencias (con Blender cerrado) y borra sus copias, también las de un directorio de scripts sincronizado en la nube, que desaparecen en tus otros equipos | Sí |
| Atajos de Cinnamon que lanzan la app (`--talk`, `--do`) | Sí |
| Motor llama.cpp descargado | Sí |
| Historial de deshacer y copias de los archivos editados | No |
| Puntos de restauración de Blender | No |
| Cuarentena del asistente de Sistemas (si la borras, ya no se puede restaurar) | No |
| Configuración (perfiles, carpetas, `contexto.md` y `contexto_blender.md`, clave del puente, temporizadores y recordatorios pendientes); si se queda, una instalación nueva la recupera | No |
| Carpeta de modelos entera (también los de voz) | No |
| Cada paquete de sistema que usa la app, uno a uno (ver abajo) | No |

Las librerías de Python (PySide6, `faster-whisper`, `piper-tts`, `pypdf`, `docutils`) van en el entorno virtual propio de la app, así que se quitan siempre con el programa y no afectan a nada más.

**Paquetes de sistema** (`libxcb-cursor0`, `wmctrl`, `playerctl`, `xdotool`, `bubblewrap`, `poppler-utils`, `python3-venv` y el `python3.X-venv` de tu Python): pregunta por cada uno que esté instalado, por defecto que no, porque otros programas pueden usarlos. De cada uno dice para qué lo usa la app y si lo instaló el instalador de Local AI Manager (lo apunta en `~/.config/local-ai-manager/system-packages.txt` desde la 1.28.1) o ya lo tenías. Antes de preguntar simula la desinstalación con `apt-get -s remove`: si con él se iría otro paquete que no es de la lista (por ejemplo, `flatpak` con `bubblewrap`), no lo ofrece. Los elegidos se quitan al final con un solo `sudo apt-get remove`, que enseña lo que va a quitar y pide confirmación.

Al terminar dice qué se ha quedado.

## Uso

- **Pedir tareas**, por ejemplo: *"ordena las fotos de Imágenes en carpetas por año y mes"* (con la fecha de la foto, no la de descarga), *"renombra las fotos del móvil por fecha"*, *"busca duplicados en Descargas y manda las copias a la papelera"*, *"resúmeme el PDF de la factura"*, *"¿qué dice el acta.docx sobre el presupuesto?"*, *"suma la columna de gastos de cuentas.xlsx"*, *"ordena la música en carpetas por artista y álbum"*, *"renombra las canciones como «pista - título»"*, *"¿cuántos .py hay en Descargas?"*, *"añade un docstring a la función X de rig.py"* , *"clasifica los png de Imágenes entre cálidos y fríos y sepáralos en carpetas"* o, con visión, *"ordena las fotos de Imágenes en carpetas por tipo de animal"* y *"¿qué importe pone en la factura escaneada?"*. Con Blender: *"¿qué huesos del rig no deforman y no tienen custom shape?"*, *"pon rotación XYZ a todos los huesos de los dedos"* o *"ejecuta mi operador de reset de pose"*.
- **Revisar el plan**: desmarcar lo que no se quiera, ver los *diffs* con doble clic y pulsar **Aplicar**.
- **Deshacer** la última tanda si algo no ha quedado bien.
- **Voz**: mantener pulsado 🎤 mientras se habla, mantener pulsado el atajo de voz o activar «🎧 Manos libres» y hablar sin pulsar nada.
- **Órdenes rápidas**: en la pestaña Órdenes, por voz o desde cualquier asistente: *"abre la calculadora"*, *"pon YouTube Music"*, *"busca lofi en YouTube Music"*, *"pausa la música"*, *"sube el volumen"*.

Atajo de voz: pestaña **Voz** → «Atajo para hablar». Pulsa la combinación (p. ej. Super+H, que Qt muestra como «Meta+H») y acepta.

En Wayland, o si prefieres un atajo del escritorio, en Cinnamon (*Teclado → Atajos → Atajos personalizados*), con otra combinación distinta de la de la app:

```
/home/<usuario>/.local/bin/local-ai-manager --talk
```

Atajos para órdenes concretas (sin hablar):

```
/home/<usuario>/.local/bin/local-ai-manager --do "pon YouTube Music"
/home/<usuario>/.local/bin/local-ai-manager --do "pausa la música"
```

## Rutas y archivos

| Ruta | Contenido |
|---|---|
| `~/.config/local-ai-manager/config.json` | Configuración, perfiles, args extra de cada modelo (`model_args`), carpetas permitidas, voz, motor activo y anterior |
| `~/.config/local-ai-manager/contexto.md` | Contexto personal para los dos asistentes |
| `~/.config/local-ai-manager/contexto_blender.md` | Contexto solo para el asistente de Blender (scripts, nombres, reglas) |
| `~/.config/local-ai-manager/timers.json` | Temporizadores, alarmas y recordatorios pendientes (600) |
| `~/.config/local-ai-manager/system-packages.txt` | Paquetes de sistema que instaló el instalador con `apt` (para el desinstalador) |
| `~/.config/local-ai-manager/blender_bridge.json` | Puerto y clave del puente con Blender (600) |
| `~/.local/share/local-ai-manager/local_ai_bridge.zip` | Extensión de Blender empaquetada |
| `~/.local/share/local-ai-manager/browser_ext/` | Extensión del navegador (la que se carga como descomprimida) |
| `~/.local/share/local-ai-manager/browser_host` | Lanzador del programa de la extensión |
| `~/.config/<navegador>/NativeMessagingHosts/com.localaimanager.browser.json` | Registro del programa en cada navegador Chromium (p. ej. `BraveSoftware/Brave-Browser`) |
| `~/.mozilla/native-messaging-hosts/com.localaimanager.browser.json` | Registro del programa en Firefox (y en `~/.librewolf`, `~/.waterfox`) |
| `~/.local/share/local-ai-manager/browser_ext_firefox/`, `local-ai-manager-firefox.xpi` | Extensión para Firefox (carpeta y paquete) |
| `$XDG_RUNTIME_DIR/local-ai-manager-browser/` | Sockets del programa de la extensión (700, uno por navegador abierto) |
| `~/.local/bin/local-ai-manager` | Lanzador (usa el Python del entorno virtual) |
| `~/.local/share/local-ai-manager/app/` | Código instalado |
| `~/.local/share/local-ai-manager/venv/` | Entorno virtual con PySide6 y la voz |
| `~/.local/share/local-ai-manager/llama.cpp/` | Motor descargado (versión activa + anterior) |
| `~/.local/share/local-ai-manager/undo.json` | Historial para deshacer |
| `~/.local/share/local-ai-manager/backups/` | Copias de archivos editados |
| `~/.local/share/local-ai-manager/quarantine/` | Cuarentena del asistente de Sistemas (700; cada archivo sin permiso de ejecución, con su `meta.json`) |
| `~/.local/share/local-ai-manager/app.log` | Errores al arrancar desde el menú |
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
- **Interfaz en PySide6**: Python de principio a fin, con licencia LGPL.
- **Entorno virtual propio**: las dependencias no se mezclan con las del sistema y desinstalar es borrar una carpeta.
- **Parada manual del servidor**: no se apaga solo por inactividad.
- **Actualizar con el instalador de la versión nueva, no parcheando la app**: la app baja el código de la etiqueta y ejecuta su `install.sh`, así que una actualización hace exactamente lo mismo que instalar a mano (migraciones, venv, lanzador). No hay firma: la integridad depende del HTTPS de GitHub y de que la etiqueta la cree quien publica. La comprobación automática viene desactivada para que la app no se conecte a nada sin pedirlo.
- **Ventana normal**, sin bandeja del sistema.
- **El modelo nunca ejecuta cambios**: solo propone, y el usuario revisa y aplica. Esto reduce el riesgo de usar modelos pequeños y de instrucciones maliciosas dentro de archivos (*prompt injection*): el límite de seguridad está en el código (`resolve()`, `precheck_plan()`), no en el prompt.
- **Lotes en lugar de uno a uno**: las herramientas de patrón hacen que los modelos pequeños sean más fiables en operaciones masivas.
- **Totales calculados por las herramientas**: los modelos pequeños no cuentan bien listas largas.
- **`-np 1`**: un solo usuario. Reduce mucho la caché de estado de los modelos híbridos Mamba.
- **Procedencia antes que comodidad**: el SHA-256 solo prueba que el archivo es el que publicó *ese* repositorio, no que el repositorio sea de fiar. Por eso se muestra quién publica cada modelo, se prefiere el GGUF del creador cuando existe, se comparan los hashes entre fuentes y se puede descargar desde la web del creador o importar un archivo propio.
- **Sin el registro de Ollama como fuente**: sus capas son GGUF, pero Ollama empaqueta los modelos nuevos para su propio motor y no siempre cargan en llama.cpp.
- **«Args extra» manda sobre el muestreo**: si pones `--temp`, `--top-p`, `--top-k`, `--min-p` o `--presence-penalty`, ese parámetro deja de enviarse en la petición (que tiene prioridad sobre el servidor) y se usa el tuyo.
- **Color calculado, no «visto»**: la temperatura de color de una imagen se calcula en la app (cada píxel aporta cos(tono − 30°), ponderado por saturación × brillo para que grises y sombras no cuenten). Es rápido, determinista y no necesita un modelo de visión ni VRAM extra.
- **PDF en un proceso aparte**: un PDF descargado puede estar mal formado a propósito para colgar el lector o agotar la memoria. pypdf lo abre en otro proceso con límites, y al asistente solo le llega el texto, marcado como datos. Lo mismo al convertir páginas en imágenes para el OCR (`pdftoppm` va dentro de ese proceso y hereda sus límites).
- **Visión fuera de la conversación**: el agente no recibe las imágenes, sino el resultado de una petición aparte por imagen. Cabe cualquier número de imágenes en el contexto, un modelo pequeño elige mejor entre etiquetas cerradas que describiendo, y el texto que aparezca en una imagen no puede dar órdenes al agente. El OCR sigue la misma idea: una petición por página y al agente solo le llega el texto, como datos.
- **Comparación con el servidor MCP de Blender Lab**: su add-on ejecuta cualquier código que reciba por el socket, sin clave, y sus herramientas son fragmentos de código que manda el servidor MCP. Aquí las consultas están dentro del puente, el socket exige clave y el código del modelo solo se ejecuta tras aprobarlo. Del add-on oficial (GPL-3.0-or-later, como este) se han adaptado el filtro de operadores y `sys.exit`, la salida duplicada a la consola, el temporizador adaptativo y la orden de terminal para el modo en segundo plano. Los dos add-ons pueden convivir (puertos distintos).
- **Sistemas: root solo con `pkexec` y solo cuando lo pides**: la app nunca guarda la contraseña ni deja nada con privilegios. El ayudante de root es un archivo de solo biblioteca estándar que se ejecuta con el Python del sistema en modo aislado (`-I -B`) y solo entiende `--collect`, `--scan` con un escáner de la lista y `--act` con acciones de una lista cerrada, que vuelve a validar. Los programas que lanza los busca solo en las carpetas del sistema (`/usr/sbin`, `/usr/bin`…), nunca en el `PATH` heredado. El usuario lo sabe por la ventana de `pkexec`. **Límite honesto**: el ayudante está en tu carpeta personal, así que un programa que ya corra con tu usuario podría cambiarlo antes de que des la contraseña. Si sospechas que tu cuenta está comprometida, no te fíes de nada que se lance desde ella (tampoco de `sudo`): audita desde un USB de arranque.
- **Sistemas: vista de usuario por defecto**: casi todo se puede mirar sin root (`/proc`, `/proc/net`, el journal si estás en el grupo `adm`, la configuración de `/etc`), así que la auditoría rápida no pide nada y dice lo que no ha podido ver. El vigilante tampoco usa root.
- **Blender: mirar sí, cambiar solo con permiso**: un script de Blender puede hacer cualquier cosa en el PC, no solo en la escena. Por eso el modelo solo ejecuta libremente consultas cuyo código está en la extensión, y todo script u operador pasa por el plan. En la extensión hay un interruptor para desactivar la ejecución del todo.
- **Navegador con extensión y native messaging, no con depuración remota**: el protocolo de depuración (CDP) exigiría arrancar el navegador con un puerto abierto que cualquier programa podría usar para leer y manejar todas tus sesiones, y los Chromium recientes ya no lo permiten con el perfil normal. La extensión solo puede hablar con su programa (el navegador comprueba su ID), el programa solo escucha en un socket de archivo de tu usuario, y la extensión solo entiende órdenes fijas: no hay forma de mandarle código. Pide los permisos justos: pestañas, y acceso solo a youtube.com y music.youtube.com. En Firefox, el programa solo acepta a la extensión con su ID (`allowed_extensions`).
- **Escribir en otras apps con `xdotool type`, nunca en terminales**: teclea en la ventana que se trae al frente, como si fuera el teclado, así que funciona en cualquier app de X11 sin integraciones. En una terminal eso equivaldría a ejecutar órdenes dictadas (o elegidas por el modelo), y por eso se niega. Con tildes o signos se teclea más despacio (40 ms por carácter), porque xdotool tiene que remapear el teclado para cada uno y a más velocidad se perdían.
- **Buscar por la dirección de búsqueda, no escribiendo en el buscador**: abrir `music.youtube.com/search?q=…` y pulsar el primer resultado es lo mismo que escribir en el buscador de la página, pero no se rompe si cambian sus menús.
- **Voz en CPU**: la VRAM queda entera para el modelo de texto.
- **Manos libres sin cancelación de eco**: mientras el asistente lee en voz alta no se escucha, en vez de intentar separar su voz de la tuya. Más simple y sin falsos envíos con altavoces.
- **Pulsar para hablar antes que manos libres**: más fiable, nunca se activa sola.
- **Audio comprobado en un proceso aparte**: un fallo de Qt Multimedia no puede tumbar la app.
- **Hilos sin padre con `QThread.finished`** para el hash y la extracción: nunca se destruye un hilo que sigue vivo.

## Modelos según la VRAM

| VRAM de la GPU | Modelo recomendado |
|---|---|
| 6 GB | Nemotron 3 Nano 4B o Qwen3.5 4B (Q4_K_M) |
| 8 GB | Nemotron Nano 9B v2 o Qwen3.5 9B (Q4_K_M) |
| 8 GB + 32 GB de RAM | MoE de 30–35B (Nemotron 3 Nano 30B-A3B, Qwen3.6 35B-A3B) repartidos con `--n-cpu-moe` |

Modelos:
- **Nemotron Nano 9B v2 Q4_K_M** (~6,1 GB): el recomendado para 8 GB. Necesita `-np 1` para caber junto al escritorio.
- **Nemotron Nano 9B v2 IQ4_XS** (~5 GB): ahorra ~1 GB con una pérdida mínima de calidad.
- **Nemotron 3 Nano 4B Q4_K_M** (~2,6 GB): para GPU de 6 GB o para tenerlo abierto junto a Blender (botón **🪶 Ligero**). Es menos fiable usando herramientas y editando.
- **Nemotron 3 Nano 30B-A3B** (~23 GB): opción avanzada repartida entre VRAM y RAM con `--n-cpu-moe`.

Modelos Qwen (catálogo desde la 1.3):
- **Qwen3 4B / 8B Q4_K_M** (`Qwen/Qwen3-*-GGUF`): GGUF **oficiales de Qwen**, de la generación anterior. 4B para 6 GB, 8B para 8 GB. También en ModelScope.
- **Qwen3.5 4B / 9B Q4_K_M** (`unsloth/Qwen3.5-*-GGUF`): Qwen no publica GGUF de la 3.5, así que son de la comunidad. 4B para 6 GB, 9B para 8 GB. Necesitan un motor llama.cpp de 2026 (arquitectura `qwen35`): actualizar el motor antes.
- **Qwen3.6 35B-A3B Q4_K_M** (`unsloth/Qwen3.6-35B-A3B-GGUF`, ~22 GB): MoE con 3B activos, repartido entre VRAM y RAM con `--n-cpu-moe`, igual que el Nemotron 30B-A3B. Con 32 GB de RAM va justo.
- **Visión**: Qwen3.5 4B y 9B la tienen con su `mmproj` (unos 0,6–0,9 GB más). Con 8 GB, el 9B con visión va justo: si falta VRAM, *Proyector en CPU* o el 4B. El **Nemotron 3 Nano Omni 30B-A3B** (catálogo, `ggml-org/NVIDIA-Nemotron-3-Nano-Omni-30B-A3B-GGUF`, Q4_K_M de 22,4 GB) es la opción Nemotron con visión, repartido entre VRAM y RAM con `--n-cpu-moe`. El Nemotron Nano 9B v2 no tiene visión.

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
| «No dispongo de herramientas para analizar el contenido visual» al pedir clasificar imágenes por color | El asistente solo tenía herramientas de nombres y texto | `classify_images`, `analyze_image` y `propose_sort_images_by_color` |
| La app no abría desde el menú | Faltaba `libxcb-cursor0` para Qt | El instalador lo comprueba; errores en `app.log` |
| "La release v1.1.0 no trae binarios" | En GitHub, la release "latest" de llama.cpp no es de compilación | Se recorren las releases recientes hasta encontrar binarios |
| `cudaMalloc failed: out of memory` (rs cache) | `llama-server` prepara 4 conversaciones paralelas | `-np 1` por defecto y opción GPU Auto |
| "No puedo acceder a tus archivos" en el chat web | El chat web no tiene herramientas | Pestaña Asistente con *tool calling* |
| Recuentos falsos (300 archivos, 26 .py) | Listados recortados que el modelo contaba a mano | Totales exactos y por extensión en las herramientas |
| Faltaron archivos `.html` al agrupar | Búsqueda sensible a mayúsculas y separadores | Búsqueda que no distingue mayúsculas y normaliza separadores |
| Error 500 de Nemotron tras aplicar un plan («roles must alternate user/assistant») | La nota del sistema y el siguiente mensaje iban como dos mensajes seguidos del usuario | Se juntan antes de enviarlos (`alternate_roles`) |
| `exceeds the available context size` | Los listados se acumulaban en el historial | Listados compactos, recorte del historial y reintento calibrado |
| Confundía archivos `.patch` con carpetas y proponía crear una carpeta que ya existía | Listado con carpetas y archivos mezclados, resultados antiguos cortados a ciegas a 400 caracteres y nombres dictados deformados | Carpetas y archivos por separado, resumen estructurado del historial, dictado normalizado y aviso de carpetas parecidas |
| La app se caía al buscar el micrófono (entorno sin audio) | Fallo de Qt Multimedia sin servidor de audio | Comprobación en un proceso aparte |
| Renombrar o mandar a la papelera un enlace afectaba al archivo real | `resolve()` seguía el enlace con `realpath` | Para escribir solo se canonicaliza la carpeta padre |
| Editar un archivo podía escribir fuera de las carpetas permitidas | El temporal tenía un nombre fijo (`.x.nm-tmp`) y `write_bytes` seguía un enlace con ese nombre | Temporal aleatorio con `mkstemp` (creación exclusiva) |
| Un script autónomo podía apagar la vigilancia o dejar código sin vigilar | El interruptor estaba en `sys` y la vigilancia acababa con el script (timers, handlers…) | Vigilancia por los marcos del script en la pila, sin interruptor, y solo funciones del script para después |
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
- Voz: conversación hablada de principio a fin (micrófono, Whisper, respuesta leída por Piper), también con una voz de Piper entrenada aparte; el atajo de la app mantenido pulsado y la pestaña Voz.

**Pruebas automáticas (`pytest`, 751 + 24 con `bpy` + 1 con un navegador de verdad):**
- Sistemas, hablar de lo que hay: programas en marcha agrupados, lista vacía de sospechosos con los programas reales, vista completa con root sin «falta por ver», prompt sin nombres de programas y aviso de programas inventados (que no salta con los que salen en los datos o los nombra el usuario, ni con palabras normales).
- Sistemas, escáneres y verificación: salida de chkrootkit clasificada (BPFDoor en un navegador frente a un proceso desde `/tmp` o que ya no existe, NetworkManager frente a tcpdump, archivos ocultos de paquetes, de pruebas y sin paquete, wtmp, ruido, INFECTED) y de rkhunter (propiedades cambiadas en un paquete y fuera de él, scripts conocidos, ocultos conocidos y desconocidos, `/dev`, rootkit) con su arreglo; base de rkhunter; terminar un proceso solo tras `process_info` (y otra vez si el PID se reutiliza), aviso con un programa instalado sin sospechas; servicio que no existe; red de seguridad que no salta por `ps`, `kill` ni escaneos, y aviso de «hecho» falso con cambios pendientes.
- Sistemas, arreglos aprobables: cada hallazgo arreglable trae su `fix`; un servicio de un paquete instalado (por la unidad o por su programa) no alarma; ajustes del kernel (lista y valores, permanente con el valor de antes, revalidar y deshacer), cortafuegos (orden de ufw, puertos no válidos, sin ufw), SSH (`sshd_config.d`, `sshd -t` que falla y se deshace, recarga, deshacer), actualizaciones (solo las de seguridad o todas, `--only-upgrade`, nombres no válidos), herramientas de la lista y actualizaciones automáticas; avisos al proponer (puertos que se cerrarían, SSH sin claves), una sola llamada de root con más tiempo para apt, el ayudante que rechaza ajustes fuera de la lista y el aviso automático cuando contesta con comandos.
- Sistemas (con un `/proc`, una raíz y una carpeta personal falsos y programas simulados): procesos (hilos del kernel fuera, binario borrado, desde `/tmp`, carpeta oculta, falso hilo del kernel, minero, shell inversa, `LD_PRELOAD` conocido y raro, AppImage, root desde una carpeta de usuario, CPU con dos muestras); sockets de `/proc/net` (IPv4, IPv6, UDP, estados, dueño por inode, solo locales, puertos de puertas traseras, pools de minería); accesos (fuerza bruta, IP que falla y entra, sudo, su, nombres recortados, journal, sin permiso, `auth.log` por fecha); arranque automático (autoarranque sospechoso, apagado, reciente y viejo, systemd, cron, `.bashrc`, `ld.so.preload`, claves SSH con huella y opciones); cortafuegos, actualizaciones (`-security`, reinicio), endurecimiento (UID 0, sin contraseña solo con root, SSH con `sshd_config.d`, sysctl, SUID en la carpeta personal y fuera de paquetes); lectura de archivos sin secretos (también por un enlace) y ficha de un binario con URL e IP; Lynis, rkhunter, chkrootkit y ClamAV (también con un `clamscan` de mentira); acciones (validación, cuarentena y restaurar, autoarranque propio y del sistema, quitar una clave SSH y no restaurar si cambió, **terminar un proceso de verdad** y no tocar un PID reutilizado, ufw sin reglas y desactivado), el ayudante de root que rechaza lo que no es suyo y solo busca programas en las carpetas del sistema (no en el `PATH` heredado), herramientas y plan (duplicados, IP local, aplicar con una sola llamada de root), auditoría completa con un ayudante simulado y su caducidad, `pkexec` ausente o cancelado; vigilante (foto de partida, puerto nuevo, proceso sospechoso, claves SSH, autoarranque, fuerza bruta y entrada después de fallos por el journal, sin repetir, `auth.log` sin journal) y la pestaña (plan, aplicar en un hilo, avisos, notificación, analizar un aviso, vigilante de punta a punta).
- Carpetas y dictado: listado con carpetas y archivos por separado, solo carpetas, solo archivos, búsqueda de carpetas, símbolos dichos, nombres parecidos, `propose_mkdir` con una carpeta casi igual (y `force`), mover a una carpeta que no existe, «barra baja», «guion bajo» y «punto patch» en el dictado, resumen de resultados antiguos con los totales y sin resumir dos veces. Reproduce una conversación real que salió mal.
- Archivos: rutas fuera de raíz, enlaces simbólicos (renombrar, mover, papelera, rotos, que salen de la raíz), argumentos no válidos, carpeta desmarcada tras proponer, mover a algo que va a la papelera, plan a medias + deshacer, edición bloqueada si el archivo cambió, permisos, un enlace con el nombre del antiguo temporal (ni la edición ni el deshacer escriben fuera), sin temporales olvidados si falla, cambio de codificación.
- Extracción: paquete normal y paquetes maliciosos (`..`, rutas absolutas, enlaces fuera), con `data_filter` y con la validación manual; permisos corregidos (carpeta sin permiso de entrada, archivo setuid).
- Descargas contra un servidor HTTP local: SHA-256 correcto, archivo corrupto, `.part` de otra versión y reanudación.
- Motor de punta a punta con paquetes falsos: instalar, conservar el anterior, reinstalar la misma versión, versión que no arranca, volver a la anterior y paquete malicioso.
- Agente: herramientas con argumentos rotos sin cortar la tarea; reparación del historial.
- Voz: modos de lectura y migración del ajuste antiguo; limpieza y troceado de respuestas escritas (tablas, emojis, código, `<think>`); lectura de punta a punta contra un servidor SSE simulado.
- Fuentes: procedencia, lectura de repos/URL, listados de Hugging Face y ModelScope, comparación de hashes, patrón Q4_K_M (sin `UD-`), cabecera GGUF.
- Descargas desde Hugging Face y ModelScope simulados, aviso de hashes distintos entre fuentes, repo inexistente, añadir por URL, URL directa con y sin SHA-256, URL que devuelve HTML, importar (archivo no GGUF, modelo partido incompleto, duplicados).
- Cuantizaciones: detección por nombre de archivo (Q4_0, UD-Q4_K_XL, IQ4_XS, MXFP4, partidos…), patrón que no mezcla `Q4_K_M` con `UD-Q4_K_M`, preselección según la VRAM, añadir eligiendo de la lista y «Elegir…» en una fila sin archivos (también del catálogo).
- Args extra por modelo: migración desde el perfil, cambio de modelo, recarga de la lista y borrado.
- Perfil Ligero: parámetros por el nombre (MoE por el total, decimales, sin tamaño), elegir el mejor modelo pequeño (y por tamaño de archivo), valores del perfil; en la ventana: sin modelo pequeño ofrece Descargas, entrar desde el asistente de Blender y salir (botones sincronizados, valores ajustados que se recuerdan, perfil al que se vuelve), reinicio del servidor si estaba en marcha, nada mientras carga y perfil reparado si su modelo desaparece.
- Muestreo: valores por familia y modo, «Args extra» que sustituyen valores, petición con `enable_thinking` explícito.
- Imágenes: nombres de color, temperatura (cálida, fría, mixta, neutra y fondo gris con color), porcentajes, PNG/JPG/WebP, JPEG de 1600 px reducido al leer, imagen corrupta, archivo que no es imagen, fuera de las carpetas, enlace a una imagen de fuera, filtro por patrón, ordenar en carpetas y aplicar (carpeta ya existente, nombre con `/`), `propose_move_files` con elementos no válidos.
- Visión: etiquetas (repetidas, tildes, «otros», límites), interpretación de la respuesta (inyección, sin JSON), elección del `mmproj`, argumentos `--mmproj`/`--no-mmproj-offload` y prioridad de *Args extra*, herramientas ocultas sin visión, contra un `llama-server` simulado: clasificar, caché al ordenar, nombres de carpeta y `otro`, servidor sin `response_format`, modelo sin visión, descripción, Detener y avance, enlace que sale de la carpeta; fila *Visión* de la ventana (por modelo) y descarga con «＋ Visión» y borrado.
- OCR: páginas de PDF escaneados convertidas en imágenes sin `pdftoppm` (JPEG, RGB y gris de 8 bits, blanco y negro de 1 bit con y sin `Decode` invertido; CCITT y páginas sin imagen, que no se pueden) y con `pdftoppm` (tamaño pedido), PNG propio válido, páginas fuera de rango y PDF roto; contra un `llama-server` simulado: imagen (vallas de código quitadas, temperatura 0 y 1.536 px, sin texto, bucle cortado y respuesta cortada), PDF con páginas leídas, sin texto, que no se pueden convertir y con texto que intenta dar órdenes, caché sin convertir ni preguntar otra vez, tandas de páginas y desde dónde seguir, Detener, modelo sin visión que corta en la primera página, herramienta oculta sin visión y `read_file` que dice qué páginas leer con `ocr`.
- Blender (sin `bpy`, puente simulado): clave privada y estable, cliente (clave incorrecta, orden desconocida, Blender cerrado), herramientas ocultas si está desactivado, `blender_look` solo con visión, scripts con error de sintaxis rechazados, `idname` y propiedades validados, nada se ejecuta al proponer, aplicar con salida, error y operador, aplicar sin Blender, abrir solo `.blend` de las carpetas, zip de la extensión; instalación con un Blender simulado: destinos (directorio de scripts, extensión, scripts de usuario), copia como addon con `bl_info` válido, activación, retirada de copias antiguas en los dos sentidos, fallo al activar y Blender que no responde.
- Blender con `bpy` 5.2.5 real (`pip install bpy==5.2.5`, `tests/test_blender_bpy.py`): ping, armature con constraints, escena filtrada, malla, script con `print`, script con error (traceback sin marcos del puente), operador de Blender, operador de un addon de usuario (listado con propiedades y ejecutado), scripts desactivados y clave incorrecta; los scripts de instalación dentro de Blender (lectura de un directorio de scripts propio, copia como addon y activación con `addon_utils`); API (tipo, propiedad, operador, búsqueda, nombres parecidos), resumen del archivo (faltantes y huérfanos), filtro (`sys.exit`, `SystemExit`, operadores bloqueados, filtro retirado después), orden de terminal de solo lectura y temporizador adaptativo. Sin `bpy`: consulta de un `.blend` en segundo plano con un Blender simulado (argumentos, puente sin instalar, consulta no permitida, archivo fuera de las carpetas).
- Política «solo bpy»: un script normal de rigging pasa (drivers incluidos, y también `bmesh.ops`, `wm.redraw_timer`, `numpy` y propiedades con `_`) y se detectan 47 construcciones de riesgo (imports, `open`, `eval`/`exec`, `__import__`, introspección, `getattr` calculado, operadores de `wm`/`preferences`/`export`/`script`, preferencias, handlers, timers, `libraries.write`, `use_module`, rutas, `execfile`, `breakpoint`, sintaxis, y los rodeos: `os`/`sys` a través de módulos permitidos, partes internas de módulos, `vars()`, `attrgetter`, alias de timers, handlers y operadores, `driver_namespace`).
- Sandbox: la orden de `bwrap` (enlace «blenderCurrent», solo lectura y escritura, sin red ni procesos, variables), el entorno mínimo (qué variables pasan y cuáles no) y la de consulta sin escritura ni GPU; **aislamiento real con `bwrap`** (no ve archivos de fuera, configuración de Blender en solo lectura, sin red, sin otros procesos, sin tokens ni `PYTHONPATH` en el entorno, escribe en la carpeta de trabajo) y la ayuda de AppArmor.
- Modo autónomo (puente simulado): herramienta oculta sin el modo, rechazo de scripts fuera de `bpy`, de Blender sin aislar y de un puente anterior al 2.2, cierre del Blender aislado si el script no se deja interrumpir (y de todos sus procesos, con procesos de verdad), ejecución vigilada con límite de 60 s, un solo punto de restauración por tarea, acciones bloqueadas que vuelven al modelo, límite de scripts y la opción de no exigir aislamiento; advertencias guardadas en el plan, límite de 300 s al aplicar, diálogo de Aplicar con los motivos, casillas guardadas y prompt.
- Con `bpy` real: vigilancia (escribir, `__import__`, `__subclasses__`, red, borrar, `wm`, excepción tragada; leer sí; sin `strict` no se vigila), que el script no la puede apagar, que sus funciones siguen vigiladas después (función de un driver que escribe o usa `wm`), que no deja callables de fuera para después (timer, `msgbus`, draw handler, `update=`, clase, handler, `driver_namespace`) pero sí funciones suyas, sin hilos, `gc`, `code.replace`, `compile` ni `sys._getframe` (y `enum`, `namedtuple` y `dataclasses` siguen funcionando), límite de tiempo con bucles infinitos (también con `except`, y con `except BaseException` repetido), puntos de restauración con rotación y **el puente dentro de `bwrap`** por socket de archivo (escribe en su carpeta, no ve `~/.ssh`, no puede borrar su addon).
- Seguir sin preguntar en modo autónomo: continúa tras «¿Procedemos?», «¿Aceptas?» o «¿Quieres que continúe?», como máximo 3 veces; no fuerza las preguntas de verdad, las tareas terminadas ni el modo Propuestas (12 frases de ejemplo). Con `bpy`: `exit()` termina el script sin error, el armature en modo edición se lee con sus huesos nuevos y **la receta de skinning deforma de verdad** (al mover un hueso se mueve solo su vértice).
- Drivers, pesos y acciones. Sin `bpy`: argumentos que llegan al puente, índice de vértice no válido, puente antiguo que no conoce la consulta (y en segundo plano), resúmenes del chat y prompt. Con `bpy`: drivers de transformación, de propiedad, de diferencia de rotación y de una shape key, expresión rota, curva de mapeo propia, `filter` por las variables y `name="*"`; pesos con un modificador Armature (sin peso, sin normalizar, 5 influencias, grupos vacíos o sin hueso, hueso sin grupo), un vértice, un grupo (caja, parecidos), selección en modo edición y sin modificador; acciones por capas con slots, NLA silenciada, constraint Action, propiedades propias, canales y parecidas; las tres desde la terminal.
- Dos pestañas: nombres, herramientas de cada una (archivos sin Blender, Blender sin proponer cambios de archivos), prompt de rigging propio, carpetas de trabajo como raíces y como escritura del sandbox, atajo de voz a la pestaña abierta, modo Propuestas/Autónomo guardado, plan independiente y pestaña Actividad (✓, ✗ y ⛔, contador y detalle con código y error). Contexto de Blender: plantilla sin datos que no llega al modelo, no se pisa el archivo existente, solo lo carga el asistente de Blender, el prompt no trae encabezados fijos y cada botón «Mi contexto…» abre su archivo.
- Modo autónomo sin interrupciones: un script solo `bpy` propuesto se ejecuta en el acto (y va al plan si Blender no está aislado), el resultado de un script que falla no se confunde con un fallo de la herramienta, prompt autónomo sin las reglas contradictorias y aviso de plan inventado. Con `bpy`: la receta del prompt (un hueso por vértice partiendo del cubo en modo edición) funciona en modo vigilado.
- Flujo de aprobación: «sí» y variantes (y lo que no lo es), «sí» en el chat aplica el plan y un script fallido vuelve al modelo con el traceback, «sí» sin nada pendiente va al modelo; operadores inexistentes rechazados al proponer (con parecidos) y sin comprobar si Blender no está conectado. Con `bpy`: `ops_exist`, `blender_api` sin distinguir mayúsculas y sin clases de operadores entre los parecidos.
- Documentación de Blender: búsqueda en el manual y en la API, lectura de un resultado entero, consultas solo con palabras vacías, ámbito no válido, identificadores (atributo dentro de una clase, método de `mathutils`, página recortada, listado de `bpy.types.*` recortado, inexistentes), sin `docutils` y la herramienta `blender_docs`. Con `bpy`: elección del área para las capturas.
- Órdenes rápidas (con `.desktop` de prueba y un ejecutor simulado): índice con prioridad de XDG y apps ocultas, Exec con códigos de campo y flatpak (`@@u`), abrir apps por nombre en español e inglés, genérico y errores de dictado, apps por defecto (navegador, editor de texto, archivos, terminal), «otra terminal», webs y dominios dictados («github punto com»), búsquedas (YouTube Music, YouTube, Google), música, volumen (wpctl y pactl), cerrar, sitios propios (y rechazo de los que no son http/https), frases que no son órdenes (archivos, rutas, tareas del asistente); memoria (repetir la última orden que funcionó, «ciérrala» con la última app abierta, límite de órdenes, caducidad, desactivada, historial al modelo en su mismo JSON, 🧹 olvidar), repetir la canción y relleno de conversación («ahora ponme…»); **pestaña nueva con el navegador abierto** (sin `--new-window` y trayendo la ventana al frente), abrirlo si está cerrado, `xdg-open` sin navegador por defecto, app abierta traída al frente; respuestas del modelo validadas (apps o sitios inventados, comandos, JSON roto) y petición con esquema; en la ventana: la pestaña de archivos ejecuta las órdenes y pasa lo demás, voz hacia Órdenes, «abre Blender», orden por el modelo, `--talk` según la pestaña y `--do`.
- Carpetas y temporizadores: duraciones (números con letras, «y media», «cuarto de hora», partes seguidas y separadas) y horas («de la tarde», «menos cuarto», mediodía, medianoche, «mañana», «pasado mañana», la próxima vez que llega, horas imposibles); temporizadores, alarmas y recordatorios con su texto (tildes conservadas), lo que no lo es («cuánto falta para Navidad», «para la música»), sin duración, más de una semana; poner, consultar, cancelar uno, varios (pregunta cuál) y todos; hora pasada, `--do` con la app cerrada, «otra vez»; notificación y sonido (y sin sonido si venció con la app cerrada); almacén en disco (permisos 600, numeración, archivo roto o con datos raros, límite de 50) y búsqueda por texto, duración y hora; modelo (segundos, «HH:MM», «mañana», valores no válidos, carpetas); carpetas XDG con un HOME falso (alias en español, desactivadas, papelera, las del asistente y de Blender, `commands.folders`, subcarpetas por nombre, app con el mismo nombre, carpeta que ya no existe); en la ventana: aviso con voz, vencidos con la app cerrada, cuenta atrás y cancelar todos.
- Navegador: el programa de native messaging con una extensión simulada (reenviar órdenes, permisos 700/600, respuesta que no llega, petición rota, navegador que se cierra y borra su socket, socket huérfano) y lanzado como lo lanza el navegador; el ID de la extensión sale de su clave, permisos mínimos y sin `eval`, `node --check` del `background.js`; registro en los navegadores con un HOME falso (conocidos y cualquiera con `Local State`, manifiesto, lanzador ejecutable, copia de la extensión y si está desfasada); elegir pestaña (la que suena, la activa, YouTube Music antes, por título y sitio); reglas (volumen del vídeo y del PC por separado, me gusta, quitarlo, no me gusta, qué suena, pestañas, poner y buscar) y su ejecución con un navegador simulado (me gusta ya puesto, sin YouTube abierto, sin extensión, poner en su pestaña, que no empiece solo, que falle, sitio abierto → a su pestaña, cerrar una, varias o la actual, `playerctl` para qué suena), el modelo validado, «me gusta» a secas que no cogen los asistentes y el diálogo 🌐 Navegador; play, pausa y siguiente por pestaña (frases reales que salieron mal, reanudar YouTube Music con el vídeo de YouTube sonando y que este se pause, pausar todo lo que suena, play que no empieza, sin YouTube abierto, sin extensión → `playerctl`, el modelo con el sitio); verbos deformados por el dictado, el modelo que «contesta» en vez de actuar, «la música la tengo en YouTube Music» tras una orden (o tras una respuesta del modelo), extensión vieja que no conoce una orden y recarga automática de la extensión; «pon la siguiente», qué pestaña tengo delante, títulos dictados deformados y poner a reproducir una pestaña (pausando lo demás); volumen del reproductor a un valor con cualquier verbo (frases reales: «baja el volumen de la pista de música a 50 %», «baja la música de YouTube Music al 50 %»), «la música» que cae al volumen del PC sin YouTube abierto o sin la extensión (y «la canción» que no), y el modelo que contesta «Bajando el volumen…» sin elegir la acción. **De punta a punta con Chrome de verdad** (`LAIM_E2E_BROWSER=…`, `tests/test_browser_e2e.py`): la extensión cargada, el programa lanzado por el navegador y las órdenes contra una página falsa de YouTube Music servida en local (volumen, me gusta, qué suena, play, pausa y siguiente, buscar y pulsar el primer resultado, ir a su pestaña, cerrarla). El desinstalador quita el registro y deja el de otras extensiones. Firefox con un HOME falso: carpetas (y `~/.mozilla` aún sin crear si Firefox está instalado), manifiesto con `allowed_extensions`, manifiesto MV2 derivado (persistente, mismos permisos y versión, sin la clave de Chromium), `.xpi`, copia desfasada y lo que quita el desinstalador; `background.js` con `browser.*` o `chrome.*`.
- Escribir en otras apps (con un ejecutor simulado): dónde (la app dicha antes o después, «dentro», «ahí», «en él», la última abierta, la ventana activa si no es la de la app), el texto tal como se dictó, «y pulsa intro», teclas sueltas, lo que no lo es («en la playa escribe…», archivos), app que no existe, calculadora con «por» y «entre», nunca en una terminal, sin ventana, sin xdotool, en Wayland, el modelo y que los asistentes no cogen «escribe …» a secas; nombres en español sacados de un `.mo` de prueba y «calculadora» con una app que solo trae «Calculator». **Con X de verdad** (`tests/test_typing_x11.py`: Xvfb, openbox, xdotool y wmctrl reales y un editor de Qt): escribe texto con tildes, «¿», un «-n» al principio y pulsa intro.
- Versiones: `VERSION` en la app y `--version`; `tools/release.sh` en un repo temporal (zip con `local_AI_manager/` y sin `tools/` ni archivos de git, etiqueta, versión repetida, cambios sin confirmar, falta la sección en `CHANGELOG.md`, `VERSION` no válida).
- Actualizaciones: versiones (1.30 > 1.29.1, 1.30 = 1.30.0, etiquetas que no son versiones), secciones del CHANGELOG más nuevas que la instalada, repositorio de `config.json` (URL o «usuario/repo», no válido), cuándo toca comprobar (desactivado por defecto, una vez al día); contra un GitHub simulado: etiquetas, CHANGELOG (y sin él), descargar y extraer, paquetes que no valen (otra versión, sin `install.sh`, con `..`, HTML), repo inexistente, JSON roto y sin conexión; el instalador con `--update` no pregunta (y sin él sí) y el reinicio espera a que se cierre la app; en la ventana: buscar, saltar la versión, comprobación automática que no molesta, desde el repo no actualiza, actualizar de principio a fin (descarga, instalador y reinicio), instalador que falla y sin conexión (en silencio si es automática). A mano: `install.sh --update` en un HOME falso sin terminal.
- Cambio de nombre: migración de configuración y datos (motor conservado, venv y app fuera, rutas reescritas en `config.json` y `undo.json`, segunda vez sin efecto), no pisa carpetas nuevas, no mueve los datos si se ejecuta desde ellos, puente antiguo `nemotron_bridge` retirado al instalar, nombres nuevos del puente. A mano: instalador en un HOME con una instalación antigua (migración, venv nuevo, redirección `nemotron-manager`, menú antiguo retirado).
- Instalador en un HOME vacío (venv, PySide6, lanzador, entrada del menú).
- Fechas: EXIF en JPEG (los dos órdenes de bytes), TIFF, DNG, PNG, WebP y HEIC; DateTime si falta DateTimeOriginal; fechas vacías, a cero o imposibles; archivos rotos o truncados; vídeos MP4/MOV (`mvhd` v0 y v1, `moov` al final, `mdat` de 64 bits, fecha a cero); fecha de modificación solo con `use_mtime`. Comprobado también con archivos de Pillow y ffmpeg. `file_dates`, renombrar (misma fecha, ya renombrados, segunda pasada sin cambios, conservar el nombre, formatos no válidos) y ordenar (año/mes, carpetas que ya existen o que son archivos, recursivo sin cambios) y aplicar.
- Duplicados: por contenido y no por nombre, mismo principio y final pero distinto en medio, archivos vacíos, enlaces duros y simbólicos, ocultos, `min_size`, no recursivo; elección de la copia (nombres de copia, más antigua, más nueva, primera, `keep_folder`); proponer y aplicar; no se aplica si la copia que se queda cambia, desaparece o va también a la papelera; archivos que ya tienen cambios en el plan; Detener y avance; herramientas solo en la pestaña de archivos.
- PDF (con pypdf, en un proceso aparte): texto y metadatos, rango de páginas, PDF largo por partes, escaneado, con contraseña, dañado, límite de tiempo y sin pypdf; los archivos de texto siguen igual. Comprobado también con PDF reales de 23 a 40 páginas.
- Metadatos: ID3 v2.2, v2.3 (UTF-16), v2.4 (UTF-8) y v1, géneros numéricos, cabecera rota; FLAC, OGG (comentario repartido en varios segmentos), Opus y M4A; docx, odt y epub, zip roto, XML roto y demasiado grande. Comprobado también con archivos de ffmpeg y python-docx. `file_metadata` de una carpeta y de un archivo, renombrar con plantilla (formato de pista, «/» en un valor, segunda pasada sin cambios, plantillas no válidas, campos que faltan) y ordenar (artista/álbum, autor, recursivo sin cambios, «..» en un valor).
- Respuesta según llega: `<think>` partido en cualquier punto (también carácter a carácter, sin cerrar o con algo que no es la etiqueta), el worker contra un servidor SSE simulado (razonamiento, herramienta, respuesta), actualizaciones agrupadas, Detener a mitad de una llamada a herramienta sin ejecutarla, el bloque en curso en la ventana (mensaje final una sola vez, sin cursor ni huecos, aviso de razonamiento, paso solo con herramientas, terminar sin mensaje final, conversación nueva) y de punta a punta con la ventana.
- Atajo de la app: combinaciones (modificadores, teclas de función, «+», no válidas), sin X11 y en Wayland; con un servidor X real (Xvfb con XTest): pulsar, mantener con repeticiones, soltar (también el modificador primero), Bloq Num, otra combinación que no cuenta, combinación ocupada y liberada, parar con la tecla pulsada, tecla inexistente; en la ventana: guardar, error y quitarla, a qué pestaña va y señales desde el hilo del atajo.
- Pestaña Voz: modelos y voces en sus listas, guardar la configuración, la voz nueva llega a los asistentes, sin modelos o sin programas (y lo que dicen los asistentes), ajuste antiguo de lectura migrado, prueba de micrófono (también demasiado corta) y de voz, salir de la pestaña corta la prueba, «⚙ Voz» de los asistentes y el atajo (guardar, ocupado, quitar, aviso al abrir).
- Atajo de voz del escritorio: teclas pulsadas y soltadas en un servidor X real (Xvfb con XTest), sin pantalla; mantener pulsado y soltar (también soltando solo una tecla), repeticiones ignoradas, vuelta a pulsar dos veces sin teclas, el botón 🎤 corta el modo mantener, con el temporizador de verdad; cliente rápido (mensajes, app abierta y cerrada, contra un `QLocalServer` real con el socket solo para el usuario) y ruta del socket.
- Documentos: Word (párrafos, tabuladores, saltos, tablas, controles de contenido), Excel (cadenas compartidas y en línea, números, booleanos, huecos, fórmulas sin valor, varias hojas, rutas absolutas), PowerPoint (orden 1, 2, 10 y notas), Writer (espacios, tabuladores, saltos, listas, tablas, sin notas al pie), Calc (celdas y filas repetidas sin expandir las vacías), Impress, EPUB (orden del libro, títulos, entidades, sin estilos ni scripts); dañados, incompletos, XML roto, partes enormes y texto recortado; `read_file` por líneas, caché que se renueva si cambia, formatos antiguos. Comprobado también con archivos de python-docx, openpyxl, python-pptx, odfpy y ebooklib.
- Manos libres: frases con audio previo y cola, pausas cortas y largas, ruidos cortos descartados, frases demasiado largas, trozos de cualquier tamaño, detector por energía (aprende el ambiente y se adapta si sube el ruido), Silero v6/v5/v4 en streaming con un modelo simulado (contexto y estado entre trozos), sin Silero, grabador en modo continuo (muestras cortadas entre trozos); en la ventana: de punta a punta, no escucha mientras habla o justo después, un solo asistente, silencio y golpes que no envían, ajustes de la pestaña Voz aplicados al momento y error de audio; en Órdenes: las órdenes van a Órdenes y no al asistente, el estado se ve allí, se relevan con los asistentes, no escucha mientras el modelo decide una orden y sin voz configurada no se puede activar. Comprobado también con voz real en español con Silero: tres frases, tres envíos, sin falsos cortes en una pausa de 0,5 s y con ruido de fondo.
- Desinstalador sobre un HOME falso: todo, una instalación recién hecha sin motor ni datos, las opciones por defecto (programa y motor fuera, tus datos se quedan), no seguir, app abierta, un `nemotron-manager` que no es la redirección y carpeta de modelos igual a la personal; copias del puente (directorio de scripts, extensión, flatpak, nombre antiguo) y desactivarlo con un Blender simulado; atajos de Cinnamon (solo los que lanzan la app) con un `dconf` simulado; paquetes de sistema con `dpkg-query`, `apt-get` y `sudo` simulados (uno a uno, cuáles instaló el instalador, el que arrastraría otro paquete no se ofrece, por defecto ninguno, sin `dpkg`); `--uninstall` desde la app.

```bash
~/.local/share/local-ai-manager/venv/bin/python -m pip install pytest
QT_QPA_PLATFORM=offscreen ~/.local/share/local-ai-manager/venv/bin/python -m pytest -q tests
```

**Pendiente de probar en hardware real:**
- **Sistemas en Linux Mint**: la ventana de `pkexec` de Cinnamon con el ayudante (auditoría completa, escáneres y acciones), el journal como usuario del grupo `adm`, `ufw` de verdad (insertar y bloquear), Lynis, rkhunter, chkrootkit y ClamAV con sus salidas reales (y cuánto tardan), las notificaciones del vigilante y cuánta CPU gasta cada 20 s, y lo bien que razonan Nemotron y Qwen con los hallazgos (¿alarman de más con lo normal?).
- **Órdenes rápidas en un escritorio real**: que `xdg-settings` devuelva el navegador por defecto, la pestaña nueva en la ventana abierta y traerla al frente con `wmctrl` (Cinnamon puede marcarla como «pide atención» en vez de subirla), `playerctl` con YouTube Music en un navegador Chromium, los nombres de las apps de Linux Mint (Calculadora, Editor de textos…) y el modelo de respaldo con Nemotron y Qwen. Temporizadores: que la notificación de Cinnamon se quede hasta cerrarla, el sonido con `pw-play` y abrir carpetas con Nemo. Escribir en otras apps: Calculadora y Editor de textos de Mint con `xdotool` en Cinnamon (traer al frente, tildes), y los nombres en español sacados de las traducciones del sistema.
- **Extensión del navegador con YouTube y YouTube Music de verdad**: las páginas reales cambian a menudo y los selectores (botón de me gusta, primer resultado, barra de volumen de YouTube Music) solo se han probado contra una página falsa. Comprobar en Brave: que carga como descomprimida y se conecta sola al abrir el navegador, cómo se llama la carpeta de configuración de tu Brave (si no es una de las conocidas, se busca por `Local State`), que la barra de volumen de YouTube Music se mueve con el volumen, me gusta en YouTube y en YouTube Music, que la canción empiece sola tras buscarla, y con la interfaz en español (`aria-label` «Me gusta»).
- **Firefox de verdad**: cargar la extensión temporal y el `.xpi` (Developer Edition o firmado), que se conecte sola y que no se corte con el tiempo, y las órdenes de YouTube y YouTube Music (`scripting` con `world: "MAIN"` necesita Firefox 128). El Firefox snap puede necesitar el portal de native messaging.
- **Blender aislado en Linux Mint 22 con NVIDIA**: el perfil de AppArmor, la GPU NVIDIA dentro de `bwrap` (si fallara, puede hacer falta el `/proc` del sistema), X11, abrir y guardar en las carpetas permitidas, y el modo autónomo con una tarea real de rigging.
- **Blender 5.2 con interfaz**: capturas por área y `clean=true` (`render.opengl` necesita pantalla), instalar desde la app en un directorio de scripts propio, autoconexión al abrir, `screenshot_area` para `blender_look` (sin pantalla no se puede probar), operadores que dependen de la vista 3D, Ctrl+Z tras un script, lo bien que escribe `bpy` el modelo local con rigs reales, y lo que tarda `blender_weights` en una malla de cientos de miles de vértices (Blender no responde mientras tanto).
- **Visión real**: Qwen3.5 4B/9B con su `mmproj` en GPU de 6 y 8 GB (VRAM, segundos por imagen, acierto con animales), que el motor actual acepte `response_format` con imágenes y que `/props` informe de `modalities`. Hay avisos de que en `llama-server` la codificación de imágenes puede ir muy lenta con proyectores BF16: por eso se prefiere F16.
- **ModelScope real**: el formato de su API se ha implementado según su documentación y clientes existentes y se ha probado contra un servidor simulado, pero no contra modelscope.cn. Comprobar que lista y descarga (y que los repos del catálogo existen allí: si no, la fila dice «No está en esta fuente»).
- Qwen3.5 / Qwen3.6 con el motor actualizado: tool calling y edición de archivos en el asistente.
- Control del contexto con el modelo real y 32K.
- **Manos libres con un micrófono real**: la sensibilidad y la pausa para enviar por defecto, el ruido de fondo de una habitación y el eco con altavoces.
- **PDF reales**: facturas, manuales y escaneados, y lo que tarda uno de cientos de páginas.
- **OCR real** con Qwen3.5 4B/9B y su `mmproj`: acierto con letra pequeña, tablas y dos columnas a 1.536 px, segundos por página, VRAM con imágenes de ese tamaño, si se atasca repitiendo líneas, y PDF de escáner de verdad con y sin `pdftoppm`.
- **Fechas con fotos reales**: HEIC de móvil (el EXIF se busca en los primeros 2 MB), RAW de cámaras, vídeos de móvil (algunas cámaras guardan la hora local en vez de UTC y saldrían desplazados) y la velocidad de `find_duplicates` en una carpeta grande.
- Instalar un motor real con la extracción nueva (`tarfile`) y comprobar que la verificación SHA-256 de un GGUF de varios GB no se hace pesada.

## Cambios

El historial completo está en [`CHANGELOG.md`](CHANGELOG.md). Última versión: **1.37** (Sistemas: habla solo de lo que hay en el equipo y avisa si se inventa programas).

## Desarrollo y versiones

El proyecto es un repositorio git (rama `main`), con una etiqueta `vX.Y.Z` por versión publicada.

- La versión vive en el archivo `VERSION`; la app la muestra en el título y con `local-ai-manager --version`.
- Para publicar una versión:
  1. Subir el número en `VERSION` y añadir su sección arriba del todo en `CHANGELOG.md`.
  2. `git commit -am "Local AI Manager X.Y.Z: …"`.
  3. `tools/release.sh --tag`: comprueba que no haya cambios sin confirmar y que la etiqueta no exista, pasa las pruebas, crea la etiqueta `vX.Y.Z` y genera `dist/local_AI_manager_X_Y_Z.zip` (con la carpeta `local_AI_manager/` dentro, como siempre).
  - Sin `--tag`, genera el zip del último commit sin etiquetar (para probar); `--no-tests` se salta las pruebas.
- El zip sale de `git archive`, así que solo lleva lo confirmado: nada de `__pycache__`, `.pytest_cache` ni archivos a medias. `.gitignore`, `.gitattributes` y `tools/` no van en el zip (`export-ignore`).
- Volver a una versión anterior: `git checkout v1.10.1` (y `git checkout main` para volver); comparar dos: `git diff v1.10.1 v1.11 -- nm_assistant.py`.
- Repositorio en GitHub: <https://github.com/PollDev/local_AI_manager>.

### Trabajar con Zed

El repo trae su configuración de Zed en `.zed/` (no va en el zip de instalación):

1. `git clone https://github.com/PollDev/local_AI_manager.git` y abrir la carpeta en Zed (`zed local_AI_manager`).
2. **Tarea «Preparar entorno de desarrollo (.venv)»** (`task: spawn`, Alt+Shift+T): crea `.venv/` en el repo con `requirements-dev.txt` (PySide6, pypdf, pytest, numpy, Ruff y los *stubs* de `bpy` para autocompletar `blender_bridge/`). Zed detecta `.venv` solo; si no, elígelo en el selector de entorno de la barra de estado.
3. Lenguaje: los servidores que trae Zed, **basedpyright** (navegación, autocompletado y errores) y **Ruff** (avisos). Sus reglas están en `pyproject.toml`:
   - basedpyright en modo `off` con solo los avisos que señalan fallos reales (variables sin definir, imports que no existen, posibles variables sin asignar…). Con `basic` salen unos 400 falsos positivos por los nombres cortos de PySide6 (`QMessageBox.Yes`) y las uniones de tipos de `bpy`.
   - Ruff solo con errores reales (`F`, `E9`…), sin reglas de estilo.
   - **Formatear al guardar está desactivado**: el código no sigue el estilo de `ruff format` y reformatear reescribiría 32 archivos. Para formatear un trozo a mano: `editor: format`.
4. **Tareas** (`.zed/tasks.json`): preparar el entorno, pruebas (todas, archivo actual, parar en el primer fallo), Ruff, abrir la app desde el repo sin instalarla, instalar esta versión (`install.sh`) y publicar (zip de prueba, o versión con etiqueta + `git push --tags`). «task: rerun» (Alt+T) repite la última.
5. **Depurar** (`.zed/debug.json`, F4): la app (`local_ai_manager.py`) o las pruebas del archivo actual, con debugpy.

`tools/release.sh` usa también el `.venv` del repo para pasar las pruebas si existe.

## Hoja de ruta

- [x] Probar la voz de principio a fin en un equipo real.
- [x] Voz propia: usar una voz de **Piper** entrenada aparte, para que siga yendo por CPU.
- [x] Modo **manos libres** con detección de voz (Silero VAD).
- [x] Mostrar en el chat la respuesta según llega (*streaming* visual).
- [x] Batería de pruebas automatizadas (`pytest`).
- [x] Repositorio git, versionado y changelog.
- [x] Actualización desde la propia app.
- [ ] Empaquetado (`.deb` o AppImage).
- [x] Perfil "Ligero" (4B) para usar el asistente junto a Blender.
- [ ] Verificar ModelScope real y, si hace falta, ajustar el formato de su API.
- [ ] Firmas: comprobar los GGUF con la firma del creador cuando la publique (hoy solo SHA-256).
- [x] Más herramientas: renombrado y orden por fecha EXIF o del vídeo, duplicados por hash.
- [x] Más metadatos: etiquetas de la música, título y autor de PDF y documentos.
- [x] Leer el texto de los PDF.
- [x] Leer el texto de documentos de Office, LibreOffice y EPUB.
- [x] OCR de PDF escaneados con el modelo de visión.
- [x] Clasificar imágenes por color (cálidas / frías).
- [x] Visión con modelo local (`mmproj`): describir y clasificar imágenes por contenido.
- [ ] Modo «paranoico» con servidor X anidado (Xephyr/xpra) para cerrar el agujero de X11.
- [x] Consultas del puente de Blender: drivers, pesos (y problemas de skinning) y acciones.
- [ ] Probar el puente de Blender con la interfaz real y añadir las consultas que sigan haciendo falta.
- [ ] Probar la visión real y ajustar el tamaño de imagen (768 px) según velocidad y acierto.
- [x] Desinstalador (`local-ai-manager --uninstall`).
- [x] Órdenes: reproducir una canción concreta (extensión del navegador: busca y pulsa el primer resultado).
- [x] Extensión del navegador para Firefox.
- [ ] Más sitios en la extensión del navegador (Spotify, Twitch).
- [x] Órdenes: abrir carpetas («abre Descargas»), temporizadores y recordatorios.
- [ ] Palabra de activación local (openWakeWord) para las órdenes sin pulsar nada.
- [x] Asistente de Sistemas: auditoría, ciberseguridad, escáneres, remedios aprobados y vigilante.
- [ ] Sistemas: política de polkit propia (que la ventana diga «auditoría de Local AI Manager») y ayudante instalado como root, fuera de la carpeta personal.

---

*Proyecto personal con licencia GPL-3.0-or-later (ver `LICENSE` y `NOTICE.md`). Uso local; ningún dato sale del equipo una vez descargados el motor y los modelos.*
