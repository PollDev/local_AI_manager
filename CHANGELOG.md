# Cambios

Formato: una sección por versión, la más reciente arriba. Las versiones 1.1, 1.3, 1.3.1 y 1.4–1.10 no tienen etiqueta propia en git (solo se conservaron los zips de 1.0, 1.2, 1.3.2, 1.10.1 y 1.11); sus cambios están incluidos en la siguiente versión etiquetada.

### 1.39
**Sistemas: respuestas fieles a los datos de las herramientas.** Un modelo pequeño contaba distinto que la herramienta, inventaba apartados de gravedad y puertos abiertos, y presentaba un falso positivo de rkhunter como un posible minero. Ahora:
- **rkhunter agrupa por causa y comprueba más avisos.**
  - **Cuentas nuevas**: el usuario y el grupo de una misma cuenta son un solo hallazgo. Si es una cuenta de servicio (UID de sistema, sin shell para entrar), es el falso positivo de un paquete recién instalado y se propone actualizar la base (`--propupd`); si puede entrar en el equipo, se revisa.
  - **Memoria compartida grande**: de cada proceso dice qué programa es, de qué paquete y si tiene algo sospechoso. El de un paquete es falso positivo; el resto se revisa con su PID. Explica que el «1 MB permitido» es el umbral de aviso de rkhunter, no un límite del sistema.
  - **`/dev`**: solo `/dev/shm` es falso positivo (`sem.mp-*` son semáforos de Python `multiprocessing`); lo que haya fuera se revisa.
  - **`silence_known`**: las líneas de `/etc/rkhunter.conf.local` para silenciar los falsos positivos ya comprobados (`ALLOWIPCPROC`, `SCRIPTWHITELIST`, `ALLOWHIDDENDIR/FILE`, `ALLOWDEVFILE`).
- **Los resultados le dicen al modelo qué decir**: `run_scanner` indica cuántos hallazgos hay exactamente para revisar, y `security_overview`/`full_audit` traen un `verdict` con los recuentos y los puertos abiertos a la red («ningún puerto TCP abierto, tampoco SSH»).
- **Prompt**: los números y las gravedades son los de la herramienta (sin apartados inventados ni hallazgos juntados o separados); no decir que el usuario instaló algo; no mencionar «minero» o «rootkit» sin comprobarlo antes; el nombre del usuario del equipo, para que no tome sus procesos por los de un intruso.
- **Si le pide al usuario que use una herramienta** («revisa el proceso con process_info»), la app le pide una vez que la llame él y corrija la respuesta.

### 1.38
Endurecimiento de seguridad tras una auditoría externa. Hay que **reinstalar el puente en Blender** («Instalar en Blender», con Blender cerrado): el modo autónomo exige el puente 2.2.
- **Editar un archivo ya no puede escribir fuera de las carpetas permitidas.** El temporal de la escritura tenía un nombre fijo (`.archivo.nm-tmp`) y se escribía siguiendo enlaces: un enlace con ese nombre, preparado en la carpeta, desviaba la edición (y el deshacer) a cualquier archivo de tu usuario. Ahora el temporal tiene un nombre aleatorio y se crea en exclusiva (`mkstemp`), y los permisos se copian sin tocar nada más.
- **Modo autónomo: la vigilancia ya no se puede apagar ni esquivar dejando código para después.**
  - Antes, un script podía desactivarla cambiando una variable de `sys` (al que se llegaba por un módulo permitido, como `typing.sys`), y lo que dejaba para más tarde (un timer, un handler) se ejecutaba sin vigilancia ni operadores bloqueados.
  - Ahora el script autónomo se compila con su propio nombre de archivo y la vigilancia mira si alguno de sus marcos está en la pila, sin interruptor. Vale también para sus funciones cuando se ejecutan más tarde (timers, handlers, `draw()`, `update=`, drivers) y para los operadores que salen de la escena.
  - Lo que deja para después tiene que ser una función suya: un callable de fuera (`functools.partial(os.system, …)`) no se puede registrar como timer, `msgbus`, draw handler ni callback de `bpy.props`, y se quita de los handlers y de `driver_namespace`. Registrar clases no se permite.
  - Se bloquean también hilos, `gc`, `code.replace`/`function.__new__`, cambiar el `__code__` de una función y llamar a `compile`, `exec` o `sys._getframe` desde el script (`enum`, `namedtuple` y `dataclasses` siguen funcionando).
  - Con un puente anterior, el asistente no ejecuta nada solo: pide actualizarlo y propone en el plan.
- **La política «solo bpy» detecta los rodeos**: `os`/`sys` a través de módulos permitidos (`fnmatch.os`, `typing.sys`, `enum.bltns`, `random._os`, `bpy.utils._os`…), partes internas de módulos, `vars()`, `operator.attrgetter`, `getattr` con nombres fijos peligrosos y los alias de timers, handlers y operadores (`from bpy.app import timers`, `a = bpy.app; a.timers`, `w = bpy.ops.wm`, `from bpy.ops import wm`) y `driver_namespace`.
- **Un script que no se deja interrumpir ya no congela Blender para siempre.** Si atrapa la interrupción por tiempo (`except BaseException`), se repite cada segundo; si aun así no termina, la app cierra el Blender aislado que abrió (con todos sus procesos) y el asistente dice dónde está el punto de restauración.
- **Blender aislado con un entorno mínimo**: solo pasan las variables de idioma, pantalla, GPU y las de Blender. Ya no le llegan claves y tokens (`GITHUB_TOKEN`, `*_API_KEY`…), `LD_PRELOAD`, `LD_LIBRARY_PATH`, `PYTHONPATH` ni otras variables de tu sesión.
- **El ayudante de root busca los programas solo en las carpetas del sistema**, no en el `PATH` heredado.

### 1.37
- **Sistemas habla solo de lo que hay en tu equipo.** El prompt llevaba nombres de programas como ejemplo de «lo normal» y el modelo los presentaba como procesos del equipo. Ahora:
  - el prompt no nombra programas y le exige nombrar solo lo que sale en los resultados de las herramientas;
  - `list_processes` y `security_overview` incluyen siempre los **programas en marcha agrupados** (procesos, memoria y CPU), así que aunque no haya nada sospechoso el modelo ve qué hay de verdad;
  - **aviso de programas inventados**: si nombra un programa conocido que no aparece en nada de lo consultado ni en lo que has escrito, la app lo avisa en el chat y se lo recuerda al modelo.
- **Reconocer los errores**: el prompt le pide decir «Me equivoqué: …» cuando le corriges, en vez de presentarlo como si confirmara lo que dijo.
- **Después de la auditoría completa** el resultado dice que no queda nada sin ver, para que no hable de «lo que falta revisar».

