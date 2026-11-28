"""Descargas desde varias fuentes contra un servidor HTTP local que imita las API de
Hugging Face y ModelScope; URL directa; importar archivos; muestreo en la petición."""
import hashlib
import json
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

GGUF = b"GGUF\x03\x00\x00\x00" + b"pesos" * 50_000


def _wait(cond, ms=15000):
    from PySide6.QtCore import QCoreApplication, QElapsedTimer
    t = QElapsedTimer()
    t.start()
    while not cond() and t.elapsed() < ms:
        QCoreApplication.processEvents()
    return cond()


def _publish(root: Path, repo: str, name: str, data: bytes, ms_sha=None, hf_sha=None):
    """Publica el mismo archivo en el «HF» y el «ModelScope» falsos."""
    sha = hashlib.sha256(data).hexdigest()
    hf_tree = root / "api/models" / repo / "tree"
    hf_tree.mkdir(parents=True, exist_ok=True)
    (hf_tree / "main").write_text(json.dumps([
        {"type": "file", "path": name, "size": 99,
         "lfs": {"oid": hf_sha or sha, "size": len(data)}}]))
    ms_api = root / "api/v1/models" / repo / "repo"
    ms_api.mkdir(parents=True, exist_ok=True)
    (ms_api / "files").write_text(json.dumps({"Code": 200, "Data": {"Files": [
        {"Name": name, "Path": name, "Type": "blob", "Size": len(data),
         "Sha256": ms_sha or sha}]}}))
    for d in (root / repo / "resolve/main", root / "models" / repo / "resolve/master"):
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_bytes(data)
    return sha


@pytest.fixture
def dialog(qapp, http_dir, tmp_path, monkeypatch):
    import nm_downloads
    import nm_sources
    root, url = http_dir
    monkeypatch.setattr(nm_sources, "HF_BASE", url)
    monkeypatch.setattr(nm_sources, "MS_BASE", url)
    monkeypatch.setattr(nm_downloads, "gpu_info", lambda: None)
    monkeypatch.setattr(nm_downloads, "save_config", lambda cfg: None)
    monkeypatch.setattr(nm_downloads, "VOICE_CATALOG", [])
    monkeypatch.setattr(nm_downloads, "CATALOG", [
        {"id": "demo", "name": "Demo", "quant": "Q4_K_M", "creator": "org",
         "pattern": nm_downloads.Q4KM, "min_vram": 0,
         "sources": [("hf", "org/Demo-GGUF"), ("ms", "org/Demo-GGUF")], "note": ""}])
    _publish(root, "org/Demo-GGUF", "Demo-Q4_K_M.gguf", GGUF)

    def make():
        from PySide6.QtNetwork import QNetworkAccessManager
        cfg = {"models_dir": str(tmp_path / "models"), "custom_models": [], "model_source": {}}
        net = QNetworkAccessManager()
        dlg = nm_downloads.DownloadsDialog(cfg, net)
        dlg._net_ref = net
        assert _wait(lambda: not dlg.fetching)
        return dlg
    return make, root, tmp_path


def _run(dlg, action):
    finished = []
    orig = dlg._set_busy

    def busy(b):
        orig(b)
        if not b:
            finished.append(True)
    dlg._set_busy = busy
    action()
    assert _wait(lambda: finished and dlg.hasher is None and dlg.copier is None), \
        dlg.status.text()
    dlg._set_busy = orig
    return dlg.status.text()


@pytest.mark.parametrize("source", ["hf", "ms"])
def test_descarga_desde_cada_fuente(dialog, source):
    make, _root, tmp = dialog
    dlg = make()
    e = dlg._entries()[0]
    dlg._set_source(e, source)
    assert dlg._chosen(e)[0] == source
    state, files, total = dlg._model_state(e)
    assert state == "absent" and total == len(GGUF)
    msg = _run(dlg, lambda: dlg.download_model(e, files))
    assert "descargado" in msg, msg
    dest = tmp / "models" / "Demo-GGUF" / "Demo-Q4_K_M.gguf"
    assert dest.read_bytes() == GGUF
    assert dlg._model_state(e)[0] == "done"


def test_hashes_distintos_entre_fuentes(dialog, monkeypatch):
    import nm_downloads
    make, root, tmp = dialog
    _publish(root, "org/Demo-GGUF", "Demo-Q4_K_M.gguf", GGUF, ms_sha="0" * 64)
    dlg = make()
    e = dlg._entries()[0]
    _state, files, _t = dlg._model_state(e)
    assert dlg._mirror_conflicts(e, files) == ["Demo-Q4_K_M.gguf (ModelScope)"]
    asked = []
    monkeypatch.setattr(nm_downloads.QMessageBox, "warning",
                        lambda *a, **k: asked.append(a) or nm_downloads.QMessageBox.No)
    dlg.download_model(e, files)
    assert asked and not dlg.dl.busy                    # se pregunta y, si dices no, no baja nada
    assert not (tmp / "models" / "Demo-GGUF").exists()


