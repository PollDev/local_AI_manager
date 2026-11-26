#!/usr/bin/env bash
# Instala Nemotron Manager para el usuario actual (sin sudo, salvo PySide6 si falta pip).
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
APP_DIR="$HOME/.local/share/nemotron-manager/app"
DESKTOP="$HOME/.local/share/applications/nemotron-manager.desktop"
LOG="$HOME/.local/share/nemotron-manager/app.log"

echo "→ Comprobando PySide6…"
if ! python3 -c "import PySide6" 2>/dev/null; then
    python3 -m pip install --user --break-system-packages PySide6
fi

echo "→ Comprobando dependencias de voz (opcionales)…"
if ! python3 -c "import faster_whisper, piper" 2>/dev/null; then
    read -r -p "  ¿Instalar soporte de voz (faster-whisper + piper-tts, ~300 MB)? [S/n] " ans
    if [[ ! "$ans" =~ ^[nN]$ ]]; then
        python3 -m pip install --user --break-system-packages faster-whisper piper-tts
    fi
fi

echo "→ Comprobando librerías de sistema para Qt…"
if ! ldconfig -p | grep -q "libxcb-cursor.so.0"; then
    echo "  Falta libxcb-cursor0 (Qt la necesita para abrir ventanas en X11)."
    read -r -p "  ¿Instalarla ahora con sudo apt? [S/n] " ans
    if [[ ! "$ans" =~ ^[nN]$ ]]; then
        sudo apt install -y libxcb-cursor0
    else
        echo "  ⚠ Sin ella la app no abrirá. Instálala con: sudo apt install libxcb-cursor0"
    fi
fi

echo "→ Copiando la app a $APP_DIR"
mkdir -p "$APP_DIR"
cp "$SRC"/nemotron_manager.py "$SRC"/nm_*.py "$APP_DIR"/

echo "→ Creando lanzador en el menú"
mkdir -p "$(dirname "$DESKTOP")"
cat > "$DESKTOP" <<EOF
[Desktop Entry]
Type=Application
Name=Nemotron Manager
Comment=Gestor local de llama.cpp y modelos Nemotron
Exec=sh -c 'python3 "$APP_DIR/nemotron_manager.py" >> "$LOG" 2>&1 || notify-send -i dialog-error "Nemotron Manager" "No se pudo abrir. Mira $LOG"'
Icon=utilities-terminal
Terminal=false
Categories=Utility;Development;
StartupWMClass=nemotron-manager
EOF

echo "✓ Listo. Ábrelo desde el menú (Nemotron Manager) o con:"
echo "  python3 \"$APP_DIR/nemotron_manager.py\""
