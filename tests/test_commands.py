"""Órdenes rápidas: reglas, apps .desktop, navegador por defecto, modelo de respaldo."""
import json

import pytest

import nm_commands as nc

DESKTOPS = {
    "org.gnome.Calculator.desktop": """[Desktop Entry]
Name=Calculator
Name[es]=Calculadora
GenericName=Calculator
Keywords=calculation;arithmetic;
Exec=gnome-calculator
Type=Application
""",
    "xed.desktop": """[Desktop Entry]
Name=Text Editor
Name[es]=Editor de textos
GenericName[es]=Editor de textos
Exec=xed %U
Type=Application
""",
    "brave-origin.desktop": """[Desktop Entry]
Name=Navegador Web
GenericName[es]=Navegador web
Exec=/usr/bin/brave-origin %U
StartupWMClass=brave-origin
Type=Application

[Desktop Action new-window]
Name=New Window
Exec=/usr/bin/brave-origin --new-window
""",
    "firefox.desktop": """[Desktop Entry]
Name=Firefox Web Browser
Name[es]=Navegador web Firefox
Exec=firefox %u
Type=Application
""",
    "nemo.desktop": """[Desktop Entry]
Name=Files
Name[es]=Archivos
Exec=nemo %U
Type=Application
""",
    "org.gnome.Terminal.desktop": """[Desktop Entry]
Name=Terminal
Exec=gnome-terminal
Type=Application
""",
    "blender.desktop": """[Desktop Entry]
Name=Blender
Exec=blender %f
Type=Application
""",
    "oculta.desktop": """[Desktop Entry]
Name=Calculadora secreta
Exec=secreta
NoDisplay=true
Type=Application
""",
    "com.spotify.Client.desktop": """[Desktop Entry]
Name=Spotify
Exec=/usr/bin/flatpak run --branch=stable --command=spotify com.spotify.Client @@u %U @@
Type=Application
""",
}


class FakeRunner(nc.Runner):
    def __init__(self, browser="brave-origin.desktop", windows="", have=("wmctrl", "playerctl",
                                                                          "wpctl", "gio")):
        self.spawned, self.ran, self.have = [], [], set(have)
        self.browser, self.windows_out = browser, windows
        self.replies = {}

    def which(self, name):
        return name in self.have

    def run(self, cmd, timeout=4):
        self.ran.append(cmd)
        key = tuple(cmd)
        if key in self.replies:
            return self.replies[key]
        if cmd[:3] == ["xdg-settings", "get", "default-web-browser"]:
            return (0, self.browser + "\n") if self.browser else (1, "")
        if cmd[:3] == ["xdg-mime", "query", "default"]:
            return {"text/plain": (0, "xed.desktop\n"),
                    "inode/directory": (0, "nemo.desktop\n")}.get(cmd[3], (1, ""))
        if cmd[0] == "wmctrl" and cmd[1] == "-lx":
            return 0, self.windows_out
        if cmd[0] == "gsettings":
            return 0, "'gnome-terminal'\n"
        return 0, ""

    def spawn(self, cmd):
        self.spawned.append(cmd)

    def later(self, seconds, fn):
        fn()


@pytest.fixture
def engine(tmp_path, monkeypatch):
    home = tmp_path / "home"                  # carpetas de usuario: nunca las de verdad
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    user, system = tmp_path / "user", tmp_path / "sys"
    user.mkdir()
    system.mkdir()
    for name, text in DESKTOPS.items():
        (system / name).write_text(text, encoding="utf-8")
    # el usuario oculta una del sistema
    (user / "firefox.desktop").write_text("[Desktop Entry]\nName=Firefox\nExec=firefox\n"
                                          "Hidden=true\nType=Application\n")
    idx = nc.AppIndex([user, system])
    return nc.CommandEngine({}, index=idx, runner=FakeRunner())


def plan(engine, text):
    a = engine.plan(text)
    return (a.kind, a.label, a.url or a.target) if a else None


# ----------------------------------------------------------------- índice
def test_indice_respeta_ocultas_y_prioridad(engine):
    names = engine.index.names()
    assert "Calculadora" in names and "Calculadora secreta" not in names
    assert "Firefox Web Browser" not in names            # el usuario la ocultó con Hidden


