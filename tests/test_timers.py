"""Órdenes: abrir carpetas, temporizadores, alarmas y recordatorios."""
import datetime as dt
import json
import os
import stat
import time

import pytest

import nm_commands as nc
import nm_timers as nt
from test_commands import FakeRunner, engine, win  # noqa: F401  (fixtures)

NOW = dt.datetime(2026, 11, 30, 16, 0)          # lunes, 16:00


def n(text):
    return nt.words_to_numbers(nc.normalize(text))


@pytest.fixture
def eng(engine, monkeypatch):
    engine.timers = nt.TimerStore()
    engine.now = lambda: NOW
    monkeypatch.setattr(time, "time", lambda: NOW.timestamp())
    return engine


# ----------------------------------------------------------------- lectura
@pytest.mark.parametrize("text,secs", [
    ("10 minutos", 600), ("una hora y media", 5400), ("minuto y medio", 90),
    ("un cuarto de hora", 900), ("tres cuartos de hora", 2700), ("media hora", 1800),
    ("1 hora y 15 minutos", 4500), ("2 minutos 30 segundos", 150), ("hora y cuarto", 4500),
    ("veinticinco minutos", 1500), ("treinta y cinco segundos", 35), ("90 s", 90),
    ("medio minuto", 30), ("2 h", 7200),
])
def test_duraciones(text, secs):
    assert nt.find_duration(n(text))[0] == secs


def test_duracion_no_junta_lo_que_va_separado():
    t = n("en 10 minutos que es la hora de comer")
    assert nt.find_duration(t)[0] == 600


@pytest.mark.parametrize("text,when", [
    ("a las 18:30", (0, 18, 30)), ("a las seis y media de la tarde", (0, 18, 30)),
    ("a las siete menos cuarto", (0, 18, 45)), ("mañana a las 9", (1, 9, 0)),
    ("a las 9 de la mañana", (1, 9, 0)), ("a mediodía", (1, 12, 0)),
    ("a las 12 de la noche", (1, 0, 0)), ("pasado mañana a las 10", (2, 10, 0)),
    ("mañana por la mañana a las 8", (1, 8, 0)), ("a las 10 de la noche", (0, 22, 0)),
    ("esta tarde a las 5", (0, 17, 0)), ("a las 5", (0, 17, 0)),
    ("a las 3", (1, 3, 0)),                      # ya pasaron las 3 y las 15: la próxima
    ("a la una y cuarto del mediodía", (1, 13, 15)),
])
def test_horas(text, when):
    epoch = nt.find_clock(n(text), NOW)[0]
    d = dt.datetime.fromtimestamp(epoch)
    assert (d.date(), d.hour, d.minute) == (NOW.date() + dt.timedelta(days=when[0]),
                                            when[1], when[2])


def test_hora_imposible():
    assert nt.find_clock(n("a las 25"), NOW) is None
    assert nt.find_clock(n("a las 7 y 75"), NOW) is None


def test_textos():
    assert nt.fmt_duration(3725) == "1 hora y 2 minutos"
    assert nt.fmt_duration(90) == "1 minuto y 30 segundos"
    assert nt.fmt_duration(1) == "1 segundo"
    assert nt.fmt_left(65) == "1:05" and nt.fmt_left(3661) == "1:01:01"
    base = NOW.timestamp()
    assert nt.fmt_clock(base + 3600, base) == "a las 17:00"
    assert nt.fmt_clock(base + 22 * 3600, base) == "mañana a las 14:00"
    assert nt.fmt_clock(base - 15 * 3600, base) == "a la 01:00"


