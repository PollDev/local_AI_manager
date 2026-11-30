"""De punta a punta con un Chromium de verdad: la extensión, el programa de native
messaging y las órdenes, contra una página falsa de YouTube Music servida en local.

Solo se ejecuta si se pide, porque abre un navegador:
    LAIM_E2E_BROWSER=/usr/bin/google-chrome pytest tests/test_browser_e2e.py
(el navegador tiene que aceptar --load-extension: Chromium o Chrome for Testing)."""
import http.server
import json
import os
import shutil
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import nm_browser as nb
import nm_commands as nc

ROOT = Path(__file__).resolve().parent.parent
SITE = Path(__file__).resolve().parent / "browser_site"
BROWSER = os.environ.get("LAIM_E2E_BROWSER", "")
pytestmark = pytest.mark.skipif(not BROWSER or not shutil.which(BROWSER) or
                                not shutil.which("openssl"),
                                reason="LAIM_E2E_BROWSER no definido")


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        page = "search.html" if self.path.startswith(("/search", "/results")) else "watch.html"
        data = (SITE / page).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def chrome(tmp_path, monkeypatch):
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout",
                    str(tmp_path / "k.pem"), "-out", str(tmp_path / "c.pem"), "-days", "1",
                    "-subj", "/CN=music.youtube.com"], check=True, capture_output=True)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(tmp_path / "c.pem", tmp_path / "k.pem")
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    run = tmp_path / "run"
    run.mkdir()
    ud = tmp_path / "ud"
    (ud / "NativeMessagingHosts").mkdir(parents=True)
    launcher = tmp_path / "host.sh"
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{ROOT / "nm_browser_host.py"}" "$@"\n')
    launcher.chmod(0o755)
    (ud / "NativeMessagingHosts" / f"{nb.HOST_NAME}.json").write_text(
        json.dumps(nb.host_manifest(launcher)))
    env = dict(os.environ, XDG_RUNTIME_DIR=str(run))
    p = subprocess.Popen([BROWSER, "--headless=new", "--no-sandbox", "--no-proxy-server",
                          f"--user-data-dir={ud}", f"--load-extension={ROOT / 'browser_ext'}",
                          "--ignore-certificate-errors",
                          f"--host-resolver-rules=MAP music.youtube.com 127.0.0.1:{port}, "
                          f"MAP www.youtube.com 127.0.0.1:{port}",
                          "https://music.youtube.com/watch?v=abc"],
                         env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    link = nb.BrowserLink(run / "local-ai-manager-browser")
    for _ in range(150):
        if link.hello():
            break
        time.sleep(0.1)
    else:
        p.kill()
        pytest.fail("la extensión no se ha conectado")
    yield link
    p.terminate()
    p.wait(10)
    srv.shutdown()


def test_de_punta_a_punta(chrome):
    e = nc.CommandEngine({}, index=nc.AppIndex([]), browser=chrome)

    def say(text):
        return e.execute(e.plan(text)).message

    assert say("qué pestañas tengo") == "Tienes 1 pestaña: Bohemian Rhapsody - YouTube Music."
    assert say("sube el volumen de la canción") == "Volumen de YouTube Music al 60 %."
    assert say("pon la canción al 25") == "Volumen de YouTube Music al 25 %."
    assert say("me gusta esta canción") == "Me gusta: «Bohemian Rhapsody»."
    assert say("dale like").startswith("Ya le habías dado")
    assert say("quítale el me gusta") == "Quitado el me gusta de «Bohemian Rhapsody»."
    assert "«Bohemian Rhapsody» de Queen" in say("qué suena")
    assert say("sigue con la música que está puesta en YouTube Music") == \
        "Reanudando «Bohemian Rhapsody» en YouTube Music."
    assert say("pausa la música").startswith("En pausa")
    assert say("siguiente canción en youtube music") == "Siguiente en YouTube Music."
    assert "«Under Pressure» de Queen" in say("qué canción es esta")
    assert say("pon la canción queen").startswith("Poniendo «queen (top)» en YouTube Music.")
    assert chrome.tabs()[0]["url"].endswith("watch?v=zz")      # ha pulsado el resultado
    assert "ya estaba abierto" in say("pon youtube music")
    assert say("cierra esta pestaña").startswith("Cerrada")
