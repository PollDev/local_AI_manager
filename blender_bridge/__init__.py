"""
Local AI Bridge — puente entre Blender y el asistente local de Local AI Manager.

- Escucha SOLO en 127.0.0.1 y exige la clave que guarda Local AI Manager en
  ~/.config/local-ai-manager/blender_bridge.json (sin ese archivo no arranca).
- Cada petición se ejecuta en el hilo principal de Blender (bpy no admite otros hilos):
  el hilo del servidor la deja en una cola y un temporizador la atiende.
- Consultas fijas (escena, armatures, mallas, operadores): su código está aquí, no lo
  escribe el modelo.
- run_script / run_operator solo llegan después de que el usuario los apruebe en el
  plan del asistente, y se pueden desactivar en las preferencias. Tras ejecutarlos se
  crea un paso de deshacer: Ctrl+Z en Blender los revierte.

Protocolo: una línea JSON por petición {"token", "cmd", "args"} y una línea JSON de
respuesta {"ok": true, "result": …} o {"ok": false, "error": …}.

En segundo plano (sin interfaz) responde consultas de solo lectura sobre un .blend:
    blender -b archivo.blend --command local_ai_bridge <consulta> '<json de args>'

Partes adaptadas del add-on MCP de Blender Lab 1.0.3 (© 2026 Blender Authors,
GPL-3.0-or-later): el filtro de operadores y de sys.exit (weak_sandbox), la salida
duplicada a la consola (capture_output), el temporizador adaptativo y la orden de
terminal para el modo en segundo plano.
"""
import contextlib
import hmac
import io
import json
import os
import queue
import re
import socket
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

import bpy

CONFIG = (Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
          / "local-ai-manager" / "blender_bridge.json")
# Blender en flatpak tiene otro XDG_CONFIG_HOME: se mira también ~/.config
CONFIG_FALLBACK = Path.home() / ".config" / "local-ai-manager" / "blender_bridge.json"
BRIDGE_VERSION = "2.2"
MAX_REQUEST = 4 * 1024 * 1024
JOB_TIMEOUT = 600
MAX_OUTPUT = 8000
MAX_BONES = 400
MAX_ITEMS = 300

_jobs: "queue.Queue" = queue.Queue()
_server = None


def _prefs():
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


def scripts_allowed() -> bool:
    p = _prefs()
    return True if p is None else bool(p.allow_scripts)


# ================================================================ servidor
def load_config() -> dict | None:
    for path in dict.fromkeys((CONFIG, CONFIG_FALLBACK)):
        try:
            cfg = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(cfg.get("token"), str) and len(cfg["token"]) >= 16:
                return {"port": int(cfg.get("port", 27560)), "token": cfg["token"]}
        except (OSError, ValueError, TypeError):
            continue
    return None


# Con Blender aislado (sin red) el puente escucha en un socket de archivo que Local AI
# Manager comparte con el sandbox; si no, en 127.0.0.1:puerto.
SOCKET_PATH = os.environ.get("LOCAL_AI_BRIDGE_SOCKET", "")
SANDBOXED = os.environ.get("LOCAL_AI_SANDBOX") == "1"
SHARE_DIR = os.environ.get("LOCAL_AI_SHARE_DIR", "")


class BridgeServer:
    def __init__(self, port: int, token: str, socket_path: str = ""):
        self.port, self.token, self.socket_path = port, token, socket_path
        self.sock = None
        self.running = False
        self.error = ""

    @property
    def where(self) -> str:
        return self.socket_path or f"127.0.0.1:{self.port}"

    def start(self):
        if self.socket_path:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            with contextlib.suppress(FileNotFoundError):
                os.unlink(self.socket_path)
            try:
                s.bind(self.socket_path)
                os.chmod(self.socket_path, 0o600)
            except OSError as e:
                s.close()
                self.error = f"No se pudo crear {self.socket_path}: {e}"
                return False
        else:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", self.port))
            except OSError as e:
                s.close()
                self.error = f"Puerto {self.port} ocupado: {e}"
                return False
        s.listen(4)
        s.settimeout(0.5)
        self.sock, self.running = s, True
        threading.Thread(target=self._accept, daemon=True, name="local-ai-bridge").start()
        return True

    def stop(self):
        self.running = False
        if self.sock:
            with contextlib.suppress(OSError):
                self.sock.close()
            self.sock = None

    def _accept(self):
        while self.running:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        with conn:
            conn.settimeout(JOB_TIMEOUT + 30)
            buf = b""
            try:
                while b"\n" not in buf:
                    chunk = conn.recv(65536)
                    if not chunk:
                        return
                    buf += chunk
                    if len(buf) > MAX_REQUEST:
                        return self._reply(conn, {"ok": False, "error": "Petición demasiado grande."})
                req = json.loads(buf.split(b"\n", 1)[0])
            except (OSError, ValueError):
                return
            token = req.get("token") if isinstance(req, dict) else None
            if not isinstance(token, str) or not hmac.compare_digest(token, self.token):
                time.sleep(0.5)
                return self._reply(conn, {"ok": False, "error": "Clave incorrecta."})
            job = {"cmd": req.get("cmd"), "args": req.get("args") or {},
                   "done": threading.Event(), "res": None}
            _jobs.put(job)
            if not job["done"].wait(JOB_TIMEOUT):
                return self._reply(conn, {"ok": False, "error": "Blender no respondió a tiempo."})
            self._reply(conn, job["res"])

    @staticmethod
    def _reply(conn, obj):
        with contextlib.suppress(OSError):
            conn.sendall(json.dumps(obj, ensure_ascii=False, default=str).encode() + b"\n")


# Temporizador adaptativo (idea del add-on de Blender Lab): rápido mientras hay trabajo,
# lento tras unos segundos en reposo, para no cargar a Blender sin necesidad.
TIMER_ACTIVE, TIMER_IDLE, IDLE_AFTER = 0.05, 0.5, 5.0
_last_work = 0.0


