#!/usr/bin/env bash
# Instala Local AI Manager para el usuario actual.
# Las dependencias de Python van en un entorno virtual propio (no se toca el Python del sistema).
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
BASE="$HOME/.local/share/local-ai-manager"
APP_DIR="$BASE/app"
VENV="$BASE/venv"
PY="$VENV/bin/python"
LAUNCHER="$HOME/.local/bin/local-ai-manager"
DESKTOP="$HOME/.local/share/applications/local-ai-manager.desktop"
LOG="$BASE/app.log"

UPDATE=0    # --update: lo lanza la app para actualizarse; sin terminal, no pregunta nada

ask() {  # ask "pregunta" -> 0 si sí (por defecto sí)
    local ans
    if [[ $UPDATE == 1 ]]; then echo "  $1 → no (actualización desde la app: hazlo con install.sh)"; return 1; fi
    read -r -p "  $1 [S/n] " ans || ans=""
    [[ ! "$ans" =~ ^[nN]$ ]]
}

# grep sin -q: con pipefail, "grep -q" cierra la tubería antes de tiempo y ldconfig
# muere por SIGPIPE, lo que daba por ausente una librería que sí estaba.
has_lib() { ldconfig -p | grep -F "$1" >/dev/null; }

ask_no() {  # ask_no "pregunta" -> 0 si sí (por defecto no)
    local ans
    [[ $UPDATE == 1 ]] && return 1
    read -r -p "  $1 [s/N] " ans || ans=""
    [[ "$ans" =~ ^[sSyY]$ ]]
}

# Hasta la 1.11 la app se llamaba Nemotron Manager
OLD_LAUNCHER="$HOME/.local/bin/nemotron-manager"
OLD_DESKTOP="$HOME/.local/share/applications/nemotron-manager.desktop"
CONFIG_DIR="$HOME/.config/local-ai-manager"

PKG_RECORD="$CONFIG_DIR/system-packages.txt"
note_pkg() {  # note_pkg paquete… : apunta los paquetes de apt que instala este instalador
    mkdir -p "$CONFIG_DIR"
    local p
    for p in "$@"; do
        grep -qxF -- "$p" "$PKG_RECORD" 2>/dev/null || echo "$p" >> "$PKG_RECORD"
    done
}

