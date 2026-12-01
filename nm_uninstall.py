"""
Ayudas de `install.sh --uninstall` que necesitan Python: quitar el puente de Blender
(de las preferencias y sus archivos), los atajos de Cinnamon que lanzan la app y el
registro de la extensión en los navegadores; y decir qué paquetes de sistema se pueden
quitar (los que instaló el instalador y los que usa la app). Sin Qt.

Se usa desde el instalador con el Python del sistema (el entorno virtual se borra
después), así que solo depende de la biblioteca estándar y de nm_common / nm_blender.

    python3 -I -c 'import sys; sys.path.insert(0, "<app>"); import nm_uninstall as u;
                   sys.exit(u.main(sys.argv[1:]))' bridge-list
"""
import ast
import glob
import os
import shutil
import subprocess
import sys
from pathlib import Path

import nm_blender
from nm_common import expand, load_config

LAUNCHERS = ("local-ai-manager", "nemotron-manager")   # el nombre de antes también
KB_PATH = "/org/cinnamon/desktop/keybindings/"

# Dentro de Blender: desactiva el puente (con cualquiera de sus nombres) y guarda.
_DISABLE_SCRIPT = r"""
import bpy, json
# NM_UNINSTALL
NAMES = ("local_ai_bridge", "nemotron_bridge")
p = bpy.context.preferences
res = {"disabled": [], "error": None}
try:
    for a in list(p.addons):
        if a.module.split(".")[-1] in NAMES:
            try:
                bpy.ops.preferences.addon_disable(module=a.module)
            except Exception:
                p.addons.remove(a)
            res["disabled"].append(a.module)
    if res["disabled"]:
        bpy.ops.wm.save_userpref()
except Exception as e:
    res["error"] = f"{type(e).__name__}: {e}"
print("NMJSON:" + json.dumps(res))
"""


# ------------------------------------------------------------------ Blender
def _blender_cmd() -> list[str] | None:
    manual = (load_config().get("blender") or {}).get("path", "")
    return nm_blender.find_blender(manual)


def _default_copies() -> list[Path]:
    """Copias del puente en los sitios de siempre (sin preguntar a Blender)."""
    home = str(Path.home())
    bases = [f"{home}/.config/blender/*",
             f"{home}/.var/app/org.blender.Blender/config/blender/*"]
    out = []
    for b in bases:
        for n in nm_blender.BRIDGE_NAMES:
            out += glob.glob(f"{b}/scripts/addons/{n}")
            out += glob.glob(f"{b}/extensions/user_default/{n}")
    return [Path(p) for p in out]


def bridge_copies(info: dict | None) -> list[Path]:
    """Todas las copias instaladas del puente: las de los destinos que conoce Blender
    (tus directorios de scripts, extensiones y scripts de usuario) y las de siempre."""
    cands = []
    if info:
        for t in nm_blender.install_targets(info):
            d = Path(t["dir"])
            cands += [d.with_name(n) for n in nm_blender.BRIDGE_NAMES]
    cands += _default_copies()
    return [p for p in dict.fromkeys(cands) if p.is_dir() and (p / "__init__.py").is_file()]


def bridge_state() -> dict:
    """{cmd, info, copies, enabled, error}: lo que hay del puente en este equipo."""
    cmd, info, error = _blender_cmd(), None, ""
    if cmd:
        try:
            info = nm_blender.blender_info(cmd)
        except nm_blender.BlenderError as e:
            error = str(e).splitlines()[0]
    return {"cmd": cmd, "info": info, "copies": bridge_copies(info),
            "enabled": (info or {}).get("enabled", []), "error": error}


def remove_bridge(state: dict) -> list[str]:
    """Desactiva el puente en las preferencias de Blender y borra sus copias."""
    lines = []
    if state["cmd"] and state["enabled"]:
        try:
            res = nm_blender._run_in_blender(state["cmd"], _DISABLE_SCRIPT)
        except nm_blender.BlenderError as e:
            res = {"disabled": [], "error": str(e).splitlines()[0]}
        if res.get("error"):
            lines.append(f"⚠ No se pudo desactivar en Blender: {res['error']}")
        elif res.get("disabled"):
            lines.append("✓ Desactivado en las preferencias de Blender: "
                         + ", ".join(res["disabled"]))
    for p in state["copies"]:
        shutil.rmtree(p, ignore_errors=True)
        lines.append(("✓ Quitado " if not p.exists() else "⚠ No se pudo quitar ") + str(p))
    return lines