def process_jobs():
    """Atiende la cola en el hilo principal. También es el temporizador (devuelve el intervalo)."""
    global _last_work
    worked = False
    while True:
        try:
            job = _jobs.get_nowait()
        except queue.Empty:
            break
        try:
            fn = COMMANDS.get(job["cmd"])
            if fn is None:
                raise BridgeError(f"Orden desconocida: {job['cmd']!r}")
            if not isinstance(job["args"], dict):
                raise BridgeError("args debe ser un objeto.")
            job["res"] = {"ok": True, "result": fn(**job["args"])}
        except BridgeError as e:
            job["res"] = {"ok": False, "error": str(e)}
        except TypeError as e:
            job["res"] = {"ok": False, "error": f"Argumentos incorrectos: {e}"}
        except BaseException as e:      # noqa: BLE001 — nunca tumbar Blender (ni con SystemExit)
            job["res"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        job["done"].set()
        worked = True
    now = time.monotonic()
    if worked:
        _last_work = now
    return TIMER_ACTIVE if now - _last_work < IDLE_AFTER else TIMER_IDLE


def start_server() -> str:
    global _server
    if _server and _server.running:
        return ""
    cfg = load_config()
    if cfg is None:
        return (f"Falta la clave ({CONFIG_FALLBACK}). Abre Local AI Manager y pulsa "
                "«Instalar en Blender» en el asistente.")
    srv = BridgeServer(cfg["port"], cfg["token"], SOCKET_PATH)
    if not srv.start():
        return srv.error
    _server = srv
    if not bpy.app.timers.is_registered(process_jobs):
        bpy.app.timers.register(process_jobs, persistent=True)
    return ""


def stop_server():
    global _server
    if _server:
        _server.stop()
        _server = None
    if bpy.app.timers.is_registered(process_jobs):
        bpy.app.timers.unregister(process_jobs)


# ================================================================ órdenes
class BridgeError(Exception):
    pass


def _ctx() -> dict:
    """Contexto con una ventana y, si la hay, una vista 3D (para que funcionen los bpy.ops)."""
    wm = bpy.context.window_manager
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                region = next((r for r in area.regions if r.type == "WINDOW"), None)
                return {"window": win, "screen": win.screen, "area": area, "region": region}
    if wm.windows:
        return {"window": wm.windows[0], "screen": wm.windows[0].screen}
    return {}


def _undo_push(message: str):
    with contextlib.suppress(Exception), bpy.context.temp_override(**_ctx()):
        bpy.ops.ed.undo_push(message=message[:60])


def _object(name: str | None, kind: str | None = None):
    if name:
        ob = bpy.data.objects.get(name)
        if ob is None:
            raise BridgeError(f"No existe el objeto «{name}».")
    else:
        ob = bpy.context.active_object
        if ob is None:
            raise BridgeError("No hay objeto activo; indica el nombre.")
    if kind and ob.type != kind:
        raise BridgeError(f"«{ob.name}» es {ob.type}, no {kind}.")
    return ob


def _r(v, n=4):
    return [round(x, n) for x in v]


def cmd_ping():
    ctx = bpy.context
    return {"blender": bpy.app.version_string, "file": bpy.data.filepath or "(sin guardar)",
            "unsaved_changes": bpy.data.is_dirty, "mode": ctx.mode,
            "active": ctx.active_object.name if ctx.active_object else None,
            "selected": [o.name for o in ctx.selected_objects][:50],
            "scene": ctx.scene.name, "frame": ctx.scene.frame_current,
            "scripts_allowed": scripts_allowed(), "sandboxed": SANDBOXED,
            "bridge": BRIDGE_VERSION}


def cmd_scene(type: str = ""):
    ctx = bpy.context
    objs = [o for o in ctx.scene.objects if not type or o.type == type.upper()]
    by_type = {}
    for o in objs:
        by_type[o.type] = by_type.get(o.type, 0) + 1
    items = []
    for o in objs[:MAX_ITEMS]:
        it = {"name": o.name, "type": o.type}
        if o.parent:
            it["parent"] = o.parent.name + (f" ({o.parent_bone})" if o.parent_bone else "")
        if o.select_get():
            it["selected"] = True
        if not o.visible_get():
            it["hidden"] = True
        if o.modifiers:
            it["modifiers"] = [m.type for m in o.modifiers]
        it["collections"] = [c.name for c in o.users_collection]
        items.append(it)
    res = {"scene": ctx.scene.name, "total": len(objs), "by_type": by_type,
           "active": ctx.active_object.name if ctx.active_object else None, "objects": items}
    if len(objs) > MAX_ITEMS:
        res["note"] = f"Solo se muestran {MAX_ITEMS} de {len(objs)}; filtra por type."
    return res


def _constraint(c) -> dict:
    d = {"type": c.type, "name": c.name}
    if not c.enabled:
        d["muted"] = True
    tgt = getattr(c, "target", None)
    if tgt:
        d["target"] = tgt.name + (f":{c.subtarget}" if getattr(c, "subtarget", "") else "")
    if getattr(c, "influence", 1.0) != 1.0:
        d["influence"] = round(c.influence, 3)
    if c.type == "ACTION" and getattr(c, "action", None):
        d["action"] = c.action.name
    return d


def cmd_armature(name: str = "", filter: str = "", detail: bool = False):
    ob = _object(name, "ARMATURE")
    if ob.mode == "EDIT":
        ob.update_from_editmode()       # en modo edición los huesos aún no están en arm.bones
    arm = ob.data
    flt = (filter or "").lower()
    bones = [b for b in arm.bones if flt in b.name.lower()]
    out = []
    for b in bones[:MAX_BONES]:
        pb = ob.pose.bones.get(b.name)
        d = {"name": b.name}
        if b.parent:
            d["parent"] = b.parent.name
        if b.use_deform:
            d["deform"] = True
        cols = [c.name for c in getattr(b, "collections", [])]
        if cols:
            d["collections"] = cols
        if pb is not None:
            if pb.constraints:
                d["constraints"] = [_constraint(c) for c in pb.constraints]
            if pb.custom_shape:
                d["custom_shape"] = pb.custom_shape.name
            if detail:
                d["rotation_mode"] = pb.rotation_mode
        if detail:
            d["head"], d["tail"] = _r(b.head_local), _r(b.tail_local)
            d["length"] = round(b.length, 4)
            if not b.use_connect and b.parent:
                d["connected"] = False
        out.append(d)
    res = {"armature": ob.name, "data": arm.name, "mode": bpy.context.mode,
           "total_bones": len(arm.bones), "matching": len(bones),
           "deform_bones": sum(1 for b in arm.bones if b.use_deform),
           "bone_collections": [{"name": c.name, "visible": c.is_visible}
                                for c in getattr(arm, "collections_all", [])][:100],
           "bones": out}
    if arm.animation_data and arm.animation_data.drivers:
        res["drivers_on_data"] = len(arm.animation_data.drivers)
    if ob.animation_data and ob.animation_data.drivers:
        res["drivers_on_object"] = len(ob.animation_data.drivers)
    if len(bones) > MAX_BONES:
        res["note"] = f"Solo {MAX_BONES} de {len(bones)} huesos; usa filter."
    return res


def cmd_mesh(name: str = ""):
    ob = _object(name, "MESH")
    if ob.mode == "EDIT":
        ob.update_from_editmode()
    me = ob.data
    vgs = [g.name for g in ob.vertex_groups]
    res = {"object": ob.name, "data": me.name, "vertices": len(me.vertices),
           "edges": len(me.edges), "faces": len(me.polygons),
           "parent": ob.parent.name if ob.parent else None,
           "vertex_groups_total": len(vgs), "vertex_groups": vgs[:MAX_ITEMS],
           "modifiers": [{"type": m.type, "name": m.name,
                          **({"object": m.object.name} if getattr(m, "object", None) else {}),
                          **({"enabled": False} if not m.show_viewport else {})}
                         for m in ob.modifiers],
           "materials": [s.material.name for s in ob.material_slots if s.material],
           "uv_layers": [u.name for u in me.uv_layers]}
    if me.shape_keys:
        res["shape_keys"] = [k.name for k in me.shape_keys.key_blocks][:MAX_ITEMS]
    return res


# ---- drivers, pesos y acciones ----
MAX_DRIVERS = 150
MAX_CHANNELS = 300
_BONE_PATH = re.compile(r'bones\["((?:[^"\\]|\\.)*)"\]')


def _path_bone(path: str) -> str:
    """Nombre del hueso de un data_path como pose.bones["mano.L"].rotation_euler."""
    m = _BONE_PATH.search(path or "")
    return m.group(1).replace('\\"', '"').replace("\\\\", "\\") if m else ""


def _anim_owners(ob):
    """(etiqueta, ID) con animation_data de un objeto: él, sus datos y sus shape keys."""
    yield "object", ob
    data = ob.data
    if data is not None and hasattr(data, "animation_data"):
        yield "data", data
        keys = getattr(data, "shape_keys", None)
        if keys is not None:
            yield "shape_keys", keys


def _driver_var(v) -> dict:
    d = {"name": v.name, "type": v.type}
    if not v.is_name_valid:
        d["invalid_name"] = True
    targets = []
    for t in list(v.targets)[:2 if v.type in ("ROTATION_DIFF", "LOC_DIFF") else 1]:
        td = {}
        if v.type == "CONTEXT_PROP":
            td["context"] = t.context_property
        elif t.id is not None:
            td["id"] = t.id.name
        else:
            td["id"] = None
        if v.type in ("SINGLE_PROP", "CONTEXT_PROP"):
            td["path"] = t.data_path
        else:
            if t.bone_target:
                td["bone"] = t.bone_target
            if v.type == "TRANSFORMS":
                td["transform"] = t.transform_type
                td["space"] = t.transform_space
                if t.transform_type.startswith("ROT") and t.rotation_mode != "AUTO":
                    td["rotation_mode"] = t.rotation_mode
            elif v.type == "LOC_DIFF":
                td["space"] = t.transform_space
        targets.append(td)
    d["targets"] = targets
    return d


def _driver(owner: str, fc) -> dict:
    drv = fc.driver
    d = {"owner": owner, "path": fc.data_path, "index": fc.array_index}
    bone = _path_bone(fc.data_path)
    if bone:
        d["bone"] = bone
    d["type"] = drv.type
    if drv.type == "SCRIPTED":
        d["expression"] = drv.expression
        if drv.use_self:
            d["use_self"] = True
    d["variables"] = [_driver_var(v) for v in drv.variables]
    if not drv.is_valid or not fc.is_valid or any(not v.is_name_valid for v in drv.variables):
        d["invalid"] = True
    if fc.mute:
        d["muted"] = True
    if fc.modifiers:
        d["modifiers"] = [m.type for m in fc.modifiers]
    pts = [(round(k.co[0], 4), round(k.co[1], 4)) for k in fc.keyframe_points]
    if pts and pts != [(0.0, 0.0), (1.0, 1.0)]:        # (0,0)-(1,1) es la curva por defecto
        d["curve"] = {"keyframes": len(pts), "points": [list(p) for p in pts[:8]]}
    return d


def _driver_text(d: dict) -> str:
    """Texto en el que busca filter: ruta, hueso, expresión y destinos de las variables."""
    parts = [d["path"], d.get("bone", ""), d.get("expression", "")]
    for v in d["variables"]:
        parts.append(v["name"])
        for t in v["targets"]:
            parts += [str(t.get("id") or ""), t.get("bone", ""), t.get("path", "")]
    return " ".join(parts).lower()


def cmd_drivers(name: str = "", filter: str = ""):
    """Drivers de un objeto (él, sus datos y sus shape keys); name='*' para todos los objetos.
    filter busca en la ruta, el hueso, la expresión y los destinos de las variables, así que
    sirve tanto para «qué mueve este hueso» como para «qué drivers usan este hueso»."""
    obs = list(bpy.data.objects) if name == "*" else [_object(name)]
    flt = (filter or "").lower()
    found = []
    total = 0
    for ob in obs:
        for owner, idb in _anim_owners(ob):
            ad = idb.animation_data
            if ad is None:
                continue
            for fc in ad.drivers:
                total += 1
                d = _driver(owner, fc)
                if flt and flt not in _driver_text(d):
                    continue
                if name == "*":
                    d = {"object": ob.name, **d}
                found.append(d)
    res = {"object": "*" if name == "*" else obs[0].name, "total_drivers": total,
           "matching": len(found), "invalid": sum(1 for d in found if d.get("invalid")),
           "drivers": found[:MAX_DRIVERS]}
    if len(found) > MAX_DRIVERS:
        res["note"] = f"Solo {MAX_DRIVERS} de {len(found)} drivers; usa filter."
    return res


def _deform_bones(ob) -> set | None:
    """Huesos deformantes de los armatures de los modificadores Armature (None si no hay)."""
    names = None
    for m in ob.modifiers:
        if m.type == "ARMATURE" and m.object is not None and m.object.type == "ARMATURE":
            names = names or set()
            names |= {b.name for b in m.object.data.bones if b.use_deform}
    return names


def _stats(ws: list) -> dict:
    if not ws:
        return {"vertices": 0}
    return {"vertices": len(ws), "min": round(min(ws), 4), "max": round(max(ws), 4),
            "avg": round(sum(ws) / len(ws), 4)}


def cmd_weights(name: str = "", vertex: int | None = None, group: str = "",
                selected: bool = False):
    """Pesos de una malla: resumen y problemas típicos (sin peso, sin normalizar, más de 4
    influencias, grupos sin hueso), un vértice, un grupo o los vértices seleccionados."""
    ob = _object(name, "MESH")
    if ob.mode == "EDIT":
        ob.update_from_editmode()       # en modo edición los pesos y la selección van en el bmesh
    me = ob.data
    names = {g.index: g.name for g in ob.vertex_groups}
    deform = _deform_bones(ob)

    def is_deform(gi):
        return deform is None or names.get(gi) in deform

    def vertex_info(v) -> dict:
        gs = sorted(({"group": names.get(g.group, f"#{g.group}"), "weight": round(g.weight, 4),
                      **({} if is_deform(g.group) else {"deform": False})}
                     for g in v.groups), key=lambda d: -d["weight"])
        return {"vertex": v.index, "co": _r(v.co), "groups": gs,
                "total_deform": round(sum(g.weight for g in v.groups if is_deform(g.group)), 4)}

    if vertex is not None:
        if not isinstance(vertex, int) or not 0 <= vertex < len(me.vertices):
            raise BridgeError(f"vertex debe estar entre 0 y {len(me.vertices) - 1}.")
        return {"object": ob.name, **vertex_info(me.vertices[vertex])}

    if group:
        vg = ob.vertex_groups.get(group)
        if vg is None:
            close = [n for n in names.values() if group.lower() in n.lower()][:10]
            raise BridgeError(f"No existe el grupo «{group}»."
                              + (f" Parecidos: {', '.join(close)}" if close else ""))
        pairs = [(v.index, g.weight, v.co) for v in me.vertices for g in v.groups
                 if g.group == vg.index]
        res = {"object": ob.name, "group": vg.name, "locked": vg.lock_weight,
               **_stats([w for _, w, _ in pairs])}
        if deform is not None:
            res["deform_bone"] = vg.name in deform
        nonzero = [(i, w, co) for i, w, co in pairs if w > 0]
        if nonzero:
            res["zero_weight_vertices"] = len(pairs) - len(nonzero)
            res["bounds"] = {"min": [round(min(co[k] for _, _, co in nonzero), 4) for k in range(3)],
                             "max": [round(max(co[k] for _, _, co in nonzero), 4) for k in range(3)]}
        res["sample"] = [{"vertex": i, "weight": round(w, 4)}
                         for i, w, _ in sorted(pairs, key=lambda p: -p[1])[:50]]
        return res

    verts = [v for v in me.vertices if v.select] if selected else list(me.vertices)
    per_group: dict[int, list] = {}
    no_weight, unnorm, over4 = [], [], []
    max_infl = 0
    for v in verts:
        total, infl = 0.0, 0
        for g in v.groups:
            per_group.setdefault(g.group, []).append(g.weight)
            if g.weight > 0 and is_deform(g.group):
                total += g.weight
                infl += 1
        max_infl = max(max_infl, infl)
        if infl == 0:
            no_weight.append(v.index)
        elif abs(total - 1.0) > 0.01:
            unnorm.append(v.index)
        if infl > 4:
            over4.append(v.index)
    res = {"object": ob.name, "vertices": len(me.vertices),
           "vertex_groups_total": len(names), "armature_modifier": deform is not None}
    if selected:
        res["selected_vertices"] = len(verts)
        if not verts:
            res["note"] = "No hay vértices seleccionados."
        elif len(verts) <= 20:
            res["selected"] = [vertex_info(v) for v in verts]
    res["groups"] = [{"name": names[gi], **_stats(per_group.get(gi, [])),
                      **({"deform_bone": False} if deform is not None and names[gi] not in deform
                         else {})}
                     for gi in sorted(names)
                     if not selected or gi in per_group][:MAX_ITEMS]
    if len(names) > MAX_ITEMS:
        res["note"] = f"Solo {MAX_ITEMS} de {len(names)} grupos; usa group."
    res["problems"] = {
        "without_deform_weight": {"count": len(no_weight), "sample": no_weight[:20]},
        "not_normalized": {"count": len(unnorm), "sample": unnorm[:20]},
        "over_4_influences": {"count": len(over4), "sample": over4[:20]},
        "max_influences": max_infl,
        "empty_groups": [names[gi] for gi in sorted(names) if not per_group.get(gi)
                         or max(per_group[gi]) == 0][:50] if not selected else [],
    }
    if deform is not None and not selected:
        res["problems"]["groups_without_deform_bone"] = sorted(
            n for n in names.values() if n not in deform)[:50]
        res["problems"]["deform_bones_without_group"] = sorted(
            deform - set(names.values()))[:50]
    return res


def _action_fcurves(act):
    """(slot, fcurve) de una acción: por capas y channelbags desde Blender 4.4, o la lista
    antigua act.fcurves en 4.2/4.3."""
    layers = getattr(act, "layers", None)
    if layers is None:
        for fc in getattr(act, "fcurves", []):
            yield "", fc
        return
    for layer in layers:
        for strip in layer.strips:
            for cb in getattr(strip, "channelbags", []):
                sid = cb.slot.identifier if getattr(cb, "slot", None) else ""
                for fc in cb.fcurves:
                    yield sid, fc


def _idprop(v):
    if isinstance(v, (bool, int, float, str)):
        return v
    for conv in ("to_dict", "to_list"):
        if hasattr(v, conv):
            with contextlib.suppress(Exception):
                return getattr(v, conv)()
    if hasattr(v, "name"):
        return v.name
    return str(v)[:200]


def _action_users() -> dict:
    """Quién usa cada acción: acción activa, tiras de NLA y constraints Action."""
    users: dict[str, list] = {}

    def add(act, what):
        if act is not None:
            users.setdefault(act.name, []).append(what)
    for ob in bpy.data.objects:
        for owner, idb in _anim_owners(ob):
            ad = idb.animation_data
            if ad is None:
                continue
            where = ob.name if owner == "object" else f"{ob.name} ({owner})"
            slot = getattr(ad, "action_slot", None)
            add(ad.action, {"active": where, **({"slot": slot.identifier} if slot else {})})
            for tr in ad.nla_tracks:
                for st in tr.strips:
                    add(st.action, {"nla": where, "track": tr.name, "strip": st.name,
                                    **({"muted": True} if st.mute or tr.mute else {})})
        cons = [(None, c) for c in ob.constraints]
        if ob.pose:
            cons += [(pb.name, c) for pb in ob.pose.bones for c in pb.constraints]
        for bone, c in cons:
            if c.type == "ACTION":
                add(c.action, {"constraint": f"{ob.name}:{bone}" if bone else ob.name,
                               "name": c.name, **({"muted": True} if not c.enabled else {})})
    return users


def _action_summary(act, users: dict) -> dict:
    fcs = list(_action_fcurves(act))
    bones = sorted({b for b in (_path_bone(fc.data_path) for _, fc in fcs) if b})
    d = {"name": act.name, "frames": _r(act.frame_range, 2), "channels": len(fcs),
         "keyframes": sum(len(fc.keyframe_points) for _, fc in fcs)}
    if act.use_frame_range:
        d["manual_range"] = True
    if act.use_cyclic:
        d["cyclic"] = True
    slots = [s.identifier for s in getattr(act, "slots", [])]
    if slots:
        d["slots"] = slots
    if bones:
        d["bones_total"] = len(bones)
        d["bones"] = bones[:30]
    d["users"] = act.users
    if act.use_fake_user:
        d["fake_user"] = True
    if act.library:
        d["linked_from"] = act.library.filepath
    props = {k: _idprop(act[k]) for k in act.keys() if not k.startswith("_")}
    if props:
        d["custom_props"] = props
    if act.pose_markers:
        d["pose_markers"] = [m.name for m in act.pose_markers][:30]
    d["used_by"] = users.get(act.name, [])
    return d


def cmd_actions(name: str = "", filter: str = ""):
    """Acciones del archivo con su rango, huesos animados, slots, propiedades propias y quién
    las usa (acción activa, NLA, constraints Action). Con name, además, sus canales."""
    users = _action_users()
    if name:
        act = bpy.data.actions.get(name)
        if act is None:
            close = [a.name for a in bpy.data.actions if name.lower() in a.name.lower()][:10]
            raise BridgeError(f"No existe la acción «{name}»."
                              + (f" Parecidas: {', '.join(close)}" if close else ""))
        d = _action_summary(act, users)
        d.pop("bones", None)
        flt = (filter or "").lower()
        chans = []
        for sid, fc in _action_fcurves(act):
            if flt and flt not in fc.data_path.lower():
                continue
            kps = fc.keyframe_points
            c = {"path": fc.data_path, "index": fc.array_index, "keyframes": len(kps)}
            if sid and len(d.get("slots", [])) > 1:
                c["slot"] = sid
            if len(kps):
                c["range"] = [round(kps[0].co[0], 2), round(kps[-1].co[0], 2)]
                vals = [k.co[1] for k in kps]
                c["values"] = [round(min(vals), 4), round(max(vals), 4)]
            if fc.mute:
                c["muted"] = True
            if fc.modifiers:
                c["modifiers"] = [m.type for m in fc.modifiers]
            chans.append(c)
        d["matching_channels"] = len(chans)
        d["channel_list"] = chans[:MAX_CHANNELS]
        if len(chans) > MAX_CHANNELS:
            d["note"] = f"Solo {MAX_CHANNELS} de {len(chans)} canales; usa filter."
        return d
    flt = (filter or "").lower()
    acts = [a for a in bpy.data.actions if flt in a.name.lower()]
    res = {"total": len(bpy.data.actions), "matching": len(acts),
           "actions": [_action_summary(a, users) for a in acts[:200]]}
    if len(acts) > 200:
        res["note"] = "Solo 200 acciones; usa filter."
    return res


def _all_subclasses(cls):
    for sub in cls.__subclasses__():
        yield sub
        yield from _all_subclasses(sub)


def _builtin_dirs() -> list[str]:
    """Carpetas de scripts que trae Blender (no las del usuario)."""
    dirs = []
    for kind in ("LOCAL", "SYSTEM"):
        with contextlib.suppress(Exception):
            p = bpy.utils.resource_path(kind)
            if p:
                dirs.append(os.path.realpath(p))
    with contextlib.suppress(Exception):
        dirs.append(os.path.realpath(bpy.utils.system_resource("SCRIPTS")))
    return [d for d in dirs if d]


def _is_user_module(mod: str, builtin: list[str]) -> bool:
    if mod.startswith("bl_ext.system.") or (__package__ and mod.startswith(__package__)):
        return False
    m = sys.modules.get(mod) or sys.modules.get(mod.split(".")[0])
    f = getattr(m, "__file__", None)
    if not f:
        return False
    f = os.path.realpath(f)
    return not any(f.startswith(d + os.sep) for d in builtin)


def cmd_operators(filter: str = ""):
    """Operadores escritos en Python por addons del usuario (no los de Blender)."""
    flt = (filter or "").lower()
    seen, out = set(), []
    builtin = _builtin_dirs()
    for cls in _all_subclasses(bpy.types.Operator):
        idname = getattr(cls, "bl_idname", "")
        mod = getattr(cls, "__module__", "") or ""
        if not idname or idname in seen or "." not in idname:
            continue
        if not _is_user_module(mod, builtin):
            continue
        text = f"{idname} {getattr(cls, 'bl_label', '')} {mod}".lower()
        if flt and flt not in text:
            continue
        seen.add(idname)
        props = list(getattr(cls, "__annotations__", {}).keys())
        out.append({"idname": idname, "label": getattr(cls, "bl_label", ""),
                    "description": (getattr(cls, "bl_description", "") or cls.__doc__ or "").strip()[:200],
                    "module": mod, **({"properties": props[:30]} if props else {})})
    out.sort(key=lambda d: d["idname"])
    res = {"total": len(out), "operators": out[:200]}
    if len(out) > 200:
        res["note"] = "Solo 200; usa filter."
    return res


# ---- filtro para el código del asistente (adaptado de weak_sandbox de Blender Lab) ----
# No es un sandbox: solo evita errores que rompen la sesión. El límite de seguridad real
# es que el usuario aprueba cada script en el plan.
BLOCKED_OPS = {
    "wm.quit_blender": "cierra Blender",
    "wm.read_factory_settings": "borra las preferencias y el archivo de inicio",
    "wm.read_factory_userpref": "borra las preferencias",
    "wm.read_userpref": "puede recargar las preferencias y desactivar este puente",
}


def _blocked_exit(*_a, **_k):
    raise RuntimeError("sys.exit() no está permitido en los scripts del asistente")


# ---- modo vigilado (scripts autónomos, sin aprobación del usuario) ----
# En el modo autónomo, además de BLOCKED_OPS, se bloquean módulos enteros de operadores
# que salen de la escena, y un audit hook de Python corta cualquier intento de escribir
# archivos, lanzar programas, usar la red o ctypes, venga de donde venga (import,
# __import__, __subclasses__…). Lo que Blender hace por dentro en C no pasa por los audit
# hooks: para eso están los operadores bloqueados y el sandbox.
#
# La vigilancia no depende de un interruptor: el script autónomo se compila con su propio
# nombre de archivo (STRICT_FILENAME) y el hook mira si hay un marco de ese script en la
# pila. Así vale también para el código que el script deja para después (un callback, un
# draw(), un update= de una propiedad) y para hilos, y el script no puede apagarla: el
# estado vive dentro del hook, no en una variable que se pueda cambiar desde fuera.
SCRIPT_FILENAME = "<script del asistente>"
STRICT_FILENAME = "<script autónomo del asistente>"
STRICT_OP_MODULES = {"wm", "preferences", "extensions", "script", "text", "file", "render",
                     "image", "sound", "screen", "console", "export_scene", "export_mesh",
                     "export_anim", "export_curve", "import_scene", "import_mesh",
                     "import_anim", "import_curve"}
_BLOCKED_EVENTS = (
    "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty",
    "os.startfile", "subprocess.Popen", "pty.spawn", "os.kill", "os.killpg",
    "socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo",
    "socket.gethostbyname", "os.remove", "os.rmdir", "os.rename", "os.truncate", "os.chmod",
    "os.chown", "os.mkdir", "os.symlink", "os.link", "os.utime", "os.putenv", "os.unsetenv",
    "shutil.rmtree", "shutil.move", "shutil.copyfile", "shutil.copytree", "shutil.chown",
    "sys.addaudithook", "builtins.input", "builtins.breakpoint", "webbrowser.open",
    "urllib.Request", "http.client.connect", "ftplib.connect", "smtplib.connect",
    "sqlite3.connect", "ctypes.", "winreg.", "msvcrt.",
    # salir de la vigilancia: hilos sin el script en la pila, buscar objetos ocultos,
    # cambiar el código de una función o trazar la ejecución
    "_thread.start_new_thread", "gc.get_objects", "gc.get_referrers", "gc.get_referents",
    "sys._current_frames", "sys.settrace", "sys.setprofile", "sys._settraceallthreads",
    "sys._setprofileallthreads", "code.__new__", "function.__new__")
# solo si los llama el propio script (importar un módulo también compila y ejecuta, enum
# o namedtuple miran sys._getframe y dataclasses lee __globals__)
_BLOCKED_IF_DIRECT = ("compile", "exec", "sys._getframe", "sys._getframemodulename",
                      "object.__getattr__")
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
# parámetros de bpy.props que guardan una función para llamarla más tarde
_PROP_CALLBACKS = ("update", "get", "set", "poll", "search", "get_transform",
                   "set_transform")


def _event_blocked(event, args, direct: bool) -> str | None:
    if event == "open":
        a = list(args) + [None, None, None]
        path, mode, flags = a[0], a[1], a[2]
        writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or \
            (isinstance(flags, int) and flags & _WRITE_FLAGS)
        return f"escribir el archivo {path}" if writing else None
    if event == "object.__setattr__" and len(args) > 1 and args[1] == "__code__":
        return "cambiar el código de una función"
    if direct and event in _BLOCKED_IF_DIRECT:
        return event
    if any(event == e or (e.endswith(".") and event.startswith(e)) for e in _BLOCKED_EVENTS):
        return event
    return None


def _install_guard():
    """Instala una sola vez por proceso (los hooks no se pueden quitar y el addon se puede
    recargar) el audit hook y el filtro de operadores. Devuelve su API."""
    api = sys.__dict__.get("_local_ai_strict_guard")
    if api is not None:
        return api
    import types
    state = {"armed": False}          # no se puede volver a False
    blocked: list[str] = []
    local = threading.local()

    def strict_on_stack(start: int = 1) -> tuple[bool, bool]:
        """(algún marco del script autónomo en la pila, el más interno lo es)."""
        f = sys._getframe(start + 1)
        direct = f is not None and f.f_code.co_filename == STRICT_FILENAME
        found, n = direct, 0
        while f is not None and not found and n < 2000:
            found = f.f_code.co_filename == STRICT_FILENAME
            f, n = f.f_back, n + 1
        return found, direct

    def hook(event, args):
        if not state["armed"] or getattr(local, "busy", False):
            return
        local.busy = True                 # sys._getframe también lanza un evento
        try:
            found, direct = strict_on_stack(1)
        finally:
            local.busy = False
        if not found:
            return
        what = _event_blocked(event, args, direct)
        if what:
            blocked.append(what)
            raise PermissionError(f"Bloqueado por el modo autónomo: {what}")

    sys.addaudithook(hook)

    def arm():
        state["armed"] = True

    def is_strict() -> bool:
        if not state["armed"]:
            return False
        local.busy = True
        try:
            return strict_on_stack(1)[0]
        finally:
            local.busy = False

    def take_blocked() -> list[str]:
        out = list(blocked)
        blocked.clear()
        return out

    def note(what: str):
        blocked.append(what)

    api = types.SimpleNamespace(arm=arm, is_strict=is_strict, take_blocked=take_blocked,
                                note=note)
    sys.__dict__["_local_ai_strict_guard"] = api
    return api


_STRICT = _install_guard()


def _install_ops_filter():
    """Filtro permanente de bpy.ops: lo que se llama desde el script autónomo (también más
    tarde, desde un callback suyo) no puede usar los módulos de STRICT_OP_MODULES."""
    import bpy.ops as ops_mod
    if getattr(ops_mod._op_create_function, "_local_ai_filter", False):
        return
    inner = ops_mod._op_create_function

    def create(module, func):
        key = f"{module}.{func}"
        why = BLOCKED_OPS.get(key) or (
            "sale de la escena (archivos, preferencias, interfaz u otro código)"
            if module in STRICT_OP_MODULES else None)
        op = inner(module, func)
        if not why:
            return op

        def maybe_blocked(*a, **k):
            if _STRICT.is_strict():
                _STRICT.note(f"bpy.ops.{key}")
                raise RuntimeError(f"bpy.ops.{key} no está permitido en los scripts del "
                                   f"asistente en modo autónomo: {why}")
            return op(*a, **k)
        for attr in ("poll", "get_rna_type", "idname", "idname_py"):
            if hasattr(op, attr):
                with contextlib.suppress(AttributeError, TypeError):
                    setattr(maybe_blocked, attr, getattr(op, attr))
        return maybe_blocked

    create._local_ai_filter = True
    ops_mod._op_create_function = create


def _script_function(f) -> bool:
    """f es una función escrita en el script autónomo (sus marcos quedan vigilados)."""
    code = getattr(f, "__code__", None)
    return getattr(code, "co_filename", None) == STRICT_FILENAME


@contextlib.contextmanager
def _strict_registrations():
    """Mientras corre el script autónomo, lo que deja para más tarde (timers, msgbus,
    handlers, draw handlers, funciones de drivers, callbacks de bpy.props) tiene que ser
    una función escrita en el propio script: sus marcos siguen vigilados. Un callable de
    fuera (functools.partial(os.system, …), una función de C) se ejecutaría sin el script
    en la pila, así que se rechaza o se quita. Registrar clases no se permite."""
    patched = []

    def patch(owner, name, wrapper_for):
        orig = getattr(owner, name, None)
        if orig is None:
            return
        try:
            setattr(owner, name, wrapper_for(orig))
        except (AttributeError, TypeError):
            return
        patched.append((owner, name, orig))

    def deny(what):
        def wrapper_for(_orig):
            def blocked(*_a, **_k):
                _STRICT.note(what)
                raise PermissionError(f"Bloqueado por el modo autónomo: {what} (deja código "
                                      "que se ejecutaría más tarde)")
            return blocked
        return wrapper_for

    def only_script(what, pos: int, key: str):
        def wrapper_for(orig):
            def checked(*a, **k):
                f = a[pos] if len(a) > pos else k.get(key)
                if not _script_function(f):
                    _STRICT.note(what)
                    raise PermissionError(f"Bloqueado por el modo autónomo: {what} solo "
                                          "acepta funciones escritas en el script")
                return orig(*a, **k)
            return checked
        return wrapper_for

    def props_wrapper(orig):
        def prop(*a, **k):
            for key in _PROP_CALLBACKS:
                f = k.get(key)
                if f is not None and not _script_function(f):
                    _STRICT.note(f"bpy.props {key}=")
                    raise PermissionError(f"Bloqueado por el modo autónomo: {key}= tiene que "
                                          "ser una función escrita en el script")
            return orig(*a, **k)
        return prop

    patch(bpy.app.timers, "register", only_script("bpy.app.timers.register", 0, "function"))
    patch(bpy.msgbus, "subscribe_rna", only_script("bpy.msgbus.subscribe_rna", 99, "notify"))
    patch(bpy.utils, "register_class", deny("bpy.utils.register_class"))
    for name in dir(bpy.props):
        if name.endswith("Property"):
            patch(bpy.props, name, props_wrapper)
    for name in dir(bpy.types):
        if name.startswith("Space"):
            cls = getattr(bpy.types, name, None)
            if cls is not None and "draw_handler_add" in getattr(cls, "__dict__", {}):
                patch(cls, "draw_handler_add",
                      only_script(f"{name}.draw_handler_add", 0, "callback"))
    handlers = {n: list(getattr(bpy.app.handlers, n)) for n in dir(bpy.app.handlers)
                if isinstance(getattr(bpy.app.handlers, n, None), list)}
    ns = bpy.app.driver_namespace
    ns_before = dict(ns)
    try:
        yield
    finally:
        for owner, name, orig in reversed(patched):
            with contextlib.suppress(AttributeError, TypeError):
                setattr(owner, name, orig)
        for n, before in handlers.items():
            lst = getattr(bpy.app.handlers, n)
            ids = {id(h) for h in before}
            for h in [h for h in lst if id(h) not in ids and not _script_function(h)]:
                with contextlib.suppress(ValueError):
                    lst.remove(h)
                _STRICT.note(f"bpy.app.handlers.{n}")
        for k, v in list(ns.items()):
            if (k not in ns_before or v is not ns_before[k]) and callable(v) \
                    and not _script_function(v):
                if k in ns_before:
                    ns[k] = ns_before[k]
                else:
                    del ns[k]
                _STRICT.note(f"bpy.app.driver_namespace[{k!r}]")


@contextlib.contextmanager
def guarded(strict: bool = False):
    """Bloquea sys.exit y los operadores de BLOCKED_OPS mientras se ejecuta código.
    Con strict (modo autónomo) arma además la vigilancia (audit hook y filtro de
    operadores, que siguen activos para el código del script que se ejecute después) e
    impide dejar código para más tarde."""
    import bpy.ops as ops_mod
    if strict:
        _install_ops_filter()
        _STRICT.arm()
        _STRICT.take_blocked()
    original_create = ops_mod._op_create_function
    original_exit = sys.exit

    def create(module, func):
        key = f"{module}.{func}"
        why = BLOCKED_OPS.get(key)
        if why:
            def blocked(*_a, **_k):
                raise RuntimeError(f"bpy.ops.{key} no está permitido en los scripts del "
                                   f"asistente: {why}")
            return blocked
        return original_create(module, func)

    ops_mod._op_create_function = create
    sys.exit = _blocked_exit
    try:
        with (_strict_registrations() if strict else contextlib.nullcontext()):
            yield
    finally:
        ops_mod._op_create_function = original_create
        sys.exit = original_exit

class ScriptExit(BaseException):
    """exit()/quit() dentro de un script del asistente: termina el script, no Blender."""


def _script_exit(*_a, **_k):
    raise ScriptExit


class ScriptTimeout(BaseException):
    """Se lanza en el hilo principal cuando un script supera su tiempo (no la atrapa
    un «except Exception» del propio script)."""


def _interrupt(ident: int, exc):
    import ctypes
    ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(ident),
                                               ctypes.py_object(exc) if exc else None)


