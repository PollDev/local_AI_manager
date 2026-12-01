"""Navegador: programa de la extensión (native messaging), instalación y órdenes."""
import base64
import hashlib
import json
import zipfile
import os
import shutil
import stat
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import nm_browser as nb
import nm_browser_host as nh
import nm_commands as nc
from test_commands import FakeRunner, engine, win  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parent.parent


# ----------------------------------------------------------------- extensión falsa
class FakeExtension:
    """Hace de navegador: lee lo que escribe el programa y contesta."""

    def __init__(self, sock_dir, answer=None):
        r1, w1 = os.pipe()                 # extensión → programa
        r2, w2 = os.pipe()                 # programa → extensión
        self.to_host = os.fdopen(w1, "wb")
        self.from_host = os.fdopen(r2, "rb")
        self.host = nh.Host(os.fdopen(r1, "rb"), os.fdopen(w2, "wb"), sock_dir)
        self.answer = answer or (lambda m: {"ok": m["cmd"], "args": m["args"]})
        self.got = []
        self.thread = threading.Thread(target=self.host.run, daemon=True)

    def send(self, obj):
        data = json.dumps(obj).encode()
        self.to_host.write(struct.pack("=I", len(data)) + data)
        self.to_host.flush()

    def loop(self):
        while True:
            raw = self.from_host.read(4)
            if len(raw) < 4:
                return
            msg = json.loads(self.from_host.read(struct.unpack("=I", raw)[0]))
            self.got.append(msg)
            reply = self.answer(msg)
            if reply is not None:
                self.send(dict(reply, id=msg["id"]))

    def start(self):
        self.thread.start()
        self.send({"type": "hello", "browser": "Brave", "version": "1.0"})
        threading.Thread(target=self.loop, daemon=True).start()
        for _ in range(100):
            if self.host.path and self.host.path.exists() and self.host.info:
                return self
            time.sleep(0.02)
        raise AssertionError("el programa no arranca")

    def close(self):
        self.to_host.close()
        self.thread.join(5)


@pytest.fixture
def ext(tmp_path):
    e = FakeExtension(tmp_path / "run").start()
    yield e
    e.close()


def test_programa_reenvia_ordenes(ext, tmp_path):
    link = nb.BrowserLink(tmp_path / "run")
    assert link.hello()["browser"] == "Brave"
    res = link.call("tabs", {"x": 1})
    assert res == {"ok": "tabs", "args": {"x": 1}}
    assert ext.got[-1]["cmd"] == "tabs"
    assert stat.S_IMODE(os.stat(tmp_path / "run").st_mode) == 0o700
    assert stat.S_IMODE(os.stat(ext.host.path).st_mode) == 0o600


def test_programa_errores(tmp_path):
    e = FakeExtension(tmp_path / "run", answer=lambda m: (
        None if m["cmd"] == "lento" else {"error": "esa pestaña no es de YouTube"})).start()
    link = nb.BrowserLink(tmp_path / "run")
    with pytest.raises(nb.BrowserError, match="no es de YouTube"):
        link.call("player", {})
    with pytest.raises(nb.BrowserError, match="a tiempo"):
        link.call("lento", {}, timeout=0.3)
    import socket as so
    s = so.socket(so.AF_UNIX)
    s.connect(str(e.host.path))
    s.sendall(b"esto no es json\n")
    assert "no válida" in s.recv(1000).decode()
    s.close()
    e.close()                                         # el navegador se cierra
    assert not e.host.path.exists()
    with pytest.raises(nb.BrowserError, match="ningún navegador"):
        nb.BrowserLink(tmp_path / "run").call("tabs")


def test_socket_huerfano_se_borra(tmp_path):
    import socket as so
    d = tmp_path / "run"
    d.mkdir()
    s = so.socket(so.AF_UNIX)
    s.bind(str(d / "999.sock"))
    s.close()                                         # nadie escucha
    assert nb.BrowserLink(d).hello() is None and not (d / "999.sock").exists()