def test_exec_campos_y_flatpak(engine):
    br = engine.index.get("brave-origin")
    assert nc.exec_command(br, ["https://x.es"]) == ["/usr/bin/brave-origin", "https://x.es"]
    sp = engine.index.get("com.spotify.Client")
    cmd = nc.exec_command(sp, [])
    assert "@@u" not in cmd and "%U" not in cmd and cmd[0] == "/usr/bin/flatpak"
    assert sp.exec_name() == "spotify"


# ----------------------------------------------------------------- reglas
@pytest.mark.parametrize("text,label", [
    ("Abre la calculadora", "Calculadora"),
    ("ábreme la calculadora, por favor", "Calculadora"),
    ("Oye, lanza la calculadora", "Calculadora"),
    ("abre el editor de texto", "Editor de textos"),
    ("abre el bloc de notas", "Editor de textos"),
    ("abre el explorador de archivos", "Archivos"),
    ("abre calculator", "Calculadora"),
    ("abre una terminal", "Terminal"),
    ("abre el navegador", "Navegador Web"),
    ("abre spotify", "Spotify"),
    ("abre la calculadra", "Calculadora"),                # error de dictado
])
def test_abrir_apps(engine, text, label):
    assert plan(engine, text)[:2] == ("open_app", label)


def test_otra_terminal_es_nueva(engine):
    assert engine.plan("abre otra terminal").new is True
    assert engine.plan("abre la terminal").new is False


@pytest.mark.parametrize("text,url", [
    ("pon youtube music", "https://music.youtube.com"),
    ("Ponme YouTube Music.", "https://music.youtube.com"),
    ("abre youtube music en el navegador", "https://music.youtube.com"),
    ("pon música", "https://music.youtube.com"),
    ("abre el correo", "https://mail.google.com"),
    ("abre github punto com", "https://github.com"),
    ("entra en blender.org", "https://blender.org"),
])
def test_abrir_webs(engine, text, url):
    assert plan(engine, text)[0] == "open_url" and plan(engine, text)[2] == url


@pytest.mark.parametrize("text,url", [
    ("busca lofi en youtube music", "https://music.youtube.com/search?q=lofi"),
    ("ponme música de Rosalía", "https://music.youtube.com/search?q=rosalia"),
    ("ponme a Queen", "https://music.youtube.com/search?q=queen"),
    ("reproduce bohemian rhapsody", "https://music.youtube.com/search?q=bohemian+rhapsody"),
    ("pon tutoriales de rigging en youtube",
     "https://www.youtube.com/results?search_query=tutoriales+de+rigging"),
    ("busca bendy bones", "https://www.google.com/search?q=bendy+bones"),
])
def test_busquedas(engine, text, url):
    a = engine.plan(text)
    assert a.kind == "search" and a.url == url


@pytest.mark.parametrize("text,what", [
    ("pausa", "pause"), ("pausa la música", "pause"), ("para la música", "pause"),
    ("continúa", "play"), ("reanuda la música", "play"), ("siguiente canción", "next"),
    ("la siguiente", "next"), ("pasa de canción", "next"), ("canción anterior", "previous"),
])
def test_musica(engine, text, what):
    assert plan(engine, text) == ("media", "", what)


@pytest.mark.parametrize("text,what", [
    ("sube el volumen", "up"), ("baja el volumen un poco", "down"), ("silencia", "mute"),
    ("activa el sonido", "unmute"), ("volumen al 30", "30"), ("pon el volumen al 150", "100"),
])
def test_volumen(engine, text, what):
    assert plan(engine, text) == ("volume", "", what)


@pytest.mark.parametrize("text", [
    "ordena las imágenes de Descargas por año",
    "¿cuántos .py hay en Descargas?",
    "abre rig.py y añade un docstring",
    "busca los archivos duplicados en Descargas",
    "pon rotación XYZ a los huesos de los dedos",
    "hola",
])
def test_no_son_ordenes(engine, text):
    assert engine.plan(text) is None


def test_blender_lo_abre_su_pestana(engine):
    assert engine.plan("abre blender").kind == "blender"


def test_desactivado(engine):
    engine.cfg["commands"]["enabled"] = False
    assert engine.plan("abre la calculadora") is None


def test_sitio_propio_en_config(engine):
    engine.cfg["commands"]["sites"]["sketchfab"] = {
        "name": "Sketchfab", "url": "https://sketchfab.com", "aliases": ["sketchfab"]}
    engine.cfg["commands"]["sites"]["malo"] = {"name": "Malo", "url": "file:///etc/passwd"}
    assert plan(engine, "abre sketchfab")[2] == "https://sketchfab.com"
    assert "malo" not in engine.sites()