def _watchdog(ident: int, seconds: float, done: threading.Event, state: dict,
              retries: int = 30):
    """Interrumpe el script al pasar su tiempo y, si la interrupción se atrapa (un
    «except BaseException» o un «except:»), la repite cada segundo. Un script que la
    atrape siempre no se puede parar desde dentro: entonces la app cierra el Blender
    aislado (nm_blender.kill_sandboxed)."""
    if done.wait(seconds):
        return
    for _ in range(max(1, retries)):
        with state["lock"]:
            if done.is_set():
                return
            state["fired"] = True
            _interrupt(ident, ScriptTimeout)
        if done.wait(1.0):
            return


class _Tee(io.TextIOBase):
    """Guarda lo escrito y lo pasa también a la consola de Blender (de capture_output)."""

    def __init__(self, original):
        self._buf, self._orig = io.StringIO(), original

    def write(self, s):
        with contextlib.suppress(Exception):
            self._orig.write(s)
        return self._buf.write(s)

    def flush(self):
        with contextlib.suppress(Exception):
            self._orig.flush()

    def getvalue(self):
        return self._buf.getvalue()


def cmd_run_script(code: str, label: str = "script", strict: bool = False,
                   time_limit: float = 300):
    if not scripts_allowed():
        raise BridgeError("Ejecutar scripts está desactivado en las preferencias de Local AI Bridge.")
    if not isinstance(code, str) or not code.strip():
        raise BridgeError("Script vacío.")
    out = _Tee(sys.__stdout__ or sys.stdout)
    ns = {"bpy": bpy, "__name__": "__local_ai__", "exit": _script_exit, "quit": _script_exit}
    ok, err = True, None
    ident = threading.get_ident()
    done, state = threading.Event(), {"lock": threading.Lock(), "fired": False}
    timeout = max(1.0, min(float(time_limit or 300), 3600.0))
    threading.Thread(target=_watchdog, args=(ident, timeout, done, state), daemon=True).start()
    try:
        try:
            compiled = compile(code, STRICT_FILENAME if strict else SCRIPT_FILENAME, "exec")
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                    guarded(strict=bool(strict)), bpy.context.temp_override(**_ctx()):
                exec(compiled, ns)
        finally:
            with state["lock"]:
                done.set()
    except ScriptExit:
        pass                            # exit(): fin normal del script
    except ScriptTimeout:
        ok = False
        err = (f"Tiempo agotado: el script llevaba más de {timeout:g} s y se ha interrumpido "
               "(¿un bucle infinito?). Lo que hizo hasta entonces se deshace con Ctrl+Z.")
    except BaseException:       # noqa: BLE001 — el error vuelve al asistente (SystemExit incluido)
        ok = False
        tb = traceback.format_exc().splitlines()
        # quitar los marcos del propio puente
        start = next((i for i, line in enumerate(tb)
                      if SCRIPT_FILENAME in line or STRICT_FILENAME in line), 1)
        err = "\n".join(tb[:1] + tb[start:])[-MAX_OUTPUT:]
    if state["fired"]:
        _interrupt(ident, None)         # un aviso pendiente (tardío o repetido) se anula
    _undo_push(f"Local AI: {label}")
    text = out.getvalue()
    res = {"ok": ok, "output": text[-MAX_OUTPUT:], "error": err,
           "undo": "Ctrl+Z en Blender deshace este script"}
    blocked = _STRICT.take_blocked() if strict else []
    if blocked:
        res["blocked"] = list(dict.fromkeys(blocked))[:20]
        res["ok"] = False
        res["error"] = (res["error"] or "") + ("\n" if res["error"] else "") + \
            "Acciones bloqueadas por el modo autónomo: " + ", ".join(res["blocked"])
    return res


