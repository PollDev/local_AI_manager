"""
Vigilante del asistente de Sistemas: mientras la app está abierta, cada pocos segundos mira lo
que ha cambiado y avisa de:

- puertos nuevos abiertos a la red;
- procesos nuevos sospechosos (desde /tmp, binario borrado, minero, shell inversa…);
- intentos de entrar (SSH por IP, contraseñas fallidas de sudo/su) y entradas por SSH;
- cambios en lo que se arranca solo (autoarranque, systemd, cron, claves SSH, ld.so.preload).

Sin root y sin Qt: la pestaña lo llama desde un hilo y enseña los avisos.
"""
import re
import time
from pathlib import Path

import nm_sysaudit as sa

BRUTE_N = 5                     # fallos de SSH desde una IP para avisar
BRUTE_WINDOW = 600              # s
LOCAL_N = 3                     # contraseñas locales fallidas para avisar
REPEAT_AFTER = 3600             # s antes de repetir el mismo aviso
FILTER = ["SYSLOG_FACILITY=4", "SYSLOG_FACILITY=10"]


def alert(sev: str, title: str, text: str, key: str) -> dict:
    return {"severity": sev, "title": title, "text": text, "key": key, "time": time.time()}


class Watcher:
    def __init__(self, env: sa.Env | None = None):
        self.env = env or sa.Env()
        self.started = False
        self.listen: set = set()
        self.procs: set = set()
        self.files: dict[str, tuple] = {}
        self.cursor: str | None = None
        self.authlog: dict[str, int] = {}
        self.fails: dict[str, list[float]] = {}
        self.local_fails: list[float] = []
        self.sent: dict[str, float] = {}

    # --------------------------------------------------------------- archivos
    def watched_files(self) -> list[Path]:
        h, p = self.env.home, self.env.path
        out = [h / ".ssh" / "authorized_keys", h / ".ssh" / "authorized_keys2",
               p("/etc/ld.so.preload"), p("/etc/crontab")] + [h / n for n in sa.SHELL_RC]
        for d, pat in ((h / ".config" / "autostart", "*.desktop"), (p("/etc/xdg/autostart"), "*.desktop"),
                       (h / ".config" / "systemd" / "user", "*.*"),
                       (p("/etc/systemd/system"), "*.*"), (p("/etc/systemd/user"), "*.*"),
                       (p("/etc/cron.d"), "*")):
            try:
                out += sorted(f for f in d.glob(pat) if f.is_file())
            except OSError:
                pass
        return out

    def _file_state(self) -> dict[str, tuple]:
        st = {}
        for f in self.watched_files():
            try:
                s = f.stat()
                st[str(f)] = (s.st_mtime_ns, s.st_size)
            except OSError:
                pass
        return st

    def _check_files(self) -> list[dict]:
        out = []
        now = self._file_state()
        for path, sig in now.items():
            old = self.files.get(path)
            if old == sig:
                continue
            name = Path(path).name
            if "authorized_keys" in name:
                out.append(alert("alta", "Claves SSH cambiadas", f"Ha cambiado {path}: alguien "
                                 "con una clave nueva podría entrar sin contraseña. Si no has "
                                 "sido tú, revísalo.", f"file:{path}:{sig}"))
            elif name == "ld.so.preload":
                out.append(alert("alta", "ld.so.preload", f"{'Ha aparecido' if old is None else 'Ha cambiado'} "
                                 "/etc/ld.so.preload (técnica típica de rootkits).", f"file:{path}:{sig}"))
            elif name in sa.SHELL_RC:
                sus = [ln.strip() for ln in (sa._read(Path(path)) or "").splitlines()
                       if sa.SUSP_LINE.search(ln) and not ln.lstrip().startswith("#")]
                if sus:
                    out.append(alert("alta", "Script de la shell", f"{path} ha cambiado y tiene "
                                     f"una línea sospechosa: {sus[0][:160]}", f"file:{path}:{sig}"))
            else:
                what = ("autoarranque" if path.endswith(".desktop") else
                        "servicio de systemd" if "/systemd/" in path else "tarea cron")
                verb = "Nuevo" if old is None else "Ha cambiado el"
                cmd = ""
                if path.endswith(".desktop"):
                    cmd = sa._desktop_exec(sa._read(Path(path)) or "").get("Exec", "")
                elif "/systemd/" in path:
                    cmd = sa._unit_exec(sa._read(Path(path)) or "")
                sus = bool(cmd and (sa.SUSP_LINE.search(cmd) or sa.MINER_RE.search(cmd)))
                out.append(alert("alta" if sus else "media", f"{verb} {what}",
                                 f"{verb} {what}: {path}" + (f" (ejecuta: {cmd[:160]})" if cmd else ""),
                                 f"file:{path}:{sig}"))
        self.files = now
        return out

    # --------------------------------------------------------------- red
    def _check_ports(self) -> list[dict]:
        out = []
        cur = {}
        for s in sa.raw_sockets(self.env):
            if s["state"] == "LISTEN" and sa.exposed(s):
                cur[(s["proto"], s["local_port"])] = s
        for key, s in cur.items():
            if key in self.listen:
                continue
            who = f"{s['process']} (PID {s['pid']})" if s.get("pid") else f"un proceso de {s['user']}"
            bad = sa.BAD_LISTEN_PORTS.get(s["local_port"])
            svc = sa.KNOWN_PORTS.get(s["local_port"], "")
            out.append(alert("alta" if bad else "media", "Puerto nuevo abierto a la red",
                             f"{who} ha abierto el puerto {s['proto'].upper()} {s['local_port']}"
                             + (f" ({bad})" if bad else f" ({svc})" if svc else "")
                             + " a la red.", f"port:{key}:{s.get('pid')}"))
        self.listen = set(cur)
        return out

    # --------------------------------------------------------------- procesos
    def _check_procs(self, first: bool) -> list[dict]:
        out = []
        seen = set()
        for p in sa.raw_processes(self.env, 0):
            key = (p["pid"], p["start_ticks"])
            seen.add(key)
            if key in self.procs:
                continue
            for f in sa.analyze_process(p, self.env.home):
                if f["severity"] == "alta" or (f["severity"] == "media" and not first):
                    out.append(alert(f["severity"], "Proceso sospechoso", f["text"],
                                     f"proc:{key}:{f['text'][:40]}"))
        self.procs = seen
        return out

    # --------------------------------------------------------------- accesos
    def _journal(self) -> list[str] | None:
        if not self.env.which("journalctl"):
            return None
        if self.cursor is None:
            rc, out, _ = self.env.run(["journalctl", "-q", "--no-pager", "-n", "0",
                                       "--show-cursor"] + FILTER, timeout=15)
        else:
            rc, out, _ = self.env.run(["journalctl", "-q", "--no-pager", "-o", "short-iso",
                                       f"--after-cursor={self.cursor}", "--show-cursor"] + FILTER,
                                      timeout=15)
        if rc != 0:
            return None
        lines = []
        for line in out.splitlines():
            m = re.match(r"^-- cursor: (.+)$", line)
            if m:
                self.cursor = m.group(1).strip()
            else:
                lines.append(line)
        return lines if self.cursor else None

    def _authlog(self) -> list[str]:
        f = self.env.path("/var/log/auth.log")
        try:
            size = f.stat().st_size
        except OSError:
            return []
        pos = self.authlog.get(str(f))
        self.authlog[str(f)] = size
        if pos is None or size < pos:
            return []                   # primera vez, o el log se ha rotado
        try:
            with open(f, "rb") as fh:
                fh.seek(pos)
                return fh.read(2_000_000).decode("utf-8", "replace").splitlines()
        except OSError:
            return []

    def _check_auth(self) -> list[dict]:
        lines = self._journal()
        if lines is None:
            lines = self._authlog()
        out = []
        now = time.time()
        for e in sa.parse_auth(lines):
            if e["kind"] == "ssh_fail":
                ts = [t for t in self.fails.get(e["ip"], []) if now - t < BRUTE_WINDOW] + [now]
                self.fails[e["ip"]] = ts
                if len(ts) >= BRUTE_N:
                    pub = sa.is_public_ip(e["ip"])
                    out.append(alert("alta" if pub else "media", "Intentos de entrar por SSH",
                                     f"{len(ts)} intentos fallidos de entrar por SSH desde "
                                     f"{e['ip']} en {BRUTE_WINDOW // 60} min (último usuario: "
                                     f"{e['user']}).", f"brute:{e['ip']}"))
            elif e["kind"] == "ssh_ok":
                failed = bool(self.fails.get(e["ip"]))
                out.append(alert("alta" if failed else "media", "Entrada por SSH",
                                 f"{e['user']} ha entrado por SSH desde {e['ip']} ({e['method']})"
                                 + (" DESPUÉS de varios fallos desde esa IP" if failed else "")
                                 + ". Si no has sido tú, es una intrusión.",
                                 f"sshok:{e['ip']}:{e['user']}:{now:.0f}"))
            elif e["kind"] in ("local_fail", "sudo_bad", "su_fail"):
                self.local_fails = [t for t in self.local_fails if now - t < BRUTE_WINDOW] + [now]
                if len(self.local_fails) >= LOCAL_N:
                    out.append(alert("media", "Contraseñas fallidas",
                                     f"{len(self.local_fails)} contraseñas fallidas en este "
                                     "equipo (sudo, su o inicio de sesión) en "
                                     f"{BRUTE_WINDOW // 60} min.", "localfail"))
        return out

    # ------------------------------------------------------------------ todo
    def check(self) -> list[dict]:
        """Una pasada. La primera solo toma la foto de partida (y avisa de lo grave que ya
        esté en marcha)."""
        first = not self.started
        alerts = []
        alerts += self._check_procs(first)
        ports = self._check_ports()
        files = self._check_files()
        auth = self._check_auth()
        if not first:
            alerts += ports + files + auth
        self.started = True
        out = []
        now = time.time()
        for a in alerts:
            last = self.sent.get(a["key"])
            if last is not None and now - last < REPEAT_AFTER:
                continue
            self.sent[a["key"]] = now
            out.append(a)
        return out
