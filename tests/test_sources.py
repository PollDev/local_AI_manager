"""Fuentes de descarga (nm_sources) y muestreo por modelo (nm_common). Sin Qt."""
import re

import pytest

import nm_sources as src
from nm_common import describe_sampling, is_gguf, model_family, sampling_for


# ------------------------------------------------------------- procedencia
@pytest.mark.parametrize("repo,creator,level", [
    ("Qwen/Qwen3-8B-GGUF", "Qwen", "oficial"),
    ("qwen/Qwen3-8B-GGUF", "Qwen", "oficial"),          # sin distinguir mayúsculas
    ("nvidia/NVIDIA-Nemotron-3-Nano-4B-GGUF", "nvidia", "oficial"),
    ("unsloth/Qwen3.5-9B-GGUF", "Qwen", "comunidad"),
    ("bartowski/nvidia_NVIDIA-Nemotron-Nano-9B-v2-GGUF", "nvidia", "comunidad"),
    ("ggml-org/Qwen3-4B-GGUF", "Qwen", "llama.cpp"),
    ("nvidia/algo", "Qwen", "comunidad"),               # otro creador no cuenta como oficial
    ("mistralai/Algo-GGUF", "", "oficial"),             # añadido a mano: lista de creadores
    ("alguien/Algo-GGUF", "", "comunidad"),
])
def test_trust(repo, creator, level):
    assert src.trust(repo, creator) == level


@pytest.mark.parametrize("text,expected", [
    ("Qwen/Qwen3-8B-GGUF", ("", "Qwen/Qwen3-8B-GGUF")),
    ("https://huggingface.co/Qwen/Qwen3-8B-GGUF/tree/main", ("hf", "Qwen/Qwen3-8B-GGUF")),
    ("https://hf.co/unsloth/Qwen3.5-4B-GGUF", ("hf", "unsloth/Qwen3.5-4B-GGUF")),
    ("https://www.modelscope.cn/models/Qwen/Qwen3-8B-GGUF/files", ("ms", "Qwen/Qwen3-8B-GGUF")),
    ("  Qwen/Qwen3-8B-GGUF/ ", ("", "Qwen/Qwen3-8B-GGUF")),
    ("solo-un-nombre", None),
    ("a/b/c", None),
    ("https://example.com/a/b", None),
])
def test_parse_repo(text, expected):
    assert src.parse_repo(text) == expected


# ------------------------------------------------------------- listados
def test_parse_hf():
    data = [{"type": "directory", "path": "Q8_0"},
            {"type": "file", "path": "m-Q4_K_M.gguf", "size": 133,
             "lfs": {"oid": "AB" * 32, "size": 5_000_000_000}},
            {"type": "file", "path": "README.md", "size": 10}]
    assert src.parse_files("hf", data) == [("m-Q4_K_M.gguf", 5_000_000_000, "ab" * 32),
                                           ("README.md", 10, "")]
    assert src.parse_files("hf", {"error": "x"}) is None


def test_parse_modelscope():
    data = {"Code": 200, "Data": {"Files": [
        {"Name": "Q8_0", "Path": "Q8_0", "Type": "tree", "Size": 0},
        {"Name": "m-Q4_K_M.gguf", "Path": "m-Q4_K_M.gguf", "Type": "blob",
         "Size": 2_500_000_000, "Sha256": "cd" * 32},
        {"Name": "README.md", "Path": "README.md", "Type": "blob", "Size": 9, "Sha256": ""},
        {"Name": "x.gguf", "Path": "sub/x.gguf", "Type": "blob", "Size": 5, "Sha256": "basura"},
    ]}}
    assert src.parse_files("ms", data) == [("m-Q4_K_M.gguf", 2_500_000_000, "cd" * 32),
                                           ("README.md", 9, ""), ("sub/x.gguf", 5, "")]
    assert src.parse_files("ms", data, "sub") == [("sub/x.gguf", 5, "")]
    assert src.parse_files("ms", {"Code": 10010205, "Message": "not found"}) is None
    assert src.parse_files("ms", []) is None