size_of() {  # tamaño total de las rutas que existan («» si ninguna)
    local p have=()
    for p in "$@"; do [[ -e "$p" ]] && have+=("$p"); done
    if [[ ${#have[@]} -gt 0 ]]; then
        du -shc "${have[@]}" 2>/dev/null | tail -1 | cut -f1
    fi
    return 0      # con set -e, un «nada que medir» no puede cortar la desinstalación
}

remove() {  # remove ruta… : borra las que existan y lo dice
    local p
    for p in "$@"; do
        if [[ -e "$p" || -L "$p" ]]; then
            rm -rf -- "$p" && echo "  ✓ Quitado $p" || echo "  ⚠ No se pudo quitar $p"
        fi
    done
}

uninstall() {
    if [[ -z "${HOME:-}" || "$HOME" == "/" ]]; then
        echo "✗ HOME no está definido: no desinstalo nada."; exit 1
    fi
    echo "Desinstalar Local AI Manager $(cat "$APP_DIR/VERSION" 2>/dev/null || echo)"
    if pgrep -f "local_ai_manager.py|nemotron_manager.py" >/dev/null 2>&1; then
        echo "✗ Cierra Local AI Manager antes de desinstalar."; exit 1
    fi
    # Las ayudas en Python (puente de Blender, atajos) van con el Python del sistema:
    # el entorno virtual desaparece por el camino.
    local UN=(python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1])
import nm_uninstall as u; sys.exit(u.main(sys.argv[2:]))' "$SRC")
    [[ -f "$SRC/nm_uninstall.py" ]] || UN=(false)

    local program=("$APP_DIR" "$VENV" "$BASE/local_ai_bridge.zip" "$LOG"
                   "$BASE/_blender_task.py" "$BASE/run" "$BASE/browser_host" "$BASE/browser_ext"
                   "$BASE/browser_ext_firefox" "$BASE/local-ai-manager-firefox.xpi"
                   "$LAUNCHER" "$DESKTOP" "$OLD_DESKTOP")
    [[ -n "${XDG_RUNTIME_DIR:-}" ]] && program+=("$XDG_RUNTIME_DIR/local-ai-manager"
                                               "$XDG_RUNTIME_DIR/local-ai-manager.sock")
    # el nombre de antes, solo si es la redirección que deja el instalador
    if [[ -f "$OLD_LAUNCHER" ]] && grep -F "local-ai-manager" "$OLD_LAUNCHER" >/dev/null; then
        program+=("$OLD_LAUNCHER")
    fi
    echo
    echo "Se quita el programa ($(size_of "${program[@]}")):"
    echo "  la app y su entorno virtual ($BASE/app, venv), el lanzador"
    echo "  $LAUNCHER y la entrada del menú."
    echo "Después te pregunto por el motor, tus datos y los modelos."
    ask "¿Seguir?" || { echo "No se ha quitado nada."; exit 0; }

    local MODELS
    MODELS="$("${UN[@]}" models-dir 2>/dev/null || echo "$HOME/models")"
    # se mira ya: las ayudas en Python se van con el programa
    local pkgs=()
    mapfile -t pkgs < <("${UN[@]}" packages-list 2>/dev/null || true)

    echo
    echo "→ Puente de Blender (Local AI Bridge)…"
    local out rc=0
    out="$("${UN[@]}" bridge-list 2>&1)" || rc=$?
    [[ -n "$out" ]] && echo "$out"
    if [[ $rc -eq 0 ]]; then
        echo "  Si una de esas carpetas está sincronizada en la nube, desaparece también en tus otros equipos."
        if ask "¿Quitar el puente de Blender?"; then
            while pgrep -x blender >/dev/null 2>&1; do
                local ans
                read -r -p "  Blender está abierto. Ciérralo y pulsa Intro (o escribe «saltar»): " ans || ans=saltar
                [[ "$ans" == "saltar" ]] && break
            done
            pgrep -x blender >/dev/null 2>&1 || "${UN[@]}" bridge-remove || true
        fi
    else
        echo "  ✓ No está instalado"
    fi

    echo "→ Atajos de teclado de Cinnamon…"
    rc=0
    out="$("${UN[@]}" shortcuts-list 2>&1)" || rc=$?
    if [[ $rc -eq 0 ]]; then
        echo "$out"
        if ask "¿Quitar estos atajos?"; then "${UN[@]}" shortcuts-remove || true; fi
    else
        echo "  ✓ Ninguno lanza la app"
    fi

    echo "→ Extensión del navegador: su registro en los navegadores…"
    "${UN[@]}" browser-remove || true
    echo "  (la extensión en sí se quita en brave://extensions o chrome://extensions)"

    echo "→ Quitando el programa…"
    remove "${program[@]}"

    local engine=("$BASE/llama.cpp" "$BASE/downloads")
    local s
    s="$(size_of "${engine[@]}")"
    if [[ -n "$s" ]]; then
        echo "→ Motor llama.cpp descargado ($s; se puede volver a descargar)"
        if ask "¿Quitarlo?"; then remove "${engine[@]}"; fi
    fi

    local undo=("$BASE/undo.json" "$BASE/backups")
    s="$(size_of "${undo[@]}")"
    if [[ -n "$s" ]]; then
        echo "→ Historial de deshacer y copias de los archivos que editó el asistente ($s)"
        if ask_no "¿Quitarlos?"; then remove "${undo[@]}"; fi
    fi

    s="$(size_of "$BASE/blender_checkpoints")"
    if [[ -n "$s" ]]; then
        echo "→ Puntos de restauración de Blender, copias de tus .blend ($s)"
        if ask_no "¿Quitarlos?"; then remove "$BASE/blender_checkpoints"; fi
    fi

    s="$(size_of "$BASE/quarantine")"
    if [[ -n "$s" ]]; then
        echo "→ Cuarentena del asistente de Sistemas ($s): archivos sospechosos que apartó, sin"
        echo "  permiso de ejecución. Si los borras ya no se pueden restaurar."
        if ask_no "¿Borrarla?"; then remove "$BASE/quarantine"; fi
    fi

    if [[ -d "$CONFIG_DIR" ]]; then
        echo "→ Configuración: perfiles, carpetas, tu contexto.md, la clave del puente y los recordatorios"
        echo "  ($CONFIG_DIR). Si la dejas, una instalación nueva la recupera."
        if ask_no "¿Quitarla?"; then remove "$CONFIG_DIR"; fi
    fi

    s="$(size_of "$MODELS")"
    if [[ -n "$s" ]]; then
        echo "→ Modelos en $MODELS ($s), también los de voz."
        echo "  Ojo: se borra la carpeta entera, aunque otros programas usen esos modelos."
        local real
        real="$(realpath -m -- "$MODELS")"
        if [[ "$real" == "/" || "$real" == "$(realpath -m -- "$HOME")" ]]; then
            echo "  ✗ La carpeta de modelos es tu carpeta personal: no la borro."
        elif ask_no "¿Borrar la carpeta de modelos?"; then
            remove "$MODELS"
        fi
    fi

    echo "→ Paquetes de sistema…"
    echo "  PySide6, la voz y las demás librerías de Python iban en el entorno virtual de la"
    echo "  app y ya se han quitado con ella (el Python del sistema no se ha tocado)."
    local to_remove=() line pkg ours why also blocked
    for line in "${pkgs[@]}"; do
        IFS='|' read -r pkg ours why also blocked <<< "$line"
        [[ -n "$pkg" ]] || continue
        echo "  · $pkg: $why."
        if [[ "$ours" == 1 ]]; then
            echo "    Lo instaló el instalador de Local AI Manager."
        else
            echo "    No lo instaló Local AI Manager (o no consta): seguramente ya lo tenías."
        fi
        if [[ "$blocked" == "!apt" ]]; then
            echo "    ✗ No lo ofrezco: apt no lo quitaría (o ahora no se puede consultar)."
            continue
        elif [[ -n "$blocked" ]]; then
            echo "    ✗ No lo ofrezco: con él se quitaría también ${blocked//,/, }."
            continue
        fi
        [[ -n "$also" ]] && echo "    Con él se quitaría también ${also//,/, }."
        if ask_no "¿Quitar $pkg? Otros programas pueden usarlo."; then to_remove+=("$pkg"); fi
    done
    [[ ${#pkgs[@]} -eq 0 ]] && echo "  ✓ Ninguno que quitar"
    if [[ ${#to_remove[@]} -gt 0 ]]; then
        echo "  apt te enseña lo que va a quitar y te pide confirmación:"
        if sudo apt-get remove "${to_remove[@]}"; then
            # los que se han ido dejan de estar apuntados
            if [[ -f "$PKG_RECORD" ]]; then
                printf '%s\n' "${to_remove[@]}" | grep -vxFf - "$PKG_RECORD" > "$PKG_RECORD.tmp" || true
                mv -f "$PKG_RECORD.tmp" "$PKG_RECORD"
                [[ -s "$PKG_RECORD" ]] || rm -f "$PKG_RECORD"
                rmdir "$CONFIG_DIR" 2>/dev/null || true
            fi
        else
            echo "  ⚠ No se han quitado los paquetes."
        fi
    fi

    rmdir "$BASE" 2>/dev/null || true
    echo
    echo "✓ Local AI Manager desinstalado."
    local left=()
    for p in "$BASE" "$CONFIG_DIR" "$MODELS"; do [[ -e "$p" ]] && left+=("$p"); done
    if [[ ${#left[@]} -gt 0 ]]; then
        echo "  Se queda en tu equipo (bórralo a mano si no lo quieres):"
        for p in "${left[@]}"; do echo "    $p"; done
    fi
}

case "${1:-}" in
    --uninstall) uninstall; exit 0 ;;
    --update) UPDATE=1 ;;
    "") ;;
    *) echo "Uso: bash install.sh            instala o actualiza"
       echo "     bash install.sh --uninstall  desinstala"
       echo "     bash install.sh --update     actualiza sin preguntar (lo usa la app)"
       exit 2 ;;
esac

if [[ "$SRC" == "$APP_DIR" ]]; then
    echo "✗ Este es el install.sh de la app instalada: solo sirve para --uninstall."
    echo "  Para instalar o actualizar, usa el install.sh del zip."
    exit 1
fi

echo "Local AI Manager $(cat "$SRC/VERSION" 2>/dev/null || echo dev)"
if [ -d "$HOME/.local/share/nemotron-manager" ] || [ -d "$HOME/.config/nemotron-manager" ]; then
    if pgrep -f "nemotron_manager.py" >/dev/null 2>&1; then
        echo "✗ Cierra Nemotron Manager antes de instalar (se van a mover sus carpetas)."; exit 1
    fi
    echo "→ Nemotron Manager ahora se llama Local AI Manager: migrando configuración y datos…"
    python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import nm_common as c
for line in c.migrate_legacy(drop=("venv", "app")): print("  " + line)' "$SRC"
    echo "  (el entorno virtual se crea de nuevo; los modelos de ~/models no se tocan)"
fi

echo "→ Comprobando Python y venv…"
if ! python3 -c "import venv, ensurepip" 2>/dev/null; then
    PYVER="$(python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
    echo "  Falta el módulo venv de Python (paquete python3-venv / python${PYVER}-venv)."
    if ask "¿Instalarlo ahora con sudo apt?"; then
        if sudo apt install -y "python${PYVER}-venv"; then
            note_pkg "python${PYVER}-venv"
        else
            sudo apt install -y python3-venv && note_pkg python3-venv
        fi
    else
        echo "  ✗ Sin venv no puedo continuar."; exit 1
    fi
fi

if [[ ! -x "$PY" ]]; then
    echo "→ Creando entorno virtual en $VENV"
    mkdir -p "$BASE"
    python3 -m venv "$VENV"
fi
"$PY" -m pip install --upgrade --quiet pip

echo "→ Comprobando PySide6…"
if ! "$PY" -c "import PySide6" 2>/dev/null; then
    "$PY" -m pip install PySide6
fi

echo "→ Comprobando docutils (buscador de la documentación de Blender)…"
if ! "$PY" -c "import docutils" 2>/dev/null; then
    "$PY" -m pip install --quiet docutils || echo "  ⚠ Sin docutils no funcionará blender_docs."
fi

echo "→ Comprobando pypdf (leer PDF)…"
if ! "$PY" -c "import pypdf" 2>/dev/null; then
    "$PY" -m pip install --quiet pypdf || echo "  ⚠ Sin pypdf el asistente no podrá leer PDF."
fi

echo "→ Comprobando bubblewrap (para abrir Blender aislado)…"
if ! command -v bwrap >/dev/null 2>&1; then
    echo "  ⚠ Falta bubblewrap: sin él no se puede aislar Blender (ni usar el modo autónomo)."
    echo "    Instálalo con: sudo apt install bubblewrap"
elif ! bwrap --ro-bind / / --dev /dev --proc /proc --unshare-net --unshare-pid true 2>/dev/null; then
    echo "  ⚠ AppArmor no deja a bwrap crear el sandbox. Arréglalo una vez con:"
    echo "    sudo apt install apparmor-profiles apparmor-utils"
    echo "    sudo install -m 0644 /usr/share/apparmor/extra-profiles/bwrap-userns-restrict /etc/apparmor.d/"
    echo "    sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict"
else
    echo "  ✓ bwrap puede aislar Blender"
fi

echo "→ Comprobando herramientas de las órdenes rápidas (opcionales)…"
missing_cmd=()
for t in wmctrl playerctl xdotool; do
    command -v "$t" >/dev/null 2>&1 || missing_cmd+=("$t")
done
if [ ${#missing_cmd[@]} -gt 0 ]; then
    echo "  Faltan: ${missing_cmd[*]} (wmctrl: traer ventanas al frente y cerrarlas;"
    echo "  playerctl: pausar y cambiar de canción; xdotool: escribir dentro de otras apps)."
    echo "  Lo demás funciona sin ellas."
    if ask "¿Instalarlas ahora con sudo apt?"; then
        if sudo apt install -y "${missing_cmd[@]}"; then
            note_pkg "${missing_cmd[@]}"
        else
            echo "  ⚠ No se han podido instalar."
        fi
    fi
else
    echo "  ✓ wmctrl, playerctl y xdotool"
fi

echo "→ Comprobando pdftoppm para leer PDF escaneados con visión (opcional)…"
if command -v pdftoppm >/dev/null 2>&1; then
    echo "  ✓ pdftoppm"
else
    echo "  Falta pdftoppm (poppler-utils): convierte las páginas de un PDF en imágenes para"
    echo "  leerlas con el modelo de visión. Sin él solo se leen los PDF de escáner sencillos."
    if ask "¿Instalarlo ahora con sudo apt?"; then
        sudo apt install -y poppler-utils && note_pkg poppler-utils \
            || echo "  ⚠ No se ha podido instalar."
    fi
fi

echo "→ Comprobando dependencias de voz (opcionales)…"
if ! "$PY" -c "import faster_whisper, piper" 2>/dev/null; then
    if ask "¿Instalar soporte de voz (faster-whisper + piper-tts, ~300 MB)?"; then
        "$PY" -m pip install faster-whisper piper-tts \
            || echo "  ⚠ No se pudo instalar la voz; el resto de la app funcionará igual."
    fi
fi

echo "→ Comprobando librerías de sistema para Qt…"
if ! has_lib "libxcb-cursor.so.0"; then
    echo "  Falta libxcb-cursor0 (Qt la necesita para abrir ventanas en X11)."
    if ask "¿Instalarla ahora con sudo apt?"; then
        sudo apt install -y libxcb-cursor0 && note_pkg libxcb-cursor0
    else
        echo "  ⚠ Sin ella la app no abrirá. Instálala con: sudo apt install libxcb-cursor0"
    fi
fi

echo "→ Copiando la app a $APP_DIR"
mkdir -p "$APP_DIR"
rm -f "$APP_DIR"/nm_*.py                 # sin restos de versiones anteriores
rm -rf "$APP_DIR"/blender_bridge "$APP_DIR"/blender_docs "$APP_DIR"/browser_ext
cp "$SRC"/local_ai_manager.py "$SRC"/nm_*.py "$APP_DIR"/
mkdir -p "$APP_DIR"/blender_bridge                 # extensión para Blender (Local AI Bridge)
cp "$SRC"/blender_bridge/__init__.py "$SRC"/blender_bridge/blender_manifest.toml "$APP_DIR"/blender_bridge/
# documentación de Blender (API + manual) y su buscador, de Blender Lab MCP (GPL-3.0-or-later)
cp -r "$SRC"/blender_docs "$APP_DIR"/
find "$APP_DIR"/blender_docs -name "__pycache__" -type d -prune -exec rm -rf {} +
cp -r "$SRC"/browser_ext "$APP_DIR"/              # extensión del navegador (órdenes)
cp "$SRC"/LICENSE "$SRC"/NOTICE.md "$APP_DIR"/ 2>/dev/null || true
cp "$SRC"/VERSION "$APP_DIR"/ 2>/dev/null || echo "dev" > "$APP_DIR"/VERSION
cp "$SRC"/install.sh "$APP_DIR"/                  # para desinstalar sin el zip

echo "→ Creando el lanzador $LAUNCHER"
mkdir -p "$(dirname "$LAUNCHER")"
cat > "$LAUNCHER" <<EOF
#!/usr/bin/env bash
# Lanzador de Local AI Manager (usa el Python del entorno virtual).
# --talk y --do van por un cliente mínimo sin Qt: avisa a la app abierta en unos ms.
case "\${1:-}" in
    --talk|--do|--do=*) exec "$PY" -I -S "$APP_DIR/nm_talk.py" "\$@" ;;
esac
exec "$PY" "$APP_DIR/local_ai_manager.py" "\$@"
EOF
chmod +x "$LAUNCHER"
if [ -e "$OLD_LAUNCHER" ]; then        # el nombre de antes sigue valiendo para tus atajos
    cat > "$OLD_LAUNCHER" <<EOF
#!/usr/bin/env bash
# Nemotron Manager ahora se llama Local AI Manager: este nombre se mantiene para tus atajos.
exec "$LAUNCHER" "\$@"
EOF
    chmod +x "$OLD_LAUNCHER"
    echo "  $OLD_LAUNCHER sigue funcionando (llama a $LAUNCHER)"
fi

echo "→ Creando acceso en el menú"
mkdir -p "$(dirname "$DESKTOP")"
cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=Local AI Manager
Comment=Gestor local de llama.cpp y modelos de IA (Nemotron, Qwen…)
Exec=sh -c '"$LAUNCHER" >> "$LOG" 2>&1 || notify-send -i dialog-error "Local AI Manager" "No se pudo abrir. Mira $LOG"'
Icon=utilities-terminal
Terminal=false
Categories=Utility;Development;
StartupWMClass=local-ai-manager
EOF
[[ -f "$DESKTOP" ]] || { echo "  ✗ No se pudo crear $DESKTOP"; exit 1; }
rm -f "$OLD_DESKTOP"                    # la entrada del menú de Nemotron Manager

echo "→ Comprobando que la app importa bien…"
if ! QT_QPA_PLATFORM=offscreen "$PY" -c "import sys; sys.path.insert(0, '$APP_DIR'); import nm_common, nm_filetools, nm_sources" ; then
    echo "  ✗ Algo ha fallado al importar la app. Revisa los mensajes de arriba."; exit 1
fi

echo "✓ Listo. Ábrelo desde el menú (Local AI Manager) o con:"
echo "  $LAUNCHER"
echo "  Atajo de voz para Cinnamon:  $LAUNCHER --talk"
echo "  Para desinstalar:            $LAUNCHER --uninstall"
if [[ ":$PATH:" != *":$HOME/.local/bin:"* ]]; then
    echo "  (~/.local/bin no está en tu PATH en esta sesión; usa la ruta completa o reinicia sesión.)"
fi
echo
echo "  Nota: si instalaste una versión anterior con pip --user, PySide6/faster-whisper/piper"
echo "  siguen en ~/.local/lib/python3*/. Puedes quitarlos con:"
echo "  python3 -m pip uninstall --user --break-system-packages PySide6 faster-whisper piper-tts"