# ----------------------------------------------------------------- reglas
@pytest.mark.parametrize("text,kind,secs,label", [
    ("pon un temporizador de 10 minutos", "timer", 600, ""),
    ("Temporizador de 5 minutos para la pasta", "timer", 300, "la pasta"),
    ("pon un temporizador de 10", "timer", 600, ""),
    ("ponme una cuenta atrás de 30 segundos", "timer", 30, ""),
    ("avísame en 20 minutos", "timer", 1200, ""),
    ("Recuérdame en media hora sacar la pizza", "reminder", 1800, "sacar la pizza"),
    ("recuérdame sacar la pizza en 10 minutos", "reminder", 600, "sacar la pizza"),
    ("Oye, recuérdame dentro de una hora que llame a Álvaro", "reminder", 3600,
     "llame a Álvaro"),
])
def test_temporizadores(eng, text, kind, secs, label):
    a = eng.plan(text)
    assert (a.kind, a.target, a.seconds, a.query) == ("timer", kind, secs, label)


@pytest.mark.parametrize("text,kind,day,hour,minute,label", [
    ("recuérdame a las 18:30 llamar a mamá", "reminder", 0, 18, 30, "llamar a mamá"),
    ("despiértame mañana a las 7", "timer", 1, 7, 0, ""),
    ("pon una alarma a las 7 menos cuarto", "timer", 0, 18, 45, ""),
    ("recuérdame que mañana a las 9 tengo que enviar el informe", "reminder", 1, 9, 0,
     "tengo que enviar el informe"),
])
def test_alarmas_y_recordatorios_a_una_hora(eng, text, kind, day, hour, minute, label):
    a = eng.plan(text)
    d = dt.datetime.fromtimestamp(a.due)
    assert (a.kind, a.target, a.seconds, a.query) == ("timer", kind, 0, label)
    assert (d.date(), d.hour, d.minute) == (NOW.date() + dt.timedelta(days=day), hour, minute)


@pytest.mark.parametrize("text", ["pon un temporizador", "recuérdame sacar la basura"])
def test_falta_cuando(eng, text):
    a = eng.plan(text)
    assert a.kind == "reply" and "?" in a.label


def test_mas_de_una_semana(eng):
    assert eng.plan("pon un temporizador de 200 horas").label == "Como mucho, una semana."


@pytest.mark.parametrize("text,target,kind", [
    ("qué temporizadores tengo", "list", "timer"),
    ("¿qué recordatorios tengo?", "list", "reminder"),
    ("tengo alguna alarma", "list", "timer"),
    ("cuánto queda", "list", ""),
    ("¿cuánto le queda al temporizador?", "list", ""),
    ("cancela el temporizador", "cancel", "timer"),
    ("quita la alarma", "cancel", "timer"),
    ("borra el recordatorio", "cancel", "reminder"),
    ("cancela todos los temporizadores", "cancel_all", "timer"),
    ("cancela los recordatorios", "cancel_all", "reminder"),
])
def test_consultas(eng, text, target, kind):
    eng.timers.add("timer", NOW.timestamp() + 600, seconds=600)
    a = eng.plan(text)
    assert (a.kind, a.target, a.label) == ("timers", target, kind)


def test_no_son_de_temporizadores(eng):
    assert eng.plan("cuánto falta para navidad") is None
    assert eng.plan("cancela el de la pasta") is None              # no hay ninguno
    assert eng.plan("para la música").kind == "media"
    eng.timers.add("timer", NOW.timestamp() + 600, "la pasta", 600)
    assert eng.plan("cancela el de la pasta").target == "cancel"