# ----------------------------------------------------------------- ejecutar
WINS = ("0x01 0 brave-origin.Brave-origin  pc  YouTube - Brave\n"
        "0x02 0 gnome-calculator.Gnome-calculator  pc  Calculadora\n")


def test_url_con_navegador_abierto_es_pestana_nueva(engine):
    engine.runner.windows_out = WINS
    r = engine.execute(engine.plan("pon youtube music"))
    assert r.ok and "pestaña nueva" in r.message
    assert engine.runner.spawned[-1] == ["/usr/bin/brave-origin", "https://music.youtube.com"]
    assert ["wmctrl", "-x", "-a", "brave-origin"] in engine.runner.ran


def test_url_con_navegador_cerrado_lo_abre(engine):
    r = engine.execute(engine.plan("pon youtube music"))
    assert r.ok and "Abriendo Navegador Web" in r.message
    assert engine.runner.spawned[-1][0] == "/usr/bin/brave-origin"
    assert not any(c[:2] == ["wmctrl", "-x"] for c in engine.runner.ran)


def test_url_nunca_new_window(engine):
    br = engine.index.get("brave-origin")
    br.exec = "/usr/bin/brave-origin --new-window %U"
    engine.execute(engine.plan("pon youtube"))
    assert "--new-window" not in engine.runner.spawned[-1]


def test_sin_navegador_por_defecto_usa_xdg_open(engine):
    engine.runner.browser = ""
    engine.execute(engine.plan("abre youtube"))
    assert engine.runner.spawned[-1] == ["xdg-open", "https://www.youtube.com"]


def test_app_abierta_se_trae_al_frente(engine):
    engine.runner.windows_out = WINS
    r = engine.execute(engine.plan("abre la calculadora"))
    assert "ya estaba abierto" in r.message and ["wmctrl", "-i", "-a", "0x02"] in engine.runner.ran
    assert not engine.runner.spawned


def test_app_cerrada_se_lanza(engine):
    r = engine.execute(engine.plan("abre el editor de texto"))
    assert r.ok and engine.runner.spawned == [["xed"]]


def test_cerrar(engine):
    engine.runner.windows_out = WINS
    r = engine.execute(engine.plan("cierra la calculadora"))
    assert r.ok and ["wmctrl", "-i", "-c", "0x02"] in engine.runner.ran
    engine.runner.have.discard("wmctrl")
    assert "wmctrl" in engine.execute(engine.plan("cierra la calculadora")).message


def test_media_y_volumen(engine):
    assert engine.execute(engine.plan("siguiente canción")).ok
    assert ["playerctl", "next"] in engine.runner.ran
    engine.runner.replies[("playerctl", "pause")] = (1, "No players found")
    assert engine.execute(engine.plan("pausa")).message == "No hay nada reproduciéndose."
    engine.execute(engine.plan("volumen al 40"))
    assert ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "40%"] in engine.runner.ran
    engine.runner.have = {"pactl"}
    engine.execute(engine.plan("sube el volumen"))
    assert ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "+10%"] in engine.runner.ran
    engine.runner.have = set()
    assert "playerctl" in engine.execute(engine.plan("pausa")).message


# ----------------------------------------------------------------- modelo
@pytest.mark.parametrize("out,kind,detail", [
    ('{"action":"open_app","target":"Calculator","query":"","reply":"Abro"}',
     "open_app", "Calculadora"),
    ('{"action":"open_app","target":"rm -rf /","query":"","reply":""}', "reply", ""),
    ('{"action":"search","target":"youtube_music","query":"música para concentrarse",'
     '"reply":""}', "search", "https://music.youtube.com/search?q=m%C3%BAsica+para+concentrarse"),
    ('{"action":"open_site","target":"https://evil.example","query":"","reply":""}',
     "reply", ""),
    ('{"action":"media","target":"toggle","query":"","reply":""}', "media", "toggle"),
    ('{"action":"volume","target":"rm","query":"","reply":""}', "reply", ""),
    ('{"action":"none","target":"","query":"","reply":"Eso pídeselo al asistente de archivos."}',
     "reply", "Eso pídeselo al asistente de archivos."),
    ("basura sin json", "reply", ""),
])
def test_modelo_validado(engine, out, kind, detail):
    a = engine.action_from_model(out)
    assert a.kind == kind
    if kind == "open_app":
        assert a.label == detail
    elif kind == "search":
        assert a.url == detail
    elif kind == "media":
        assert a.target == detail
    elif detail:
        assert a.label == detail


