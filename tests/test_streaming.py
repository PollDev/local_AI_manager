"""1.17: la respuesta se ve en el chat según llega (streaming visual)."""
import http.server
import json
import threading

import pytest


# ------------------------------------------------------------ <think> partido
def _split(chunks):
    import nm_assistant
    sp = nm_assistant.ThinkSplitter()
    out = []
    for c in chunks:
        out += sp.feed(c)
    out += sp.flush()
    merged = {"content": "", "reasoning": ""}
    for kind, text in out:
        merged[kind] += text
    return merged


def test_think_aunque_llegue_partido():
    text = "<think>Miro la carpeta.</think>Tienes 3 archivos <b>x</b> y a<th>b"
    want = {"reasoning": "Miro la carpeta.", "content": "Tienes 3 archivos <b>x</b> y a<th>b"}
    assert _split([text]) == want
    assert _split(list(text)) == want                       # carácter a carácter
    assert _split([text[:3], text[3:9], text[9:40], text[40:]]) == want
    assert _split(["Hola ", "<thi"]) == {"content": "Hola <thi", "reasoning": ""}
    assert _split(["<think>sin cerrar"]) == {"content": "", "reasoning": "sin cerrar"}
    assert _split(["a < b", " y c </think"]) == {"content": "a < b y c </think",
                                                  "reasoning": ""}


# ------------------------------------------------------------ servidor simulado
class Stream(http.server.BaseHTTPRequestHandler):
    """Tipo llama-server: cada petición responde con la siguiente lista de deltas."""
    replies: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for d in (self.replies.pop(0) if self.replies else [{"content": "fin"}]):
            self.wfile.write(f"data: {json.dumps({'choices': [{'delta': d}]})}\n\n".encode())
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")


@pytest.fixture
def server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stream)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions"
    srv.shutdown()


def tool_call(name, args):
    return [{"tool_calls": [{"index": 0, "id": "c1", "function": {"name": name}}]},
            {"tool_calls": [{"index": 0, "function": {"arguments": args[:5]}}]},
            {"tool_calls": [{"index": 0, "function": {"arguments": args[5:]}}]}]


def _worker(url, sandbox, monkeypatch, every=0.0):
    import nm_assistant
    from nm_filetools import FileTools
    monkeypatch.setattr(nm_assistant, "LIVE_EVERY", every)
    w = nm_assistant.AgentWorker(url, [{"role": "user", "content": "hola"}],
                                 FileTools([str(sandbox)]), reasoning=True)
    w._fetch_n_ctx = lambda: 16384
    return w


def test_el_worker_manda_el_texto_en_curso(qapp, sandbox, server, monkeypatch):
    (sandbox / "a.txt").write_text("x")
    args = json.dumps({"path": str(sandbox)})
    Stream.replies = [
        [{"reasoning_content": "Voy a "}, {"reasoning_content": "listar."}] + tool_call("list_dir", args),
        [{"content": "<think>Ya lo"}, {"content": " tengo.</think>Hay "}, {"content": "1 archivo."}],
    ]
    w = _worker(server, sandbox, monkeypatch)
    deltas, events = [], []
    w.delta.connect(lambda k, t: deltas.append((k, t)))
    w.event.connect(lambda k, t: events.append((k, t)))
    w.run()
    got = {"reasoning": "", "content": "", "tool": ""}
    for k, t in deltas:
        got[k] += t
    assert got == {"reasoning": "Voy a listar.Ya lo tengo.", "content": "Hay 1 archivo.",
                   "tool": "list_dir"}
    assert ("assistant", "Hay 1 archivo.") in events
    assert any(k == "tool" and "listar" in t for k, t in events)
    assert w.messages[-1] == {"role": "assistant", "content": "Hay 1 archivo."}


def test_agrupa_las_actualizaciones(qapp, sandbox, server, monkeypatch):
    Stream.replies = [[{"content": c} for c in "Una respuesta bastante larga."]]
    w = _worker(server, sandbox, monkeypatch, every=60)
    deltas = []
    w.delta.connect(lambda k, t: deltas.append((k, t)))
    w.run()
    assert deltas == [("content", "U"), ("content", "na respuesta bastante larga.")]


def test_detener_a_mitad_no_ejecuta_herramientas(qapp, sandbox, server, monkeypatch):
    args = json.dumps({"path": str(sandbox / "x"), "new_name": "y"})
    (sandbox / "x").write_text("x")
    Stream.replies = [[{"content": "Lo renombro."}] + tool_call("propose_rename", args)]
    w = _worker(server, sandbox, monkeypatch)
    events = []
    w.event.connect(lambda k, t: events.append((k, t)))
    w.delta.connect(lambda k, t: setattr(w, "stop_flag", True) if k == "tool" else None)
    w.run()
    assert w.tools.plan == []                                   # nada propuesto
    assert events == [("assistant", "Lo renombro."), ("info", "Detenido.")]
    assert w.messages[-1] == {"role": "assistant", "content": "Lo renombro."}


