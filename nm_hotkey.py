"""
Atajo de teclado global de la app (X11), sin depender del escritorio. Sin Qt.

La app se queda la combinación con XGrabKey sobre la ventana raíz y el servidor X le
manda la pulsación y la suelta, así que «mantener pulsado para hablar» funciona sin
procesos aparte ni consultas al teclado. Todo lo de Xlib va en un hilo propio, con su
propia conexión; on_press/on_release se llaman desde ese hilo.

En Wayland ninguna app puede quedarse un atajo global: start() lanza HotkeyError y queda
el atajo del escritorio con `local-ai-manager --talk`.
"""
import ctypes
import ctypes.util
import os
import select
import threading

# máscaras de modificadores de X11
SHIFT, LOCK, CONTROL, MOD1, MOD2, MOD4 = 1, 2, 4, 8, 16, 64
MODS = {"ctrl": CONTROL, "control": CONTROL, "alt": MOD1, "shift": SHIFT,
        "meta": MOD4, "super": MOD4, "win": MOD4}
# Bloq Mayús y Bloq Num no deben estropear el atajo: se coge con todas sus combinaciones
IGNORED = (0, LOCK, MOD2, LOCK | MOD2)
KEY_PRESS, KEY_RELEASE = 2, 3
BAD_ACCESS = 10
# nombres de tecla de QKeySequence.toString() → nombres de keysym de X11
QT_TO_X = {"space": "space", "esc": "Escape", "ins": "Insert", "del": "Delete",
           "pgup": "Prior", "pgdown": "Next", "backspace": "BackSpace", "return": "Return",
           "enter": "KP_Enter", "tab": "Tab", "home": "Home", "end": "End",
           "left": "Left", "right": "Right", "up": "Up", "down": "Down", "pause": "Pause",
           "print": "Print", "scrolllock": "Scroll_Lock", "menu": "Menu"}


class HotkeyError(Exception):
    pass


def parse(seq: str) -> tuple[int, str]:
    """«Ctrl+Alt+Space», «Meta+H», «F9» → (máscara de modificadores, nombre del keysym)."""
    parts = [p.strip() for p in (seq or "").replace(" ", "").split("+")]
    if seq and seq.strip().endswith("++"):
        parts = parts[:-2] + ["plus"]
    parts = [p for p in parts if p]
    if not parts:
        raise HotkeyError("El atajo está vacío.")
    mask = 0
    for m in parts[:-1]:
        if m.lower() not in MODS:
            raise HotkeyError(f"Modificador desconocido: {m}")
        mask |= MODS[m.lower()]
    key = parts[-1]
    if key.lower() in MODS:
        raise HotkeyError("Falta la tecla: el atajo no puede ser solo modificadores.")
    if key.lower() in QT_TO_X:
        name = QT_TO_X[key.lower()]
    elif len(key) == 1:
        name = key.lower()
    elif key[0] in "Ff" and key[1:].isdigit():
        name = "F" + key[1:]
    else:
        name = key
    if mask == 0 and not (name.startswith("F") and name[1:].isdigit()) \
            and name not in ("Pause", "Scroll_Lock", "Print", "Menu"):
        raise HotkeyError("Añade un modificador (Ctrl, Alt, Super o Mayús): sola, esa tecla "
                          "dejaría de funcionar en las demás aplicaciones.")
    return mask, name


class _XKeyEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong),
                ("send_event", ctypes.c_int), ("display", ctypes.c_void_p),
                ("window", ctypes.c_ulong), ("root", ctypes.c_ulong),
                ("subwindow", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("x", ctypes.c_int), ("y", ctypes.c_int), ("x_root", ctypes.c_int),
                ("y_root", ctypes.c_int), ("state", ctypes.c_uint),
                ("keycode", ctypes.c_uint), ("same_screen", ctypes.c_int)]


class _XEvent(ctypes.Union):
    _fields_ = [("type", ctypes.c_int), ("xkey", _XKeyEvent), ("pad", ctypes.c_long * 24)]


class _XErrorEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("display", ctypes.c_void_p),
                ("resourceid", ctypes.c_ulong), ("serial", ctypes.c_ulong),
                ("error_code", ctypes.c_ubyte), ("request_code", ctypes.c_ubyte),
                ("minor_code", ctypes.c_ubyte)]


_ERROR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(_XErrorEvent))


