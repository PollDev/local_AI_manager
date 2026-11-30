"""
Temporizadores, alarmas y recordatorios de las órdenes rápidas. Sin Qt.

- Lectura en español de duraciones («10 minutos», «una hora y media», «minuto y medio»,
  «un cuarto de hora», «1 30» de «1:30» no) y de horas («a las 18:30», «a las seis y media
  de la tarde», «a las siete menos cuarto», «mañana a las 9», «a mediodía»).
- TimerStore: los pendientes, guardados en disco (permisos 600) para que un recordatorio
  sobreviva a cerrar la app: al abrirla de nuevo, lo vencido mientras estaba cerrada se
  avisa como «mientras estaba cerrada».

El texto que reciben las funciones de lectura ya viene normalizado (minúsculas, sin
tildes ni signos), como lo deja `nm_commands.normalize`.
"""
import datetime as dt
import json
import os
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

MAX_SECONDS = 7 * 24 * 3600          # una semana como mucho
MAX_PENDING = 50

# ============================================================ números
_UNITS = {"cero": 0, "un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4,
          "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10, "once": 11,
          "doce": 12, "trece": 13, "catorce": 14, "quince": 15, "dieciseis": 16,
          "diecisiete": 17, "dieciocho": 18, "diecinueve": 19, "veinte": 20,
          "veintiun": 21, "veintiuno": 21, "veintiuna": 21, "veintidos": 22,
          "veintitres": 23, "veinticuatro": 24, "veinticinco": 25, "veintiseis": 26,
          "veintisiete": 27, "veintiocho": 28, "veintinueve": 29, "treinta": 30,
          "cuarenta": 40, "cincuenta": 50, "sesenta": 60, "setenta": 70, "ochenta": 80,
          "noventa": 90, "cien": 100}


def words_to_numbers(t: str) -> str:
    """«veinticinco minutos» → «25 minutos»; «treinta y cinco» → «35»."""
    t = " ".join(str(_UNITS.get(w, w)) for w in t.split())
    return re.sub(r"\b([2-9]0) y ([1-9])\b", lambda m: str(int(m.group(1)) + int(m.group(2))), t)


# ============================================================ duraciones
_UNIT_SECONDS = {"h": 3600, "hora": 3600, "horas": 3600,
                 "m": 60, "min": 60, "mins": 60, "minuto": 60, "minutos": 60,
                 "s": 1, "seg": 1, "segs": 1, "segundo": 1, "segundos": 1}
DURATION_RE = re.compile(
    r"(?:(\d+)\s*(horas?|h|minutos?|mins?|m|segundos?|segs?|s)\b(?:\s+y\s+(media|medio|cuarto)\b)?"
    r"|\b(?:(\d+)\s+)?(cuartos?) de hora\b|\bmedia hora\b|\bmedio minuto\b"
    r"|\b(hora|minuto|segundo)(?:\s+y\s+(media|medio|cuarto))?\b)")


def find_duration(t: str) -> tuple[int, int, int] | None:
    """(segundos, inicio, fin) de la duración en `t` (ya con números), o None.
    Junta las partes seguidas: «1 hora y 15 minutos», «2 minutos 30 segundos»."""
    total, start, end = 0, None, None
    for m in DURATION_RE.finditer(t):
        if end is not None and not re.fullmatch(r"\s*(?:y|con)?\s*", t[end:m.start()]):
            break                                   # otra cosa en medio: ya no es la misma
        g = m.group(0)
        if m.group(1):
            unit = _UNIT_SECONDS[m.group(2)]
            frac = {"media": 0.5, "medio": 0.5, "cuarto": 0.25}.get(m.group(3) or "", 0)
            total += int(int(m.group(1)) * unit + frac * unit)
        elif m.group(5):
            total += int(m.group(4) or 1) * 900
        elif m.group(6):                            # «minuto y medio», «hora y cuarto»
            unit = _UNIT_SECONDS[m.group(6)]
            frac = {"media": 0.5, "medio": 0.5, "cuarto": 0.25}.get(m.group(7) or "", 0)
            total += int(unit + frac * unit)
        elif g == "media hora":
            total += 1800
        else:
            total += 30
        start = m.start() if start is None else start
        end = m.end()
    if start is None or total <= 0:
        return None
    return total, start, end


# ============================================================ horas
CLOCK_RE = re.compile(
    r"\b(?:a|para|sobre)\s+(?:las?|eso de las?)\s+(\d{1,2})"
    r"(?:\s+(?:y\s+)?(\d{1,2}|media|cuarto)\b|\s+menos\s+(cuarto|\d{1,2})\b)?"
    r"(?:\s+en punto)?"
    r"(?:\s+(?:de\s+la|del|de|por\s+la)\s+(manana|tarde|noche|madrugada|mediodia))?"
    r"|\ba\s+(mediodia|medianoche)\b")
