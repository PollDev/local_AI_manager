"""
Pestaña Asistente: chat con el modelo + herramientas de archivos + plan de cambios.
"""
import html
import json
import re
import subprocess
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

from PySide6.QtCore import QThread, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QGroupBox,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox,
                               QProgressBar, QPushButton, QSplitter, QTableWidget,
                               QTableWidgetItem, QTextBrowser, QVBoxLayout,
                               QWidget)

from nm_common import (MAX_CONTEXT_CHARS, ensure_context_file, load_user_context,
                       save_config)
from nm_voice import (Recorder, audio_check, SentenceSplitter, Speaker, SttWorker, find_stt_models,
                      find_tts_voices, voice_deps_missing)
from nm_filetools import (TOOLS_SCHEMA, FileTools, apply_plan, diff_stats, load_undo,
                          precheck_plan, short, undo_last, unified_diff)

MAX_STEPS = 20
TOOLS_CHARS = len(json.dumps(TOOLS_SCHEMA))
THINK_RE = re.compile(r"<think>.*?</think>", re.S)


# ================================================================ prompt
VOICE_RULES = """

MODO VOZ: el usuario te habla por micrófono y tu respuesta se leerá en voz alta.
- Responde en 1 a 3 frases cortas y naturales, como en una conversación.
- Sin Markdown, sin listas, sin tablas, sin emojis.
- No leas rutas completas: di solo el nombre del archivo o carpeta.
- Si propones cambios, di cuántos y de qué tipo, y que los revise en el plan.
- La transcripción puede tener errores: si algo no tiene sentido, pregunta."""


SPEAK_MODES = {"never": "No leer", "voice": "Leer al hablar", "always": "Leer siempre"}


def speak_mode(vcfg: dict) -> str:
    """Modo de lectura en voz alta. Migra el antiguo booleano 'speak'."""
    mode = vcfg.get("speak_mode")
    if mode in SPEAK_MODES:
        return mode
    return "voice" if vcfg.get("speak", True) else "never"


def wants_speech(mode: str, voice: bool) -> bool:
    return mode == "always" or (mode == "voice" and voice)


def system_prompt(roots: list[str], voice: bool = False) -> str:
    return _base_prompt(roots) + (VOICE_RULES if voice else "")


def _base_prompt(roots: list[str]) -> str:
    folders = "\n".join(f"- {r}" for r in roots)
    return f"""Eres un asistente que organiza archivos en el PC Linux del usuario. \
Responde siempre en español de España, de forma breve.

Carpetas permitidas (solo puedes ver y modificar dentro de estas):
{folders}

Reglas:
1. Antes de proponer cambios, mira el contenido real con list_dir o search. Nunca inventes nombres de archivo.
2. No puedes modificar nada directamente: solo PROPONER cambios con las herramientas propose_*. \
El usuario revisará el plan y decidirá si aplicarlo.
3. Usa siempre rutas absolutas.
4. Para muchos archivos usa propose_rename_pattern o propose_move_pattern en lugar de uno a uno.
5. Para mover archivos a una carpeta nueva, primero propose_mkdir.
6. Borrar significa propose_trash (va a la papelera y se puede recuperar). Úsalo solo si el usuario pide borrar.
7. Para contar usa los totales de las herramientas (total_files, files_by_extension, total_matches); nunca cuentes a mano una lista recortada. Las búsquedas no distinguen mayúsculas.
8. Para ver el contenido de un archivo de texto usa read_file. Si es largo, léelo por partes.
9. Para modificar archivos de texto usa propose_edit (copiando old_text exacto del archivo) o propose_replace_lines (tras leer con line_numbers=true). Para archivos nuevos, propose_create_file. Cambia solo lo necesario.
10. Si el usuario solo pregunta algo, responde sin proponer cambios.
11. Al terminar, resume en pocas líneas qué has propuesto.

Fecha de hoy: {date.today().isoformat()}""" + _user_context_block()


def _user_context_block() -> str:
    ctx = load_user_context()
    if not ctx:
        return ""
    return ("\n\nContexto del usuario (cómo trabaja y sus preferencias; síguelo salvo que "
            "contradiga las reglas anteriores):\n" + ctx)


def default_folders() -> list[dict]:
    out = []
    for key, enabled in (("DOWNLOAD", True), ("DOCUMENTS", False),
                         ("PICTURES", False), ("DESKTOP", False)):
        try:
            p = subprocess.run(["xdg-user-dir", key], capture_output=True,
                               text=True, timeout=2).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            p = ""
        if p and p != str(Path.home()) and Path(p).is_dir():
            out.append({"path": p, "enabled": enabled})
    if not out:
        out.append({"path": str(Path.home() / "Descargas"), "enabled": True})
    return out


