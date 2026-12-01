"""Órdenes: escribir dentro de otras apps (xdotool) y nombres traducidos por gettext."""
import json
import struct

import pytest

import nm_commands as nc
from test_commands import DESKTOPS, FakeRunner, engine, win  # noqa: F401  (fixtures)

WINS = ("0x03400007  0 gnome-calculator.Gnome-calculator  pc Calculadora\n"
        "0x03600001  0 xed.Xed  pc Sin título 1 - Editor de textos\n"
        "0x03800002  0 gnome-terminal-server.Gnome-terminal  pc usuario@pc: ~\n")


@pytest.fixture
def eng(engine, monkeypatch):
    engine.runner.have |= {"xdotool"}
    engine.runner.windows_out = WINS
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    return engine


def last_xdotool(eng):
    return [c for c in eng.runner.ran if c[0] == "xdotool"][-1]


# ----------------------------------------------------------------- reglas
@pytest.mark.parametrize("text,query,label,keys,explicit", [
    ("Dentro de la calculadora, escribe 1955.", "1955", "calculadora", (), True),
    ("Escribe dentro, esto mola mucho.", "esto mola mucho", "", (), True),
    ("escribe ahí: ¿qué tal estás?", "¿qué tal estás?", "", (), True),
    ("en el editor de texto escribe Hola, mundo", "Hola, mundo", "editor de texto", (), True),
    ("escribe Hola, mundo en el editor de texto", "Hola, mundo", "editor de texto", (), True),
    ("escribe en la calculadora: 12 por 3 y pulsa intro", "12 por 3", "calculadora",
     ("Return",), True),
    ("escribe en el editor de texto: segunda línea", "segunda línea", "editor de texto", (),
     True),
    ("escribe en él: hola", "hola", "", (), True),
    ("escribe la lista de la compra", "la lista de la compra", "", (), False),
])
def test_reglas_escribir(eng, text, query, label, keys, explicit):
    a = eng.plan(text)
    assert (a.kind, a.query, a.label, a.keys, a.explicit) == ("type", query, label, keys,
                                                              explicit)


def test_pulsar_teclas(eng):
    a = eng.plan("pulsa intro")
    assert (a.kind, a.keys, a.query) == ("type", ("Return",), "")
    assert eng.plan("dale al igual en la calculadora").label == "calculadora"
    assert eng.plan("dale a play").kind == "media"                  # no es una tecla


def test_no_son_escribir(eng):
    assert eng.plan("el asistente escribe muy bien") is None
    assert eng.plan("escribe en notas.txt una línea") is None      # archivo: el asistente
    assert eng.plan("en la playa escribe algo") is None              # «la playa» no es una app
    a = eng.plan("escribe en la libreta mágica: hola")
    assert a.kind == "reply" and "libreta mágica" in a.label


# ----------------------------------------------------------------- ejecutar
def test_escribe_en_la_calculadora(eng):
    r = eng.execute(eng.plan("dentro de la calculadora escribe 1955 por 3 y pulsa intro"))
    assert r.ok and r.message == "Escrito en Calculadora: «1955*3» y pulsado intro."
    x = [c for c in eng.runner.ran if c[0] == "xdotool"]
    assert x[-2:] == [["xdotool", "windowactivate", "--sync", "0x03400007",
                       "type", "--delay", "12", "--", "1955*3"],
                      ["xdotool", "key", "--clearmodifiers", "Return"]]


def test_escribe_dentro_de_la_ultima_app(eng):
    a = eng.plan("abre el editor de texto")
    eng.memory.add("abre el editor de texto", a, eng.execute(a).message, True)
    r = eng.execute(eng.plan("Escribe dentro, esto mola mucho."))
    assert r.message == "Escrito en Editor de textos: «esto mola mucho»."
    assert last_xdotool(eng)[3] == "0x03600001" and last_xdotool(eng)[-1] == "esto mola mucho"


def test_sin_app_usa_la_ventana_activa_que_no_sea_esta(eng, monkeypatch):
    eng.runner.replies[("xdotool", "getactivewindow", "getwindowpid")] = (0, "1234\n")
    eng.runner.replies[("xdotool", "getactivewindow")] = (0, "54525959\n")
    r = eng.execute(eng.plan("escribe ahí: hola"))
    assert r.ok and last_xdotool(eng)[3] == hex(54525959)
    import os
    eng.runner.replies[("xdotool", "getactivewindow", "getwindowpid")] = (0, f"{os.getpid()}\n")
    assert "¿Dónde lo escribo?" in eng.execute(eng.plan("escribe ahí: hola")).message


