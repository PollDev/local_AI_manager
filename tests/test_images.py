"""Pruebas del análisis de color de imágenes (nm_images + herramientas del asistente)."""
from pathlib import Path

import pytest

from nm_filetools import FileTools, apply_plan
from nm_images import analyze_pixels, color_name

QtGui = pytest.importorskip("PySide6.QtGui")


def make_img(p: Path, colors, w=120, h=80, fmt="PNG"):
    """Imagen con franjas verticales de los colores dados [(r, g, b), ...]."""
    p.parent.mkdir(parents=True, exist_ok=True)
    img = QtGui.QImage(w, h, QtGui.QImage.Format_RGB32)
    band = w // len(colors)
    for x in range(w):
        r, g, b = colors[min(x // band, len(colors) - 1)]
        for y in range(h):
            img.setPixelColor(x, y, QtGui.QColor(r, g, b))
    assert img.save(str(p), fmt)
    return p


NARANJA, ROJO, AMARILLO = (240, 120, 30), (210, 30, 30), (240, 210, 40)
AZUL, CIAN, VERDE_AZUL = (30, 80, 220), (40, 190, 220), (30, 160, 150)
GRIS, BLANCO, NEGRO = (128, 128, 128), (250, 250, 250), (5, 5, 5)


# --------------------------------------------------------------- sin Qt
def test_nombres_de_color():
    assert color_name(*ROJO) == "rojo"
    assert color_name(*AZUL) == "azul"
    assert color_name(*NEGRO) == "negro"
    assert color_name(*BLANCO) == "blanco"
    assert color_name(110, 60, 20) == "marrón"


@pytest.mark.parametrize("pix, esperado", [
    ([NARANJA] * 50 + [ROJO] * 50, "cálida"),
    ([AZUL] * 50 + [CIAN] * 50, "fría"),
    ([GRIS] * 40 + [BLANCO] * 30 + [NEGRO] * 30, "neutra"),
    ([NARANJA] * 50 + [AZUL] * 50, "mixta"),
    ([GRIS] * 70 + [AZUL] * 30, "fría"),          # un fondo gris no la vuelve neutra
])
def test_temperatura(pix, esperado):
    r = analyze_pixels(pix)
    assert r["temperature"] == esperado
    assert r["warm_pct"] + r["cool_pct"] + r["neutral_pct"] <= 100


def test_porcentajes():
    r = analyze_pixels([NARANJA] * 60 + [GRIS] * 40)
    assert r["neutral_pct"] == 40 and r["warm_pct"] == 60 and r["cool_pct"] == 0
    assert r["dominant_colors"][0].startswith("naranja")


# ---------------------------------------------------------- herramientas
def test_analyze_image(sandbox):
    p = make_img(sandbox / "atardecer.png", [NARANJA, ROJO, AMARILLO])
    r = FileTools([str(sandbox)]).call("analyze_image", {"path": str(p)})
    assert r["temperature"] == "cálida"
    assert r["size_px"] == "120x80"
    assert "_kind" not in r


def test_analyze_image_jpg_grande(sandbox):
    p = make_img(sandbox / "mar.jpg", [AZUL, CIAN], w=1600, h=900, fmt="JPG")
    r = FileTools([str(sandbox)]).call("analyze_image", {"path": str(p)})
    assert r["temperature"] == "fría" and r["size_px"] == "1600x900"


def test_errores(sandbox, tmp_path):
    ft = FileTools([str(sandbox)])
    (sandbox / "nota.txt").write_text("hola")
    (sandbox / "roto.png").write_bytes(b"esto no es un png")
    fuera = make_img(tmp_path / "fuera.png", [ROJO])
    assert "error" in ft.call("analyze_image", {"path": str(sandbox / "nota.txt")})
    assert "error" in ft.call("analyze_image", {"path": str(sandbox / "roto.png")})
    assert "error" in ft.call("analyze_image", {"path": str(fuera)})
    assert "error" in ft.call("classify_images", {"folder": str(sandbox / "nada")})


def test_classify_images(sandbox, tmp_path):
    make_img(sandbox / "a.png", [NARANJA])
    make_img(sandbox / "b.png", [ROJO, AMARILLO])
    make_img(sandbox / "c.png", [AZUL])
    make_img(sandbox / "d.webp", [CIAN, VERDE_AZUL], fmt="WEBP")
    make_img(sandbox / "e.png", [GRIS, BLANCO])
    (sandbox / "roto.png").write_bytes(b"x")
    (sandbox / "nota.txt").write_text("no es imagen")
    # enlace a una imagen de fuera: no se analiza
    (sandbox / "enlace.png").symlink_to(make_img(tmp_path / "fuera.png", [ROJO]))
    r = FileTools([str(sandbox)]).call("classify_images", {"folder": str(sandbox)})
    assert r["totals"] == {"cálida": 2, "fría": 2, "mixta": 0, "neutra": 1}
    assert r["groups"]["cálida"] == ["a.png", "b.png"]
    assert sorted(r["groups"]["fría"]) == ["c.png", "d.webp"]
    assert len(r["errors"]) == 2                     # roto.png y el enlace de fuera
    assert "_groups_full" not in r

    solo_png = FileTools([str(sandbox)]).call("classify_images",
                                              {"folder": str(sandbox), "pattern": "*.webp"})
    assert solo_png["analyzed"] == 1


def test_ordenar_por_color_y_aplicar(sandbox):
    make_img(sandbox / "a.png", [NARANJA])
    make_img(sandbox / "c.png", [AZUL])
    make_img(sandbox / "e.png", [GRIS])
    (sandbox / "Frías").mkdir()                      # ya existe: no se vuelve a crear
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_sort_images_by_color", {"folder": str(sandbox)})
    assert r["planned_moves"] == {"Cálidas": 1, "Frías": 1, "Neutras": 1}
    assert not r["errors"]
    assert sum(e["op"] == "mkdir" for e in ft.plan) == 2
    done, errors = apply_plan(ft.plan, [sandbox])
    assert not errors
    assert (sandbox / "Cálidas" / "a.png").exists()
    assert (sandbox / "Frías" / "c.png").exists()
    assert (sandbox / "Neutras" / "e.png").exists()


def test_ordenar_nombre_no_valido(sandbox):
    make_img(sandbox / "a.png", [NARANJA])
    r = FileTools([str(sandbox)]).call("propose_sort_images_by_color",
                                       {"folder": str(sandbox), "warm_folder": "../fuera"})
    assert "error" in r


def test_propose_move_files(sandbox):
    make_img(sandbox / "a.png", [NARANJA])
    make_img(sandbox / "b.png", [ROJO])
    (sandbox / "dest").mkdir()
    ft = FileTools([str(sandbox)])
    r = ft.call("propose_move_files", {"folder": str(sandbox), "paths": ["a.png", "b.png", "no.png", 3],
                                       "dest_folder": str(sandbox / "dest")})
    assert r["planned"] == 2 and len(r["errors"]) == 2
    assert "error" in ft.call("propose_move_files", {"paths": "a.png", "dest_folder": str(sandbox)})