def cmd_checkpoint(directory: str, keep: int = 10):
    """Copia de seguridad del archivo abierto (punto de restauración del modo autónomo)."""
    d = Path(directory).expanduser()
    d.mkdir(parents=True, exist_ok=True)
    name = Path(bpy.data.filepath).stem if bpy.data.filepath else "sin_guardar"
    path = d / f"{name}_{time.strftime('%Y%m%d-%H%M%S')}.blend"
    with bpy.context.temp_override(**_ctx()):
        bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True, check_existing=False)
    if not path.exists():
        raise BridgeError("No se pudo guardar el punto de restauración.")
    olds = sorted(d.glob("*.blend"), key=os.path.getmtime)
    for f in olds[:-max(1, int(keep))]:
        with contextlib.suppress(OSError):
            f.unlink()
    return {"path": str(path)}


def cmd_run_operator(idname: str, properties: dict | None = None, label: str = ""):
    if not scripts_allowed():
        raise BridgeError("Ejecutar acciones está desactivado en las preferencias de Local AI Bridge.")
    if not isinstance(idname, str) or idname.count(".") != 1:
        raise BridgeError("idname debe tener la forma «modulo.operador».")
    if idname in BLOCKED_OPS:
        raise BridgeError(f"{idname} no está permitido: {BLOCKED_OPS[idname]}.")
    mod, name = idname.split(".")
    op = getattr(getattr(bpy.ops, mod, None), name, None)
    try:
        op.get_rna_type()
    except (AttributeError, KeyError):
        raise BridgeError(f"No existe el operador {idname}.") from None
    props = properties if isinstance(properties, dict) else {}
    out = _Tee(sys.__stdout__ or sys.stdout)
    with contextlib.redirect_stdout(out), bpy.context.temp_override(**_ctx()):
        if not op.poll():
            raise BridgeError(f"{idname} no se puede ejecutar ahora (poll() falló: modo u objeto "
                              "activo incorrectos).")
        try:
            result = op("EXEC_DEFAULT", **props)
        except (TypeError, RuntimeError) as e:
            raise BridgeError(f"{idname}: {e}") from None
    _undo_push(f"Local AI: {label or idname}")
    return {"result": sorted(result), "output": out.getvalue()[-MAX_OUTPUT:]}