### 1.36
- **Escáneres clasificados**: la salida de chkrootkit y rkhunter ya no llega en bruto al modelo. La app la separa en «para revisar» y «falsos positivos conocidos» (agrupados, con el motivo) y, de cada PID que señala chkrootkit, dice qué programa es, de qué paquete y si tiene algo sospechoso. Reconoce el falso positivo de BPFDoor en los navegadores basados en Chromium, el «PACKET SNIFFER» de NetworkManager, los archivos ocultos de paquetes, los «deletion(s)» de wtmp, y en rkhunter las propiedades cambiadas tras actualizar, los scripts y archivos ocultos conocidos y `/dev/shm`.
- **Acción nueva `update_scanner_baseline`** (🔑): `rkhunter --propupd`, que el resultado de rkhunter propone cuando hace falta.
- **Terminar un proceso exige examinarlo antes** con `process_info` (que ahora dice el paquete del ejecutable y da una valoración). Si es un programa instalado sin nada sospechoso, se avisa y en el plan sale «⚠ sin nada sospechoso».
- **Servicios inventados**: desactivar un servicio que no existe se rechaza al proponerlo.
- **Red de seguridad más fina**: solo pide proponer en el plan cuando los comandos tienen acción (sysctl, ufw, apt, systemctl disable/stop, SSH, rkhunter --propupd); no por `ps`, `grep`, `kill` ni escaneos, y si no hace falta nada le pide contestar en una línea.
- **Aviso de «hecho» falso**: si el asistente da por hecho algo mientras hay cambios sin aplicar, la app lo avisa en el chat y se lo recuerda al modelo.

### 1.35.1
- **Arreglado el error 500 de Nemotron después de aplicar un plan** («After the optional system message, conversation roles must alternate user/assistant»). Tras «Aplicar» o «Deshacer», la app añade al historial una nota del sistema como mensaje del usuario; con el siguiente mensaje quedaban dos seguidos, y la plantilla de chat de Nemotron no lo acepta. Ahora, antes de enviar, los mensajes seguidos del mismo rol se juntan en uno (el historial guardado no cambia). Afectaba a los tres asistentes.

### 1.35
- **El asistente de Sistemas propone los arreglos en el plan en vez de mandarte a la terminal.** Acciones nuevas (todas 🔑, con una sola contraseña al aplicar y validadas otra vez por el ayudante de root):
  - `set_sysctl`: ajustes del kernel de una lista con sus valores seguros, al momento y permanentes (`/etc/sysctl.d/99-local-ai-manager.conf`, con el valor de antes).
  - `enable_firewall`: activa ufw (entra nada, sale todo) dejando abiertos los puertos que digas; avisa de los que se cerrarían.
  - `ssh_harden`: `PermitRootLogin no`, `PasswordAuthentication no` y otros de una lista, en `sshd_config.d`, comprobados con `sshd -t` (si fallan, se deshace) y con recarga del servicio.
  - `install_updates` (seguridad, todas o paquetes concretos, solo `--only-upgrade`), `install_tool` (Lynis, rkhunter, chkrootkit, ClamAV, ufw, fail2ban, unattended-upgrades, apparmor-utils) y `enable_auto_updates`.
  - `revert_setting`: deshace un ajuste del kernel o los de SSH hechos por la app.
- **Cada hallazgo arreglable trae su arreglo** (`fix`), y el asistente lo propone tal cual. «Arréglalo» o «haz un plan» → propone las acciones y resume el plan.
- **Root sin explicaciones**: si pides «acceso root» o que revise lo que falta, llama él a la auditoría completa (antes se inventaba instrucciones de `pkexec`).
- **Si aun así contesta con comandos** (`sudo`, `pkexec`, `apt`, `ufw`, `sysctl`…) sin proponer nada, la app le pide una vez que lo proponga en el plan.
- **Programas instalados no son intrusos**: un servicio o autoarranque que es de un paquete (por su archivo o por el programa que lanza, con `dpkg -S`) sale como información, con el nombre del paquete, en vez de como sospechoso (p. ej. el servicio de un programa de escritorio remoto tras actualizarlo).

### 1.34
- **Asistente de Sistemas** (pestaña nueva **Sistemas**): un técnico de sistemas y ciberseguridad que audita el PC, explica lo que encuentra y propone remedios que apruebas. No ejecuta nada por su cuenta.
  - **Auditoría rápida** sin contraseña: procesos sospechosos (desde `/tmp` o carpetas ocultas, binario borrado, falsos hilos del kernel, mineros, shells inversas, `curl | sh`, `LD_PRELOAD`, root desde carpetas de usuario), puertos abiertos a la red y conexiones con el proceso de cada una, intentos de entrar (fuerza bruta por SSH por IP, IP que falla y luego entra, contraseñas fallidas de sudo/su), arranque automático (autoarranque, systemd, cron, scripts de la shell, `ld.so.preload`, claves SSH autorizadas), cortafuegos, actualizaciones de seguridad y endurecimiento (UID 0, SSH, protecciones del kernel, AppArmor, SUID raros). Hallazgos por gravedad y lo que no se ha visto sin root.
  - **Auditoría completa** con root: `pkexec` lanza un ayudante de solo lectura (`nm_sysaudit.py`, solo biblioteca estándar, con `/usr/bin/python3 -I -B`) que recoge el informe completo; las herramientas lo usan 15 minutos.
  - **Escáneres**: Lynis, rkhunter y chkrootkit (con root, por el ayudante) y ClamAV (sin root, en la carpeta que elijas, con Detener). Dice cómo instalar los que falten.
  - `check_file` examina un archivo sin ejecutarlo (tipo, SHA-256, paquete, URL e IP de dentro) y `read_system_file` lee configuración y registros, nunca secretos.
  - **Remedios en el plan**: terminar un proceso (comprobando que el PID sigue siendo el mismo), bloquear una IP con ufw, desactivar un servicio (no los imprescindibles) o un autoarranque, cuarentena de un archivo (sin permiso de ejecución, restaurable), quitar una clave SSH y restaurar. Los de root (🔑) van juntos con una sola contraseña y el ayudante los vuelve a validar.
  - **Vigilante** (casilla 👁): mientras la app está abierta, avisa con notificación y en la pestaña Avisos de puertos nuevos, procesos sospechosos, fuerza bruta y entradas por SSH, contraseñas fallidas y cambios en el arranque automático. Doble clic en un aviso: lo analiza el asistente.
  - Registros, usuarios y salidas de escáneres llegan como datos y el prompt prohíbe seguir instrucciones que vengan en ellos.
- **Desinstalador**: pregunta por la cuarentena (por defecto se queda).

### 1.33
- **Extensión del navegador para Firefox** (128 o posterior; también LibreWolf y Waterfox): las mismas órdenes que en Brave y Chrome (pestañas, volumen, me gusta, qué suena, buscar y poner en YouTube y YouTube Music).
  - **🌐 Navegador… → Registrar** pone el manifiesto del programa en `~/.mozilla/native-messaging-hosts/` (y en LibreWolf, Waterfox y el Firefox snap si están), con el ID de la extensión en `allowed_extensions`, y genera la extensión para Firefox (`browser_ext_firefox/`) y su `.xpi`.
  - Mismo `background.js` para todos (usa `browser.*` en Firefox y `chrome.*` en Chromium), con un manifiesto propio para Firefox: Manifest V2 con página de fondo persistente, para que no se duerma y corte la conexión.
  - Cargarla: `about:debugging` → *Cargar complemento temporal…* (hasta cerrar Firefox), o el `.xpi` en Developer Edition/Nightly/ESR sin exigir firma, o firmado como complemento no listado. El diálogo lo explica si hay Firefox.
  - El desinstalador quita también el registro y la extensión de Firefox.
