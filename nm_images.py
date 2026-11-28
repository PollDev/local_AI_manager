"""
Análisis de color de imágenes para el asistente (solo lectura).

El modelo de texto no ve las imágenes: estas funciones calculan en local, con QImage
(ya incluido en PySide6, sin dependencias nuevas), datos objetivos de color que el
modelo puede usar para responder o para proponer cómo ordenarlas:

- temperatura: cálida / fría / mixta / neutra (blanco y negro, grises);
- reparto cálido / frío / neutro en %;
- colores predominantes con nombre en español;
- color medio y luminosidad.

No identifica objetos ni personas: solo colores.

Cálculo de la temperatura: cada píxel aporta cos(tono − 30°) (≈ +1 en naranja,
≈ −1 en azul cian; verdes y magentas, cerca de 0), ponderado por saturación × brillo
para que los grises y las sombras no cuenten.
"""
import colorsys
import fnmatch
import math
import os
from collections import Counter
from pathlib import Path

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".tga"}
MAX_IMAGE_BYTES = 150_000_000
SAMPLE_SIDE = 64                 # se reduce a 64 px de lado: sobra para el color
MAX_BATCH = 500                  # imágenes por llamada a classify_images
MAX_DETAILS = 40                 # detalle por imagen que se devuelve al modelo
MAX_GROUP_NAMES = 150            # nombres en los grupos (los totales son siempre exactos)
WARM_T, COOL_T = 0.15, -0.15     # umbrales de la puntuación de temperatura
MIN_CHROMA = 0.06                # por debajo, la imagen se considera neutra

LABELS = {"warm": "cálida", "cool": "fría", "mixed": "mixta", "neutral": "neutra"}

_HUE_NAMES = [(15, "rojo"), (45, "naranja"), (70, "amarillo"), (100, "verde lima"),
              (150, "verde"), (190, "cian"), (220, "azul celeste"), (255, "azul"),
              (285, "violeta"), (320, "magenta"), (345, "rosa"), (360, "rojo")]


class ImageError(Exception):
    pass


def is_image(p: Path) -> bool:
    return p.suffix.lower() in IMAGE_EXTS


def color_name(r: int, g: int, b: int) -> str:
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    if v < 0.15:
        return "negro"
    if s < 0.15:
        return "blanco" if v > 0.85 else "gris claro" if v > 0.6 else "gris" if v > 0.3 else "gris oscuro"
    deg = h * 360
    if (deg < 45 or deg >= 345) and v < 0.65 and s > 0.3:
        return "marrón" if deg < 45 else "granate"
    if 45 <= deg < 70 and v < 0.6:
        return "ocre"
    name = next(n for limit, n in _HUE_NAMES if deg < limit)
    if s < 0.35 and v > 0.7:
        name += " pastel"
    return name