def test_programa_de_verdad(tmp_path):
    """El programa tal como lo lanza el navegador, con la longitud de cada mensaje."""
    env = dict(os.environ, XDG_RUNTIME_DIR=str(tmp_path))
    p = subprocess.Popen([sys.executable, "-I", str(ROOT / "nm_browser_host.py"),
                          "chrome-extension://x/"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, env=env)
    hello = json.dumps({"type": "hello", "browser": "Chromium", "version": "1.0"}).encode()
    p.stdin.write(struct.pack("=I", len(hello)) + hello)
    p.stdin.flush()
    d = tmp_path / "local-ai-manager-browser"
    for _ in range(200):
        if list(d.glob("*.sock")):
            break
        time.sleep(0.02)
    link = nb.BrowserLink(d)
    out = {}

    def ask():
        out["r"] = link.call("tabs", timeout=5)

    t = threading.Thread(target=ask)
    t.start()
    n = struct.unpack("=I", p.stdout.read(4))[0]
    msg = json.loads(p.stdout.read(n))
    assert msg["cmd"] == "tabs"
    reply = json.dumps({"id": msg["id"], "tabs": [{"id": 3, "title": "Música"}]}).encode()
    p.stdin.write(struct.pack("=I", len(reply)) + reply)
    p.stdin.flush()
    t.join(5)
    assert out["r"]["tabs"][0]["title"] == "Música"
    p.stdin.close()
    assert p.wait(5) == 0 and not list(d.glob("*.sock"))


# ----------------------------------------------------------------- instalación
def test_id_de_la_extension_sale_de_su_clave():
    key = json.loads((ROOT / "browser_ext" / "manifest.json").read_text())["key"]
    h = hashlib.sha256(base64.b64decode(key)).hexdigest()[:32]
    assert "".join(chr(ord("a") + int(c, 16)) for c in h) == nb.EXT_ID


def test_permisos_minimos():
    m = json.loads((ROOT / "browser_ext" / "manifest.json").read_text())
    assert m["host_permissions"] == ["https://www.youtube.com/*", "https://music.youtube.com/*"]
    assert set(m["permissions"]) == {"tabs", "scripting", "nativeMessaging", "alarms"}
    js = (ROOT / "browser_ext" / "background.js").read_text()
    assert "eval(" not in js and "new Function" not in js


@pytest.mark.skipif(not shutil.which("node"), reason="sin node")
def test_extension_sin_errores_de_sintaxis():
    r = subprocess.run(["node", "--check", str(ROOT / "browser_ext" / "background.js")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_instalar(no_real_browser):
    cfg = no_real_browser / "config"
    (cfg / "BraveSoftware" / "Brave-Browser").mkdir(parents=True)
    (cfg / "raro").mkdir()
    (cfg / "raro" / "Local State").write_text("{}")
    (cfg / "nada").mkdir()                              # no es un navegador
    assert nb.installed_in() == [] and nb.ext_outdated()
    done = nb.install("/usr/bin/python3")
    assert done == ["Brave", "raro"] and nb.installed_in() == ["Brave", "raro"]
    man = json.loads((cfg / "BraveSoftware/Brave-Browser/NativeMessagingHosts/"
                      "com.localaimanager.browser.json").read_text())
    assert man["allowed_origins"] == [f"chrome-extension://{nb.EXT_ID}/"]
    launcher = Path(man["path"])
    assert os.access(launcher, os.X_OK) and "/usr/bin/python3" in launcher.read_text()
    assert "nm_browser_host.py" in launcher.read_text()
    assert (nb.ext_dir() / "manifest.json").is_file() and not nb.ext_outdated()
    assert nb.needs_update()                                   # lanzador de otro Python
    nb.install()
    assert not nb.needs_update()
    (nb.ext_dir() / "background.js").write_text("// viejo")
    assert nb.ext_outdated() and nb.needs_update()
    paths = nb.uninstall_paths()
    assert launcher in paths and nb.ext_dir() in paths and len(paths) == 4


def test_firefox(no_real_browser, monkeypatch):
    home = no_real_browser / "home"
    (home / ".librewolf").mkdir(parents=True)
    assert nb.firefox_dirs() == [("LibreWolf", home / ".librewolf")]
    monkeypatch.setattr(nb, "firefox_installed", lambda: True)    # Firefox sin abrir aún
    assert [n for n, _ in nb.firefox_dirs()] == ["Firefox", "LibreWolf"]
    done = nb.install("/usr/bin/python3")
    assert done == ["Firefox", "LibreWolf"] and nb.installed_in() == ["Firefox", "LibreWolf"]
    man = json.loads((home / ".mozilla/native-messaging-hosts/com.localaimanager.browser.json")
                     .read_text())
    assert man["allowed_extensions"] == [nb.GECKO_ID] and "allowed_origins" not in man
    assert man["path"] == str(nb.launcher_path()) and man["type"] == "stdio"
    # su propio manifiesto: MV2 persistente, mismos permisos y versión, sin la clave de Chromium
    chrome = json.loads((ROOT / "browser_ext" / "manifest.json").read_text())
    ff = json.loads((nb.firefox_ext_dir() / "manifest.json").read_text())
    assert ff["manifest_version"] == 2 and ff["background"] == {"scripts": ["background.js"],
                                                                "persistent": True}
    assert ff["version"] == chrome["version"] and "key" not in ff
    assert ff["browser_specific_settings"]["gecko"]["id"] == nb.GECKO_ID
    assert set(ff["permissions"]) == set(chrome["permissions"]) | set(chrome["host_permissions"])
    with zipfile.ZipFile(nb.firefox_xpi()) as z:
        assert sorted(z.namelist()) == ["background.js", "manifest.json"]
        assert json.loads(z.read("manifest.json")) == ff
        assert z.read("background.js") == (ROOT / "browser_ext" / "background.js").read_bytes()
    assert not nb.ext_outdated()
    (nb.firefox_ext_dir() / "background.js").write_text("// viejo")
    assert nb.ext_outdated()
    paths = nb.uninstall_paths()
    assert nb.firefox_ext_dir() in paths and nb.firefox_xpi() in paths
    assert sum(p.suffix == ".json" for p in paths) == 2


def test_background_vale_para_firefox():
    js = (ROOT / "browser_ext" / "background.js").read_text()
    assert 'const api = typeof browser !== "undefined" ? browser : chrome;' in js
    assert js.count("chrome") == 2                       # solo en el comentario y esa línea
    assert "Firefox" in js


# ----------------------------------------------------------------- elegir pestaña
TABS = [
    {"id": 1, "title": "Bandeja de entrada - Gmail", "url": "https://mail.google.com/mail/u/0/",
     "active": True, "focused": True, "audible": False},
    {"id": 2, "title": "Lofi beats - YouTube", "url": "https://www.youtube.com/watch?v=x",
     "active": False, "focused": True, "audible": False},
    {"id": 3, "title": "YouTube Music", "url": "https://music.youtube.com/watch?v=y",
     "active": True, "focused": False, "audible": True},
    {"id": 4, "title": "Rigging - Google Docs", "url": "https://docs.google.com/x",
     "active": False, "focused": False, "audible": False},
]


def test_elegir_pestana():
    assert nb.player_tab(TABS)["id"] == 3                     # la que suena
    assert nb.player_tab(TABS, "youtube")["id"] == 2
    assert nb.player_tab([TABS[0]]) is None
    assert nb.tab_for_url(TABS, "https://music.youtube.com")["id"] == 3
    assert nb.tab_for_url(TABS, "https://www.youtube.com")["id"] == 2
    assert nb.tab_for_url(TABS, "https://github.com") is None
    f = lambda s: [t["id"] for t in nb.find_tabs(TABS, s, nc.normalize)]   # noqa: E731
    assert f("gmail") == [1] and f("youtube") == [2] and f("youtube music") == [3]
    assert f("google docs") == [4] and f("la de rigging") == [4] and f("twitter") == []


# ----------------------------------------------------------------- órdenes
class FakeBrowser:
    def __init__(self, tabs=None, replies=None):
        self.tabs_list = tabs
        self.calls = []
        self.replies = replies or {}

    def hello(self):
        return {"browser": "Brave", "version": "1.0"} if self.tabs_list is not None else None

    def tabs(self):
        if self.tabs_list is None:
            raise nb.BrowserError("no hay ningún navegador conectado")
        return [dict(t) for t in self.tabs_list]

    def call(self, cmd, args=None, timeout=10):
        if self.tabs_list is None:
            raise nb.BrowserError("no hay ningún navegador conectado")
        self.calls.append((cmd, args))
        r = self.replies.get(cmd, {"done": True})
        r = r(args) if callable(r) else r
        if r.get("error"):
            raise nb.BrowserError(r["error"])
        return r


@pytest.fixture
def eng(engine):
    engine.browser = FakeBrowser(TABS)
    return engine


@pytest.mark.parametrize("text,target,site,value", [
    ("sube el volumen de la canción", "volume_up", "", 0),
    ("súbele el volumen al vídeo", "volume_up", "", 0),
    ("baja el volumen de youtube music", "volume_down", "youtube_music", 0),
    ("baja un poco la canción", "volume_down", "", 0),
    ("pon la canción al 30", "volume_set", "", 30),
    ("volumen del vídeo al cincuenta por ciento", "volume_set", "", 50),
    ("silencia el vídeo", "mute", "", 0),
    ("quita el silencio a youtube", "unmute", "youtube", 0),
    ("me gusta esta canción", "like", "", 0),
    ("dale like", "like", "", 0),
    ("Dale a me gusta a esta canción", "like", "", 0),
    ("esta canción me encanta", "like", "", 0),
    ("no me gusta esta canción", "dislike", "", 0),
    ("quítale el me gusta", "unlike", "", 0),
    ("¿qué canción es esta?", "now_playing", "", 0),
    ("¿qué suena?", "now_playing", "", 0),
])
def test_reglas_reproductor(eng, text, target, site, value):
    a = eng.plan(text)
    assert (a.kind, a.target, a.query, a.value) == ("player", target, site, value)


def test_volumen_del_pc_sigue_igual(eng):
    assert eng.plan("sube el volumen").kind == "volume"
    assert eng.plan("silencia la música").kind == "volume"
    assert eng.plan("me gusta").explicit is False             # a secas: no en los asistentes


@pytest.mark.parametrize("text,target,query", [
    ("ve a la pestaña de Gmail", "focus", "gmail"),
    ("cambia a la pestaña de youtube", "focus", "youtube"),
    ("cierra esta pestaña", "close", ""),
    ("cierra la pestaña de youtube", "close", "youtube"),
    ("cierra las pestañas de google docs", "close_all", "google docs"),
    ("¿qué pestañas tengo abiertas?", "list", ""),
])
def test_reglas_pestanas(eng, text, target, query):
    a = eng.plan(text)
    assert (a.kind, a.target, a.query) == ("tab", target, query)


def test_poner_es_buscar_y_reproducir(eng):
    a = eng.plan("ponme el vídeo de la receta de croquetas")
    assert a.play and a.target == "youtube" and a.query == "la receta de croquetas"
    assert eng.plan("pon bohemian rhapsody") is None          # «pon X» a secas: el modelo
    a = eng.plan("pon bohemian rhapsody en youtube music")
    assert a.kind == "search" and a.play and a.target == "youtube_music"
    assert eng.plan("ponme música de Queen").play
    assert not eng.plan("busca lofi en youtube music").play
    assert not eng.plan("pon tutoriales en google").play        # Google no reproduce


def test_me_gusta(eng):
    r = eng.execute(eng.plan("me gusta esta canción"))
    assert eng.browser.calls[-1] == ("player", {"tabId": 3, "action": "like", "value": None})
    eng.browser.replies["player"] = {"done": True, "title": "Bohemian Rhapsody"}
    assert eng.execute(eng.plan("dale like")).message == "Me gusta: «Bohemian Rhapsody»."
    eng.browser.replies["player"] = {"already": True, "title": "Bohemian Rhapsody"}
    assert "Ya le habías dado" in eng.execute(eng.plan("dale like")).message
    assert r.ok


def test_volumen_del_video(eng):
    eng.browser.replies["player"] = lambda a: {"volume": 40, "title": "x"}
    r = eng.execute(eng.plan("baja el volumen del vídeo de youtube"))
    assert r.message == "Volumen de YouTube al 40 %."
    assert eng.browser.calls[-1][1]["tabId"] == 2
    eng.execute(eng.plan("pon la canción al 30"))
    assert eng.browser.calls[-1][1] == {"tabId": 3, "action": "volume_set", "value": 30}


def test_sin_navegador_o_sin_youtube(eng):
    eng.browser.tabs_list = [TABS[0]]
    assert "No tienes YouTube ni YouTube Music" in eng.execute(eng.plan("dale like")).message
    eng.browser.tabs_list = None
    r = eng.execute(eng.plan("sube el volumen de la canción"))
    assert not r.ok and "🌐 Navegador" in r.message


def test_poner_en_su_pestana(eng):
    eng.browser.replies["search_play"] = {"done": True, "title": "Bohemian Rhapsody",
                                          "paused": False}
    r = eng.execute(eng.plan("pon la canción bohemian rhapsody"))
    assert eng.browser.calls[-1] == ("search_play", {"tabId": 3, "site": "youtube_music",
                                                     "query": "bohemian rhapsody",
                                                     "play": True})
    assert r.message == "Poniendo «Bohemian Rhapsody» en YouTube Music."
    eng.browser.replies["search_play"] = {"done": True, "title": "x", "paused": True}
    assert "dale al play" in eng.execute(eng.plan("pon lofi en youtube")).message
    assert eng.browser.calls[-1][1]["tabId"] == 2
    eng.execute(eng.plan("busca lofi en youtube music"))
    assert eng.browser.calls[-1][1]["play"] is False


def test_poner_sin_extension_abre_la_busqueda(eng):
    eng.browser.tabs_list = None
    eng.execute(eng.plan("pon la canción bohemian rhapsody"))
    assert eng.runner.spawned[-1][-1] == "https://music.youtube.com/search?q=bohemian+rhapsody"


def test_poner_falla(eng):
    eng.browser.replies["search_play"] = {"error": "no he encontrado resultados"}
    r = eng.execute(eng.plan("reproduce asdfgh"))
    assert not r.ok and "no he encontrado resultados" in r.message


def test_sitio_abierto_va_a_su_pestana(eng):
    r = eng.execute(eng.plan("pon youtube music"))
    assert eng.browser.calls[-1] == ("focus", {"tabId": 3}) and "ya estaba abierto" in r.message
    eng.execute(eng.plan("abre github punto com"))
    assert eng.browser.calls[-1] == ("open", {"url": "https://github.com"})
    eng.execute(eng.plan("busca bendy bones"))             # Google: no hay pestaña, nueva
    assert eng.browser.calls[-1][0] == "open"
    assert not eng.runner.spawned                           # todo por la extensión


def test_pestanas(eng):
    r = eng.execute(eng.plan("qué pestañas tengo"))
    assert r.message.startswith("Tienes 4 pestañas: Bandeja de entrada - Gmail;")
    r = eng.execute(eng.plan("ve a la pestaña de gmail"))
    assert eng.browser.calls[-1] == ("focus", {"tabId": 1}) and "Gmail" in r.message
    eng.execute(eng.plan("ve a la pestaña del correo"))     # por el sitio de la lista
    assert eng.browser.calls[-1] == ("focus", {"tabId": 1})
    eng.execute(eng.plan("cierra esta pestaña"))
    assert eng.browser.calls[-1] == ("close", {"tabId": 1})
    eng.browser.tabs_list = TABS + [dict(TABS[1], id=5, title="Otro - YouTube")]
    n = len(eng.browser.calls)
    r = eng.execute(eng.plan("cierra la pestaña de youtube"))     # hay dos: pregunta
    assert r.message.startswith("Hay 2:") and len(eng.browser.calls) == n
    eng.execute(eng.plan("cierra las pestañas de youtube"))
    assert [c for c in eng.browser.calls if c[0] == "close"][-2:] == [
        ("close", {"tabId": 2}), ("close", {"tabId": 5})]
    assert "No encuentro" in eng.execute(eng.plan("ve a la pestaña de twitter")).message


def test_que_suena(eng):
    eng.browser.replies["now_playing"] = {"title": "Bohemian Rhapsody", "artist": "Queen"}
    assert eng.execute(eng.plan("qué suena")).message == "Suena: «Bohemian Rhapsody» de Queen."
    assert eng.browser.calls[-1] == ("now_playing", {"tabId": 3})
    eng.browser.tabs_list = None                            # sin extensión: playerctl
    eng.runner.replies[("playerctl", "metadata", "--format", "{{artist}}\t{{title}}")] = (
        0, "Queen\tBohemian Rhapsody\n")
    assert eng.execute(eng.plan("qué canción es esta")).message == \
        "Suena: «Bohemian Rhapsody» de Queen."


@pytest.mark.parametrize("out,check", [
    ({"action": "play", "target": "youtube", "query": "lofi"},
     lambda a: a.kind == "search" and a.play and a.target == "youtube"),
    ({"action": "play", "target": "spotify", "query": "lofi"},
     lambda a: a.target == "youtube_music"),
    ({"action": "player", "target": "like", "query": ""},
     lambda a: a.kind == "player" and a.target == "like"),
    ({"action": "player", "target": "35", "query": "youtube"},
     lambda a: a.target == "volume_set" and a.value == 35 and a.query == "youtube"),
    ({"action": "player", "target": "rm -rf", "query": ""}, lambda a: a.kind == "reply"),
    ({"action": "tab", "target": "focus", "query": "gmail"},
     lambda a: a.kind == "tab" and a.query == "gmail"),
    ({"action": "tab", "target": "focus", "query": ""}, lambda a: a.kind == "reply"),
])
def test_modelo_navegador(eng, out, check):
    assert check(eng.action_from_model(json.dumps(dict(out, reply=""))))


def test_asistente_no_coge_me_gusta_a_secas(win, monkeypatch):
    win.commands.engine.browser = FakeBrowser(TABS)
    tab = win.assistant
    sent = []
    monkeypatch.setattr(tab, "_start_turn", lambda text, voice=False, shown=None: sent.append(text))
    tab.input.setText("me gusta")
    tab.send()
    assert sent == ["me gusta"]
    tab.input.setText("me gusta esta canción")
    tab.send()
    assert sent == ["me gusta"] and win.commands.engine.browser.calls[-1][0] == "player"


def test_ventana_pone_al_dia_la_extension(win, no_real_browser):
    (no_real_browser / "config" / "chromium").mkdir(parents=True)
    nb.install("/otro/python")
    win.commands._update_extension()
    assert not nb.needs_update()


def test_ventana_dialogo_navegador(win, no_real_browser):
    from nm_commands_tab import BrowserDialog
    (no_real_browser / "config" / "chromium").mkdir(parents=True)
    d = BrowserDialog(nb.BrowserLink(no_real_browser / "run"))
    assert "Sin conectar" in d.status.text()
    d._install()
    assert "Registrado, pero" in d.status.text() and "Chromium" in d.where.text()
    d.deleteLater()


# ----------------------------------------------------------------- play / pausa por pestaña
@pytest.mark.parametrize("text,what,site", [
    ("Sigue reproduciendo la música que está puesta en YouTube Music.", "play", "youtube_music"),
    ("Ahora sigue con la música que está puesta en YouTube Music.", "play", "youtube_music"),
    ("Quiero que me ponga la música de YouTube Music.", "play", "youtube_music"),
    ("ponme la música de youtube music", "play", "youtube_music"),
    ("dale al play en youtube music", "play", "youtube_music"),
    ("pausa youtube", "pause", "youtube"),
    ("pausa el vídeo de la pestaña de youtube", "pause", "youtube"),
    ("siguiente canción en youtube music", "next", "youtube_music"),
    ("pausa la música", "pause", ""),
    ("sigue", "play", ""),
])
def test_reglas_play_por_sitio(eng, text, what, site):
    a = eng.plan(text)
    assert (a.kind, a.target, a.query) == ("media", what, site)


SUENA_YT = [dict(t, audible=t["id"] == 2) for t in TABS]       # suena el vídeo de YouTube


def test_play_en_youtube_music_pausa_el_video(eng):
    eng.browser.tabs_list = SUENA_YT
    eng.browser.replies["player"] = lambda a: {"playing": a["action"] != "pause",
                                               "title": "Bohemian Rhapsody"}
    r = eng.execute(eng.plan("sigue con la música que está puesta en youtube music"))
    assert r.message == "Reanudando «Bohemian Rhapsody» en YouTube Music."
    assert eng.browser.calls == [("player", {"tabId": 3, "action": "play"}),
                                 ("player", {"tabId": 2, "action": "pause"})]
    assert not eng.runner.ran                                   # nada de playerctl


def test_pausa_lo_que_suena(eng):
    eng.browser.tabs_list = [dict(t, audible=t["id"] in (2, 3)) for t in TABS]
    eng.browser.replies["player"] = {"playing": False, "title": "x"}
    assert eng.execute(eng.plan("pausa")).message.startswith("En pausa")
    assert [c[1]["tabId"] for c in eng.browser.calls] == [2, 3]


def test_play_que_no_empieza(eng):
    eng.browser.replies["player"] = {"playing": False, "title": "x"}
    r = eng.execute(eng.plan("dale al play en youtube music"))
    assert not r.ok and "Dale tú al play" in r.message


def test_sin_youtube_abierto(eng):
    eng.browser.tabs_list = [TABS[0]]
    eng.execute(eng.plan("pausa"))                              # otro reproductor: playerctl
    assert eng.runner.ran[-1] == ["playerctl", "pause"]
    r = eng.execute(eng.plan("ponme la música de youtube music"))   # no está: se abre
    assert eng.browser.calls[-1] == ("open", {"url": "https://music.youtube.com"})
    assert r.ok
    eng.browser.tabs_list = None                                # sin extensión: playerctl
    eng.execute(eng.plan("sigue"))
    assert eng.runner.ran[-1] == ["playerctl", "play"]
    assert "🌐 Navegador" in eng.execute(eng.plan("pausa youtube")).message


def test_modelo_media_con_sitio(eng):
    a = eng.action_from_model(json.dumps({"action": "media", "target": "play",
                                          "query": "youtube_music", "reply": ""}))
    assert (a.kind, a.target, a.query) == ("media", "play", "youtube_music")
    a = eng.action_from_model(json.dumps({"action": "media", "target": "play",
                                          "query": "spotify", "reply": ""}))
    assert a.query == ""
    assert "query = youtube_music" in eng.model_prompt()


# ----------------------------------------------------------------- lo que salió mal (2)
def test_dictado_deformado(eng):
    a = eng.plan("Renadúa la música.")
    assert (a.kind, a.target) == ("media", "play")
    assert eng.plan("paussa la música").target == "pause"
    assert eng.plan("siguente canción").target == "next"
    assert eng.plan("abre la calculadora").kind == "open_app"        # no corrige lo demás
    assert eng.plan("sube el volumen").kind == "volume"


def test_modelo_que_contesta_en_vez_de_actuar(eng):
    for reply, what in [("Pausando la música.", "pause"), ("Reproduciendo la música.", "play"),
                        ("Reanudando la música en YouTube Music.", "play")]:
        a = eng.action_from_model(json.dumps({"action": "none", "target": "", "query": "",
                                              "reply": reply}))
        assert (a.kind, a.target) == ("media", what)
    a = eng.action_from_model(json.dumps({"action": "none", "target": "", "query": "",
                                          "reply": "Reanudando en YouTube Music."}))
    assert a.query == "youtube_music"
    a = eng.action_from_model(json.dumps({"action": "none", "target": "", "query": "",
                                          "reply": "Eso pídeselo al asistente de archivos."}))
    assert a.kind == "reply"
    assert "Nunca contestes con none" in eng.model_prompt()


def test_la_musica_la_tengo_en_youtube_music(eng):
    eng.memory.add("reanuda la música", nc.Action("media", target="play"), "Reanudando.", True)
    a = eng.plan_followup("La música la tengo en YouTube Music.")
    assert (a.kind, a.target, a.query) == ("media", "play", "youtube_music")
    eng.memory.clear()                                   # tras una respuesta del modelo
    eng.memory.add("renadua", nc.Action("reply", label="Reproduciendo la música."), "x", False)
    a = eng.plan_followup("no, en youtube music")
    assert (a.kind, a.target, a.query) == ("media", "play", "youtube_music")
    eng.memory.clear()
    assert eng.plan_followup("la música la tengo en youtube music") is None   # nada antes


def test_extension_vieja(eng):
    eng.browser.replies["player"] = {"error": "acción desconocida: play"}
    r = eng.execute(eng.plan("dale a play"))
    assert not r.ok and "recárgala" in r.message and "⟳" in r.message


def test_extension_se_recarga_sola(tmp_path):
    asked = []

    def answer(m):
        asked.append(m["cmd"])
        return {"done": True}

    e = FakeExtension(tmp_path / "run", answer=answer).start()      # dice versión 1.0
    link = nb.BrowserLink(tmp_path / "run")
    assert nb.ext_version() == "1.2"
    assert nb.refresh_extension(link) == "reloading" and asked == ["reload"]
    e.host.info["version"] = "1.2"
    assert nb.refresh_extension(link) == "" and asked == ["reload"]
    e.close()


# ----------------------------------------------------------------- lo que salió mal (3)
SAGA = {"id": 7, "title": "Te cuento la saga de Valdoria 3, 1.5B / 2 días en 49 minutos - YouTube",
          "url": "https://www.youtube.com/watch?v=k3", "active": False, "focused": False,
          "audible": False}


@pytest.mark.parametrize("text,what", [
    ("Pon la siguiente.", "next"), ("ponme la siguiente canción", "next"),
    ("pon la anterior", "previous"), ("pasa a la siguiente", "next"),
])
def test_pon_la_siguiente(eng, text, what):
    assert (eng.plan(text).kind, eng.plan(text).target) == ("media", what)


@pytest.mark.parametrize("text,target", [
    ("Dime qué pestaña tengo abierta en Brave ahora mismo.", "current"),
    ("¿en qué pestaña estoy?", "current"),
    ("dime qué pestañas tengo abiertas en brave", "list"),
])
def test_que_pestana_tengo(eng, text, target):
    assert (eng.plan(text).kind, eng.plan(text).target) == ("tab", target)


def test_pestana_actual(eng):
    r = eng.execute(eng.plan("qué pestaña tengo abierta"))
    assert r.message == "Tienes delante «Bandeja de entrada - Gmail» (tienes 4 abiertas)."


def test_titulo_dictado_deformado():
    tabs = TABS + [SAGA]
    f = lambda s: [t["id"] for t in nb.find_tabs(tabs, s, nc.normalize)]   # noqa: E731
    assert f("Te Cuento la Zaga de Baldoria 3, 158 barra 2 días en 49 minutos") == [7]
    assert f("la saga de valdoria") == [7]
    assert f("receta de croquetas caseras") == []


def test_poner_a_reproducir_una_pestana(eng):
    eng.browser.tabs_list = TABS + [SAGA]
    eng.browser.replies["player"] = {"playing": True, "title": "x"}
    a = eng.plan("Quiero que vayas a las pestañas de Brave y me pongas la pestaña a reproducir "
                 "de Te Cuento la Zaga de Baldoria 3, 158 barra 2 días en 49 minutos.")
    assert (a.kind, a.target) == ("tab", "play")
    r = eng.execute(a)
    assert r.message.startswith("Reproduciendo «Te cuento la saga de Valdoria")
    assert eng.browser.calls[:3] == [("focus", {"tabId": 7}),
                                     ("player", {"tabId": 7, "action": "play"}),
                                     ("player", {"tabId": 3, "action": "pause"})]   # YT Music
    r = eng.execute(eng.plan("reproduce la pestaña de gmail"))
    assert "no puedo darle al play" in r.message


def test_modelo_pestanas(eng):
    a = eng.action_from_model(json.dumps({"action": "tab", "target": "current", "query": "",
                                          "reply": ""}))
    assert (a.kind, a.target) == ("tab", "current")
    a = eng.action_from_model(json.dumps({"action": "tab", "target": "play",
                                          "query": "saga de valdoria", "reply": ""}))
    assert (a.target, a.query) == ("play", "saga de valdoria")


@pytest.mark.parametrize("text,site,value", [
    # frases reales que acababan en el modelo y no hacían nada
    ("Baja el volumen de la pista de música a 50%.", "", 50),
    ("Baja la música de YouTube Music al 50%.", "youtube_music", 50),
    ("sube la música al setenta por ciento", "", 70),
    ("ajusta el volumen de youtube al 20", "youtube", 20),
    ("deja la canción en 40", "", 40),
    ("baja el volumen del reproductor hasta el 10", "", 10),
])
def test_volumen_del_reproductor_a_un_valor(eng, text, site, value):
    a = eng.plan(text)
    assert (a.kind, a.target, a.query, a.value) == ("player", "volume_set", site, value)
    eng.browser.replies["player"] = lambda args: {"volume": args["value"], "title": "x"}
    r = eng.execute(a)
    assert r.ok and r.message.endswith(f"al {value} %.")
    assert eng.browser.calls[-1][1]["tabId"] == (2 if site == "youtube" else 3)


def test_volumen_del_pc_con_verbo(eng):
    for text in ("baja el volumen al 30", "sube el volumen a cuarenta", "pon el volumen al 30"):
        a = eng.plan(text)
        assert a.kind == "volume" and a.target in ("30", "40"), text


def test_la_musica_sin_youtube_es_el_volumen_del_pc(eng):
    """«baja la música» va al reproductor si hay YouTube o YouTube Music; si no (o sin la
    extensión), al volumen del PC. «la canción» o «YouTube Music» no caen al PC."""
    a = eng.plan("baja la música")
    assert (a.kind, a.target, a.pc_fallback) == ("player", "volume_down", True)
    eng.browser.replies["player"] = lambda args: {"volume": 30, "title": "x"}
    assert eng.execute(a).message == "Volumen de YouTube Music al 30 %."
    eng.browser.tabs_list = [TABS[0]]                          # sin YouTube abierto
    r = eng.execute(eng.plan("baja la música al 25 %"))
    assert r.ok and ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "25%"] in eng.runner.ran
    eng.browser.tabs_list = None                               # sin la extensión
    assert eng.execute(eng.plan("sube la música")).ok
    assert ["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "10%+"] in eng.runner.ran
    assert not eng.execute(eng.plan("sube la canción")).ok
    assert not eng.execute(eng.plan("baja youtube music al 20")).ok
    assert not eng.plan("baja la música de youtube music").pc_fallback


@pytest.mark.parametrize("reply,kind,target,site,value", [
    ("Bajando el volumen de la música a 50%.", "player", "volume_set", "", 50),
    ("Bajando el volumen de YouTube Music al 50%.", "player", "volume_set", "youtube_music", 50),
    ("Subo el volumen de la canción.", "player", "volume_up", "", 0),
    ("Bajando el volumen.", "volume", "down", "", 0),
    ("Poniendo el volumen al 20 %.", "volume", "20", "", 0),
])
def test_el_modelo_contesta_que_cambia_el_volumen(eng, reply, kind, target, site, value):
    a = eng.action_from_model(json.dumps({"action": "none", "reply": reply}))
    assert (a.kind, a.target, a.query, a.value, a.source) == (kind, target, site, value, "model")


def test_otras_respuestas_del_modelo_no_se_convierten(eng):
    for reply in ("No he entendido lo que quieres hacer.", "Poniendo Bohemian Rhapsody.",
                  "Bajando a la calle no puedo ayudarte.", "Subo"):
        a = eng.action_from_model(json.dumps({"action": "none", "reply": reply}))
        assert a.kind in ("reply", "media"), reply