def _xlib():
    name = ctypes.util.find_library("X11")
    if not name:
        raise HotkeyError("No está libX11.")
    x = ctypes.CDLL(name)
    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x.XDefaultRootWindow.restype = ctypes.c_ulong
    x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x.XStringToKeysym.restype = ctypes.c_ulong
    x.XStringToKeysym.argtypes = [ctypes.c_char_p]
    x.XKeysymToKeycode.restype = ctypes.c_ubyte
    x.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    x.XGrabKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong,
                           ctypes.c_int, ctypes.c_int, ctypes.c_int]
    x.XUngrabKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong]
    x.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x.XPending.argtypes = [ctypes.c_void_p]
    x.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.POINTER(_XEvent)]
    x.XConnectionNumber.argtypes = [ctypes.c_void_p]
    x.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x.XSetErrorHandler.restype = ctypes.c_void_p
    x.XSetErrorHandler.argtypes = [ctypes.c_void_p]
    x.XkbSetDetectableAutoRepeat.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    return x


class GlobalHotkey:
    """start(seq) se queda la combinación (o lanza HotkeyError); stop() la suelta."""

    def __init__(self, on_press, on_release):
        self.on_press, self.on_release = on_press, on_release
        self.seq = ""
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @property
    def active(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, seq: str):
        self.stop()
        mask, name = parse(seq)
        if os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("DISPLAY"):
            raise HotkeyError("En Wayland la app no puede tener un atajo global: usa un atajo "
                              "del escritorio con «local-ai-manager --talk».")
        if not os.environ.get("DISPLAY"):
            raise HotkeyError("No hay pantalla X11.")
        ready = threading.Event()
        result: dict = {}
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(mask, name, ready, result),
                                        name="atajo-global", daemon=True)
        self._thread.start()
        if not ready.wait(5):
            self.stop()
            raise HotkeyError("El servidor X no responde.")
        if result.get("error"):
            self._thread.join(2)
            self._thread = None
            raise HotkeyError(result["error"])
        self.seq = seq

    def stop(self):
        if self._thread is not None:
            self._stop.set()
            self._thread.join(2)
            self._thread = None
        self.seq = ""

    # ------------------------------------------------------------ hilo
    def _run(self, mask, name, ready, result):
        try:
            x = _xlib()
        except (HotkeyError, OSError) as e:
            result["error"] = str(e)
            ready.set()
            return
        dpy = x.XOpenDisplay(None)
        if not dpy:
            result["error"] = "No se puede abrir la pantalla X11."
            ready.set()
            return
        root = x.XDefaultRootWindow(dpy)
        keycode = 0
        sym = x.XStringToKeysym(name.encode())
        if sym:
            keycode = x.XKeysymToKeycode(dpy, sym)
        if not keycode:
            result["error"] = f"No encuentro la tecla «{name}» en este teclado."
            x.XCloseDisplay(dpy)
            ready.set()
            return
        errors = []

        def on_error(_d, ev):
            errors.append(ev.contents.error_code)
            return 0
        handler = _ERROR_HANDLER(on_error)
        old = x.XSetErrorHandler(ctypes.cast(handler, ctypes.c_void_p))
        for extra in IGNORED:
            x.XGrabKey(dpy, keycode, mask | extra, root, 0, 1, 1)   # GrabModeAsync
        x.XSync(dpy, 0)
        x.XSetErrorHandler(old)
        if errors:
            for extra in IGNORED:
                x.XUngrabKey(dpy, keycode, mask | extra, root)
            x.XSync(dpy, 0)
            x.XCloseDisplay(dpy)
            result["error"] = ("Esa combinación ya la usa otro programa o un atajo del "
                               "escritorio: elige otra o quítala de allí."
                               if BAD_ACCESS in errors else
                               f"El servidor X no deja usar esa combinación (error {errors[0]}).")
            ready.set()
            return
        x.XkbSetDetectableAutoRepeat(dpy, 1, None)    # sin sueltas falsas al mantenerla
        ready.set()
        fd = x.XConnectionNumber(dpy)
        ev = _XEvent()
        down = False
        try:
            while not self._stop.is_set():
                if not x.XPending(dpy):
                    select.select([fd], [], [], 0.2)
                    continue
                x.XNextEvent(dpy, ctypes.byref(ev))
                if ev.type not in (KEY_PRESS, KEY_RELEASE) or ev.xkey.keycode != keycode:
                    continue
                if ev.type == KEY_PRESS and not down:
                    down = True
                    self.on_press()
                elif ev.type == KEY_RELEASE and down:
                    down = False
                    self.on_release()
        finally:
            if down:
                self.on_release()
            for extra in IGNORED:
                x.XUngrabKey(dpy, keycode, mask | extra, root)
            x.XSync(dpy, 0)
            x.XCloseDisplay(dpy)