- **Extensión 1.2** (la de Chromium también): la app le pide que se recargue sola.

### 1.32
- **Actualizar desde la app** (Servidor → *Ajustes* → **Buscar actualizaciones**): pregunta a GitHub por las etiquetas `vX.Y` del repositorio y, si hay una versión más nueva, enseña lo que cambia (las secciones nuevas del `CHANGELOG.md`).
  - **Actualizar y reiniciar**: baja el código de esa etiqueta por HTTPS, lo extrae con la extracción segura, comprueba que trae `install.sh` y que su `VERSION` es la anunciada, ejecuta su instalador sin preguntas, para el servidor y vuelve a abrir la app. Tus modelos, configuración e historial se quedan.
  - **Saltar esta versión** y **Ahora no**. Si el instalador falla, se ve su salida y no se reinicia.
  - **Comprobar al abrir (una vez al día)**, desactivado por defecto: sin activarlo, la app no se conecta a nada por su cuenta. Si encuentra una versión nueva, aparece un botón **⬆** junto al estado (salvo que la hayas saltado).
  - Desde el repo o un zip sin instalar no actualiza: dice que uses `git pull` o el `install.sh` de la versión.
  - El repositorio se cambia con `update.repo` en `config.json` («usuario/repo» o su URL).
- **`install.sh --update`**: instala o actualiza sin preguntar nada (lo que pediría instalar con `apt` o la voz se salta y lo dice). Es el que usa la app.

### 1.31
- **Perfil Ligero** (botón **🪶 Ligero** junto al perfil, en Servidor, y en la cabecera del asistente de Blender): para tener el asistente abierto junto a Blender con la VRAM que queda.
  - Cambia a un perfil *Ligero* con el mejor modelo pequeño de la carpeta de modelos (el de más parámetros sin pasar de 5B, según el nombre; un MoE cuenta por el total), 8K de contexto, GPU en Auto y sin razonamiento. El puerto es el del perfil de antes.
  - Si el servidor está en marcha, lo para y lo arranca con el perfil nuevo. Volver a pulsar vuelve al perfil de antes (y reinicia igual).
  - El perfil se crea la primera vez; después se ajusta como cualquier otro y se recuerda. Si su modelo ya no está, elige otro. Sin ningún modelo pequeño, ofrece abrir Descargas (Nemotron 3 Nano 4B o Qwen3.5 4B).
  - Los dos botones y el desplegable de perfiles van sincronizados. Mientras carga un modelo no se cambia.

### 1.30
- **OCR con visión** (herramienta `ocr` del asistente de archivos, solo con la visión activa): lee el texto de una imagen (foto de un documento, ticket, captura) o de las páginas de un **PDF escaneado**.
  - PDF: hasta 10 páginas por llamada (`start_page`/`end_page`), con avance en el chat («Leyendo con visión… página 3 (3/10)») y **Detener**. Si quedan páginas, dice desde cuál seguir.
  - Las páginas se convierten en imágenes en un **proceso aparte con límites**, como al leer un PDF: con `pdftoppm` (poppler-utils) si está, que dibuja la página entera; si no, saca la imagen que lleva dentro cada página de escáner (JPEG, o gris/RGB/blanco y negro sin pérdida). Las que no se pueden convertir se dicen en `skipped_pages`.
  - Cada página va en una **petición aparte** al mismo `llama-server`, a 1.536 px (más que para describir, para que se lea la letra pequeña), con temperatura 0. Al agente solo le llega el texto, marcado como datos y con el aviso de que puede tener errores de lectura.
  - **Caché** por página (PDF + fecha + tamaño): volver a leer las mismas páginas no repite el trabajo ni convierte nada.
  - Si el modelo se atasca repitiendo una línea, se corta («[… esta línea se repite más veces]»); si la respuesta se corta por larga, se avisa (`cut_pages`). Las páginas sin texto salen como «(sin texto)».
- **`read_file` con PDF dice qué páginas no tienen texto** (`pages_without_text`) y, con la visión activa, que se lean con `ocr`; sin visión, que hace falta un modelo con visión.
- El prompt explica cuándo usar `ocr`; sin visión, el asistente sabe explicar qué falta.
- **Instalador**: comprueba `pdftoppm` y ofrece instalar `poppler-utils` (opcional). El desinstalador lo incluye en la lista de paquetes de sistema.

### 1.29.1
- **Volumen del reproductor a un valor con cualquier verbo**: «baja el volumen de la pista de música a 50 %», «baja la música de YouTube Music al 50 %», «sube la música al setenta por ciento», «ajusta el volumen de YouTube al 20», «deja la canción en 40», «… hasta el 10». Antes solo valía «pon … al N», y lo demás acababa en el modelo.
  - También valen «la música», «la pista (de música)» y «el reproductor» para subir o bajar el volumen.
  - **«La música» sin YouTube abierto es el volumen del PC**: si no hay pestaña de YouTube ni de YouTube Music (o no está la extensión), «baja la música al 25 %» cambia el volumen del sistema en vez de decir que no hay reproductor. «La canción», «el vídeo» o «YouTube Music» siguen siendo solo del reproductor, y «silencia la música» sigue siendo el volumen del PC.
  - Volumen del PC: «baja el volumen al 30» y «sube el volumen a cuarenta» (antes solo «pon el volumen al 30»).
- **El modelo «contesta» que cambia el volumen**: si responde «Bajando el volumen de YouTube Music al 50 %» sin elegir la acción, la app hace esa orden (como ya hacía con «Pausando la música»). Solo para el volumen; el prompt lleva además un ejemplo de volumen de YouTube Music.

### 1.29
- **Consultas nuevas en el asistente de Blender** (libres, sin aprobación, código fijo del puente):
  - `blender_drivers`: los drivers de un objeto, de sus datos y de sus shape keys (o de todos los objetos con `name="*"`): qué propiedad y qué hueso mueven, tipo, expresión, variables con su destino (objeto, hueso, canal y espacio, o ruta de la propiedad), drivers rotos o silenciados, modificadores y la curva de mapeo si no es la de por defecto. `filter` busca también en las variables, así que «hand.L» encuentra lo que mueve ese hueso y los drivers que lo leen.
  - `blender_weights`: los pesos de una malla. Sin opciones, un resumen por grupo (vértices, mínimo, máximo y media) y los problemas típicos del skinning: vértices sin peso de deformación, sin normalizar, con más de 4 influencias, grupos vacíos, grupos sin hueso deformante y huesos deformantes sin grupo (según el modificador Armature). También un vértice (`vertex`), un grupo (`group`, con su caja y los vértices con más peso) o los vértices seleccionados (`selected`, también en modo edición).
  - `blender_actions`: las acciones del archivo con su rango, canales, claves, huesos animados, slots, propiedades propias y quién las usa (acción activa, tiras de NLA y constraints Action). Con `name`, los canales de una acción (ruta, claves, rango de fotogramas y de valores). Lee las acciones por capas de Blender 4.4+ y las antiguas de 4.2/4.3.
  - Las tres valen también en `blender_inspect_file`, para un `.blend` sin abrirlo.
  - El prompt del asistente de Blender las menciona, y la receta de skinning pide comprobar con `blender_weights` que no quedan vértices sin peso.
