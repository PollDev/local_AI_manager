"""
Blender: cliente del puente (extensión Local AI Bridge), buscar / abrir Blender e
instalar la extensión. Sin Qt.

La clave del puente se genera aquí y se guarda en
~/.config/local-ai-manager/blender_bridge.json (permisos 600); la extensión la lee al
arrancar. Solo se conecta a 127.0.0.1.
"""
import glob
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import zipfile
from pathlib import Path

import nm_sandbox
from nm_common import CONFIG_PATH, DATA_DIR

BRIDGE_CONFIG = CONFIG_PATH.parent / "blender_bridge.json"
BRIDGE_SRC = Path(__file__).resolve().parent / "blender_bridge"
EXTENSION_ZIP = DATA_DIR / "local_ai_bridge.zip"
DEFAULT_PORT = 27560
QUERY_TIMEOUT = 30
RUN_TIMEOUT = 600
MAX_SCRIPT = 200_000


class BlenderError(Exception):
    pass


class BlenderOffline(BlenderError):
    pass


class BlenderTimeout(BlenderError):
    """El puente no ha contestado a tiempo a run_script / run_operator."""


# Blender aislados abiertos desde esta app (para cerrarlos si un script se queda colgado)
_SANDBOXED: list[subprocess.Popen] = []


def _descendants(pid: int, proc: Path = Path("/proc")) -> list[int]:
    """PID de todos los descendientes de pid (bwrap → Blender…), de los nietos al hijo."""
    children: dict[int, list[int]] = {}
    for d in proc.iterdir():
        if not d.name.isdigit():
            continue
        try:
            stat = (d / "stat").read_text()
        except OSError:
            continue
        try:
            ppid = int(stat.rsplit(")", 1)[1].split()[1])
        except (IndexError, ValueError):
            continue
        children.setdefault(ppid, []).append(int(d.name))
    out, todo = [], [pid]
    while todo:
        for c in children.get(todo.pop(), []):
            out.append(c)
            todo.append(c)
    return out[::-1]


def kill_sandboxed() -> int:
    """Cierra a la fuerza los Blender aislados que abrió esta app (con todo lo que tengan
    dentro). Es el último recurso cuando un script autónomo no se deja interrumpir.
    Devuelve cuántos ha cerrado."""
    n = 0
    for p in list(_SANDBOXED):
        if p.poll() is not None:
            _SANDBOXED.remove(p)
            continue
        for pid in _descendants(p.pid) + [p.pid]:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            continue
        _SANDBOXED.remove(p)
        n += 1
    return n