AREA_TYPES = ("VIEW_3D", "IMAGE_EDITOR", "UV", "ShaderNodeTree", "CompositorNodeTree",
              "GeometryNodeTree", "TextureNodeTree", "SEQUENCE_EDITOR", "CLIP_EDITOR",
              "DOPESHEET_EDITOR", "GRAPH_EDITOR", "NLA_EDITOR", "TEXT_EDITOR", "CONSOLE",
              "INFO", "OUTLINER", "PROPERTIES", "SPREADSHEET")


def _find_area(ui_type: str):
    """La ventana y el área más grande de ese tipo (elección del add-on de Blender Lab)."""
    for win in bpy.context.window_manager.windows:
        areas = sorted((a for a in win.screen.areas if a.ui_type == ui_type),
                       key=lambda a: -(a.width * a.height))
        if areas:
            return win, areas[0]
    return None, None


def cmd_screenshot(area: str = "VIEW_3D", clean: bool = False):
    """Captura a un PNG temporal: un área (por tipo), la ventana entera (area="WINDOW") o,
    con clean=True, un render rápido de la vista 3D sin interfaz (render.opengl)."""
    if bpy.app.background:
        raise BridgeError("No hay capturas en modo sin interfaz.")
    path = Path(SHARE_DIR or tempfile.gettempdir()) / f"local_ai_capture_{os.getpid()}.png"
    with contextlib.suppress(FileNotFoundError):
        path.unlink()
    wm = bpy.context.window_manager
    try:
        if area == "WINDOW":
            if not wm.windows:
                raise BridgeError("No hay ninguna ventana.")
            win = wm.windows[0]
            with bpy.context.temp_override(window=win, screen=win.screen):
                bpy.ops.screen.screenshot(filepath=str(path))
        else:
            if area not in AREA_TYPES:
                raise BridgeError(f"Área no válida. Opciones: WINDOW, {', '.join(AREA_TYPES)}")
            win, ar = _find_area("VIEW_3D" if clean else area)
            if ar is None:
                shown = sorted({a.ui_type for w in wm.windows for a in w.screen.areas})
                raise BridgeError(f"No hay ningún área {area} abierta. Hay: {', '.join(shown)}")
            region = next((r for r in ar.regions if r.type == "WINDOW"), None)
            with bpy.context.temp_override(window=win, screen=win.screen, area=ar, region=region):
                if clean:
                    bpy.ops.render.opengl(view_context=True)
                    img = bpy.data.images.get("Render Result")
                    if img is None:
                        raise BridgeError("No se pudo renderizar la vista 3D.")
                    img.save_render(str(path))
                else:
                    bpy.ops.screen.screenshot_area(filepath=str(path))
    except RuntimeError as e:
        raise BridgeError(f"No se pudo capturar: {e}") from None
    if not path.exists():
        raise BridgeError("No se pudo capturar.")
    return {"path": str(path), "area": "VIEW_3D" if clean else area, "clean": bool(clean)}


