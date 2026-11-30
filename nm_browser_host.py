#!/usr/bin/env python3
"""
Programa que lanza el navegador para la extensión de Local AI Manager (native messaging).
Solo biblioteca estándar, sin Qt.

- Con el navegador: mensajes JSON con su longitud delante (stdin / stdout), como manda
  la especificación de native messaging de Chromium.
- Con la app: un socket de archivo en $XDG_RUNTIME_DIR/local-ai-manager-browser/
  (carpeta 700, socket 600: solo tu usuario). La app abre una conexión por orden, manda
  una línea JSON {"cmd", "args"} y recibe otra con la respuesta de la extensión.
- Se cierra solo cuando el navegador cierra la conexión (al cerrarse el navegador o al
  quitar la extensión) y borra su socket.
"""
import itertools
import json
import os
import socket
import struct
import sys
import threading
from pathlib import Path

MAX_MSG = 1024 * 1024                  # el navegador no acepta más de 1 MB hacia la extensión
TIMEOUT = 40                           # segundos por orden (buscar y poner tarda)


def socket_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/local-ai-manager-{os.getuid()}"
    return Path(base) / "local-ai-manager-browser"


class Host:
    def __init__(self, stdin=None, stdout=None, sock_dir: Path | None = None):
        self.stdin = stdin or sys.stdin.buffer
        self.stdout = stdout or sys.stdout.buffer
        self.sock_dir = sock_dir or socket_dir()
        self.info: dict = {}
        self.ids = itertools.count(1)
        self.waiting: dict[int, dict] = {}
        self.lock = threading.Lock()
        self.alive = True
        self.server: socket.socket | None = None
        self.path: Path | None = None

    # -------------------------------------------------------------- navegador
    def read_msg(self) -> dict | None:
        raw = self.stdin.read(4)
        if len(raw) < 4:
            return None
        n = struct.unpack("=I", raw)[0]
        if n > 64 * MAX_MSG:
            return None
        data = self.stdin.read(n)
        if len(data) < n:
            return None
        try:
            msg = json.loads(data)
        except ValueError:
            return {}
        return msg if isinstance(msg, dict) else {}

    def send_msg(self, obj: dict) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode()
        if len(data) > MAX_MSG:
            raise ValueError("mensaje demasiado grande")
        with self.lock:
            self.stdout.write(struct.pack("=I", len(data)) + data)
            self.stdout.flush()

    def reader(self) -> None:
        while True:
            msg = self.read_msg()
            if msg is None:
                break
            if msg.get("type") == "hello":
                self.info = {"browser": str(msg.get("browser", ""))[:40],
                             "version": str(msg.get("version", ""))[:20], "pid": os.getpid()}
                continue
            slot = self.waiting.get(msg.get("id"))
            if slot is not None:
                slot["reply"] = msg
                slot["event"].set()
        self.alive = False
        for slot in list(self.waiting.values()):
            slot["event"].set()
        self.stop()

    def ask(self, cmd: str, args: dict, timeout: float = TIMEOUT) -> dict:
        if cmd == "hello" and self.info:
            return dict(self.info)
        if not self.alive:
            return {"error": "el navegador se ha cerrado"}
        mid = next(self.ids)
        slot = {"event": threading.Event(), "reply": None}
        self.waiting[mid] = slot
        try:
            self.send_msg({"id": mid, "cmd": cmd, "args": args})
            if not slot["event"].wait(timeout):
                return {"error": "el navegador no ha respondido a tiempo"}
            reply = slot["reply"] or {"error": "el navegador se ha cerrado"}
            reply.pop("id", None)
            return reply
        except (OSError, ValueError) as e:
            return {"error": str(e)}
        finally:
            self.waiting.pop(mid, None)

    # -------------------------------------------------------------- app
    def listen(self) -> Path:
        self.sock_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.sock_dir, 0o700)
        self.path = self.sock_dir / f"{os.getpid()}.sock"
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        old = os.umask(0o177)
        try:
            self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.server.bind(str(self.path))
        finally:
            os.umask(old)
        self.server.listen(8)
        return self.path

    def serve(self) -> None:
        while self.alive and self.server:
            try:
                conn, _ = self.server.accept()
            except OSError:
                break
            threading.Thread(target=self.handle, args=(conn,), daemon=True).start()

    def handle(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(5)
            buf = b""
            try:
                while b"\n" not in buf and len(buf) < MAX_MSG:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                req = json.loads(buf.split(b"\n", 1)[0] or b"{}")
                cmd = str(req.get("cmd", ""))
                args = req.get("args") or {}
                if not cmd or not isinstance(args, dict):
                    raise ValueError("petición no válida")
                timeout = min(float(req.get("timeout", TIMEOUT)), 120)
                conn.settimeout(timeout + 5)
                reply = self.ask(cmd, args, timeout)
            except (OSError, ValueError, TypeError, AttributeError) as e:
                reply = {"error": f"petición no válida: {e}"}
            try:
                conn.sendall(json.dumps(reply, ensure_ascii=False).encode() + b"\n")
            except OSError:
                pass

    def stop(self) -> None:
        if self.server:
            try:
                self.server.close()
            except OSError:
                pass
            self.server = None
        if self.path:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass

    def run(self) -> int:
        self.listen()
        threading.Thread(target=self.serve, daemon=True).start()
        try:
            self.reader()
        finally:
            self.stop()
        return 0


def main() -> int:
    # Chromium pasa el origen de la extensión como argumento; no hace falta nada más.
    return Host().run()


if __name__ == "__main__":
    sys.exit(main())