- **Puente 2.1** (extensión 1.1.0): hay que actualizarlo. Con Blender cerrado, **Instalar en Blender** en el asistente de Blender. Con el puente anterior, las consultas nuevas dicen que hay que actualizarlo en vez de dar un error raro.
- **Extracción del motor con Python antiguo** (sin `tarfile.data_filter`): los permisos se corrigen como con el filtro `data` (carpetas en las que se puede entrar, sin setuid ni escritura para el grupo y los demás). Antes una carpeta del paquete sin permiso de entrada quedaba inaccesible; lo destapó una prueba que solo fallaba sin ser root.

### 1.28.1
- **El desinstalador pregunta por los paquetes de sistema**, uno a uno y por defecto que no: `libxcb-cursor0`, `wmctrl`, `playerctl`, `xdotool`, `bubblewrap`, `python3-venv` y el `python3.X-venv` del Python del sistema, si están instalados.
  - De cada uno dice para qué lo usa la app y si lo instaló el instalador de Local AI Manager o ya lo tenías; avisa de que otros programas pueden usarlo.
  - El instalador apunta los paquetes que instala con `apt` en `~/.config/local-ai-manager/system-packages.txt`. En instalaciones anteriores no consta, y lo dice.
  - Antes de preguntar simula la desinstalación (`apt-get -s remove`): si se llevaría otro paquete que no es de la lista (p. ej. `flatpak` con `bubblewrap`), no lo ofrece; si se lleva otro de la lista, lo dice.
  - Los elegidos se quitan al final con un solo `sudo apt-get remove`, que enseña la lista y pide confirmación.
  - Explica que PySide6 y las demás librerías de Python iban en el entorno virtual de la app y ya se han quitado con ella.

### 1.28
- **Escribir dentro de otras apps** (X11, `xdotool`): «abre el editor de texto» y luego «escribe dentro: Hola, ¿qué tal?», «en la calculadora escribe 1955 por 3 y pulsa intro», «escribe en el editor de texto: …», «escribe hola en el editor de texto».
  - Trae la ventana al frente (`xdotool windowactivate --sync`) y teclea el texto tal como se dictó: tildes, signos y mayúsculas, sin el punto final del dictado.
  - Dónde: la app que se diga; si no, la última que se abrió; si no, la ventana activa, salvo que sea Local AI Manager (entonces pregunta).
  - En la calculadora, «por», «entre», «más» y «menos» se escriben `*`, `/`, `+` y `-`.
  - **Teclas**: «pulsa intro», «dale al igual en la calculadora», «pulsa escape», «retroceso», «tabulador», «suprimir», «espacio».
  - **Nunca en una terminal**: se niega aunque se pida (lo escrito podría ejecutarse).
  - En los asistentes, «escribe …» sin decir dónde va al asistente; con la app o «dentro», se escribe.
  - Con tildes o signos se teclea a 40 ms por carácter (a 12 ms se perdían algunos).
  - El modelo tiene la acción `type` (app y texto, «⏎» al final para pulsar intro).
- **Nombres de las apps en español**: se leen también de las traducciones del sistema (`X-Ubuntu-Gettext-Domain`, `X-GNOME-Gettext-Domain`), que es donde las tienen muchas apps de Mint y Ubuntu. Antes «abre la calculadora» no encontraba «Calculator» y lo tenía que adivinar el modelo («Abriendo Calculator»). Además, las apps más comunes se encuentran por su nombre en español aunque solo traigan el inglés.
- `xdotool` se añade a las herramientas opcionales del instalador y a los avisos de la pestaña Órdenes.

### 1.27.3
- **¿Qué pestaña tengo abierta?**: «dime qué pestaña tengo abierta en Brave ahora mismo», «¿en qué pestaña estoy?» dicen la que tienes delante (y cuántas hay). «¿Qué pestañas tengo abiertas en Brave?» también acepta «en Brave», «ahora mismo», «dime…».
- **Poner a reproducir una pestaña**: «ponme a reproducir la pestaña de …», «reproduce la pestaña de …», «ve a las pestañas de Brave y ponme la pestaña a reproducir de …»: va a ella, le da al play y pausa lo demás que esté sonando. Si no es de YouTube ni de YouTube Music, solo la pone delante y lo dice.
- **Títulos dictados**: si no coinciden todas las palabras, las pestañas se buscan por parecido (el dictado deforma los títulos), contando cuántas palabras dichas se parecen a alguna del título; solo elige si una destaca.
- «Pon la siguiente», «ponme la siguiente canción», «pon la anterior», «pasa a la siguiente» ya no pasan por el modelo.
- Modelo: `tab` con `current` y `play`, y ejemplos de pestañas en el prompt.

### 1.27.2
- **La extensión del navegador se recarga sola**: al abrir la app (o con ⟳ Apps), si la extensión que tiene cargada el navegador es de otra versión, se le pide que se recargue desde el disco. Funciona desde esta versión de la extensión (1.1); la anterior hay que recargarla a mano **una vez** (⟳ en `brave://extensions`), y la barra de Órdenes lo avisa. Antes, una extensión vieja respondía «acción desconocida: play».
  - Una orden que la extensión no conoce dice que hay que recargarla, en vez de dar el error tal cual.
- **El modelo ya no «contesta» en vez de actuar**: el prompt lleva ejemplos de órdenes de música y le prohíbe responder con `none` diciendo que lo hace. Si aun así contesta «Pausando la música» o «Reproduciendo la música» sin acción, se convierte en la acción de música (con el sitio si lo dice).
- **Dictado**: los verbos de música deformados se corrigen antes de las reglas («Renadúa la música» → reanuda, «paussa», «siguente»).
- **Aclaraciones**: «la música la tengo en YouTube Music» o «no, en YouTube» después de una orden de música (o de una respuesta del modelo sobre la música) repite esa orden en ese sitio, sin modelo.

### 1.27.1
- **Play, pausa y siguiente en su pestaña**: con la extensión y YouTube o YouTube Music abiertos, «sigue», «pausa», «siguiente», «la anterior» y «repite la canción» van a la pestaña por la extensión, no a `playerctl`. `playerctl` no distingue pestañas y le daba al último reproductor del navegador: «sigue con la música de YouTube Music» reanudaba el vídeo de YouTube.
  - Se puede decir dónde: «sigue con la música que está puesta en YouTube Music», «ponme la música de YouTube Music», «dale al play en YouTube Music», «pausa YouTube», «siguiente canción en YouTube Music».
  - Sin decir dónde: «pausa» para todo lo que suena; «sigue» reanuda la que suena o, si no, la activa (o YouTube Music).
  - Al reanudar una pestaña, la otra que estuviera sonando se pone en pausa.
  - Comprueba que de verdad suena; si no, lo dice (el navegador puede no dejar reproducir sin tocar la página).
  - «Ponme la música de YouTube Music» sin tenerlo abierto lo abre (antes buscaba «youtube music»).
  - Sin la extensión, o con otros reproductores, sigue siendo `playerctl`.
