"""
Blender aislado con bubblewrap (bwrap), el mismo mecanismo que usa Flatpak. Sin Qt.

Dentro del sandbox Blender ve:
- el sistema (/usr, /etc, /opt…) en solo lectura;
- su propia carpeta de instalación, ~/.config/blender y los directorios de scripts en
  solo lectura (nada puede activar la autoejecución de scripts ni tocar tus addons);
- con escritura, solo las carpetas que se le den (las permitidas del asistente), la de
  puntos de restauración y la carpeta compartida con Local AI Manager (socket y capturas);
- su propio /tmp, sin red, sin ver otros procesos; la GPU y la pantalla (X11/Wayland).

Límite conocido: con X11, cualquier ventana puede leer o enviar pulsaciones a las demás.
"""
import glob
import os
import shutil
import subprocess
from pathlib import Path

from nm_common import CONFIG_PATH, DATA_DIR

CHECKPOINT_DIR = DATA_DIR / "blender_checkpoints"

APPARMOR_HELP = """En Linux Mint 22 / Ubuntu 24.04, AppArmor impide a bwrap crear el sandbox sin
un perfil. Se arregla una vez (no hace falta reiniciar):

  sudo apt install bubblewrap apparmor-profiles apparmor-utils
  sudo install -m 0644 /usr/share/apparmor/extra-profiles/bwrap-userns-restrict /etc/apparmor.d/
  sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict"""