def test_urls(monkeypatch):
    monkeypatch.setattr(src, "HF_BASE", "http://hf")
    monkeypatch.setattr(src, "MS_BASE", "http://ms")
    assert src.files_api_url("hf", "a/b") == "http://hf/api/models/a/b/tree/main?recursive=true"
    assert src.files_api_url("hf", "a/b", "es/es_ES").endswith("/tree/main/es/es_ES?recursive=true")
    assert src.files_api_url("ms", "a/b") == \
        "http://ms/api/v1/models/a/b/repo/files?Revision=master&Recursive=true"
    assert src.file_url("hf", "a/b", "Q8_0/m 1.gguf") == "http://hf/a/b/resolve/main/Q8_0/m%201.gguf"
    assert src.file_url("ms", "a/b", "m.gguf") == "http://ms/models/a/b/resolve/master/m.gguf"


def test_hash_conflicts():
    a = [("m.gguf", 1, "aa"), ("n.gguf", 1, "bb"), ("o.gguf", 1, "")]
    b = [("dir/m.gguf", 1, "aa"), ("n.gguf", 1, "cc"), ("o.gguf", 1, "dd")]
    assert src.hash_conflicts(a, b) == ["n.gguf"]          # sin hash en un lado: no se compara


# ------------------------------------------------------------- URL directa
def test_url_filename_y_sha():
    assert src.url_filename("https://x.com/d/Modelo-Q4_K_M.gguf?download=true") == "Modelo-Q4_K_M.gguf"
    assert src.url_filename("https://x.com/d/m%20v2.gguf") == "m v2.gguf"
    assert src.url_filename("https://x.com/d/modelo.zip") == ""
    assert src.valid_sha256("") == ""
    assert src.valid_sha256(" SHA256:" + "AB" * 32) == "ab" * 32
    with pytest.raises(ValueError):
        src.valid_sha256("1234")


def test_patron_q4km_del_catalogo():
    pytest.importorskip("PySide6")
    from nm_downloads import Q4KM
    rx = re.compile(Q4KM, re.I)
    assert rx.search("Qwen3.5-9B-Q4_K_M.gguf")
    assert rx.search("Q4_K_M/Qwen3.6-35B-A3B-Q4_K_M-00001-of-00002.gguf")
    assert not rx.search("Qwen3.5-9B-UD-Q4_K_M.gguf")
    assert not rx.search("Qwen3.5-9B-UD-Q4_K_XL.gguf")
    assert not rx.search("Qwen3.5-9B-Q4_K_M.gguf.part")


def test_is_gguf(tmp_path):
    (tmp_path / "a.gguf").write_bytes(b"GGUF\x03\x00")
    (tmp_path / "b.gguf").write_bytes(b"<html>login</html>")
    assert is_gguf(tmp_path / "a.gguf")
    assert not is_gguf(tmp_path / "b.gguf") and not is_gguf(tmp_path / "no-existe.gguf")


# ------------------------------------------------------------- muestreo
def test_familia():
    assert model_family("/m/unsloth/Qwen3.5-9B-Q4_K_M.gguf") == "qwen"
    assert model_family("/m/nvidia_NVIDIA-Nemotron-Nano-9B-v2-Q4_K_M.gguf") == "nemotron"
    assert model_family("/m/gemma.gguf") == ""


def test_muestreo_por_modelo():
    nemo = sampling_for("x/Nemotron-Nano.gguf", True)
    assert nemo == {"temperature": 0.6, "top_p": 0.95}       # lo de siempre
    assert sampling_for("x/desconocido.gguf", False) == nemo
    q = sampling_for("x/Qwen3.5-4B-Q4_K_M.gguf", False)
    assert q == {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0,
                 "presence_penalty": 1.5}
    assert sampling_for("x/Qwen3.5-4B.gguf", True)["presence_penalty"] == 0.0


