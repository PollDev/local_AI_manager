"""Versión de la app y tools/release.sh (en un repositorio git temporal)."""
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="sin git")


def test_version_de_la_app():
    import nm_common
    v = (ROOT / "VERSION").read_text().strip()
    assert nm_common.APP_VERSION == v and nm_common.USER_AGENT == f"nemotron-manager/{v}".encode()
    out = subprocess.run([sys.executable, str(ROOT / "nemotron_manager.py"), "--version"],
                         capture_output=True, text=True, timeout=60,
                         env={"QT_QPA_PLATFORM": "offscreen", "PATH": "/usr/bin:/bin",
                              "HOME": str(Path.home())})
    assert out.stdout.strip() == f"Nemotron Manager {v}"


def test_version_sin_archivo(tmp_path, monkeypatch):
    import nm_common
    fake = tmp_path / "nm_common.py"
    fake.write_text("")
    monkeypatch.setattr(nm_common, "__file__", str(fake))
    assert nm_common.read_version() == "dev"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    (r / "tools").mkdir(parents=True)
    shutil.copy(ROOT / "tools" / "release.sh", r / "tools" / "release.sh")
    shutil.copy(ROOT / ".gitattributes", r / ".gitattributes")
    (r / "VERSION").write_text("2.0\n")
    (r / "CHANGELOG.md").write_text("# Cambios\n\n### 2.0\n- algo\n")
    (r / "install.sh").write_text("echo hola\n")
    (r / ".gitignore").write_text("dist/\n")
    (r / "docs" / "tools").mkdir(parents=True)              # como blender_docs/…/tools/
    (r / "docs" / "tools" / "x.rst").write_text("x\n")
    _git(tmp_path, "init", "-q", "-b", "main", str(r))
    _git(r, "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    _git(r, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    return r


def _release(repo, *args):
    return subprocess.run(["bash", str(repo / "tools" / "release.sh"), "--no-tests", *args],
                          capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(repo),
                               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def test_release_con_etiqueta(repo):
    r = _release(repo, "--tag")
    assert r.returncode == 0, r.stderr
    assert _git(repo, "tag").stdout.split() == ["v2.0"]
    z = zipfile.ZipFile(repo / "dist" / "nemotron_installer_2_0.zip")
    names = z.namelist()
    assert "nemotron_installer/VERSION" in names and "nemotron_installer/install.sh" in names
    assert not any(n.startswith("nemotron_installer/tools/") or n.endswith(".gitignore")
                   or n.endswith(".gitattributes") for n in names)
    assert "nemotron_installer/docs/tools/x.rst" in names       # solo se excluye /tools/
    r = _release(repo, "--tag")                       # la misma versión otra vez
    assert r.returncode == 1 and "ya existe" in r.stderr


def test_release_de_prueba_sin_etiqueta(repo):
    r = _release(repo)
    assert r.returncode == 0, r.stderr
    assert not _git(repo, "tag").stdout.strip()
    assert len(list((repo / "dist").glob("nemotron_installer_2_0_*.zip"))) == 1


def test_release_rechaza(repo):
    (repo / "install.sh").write_text("echo cambiado\n")
    r = _release(repo, "--tag")
    assert r.returncode == 1 and "sin confirmar" in r.stderr
    _git(repo, "checkout", "install.sh")
    (repo / "VERSION").write_text("2.1\n")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "2.1")
    r = _release(repo, "--tag")
    assert r.returncode == 1 and "### 2.1" in r.stderr
    (repo / "VERSION").write_text("dos\n")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "mal")
    assert "VERSION no válida" in _release(repo).stderr