def runtime_dir() -> Path:
    """Carpeta privada compartida con el sandbox (socket del puente y capturas)."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    d = Path(base) / "local-ai-manager" if base and os.path.isdir(base) else DATA_DIR / "run"
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def socket_path() -> Path:
    return runtime_dir() / "bridge.sock"


def bwrap() -> str | None:
    return shutil.which("bwrap")


def check() -> tuple[bool, str]:
    """¿Se puede crear un sandbox ahora? (bwrap instalado y permitido por AppArmor)."""
    exe = bwrap()
    if not exe:
        return False, "Falta bubblewrap.\n\n" + APPARMOR_HELP
    try:
        r = subprocess.run([exe, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
                            "--unshare-net", "--unshare-pid", "--new-session", "true"],
                           capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"No se pudo ejecutar bwrap: {e}"
    if r.returncode == 0:
        return True, "bwrap funciona"
    err = (r.stderr or r.stdout).strip()
    if any(k in err for k in ("Permission denied", "uid map", "Operation not permitted",
                              "RTM_NEWADDR")):
        return False, f"bwrap no puede crear el sandbox ({err}).\n\n" + APPARMOR_HELP
    return False, f"bwrap falló: {err}"


def _blender_dir(exe: str) -> Path:
    return Path(os.path.realpath(exe)).parent


# Variables de entorno que Blender aislado conserva (todas las demás se quitan): idioma,
# pantalla, GPU y las de Blender. Fuera quedan claves y tokens (GITHUB_TOKEN, *_API_KEY…),
# sockets de la sesión (D-Bus, SSH, GPG, llavero) y lo que cambia qué código se carga
# (LD_PRELOAD, LD_LIBRARY_PATH, PYTHONPATH…).
ENV_KEEP = {"PATH", "LANG", "LANGUAGE", "TZ", "TERM", "USER", "LOGNAME", "DISPLAY",
            "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP",
            "XDG_SESSION_DESKTOP", "DESKTOP_SESSION", "CUDA_VISIBLE_DEVICES", "DRI_PRIME",
            "OCIO"}
ENV_KEEP_PREFIXES = ("LC_", "BLENDER_", "__NV_", "__GLX_", "__GL_", "__VK_", "VK_",
                     "MESA_", "NVIDIA_")
ENV_SET_HERE = {"HOME", "XAUTHORITY", "LOCAL_AI_SANDBOX", "LOCAL_AI_BRIDGE_SOCKET",
                "LOCAL_AI_SHARE_DIR"}


def env_to_drop(environ) -> list[str]:
    """Variables del entorno actual que no deben llegar a Blender aislado."""
    return sorted(k for k in environ if k not in ENV_KEEP and k not in ENV_SET_HERE
                  and not k.startswith(ENV_KEEP_PREFIXES))


def build_cmd(blender_cmd: list[str], *, rw_dirs=(), ro_dirs=(), blend: str | None = None,
              gui: bool = True, extra_args: list[str] | None = None) -> list[str]:
    """Orden completa para lanzar Blender dentro del sandbox."""
    exe = bwrap()
    if not exe:
        raise RuntimeError("Falta bubblewrap (bwrap).")
    if not blender_cmd or blender_cmd[0] == "flatpak":
        raise RuntimeError("El Blender de Flatpak ya va en su propio sandbox; el aislamiento "
                           "de Local AI Manager es para un Blender normal o portable.")
    blender = os.path.realpath(blender_cmd[0])
    home = Path.home()
    rt = runtime_dir()
    a = [exe, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
         "--tmpfs", "/tmp", "--tmpfs", "/run"]
    for hide in ("/home", "/root", "/media", "/mnt", "/srv"):
        if os.path.isdir(hide):
            a += ["--tmpfs", hide]
    if str(home).startswith(("/var/", "/opt/")):      # HOME fuera de /home
        a += ["--tmpfs", str(home)]
    a += ["--dir", str(home)]
    # GPU (con --dev-bind: con --bind normal el driver de NVIDIA no tiene permisos)
    for dev in sorted(set(glob.glob("/dev/nvidia*") + ["/dev/dri"])):
        a += ["--dev-bind-try", dev, dev]
    # Blender, su configuración y la clave del puente: solo lectura
    ro = [str(_blender_dir(blender))] + [str(p) for p in ro_dirs]
    cfg_blender = home / ".config" / "blender"
    if cfg_blender.is_dir():
        ro.append(str(cfg_blender))
    for d in dict.fromkeys(ro):
        a += ["--ro-bind-try", d, d]
    given = Path(blender_cmd[0]).expanduser()
    inside = any(str(given).startswith(d.rstrip("/") + "/") for d in ro)
    if str(given) != blender and str(given.parent) != str(Path(blender).parent) and not inside:
        a += ["--symlink", blender, str(given)]       # p. ej. un enlace «blenderCurrent»
    bridge_cfg = CONFIG_PATH.parent / "blender_bridge.json"
    if bridge_cfg.exists():
        a += ["--ro-bind", str(bridge_cfg), str(bridge_cfg)]
    # escritura: carpetas de trabajo, puntos de restauración, carpeta compartida
    CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    rw = [str(p) for p in rw_dirs] + [str(CHECKPOINT_DIR), str(rt)]
    for d in dict.fromkeys(rw):
        if os.path.isdir(d):
            a += ["--bind", d, d]
    if gui:
        if os.path.isdir("/tmp/.X11-unix"):
            a += ["--ro-bind", "/tmp/.X11-unix", "/tmp/.X11-unix"]
        xauth = os.environ.get("XAUTHORITY") or str(home / ".Xauthority")
        if os.path.isfile(xauth):
            a += ["--ro-bind", xauth, xauth, "--setenv", "XAUTHORITY", xauth]
        wl = os.environ.get("WAYLAND_DISPLAY")
        xdg = os.environ.get("XDG_RUNTIME_DIR")
        if wl and xdg and os.path.exists(os.path.join(xdg, wl)):
            sock = os.path.join(xdg, wl)
            a += ["--ro-bind", sock, sock]
    a += ["--unshare-net", "--unshare-pid", "--unshare-uts", "--hostname", "blender-aislado",
          "--new-session",
          "--setenv", "LOCAL_AI_SANDBOX", "1",
          "--setenv", "LOCAL_AI_BRIDGE_SOCKET", str(socket_path()),
          "--setenv", "LOCAL_AI_SHARE_DIR", str(rt),
          "--setenv", "HOME", str(home)]
    for var in env_to_drop(os.environ):
        a += ["--unsetenv", var]
    work = next((d for d in rw_dirs if os.path.isdir(d)), str(home))
    a += ["--chdir", str(work), "--", blender]
    a += list(blender_cmd[1:]) + ([blend] if blend else []) + list(extra_args or [])
    return a


def inspect_cmd(blender_cmd: list[str], blend: str, ro_dirs=(), extra_args=()) -> list[str]:
    """Sandbox más cerrado para consultar un .blend en segundo plano: sin pantalla, sin
    GPU, sin escribir en ningún sitio y solo ese archivo a la vista."""
    full = build_cmd(blender_cmd, rw_dirs=(), ro_dirs=ro_dirs, gui=False)
    sep = full.index("--")
    head = [x for x in full[:sep]]
    # quitar GPU y la carpeta compartida (escritura) de este sandbox
    out, i = [], 0
    while i < len(head):
        if head[i] == "--dev-bind-try":
            i += 3
            continue
        if head[i] == "--bind":                       # ninguna carpeta con escritura
            i += 3
            continue
        out.append(head[i])
        i += 1
    blend = os.path.realpath(blend)
    out += ["--ro-bind", blend, blend, "--", full[sep + 1], "-b", blend]
    return out + list(extra_args)