def _add(dlg, text, answer):
    """Pulsa «Añadir…» con la lista respondida por `answer(quants, exclude)`."""
    asked = []

    def ask(repo, quants, exclude=()):
        asked.append([q for q, _s, _n in quants])
        return answer(quants, exclude)
    dlg._ask_quant = ask
    dlg.repo_edit.setText(text)
    dlg._add_custom()
    assert _wait(lambda: dlg.add_btn.isEnabled())
    return asked


def test_añadir_eligiendo_de_la_lista(dialog):
    make, root, _tmp = dialog
    repo = "org/Varios-GGUF"
    for name in ("Varios-UD-Q4_K_XL.gguf", "Varios-Q8_0.gguf", "mmproj-F16.gguf"):
        _publish(root, repo, name, GGUF)
    # el último _publish reescribe el listado: lo componemos a mano con los tres
    tree = root / "api/models" / repo / "tree" / "main"
    tree.write_text(json.dumps([
        {"type": "file", "path": n, "size": 1, "lfs": {"oid": hashlib.sha256(GGUF).hexdigest(),
                                                        "size": sz}}
        for n, sz in (("Varios-UD-Q4_K_XL.gguf", len(GGUF)), ("Varios-Q8_0.gguf", 2 * len(GGUF)),
                      ("mmproj-F16.gguf", 10))]))
    dlg = make()
    dlg.src_combo.setCurrentIndex(dlg.src_combo.findData("hf"))
    asked = _add(dlg, f"https://huggingface.co/{repo}", lambda qs, ex: "UD-Q4_K_XL")
    assert asked == [["UD-Q4_K_XL", "Q8_0"]]                      # sin mmproj, por tamaño
    assert dlg.cfg["custom_models"] == [{"repo": repo, "pattern": "UD-Q4_K_XL", "source": "hf"}]
    e = [x for x in dlg._entries() if x.get("custom")][0]
    assert dlg._model_state(e)[0] == "absent"
    # la ya añadida sale marcada y no se puede repetir; cancelar no añade nada
    seen = []
    _add(dlg, repo, lambda qs, ex: seen.append(set(ex)) or None)
    assert seen == [{"UD-Q4_K_XL"}] and len(dlg.cfg["custom_models"]) == 1


def test_repo_inexistente_y_url_de_modelscope(dialog):
    make, root, _tmp = dialog
    dlg = make()
    dlg.src_combo.setCurrentIndex(dlg.src_combo.findData("hf"))
    _add(dlg, "https://www.modelscope.cn/models/org/Demo-GGUF", lambda qs, ex: "Q4_K_M")
    assert dlg.cfg["custom_models"] == [{"repo": "org/Demo-GGUF", "pattern": "Q4_K_M",
                                         "source": "ms"}]       # la URL manda sobre el desplegable
    asked = _add(dlg, "nadie/NoExiste-GGUF", lambda qs, ex: "Q4_K_M")
    assert not asked and "no existe" in dlg.status.text()
    # ModelScope: repo inexistente con 200 y error en el JSON
    ms = root / "api/v1/models/nadie/Tampoco-GGUF/repo"
    ms.mkdir(parents=True)
    (ms / "files").write_text('{"Code": 10010205, "Message": "Model not found"}')
    asked = _add(dlg, "https://modelscope.cn/models/nadie/Tampoco-GGUF", lambda qs, ex: "Q4_K_M")
    assert not asked and "no existe" in dlg.status.text()
    assert len(dlg.cfg["custom_models"]) == 1


def test_elegir_otra_cuantizacion_si_no_hay_archivos(dialog):
    make, _root, _tmp = dialog
    dlg = make()
    # como en la 1.3: añadido con Q4_K_M a un repo que solo tiene otra
    dlg.cfg["custom_models"] = [{"repo": "org/Demo-GGUF", "pattern": "Q8_0", "source": "hf"}]
    dlg._fetch_remote_all()
    assert _wait(lambda: not dlg.fetching)
    e = [x for x in dlg._entries() if x.get("custom")][0]
    assert dlg._model_state(e)[0] == "missing"
    dlg._ask_quant = lambda repo, quants, exclude=(): quants[0][0]
    dlg._rechoose_quant(e)
    assert dlg.cfg["custom_models"][0]["pattern"] == "Q4_K_M"
    e = [x for x in dlg._entries() if x.get("custom")][0]
    assert dlg._model_state(e)[0] == "absent"
    dlg._remove_custom(e)
    assert dlg.cfg["custom_models"] == []


def test_elegir_en_fila_del_catalogo(dialog, monkeypatch):
    """Una fila del catálogo cuyo repo no tiene esa cuantización (p. ej. solo UD-…)."""
    import nm_downloads
    make, _root, _tmp = dialog
    monkeypatch.setattr(nm_downloads, "CATALOG", [dict(nm_downloads.CATALOG[0], pattern=r"Q8_0\.gguf$",
                                                       quant="Q8_0")])
    dlg = make()
    e = dlg._entries()[0]
    assert dlg._model_state(e)[0] == "missing"
    dlg._ask_quant = lambda repo, quants, exclude=(): quants[0][0]
    dlg._rechoose_quant(e)
    assert dlg.cfg["catalog_quant"] == {"demo": "Q4_K_M"}
    e = dlg._entries()[0]
    assert e["quant"] == "Q4_K_M" and dlg._model_state(e)[0] == "absent"