# ----------------------------------------------------------------- ejecutar
def test_poner_listar_y_cancelar(eng):
    r = eng.execute(eng.plan("pon un temporizador de 10 minutos para la pasta"))
    assert r.ok and r.message == ("Temporizador de 10 minutos en marcha (termina a las "
                                  "16:10): la pasta.")
    r = eng.execute(eng.plan("recuérdame a las 18:30 llamar a mamá"))
    assert r.message == "Te lo recordaré a las 18:30: llamar a mamá."
    r = eng.execute(eng.plan("despiértame mañana a las 7"))
    assert r.message == "Alarma puesta para mañana a las 07:00."
    r = eng.execute(eng.plan("cuánto queda para la pasta"))
    assert r.message == "Temporizador de 10 minutos (la pasta): quedan 10 minutos."
    r = eng.execute(eng.plan("qué temporizadores tengo"))
    assert r.message.startswith("Tienes 2: temporizador de 10 minutos")
    r = eng.execute(eng.plan("cancela el temporizador"))         # hay dos: pregunta cuál
    assert "Dime cuál" in r.message and len(eng.timers.items) == 3
    r = eng.execute(eng.plan("cancela el de 10 minutos"))
    assert r.message == "Cancelado: Temporizador de 10 minutos (la pasta)."
    r = eng.execute(eng.plan("borra el recordatorio"))
    assert r.message == "Cancelado: Recordatorio: llamar a mamá."
    r = eng.execute(eng.plan("cancela todas las alarmas"))
    assert r.message == "Cancelado: Alarma." and not eng.timers.items
    assert eng.execute(eng.plan("cuánto queda")).message == \
        "No tienes temporizadores ni recordatorios pendientes."


def test_hora_pasada_y_sin_app(eng):
    a = eng.plan("pon una alarma a las 17")
    a.due = NOW.timestamp() - 60
    assert eng.execute(a).message == "Esa hora ya ha pasado."
    eng.timers = None                                  # `--do` con la app cerrada
    r = eng.execute(eng.plan("pon un temporizador de 5 minutos"))
    assert not r.ok and "necesitan Local AI Manager abierto" in r.message


def test_otra_vez_pone_otro(eng):
    a = eng.plan("pon un temporizador de 5 minutos")
    eng.memory.add("pon un temporizador de 5 minutos", a, eng.execute(a).message, True)
    again = eng.plan_followup("otra vez")
    assert again.kind == "timer" and again.seconds == 300 and again.source == "memory"
    eng.execute(again)
    assert len(eng.timers.items) == 2


def test_aviso_notificacion_y_sonido(eng, tmp_path, monkeypatch):
    sound = tmp_path / "alarm.oga"
    sound.write_bytes(b"x")
    monkeypatch.setattr(nc, "ALARM_SOUNDS", [str(tmp_path / "no.oga"), str(sound)])
    eng.runner.have |= {"notify-send", "paplay"}
    t = eng.timers.add("reminder", NOW.timestamp() + 60, "sacar la pizza")
    msg = eng.ring(t)
    assert msg == "Te recuerdo: sacar la pizza."
    note = eng.runner.spawned[0]
    assert note[:3] == ["notify-send", "-u", "critical"] and note[-1] == msg
    assert eng.runner.spawned[1] == ["paplay", str(sound)]
    eng.runner.spawned.clear()
    assert eng.ring(t, late=True).startswith("Mientras la app estaba cerrada venció")
    assert len(eng.runner.spawned) == 1                 # tarde: sin sonido


# ----------------------------------------------------------------- almacén
def test_almacen_en_disco(tmp_path):
    p = tmp_path / "cfg" / "timers.json"
    clock = [1000.0]
    s = nt.TimerStore(p, clock=lambda: clock[0])
    s.add("timer", 1600, "pasta", 600)
    s.add("reminder", 5000, "llamar")
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    s2 = nt.TimerStore(p)
    assert [t.label for t in s2.pending()] == ["pasta", "llamar"]
    assert s2.add("timer", 2000).id == 3                     # sigue la numeración
    assert [t.label for t in s2.pop_due(1700)] == ["pasta"]
    assert [t.label for t in nt.TimerStore(p).pending()] == ["", "llamar"]


def test_almacen_roto_o_lleno(tmp_path):
    p = tmp_path / "timers.json"
    p.write_text("{no es json")
    assert nt.TimerStore(p).items == []
    p.write_text(json.dumps({"items": [{"id": 1, "kind": "rm -rf", "due": 1},
                                       {"id": 2, "kind": "timer", "due": "x"},
                                       {"id": 3, "kind": "timer", "due": 5, "raro": 1}]}))
    assert [t.id for t in nt.TimerStore(p).items] == [3]
    s = nt.TimerStore()
    for i in range(nt.MAX_PENDING):
        s.add("timer", 100 + i)
    with pytest.raises(ValueError):
        s.add("timer", 1)