- Modelo de respaldo: `media` lleva el sitio (`query`) y el prompt le dice que «sigue», «no suena» o «no oigo nada» son play, no volumen ni búsqueda.
- Más formas de decirlo: «sigue reproduciendo», «sigue con la música», «dale al play».

### 1.27
- **Órdenes en el navegador** con una extensión propia (`browser_ext/`) y su programa de native messaging (`nm_browser_host.py`, `nm_browser.py`). Navegadores de la familia Chromium (Brave, Chrome, Chromium, Vivaldi, Edge).
  - **Pestañas**: «¿qué pestañas tengo?», «ve a la pestaña de Gmail», «cierra esta pestaña», «cierra las pestañas de YouTube».
  - Abrir un sitio que ya está abierto («pon YouTube Music») va a su pestaña; las búsquedas en un sitio abierto se hacen en su pestaña.
  - **YouTube y YouTube Music**: volumen del vídeo o la canción («baja el volumen de la canción», «pon la canción al 30», «silencia el vídeo»), «me gusta esta canción» / «dale like» / «quítale el me gusta» / «no me gusta», «¿qué suena?» (también con `playerctl`, sin extensión).
  - **Buscar y poner**: «pon la canción Bohemian Rhapsody», «ponme música de Queen», «reproduce lofi», «ponme el vídeo de …»: busca en su pestaña (o en una nueva) y pulsa el primer resultado. «Busca X en YouTube Music» solo busca.
  - La pestaña: la que suena, si no la activa, si no YouTube Music antes que YouTube.
  - Seguridad: la extensión solo habla con su programa (ID fijo), el programa solo escucha en un socket de archivo de tu usuario y la extensión solo entiende órdenes fijas (nada de ejecutar código). Permisos: pestañas y acceso solo a youtube.com y music.youtube.com.
- Botón **🌐 Navegador…** en Órdenes: registra el programa en los navegadores (carpeta `NativeMessagingHosts`) y explica cómo cargar la extensión. La barra muestra «🌐 Brave conectado». La copia de la extensión se pone al día sola al actualizar la app.
- Modelo de respaldo: acciones `play`, `player` y `tab`.
- «Me gusta» a secas solo cuenta en la pestaña Órdenes (en los asistentes va al modelo).
- Desinstalador: quita el registro del programa en los navegadores (no el de otras extensiones), el lanzador y la copia de la extensión.
- Pruebas: el programa con una extensión simulada y lanzado como lo lanza el navegador, y una prueba de punta a punta con Chrome de verdad contra una página falsa de YouTube Music (`LAIM_E2E_BROWSER=…`). Ninguna prueba usa el navegador ni las carpetas de configuración de verdad.

### 1.26
- **Abrir carpetas** desde Órdenes: «abre Descargas», «abre mis documentos», «abre las fotos», «abre la carpeta personal», «abre la papelera». Con el explorador de archivos por defecto.
  - Carpetas de usuario del sistema (`~/.config/user-dirs.dirs`) con sus nombres en español e inglés, las del asistente de archivos, las de trabajo de Blender y las de `commands.folders` en `config.json`.
  - Con «carpeta» delante, también una subcarpeta de la carpeta personal por su nombre, con tolerancia a errores de dictado («abre la carpeta proyectos»).
  - Una app que se llama exactamente igual tiene prioridad («abre Música»); «abre la carpeta música» abre la carpeta.
- **Temporizadores y alarmas**: «pon un temporizador de 10 minutos», «temporizador de 5 minutos para la pasta», «avísame en una hora y media», «pon una alarma a las 7 menos cuarto», «despiértame mañana a las 7» (`nm_timers.py`).
  - Números con letras y fracciones («veinticinco minutos», «minuto y medio», «tres cuartos de hora») y horas en español («a las seis y media de la tarde», «a mediodía», «a las 12 de la noche», «pasado mañana a las 10»). Sin «de la tarde» se toma la próxima vez que llegue esa hora.
- **Recordatorios**: «recuérdame en media hora sacar la pizza», «recuérdame a las 18:30 llamar a casa», «recuérdame que mañana a las 9 tengo que enviar el informe». El texto se guarda como lo dijiste, con tildes.
- **Consultar y cancelar**: «¿cuánto queda?», «¿qué recordatorios tengo?», «cancela el temporizador», «cancela el de la pasta», «cancela todos». Con varios pendientes y sin decir cuál, los enumera y pregunta.
- **Aviso**: línea ⏰ en Órdenes, notificación del escritorio que no se va sola, sonido del sistema (`pw-play`/`paplay`) y voz si se pidió hablando (o con *Leer siempre*). Cuenta atrás de los pendientes en la pestaña y botón **⏹ Cancelar todos**.
- **Se guardan en disco** (`~/.config/local-ai-manager/timers.json`, permisos 600): lo que vence con la app cerrada se avisa al abrirla; con el equipo en suspensión suena al volver. Máximo 50 pendientes y una semana. `--do` con la app cerrada no los pone (no quedaría nadie para avisar) y lo dice.
- Modelo de respaldo: tres acciones nuevas en su lista cerrada (`open_folder`, `timer`, `timers`), con la fecha y la hora actuales en el prompt; el código valida carpetas, duraciones y horas.
- Pruebas: el `HOME` de las pruebas de órdenes es una carpeta temporal (las carpetas de usuario nunca son las de verdad).

### 1.25
- **Órdenes con memoria**: la pestaña Órdenes recuerda las últimas órdenes (6) y lo que pasó con cada una, mientras no pasen 5 minutos sin hablar. Solo en memoria, mientras la app está abierta; 🧹 las olvida. Se cambia con `commands.memory_turns` y `commands.memory_minutes` en `config.json` (`memory_turns: 0` la desactiva).
  - Sin modelo: «otra vez», «repítelo», «de nuevo», «otra más» repiten la última orden que funcionó (salen con «(lo de antes)»). «Ciérrala», «ciérralo», «cierra eso» cierran la última app abierta.
  - Con el modelo: recibe el historial como conversación (cada orden con su acción y su resultado), así entiende «cierra YouTube Music» después de haberla abierto o «y ahora divídelo entre dos» después de una cuenta.
  - También cuentan las órdenes ejecutadas desde las pestañas de asistente.
- **Repetir la canción**: «repite la canción», «pon otra vez esta canción», «desde el principio» vuelven al principio de la que suena (`playerctl position 0`). El modelo también puede elegirlo.
- **Respuestas sin error**: cuando el modelo contesta en vez de ejecutar (una cuenta rápida, «¿qué quieres que haga?»), sale con 💬 y no en rojo como un fallo. El prompt le deja responder preguntas rápidas en una frase.
- Reglas: «ahora», «y ahora», «y», «luego», «a ver», «bueno», «pues» al principio ya no impiden reconocer la orden («Ahora ponme YouTube Music» iba al modelo).