def _load_sample(p: Path):
    """QImage reducida (RGBA8888) a ~SAMPLE_SIDE px de lado. Devuelve (img, ancho, alto originales)."""
    from PySide6.QtCore import QSize, Qt
    from PySide6.QtGui import QImage, QImageReader

    if p.stat().st_size > MAX_IMAGE_BYTES:
        raise ImageError("Imagen demasiado grande.")
    reader = QImageReader(str(p))
    reader.setAutoTransform(True)
    size = reader.size()
    w, h = size.width(), size.height()
    if w > 0 and h > 0 and max(w, h) > SAMPLE_SIDE * 4:
        # los lectores que lo admiten (JPEG) decodifican ya reducido: mucho más rápido
        k = SAMPLE_SIDE * 4 / max(w, h)
        reader.setScaledSize(QSize(max(1, round(w * k)), max(1, round(h * k))))
    img = reader.read()
    if img.isNull():
        raise ImageError(f"No se puede leer la imagen ({reader.errorString()}).")
    if w <= 0 or h <= 0:
        w, h = img.width(), img.height()
    if max(img.width(), img.height()) > SAMPLE_SIDE:
        img = img.scaled(SAMPLE_SIDE, SAMPLE_SIDE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return img.convertToFormat(QImage.Format_RGBA8888), w, h


def _pixels(img):
    """Itera (r, g, b) de los píxeles no transparentes."""
    bpl, iw, ih = img.bytesPerLine(), img.width(), img.height()
    data = bytes(img.constBits())[:bpl * ih]
    for y in range(ih):
        row = data[y * bpl: y * bpl + iw * 4]
        for x in range(0, iw * 4, 4):
            if row[x + 3] >= 128:
                yield row[x], row[x + 1], row[x + 2]


def analyze_pixels(pixels) -> dict:
    """Análisis de una secuencia de (r, g, b) 0-255. Sin Qt: se puede probar aparte."""
    n = 0
    w_sum = warm_score = 0.0
    warm_w = cool_w = 0.0
    neutral = 0
    lum = 0.0
    avg = [0, 0, 0]
    names = Counter()
    for r, g, b in pixels:
        n += 1
        avg[0] += r
        avg[1] += g
        avg[2] += b
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        lum += 0.2126 * r + 0.7152 * g + 0.0722 * b
        names[color_name(r, g, b)] += 1
        w = s * v
        if s < 0.15 or v < 0.15:
            neutral += 1
            continue
        t = math.cos(math.radians(h * 360 - 30))
        w_sum += w
        warm_score += w * t
        if t > 0.3:
            warm_w += w
        elif t < -0.3:
            cool_w += w
    if n == 0:
        raise ImageError("La imagen es totalmente transparente.")
    chroma = w_sum / n
    score = warm_score / w_sum if w_sum else 0.0
    if chroma < MIN_CHROMA:
        kind = "neutral"
    elif score > WARM_T:
        kind = "warm"
    elif score < COOL_T:
        kind = "cool"
    else:
        kind = "mixed"
    chromatic = n - neutral
    # reparto en % del total de píxeles: cálido + frío + intermedio + neutro = 100
    warm_pct = round(100 * chromatic / n * (warm_w / w_sum)) if w_sum else 0
    cool_pct = round(100 * chromatic / n * (cool_w / w_sum)) if w_sum else 0
    neutral_pct = round(100 * neutral / n)
    r, g, b = (round(c / n) for c in avg)
    return {
        "temperature": LABELS[kind],
        "warmth_score": round(score, 2),          # −1 muy fría … +1 muy cálida
        "warm_pct": warm_pct, "cool_pct": cool_pct, "neutral_pct": neutral_pct,
        "dominant_colors": [f"{name} {round(100 * c / n)}%" for name, c in names.most_common(3)],
        "average_color": f"#{r:02x}{g:02x}{b:02x} ({color_name(r, g, b)})",
        "brightness": ("oscura" if lum / n < 85 else "clara" if lum / n > 170 else "media"),
        "_kind": kind,
    }


def analyze_file(p: Path) -> dict:
    img, w, h = _load_sample(p)
    res = analyze_pixels(_pixels(img))
    res["size_px"] = f"{w}x{h}"
    return res


def list_images(d: Path, pattern: str = "*", recursive: bool = False) -> list[Path]:
    pat = (pattern or "*").lower()
    it = d.rglob("*") if recursive else d.iterdir()
    out = []
    for p in it:
        rel = p.relative_to(d)
        if any(part.startswith(".") for part in rel.parts):
            continue
        if p.is_file() and is_image(p) and fnmatch.fnmatch(p.name.lower(), pat):
            out.append(p)
    return sorted(out, key=lambda x: str(x).lower())


def classify(d: Path, files: list[Path], within) -> dict:
    """Clasifica varias imágenes. `within(p)` dice si p (ya resuelta) está permitida."""
    groups = {k: [] for k in LABELS.values()}
    details, errors = [], []
    for p in files[:MAX_BATCH]:
        rel = str(p.relative_to(d))
        real = Path(os.path.realpath(p))
        if not within(real):
            errors.append(f"{rel}: enlace fuera de las carpetas permitidas")
            continue
        try:
            r = analyze_file(real)
        except (ImageError, OSError) as e:
            errors.append(f"{rel}: {e}")
            continue
        groups[r["temperature"]].append(rel)
        if len(details) < MAX_DETAILS:
            details.append(f"{rel}: {r['temperature']} (cálido {r['warm_pct']}%, frío "
                           f"{r['cool_pct']}%, neutro {r['neutral_pct']}%; "
                           f"{', '.join(r['dominant_colors'])})")
    shown, budget = {}, MAX_GROUP_NAMES
    for k, v in groups.items():
        if v and budget > 0:
            shown[k] = v[:budget]
            budget -= len(shown[k])
    res = {"folder": str(d), "analyzed": sum(len(v) for v in groups.values()),
           "totals": {k: len(v) for k, v in groups.items()},
           "groups": shown, "details": details,
           "_groups_full": groups}
    if len(files) > MAX_BATCH:
        res["note"] = (f"Hay {len(files)} imágenes; solo se han analizado las {MAX_BATCH} primeras. "
                       "Filtra con pattern para analizar el resto.")
    elif res["analyzed"] > len(details):
        res["note"] = (f"Detalle solo de {len(details)} imágenes; los totales son exactos. "
                       "Para ordenarlas en carpetas usa propose_sort_images_by_color.")
    if errors:
        res["errors"] = errors[:10]
    return res