def test_modelo_contra_servidor(engine, monkeypatch):
    sent = {}

    def fake_post(url, body, timeout):
        sent.update(body)
        return json.dumps({"action": "open_site", "target": "youtube_music", "query": "",
                           "reply": "Pongo YouTube Music"})
    monkeypatch.setattr(engine, "_post", fake_post)
    a = engine.plan_with_model("algo para escuchar mientras trabajo", "http://x/v1/chat/completions")
    assert a.kind == "open_url" and a.url == "https://music.youtube.com" and a.source == "model"
    assert sent["response_format"]["json_schema"]["schema"]["properties"]["action"]["enum"]
    assert sent["chat_template_kwargs"] == {"enable_thinking": False}
    assert "Calculadora" in sent["messages"][0]["content"]


def test_clean_env_quita_venv(monkeypatch):
    monkeypatch.setenv("VIRTUAL_ENV", "/v")
    monkeypatch.setenv("PATH", "/v/bin:/usr/bin")
    env = nc.clean_env()
    assert "VIRTUAL_ENV" not in env and env["PATH"] == "/usr/bin"


@pytest.mark.parametrize("text", [
    "abre el archivo personaje.blend", "abre ~/Descargas", "abre rig.py",
    "abre archivos personaje blend viejo"])
def test_archivos_no_son_ordenes(engine, text):
    assert engine.plan(text) is None


def test_busquedas_implicitas(engine):
    assert engine.plan("busca bendy bones").explicit is False
    assert engine.plan("reproduce la animación").explicit is False
    assert engine.plan("busca lofi en youtube").explicit is True
    assert engine.plan("ponme música de Queen").explicit is True


# ----------------------------------------------------------------- ventana
@pytest.fixture
def win(qapp, tmp_path, monkeypatch, engine):
    import nm_common
    cfg_path = tmp_path / "cfgw" / "config.json"
    cfg_path.parent.mkdir()
    cfg_path.write_text(json.dumps({"models_dir": str(tmp_path)}))
    monkeypatch.setattr(nm_common, "CONFIG_PATH", cfg_path)
    import local_ai_manager
    monkeypatch.setattr(local_ai_manager.MainWindow, "_poll_vram", lambda self: None)
    w = local_ai_manager.MainWindow()
    engine.cfg = w.cfg
    w.commands.engine = engine
    yield w
    w.vram_timer.stop()
    w.assistant.shutdown()
    w.blender_assistant.shutdown()
    w.deleteLater()


def test_asistente_ejecuta_ordenes_y_pasa_lo_demas(win, monkeypatch):
    tab = win.assistant
    sent = []
    monkeypatch.setattr(tab, "_start_turn", lambda text, voice=False, shown=None: sent.append(text))
    tab.input.setText("abre la calculadora")
    tab.send()
    assert win.commands.engine.runner.spawned == [["gnome-calculator"]] and not sent
    assert "⚡" in tab.chat.toPlainText()
    tab.input.setText("ordena las imágenes de Descargas por año")
    tab.send()
    assert sent == ["ordena las imágenes de Descargas por año"]
    tab.input.setText("busca fotos de perros")           # «busca» a secas: para el asistente
    tab.send()
    assert sent[-1] == "busca fotos de perros"
    win.commands.enabled_chk.setChecked(False)
    tab.input.setText("abre la calculadora")
    tab.send()
    assert sent[-1] == "abre la calculadora"


def test_voz_desde_ordenes_y_blender(win, monkeypatch):
    opened = []
    monkeypatch.setattr(win.blender_assistant, "open_blender", lambda *a: opened.append(1))
    tab = win.assistant
    tab._talk_target = "commands"
    tab._on_transcribed("pon youtube music")
    assert win.commands.engine.runner.spawned[-1][-1] == "https://music.youtube.com"
    win.commands.run("abre blender")
    assert opened == [1]


def test_orden_desconocida_sin_servidor(win):
    win.commands.run("hazme un café")
    assert "No es una orden que conozca" in win.commands.log.toPlainText()