def bridge_config(create: bool = True) -> dict | None:
    """{'port', 'token'}; lo crea con una clave nueva si no existe."""
    try:
        cfg = json.loads(BRIDGE_CONFIG.read_text(encoding="utf-8"))
        if isinstance(cfg.get("token"), str) and len(cfg["token"]) >= 16:
            return {"port": int(cfg.get("port", DEFAULT_PORT)), "token": cfg["token"],
                    "socket": str(nm_sandbox.socket_path())}
    except (OSError, ValueError, TypeError):
        pass
    if not create:
        return None
    cfg = {"port": DEFAULT_PORT, "token": secrets.token_urlsafe(32)}
    BRIDGE_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(BRIDGE_CONFIG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    os.chmod(BRIDGE_CONFIG, 0o600)
    return dict(cfg, socket=str(nm_sandbox.socket_path()))


class BlenderClient:
    """Una conexión por petición: JSON de una línea de ida y otra de vuelta."""

    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or bridge_config()

    def _connect(self):
        """El socket de archivo si hay un Blender aislado escuchando; si no, TCP."""
        sp = self.cfg.get("socket")
        if sp and os.path.exists(sp):
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(3)
            try:
                s.connect(sp)
                return s
            except OSError:
                s.close()
        return socket.create_connection(("127.0.0.1", self.cfg["port"]), timeout=3)

    def call(self, cmd: str, timeout: float = QUERY_TIMEOUT, **args):
        req = json.dumps({"token": self.cfg["token"], "cmd": cmd, "args": args}).encode() + b"\n"
        try:
            with self._connect() as s:
                s.settimeout(timeout)
                s.sendall(req)
                buf = b""
                while b"\n" not in buf:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
        except (ConnectionRefusedError, socket.timeout, OSError) as e:
            if isinstance(e, socket.timeout) and cmd in ("run_script", "run_operator"):
                raise BlenderTimeout("Blender no ha terminado a tiempo (¿sigue ejecutando?).") from None
            raise BlenderOffline(
                "Blender no está abierto o el puente no está conectado: pulsa «Abrir Blender» "
                "en el asistente, o «Conectar» en la pestaña Local AI de la vista 3D.") from None
        try:
            res = json.loads(buf.split(b"\n", 1)[0])
        except ValueError:
            raise BlenderOffline("Respuesta no válida del puente de Blender.") from None
        if not res.get("ok"):
            raise BlenderError(res.get("error") or "Error desconocido en Blender.")
        return res.get("result")

    def online(self) -> dict | None:
        try:
            return self.call("ping", timeout=3)
        except BlenderError:
            return None


# ---------------------------------------------------------------- Blender local
def find_blender(manual: str = "") -> list[str] | None:
    """Orden para lanzar Blender: la ruta manual, el PATH, snap, flatpak o ~/blender*/."""
    if manual:
        p = os.path.expanduser(manual)
        return [p] if os.path.isfile(p) and os.access(p, os.X_OK) else None
    found = shutil.which("blender")
    if found:
        return [found]
    for p in ("/snap/bin/blender", "/usr/bin/blender", "/usr/local/bin/blender"):
        if os.access(p, os.X_OK):
            return [p]
    home = str(Path.home())
    cands = [p for pat in (f"{home}/blender*/blender", f"{home}/Applications/blender*/blender",
                           f"{home}/apps/blender*/blender", "/opt/blender*/blender")
             for p in glob.glob(pat) if os.access(p, os.X_OK)]
    if cands:
        return [sorted(cands, key=_version_key)[-1]]
    if shutil.which("flatpak"):
        r = subprocess.run(["flatpak", "info", "org.blender.Blender"], capture_output=True)
        if r.returncode == 0:
            return ["flatpak", "run", "org.blender.Blender"]
    return None


def _version_key(path: str):
    import re
    nums = re.findall(r"\d+", Path(path).parent.name)
    return [int(n) for n in nums] or [0]


def build_extension_zip(dest: Path | None = None) -> Path:
    dest = dest or EXTENSION_ZIP
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("blender_manifest.toml", "__init__.py"):
            z.write(BRIDGE_SRC / name, name)
    return dest


ADDON_NAME = "local_ai_bridge"
LEGACY_ADDON_NAMES = ("nemotron_bridge",)      # el puente se llamaba así hasta la 1.11
BRIDGE_NAMES = (ADDON_NAME, *LEGACY_ADDON_NAMES)
EXT_MODULE = "bl_ext.user_default." + ADDON_NAME
BL_INFO = """bl_info = {
    "name": "Local AI Bridge",
    "author": "Poll",
    "version": (1, 2, 0),
    "blender": (4, 2, 0),
    "location": "Vista 3D > Barra lateral > Local AI",
    "description": "Conecta Blender con el asistente de Local AI Manager",
    "category": "System",
}

"""

# Se ejecutan DENTRO de Blender (blender -b --python …), con las preferencias del usuario.
_INFO_SCRIPT = r"""
import bpy, json
NAMES = ("local_ai_bridge", "nemotron_bridge")
p = bpy.context.preferences
out = {
    "version": bpy.app.version_string,
    "binary": bpy.app.binary_path,
    "script_dirs": [{"name": d.name, "path": bpy.path.abspath(d.directory)}
                    for d in p.filepaths.script_directories if d.directory],
    "user_scripts": bpy.utils.user_resource("SCRIPTS"),
    "user_default": next((r.directory for r in p.extensions.repos
                          if r.module == "user_default"), ""),
    "enabled": [a.module for a in p.addons if a.module.split(".")[-1] in NAMES],
}
print("NMJSON:" + json.dumps(out))
"""

_ENABLE_SCRIPT = r"""
import bpy, addon_utils, json, sys
NAMES = ("local_ai_bridge", "nemotron_bridge")     # el nombre de antes también se retira
target = sys.argv[sys.argv.index("--") + 1]
p = bpy.context.preferences
res = {"disabled": [], "enabled": False, "error": None}
try:
    for a in list(p.addons):
        if a.module.split(".")[-1] in NAMES and a.module != target:
            try:
                bpy.ops.preferences.addon_disable(module=a.module)
            except Exception:
                p.addons.remove(a)                   # sus archivos ya no están
            res["disabled"].append(a.module)
    if target == "local_ai_bridge":
        bpy.utils.refresh_script_paths()
        addon_utils.modules(refresh=True)
    if target not in p.addons:
        bpy.ops.preferences.addon_enable(module=target)
    res["enabled"] = target in p.addons
    bpy.ops.wm.save_userpref()
except Exception as e:
    res["error"] = f"{type(e).__name__}: {e}"
print("NMJSON:" + json.dumps(res))
"""


def _run_in_blender(cmd: list[str], script: str, *args: str, timeout: int = 180) -> dict:
    """Ejecuta un script en Blender sin interfaz y devuelve el JSON que imprime."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = DATA_DIR / "_blender_task.py"
    path.write_text(script, encoding="utf-8")
    try:
        r = subprocess.run([*cmd, "-b", "--python-exit-code", "1", "--python", str(path),
                            "--", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        raise BlenderError(f"No se pudo ejecutar Blender: {e}") from None
    finally:
        path.unlink(missing_ok=True)
    for line in reversed(r.stdout.splitlines()):
        if line.startswith("NMJSON:"):
            return json.loads(line[7:])
    raise BlenderError("Blender no devolvió nada:\n" + (r.stdout + r.stderr).strip()[-800:])


def blender_info(cmd: list[str]) -> dict:
    """Versión, directorios de scripts y repositorio de extensiones del Blender del usuario."""
    return _run_in_blender(cmd, _INFO_SCRIPT)


def install_targets(info: dict) -> list[dict]:
    """Destinos posibles: cada directorio de scripts (como addon) y las extensiones de usuario."""
    out = []
    for d in info.get("script_dirs", []):
        out.append({"kind": "addon", "name": d["name"] or Path(d["path"]).name,
                    "dir": str(Path(d["path"]) / "addons" / ADDON_NAME)})
    if info.get("user_default"):
        out.append({"kind": "extension", "name": "Extensiones de usuario (User Default)",
                    "dir": str(Path(info["user_default"]) / ADDON_NAME)})
    out.append({"kind": "addon", "name": "Scripts de usuario de Blender",
                "dir": str(Path(info["user_scripts"]) / "addons" / ADDON_NAME)})
    return out


def copy_addon(dest: Path):
    """Copia el puente como addon clásico (con bl_info) en <scripts>/addons/local_ai_bridge."""
    dest.mkdir(parents=True, exist_ok=True)
    src = (BRIDGE_SRC / "__init__.py").read_text(encoding="utf-8")
    (dest / "__init__.py").write_text(BL_INFO + src, encoding="utf-8")
    shutil.rmtree(dest / "__pycache__", ignore_errors=True)


def _old_copies(info: dict, keep: Path) -> list[Path]:
    """Otras instalaciones del puente, también con el nombre de antes (nemotron_bridge),
    para que no choquen con la nueva."""
    cands = []
    for t in install_targets(info):
        d = Path(t["dir"])
        cands += [d.with_name(n) for n in BRIDGE_NAMES]
    return [p for p in dict.fromkeys(cands) if p != keep and p.is_dir()
            and (p / "__init__.py").is_file()]


def blender_running() -> bool:
    try:
        return subprocess.run(["pgrep", "-x", "blender"], capture_output=True).returncode == 0
    except OSError:
        return False


def install_bridge(cmd: list[str], info: dict, target: dict) -> str:
    """Instala el puente en `target` (de install_targets), lo activa en las preferencias
    y quita las copias antiguas. Devuelve un resumen; lanza BlenderError si falla."""
    bridge_config()
    dest = Path(target["dir"])
    if target["kind"] == "addon":
        copy_addon(dest)
        module = ADDON_NAME
    else:
        zp = build_extension_zip()
        try:
            r = subprocess.run([*cmd, "--command", "extension", "install-file",
                                "-r", "user_default", "-e", str(zp)],
                               capture_output=True, text=True, timeout=180)
        except (OSError, subprocess.SubprocessError) as e:
            raise BlenderError(f"No se pudo ejecutar Blender: {e}") from None
        if r.returncode != 0:
            raise BlenderError("Blender no pudo instalar la extensión:\n"
                               + (r.stdout + r.stderr).strip()[-800:])
        module = EXT_MODULE
    removed = []
    for old in _old_copies(info, dest):
        shutil.rmtree(old, ignore_errors=True)
        removed.append(str(old))
    res = _run_in_blender(cmd, _ENABLE_SCRIPT, module)
    if res.get("error") or not res.get("enabled"):
        raise BlenderError(f"Copiado en {dest}, pero Blender no pudo activarlo: "
                           f"{res.get('error') or 'motivo desconocido'}")
    lines = [f"Instalado en {dest}", f"Activado en Blender {info.get('version', '')} "
             f"({info.get('binary') or ' '.join(cmd)}) y guardado en sus preferencias."]
    if removed:
        lines.append("Quitadas copias antiguas: " + ", ".join(removed))
    return "\n".join(lines)


INSPECT_QUERIES = ("file", "scene", "armature", "mesh", "api", "drivers", "weights", "actions")


def inspect_blend(cmd: list[str], blend: str, query: str, args: dict | None = None,
                  timeout: int = 180, sandbox_ro: list | None = None) -> dict:
    """Consulta de solo lectura sobre un .blend, en un Blender sin interfaz:
    blender -b archivo.blend --command local_ai_bridge <consulta> '<json>'.
    Necesita el puente instalado y activado (lo registra al cargar)."""
    if query not in INSPECT_QUERIES:
        raise BlenderError(f"Consulta no válida: {query!r}")
    tail = ["--command", ADDON_NAME, query, json.dumps(args or {})]
    try:
        full = (nm_sandbox.inspect_cmd(cmd, str(blend), sandbox_ro, tail)
                if sandbox_ro is not None else [*cmd, "-b", str(blend), *tail])
    except RuntimeError as e:
        raise BlenderError(str(e)) from None
    try:
        r = subprocess.run(full, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise BlenderError("Blender tardó demasiado en abrir el archivo.") from None
    except OSError as e:
        raise BlenderError(f"No se pudo ejecutar Blender: {e}") from None
    for line in reversed(r.stdout.splitlines()):
        if line.startswith("NMJSON:"):
            res = json.loads(line[7:])
            if not res.get("ok"):
                raise BlenderError(res.get("error") or "Error en Blender.")
            return res["result"]
    out = (r.stdout + r.stderr).strip()
    if "local_ai_bridge" in out and ("not found" in out.lower() or "unknown" in out.lower()):
        raise BlenderError("El puente no está instalado o activado en este Blender: pulsa "
                           "«Instalar en Blender» en el asistente.")
    raise BlenderError("Blender no devolvió nada:\n" + out[-600:])


def launch_blender(cmd: list[str], blend: str | None = None,
                   sandbox: dict | None = None) -> subprocess.Popen:
    """Abre Blender; con sandbox={'rw_dirs': […], 'ro_dirs': […]} lo abre aislado."""
    bridge_config()
    if sandbox is not None:
        try:
            args = nm_sandbox.build_cmd(cmd, blend=blend, rw_dirs=sandbox.get("rw_dirs", ()),
                                        ro_dirs=sandbox.get("ro_dirs", ()))
        except RuntimeError as e:
            raise BlenderError(str(e)) from None
    else:
        args = [*cmd] + ([blend] if blend else [])
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    if sandbox is not None:
        _SANDBOXED[:] = [p for p in _SANDBOXED if p.poll() is None] + [proc]
    return proc