DAY_RE = re.compile(r"(?<!de la )(?<!por la )\b(pasado manana|manana)\b(?:\s+por\s+la\s+manana\b)?")
PERIOD_RE = re.compile(r"\b(?:esta|por la)\s+(tarde|noche)\b")


def day_offset(t: str) -> int:
    """«mañana» → 1, «pasado mañana» → 2 (no «de la mañana», que es por la mañana)."""
    m = DAY_RE.search(t)
    return 0 if not m else (2 if m.group(1).startswith("pasado") else 1)


def strip_day_words(t: str) -> str:
    """Quita «mañana», «pasado mañana», «esta tarde»… de lo que queda para la etiqueta."""
    t = DAY_RE.sub(" ", t)
    return " ".join(PERIOD_RE.sub(" ", t).split())


def find_clock(t: str, now: dt.datetime) -> tuple[float, int, int] | None:
    """(momento, inicio, fin) de una hora dicha («a las 18 30», «a las 7 menos cuarto de
    la tarde», «mañana a las 9»). Sin «de la tarde» se toma la próxima vez que llegue."""
    m = CLOCK_RE.search(t)
    if not m:
        return None
    if m.group(5):
        h, mi, period = (12 if m.group(5) == "mediodia" else 0), 0, ""
    else:
        h = int(m.group(1))
        extra, minus, period = m.group(2), m.group(3), m.group(4) or ""
        mi = {"media": 30, "cuarto": 15}.get(extra or "", None)
        if mi is None:
            mi = int(extra) if extra else 0
        if minus:
            mi = 60 - (15 if minus == "cuarto" else int(minus))
            h -= 1
            if h < 0:
                h = 23
    start, end = m.start(), m.end()
    day = day_offset(t)
    pm = PERIOD_RE.search(t)
    if not period and pm:
        period = pm.group(1)
    if period in ("tarde", "noche") and h < 12:
        h += 12
    elif period in ("manana", "madrugada", "noche") and h == 12:
        h = 0
    elif period == "mediodia" and 1 <= h <= 4:
        h += 12
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        return None
    base = now.replace(second=0, microsecond=0)
    if day:
        when = (base + dt.timedelta(days=day)).replace(hour=h, minute=mi)
    else:
        options = [h] if period or h >= 12 or h == 0 else [h, h + 12]
        when = None
        for hh in options:
            c = base.replace(hour=hh, minute=mi)
            if c > now:
                when = c
                break
        if when is None:
            when = (base + dt.timedelta(days=1)).replace(hour=options[0], minute=mi)
    return when.timestamp(), start, end


# ============================================================ texto para mostrar
def fmt_duration(sec: float) -> str:
    """3725 → «1 hora y 2 minutos» (sin segundos a partir de una hora)."""
    sec = max(0, int(round(sec)))
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    parts = []
    if h:
        parts.append(f"{h} hora" + ("s" if h != 1 else ""))
    if m:
        parts.append(f"{m} minuto" + ("s" if m != 1 else ""))
    if s and not h:
        parts.append(f"{s} segundo" + ("s" if s != 1 else ""))
    if not parts:
        return "0 segundos"
    return " y ".join([", ".join(parts[:-1]), parts[-1]]) if len(parts) > 1 else parts[0]


def fmt_left(sec: float) -> str:
    """Cuenta atrás corta para la interfaz: «9:41», «1:02:05»."""
    sec = max(0, int(sec + 0.999))
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def fmt_clock(epoch: float, now: float | None = None) -> str:
    """«a las 18:30», «mañana a las 09:00», «el 3/12 a las 09:00»."""
    when = dt.datetime.fromtimestamp(epoch)
    today = dt.datetime.fromtimestamp(now if now is not None else time.time()).date()
    hhmm = when.strftime("%H:%M")
    art = "a la" if when.hour in (1, 13) else "a las"
    days = (when.date() - today).days
    if days == 0:
        return f"{art} {hhmm}"
    if days == 1:
        return f"mañana {art} {hhmm}"
    return f"el {when.day}/{when.month} {art} {hhmm}"