def test_orden_por_modelo(win, monkeypatch):
    monkeypatch.setattr(win, "server_ready", lambda: True)
    monkeypatch.setattr(win.commands.engine, "_post", lambda url, body, timeout: json.dumps(
        {"action": "media", "target": "toggle", "query": "", "reply": ""}))
    win.commands.run("que deje de sonar esto")
    win.commands.worker.wait(5000)
    from PySide6.QtCore import QCoreApplication
    QCoreApplication.processEvents()
    assert ["playerctl", "play-pause"] in win.commands.engine.runner.ran
    assert "(modelo)" in win.commands.log.toPlainText()


def test_atajo_talk_desde_servidor_va_a_ordenes(win, monkeypatch):
    calls = []
    monkeypatch.setattr(win.assistant, "toggle_talk", lambda target=None: calls.append(target))
    monkeypatch.setattr(win.blender_assistant, "toggle_talk",
                        lambda target=None: calls.append(("blender", target)))
    win.tabs.setCurrentIndex(0)
    win.toggle_talk()
    win.tabs.setCurrentWidget(win.blender_assistant)
    win.toggle_talk()
    win.tabs.setCurrentWidget(win.assistant)
    win.toggle_talk()
    assert calls == ["commands", ("blender", None), None]


def test_argumento_do():
    import local_ai_manager as nm
    assert nm.command_arg(["x", "--do", "abre", "la", "calculadora"]) == "abre la calculadora"
    assert nm.command_arg(["x", "--do=pausa"]) == "pausa"
    assert nm.command_arg(["x", "--talk"]) is None


# ----------------------------------------------------------------- memoria
class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def remember(engine, text):
    """Como la pestaña: plan (con lo de antes), ejecuta y lo guarda en la memoria."""
    a = engine.plan_followup(text) or engine.plan(text)
    r = engine.execute(a)
    engine.memory.add(text, a, r.message, r.ok)
    return a, r


@pytest.mark.parametrize("text,url", [
    ("Ahora ponme YouTube Music.", "https://music.youtube.com"),
    ("y ahora pon youtube music", "https://music.youtube.com"),
    ("a ver, abre github punto com", "https://github.com"),
])
def test_relleno_de_conversacion(engine, text, url):
    assert plan(engine, text)[2] == url


@pytest.mark.parametrize("text", [
    "repite la canción", "pon otra vez esta canción", "esta canción otra vez",
    "otra vez la canción", "desde el principio", "vuelve a empezar la canción"])
def test_repetir_cancion(engine, text):
    a = engine.plan(text)
    assert (a.kind, a.target) == ("media", "restart")
    assert engine.execute(a).message == "Desde el principio."
    assert ["playerctl", "position", "0"] in engine.runner.ran


def test_otra_vez_repite_lo_ultimo(engine):
    assert engine.plan_followup("otra vez") is None             # sin nada antes
    remember(engine, "pasa de canción")
    for text in ("Otra vez.", "repítelo", "de nuevo", "y otra más"):
        a, r = remember(engine, text)
        assert (a.kind, a.target, a.source) == ("media", "next", "memory") and r.ok
    assert engine.runner.ran.count(["playerctl", "next"]) == 5


def test_otra_vez_salta_respuestas_y_fallos(engine):
    remember(engine, "sube el volumen")
    engine.memory.add("cuánto es 2 más 2", nc.Action("reply", label="4", source="model"),
                      "4", False)
    engine.runner.replies[("playerctl", "pause")] = (1, "No players found")
    remember(engine, "pausa")                                    # falla: no cuenta
    assert engine.plan_followup("otra vez").target == "up"


def test_ciérrala_cierra_la_ultima_app(engine):
    engine.runner.windows_out = WINS
    assert engine.plan_followup("ciérrala") is None
    engine.runner.windows_out = ""
    remember(engine, "abre la calculadora")
    remember(engine, "pausa")
    a = engine.plan_followup("ciérrala")
    assert (a.kind, a.label, a.source) == ("close_app", "Calculadora", "memory")
    assert engine.plan_followup("cierra eso").label == "Calculadora"
    engine.runner.windows_out = WINS
    remember(engine, "ciérrala")
    assert engine.plan_followup("ciérrala") is None             # ya está cerrada


