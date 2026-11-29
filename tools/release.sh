#!/usr/bin/env bash
# Genera el zip de instalación de Local AI Manager desde git.
#
#   tools/release.sh --tag       crea la etiqueta vX.Y.Z (de VERSION) y su zip
#   tools/release.sh             zip del último commit, sin etiquetar (para probar)
#   --no-tests                   no pasa las pruebas antes
#
# El zip sale de `git archive`: solo lleva lo confirmado, dentro de local_AI_manager/.
set -euo pipefail

usage() { sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; }

TAG=0
TESTS=1
for a in "$@"; do
    case "$a" in
        --tag) TAG=1 ;;
        --no-tests) TESTS=0 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Opción desconocida: $a" >&2; usage >&2; exit 2 ;;
    esac
done

ROOT="$(git -C "$(dirname "$0")" rev-parse --show-toplevel 2>/dev/null)" || {
    echo "✗ No es un repositorio git." >&2; exit 1; }
cd "$ROOT"

VERSION="$(tr -d '[:space:]' < VERSION)"
if [[ ! "$VERSION" =~ ^[0-9]+(\.[0-9]+){1,2}$ ]]; then
    echo "✗ VERSION no válida: «$VERSION» (se espera p. ej. 1.12 o 1.12.1)." >&2; exit 1
fi
if [ -n "$(git status --porcelain)" ]; then
    echo "✗ Hay cambios sin confirmar (no irían en el zip):" >&2
    git status --short >&2
    exit 1
fi
if ! grep -qx "### $VERSION" CHANGELOG.md; then
    echo "✗ Falta la sección «### $VERSION» en CHANGELOG.md." >&2; exit 1
fi
if [ "$TAG" = 1 ] && git rev-parse -q --verify "refs/tags/v$VERSION" >/dev/null; then
    echo "✗ La etiqueta v$VERSION ya existe: sube el número en VERSION." >&2; exit 1
fi

if [ "$TESTS" = 1 ] && [ -d tests ] && ls tests/test_*.py >/dev/null 2>&1; then
    PY=python3                                   # el .venv del repo, si no el de la app
    for cand in "$ROOT/.venv/bin/python" "$HOME/.local/share/local-ai-manager/venv/bin/python"; do
        if [ -x "$cand" ] && "$cand" -c "import pytest" 2>/dev/null; then PY="$cand"; break; fi
    done
    if ! "$PY" -c "import pytest" 2>/dev/null; then
        echo "✗ Falta pytest en $PY ($PY -m pip install pytest) o usa --no-tests." >&2; exit 1
    fi
    echo "→ Pruebas…"
    if ! QT_QPA_PLATFORM=offscreen "$PY" -m pytest -q tests; then
        echo "✗ Las pruebas fallan: no se publica." >&2; exit 1
    fi
fi

REF=HEAD
NAME="local_AI_manager_${VERSION//./_}"
if [ "$TAG" = 1 ]; then
    git tag -a "v$VERSION" -m "Local AI Manager $VERSION"
    REF="v$VERSION"
    echo "✓ Etiqueta v$VERSION"
else
    NAME="${NAME}_$(git rev-parse --short HEAD)"
fi

mkdir -p dist
OUT="dist/$NAME.zip"
rm -f "$OUT"
git archive --format=zip --prefix=local_AI_manager/ -o "$OUT" "$REF"
echo "✓ $OUT ($(du -h "$OUT" | cut -f1))"