def summarize(name: str, args: dict, res: dict) -> str:
    target = short(args.get("path") or args.get("folder") or "")
    if "error" in res:
        return f"{name}({target}) ✗ {res['error']}"
    if name == "list_dir":
        exts = ", ".join(f"{k}: {v}" for k, v in list(res["files_by_extension"].items())[:4])
        return (f"listar {target} → {res['total_files']} archivos, {res['total_folders']} carpetas"
                + (f" ({exts})" if exts else ""))
    if name == "search":
        return f"buscar «{args.get('pattern')}» en {target} → {res['total_matches']} coincidencias"
    if name == "file_info":
        return f"info {target}"
    if name == "read_file":
        return (f"leer {target} (líneas {res['start_line']}–{res['end_line']} "
                f"de {res['total_lines']})")
    if name in ("propose_edit", "propose_replace_lines"):
        return f"propone editar {target} (+{res['lines_added']} −{res['lines_removed']} líneas)"
    if name == "propose_create_file":
        return f"propone crear archivo {short(res['create'])} ({res['lines']} líneas)"
    if name in ("propose_rename", "propose_move"):
        return f"propone {short(res['from'])} → {short(res['to'])}"
    if name == "propose_mkdir":
        return f"propone crear {short(res.get('create', ''))}" if res.get("planned") else res.get("note", "")
    if name == "propose_trash":
        return f"propone papelera {short(res['trash'])}"
    if name in ("propose_rename_pattern", "propose_move_pattern"):
        extra = f", {len(res['errors'])} con error" if res.get("errors") else ""
        verb = "renombrar" if name == "propose_rename_pattern" else "mover"
        return f"propone {verb} {args.get('pattern', '*')} en {target} → {res['planned']} cambios{extra}"
    return name