def test_buscar_pendiente(tmp_path):
    s = nt.TimerStore()
    a = s.add("timer", NOW.timestamp() + 600, "la pasta", 600)
    b = s.add("reminder", dt.datetime(2026, 11, 30, 18, 30).timestamp(), "llamar a mamá")
    assert s.match("la pasta") == [a]
    assert s.match("diez minutos") == [a]
    assert s.match("mama") == [b]
    assert s.match("las 18 30") == [b]
    assert s.match("la lavadora") == []


# ----------------------------------------------------------------- modelo
@pytest.mark.parametrize("out,check", [
    ({"action": "timer", "target": "600", "query": ""},
     lambda a: a.kind == "timer" and a.seconds == 600 and a.target == "timer"),
    ({"action": "timer", "target": "18:30", "query": "llamar"},
     lambda a: a.target == "reminder" and dt.datetime.fromtimestamp(a.due).hour == 18),
    ({"action": "timer", "target": "mañana 07:00", "query": ""},
     lambda a: dt.datetime.fromtimestamp(a.due).day == 1),
    ({"action": "timer", "target": "mucho", "query": ""}, lambda a: a.kind == "reply"),
    ({"action": "timer", "target": "99999999", "query": ""}, lambda a: a.kind == "reply"),
    ({"action": "timers", "target": "cancel_all", "query": ""},
     lambda a: a.kind == "timers" and a.target == "cancel_all"),
    ({"action": "timers", "target": "rm", "query": ""}, lambda a: a.kind == "reply"),
])
def test_modelo_temporizadores(eng, out, check):
    out = dict(out, reply="")
    assert check(eng.action_from_model(json.dumps(out)))


def test_modelo_conoce_carpetas_y_hora(eng, tmp_path):
    p = eng.model_prompt()
    assert "Carpetas: Carpeta personal; Papelera" in p and "16:00" in p
    assert "timer" in eng.model_schema()["properties"]["action"]["enum"]


# ----------------------------------------------------------------- carpetas
@pytest.fixture
def home(eng):
    from pathlib import Path
    h = Path.home()
    for d in ("Descargas", "Documentos", "Imágenes", "Proyectos de Blender", "Música"):
        (h / d).mkdir()
    (h / ".config").mkdir()
    (h / ".config" / "user-dirs.dirs").write_text(
        '# comentario\nXDG_DOWNLOAD_DIR="$HOME/Descargas"\n'
        'XDG_DOCUMENTS_DIR="$HOME/Documentos"\nXDG_PICTURES_DIR="$HOME/Imágenes"\n'
        'XDG_MUSIC_DIR="$HOME/Música"\nXDG_TEMPLATES_DIR="$HOME/"\n')
    return h


@pytest.mark.parametrize("text,folder", [
    ("abre Descargas", "Descargas"), ("ábreme la carpeta de descargas", "Descargas"),
    ("abre mis documentos", "Documentos"), ("abre las fotos", "Imágenes"),
    ("abre la carpeta imágenes", "Imágenes"), ("abre la música", "Música"),
    ("abre la carpeta personal", ""), ("abre la carpeta proyectos de blender",
                                       "Proyectos de Blender"),
])
def test_abrir_carpetas(home, eng, text, folder):
    a = eng.plan(text)
    assert a.kind == "open_folder" and a.path == str(home / folder).rstrip("/")


def test_carpetas_que_no_son(home, eng):
    assert eng.plan("abre la carpeta de los recibos") is None
    assert eng.plan("abre plantillas") is None             # XDG apuntando a HOME: desactivada
    assert eng.plan("abre el explorador de archivos").kind == "open_app"