# ---- API de este mismo Blender (introspección RNA: siempre coincide con la versión) ----
MAX_API_ITEMS = 150


def _prop_info(p) -> dict:
    d = {"name": p.identifier, "type": p.type}
    if p.description:
        d["description"] = p.description[:160]
    if p.is_readonly:
        d["readonly"] = True
    if p.type in ("POINTER", "COLLECTION") and p.fixed_type:
        d["of"] = p.fixed_type.identifier
    if p.type == "ENUM":
        d["items"] = [i.identifier for i in p.enum_items][:40] or "(dinámico)"
        if p.is_enum_flag:
            d["flag"] = True
    if getattr(p, "is_array", False) and getattr(p, "array_length", 0):
        d["array"] = p.array_length
    if p.type in ("INT", "FLOAT") and not getattr(p, "is_array", False):
        with contextlib.suppress(Exception):
            d["range"] = [p.hard_min, p.hard_max]
    if p.subtype not in ("NONE", ""):
        d["subtype"] = p.subtype
    return d


def _ops_index() -> list[str]:
    out = []
    for mod in dir(bpy.ops):
        if mod.startswith("_"):
            continue
        sub = getattr(bpy.ops, mod)
        out += [f"{mod}.{n}" for n in dir(sub) if not n.startswith("_")]
    return out