def test_nunca_en_una_terminal(eng):
    eng.runner.ran.clear()
    r = eng.execute(nc.Action("type", query="rm -rf ~", label="terminal", keys=("Return",)))
    assert not r.ok and "terminal no escribo" in r.message
    assert not [c for c in eng.runner.ran if c[:2] == ["xdotool", "windowactivate"]]


def test_sin_ventana_sin_xdotool_wayland(eng, monkeypatch):
    eng.runner.windows_out = ""
    assert "no tiene ninguna ventana" in eng.execute(
        eng.plan("en la calculadora escribe 2")).message
    eng.runner.have.discard("xdotool")
    assert "sudo apt install xdotool" in eng.execute(eng.plan("escribe ahí: 2")).message
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    assert "X11" in eng.execute(eng.plan("escribe ahí: 2")).message


def test_modelo_escribe(eng):
    a = eng.action_from_model(json.dumps({"action": "type", "target": "Calculadora",
                                          "query": "1955⏎", "reply": ""}))
    assert (a.kind, a.query, a.keys, a.label) == ("type", "1955", ("Return",), "calculadora")
    a = eng.action_from_model(json.dumps({"action": "type", "target": "Inventada",
                                          "query": "x", "reply": ""}))
    assert a.kind == "reply"
    assert "type" in eng.model_schema()["properties"]["action"]["enum"]


def test_asistente_no_coge_escribe_a_secas(win, monkeypatch):
    tab = win.assistant
    sent = []
    monkeypatch.setattr(tab, "_start_turn", lambda text, voice=False, shown=None: sent.append(text))
    tab.input.setText("escribe una función que sume dos números")
    tab.send()
    assert sent == ["escribe una función que sume dos números"]


# ----------------------------------------------------------------- nombres por gettext
def write_mo(path, msgs: dict):
    """Un .mo mínimo (formato GNU) con las traducciones dadas."""
    keys = sorted(msgs)
    ids = b"".join(k.encode() + b"\0" for k in keys)
    strs = b"".join(msgs[k].encode() + b"\0" for k in keys)
    n = len(keys)
    ko = 7 * 4 + 16 * n
    vo = ko + len(ids)
    kt, vt, o1, o2 = [], [], 0, 0
    for k in keys:
        kt += [len(k.encode()), ko + o1]
        o1 += len(k.encode()) + 1
        vt += [len(msgs[k].encode()), vo + o2]
        o2 += len(msgs[k].encode()) + 1
    out = struct.pack("Iiiiiii", 0x950412de, 0, n, 7 * 4, 7 * 4 + 8 * n, 0, 0)
    out += struct.pack(f"{2 * n}i", *kt) + struct.pack(f"{2 * n}i", *vt) + ids + strs
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out)


def test_nombre_traducido_por_gettext(tmp_path, monkeypatch):
    loc = tmp_path / "locale"
    write_mo(loc / "es" / "LC_MESSAGES" / "calc-demo.mo",
             {"Calculator": "Calculadora", "Text Editor": "Editor de textos"})
    monkeypatch.setattr(nc, "LOCALE_DIRS", [str(loc)])
    monkeypatch.setattr(nc, "_GT_CACHE", {})
    monkeypatch.setenv("LANGUAGE", "es_ES:es")
    d = tmp_path / "apps"
    d.mkdir()
    (d / "calc.desktop").write_text("[Desktop Entry]\nName=Calculator\nExec=calc-demo\n"
                                    "Type=Application\nX-Ubuntu-Gettext-Domain=calc-demo\n")
    app = nc.parse_desktop(d / "calc.desktop", "calc.desktop")
    assert app.name == "Calculadora" and "Calculator" in app.names


def test_calculadora_aunque_solo_venga_en_ingles(tmp_path):
    d = tmp_path / "apps"
    d.mkdir()
    (d / "calc.desktop").write_text("[Desktop Entry]\nName=Calculator\nExec=calc-demo\n"
                                    "Type=Application\n")
    e = nc.CommandEngine({}, index=nc.AppIndex([d]), runner=FakeRunner())
    a = e.plan("Abre la calculadora.")
    assert a.kind == "open_app" and a.app.name == "Calculator"
    assert DESKTOPS                                   # (las de prueba siguen igual)