@pytest.fixture
def http_ok(monkeypatch):
    """El servidor de pruebas es http://: responder «sí» al aviso de conexión sin cifrar."""
    import nm_downloads
    asked = []
    monkeypatch.setattr(nm_downloads.QMessageBox, "question",
                        lambda *a, **k: asked.append(a) or nm_downloads.QMessageBox.Yes)
    return asked


def test_url_directa_con_y_sin_sha(dialog, http_ok):
    make, root, tmp = dialog
    dlg = make()
    (root / "web").mkdir()
    (root / "web" / "Creador-7B-Q4_K_M.gguf").write_bytes(GGUF)
    import nm_sources
    url = f"{nm_sources.HF_BASE}/web/Creador-7B-Q4_K_M.gguf"
    msg = _run(dlg, lambda: dlg.start_url_download(url, ""))
    assert http_ok                                        # se avisó de que no es https
    digest = hashlib.sha256(GGUF).hexdigest()
    assert digest in msg                                  # sin SHA: se calcula y se muestra
    dest = tmp / "models" / "Creador-7B-Q4_K_M" / "Creador-7B-Q4_K_M.gguf"
    assert dest.read_bytes() == GGUF
    dest.unlink()
    msg = _run(dlg, lambda: dlg.start_url_download(url, "0" * 64))
    assert "SHA-256 no coincide" in msg and not dest.exists()
    msg = _run(dlg, lambda: dlg.start_url_download(url, digest.upper()))
    assert "comprobado" in msg and dest.exists()


def test_url_que_no_es_gguf(dialog, http_ok):
    make, root, tmp = dialog
    dlg = make()
    (root / "web").mkdir()
    (root / "web" / "falso.gguf").write_bytes(b"<html>inicia sesion</html>")
    import nm_sources
    msg = _run(dlg, lambda: dlg.start_url_download(f"{nm_sources.HF_BASE}/web/falso.gguf"))
    assert "no es un modelo GGUF" in msg
    assert not list((tmp / "models").rglob("falso.gguf*"))
    dlg.start_url_download("ftp://x/y.gguf")
    assert "https://" in dlg.status.text()
    dlg.start_url_download("https://x/y.zip")
    assert ".gguf" in dlg.status.text()


def test_importar(dialog):
    make, _root, tmp = dialog
    dlg = make()
    usb = tmp / "usb"
    usb.mkdir()
    a = usb / "Mio-Q4_K_M.gguf"
    a.write_bytes(GGUF)
    (usb / "roto.gguf").write_bytes(b"nada")
    p1, p2 = usb / "Big-Q4_K_M-00001-of-00002.gguf", usb / "Big-Q4_K_M-00002-of-00002.gguf"
    p1.write_bytes(GGUF)
    p2.write_bytes(GGUF)

    dlg.start_import([usb / "roto.gguf"])
    assert "No son modelos GGUF" in dlg.status.text()
    dlg.start_import([p1])
    assert "partido en 2" in dlg.status.text()

    msg = _run(dlg, lambda: dlg.start_import([a, p1, p2]))
    assert "Importado" in msg and hashlib.sha256(GGUF).hexdigest() in msg
    imp = tmp / "models" / "importados"
    assert sorted(x.name for x in imp.iterdir()) == sorted([a.name, p1.name, p2.name])
    assert a.exists()                                      # se copia, el original se queda

    dlg.start_import([a])
    assert "Ya existe" in dlg.status.text()
    dlg.start_import([imp / a.name])
    assert "Ya están en la carpeta" in dlg.status.text()


def test_peticion_lleva_muestreo_y_razonamiento(qapp, sandbox, monkeypatch):
    import nm_assistant
    from nm_common import sampling_for
    from nm_filetools import FileTools
    sent = []

    def fake_post(self, body):
        sent.append(body)
        return {"choices": [{"message": {"content": "ok"}}]}
    monkeypatch.setattr(nm_assistant.AgentWorker, "_post", fake_post)
    for reasoning in (False, True):
        w = nm_assistant.AgentWorker("http://127.0.0.1:1/x", [{"role": "user", "content": "h"}],
                                     FileTools([str(sandbox)]), reasoning,
                                     sampling=sampling_for("Qwen3.5-4B.gguf", reasoning))
        monkeypatch.setattr(w, "_fetch_n_ctx", lambda: 16384)
        w.run()
    off, on = sent
    assert off["temperature"] == 0.7 and off["top_k"] == 20 and off["presence_penalty"] == 1.5
    assert off["chat_template_kwargs"] == {"enable_thinking": False}
    assert on["temperature"] == 0.6 and on["chat_template_kwargs"] == {"enable_thinking": True}
    # sin muestreo explícito: lo de la 1.2
    w = nm_assistant.AgentWorker("u", [], FileTools([str(sandbox)]), True)
    assert w.sampling == {"temperature": 0.6, "top_p": 0.95}
