#!/usr/bin/env bash
# Instala Nemotron Manager para el usuario actual.
# Las dependencias de Python van en un entorno virtual propio (no se toca el Python del sistema).
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
BASE="$HOME/.local/share/nemotron-manager"
APP_DIR="$BASE/app"
VENV="$BASE/venv"
PY="$VENV/bin/python"
LAUNCHER="$HOME/.local/bin/nemotron-manager"
DESKTOP="$HOME/.local/share/applications/nemotron-manager.desktop"
LOG="$BASE/app.log"

ask() {  # ask "pregunta" -> 0 si sí (por defecto sí)
    local ans
    read -r -p "  $1 [S/n] " ans || ans=""
    [[ ! "$ans" =~ ^[nN]$ ]]
}

# grep sin -q: con pipefail, "grep -q" cierra la tubería antes de tiempo y ldconfig
# muere por SIGPIPE, lo que daba por ausente una librería que sí estaba.
has_lib() { ldconfig -p | grep -F "$1" >/dev/null; }

echo "Nemotron Manager $(cat "$SRC/VERSION" 2>/dev/null || echo dev)"
echo "→ Comprobando Python y venv…"
if ! python3 -c "import venv, ensurepip" 2>/dev/null; then
    PYVER="$(python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
    echo "  Falta el módulo venv de Python (paquete python3-venv / python${PYVER}-venv)."
    if ask "¿Instalarlo ahora con sudo apt?"; then
        sudo apt install -y "python${PYVER}-venv" || sudo apt install -y python3-venv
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
for t in wmctrl playerctl; do
    command -v "$t" >/dev/null 2>&1 || missing_cmd+=("$t")
done
if [ ${#missing_cmd[@]} -gt 0 ]; then
    echo "  Faltan: ${missing_cmd[*]} (wmctrl: traer ventanas al frente y cerrarlas;"
    echo "  playerctl: pausar y cambiar de canción). Lo demás funciona sin ellas."
    if ask "¿Instalarlas ahora con sudo apt?"; then
        sudo apt install -y "${missing_cmd[@]}" || echo "  ⚠ No se han podido instalar."
    fi
else
    echo "  ✓ wmctrl y playerctl"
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
        sudo apt install -y libxcb-cursor0
    else
        echo "  ⚠ Sin ella la app no abrirá. Instálala con: sudo apt install libxcb-cursor0"
    fi
fi

echo "→ Copiando la app a $APP_DIR"
mkdir -p "$APP_DIR"
rm -f "$APP_DIR"/nm_*.py                 # sin restos de versiones anteriores
rm -rf "$APP_DIR"/blender_bridge "$APP_DIR"/blender_docs
cp "$SRC"/nemotron_manager.py "$SRC"/nm_*.py "$APP_DIR"/
mkdir -p "$APP_DIR"/blender_bridge                 # extensión para Blender (Nemotron Bridge)
cp "$SRC"/blender_bridge/__init__.py "$SRC"/blender_bridge/blender_manifest.toml "$APP_DIR"/blender_bridge/
# documentación de Blender (API + manual) y su buscador, de Blender Lab MCP (GPL-3.0-or-later)
cp -r "$SRC"/blender_docs "$APP_DIR"/
find "$APP_DIR"/blender_docs -name "__pycache__" -type d -prune -exec rm -rf {} +
cp "$SRC"/LICENSE "$SRC"/NOTICE.md "$APP_DIR"/ 2>/dev/null || true
cp "$SRC"/VERSION "$APP_DIR"/ 2>/dev/null || echo "dev" > "$APP_DIR"/VERSION

echo "→ Creando el lanzador $LAUNCHER"
mkdir -p "$(dirname "$LAUNCHER")"
cat > "$LAUNCHER" <<EOF
#!/usr/bin/env bash
# Lanzador de Nemotron Manager (usa el Python del entorno virtual).
exec "$PY" "$APP_DIR/nemotron_manager.py" "\$@"
EOF
chmod +x "$LAUNCHER"

echo "→ Creando acceso en el menú"
mkdir -p "$(dirname "$DESKTOP")"
cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=Nemotron Manager
Comment=Gestor local de llama.cpp y modelos Nemotron
Exec=sh -c '"$LAUNCHER" >> "$LOG" 2>&1 || notify-send -i dialog-error "Nemotron Manager" "No se pudo abrir. Mira $LOG"'
Icon=utilities-terminal
Terminal=false
Categories=Utility;Development;
StartupWMClass=nemotron-manager
EOF
[[ -f "$DESKTOP" ]] || { echo "  ✗ No se pudo crear $DESKTOP"; exit 1; }

echo "→ Comprobando que la app importa bien…"
if ! QT_QPA_PLATFORM=offscreen "$PY" -c "import sys; sys.path.insert(0, '$APP_DIR'); import nm_common, nm_filetools, nm_sources" ; then
    echo "  ✗ Algo ha fallado al importar la app. Revisa los mensajes de arriba."; exit 1
fi

echo "✓ Listo. Ábrelo desde el menú (Nemotron Manager) o con:"
echo "  $LAUNCHER"
echo "  Atajo de voz para Cinnamon:  $LAUNCHER --talk"
if [[ ":$PATH:" != *":$HOME/.local/bin:"* ]]; then
    echo "  (~/.local/bin no está en tu PATH en esta sesión; usa la ruta completa o reinicia sesión.)"
fi
echo
echo "  Nota: si instalaste una versión anterior con pip --user, PySide6/faster-whisper/piper"
echo "  siguen en ~/.local/lib/python3*/. Puedes quitarlos con:"
echo "  python3 -m pip uninstall --user --break-system-packages PySide6 faster-whisper piper-tts"