# ============================================================ pendientes
@dataclass
class Timer:
    id: int
    kind: str                     # timer (temporizador o alarma) | reminder
    due: float                    # momento en que avisa (epoch)
    label: str = ""               # lo que hay que recordar, o el nombre del temporizador
    seconds: int = 0              # duración (temporizador); 0 = a una hora (alarma)
    voice: bool = False           # se pidió hablando: se avisa también en voz alta
    created: float = field(default_factory=time.time)

    def title(self) -> str:
        if self.kind == "reminder":
            return f"Recordatorio: {self.label}" if self.label else "Recordatorio"
        name = f"Temporizador de {fmt_duration(self.seconds)}" if self.seconds else "Alarma"
        return f"{name} ({self.label})" if self.label else name

    def describe(self, now: float | None = None) -> str:
        now = time.time() if now is None else now
        if self.kind == "reminder":
            return f"«{self.label}» {fmt_clock(self.due, now)}"
        what = (f"temporizador de {fmt_duration(self.seconds)}" if self.seconds
                else f"alarma de {fmt_clock(self.due, now).removeprefix('mañana ')}")
        if self.label:
            what += f" ({self.label})"
        left = self.due - now
        return what + (f": quedan {fmt_duration(left)}" if left < 3600 * 12 and self.seconds
                       else f": {fmt_clock(self.due, now)}")

    def done_message(self, late: bool = False) -> str:
        head = "Mientras la app estaba cerrada venció: " if late else ""
        if self.kind == "reminder":
            return f"{head}te recuerdo: {self.label}." if head else f"Te recuerdo: {self.label}."
        if self.seconds:
            msg = f"Ha terminado el temporizador de {fmt_duration(self.seconds)}"
        else:
            msg = f"Alarma de las {dt.datetime.fromtimestamp(self.due).strftime('%H:%M')}"
        msg += f" ({self.label})." if self.label else "."
        return head + (msg[0].lower() + msg[1:] if head else msg)


class TimerStore:
    """Temporizadores y recordatorios pendientes. Con `path`, se guardan en disco."""

    def __init__(self, path: Path | None = None, clock=time.time):
        self.path, self.clock = path, clock
        self.items: list[Timer] = []
        self._next = 1
        self.load()

    def load(self) -> None:
        if not self.path or not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            items = [Timer(**{k: d[k] for k in Timer.__dataclass_fields__ if k in d})
                     for d in data.get("items", []) if isinstance(d, dict)]
        except (OSError, ValueError, TypeError, KeyError):
            return
        self.items = [t for t in items if t.kind in ("timer", "reminder")
                      and isinstance(t.due, (int, float))][:MAX_PENDING]
        self._next = max([t.id for t in self.items] + [0]) + 1

    def save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"items": [asdict(t) for t in self.items]}, f, ensure_ascii=False,
                      indent=1)
        os.replace(tmp, self.path)

    def pending(self, kind: str = "") -> list[Timer]:
        return sorted((t for t in self.items if not kind or t.kind == kind),
                      key=lambda t: t.due)

    def add(self, kind: str, due: float, label: str = "", seconds: int = 0,
            voice: bool = False) -> Timer:
        if len(self.items) >= MAX_PENDING:
            raise ValueError(f"ya hay {MAX_PENDING} pendientes")
        t = Timer(self._next, kind, float(due), label[:200], int(seconds), voice,
                  self.clock())
        self._next += 1
        self.items.append(t)
        self.save()
        return t

    def remove(self, timers: list[Timer]) -> None:
        ids = {t.id for t in timers}
        self.items = [t for t in self.items if t.id not in ids]
        self.save()

    def pop_due(self, now: float | None = None) -> list[Timer]:
        now = self.clock() if now is None else now
        due = [t for t in self.items if t.due <= now]
        if due:
            self.remove(due)
        return sorted(due, key=lambda t: t.due)

    def match(self, spec: str, kind: str = "") -> list[Timer]:
        """Los pendientes a los que se refiere `spec` («la pasta», «10 minutos», «las 7»)."""
        cands = self.pending(kind) or self.pending()
        spec = spec.strip()
        if not spec:
            return cands
        found = find_duration(words_to_numbers(spec))
        if found:
            hit = [t for t in cands if t.seconds == found[0]]
            if hit:
                return hit
        words = {w for w in re.findall(r"[a-z0-9]+", spec) if len(w) > 2 or w.isdigit()}
        words -= {"las", "los", "del", "que", "para", "temporizador", "recordatorio", "alarma",
                  "cuenta", "atras"}
        if not words:                               # «al temporizador»: todos los de ese tipo
            return cands
        from nm_commands import normalize           # evita importar al cargar el módulo
        hit = []
        for t in cands:
            text = normalize(t.label) + " " + normalize(t.title()) + " " + \
                dt.datetime.fromtimestamp(t.due).strftime("%H %M %-H")
            if words and words <= set(text.split()):
                hit.append(t)
        return hit