# ------------------------------------------------------------ chat
@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    import nm_common
    cfg = tmp_path / "cfg" / "config.json"
    cfg.parent.mkdir()
    cfg.write_text(json.dumps({"models_dir": str(tmp_path)}))
    monkeypatch.setattr(nm_common, "CONFIG_PATH", cfg)
    import local_ai_manager
    monkeypatch.setattr(local_ai_manager.MainWindow, "_poll_vram", lambda self: None)
    w = local_ai_manager.MainWindow()
    yield w
    w.vram_timer.stop()
    w.assistant.shutdown()
    w.blender_assistant.shutdown()
    w.deleteLater()


def test_bloque_en_curso_y_mensaje_final(window):
    tab = window.assistant
    tab._chat("user", "¿qué hay?")
    tab._on_delta("reasoning", "Pienso en ")
    tab._on_delta("reasoning", "la carpeta")
    tab._on_delta("content", "Hay dos")
    text = tab.chat.toPlainText()
    assert "💭 Pienso en la carpeta" in text and "Asistente: Hay dos▍" in text
    tab._on_delta("content", " archivos.")
    assert "Asistente: Hay dos archivos.▍" in tab.chat.toPlainText()
    tab._chat("assistant", "Hay dos archivos.")
    text = tab.chat.toPlainText()
    assert text.count("Hay dos archivos.") == 1 and "▍" not in text
    assert "Pienso en" not in text and "💭 Ha razonado" in text
    assert text.splitlines()[0] == "Tú: ¿qué hay?"
    assert "\n\n\n" not in text                                 # sin huecos vacíos


def test_paso_solo_con_herramientas_y_detener(window):
    tab = window.assistant
    tab._on_delta("tool", "list_dir")
    assert "🔧 list_dir…" in tab.chat.toPlainText()
    tab._chat("tool", "listar ~/Descargas → 3 archivos")
    text = tab.chat.toPlainText()
    assert "list_dir…" not in text and "listar ~/Descargas" in text and "💭" not in text
    tab._on_delta("content", "a medias")
    tab._worker_done()                                          # sin evento final: se limpia
    assert "a medias" not in tab.chat.toPlainText() and tab._live is None
    tab._on_delta("content", "x")
    tab.new_conversation()
    assert tab.chat.toPlainText() == "" and tab._live is None


def test_de_punta_a_punta_en_la_ventana(window, sandbox, server, monkeypatch):
    import nm_assistant
    from nm_filetools import FileTools
    monkeypatch.setattr(nm_assistant, "LIVE_EVERY", 0)
    Stream.replies = [[{"reasoning_content": "Saludo."}, {"content": "¡Hola! "},
                       {"content": "¿En qué te ayudo?"}]]
    tab = window.assistant
    w = nm_assistant.AgentWorker(server, [{"role": "user", "content": "hola"}],
                                 FileTools([str(sandbox)]), True)
    w._fetch_n_ctx = lambda: 16384
    seen = []
    w.delta.connect(tab._on_delta)
    w.delta.connect(lambda k, t: seen.append(tab.chat.toPlainText()))
    w.event.connect(tab._chat)
    w.run()
    tab._worker_done()
    assert any("Asistente: ¡Hola! ▍" in s for s in seen)       # se vio a medias
    final = tab.chat.toPlainText()
    assert final.count("¡Hola! ¿En qué te ayudo?") == 1 and "▍" not in final
    assert "💭 Ha razonado" in final


def test_roles_alternos_tras_aplicar_el_plan(qapp):
    """Tras «Aplicar», la nota del sistema va como mensaje del usuario; con el siguiente mensaje
    quedaban dos seguidos y la plantilla de Nemotron devolvía un 500."""
    import nm_assistant
    from nm_filetools import FileTools
    msgs = [{"role": "system", "content": "S"}, {"role": "user", "content": "audita"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "type": "function",
             "function": {"name": "x", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "1", "content": "{}"},
            {"role": "assistant", "content": "Propuesto."},
            {"role": "user", "content": "(Nota del sistema: el usuario aplicó 2 acciones.)"},
            {"role": "user", "content": "audita otra vez"}]
    out = nm_assistant.alternate_roles(msgs)
    roles = [m["role"] for m in out]
    assert roles == ["system", "user", "assistant", "tool", "assistant", "user"]
    assert out[-1]["content"] == "(Nota del sistema: el usuario aplicó 2 acciones.)\n\naudita otra vez"
    assert len(msgs) == 7 and msgs[-1]["content"] == "audita otra vez"     # sin tocar el original
    two = nm_assistant.alternate_roles([{"role": "assistant", "content": "a"},
                                        {"role": "assistant", "content": "b"}])
    assert two == [{"role": "assistant", "content": "a\n\nb"}]
    w = nm_assistant.AgentWorker("http://127.0.0.1:1/v1/chat/completions", msgs, FileTools([]), False)
    w.n_ctx, w.max_tokens, w.scale, w.trimmed = 32768, 2048, 1.0, False
    sent = {}
    w._post = lambda body: sent.update(body) or {"choices": [{"message": {"content": "ok"}}]}
    w._complete({})
    r = [m["role"] for m in sent["messages"]]
    assert all(not (a == b and a in ("user", "assistant")) for a, b in zip(r, r[1:]))
