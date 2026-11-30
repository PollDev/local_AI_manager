"""
Qué teclas hay pulsadas ahora mismo (X11, con XQueryKeymap). Sin Qt.

Cinnamon solo avisa al PULSAR un atajo, nunca al soltarlo. Para que el atajo global de
voz funcione como «mantener pulsado para hablar», la app mira qué teclas había pulsadas
al llegar el aviso y deja de grabar cuando se sueltan. XQueryKeymap da el estado real del
teclado aunque el escritorio se haya quedado el atajo.

En Wayland o sin libX11 no hay forma de saberlo: pressed() devuelve un conjunto vacío y la
app vuelve al modo de siempre (pulsar para empezar, pulsar para terminar).
"""
import ctypes
import ctypes.util
import os


class Keyboard:
    def __init__(self):
        self._x11 = None
        self._dpy = None
        if not os.environ.get("DISPLAY"):
            return
        name = ctypes.util.find_library("X11")
        if not name:
            return
        try:
            x11 = ctypes.CDLL(name)
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XQueryKeymap.argtypes = [ctypes.c_void_p, ctypes.c_char * 32]
            x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
            dpy = x11.XOpenDisplay(None)
        except (OSError, AttributeError):
            return
        if dpy:
            self._x11, self._dpy = x11, dpy

    @property
    def available(self) -> bool:
        return self._dpy is not None

    def pressed(self) -> set[int]:
        """Códigos de las teclas pulsadas ahora mismo (vacío si no se puede saber)."""
        if self._dpy is None:
            return set()
        buf = (ctypes.c_char * 32)()
        self._x11.XQueryKeymap(self._dpy, buf)
        raw = bytes(buf)
        return {i * 8 + b for i, byte in enumerate(raw) for b in range(8) if byte >> b & 1}

    def close(self):
        if self._dpy is not None:
            self._x11.XCloseDisplay(self._dpy)
            self._dpy = None


_keyboard: Keyboard | None = None


def keyboard() -> Keyboard:
    global _keyboard
    if _keyboard is None:
        _keyboard = Keyboard()
    return _keyboard