def test_memoria_limitada_y_caduca(engine):
    clock = Clock()
    engine.memory = nc.CommandMemory(turns=3, minutes=5, clock=clock)
    for text in ("sube el volumen", "baja el volumen", "pausa", "siguiente canción"):
        remember(engine, text)
    assert [t.text for t in engine.memory.items()] == ["baja el volumen", "pausa",
                                                       "siguiente canción"]
    clock.t += 4 * 60
    assert len(engine.memory) == 3
    clock.t += 2 * 60                                            # 6 min desde la última
    assert len(engine.memory) == 0 and engine.plan_followup("otra vez") is None
    engine.memory = nc.CommandMemory(turns=0)                    # memoria desactivada
    remember(engine, "pausa")
    assert len(engine.memory) == 0


def test_memoria_en_config(engine):
    e = nc.CommandEngine({"commands": {"memory_turns": 2, "memory_minutes": 1}},
                         index=engine.index, runner=engine.runner)
    assert (e.memory.turns, e.memory.minutes) == (2, 1)
    assert nc.CommandEngine({}).memory.turns == 6


def test_modelo_recibe_el_historial(engine, monkeypatch):
    sent = {}

    def fake_post(url, body, timeout):
        sent.update(body)
        return json.dumps({"action": "none", "target": "", "query": "",
                           "reply": "49 entre dos son 24,5."})
    monkeypatch.setattr(engine, "_post", fake_post)
    remember(engine, "abre la calculadora")
    engine.memory.add("dime cuánto es 24 más 25",
                      nc.Action("reply", label="24 más 25 son 49.", source="model"),
                      "24 más 25 son 49.", False)
    a = engine.plan_with_model("y divídelo entre dos", "http://x/v1/chat/completions")
    msgs = sent["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user", "assistant",
                                         "user"]
    assert msgs[1]["content"] == "abre la calculadora"
    assert json.loads(msgs[2]["content"]) == {"action": "open_app", "target": "Calculadora",
                                              "query": "", "reply": "Abriendo Calculadora."}
    assert json.loads(msgs[4]["content"])["action"] == "none"
    assert "49" in msgs[4]["content"] and msgs[-1]["content"] == "y divídelo entre dos"
    assert a.kind == "reply" and a.label == "49 entre dos son 24,5."
    engine.plan_with_model("pausa", "http://x", history=[])     # historial explícito
    assert len(sent["messages"]) == 2


def test_modelo_acepta_restart(engine):
    a = engine.action_from_model('{"action":"media","target":"restart","query":"","reply":""}')
    assert (a.kind, a.target) == ("media", "restart")


def test_ventana_recuerda_y_olvida(win, monkeypatch):
    tab = win.commands
    eng = tab.engine
    tab.run("pasa de canción")
    tab.run("otra vez")
    assert eng.runner.ran.count(["playerctl", "next"]) == 2
    assert "(lo de antes)" in tab.log.toPlainText()
    # lo que se ejecuta desde un asistente también cuenta
    win.assistant.input.setText("abre la calculadora")
    win.assistant.send()
    eng.runner.windows_out = WINS
    tab.run("ciérrala")
    assert ["wmctrl", "-i", "-c", "0x02"] in eng.runner.ran
    # respuesta del modelo: 💬 (no error) y entra en el historial que recibe
    monkeypatch.setattr(win, "server_ready", lambda: True)
    bodies = []

    def fake_post(url, body, timeout):
        bodies.append(body)
        return json.dumps({"action": "none", "target": "", "query": "", "reply": "Son 49."})
    monkeypatch.setattr(eng, "_post", fake_post)
    tab.run("cuánto es 24 más 25")
    tab.worker.wait(5000)
    from PySide6.QtCore import QCoreApplication
    QCoreApplication.processEvents()
    assert "💬 Son 49. (modelo)" in tab.log.toPlainText()
    tab.run("y divido entre dos")
    tab.worker.wait(5000)
    QCoreApplication.processEvents()
    assert "Son 49." in json.dumps(bodies[-1]["messages"], ensure_ascii=False)
    n = len(eng.memory)
    assert n >= 5
    tab.forget_btn.click()
    assert len(eng.memory) == 0 and "Olvido" in tab.log.toPlainText()
    tab.run("otra vez")                     # sin memoria: va al modelo, no repite
    tab.worker.wait(5000)
    QCoreApplication.processEvents()
    assert eng.runner.ran.count(["playerctl", "next"]) == 2