_NOT_DATA = re.compile(r"_(OT|PT|UL|MT|HT|GT|GGT|AST|FH|KSI)_")


def _data_types() -> list[str]:
    """Tipos de datos de bpy.types (sin clases de operadores, paneles, menús…)."""
    return [t for t in dir(bpy.types) if not t.startswith("_") and not _NOT_DATA.search(t)]


def cmd_ops_exist(names: list):
    """Qué operadores de la lista no existen, con los más parecidos."""
    import difflib
    index = None
    missing = {}
    for n in names if isinstance(names, list) else []:
        mod, _, op = str(n).partition(".")
        try:
            getattr(getattr(bpy.ops, mod), op).get_rna_type()
            continue
        except (AttributeError, KeyError):
            pass
        index = index or _ops_index()
        same_mod = [o for o in index if o.startswith(mod + ".")]
        close = difflib.get_close_matches(n, same_mod, n=3, cutoff=0.5) or \
            difflib.get_close_matches(n, index, n=3, cutoff=0.6)
        missing[n] = close
    return {"missing": missing}


def cmd_api(name: str = "", search: str = ""):
    """Propiedades y funciones de un tipo de bpy.types (o una propiedad suelta: Tipo.prop),
    parámetros de un operador (bpy.ops.modulo.op), o búsqueda por nombre."""
    if search:
        q = search.lower().replace("bpy.types.", "").replace("bpy.ops.", "")
        types = [t for t in _data_types() if q in t.lower()]
        ops = [o for o in _ops_index() if q in o.lower()]
        return {"types": types[:60], "operators": ops[:60],
                "note": "Usa name con uno de estos para ver el detalle."}
    if not name:
        raise BridgeError("Indica name (p. ej. PoseBone, PoseBone.rotation_mode, "
                          "bpy.ops.armature.symmetrize) o search.")
    n = name.strip().removeprefix("bpy.types.")
    if n.startswith("bpy.ops.") or ("." in n and n.split(".")[0] in dir(bpy.ops)
                                    and n.split(".")[0] not in dir(bpy.types)):
        mod, _, op = n.removeprefix("bpy.ops.").partition(".")
        try:
            rna = getattr(getattr(bpy.ops, mod), op).get_rna_type()
        except (AttributeError, KeyError):
            raise BridgeError(f"No existe el operador bpy.ops.{mod}.{op}.") from None
        return {"operator": f"bpy.ops.{mod}.{op}", "description": rna.description,
                "properties": [_prop_info(p) for p in rna.properties
                               if p.identifier != "rna_type"][:MAX_API_ITEMS]}
    tname, _, prop = n.partition(".")
    cls = getattr(bpy.types, tname, None)
    if cls is None:                         # «bone» → Bone
        exact = [t for t in _data_types() if t.lower() == tname.lower()]
        if exact:
            tname = exact[0]
            cls = getattr(bpy.types, tname)
    if cls is None or not hasattr(cls, "bl_rna"):
        import difflib
        data = _data_types()
        close = [t for t in data if tname.lower() in t.lower()][:10]
        close += [t for t in difflib.get_close_matches(tname, data, n=5, cutoff=0.6)
                  if t not in close]
        raise BridgeError(f"No existe bpy.types.{tname}." + (f" Parecidos: {', '.join(close)}"
                                                             if close else ""))
    rna = cls.bl_rna
    if prop:
        p = rna.properties.get(prop)
        if p is None:
            raise BridgeError(f"{tname} no tiene la propiedad «{prop}».")
        return {"type": tname, "property": _prop_info(p)}
    funcs = []
    for f in rna.functions:
        if f.identifier.startswith("bl_system"):
            continue
        funcs.append({"name": f.identifier, "description": f.description[:160],
                      "params": [f"{x.identifier}: {x.type}{'' if x.is_required else '?'}"
                                 for x in f.parameters if not x.is_output],
                      "returns": [x.identifier for x in f.parameters if x.is_output]})
    props = [_prop_info(p) for p in rna.properties if p.identifier != "rna_type"]
    res = {"type": tname, "description": rna.description,
           "base": rna.base.identifier if rna.base else None,
           "properties": props[:MAX_API_ITEMS], "functions": funcs[:60]}
    if len(props) > MAX_API_ITEMS:
        res["note"] = f"Solo {MAX_API_ITEMS} de {len(props)} propiedades."
    return res