def test_papelera_y_carpetas_configuradas(home, eng, tmp_path):
    assert eng.plan("abre la papelera").path == "trash:///"
    work = tmp_path / "rigs"
    work.mkdir()
    eng.cfg["blender"] = {"work_dirs": [str(work)]}
    eng.cfg["commands"]["folders"] = {"renders": str(tmp_path / "salida")}
    assert eng.plan("abre la carpeta rigs").path == str(work)
    assert eng.plan("abre renders").path == str(tmp_path / "salida")


def test_app_con_ese_nombre_manda(home, eng, tmp_path):
    d = tmp_path / "sys" / "musica.desktop"
    d.write_text("[Desktop Entry]\nName=Música\nExec=rhythmbox\nType=Application\n")
    eng.index.load(force=True)
    assert eng.plan("abre música").kind == "open_app"
    assert eng.plan("abre la carpeta música").kind == "open_folder"


def test_abrir_carpeta_con_el_gestor(home, eng):
    r = eng.execute(eng.plan("abre descargas"))
    assert r.ok and eng.runner.spawned[-1] == ["nemo", str(home / "Descargas")]
    eng.execute(eng.plan("abre la papelera"))
    assert eng.runner.spawned[-1] == ["nemo", "trash:///"]
    (home / "Descargas").rmdir()
    assert "no existe" in eng.execute(eng.plan("abre descargas")).message


def test_modelo_abre_carpetas(home, eng):
    a = eng.action_from_model(json.dumps({"action": "open_folder", "target": "Documentos",
                                          "query": "", "reply": ""}))
    assert a.kind == "open_folder" and a.source == "model"
    a = eng.action_from_model(json.dumps({"action": "open_folder", "target": "/etc",
                                          "query": "", "reply": ""}))
    assert a.kind == "reply"


# ----------------------------------------------------------------- ventana
def test_ventana_avisa(win, monkeypatch):
    tab = win.commands
    tab.engine.timers = nt.TimerStore()
    said = []
    monkeypatch.setattr(tab, "_say", lambda text, voice, speaker=None: said.append(
        (text, voice)))
    tab.run("pon un temporizador de 5 minutos")
    assert "en marcha" in tab.log.toPlainText()
    assert not tab.timers_lbl.isHidden() and "temporizador 5:00" in tab.timers_lbl.text()
    t = tab.engine.timers.items[0]
    t.due = time.time() - 1                        # acaba de vencer
    t.voice = True
    tab.check_timers()
    assert "⏰ Ha terminado el temporizador de 5 minutos." in tab.log.toPlainText()
    assert said[-1] == ("Ha terminado el temporizador de 5 minutos.", True)
    assert tab.timers_lbl.isHidden() and not tab.engine.timers.items


def test_ventana_vencidos_con_la_app_cerrada(win, monkeypatch):
    tab = win.commands
    tab.engine.timers = nt.TimerStore()
    said = []
    monkeypatch.setattr(tab, "_say", lambda *a, **k: said.append(a))
    tab.engine.timers.add("reminder", time.time() - 3600, "regar las plantas")
    tab.check_timers()
    assert "Mientras la app estaba cerrada venció: te recuerdo: regar las plantas." in \
        tab.log.toPlainText() and not said


def test_ventana_cancelar_todos(win):
    tab = win.commands
    tab.engine.timers = nt.TimerStore()
    tab.run("recuérdame en 10 minutos mirar el render")
    tab.run("pon un temporizador de 2 minutos")
    tab._cancel_all()
    assert not tab.engine.timers.items and "Cancelados 2" in tab.log.toPlainText()


def test_ventana_guarda_junto_a_la_configuracion(win):
    import nm_commands_tab
    import nm_common
    assert nm_commands_tab.timers_path() == nm_common.CONFIG_PATH.parent / "timers.json"


def test_do_con_la_app_cerrada(monkeypatch, tmp_path, capsys):
    import local_ai_manager as lam
    monkeypatch.setattr(lam, "load_config", lambda: {})
    assert lam.run_command_headless("pon un temporizador de 5 minutos") == 1
    assert "necesitan Local AI Manager abierto" in capsys.readouterr().out