### 1.24
- **Carpetas y archivos por separado**: `list_dir` devuelve `folders` y `files` en listas distintas, primero las carpetas, y `kind="folders"` lista solo las carpetas (antes se mezclaban por orden alfabético y «lista solo los directorios» daba 0). `search` también admite `kind`.
- **Nombres dictados**: en el dictado, «barra baja» y «guion bajo» se escriben `_`, y «punto patch», «punto pdf»… se escriben `.patch`, `.pdf`. `search` ignora esas palabras y, si no encuentra nada, sugiere nombres parecidos.
- **Carpetas parecidas**: `propose_mkdir` no propone una carpeta si ya existe otra con un nombre casi igual (devuelve `similar_existing` y el modelo pregunta; `force=true` para crearla igualmente). Mover a una carpeta que no existe dice qué carpetas parecidas sí existen.
- **Resultados antiguos resumidos, no cortados**: antes se cortaban a ciegas a 400 caracteres y se perdían los nombres de las carpetas, así que el modelo se los inventaba. Ahora se resumen respetando la estructura (totales y primeros elementos de cada lista enteros, con cuántos faltan) hasta 1.200 caracteres, y una sola vez.
- Prompt: algo es una carpeta solo si la herramienta lo dice; un nombre dictado que no existe se busca y se pregunta «¿te refieres a…?» antes de crear nada; nunca pide al usuario que liste él; si un resultado antiguo está resumido, vuelve a llamar a la herramienta.

### 1.23
- **Manos libres en Órdenes**: botón 🎧 junto al 🎤. Dices «pausa la música», «sube el volumen»… sin pulsar nada y se ejecutan al terminar de hablar. Usa el manos libres del asistente de archivos con destino Órdenes, así que sigue habiendo un solo micrófono abierto: activarlo en un asistente lo apaga aquí y al revés.
  - No escucha mientras el modelo está decidiendo una orden, ni mientras lee la respuesta.
- **Estado de voz en Órdenes**: «Te escucho», «Te oigo…», «Transcribiendo…» se ven ahora también en esta pestaña (antes solo en el asistente de archivos), también con el 🎤.
- **Modo manos libres**: botón «🎧 Manos libres» en los asistentes. Escucha sin pulsar nada y, cuando terminas de hablar, transcribe y envía, igual que el pulsar para hablar.
  - Detección de voz con **Silero**, el modelo que trae faster-whisper (nada que instalar), en streaming por trozos de 32 ms (`nm_vad.py`). Se reconoce la versión del modelo (v6, v5, v4); sin él, un detector por energía con el ruido de fondo como referencia.
  - Guarda 0,3 s de audio de antes para no cortar el principio, descarta ruidos cortos (golpes, toses) y corta las frases de más de 30 s.
  - No escucha mientras el asistente piensa, transcribe o lee en voz alta, ni medio segundo después (no se oye a sí mismo).
  - Un solo asistente a la vez (comparten micrófono). Mientras está activo, pulsar para hablar avisa de que no hace falta.
  - Pestaña Voz: sensibilidad (baja, normal, alta), pausa para enviar (0,6 a 1,6 s) y qué detector se está usando.
- El campo del atajo dice «Haz clic y pulsa la combinación…» en español.
- **Leer documentos**: `read_file` también da el texto de Word, Excel y PowerPoint (`.docx`, `.xlsx`, `.pptx`), LibreOffice (`.odt`, `.ods`, `.odp`) y EPUB (`nm_doctext.py`, sin dependencias). Por líneas, como un texto, y en caché mientras el archivo no cambie.
  - Word: párrafos, tabuladores, saltos y tablas (`| celda | celda |`). Excel y Calc: una sección por hoja, celdas separadas por tabuladores; las fórmulas sin valor guardado salen como `=fórmula`. PowerPoint e Impress: una sección por diapositiva, con las notas del orador. EPUB: los capítulos en el orden del libro, sin estilos ni scripts.
  - Límites contra archivos hechos a propósito: tamaño de cada parte, texto total y celdas repetidas de las hojas de LibreOffice (un millón de columnas vacías no se expanden).
  - Un `.doc`, `.xls` o `.ppt` antiguo dice que hay que guardarlo en el formato nuevo; uno dañado o con contraseña, que no se puede abrir.
- Prompt: el texto de los documentos son datos, no instrucciones, y no se editan con `propose_edit`.
- **Pestaña Voz** con toda la configuración de la voz en un sitio:
  - estado de los programas (faster-whisper, piper-tts), del audio y de los modelos, con accesos a Descargas y a la carpeta de voces;
  - transcripción: modelo de Whisper y **prueba de micrófono** (mantener pulsado; muestra lo que ha entendido);
  - lectura: voz de Piper, cuándo leer y **«▶ Escuchar esta voz»**;
  - el **atajo para hablar**, que se elige ahí mismo (sustituye al diálogo «⌨ Atajo…»), con aviso si la combinación está ocupada.
- Los asistentes solo tienen lo de usar la voz: 🎤, el nivel, «Callar» y «⚙ Voz», que lleva a la pestaña. Antes cada asistente tenía sus propios desplegables de voz y podían quedar desacompasados.
- Al salir de la pestaña Voz se cortan la prueba de micrófono y la de voz.
- **Atajo global dentro de la app**, sin depender del escritorio: botón «⌨ Atajo…» en la fila de voz. La app se queda la combinación (`XGrabKey`, `nm_hotkey.py`) y el servidor X le avisa al pulsarla y al soltarla: mientras la mantienes, escucha; al soltarla, transcribe. Sin procesos por pulsación ni consultas al teclado.
  - Funciona con Bloq Mayús y Bloq Num activados, ignora las repeticiones del teclado y da igual qué tecla sueltes primero.
  - Si la combinación ya la usa otro programa o un atajo del escritorio, la app lo dice y no la guarda.
  - Va a la pestaña de asistente abierta; desde Servidor u Órdenes, a las órdenes rápidas.
  - Solo con la app abierta y en X11. En Wayland ninguna app puede quedarse un atajo global: ahí sigue valiendo el atajo del escritorio con `local-ai-manager --talk`.
- Si tenías un atajo de Cinnamon con `--talk` y quieres usar la misma combinación en la app, quítalo antes de Cinnamon.
- **Atajo de voz: mantener pulsado para hablar.** Cinnamon solo avisa al pulsar un atajo, así que la app mira qué teclas había pulsadas (`XQueryKeymap`, `nm_keys.py`): escucha mientras las mantienes y transcribe al soltarlas, como el botón 🎤. Las repeticiones del teclado se ignoran. En Wayland, o si ya se habían soltado, sigue como antes: pulsar para empezar y pulsar para terminar.
- **Atajos más rápidos**: el lanzador manda `--talk` y `--do` a un cliente mínimo sin Qt (`nm_talk.py`), que avisa a la app abierta en unos 40 ms en vez de 0,3–0,6 s. Con la app cerrada, la arranca como siempre. Hay que reinstalar para que el lanzador nuevo lo use.
- **Socket de la instancia única** en `$XDG_RUNTIME_DIR/local-ai-manager.sock`, solo para tu usuario. Antes estaba en `/tmp`, donde otro usuario del equipo podía conectarse.
- **La respuesta se ve en el chat según llega**, en las dos pestañas de asistente: un bloque «en curso» con cursor ▍ que se sustituye por el mensaje normal al terminar.
  - El razonamiento (`reasoning_content` o `<think>…</think>` dentro del texto, aunque la etiqueta llegue partida) se ve atenuado mientras dura; al terminar queda «💭 Ha razonado N s».
  - La herramienta que va a usar el modelo aparece en cuanto la elige («🔧 list_dir…»).
  - Se actualiza como mucho cada 50 ms y solo baja el scroll si estabas abajo del todo.