# ================================================================ worker
class AgentWorker(QThread):
    event = Signal(str, str)        # tipo (assistant|tool|error|info), texto
    planChanged = Signal()
    sentence = Signal(str)          # frase completa para leer en voz alta

    def __init__(self, url: str, messages: list, tools: FileTools, reasoning: bool,
                 parent=None, speak: bool = False, sampling: dict | None = None):
        super().__init__(parent)
        self.url = url
        self.messages = messages
        self.tools = tools
        self.reasoning = reasoning
        # parámetros de muestreo de la petición (nm_common.sampling_for)
        self.sampling = dict(sampling) if sampling is not None else \
            {"temperature": 0.6, "top_p": 0.95}
        self.speak = speak
        self.stop_flag = False
        self.stream = True
        self.splitter = SentenceSplitter()

    def _post(self, body: dict) -> dict:
        if self.stream:
            try:
                return self._post_stream(body)
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")
                if e.code == 400 and "context" in detail:
                    # reconstruir el error para que _complete lo gestione
                    raise urllib.error.HTTPError(e.url, e.code, e.msg, e.headers,
                                                 __import__("io").BytesIO(detail.encode()))
                self.stream = False          # el servidor no lo acepta: sin streaming
            except (ValueError, KeyError):
                self.stream = False
        req = urllib.request.Request(
            self.url, data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=900) as r:
            res = json.loads(r.read())
        if self.speak:
            content = res["choices"][0]["message"].get("content") or ""
            for s in self.splitter.feed(content) + self.splitter.flush():
                self.sentence.emit(s)
        return res

    def _post_stream(self, body: dict) -> dict:
        """Petición en streaming (SSE). Reconstruye el mensaje completo con tool_calls."""
        req = urllib.request.Request(
            self.url, data=json.dumps({**body, "stream": True}).encode(),
            headers={"Content-Type": "application/json", "Accept": "text/event-stream"})
        content, calls = [], {}
        with urllib.request.urlopen(req, timeout=900) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                chunk = json.loads(data)
                if "error" in chunk:
                    raise RuntimeError(f"Error del servidor: {chunk['error']}")
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                piece = delta.get("content")
                if piece:
                    content.append(piece)
                    if self.speak:
                        for s in self.splitter.feed(piece):
                            self.sentence.emit(s)
                for tc in delta.get("tool_calls") or []:
                    slot = calls.setdefault(tc.get("index", len(calls)), {
                        "id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["function"]["arguments"] += fn["arguments"]
                if self.stop_flag:
                    break
        if self.speak:
            for s in self.splitter.flush():
                self.sentence.emit(s)
        msg = {"role": "assistant", "content": "".join(content)}
        if calls:
            msg["tool_calls"] = [calls[k] for k in sorted(calls)]
        return {"choices": [{"message": msg}]}

    # ------------------------------------------------- gestión de contexto
    def _fetch_n_ctx(self) -> int:
        try:
            base = self.url.split("/v1/")[0]
            with urllib.request.urlopen(base + "/props", timeout=5) as r:
                j = json.loads(r.read())
            n = (j.get("default_generation_settings", {}).get("n_ctx") or j.get("n_ctx"))
            return int(n) if n else 8192
        except (OSError, ValueError):
            return 8192

    def _estimate_tokens(self) -> int:
        # aproximación conservadora: ~3 caracteres por token
        raw = (len(json.dumps(self.messages, ensure_ascii=False)) + TOOLS_CHARS) / 3
        return int(raw * self.scale)

    def _compact(self, hard: bool = False):
        """Recorta resultados viejos y, si hace falta, elimina turnos antiguos completos."""
        users = [i for i, m in enumerate(self.messages) if m["role"] == "user"]
        last_user = users[-1] if users else 0
        for i, m in enumerate(self.messages):
            if m["role"] != "tool":
                continue
            limit = 400 if i < last_user else (2500 if hard else None)
            if limit and len(m["content"]) > limit:
                m["content"] = m["content"][:limit] + " …[recortado para ahorrar contexto]"
        budget = self.n_ctx - self.max_tokens - 512
        while self._estimate_tokens() > budget:
            users = [i for i, m in enumerate(self.messages) if m["role"] == "user"]
            if len(users) < 2:
                break
            del self.messages[users[0]:users[1]]       # turno más antiguo entero
            self.trimmed = True

    def _complete(self, body_extra: dict) -> dict:
        for attempt in range(3):
            self._compact(hard=attempt > 0)
            sent_estimate = self._estimate_tokens()
            body = {"messages": self.messages, "tools": TOOLS_SCHEMA,
                    "tool_choice": "auto", **self.sampling,
                    "max_tokens": self.max_tokens, **body_extra}
            try:
                return self._post(body)
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")
                if e.code == 400 and "context" in detail and attempt < 2:
                    m = re.search(r'"n_ctx"\s*:\s*(\d+)', detail)
                    if m:
                        self.n_ctx = int(m.group(1))
                    m = re.search(r'"n_prompt_tokens"\s*:\s*(\d+)', detail)
                    if m and sent_estimate:
                        # calibrar la estimación con el recuento real del servidor
                        self.scale *= max(1.0, int(m.group(1)) / sent_estimate) * 1.1
                    self.max_tokens = max(1024, self.max_tokens // 2)
                    self.event.emit("info", "Contexto lleno: recorto el historial y reintento…")
                    continue
                raise RuntimeError(f"El servidor respondió {e.code}: {detail[:300]}")
        raise RuntimeError("No cabe en el contexto ni recortando. Empieza una conversación "
                           "nueva o sube el contexto en la pestaña Servidor.")

    def run(self):
        self.n_ctx = self._fetch_n_ctx()
        self.max_tokens = 4096 if self.n_ctx >= 16384 else 2048
        self.trimmed = False
        self.scale = getattr(self.parent(), "_ctx_scale", 1.0) if self.parent() else 1.0
        try:
            for _ in range(MAX_STEPS):
                if self.stop_flag:
                    self.event.emit("info", "Detenido.")
                    return
                # explícito en los dos sentidos: algunos modelos (Qwen3.5 pequeños) no
                # razonan si no se pide, y otros razonan si no se desactiva
                extra = {"chat_template_kwargs": {"enable_thinking": bool(self.reasoning)}}
                msg = self._complete(extra)["choices"][0]["message"]
                content = THINK_RE.sub("", msg.get("content") or "").strip()
                calls = msg.get("tool_calls") or []
                entry = {"role": "assistant", "content": content}
                if calls:
                    entry["tool_calls"] = calls
                self.messages.append(entry)
                if content:
                    self.event.emit("assistant", content)
                if not calls:
                    if self.trimmed:
                        self.event.emit("info", "(Se olvidaron los mensajes más antiguos "
                                                "para que cupiera en el contexto.)")
                    return
                for c in calls:
                    name = c["function"]["name"]
                    raw = c["function"].get("arguments") or "{}"
                    try:
                        args = json.loads(raw) if isinstance(raw, str) else dict(raw)
                        res = self.tools.call(name, args)
                    except ValueError:
                        args, res = {}, {"error": "arguments no es JSON válido"}
                    self.messages.append({
                        "role": "tool", "tool_call_id": c.get("id", ""), "name": name,
                        "content": json.dumps(res, ensure_ascii=False)[:16000]})
                    self.event.emit("tool", summarize(name, args, res))
                    if name.startswith("propose") or name == "remove_from_plan":
                        self.planChanged.emit()
            self.event.emit("error", f"Se alcanzó el límite de {MAX_STEPS} pasos.")
        except RuntimeError as e:
            self.event.emit("error", str(e))
        except urllib.error.URLError as e:
            self.event.emit("error", f"No se pudo contactar con el servidor: {e.reason}")
        except Exception as e:              # noqa: BLE001 — mostrar cualquier fallo
            self.event.emit("error", f"{type(e).__name__}: {e}")
        finally:
            repair_history(self.messages)
            if self.parent() is not None:
                self.parent()._ctx_scale = self.scale   # recordar la calibración


def repair_history(messages: list):
    """Si una llamada a herramientas se quedó sin respuesta (error o parada a mitad),
    añade respuestas 'tool' de error para que el historial siga siendo válido."""
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if m.get("role") != "assistant":
            continue
        if not m.get("tool_calls"):
            return
        answered = {x.get("tool_call_id") for x in messages[i + 1:] if x.get("role") == "tool"}
        for c in m["tool_calls"]:
            if c.get("id", "") not in answered:
                messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                 "name": c.get("function", {}).get("name", ""),
                                 "content": json.dumps({"error": "No se llegó a ejecutar."})})
        return


# ================================================================== tab
OP_LABEL = {"mkdir": "Crear carpeta", "trash": "Papelera",
            "edit": "Editar", "create": "Crear archivo"}


class DiffDialog(QDialog):
    def __init__(self, title: str, diff: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(860, 560)
        lay = QVBoxLayout(self)
        view = QTextBrowser()
        mono = QFont("monospace")
        mono.setStyleHint(QFont.Monospace)
        view.setFont(mono)
        rows = []
        for line in diff.splitlines():
            t = html.escape(line) or "&nbsp;"
            if line.startswith("+") and not line.startswith("+++"):
                rows.append(f"<div style='background:#d4f4dd; color:#0b3d1a'>{t}</div>")
            elif line.startswith("-") and not line.startswith("---"):
                rows.append(f"<div style='background:#fbd9dc; color:#5c0b12'>{t}</div>")
            elif line.startswith("@@"):
                rows.append(f"<div style='color:#2e7dd7'>{t}</div>")
            else:
                rows.append(f"<div style='color:#666'>{t}</div>")
        view.setHtml("<pre style='margin:0'>" + "".join(rows) + "</pre>")
        lay.addWidget(view)
        bb = QDialogButtonBox()
        bb.addButton("Cerrar", QDialogButtonBox.RejectRole)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class AssistantTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.cfg = win.cfg
        acfg = self.cfg.setdefault("assistant", {})
        if not acfg.get("folders"):
            acfg["folders"] = default_folders()
        self.tools = FileTools([])
        self.messages: list = []
        self.worker = None
        self._build_ui()
        self._fill_folders()
        self._refresh_plan()

    # ------------------------------------------------------------- UI
    def _build_ui(self):
        lay = QVBoxLayout(self)

        # carpetas
        fbox = QGroupBox("Carpetas permitidas (marca las que puede usar ahora)")
        fl = QHBoxLayout(fbox)
        self.folder_list = QListWidget()
        self.folder_list.setMaximumHeight(96)
        self.folder_list.itemChanged.connect(self._folders_changed)
        fl.addWidget(self.folder_list, 1)
        fb = QVBoxLayout()
        add = QPushButton("Añadir…")
        add.clicked.connect(self._add_folder)
        rem = QPushButton("Quitar")
        rem.clicked.connect(self._remove_folder)
        ctx = QPushButton("Mi contexto…")
        ctx.setToolTip("Abre contexto.md: cómo trabajas, convenciones de nombres, reglas…")
        ctx.clicked.connect(self._edit_context)
        fb.addWidget(add)
        fb.addWidget(rem)
        fb.addStretch()
        fb.addWidget(ctx)
        fl.addLayout(fb)
        lay.addWidget(fbox)

        split = QSplitter(Qt.Vertical)

        # chat
        chat_w = QWidget()
        cl = QVBoxLayout(chat_w)
        cl.setContentsMargins(0, 0, 0, 0)
        self.chat = QTextBrowser()
        self.chat.setOpenExternalLinks(False)
        cl.addWidget(self.chat, 1)
        row = QHBoxLayout()
        self.input = QLineEdit(placeholderText="Ej.: ordena las imágenes de Descargas en carpetas por año")
        self.input.returnPressed.connect(self.send)
        self.send_btn = QPushButton("Enviar")
        self.send_btn.clicked.connect(self._send_or_stop)
        new = QPushButton("Nueva conversación")
        new.clicked.connect(self.new_conversation)
        row.addWidget(self.input, 1)
        row.addWidget(self.send_btn)
        row.addWidget(new)
        cl.addLayout(row)
        cl.addLayout(self._build_voice_row())
        split.addWidget(chat_w)

        # plan
        plan_w = QWidget()
        pl = QVBoxLayout(plan_w)
        pl.setContentsMargins(0, 0, 0, 0)
        self.plan_label = QLabel()
        pl.addWidget(self.plan_label)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["", "Acción", "Origen", "Destino"])
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.Stretch)
        h.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.itemChanged.connect(self._plan_item_changed)
        self.table.cellDoubleClicked.connect(self._show_diff)
        pl.addWidget(self.table, 1)
        brow = QHBoxLayout()
        self.apply_btn = QPushButton("Aplicar")
        self.apply_btn.clicked.connect(self.apply)
        self.clear_btn = QPushButton("Vaciar plan")
        self.clear_btn.clicked.connect(self.clear_plan)
        self.undo_btn = QPushButton("Deshacer último")
        self.undo_btn.clicked.connect(self.undo)
        brow.addWidget(self.apply_btn)
        brow.addWidget(self.clear_btn)
        brow.addStretch()
        brow.addWidget(self.undo_btn)
        pl.addLayout(brow)
        split.addWidget(plan_w)
        split.setSizes([360, 220])
        lay.addWidget(split, 1)

    # --------------------------------------------------------- carpetas
    def _fill_folders(self):
        self.folder_list.blockSignals(True)
        self.folder_list.clear()
        for f in self.cfg["assistant"]["folders"]:
            it = QListWidgetItem(short(f["path"]))
            it.setData(Qt.UserRole, f["path"])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if f["enabled"] else Qt.Unchecked)
            if not Path(f["path"]).is_dir():
                it.setToolTip("No existe")
                it.setForeground(Qt.gray)
            self.folder_list.addItem(it)
        self.folder_list.blockSignals(False)

    def _folders_changed(self, *_):
        self.cfg["assistant"]["folders"] = [
            {"path": self.folder_list.item(i).data(Qt.UserRole),
             "enabled": self.folder_list.item(i).checkState() == Qt.Checked}
            for i in range(self.folder_list.count())]
        save_config(self.cfg)

    def _add_folder(self):
        p = QFileDialog.getExistingDirectory(self, "Añadir carpeta permitida", str(Path.home()))
        if not p:
            return
        if p in ("/", str(Path.home())):
            QMessageBox.warning(self, "Asistente",
                                "Por seguridad no se permite la raíz ni toda la carpeta personal.\n"
                                "Elige carpetas concretas.")
            return
        if any(f["path"] == p for f in self.cfg["assistant"]["folders"]):
            return
        self.cfg["assistant"]["folders"].append({"path": p, "enabled": True})
        save_config(self.cfg)
        self._fill_folders()

    def _remove_folder(self):
        it = self.folder_list.currentItem()
        if not it:
            return
        path = it.data(Qt.UserRole)
        self.cfg["assistant"]["folders"] = [f for f in self.cfg["assistant"]["folders"]
                                            if f["path"] != path]
        save_config(self.cfg)
        self._fill_folders()

    def _edit_context(self):
        path = ensure_context_file()
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.information(self, "Mi contexto", f"Edita este archivo:\n{path}")
        else:
            self._chat("info", f"Abierto {short(path)}. Los cambios se aplican en el próximo mensaje.")

    # ================================================================ voz
    def _build_voice_row(self):
        vcfg = self.cfg.setdefault("voice", {"speak": True, "stt": "", "tts": ""})
        row = QHBoxLayout()
        self.talk_btn = QPushButton("🎤 Mantén para hablar")
        self.talk_btn.setToolTip("Mantén pulsado mientras hablas.\n"
                                 "Atajo global: nemotron-manager --talk (pulsar para empezar "
                                 "y otra vez para terminar)")
        self.talk_btn.pressed.connect(self.start_talk)
        self.talk_btn.released.connect(self.stop_talk)
        self.level_bar = QProgressBar(textVisible=False, maximum=100)
        self.level_bar.setFixedWidth(60)
        self.level_bar.setFixedHeight(10)
        self.speak_combo = QComboBox(toolTip="Cuándo leer en voz alta las respuestas:\n"
                                     "· Leer al hablar: solo si le has hablado por micrófono\n"
                                     "· Leer siempre: también cuando escribes")
        for k, v in SPEAK_MODES.items():
            self.speak_combo.addItem(v, k)
        self.speak_combo.setCurrentIndex(max(0, self.speak_combo.findData(speak_mode(vcfg))))
        self.speak_combo.currentIndexChanged.connect(self._voice_cfg_changed)
        self.stt_combo = QComboBox(toolTip="Modelo de transcripción")
        self.tts_combo = QComboBox(toolTip="Voz")
        self.stt_combo.currentIndexChanged.connect(self._voice_cfg_changed)
        self.tts_combo.currentIndexChanged.connect(self._voice_cfg_changed)
        self.shut_btn = QPushButton("⏹ Callar")
        self.shut_btn.clicked.connect(self.stop_speaking)
        self.shut_btn.setEnabled(False)
        self.voice_status = QLabel("")
        self.voice_status.setStyleSheet("color:#888")
        for w in (self.talk_btn, self.level_bar, self.speak_combo, self.stt_combo,
                  self.tts_combo, self.shut_btn):
            row.addWidget(w)
        row.addWidget(self.voice_status, 1)

        self.recorder = Recorder(self)
        self.recorder.level.connect(lambda v: self.level_bar.setValue(int(v * 100)))
        self.recorder.error.connect(self._voice_error)
        self.speaker = None
        self.stt_worker = None
        self.refresh_voice_models()
        return row

    def refresh_voice_models(self):
        vcfg = self.cfg["voice"]
        for combo, items, key in ((self.stt_combo, find_stt_models(self.cfg), "stt"),
                                  (self.tts_combo, find_tts_voices(self.cfg), "tts")):
            combo.blockSignals(True)
            combo.clear()
            for p in items:
                label = p.name.removeprefix("whisper-") if key == "stt" else \
                    p.stem.replace("es_ES-", "").replace("-medium", "")
                combo.addItem(label, str(p))
            if not items:
                combo.addItem("—", None)
            idx = combo.findData(vcfg.get(key))
            combo.setCurrentIndex(max(0, idx))
            combo.blockSignals(False)
        missing = voice_deps_missing()
        ok = not missing and self.stt_combo.currentData()
        self.talk_btn.setEnabled(bool(ok))
        if missing:
            self.voice_status.setText("Falta: pip install " + " ".join(missing))
        elif not self.stt_combo.currentData():
            self.voice_status.setText("Descarga un modelo de voz en Servidor → Descargas")
        else:
            self.voice_status.setText("")
        self._voice_cfg_changed()

    def _voice_cfg_changed(self, *_):
        vcfg = self.cfg["voice"]
        mode = self.speak_combo.currentData() or "voice"
        vcfg.pop("speak", None)
        vcfg.update(speak_mode=mode,
                    stt=self.stt_combo.currentData() or "",
                    tts=self.tts_combo.currentData() or "")
        save_config(self.cfg)
        if self.speaker:
            self.speaker.set_voice(vcfg["tts"])

    def _ensure_speaker(self):
        if self.speaker is None and self.cfg["voice"].get("tts") and audio_check()[0]:
            self.speaker = Speaker(self)
            self.speaker.stateChanged.connect(self._on_speaking)
            self.speaker.failed.connect(self._voice_error)
            self.speaker.set_voice(self.cfg["voice"]["tts"])
        return self.speaker

    def _set_voice_status(self, text: str):
        self.voice_status.setText(text)
        title = self.win.windowTitle().split(" · ")[0]
        self.win.setWindowTitle(f"{title} · {text}" if text else title)

    def toggle_talk(self):
        """Para el atajo global: pulsar para empezar, pulsar para terminar."""
        if self.recorder.active:
            self.stop_talk()
        else:
            self.start_talk()

    def start_talk(self):
        if self.recorder.active or not self.talk_btn.isEnabled():
            return
        if self.worker and self.worker.isRunning():
            self._set_voice_status("Espera a que termine la respuesta…")
            return
        self.stop_speaking()                     # hablar interrumpe al asistente
        ok, why = audio_check()
        if not ok:
            self.talk_btn.setEnabled(False)
            self._voice_error(why)
            return
        if self.recorder.start():
            self.talk_btn.setText("🔴 Escuchando…")
            self._set_voice_status("Escuchando…")

    def stop_talk(self):
        if not self.recorder.active:
            return
        audio = self.recorder.stop()
        self.talk_btn.setText("🎤 Mantén para hablar")
        if audio is None or len(audio) < 16000 * 0.4:
            self._set_voice_status("Demasiado corto")
            QTimer.singleShot(1500, lambda: self._set_voice_status(""))
            return
        self._set_voice_status("Transcribiendo…")
        self.talk_btn.setEnabled(False)
        self.stt_worker = SttWorker(self.cfg["voice"]["stt"], audio, self)
        self.stt_worker.done.connect(self._on_transcribed)
        self.stt_worker.failed.connect(self._voice_error)
        self.stt_worker.finished.connect(lambda: self.talk_btn.setEnabled(True))
        self.stt_worker.start()

    def _on_transcribed(self, text: str):
        if not text:
            self._set_voice_status("No te he entendido")
            QTimer.singleShot(2000, lambda: self._set_voice_status(""))
            return
        self._set_voice_status("Pensando…")
        self.input.setText(text)
        self.send(voice=True)

    def _on_speaking(self, speaking: bool):
        self.shut_btn.setEnabled(speaking)
        if speaking:
            self._set_voice_status("Hablando…")
        elif self.voice_status.text() == "Hablando…":
            self._set_voice_status("")

    def stop_speaking(self):
        if self.speaker:
            self.speaker.stop()

    def _voice_error(self, msg: str):
        if self.recorder.active:
            self.stop_talk()
        self._set_voice_status("")
        self._chat("error", msg)

    def _enabled_roots(self) -> list[str]:
        return [f["path"] for f in self.cfg["assistant"]["folders"]
                if f["enabled"] and Path(f["path"]).is_dir()]

    # ------------------------------------------------------------- chat
    def _chat(self, kind: str, text: str):
        t = html.escape(text).replace("\n", "<br>")
        if kind == "user":
            h = f"<p style='margin-top:10px'><b>Tú:</b> {t}</p>"
        elif kind == "assistant":
            h = f"<p><b style='color:#2e7dd7'>Asistente:</b> {t}</p>"
        elif kind == "tool":
            h = f"<div style='color:#888; font-size:small'>🔧 {t}</div>"
        elif kind == "error":
            h = f"<p style='color:#d73a49'>⚠ {t}</p>"
        else:
            h = f"<p style='color:#888'><i>{t}</i></p>"
        self.chat.append(h)
        self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())

    def _send_or_stop(self):
        if self.worker and self.worker.isRunning():
            self.worker.stop_flag = True
            self.send_btn.setEnabled(False)
            self.send_btn.setText("Deteniendo…")
        else:
            self.send()

    def send(self, voice: bool = False):
        text = self.input.text().strip()
        if not text or (self.worker and self.worker.isRunning()):
            return
        if not self.win.server_ready():
            self._chat("error", "El servidor no está listo. Arráncalo en la pestaña Servidor.")
            return
        roots = self._enabled_roots()
        if not roots:
            self._chat("error", "Marca al menos una carpeta permitida.")
            return
        self.tools.roots = [Path(r).resolve() for r in roots]
        prompt = system_prompt(roots, voice=voice)
        if not self.messages:
            self.messages = [{"role": "system", "content": prompt}]
        else:
            self.messages[0]["content"] = prompt
        self.messages.append({"role": "user", "content": text})
        self._chat("user", ("🎤 " if voice else "") + text)
        self.input.clear()

        self.stop_speaking()                     # un mensaje nuevo corta la lectura anterior
        speak = False
        if wants_speech(speak_mode(self.cfg["voice"]), voice):
            speak = self._ensure_speaker() is not None
            if not speak:
                self._set_voice_status("Para leer respuestas hace falta piper-tts, una voz "
                                       "(Descargas → Voz) y audio disponible")
        reasoning = self.win.reasoning_enabled() and not voice
        self.worker = AgentWorker(self.win.api_url() + "/chat/completions",
                                  self.messages, self.tools, reasoning, self,
                                  speak=speak, sampling=self.win.sampling_params(reasoning))
        if speak:
            self.worker.sentence.connect(self.speaker.say)
        self.worker.event.connect(self._chat)
        self.worker.planChanged.connect(self._refresh_plan)
        self.worker.finished.connect(self._worker_done)
        self._set_busy(True)
        self._chat("info", "Pensando…")
        self.worker.start()

    def _worker_done(self):
        self._set_busy(False)
        self._refresh_plan()
        if self.voice_status.text() == "Pensando…":
            self._set_voice_status("")

    def _set_busy(self, busy: bool):
        self.send_btn.setEnabled(True)
        self.send_btn.setText("Detener" if busy else "Enviar")
        self.input.setEnabled(not busy)
        self.folder_list.setEnabled(not busy)
        for b in (self.apply_btn, self.clear_btn, self.undo_btn):
            b.setEnabled(not busy)
        if not busy:
            self._refresh_plan()
            self.input.setFocus()

    def new_conversation(self):
        if self.worker and self.worker.isRunning():
            return
        self.messages = []
        self.chat.clear()
        self.tools.plan.clear()
        self._refresh_plan()

    # ------------------------------------------------------------- plan
    def _refresh_plan(self):
        plan = self.tools.plan
        self.table.blockSignals(True)
        self.table.setRowCount(len(plan))
        for row, e in enumerate(plan):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            chk.setCheckState(Qt.Checked if e["enabled"] else Qt.Unchecked)
            chk.setData(Qt.UserRole, e["id"])
            if e["op"] == "move":
                same = Path(e["src"]).parent == Path(e["dst"]).parent
                op = "Renombrar" if same else "Mover"
            else:
                op = OP_LABEL[e["op"]]
            src = short(e["src"]) if e["src"] else ""
            dst = short(e["dst"]) if e["dst"] else ("→ papelera" if e["op"] == "trash" else "")
            if e["op"] == "edit":
                a, r = diff_stats(e["orig"], e["new"])
                dst = f"+{a} −{r} líneas · doble clic para ver"
            elif e["op"] == "create":
                n = len(e["new"].splitlines())
                dst += f"  ({n} {'línea' if n == 1 else 'líneas'} · doble clic para ver)"
            for col, val in enumerate((None, op, src, dst)):
                if col == 0:
                    self.table.setItem(row, 0, chk)
                else:
                    it = QTableWidgetItem(val)
                    it.setToolTip(val)
                    self.table.setItem(row, col, it)
        self.table.blockSignals(False)
        active = sum(e["enabled"] for e in plan)
        self.plan_label.setText(f"<b>Plan de cambios</b> — {len(plan)} propuestos, "
                                f"{active} marcados" if plan else
                                "<b>Plan de cambios</b> — vacío")
        busy = bool(self.worker and self.worker.isRunning())
        self.apply_btn.setText(f"Aplicar ({active})")
        self.apply_btn.setEnabled(active > 0 and not busy)
        self.clear_btn.setEnabled(bool(plan) and not busy)
        self.undo_btn.setEnabled(bool(load_undo()) and not busy)

    def _plan_item_changed(self, item):
        if item.column() != 0:
            return
        pid = item.data(Qt.UserRole)
        for e in self.tools.plan:
            if e["id"] == pid:
                e["enabled"] = item.checkState() == Qt.Checked
        self._refresh_plan()

    def _show_diff(self, row: int, _col: int):
        if row >= len(self.tools.plan):
            return
        e = self.tools.plan[row]
        if e["op"] not in ("edit", "create"):
            return
        path = e["src"] or e["dst"]
        diff = unified_diff(e["orig"] or "", e["new"], Path(path).name)
        DiffDialog(f"Cambios en {short(path)}", diff, self).exec()

    def clear_plan(self):
        self.tools.plan.clear()
        self._refresh_plan()

    def apply(self):
        active = [e for e in self.tools.plan if e["enabled"]]
        if not active:
            return
        roots = self._enabled_roots()
        bad = precheck_plan(self.tools.plan, roots)
        n_trash = sum(e["op"] == "trash" for e in active)
        n_edit = sum(e["op"] == "edit" for e in active)
        n_enc = sum(bool(e.get("encoding_change")) for e in active)
        msg = f"¿Aplicar {len(active) - len(bad)} cambios?"
        if n_trash:
            msg += f"\n\n{n_trash} irán a la papelera (recuperables)."
        if n_edit:
            msg += f"\n{n_edit} archivos se modificarán (se guarda copia para deshacer)."
        if n_enc:
            msg += f"\n{n_enc} de ellos pasarán a guardarse en UTF-8."
        if bad:
            msg += (f"\n\n⚠ {len(bad)} cambios NO se aplicarán (fuera de las carpetas activas "
                    "o dentro de algo que va a la papelera). Se detallan en el chat.")
        if QMessageBox.question(self, "Aplicar plan", msg) != QMessageBox.Yes:
            return
        done, errors = apply_plan(self.tools.plan, roots)
        self._chat("info", f"Aplicados {len(done)} cambios." +
                   (" Puedes deshacerlos con «Deshacer último»." if done else ""))
        for err in errors:
            self._chat("error", err)
        # las entradas desmarcadas se conservan; las marcadas se aplicaron o fallaron
        kept = [e for e in self.tools.plan if not e["enabled"]]
        self.tools.plan[:] = kept
        if self.messages:
            note = (f"(Nota del sistema: el usuario aplicó {len(done)} cambios del plan"
                    + (f", fallaron {len(errors)}" if errors else "")
                    + ". Los archivos aplicados ya están en su nueva ubicación. "
                    + (f"Quedan {len(kept)} cambios desmarcados en el plan.)" if kept
                       else "El plan está vacío.)"))
            self.messages.append({"role": "user", "content": note})
        self._refresh_plan()
        failed = len(errors) - len(bad)          # fallos al ejecutar (no los ya avisados)
        if done and failed > 0 and QMessageBox.question(
                self, "Plan aplicado a medias",
                f"Se aplicaron {len(done)} cambios pero fallaron {failed}.\n\n"
                "¿Deshacer ahora los que sí se aplicaron para volver al estado anterior?"
                ) == QMessageBox.Yes:
            self._do_undo()

    def undo(self):
        batches = load_undo()
        if not batches:
            return
        last = batches[-1]
        if QMessageBox.question(
                self, "Deshacer",
                f"¿Deshacer el lote del {last['time']} ({len(last['ops'])} operaciones)?"
                ) != QMessageBox.Yes:
            return
        self._do_undo()

    def _do_undo(self):
        n, errors = undo_last()
        self._chat("info", f"Deshechas {n} operaciones.")
        for err in errors:
            self._chat("error", err)
        if self.messages:
            self.messages.append({"role": "user",
                                  "content": "(Nota del sistema: el usuario deshizo el último lote de cambios.)"})
        self._refresh_plan()

    def shutdown(self):
        if self.recorder.active:
            self.recorder.stop()
        if self.speaker:
            self.speaker.shutdown()
        if self.worker and self.worker.isRunning():
            self.worker.stop_flag = True
            self.worker.wait(2000)
