"""
Cliente rápido de los atajos `--talk` y `--do` (lo usa el lanzador). Sin Qt.

Cargar Qt para avisar a la app abierta tarda 0,3–0,6 s, y con «mantener pulsado para
hablar» se perdería el principio de lo que dices. Esto solo abre el socket de la app y
manda la orden (unos ms). Si la app no está abierta, arranca la app de verdad con los
mismos argumentos.
"""
import os
import socket
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def message(argv: list[str]) -> bytes | None:
    for i, a in enumerate(argv):
        if a == "--do":
            return b"do:" + " ".join(argv[i + 1:]).strip().encode("utf-8")
        if a.startswith("--do="):
            return b"do:" + a.split("=", 1)[1].strip().encode("utf-8")
    return b"talk" if "--talk" in argv else None


def send(path: str, msg: bytes) -> bool:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            s.connect(path)
            s.sendall(msg)
        return True
    except OSError:
        return False


def main(argv: list[str]) -> int:
    sys.path.insert(0, HERE)
    from nm_common import app_socket_path
    msg = message(argv)
    if msg and msg != b"do:" and send(app_socket_path(), msg):
        return 0
    app = os.path.join(HERE, "local_ai_manager.py")        # app cerrada: la de verdad
    os.execv(sys.executable, [sys.executable, app, *argv])
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