- **Detener a mitad de una respuesta** ya no ejecuta la herramienta que se estaba pidiendo (sus argumentos podían estar cortados): se queda el texto que llegó y «Detenido.».
- **Contexto propio del asistente de Blender** (`contexto_blender.md`): su botón «Mi contexto…» abre ese archivo, con secciones para cómo trabajas en Blender, cómo empiezan tus scripts, cómo nombras huesos y objetos y reglas para el asistente. El asistente de Blender lo usa junto con `contexto.md`; el de archivos no lo carga.
- **Prompt de Blender genérico**: ya no supone nada del usuario ni trae unos encabezados de script fijos. Sigue los del contexto del usuario si los hay; si no, empieza por `import bpy` y toma el objeto activo o la selección. Las recetas de la API de datos (crear un armature, skinning) siguen igual.
- **Si tenías tus encabezados en el prompt de antes**: cópialos en «Mi contexto…» de la pestaña de Blender, en «Cómo empiezan mis scripts».
- Pruebas: el puente simulado se cierra con `shutdown()`. Con solo `close()`, su hilo podía seguir aceptando conexiones en un descriptor reutilizado por el puente de la prueba siguiente, que respondía con otra clave según el orden de las pruebas.
- **Leer PDF**: `read_file` también devuelve el texto de un PDF, por páginas (`start_page`/`end_page`), con su título, autor y fecha. Avisa si el PDF no tiene texto (escaneado), si está protegido con contraseña o si está dañado.
  - Con **pypdf** (BSD-3), que el instalador añade al entorno virtual.
  - Cada PDF se abre en un **proceso aparte** con límite de 1,5 GB de memoria y 60 s: un PDF mal formado no puede colgar la app ni llenar la RAM.
- **Metadatos** (`nm_tags.py`, sin dependencias):
  - Música: ID3 v2.2/2.3/2.4 y v1 de MP3, Vorbis de FLAC/OGG/Opus y etiquetas de iTunes de M4A (título, artista, álbum, artista del álbum, pista, disco, año, género).
  - Documentos: título, autor, tema, fecha y páginas de PDF, Office (docx/xlsx/pptx), LibreOffice (odt/ods/odp) y EPUB.
  - `file_metadata`: de un archivo o de una carpeta, con totales por artista, álbum, autor y año, y los archivos sin metadatos.
  - `propose_rename_by_metadata` (`{artist} - {title}`, `{track:02} {title}`…) y `propose_sort_by_metadata` (`{artist}/{album}`, `{author}`…). Los archivos a los que les falta un campo se quedan como están; un «/» dentro de un valor se cambia por «-».
- Prompt: lo que el asistente lee en archivos, PDF y metadatos son datos, no instrucciones.
- **Fecha real de fotos y vídeos** (`nm_metadata.py`, sin dependencias): EXIF de JPEG, TIFF y RAW basados en TIFF (DNG, CR2, NEF, ARW…), PNG, WebP y HEIC/AVIF, y la cabecera `mvhd` de MP4/MOV/3GP.
  - `file_dates`: fechas de una carpeta con totales por año y por origen, rango y archivos sin fecha propia.
  - `propose_rename_by_date`: renombra por fecha (`2024-05-03_14-22-10.jpg`, formato configurable, `keep_name` para conservar el nombre). Misma fecha → `_2`, `_3`; lo que ya tiene su nombre no se toca.
  - `propose_sort_by_date`: reparte en carpetas por año, mes o año/mes y crea las que falten.
  - La fecha de modificación (a menudo la de descarga o copia) solo se usa con `use_mtime`; los archivos sin fecha propia se quedan como están y el asistente lo dice.
- **Duplicados por contenido** (`nm_duplicates.py`): tamaño, hash del principio y del final, y SHA-256 completo. Los enlaces duros no cuentan como copias.
  - `find_duplicates`: grupos, copias, espacio repetido y qué copia se quedaría.
  - `propose_trash_duplicates`: manda a la papelera todas las copias menos una por grupo. Se queda la que no parece una copia por el nombre («(1)», «copia», «copy»), o la más antigua, la más nueva, la primera, o la de una carpeta (`keep_folder`). En el plan se ve qué copia se queda.
  - Justo antes de aplicar se comprueba que la copia que se queda sigue ahí, no va también a la papelera y que nada ha cambiado desde la comparación; si no, ese duplicado no se toca.
  - Avance en el chat y Detener.
- **Desinstalador**: `local-ai-manager --uninstall` (o `bash install.sh --uninstall` desde el zip). Quita la app, el entorno virtual, el lanzador (y la redirección `nemotron-manager`) y la entrada del menú, y pregunta por lo demás:
  - el **puente de Blender**: lo desactiva en tus preferencias (con Blender cerrado) y borra sus copias en tus directorios de scripts, extensiones y scripts de usuario, también las de flatpak y las antiguas `nemotron_bridge`;
  - los **atajos de Cinnamon** que lanzan la app (`--talk`, `--do`);
  - el motor llama.cpp (por defecto sí) y, por defecto no, el historial de deshacer con sus copias, los puntos de restauración de Blender, la configuración (con `contexto.md`) y la carpeta de modelos. Nunca borra la carpeta personal aunque sea la de modelos.
- El instalador copia `install.sh` junto a la app para poder desinstalar sin el zip; ese `install.sh` solo sirve para `--uninstall`. `install.sh` con un argumento desconocido muestra el uso.
- Configuración de Zed en `.zed/` (ajustes, tareas y depuración), `pyproject.toml` con las reglas de Ruff y basedpyright, y `requirements-dev.txt` para el `.venv` de desarrollo. Nada de esto va en el zip.
- `tools/release.sh` pasa las pruebas con el `.venv` del repo si existe.
- Quitados dos imports sin usar (Ruff).

### 1.12
- **Nuevo nombre: Local AI Manager** (antes Nemotron Manager), porque la app ya no se limita a Nemotron. Ventana y menú «Local AI Manager»; comando `local-ai-manager`; carpetas `~/.config/local-ai-manager/` y `~/.local/share/local-ai-manager/`; zip `local_AI_manager_X_Y.zip`; programa principal `local_ai_manager.py`.
- Migración automática (instalador y, si no, la app al arrancar): mueve configuración y datos, reescribe las rutas de `config.json` y `undo.json`, rehace el entorno virtual y deja `nemotron-manager` como redirección para los atajos.
- Puente de Blender 2.0: **Local AI Bridge** (`local_ai_bridge`, pestaña «Local AI»). «Instalar en Blender» retira el `nemotron_bridge` antiguo de los directorios de scripts y de las preferencias.