# ---- resumen del archivo .blend (inspirado en las herramientas de Blender Lab) ----
_FILE_COLLS = ("images", "libraries", "sounds", "movieclips", "fonts", "cache_files", "volumes")


def cmd_file():
    data = bpy.data
    counts, orphans = {}, {}
    for p in data.bl_rna.properties:
        if p.type != "COLLECTION":
            continue
        coll = getattr(data, p.identifier, None)
        try:
            n = len(coll)
        except TypeError:
            continue
        if n:
            counts[p.identifier] = n
            lonely = [i.name for i in coll if getattr(i, "users", 1) == 0
                      and not getattr(i, "use_fake_user", False)]
            if lonely:
                orphans[p.identifier] = lonely[:20]
    missing = []
    for attr in _FILE_COLLS:
        for item in getattr(data, attr, []):
            fp = getattr(item, "filepath", "")
            if not fp or getattr(item, "packed_file", None):
                continue
            if attr == "images" and getattr(item, "source", "FILE") not in ("FILE", "SEQUENCE", "TILED"):
                continue
            if not os.path.exists(bpy.path.abspath(fp, library=getattr(item, "library", None))):
                missing.append({"type": attr, "name": item.name, "path": fp})
    libs = []
    for lib in data.libraries:
        linked = sum(1 for attr in ("objects", "collections", "meshes", "armatures", "materials",
                                    "actions", "node_groups")
                     for i in getattr(data, attr) if i.library == lib)
        libs.append({"name": lib.name, "path": lib.filepath, "linked_ids": linked})
    res = {"file": data.filepath or "(sin guardar)", "unsaved_changes": data.is_dirty,
           "saved_with": ".".join(map(str, data.version)), "datablocks": counts,
           "missing_files": missing[:50], "libraries": libs}
    if data.filepath and os.path.exists(data.filepath):
        res["size_mb"] = round(os.path.getsize(data.filepath) / 1e6, 1)
    if orphans:
        res["orphans"] = orphans
    return res


COMMANDS = {"ping": cmd_ping, "scene": cmd_scene, "armature": cmd_armature, "mesh": cmd_mesh,
            "operators": cmd_operators, "run_script": cmd_run_script,
            "run_operator": cmd_run_operator, "screenshot": cmd_screenshot,
            "api": cmd_api, "file": cmd_file, "ops_exist": cmd_ops_exist,
            "checkpoint": cmd_checkpoint, "drivers": cmd_drivers, "weights": cmd_weights,
            "actions": cmd_actions}
READ_ONLY = ("ping", "scene", "armature", "mesh", "operators", "api", "file", "ops_exist",
             "drivers", "weights", "actions")


def _cli(argv) -> int:
    """blender -b archivo.blend --command local_ai_bridge <consulta> '<json>' (solo lectura)."""
    def out(obj):
        print("NMJSON:" + json.dumps(obj, ensure_ascii=False, default=str))
    if not argv or argv[0] not in READ_ONLY:
        out({"ok": False, "error": f"Consulta no válida. Opciones: {', '.join(READ_ONLY)}"})
        return 1
    try:
        args = json.loads(argv[1]) if len(argv) > 1 else {}
        if not isinstance(args, dict):
            raise ValueError("los argumentos deben ser un objeto JSON")
        out({"ok": True, "result": COMMANDS[argv[0]](**args)})
        return 0
    except BaseException as e:      # noqa: BLE001
        out({"ok": False, "error": f"{type(e).__name__}: {e}"})
        return 1


# ================================================================ interfaz
class LocalAIBridgePrefs(bpy.types.AddonPreferences):
    bl_idname = __package__

    allow_scripts: bpy.props.BoolProperty(
        name="Permitir scripts y acciones",
        description="Deja que el asistente ejecute los scripts y operadores que apruebes en su plan",
        default=True)
    autostart: bpy.props.BoolProperty(
        name="Conectar al abrir Blender", default=True)

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "autostart")
        col.prop(self, "allow_scripts")
        col.label(text=f"Clave: {CONFIG}")


class LOCALAI_OT_toggle(bpy.types.Operator):
    bl_idname = "local_ai_bridge.toggle"
    bl_label = "Conectar / desconectar"
    bl_description = "Arranca o para el puente con Local AI Manager"

    def execute(self, context):
        if _server and _server.running:
            stop_server()
            self.report({"INFO"}, "Puente parado")
        else:
            err = start_server()
            if err:
                self.report({"ERROR"}, err)
                return {"CANCELLED"}
            self.report({"INFO"}, f"Escuchando en {_server.where}")
        return {"FINISHED"}


class LOCALAI_PT_panel(bpy.types.Panel):
    bl_label = "Local AI"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Local AI"

    def draw(self, context):
        col = self.layout.column()
        on = bool(_server and _server.running)
        col.label(text=("Conectado" + (" · aislado" if SANDBOXED else "")) if on
                  else "Desconectado", icon="LINKED" if on else "UNLINKED")
        col.operator(LOCALAI_OT_toggle.bl_idname, text="Desconectar" if on else "Conectar")
        p = _prefs()
        if p:
            col.prop(p, "allow_scripts")


CLASSES = (LocalAIBridgePrefs, LOCALAI_OT_toggle, LOCALAI_PT_panel)


def _autostart():
    p = _prefs()
    if p is None or p.autostart:
        err = start_server()
        if err:
            print(f"[Local AI Bridge] {err}")
    return None


_cli_handles = []


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    with contextlib.suppress(Exception):
        _cli_handles.append(bpy.utils.register_cli_command("local_ai_bridge", _cli))
    if not bpy.app.background:
        bpy.app.timers.register(_autostart, first_interval=1.0)


def unregister():
    for h in _cli_handles:
        with contextlib.suppress(Exception):
            bpy.utils.unregister_cli_command(h)
    _cli_handles.clear()
    stop_server()
    for c in reversed(CLASSES):
        with contextlib.suppress(RuntimeError):     # p. ej. ya quitada por otra copia
            bpy.utils.unregister_class(c)