# ------------------------------------------------------------------ Cinnamon
def parse_shortcuts(dump: str) -> tuple[list[str], dict[str, dict]]:
    """Lee `dconf dump /org/cinnamon/desktop/keybindings/`: (custom-list, {id: campos})."""
    order, items, sec = [], {}, None
    for raw in dump.splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            name = line[1:-1]
            sec = name.split("/", 1)[1] if name.startswith("custom-keybindings/") else \
                ("/" if name == "/" else None)
            if sec and sec != "/":
                items.setdefault(sec, {})
            continue
        if sec is None or "=" not in line:
            continue
        key, val = line.split("=", 1)
        try:
            val = ast.literal_eval(val)
        except (ValueError, SyntaxError):
            pass
        if sec == "/" and key == "custom-list" and isinstance(val, list):
            order = [str(v) for v in val]
        elif sec != "/":
            items[sec][key] = val
    return order, items


def app_shortcuts(dump: str) -> list[tuple[str, str, str]]:
    """Atajos que lanzan la app: [(id, nombre, orden)]."""
    _, items = parse_shortcuts(dump)
    return [(k, str(v.get("name", k)), str(v.get("command", "")))
            for k, v in items.items()
            if any(n in str(v.get("command", "")) for n in LAUNCHERS)]


def _dconf_dump() -> str:
    if not shutil.which("dconf"):
        return ""
    r = subprocess.run(["dconf", "dump", KB_PATH], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else ""


def remove_shortcuts(dump: str) -> list[str]:
    order, _ = parse_shortcuts(dump)
    found = app_shortcuts(dump)
    if not found:
        return []
    ids = {k for k, _n, _c in found}
    keep = [k for k in order if k not in ids]
    lines = []
    r = subprocess.run(["dconf", "write", KB_PATH + "custom-list", repr(keep)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return [f"⚠ No se pudieron quitar los atajos: {r.stderr.strip()}"]
    for k, name, _cmd in found:
        subprocess.run(["dconf", "reset", "-f", f"{KB_PATH}custom-keybindings/{k}/"],
                       capture_output=True)
        lines.append(f"✓ Quitado el atajo «{name}»")
    return lines


# ------------------------------------------------------------------ paquetes de sistema
# Paquetes de apt que usa la app y para qué. Las librerías de Python (PySide6, la voz…)
# no están aquí: van en el entorno virtual propio y se quitan con el programa.
SYSTEM_PACKAGES = {
    "libxcb-cursor0": "Qt la necesita para abrir ventanas en X11",
    "wmctrl": "traer ventanas al frente y cerrarlas (Órdenes)",
    "playerctl": "pausar y cambiar de canción (Órdenes)",
    "xdotool": "escribir dentro de otras apps (Órdenes)",
    "bubblewrap": "abrir Blender aislado",
    "poppler-utils": "convertir páginas de PDF en imágenes para leerlas con visión (OCR)",
    "python3-venv": "crear el entorno virtual de la app",
}
# el venv del Python con el que se creó el entorno (este mismo: el del sistema)
VENV_PACKAGE = "python{}.{}-venv".format(*sys.version_info[:2])


def packages_record() -> Path:
    """Lista de los paquetes que instaló el instalador (uno por línea)."""
    return Path.home() / ".config" / "local-ai-manager" / "system-packages.txt"


def recorded_packages() -> list[str]:
    try:
        words = packages_record().read_text().split()
    except OSError:
        return []
    return [x for x in dict.fromkeys(words) if x and "|" not in x]


def _c_env() -> dict:
    return {**os.environ, "LC_ALL": "C", "LANG": "C"}


def installed_packages(names: list[str]) -> list[str]:
    """Los de `names` (admite comodines de dpkg) que están instalados de verdad."""
    if not shutil.which("dpkg-query"):
        return []
    try:
        r = subprocess.run(["dpkg-query", "-W", "-f", "${Package}|${db:Status-Abbrev}\n",
                            *names], capture_output=True, text=True, env=_c_env(), timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    out = []
    for line in r.stdout.splitlines():
        pkg, _, st = line.partition("|")
        pkg = pkg.split(":")[0]
        if st.startswith("ii") and pkg not in out:
            out.append(pkg)
    return out


def removal_drags(pkg: str) -> list[str] | None:
    """Qué otros paquetes se quitarían con `pkg` (simulación de apt: no toca nada).
    None si apt no lo quitaría (esencial, apt ocupado, sin apt…)."""
    if not shutil.which("apt-get"):
        return None
    try:
        r = subprocess.run(["apt-get", "-s", "remove", pkg], capture_output=True, text=True,
                           env=_c_env(), timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    gone = [ln.split()[1].split(":")[0] for ln in r.stdout.splitlines()
            if ln.startswith("Remv ") and len(ln.split()) > 1]
    if r.returncode != 0 or pkg not in gone:
        return None
    return [g for g in dict.fromkeys(gone) if g != pkg]


def _why(pkg: str) -> str:
    if pkg in SYSTEM_PACKAGES:
        return SYSTEM_PACKAGES[pkg]
    if pkg.startswith("python3") and pkg.endswith("-venv"):
        return SYSTEM_PACKAGES["python3-venv"]
    return "lo instaló el instalador de Local AI Manager"


def package_plan() -> list[dict]:
    """Paquetes de sistema instalados que se pueden ofrecer para quitar:
    {pkg, ours (lo instaló el instalador), why, also (se irían con él y también son de
    la lista), blocked (se irían con él y no son de la app: entonces no se ofrece)}."""
    ours = recorded_packages()
    names = list(dict.fromkeys([*SYSTEM_PACKAGES, VENV_PACKAGE, *ours]))
    present = installed_packages(names)
    plan = []
    for pkg in present:
        drags = removal_drags(pkg)
        item = {"pkg": pkg, "ours": pkg in ours, "why": _why(pkg), "also": [], "blocked": []}
        if drags is None:
            item["blocked"] = ["!apt"]     # apt no lo quitaría
        else:
            item["also"] = [d for d in drags if d in present]
            item["blocked"] = [d for d in drags if d not in present]
        plan.append(item)
    return plan


# ------------------------------------------------------------------ CLI
def main(argv: list[str]) -> int:
    """bridge-list | bridge-remove | shortcuts-list | shortcuts-remove | browser-remove |
    packages-list | models-dir. Los *-list devuelven 0 si hay algo que quitar y 1 si no.
    packages-list escribe «paquete|1 o 0 (lo instaló el instalador)|para qué|se iría
    también con él|lo necesitan» por línea (listas separadas por comas)."""
    what = argv[0] if argv else ""
    if what == "packages-list":
        plan = package_plan()
        for p in plan:
            print("|".join([p["pkg"], "1" if p["ours"] else "0", p["why"],
                            ",".join(p["also"]), ",".join(p["blocked"])]))
        return 0 if plan else 1
    if what == "browser-remove":
        import nm_browser                  # solo biblioteca estándar
        gone = [p for p in nm_browser.uninstall_paths() if p.suffix == ".json"]
        for p in gone:
            p.unlink(missing_ok=True)
            print(f"  · {p}")
        if not gone:
            print("  ✓ No estaba registrada")
        return 0
    if what == "models-dir":
        print(expand(load_config().get("models_dir") or "~/models"))
        return 0
    if what in ("bridge-list", "bridge-remove"):
        st = bridge_state()
        if what == "bridge-list":
            if not st["cmd"]:
                print("  (no encuentro Blender: solo miro las carpetas de siempre)")
            elif st["error"]:
                print(f"  (Blender no ha respondido: {st['error']})")
            for m in st["enabled"]:
                print(f"  · activado en las preferencias de Blender: {m}")
            for p in st["copies"]:
                print(f"  · {p}")
            return 0 if st["copies"] or st["enabled"] else 1
        if nm_blender.blender_running():
            print("  ✗ Blender está abierto: ciérralo para quitar el puente.")
            return 2
        for line in remove_bridge(st):
            print("  " + line)
        return 0
    if what in ("shortcuts-list", "shortcuts-remove"):
        dump = _dconf_dump()
        if what == "shortcuts-list":
            found = app_shortcuts(dump)
            for _k, name, cmd in found:
                print(f"  · «{name}»: {cmd}")
            return 0 if found else 1
        for line in remove_shortcuts(dump):
            print("  " + line)
        return 0
    print(main.__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