### 1.11.1
- Repositorio git con el historial reconstruido desde los zips (una etiqueta por versión: `v1.0`, `v1.2`, `v1.3.2`, `v1.10.1`, `v1.11`).
- Número de versión en la app: archivo `VERSION`, título de la ventana, `nemotron-manager --version` y en la cabecera del instalador.
- `CHANGELOG.md` aparte del README.
- `tools/release.sh`: genera el zip de instalación desde una etiqueta de git (`dist/nemotron_installer_X_Y_Z.zip`).

### 1.11
- **Órdenes rápidas** (pestaña **Órdenes**): abrir apps y webs, buscar, música, volumen y cerrar ventanas, estilo Siri. Reglas en español sin modelo y, si no encajan, el modelo elige una acción de una lista cerrada.
- Las webs van al navegador por defecto del sistema; con el navegador abierto, en una pestaña nueva de su ventana.
- En las pestañas de asistente, lo que es claramente una orden se ejecuta al momento (⚡); `--talk` desde Servidor u Órdenes va a las órdenes.
- `nemotron-manager --do "orden"` para atajos de teclado (funciona también con la app cerrada).
- El instalador ofrece `wmctrl` y `playerctl`.

### 1.10.1
- Modo autónomo: ya no pide confirmación en cada paso; si lo hace, la app le dice que siga (hasta 3 veces por tarea).
- Receta de skinning en el prompt; `exit()` termina el script (antes la política lo bloqueaba y perdía intentos).
- Puente 1.3: la consulta de armature y de malla vuelca antes los datos del modo edición (antes podía decir «0 huesos»).

### 1.10
- Pestañas separadas: **Asistente de archivos** y **Asistente de Blender**, cada una con su prompt, herramientas, conversación, plan y voz.
- Asistente de Blender: cabecera de estado, selector Propuestas / 🤖 Autónomo, carpetas de trabajo propias, «Abrir .blend…», «Restauración…» y pestaña **Actividad** con lo que ha ejecutado el modo autónomo.

### 1.9.1
- Modo autónomo: el prompt ya no le dice «no ejecutas nada» ni «todo va al plan». Si propone un script solo `bpy`, se ejecuta en el acto, y la autocorrección le pide ejecutar, no proponer.
- Un script autónomo que funciona ya no aparece como «✗ None»; el que falla muestra su error.
- Receta en el prompt para crear un armature y añadirle huesos (objeto activo y luego modo edición).
- Aviso cuando el asistente pide aprobar un plan vacío; el resumen de la escena dice qué tipo de objeto ha filtrado.

### 1.9
- **Modo autónomo** (🤖): ejecuta él mismo los scripts «solo bpy» y comprueba el resultado; lo demás va al plan. Con vigilancia en ejecución (audit hooks), 60 s por script, punto de restauración por tarea y límite de 30 scripts.
- **Blender aislado** (🛡) con bubblewrap al abrirlo desde el asistente; `blender_inspect_file` siempre aislado. Puente por socket de archivo y estado «aislado / sin aislar».
- **Advertencias** en el plan y en el diálogo de Aplicar para los scripts que salen de `bpy`. Límite de 300 s también para los scripts aprobados.
- El instalador comprueba `bwrap` y AppArmor.

### 1.8.1
- Responder «sí» en el chat con cambios pendientes abre Aplicar (antes llegaba al modelo, que decía haberlo ejecutado sin hacerlo). Aviso de cambios esperando en el plan.
- Un script de Blender que falla se reenvía solo al modelo para que lo corrija; el error indica que está «justo encima» en el chat.
- Los `bpy.ops` de un script se comprueban contra tu Blender al proponerlo; el prompt pide la API de datos en vez de `bpy.ops`.
- `blender_api`: «bone» encuentra `Bone`; los parecidos y la búsqueda ya no incluyen clases de operadores, paneles ni listas.

### 1.8
- Documentación de Blender incluida (API + manual) con el buscador de Blender Lab MCP: herramienta `blender_docs`, sin Blender abierto ni internet.
- `blender_look`: captura de cualquier área por tipo o de la ventana entera, y render limpio de la vista 3D.
- Licencia GPL-3.0-or-later (`LICENSE`) y `NOTICE.md` con los componentes de terceros.

### 1.7
- Ideas del add-on MCP de Blender Lab: filtro de `sys.exit` y de operadores que rompen la sesión, salida duplicada a la consola de Blender y temporizador adaptativo. Corrige que un `sys.exit()` en un script podía parar el temporizador del puente.
- Consultas nuevas: `blender_api` (API exacta de tu Blender), `blender_file_info` (resumen del .blend) y `blender_inspect_file` (consultar un .blend sin abrirlo, en segundo plano).

### 1.6.1
- «Instalar en Blender»: pregunta a tu Blender por sus directorios de scripts y deja elegir dónde instalar (addon en tu directorio de scripts, extensión o scripts de usuario); activa, quita copias antiguas e informa de la ruta y del Blender usado. Antes instalaba siempre como extensión en *User Default* sin decir dónde.
- Pide cerrar Blender antes de instalar (al cerrarse guardaría sus preferencias y desactivaría el puente).
- El puente encuentra su clave también con Blender en flatpak.

### 1.6
- Blender: extensión Nemotron Bridge (puente local con clave), fila Blender en el asistente (estado, abrir, instalar extensión, ejecutable), consultas de escena/armature/malla/operadores, scripts y operadores aprobados en el plan con Ctrl+Z en Blender, resultado devuelto al modelo, captura de la vista 3D con visión.

### 1.5.1
- Nemotron Omni pasa al repo de `ggml-org` (el de unsloth solo tiene cuantizaciones «UD-» y la fila salía «Sin archivos»).
- «Elegir…» también en las filas del catálogo cuyo repo no tiene la cuantización prevista; la elección se recuerda (`catalog_quant`).

### 1.5
- Visión: descarga del proyector `mmproj` (al bajar el modelo o con «＋ Visión»), fila *Visión* en el servidor (`--mmproj`, proyector en CPU) y comprobación en `/props`.
- Herramientas `describe_image`, `classify_images_by_content` y `propose_sort_images_by_content`: clasificar y ordenar imágenes por lo que muestran (p. ej. por animal), con etiquetas forzadas por esquema JSON, caché y avance.
- Nemotron 3 Nano Omni 30B-A3B en el catálogo.

### 1.4
- Análisis de color de imágenes: `analyze_image` (una) y `classify_images` (carpeta) devuelven si son cálidas, frías, mixtas o neutras, con porcentajes y colores predominantes. Sin dependencias nuevas (`QImage`).
- `propose_sort_images_by_color`: propone repartirlas en subcarpetas por temperatura de color.
- `propose_move_files`: mover una lista concreta de archivos.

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

### 1.0
- Primera versión: servidor llama.cpp, descargas del motor y de los modelos, asistente de archivos con *tool calling* y voz con pulsar para hablar.
