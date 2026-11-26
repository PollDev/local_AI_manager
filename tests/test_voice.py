"""Lectura en voz alta: modos, limpieza del texto y troceado en frases (también para
respuestas escritas, que traen Markdown, tablas y emojis)."""
import http.server
import json
import threading

import pytest

pytest.importorskip("PySide6")


def stream(splitter, text, size=7):
    """Simula el streaming: trozos pequeños como los que manda llama-server."""
    out = []
    for i in range(0, len(text), size):
        out += splitter.feed(text[i:i + size])
    return out + splitter.flush()


# ----------------------------------------------------------------- modos
def test_modos_y_migracion(qapp):
    from nm_assistant import speak_mode, wants_speech
    assert speak_mode({}) == "voice"
    assert speak_mode({"speak": True}) == "voice"
    assert speak_mode({"speak": False}) == "never"
    assert speak_mode({"speak_mode": "always", "speak": False}) == "always"
    assert speak_mode({"speak_mode": "raro"}) == "voice"
    assert wants_speech("always", voice=False) and wants_speech("always", voice=True)
    assert wants_speech("voice", voice=True) and not wants_speech("voice", voice=False)
    assert not wants_speech("never", voice=True)


# -------------------------------------------------------------- limpieza
def test_limpieza_de_texto(qapp):
    from nm_voice import clean_for_speech
    t = clean_for_speech("✅ **Hecho**: moví `rig.py` a ~/Proyectos/rigs/rig.py 🎉")
    assert "✅" not in t and "🎉" not in t and "*" not in t and "`" not in t
    assert "Proyectos" not in t and "rig.py" in t
    assert "|" not in clean_for_speech("| a | b |")


def test_respuesta_escrita_tipica(qapp):
    from nm_voice import TABLE_NOTICE, SentenceSplitter
    text = ("<think>El usuario quiere un resumen.</think>He encontrado 3 archivos de Blender "
            "en Descargas.\n\n"
            "| Archivo | Tamaño |\n|---|---|\n| rig_v01.blend | 12 MB |\n| rig_v02.blend | 14 MB |\n\n"
            "Para moverlos usaría esto:\n```python\nimport bpy\nprint('hola')\n```\n"
            "- Primero creo la carpeta **rigs**.\n- Después muevo los dos archivos. 👍\n")
    sents = stream(SentenceSplitter(), text)
    joined = " ".join(sents)
    assert "El usuario quiere" not in joined                      # razonamiento fuera
    assert sents.count(TABLE_NOTICE) == 1                         # una tabla, un aviso
    assert "rig_v01" not in joined and "MB" not in joined
    assert "import bpy" not in joined and "Te dejo el código en el chat" in joined
    assert any("Primero creo la carpeta" in s for s in sents)


def test_dos_tablas_dos_avisos(qapp):
    from nm_voice import TABLE_NOTICE, SentenceSplitter
    text = "Tabla uno:\n| a | b |\n| 1 | 2 |\nY otra más abajo:\n| c | d |\n| 3 | 4 |\nFin."
    assert stream(SentenceSplitter(), text).count(TABLE_NOTICE) == 2


def test_fila_con_punto_no_se_lee(qapp):
    from nm_voice import TABLE_NOTICE, SentenceSplitter, clean_for_speech
    text = "Resumen de los cambios hechos hoy:\n| v1. Versión inicial del rig | ok |\n| v2 | ok |\nListo."
    sents = [clean_for_speech(s) for s in stream(SentenceSplitter(), text)]
    assert TABLE_NOTICE in sents and not any("Versión inicial" in s for s in sents)


# ------------------------------------------------------ punta a punta
class SSE(http.server.BaseHTTPRequestHandler):
    """Servidor tipo llama-server que responde en streaming con una respuesta en Markdown."""
    body = ""

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for i in range(0, len(self.body), 5):
            chunk = {"choices": [{"delta": {"content": self.body[i:i + 5]}}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


def test_worker_lee_respuesta_escrita(qapp, sandbox):
    import nm_assistant
    from nm_filetools import FileTools
    SSE.body = ("Tienes **dos** carpetas de rigs en Descargas. 📁\n"
                "| Carpeta | Archivos |\n|---|---|\n| rigs_a | 4 |\n"
                "¿Quieres que las junte en una sola?")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SSE)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        w = nm_assistant.AgentWorker(f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions",
                                     [{"role": "user", "content": "¿qué rigs tengo?"}],
                                     FileTools([str(sandbox)]), reasoning=True, speak=True)
        w._fetch_n_ctx = lambda: 16384
        said = []
        w.sentence.connect(said.append)
        w.run()
    finally:
        srv.shutdown()
    assert said[0].startswith("Tienes **dos** carpetas")          # se limpia en Speaker.say
    assert nm_assistant.__dict__["SPEAK_MODES"]
    from nm_voice import TABLE_NOTICE
    assert TABLE_NOTICE in said and not any("rigs_a" in s for s in said)
    assert said[-1].startswith("¿Quieres que las junte")