def test_args_extra_mandan():
    q = sampling_for("Qwen3.5-4B.gguf", False, ["--temp", "0.2", "--top-k=40", "-fa", "on"])
    assert "temperature" not in q and "top_k" not in q and q["top_p"] == 0.8
    txt = describe_sampling("Qwen3.5-4B.gguf", False, ["--temp", "0.2"])
    assert txt.startswith("Qwen (sin razonar)") and "temp" not in txt.split(":")[1].split("·")[0]
    allx = sampling_for("Nemotron.gguf", True, ["--temp", "1", "--top-p", "1"])
    assert allx == {} and "los de Args extra" in describe_sampling("Nemotron.gguf", True,
                                                                     ["--temp", "1", "--top-p", "1"])


# ------------------------------------------------------------- cuantizaciones
@pytest.mark.parametrize("name,quant", [
    ("gemma-4-e4b-it-qat-q4_0.gguf", "Q4_0"),
    ("Ministral-3-8B-Instruct-2512-Q4_K_M.gguf", "Q4_K_M"),
    ("Qwen3.5-9B-UD-Q4_K_XL.gguf", "UD-Q4_K_XL"),
    ("Q8_0/M-Q8_0-00001-of-00002.gguf", "Q8_0"),
    ("mradermacher.IQ4_XS.gguf", "IQ4_XS"),
    ("gpt-oss-20b-mxfp4.gguf", "MXFP4"),
    ("M-BF16.gguf", "BF16"),
    ("Qwen3-4B-Q4_K_M.gguf", "Q4_K_M"),            # el «4B» no se confunde con la cuantización
    ("modelo.gguf", "modelo"),                      # sin etiqueta: el nombre
])
def test_quant_of_y_patron(name, quant):
    assert src.quant_of(name) == quant
    assert re.search(src.quant_pattern(quant), name, re.I)


def test_patron_no_mezcla_variantes():
    p = src.quant_pattern("Q4_K_M")
    assert not re.search(p, "a-UD-Q4_K_M.gguf", re.I) and re.search(p, "a-Q4_K_M.gguf", re.I)
    assert not re.search(p, "a-Q4_K_M.gguf.part", re.I)
    assert re.search(src.quant_pattern("UD-Q4_K_M"), "a-UD-Q4_K_M.gguf", re.I)
    assert not re.search(src.quant_pattern("modelo"), "otro-modelo.gguf", re.I)


def test_list_quants():
    files = [("a-Q4_K_M.gguf", 5, ""), ("a-UD-Q4_K_M.gguf", 6, ""),
             ("Q8_0/a-Q8_0-00001-of-00002.gguf", 5, ""), ("Q8_0/a-Q8_0-00002-of-00002.gguf", 5, ""),
             ("mmproj-F16.gguf", 1, ""), ("README.md", 1, "")]
    assert src.list_quants(files) == [("Q4_K_M", 5, 1), ("UD-Q4_K_M", 6, 1), ("Q8_0", 10, 2)]


def test_preseleccion():
    pytest.importorskip("PySide6")
    from nm_downloads import preselect
    gb = 1024 ** 3
    qs = [("Q3_K_M", 3 * gb, 1), ("Q4_K_M", 4 * gb, 1), ("Q8_0", 8 * gb, 1)]
    assert preselect(qs, 6 * gb) == 1                       # Q4_K_M si existe
    qs2 = [("Q4_0", 4 * gb, 1), ("Q6_K", 5 * gb, 1), ("Q8_0", 8 * gb, 1)]
    assert preselect(qs2, 8 * gb) == 1                      # la mayor que cabe (8 GB * 0.85)
    assert preselect(qs2, 2 * gb) == 0                      # no cabe ninguna: la más pequeña
    assert preselect(qs2, 0) == 0                           # sin GPU detectada
    assert preselect(qs, 6 * gb, exclude={"Q4_K_M"}) == 0   # ya añadida: otra
    assert preselect(qs, 6 * gb, exclude={"Q3_K_M", "Q4_K_M", "Q8_0"}) is None
