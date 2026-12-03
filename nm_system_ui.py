"""
Pestaña Asistente de Sistemas: cabecera (auditorías, escáneres, vigilante), avisos del
vigilante y aplicar los remedios aprobados. Es un mixin de AssistantTab (mode="system").
"""
import html
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton,
                               QToolButton, QVBoxLayout, QWidget)

import nm_sysaudit
import nm_systools
import nm_syswatch

SEV_ICON = {"alta": "🔴", "media": "🟠", "baja": "🟡", "info": "🔵"}
WATCH_INTERVAL = 20             # s entre pasadas del vigilante
MAX_ALERTS = 300

QUICK_PROMPT = ("Haz una auditoría rápida del sistema con security_overview y explícame lo que "
                "encuentres, de más grave a menos. Si algo parece peligroso, compruébalo antes "
                "de alarmarme.")
FULL_PROMPT = ("Haz una auditoría completa con root (full_audit) y explícame lo que encuentres, "
               "de más grave a menos. Si algo parece peligroso, compruébalo antes de alarmarme.")


class SystemTabMixin:
    """Métodos de la pestaña de Sistemas. Necesita los de AssistantTab (_chat, _start_turn…)."""

    def _init_system(self):
        self.scfg = self.cfg.setdefault("system", {})
        self.tools = nm_systools.SecTools()
        self.watcher = None
        self._watch_busy = False
        self.watch_timer = QTimer(self, interval=1000 * int(self.scfg.get(
            "watch_interval", WATCH_INTERVAL)))
        self.watch_timer.timeout.connect(self._watch_tick)
        self.sys_timer = QTimer(self, interval=30000)
        self.sys_timer.timeout.connect(self._refresh_sys_label)
        self.sys_timer.start()

    def _start_system(self):
        if self.scfg.get("watch"):
            QTimer.singleShot(3000, lambda: self._set_watch(True))

    # ------------------------------------------------------------- cabecera
    def _build_system_header(self):
        box = QGroupBox("Sistemas y seguridad")
        v = QVBoxLayout(box)
        self.sys_label = QLabel()
        v.addWidget(self.sys_label)
        btns = QHBoxLayout()
        quick = QPushButton("🔍 Auditoría rápida", toolTip=(
            "Revisa procesos, puertos, conexiones, accesos, arranque automático, cortafuegos, "
            "actualizaciones y configuración con tus permisos (sin contraseña)."))
        quick.clicked.connect(lambda: self._sys_ask(QUICK_PROMPT))
        full = QPushButton("🛡 Auditoría completa…", toolTip=(
            "Lo mismo, viendo todo: pide tu contraseña (pkexec) para un ayudante de solo "
            "lectura que recoge el informe y se cierra. Vale 15 minutos."))
        full.clicked.connect(lambda: self._sys_ask(FULL_PROMPT))
        self.scan_btn = QToolButton(text="🧪 Escáneres", popupMode=QToolButton.InstantPopup)
        self.scan_btn.setToolTip("Lynis, rkhunter, chkrootkit y ClamAV, si están instalados")
        menu = QMenu(self.scan_btn)
        menu.aboutToShow.connect(lambda: self._fill_scan_menu(menu))
        self.scan_btn.setMenu(menu)
        quar = QPushButton("Cuarentena…", toolTip="Abre la carpeta de la cuarentena")
        quar.clicked.connect(self._open_quarantine)
        ctx = QPushButton("Mi contexto…")
        ctx.setToolTip("Abre contexto.md (el contexto general de los asistentes)")
        ctx.clicked.connect(lambda: self._edit_context())
        for w in (quick, full, self.scan_btn):
            btns.addWidget(w)
        btns.addStretch()
        btns.addWidget(quar)
        btns.addWidget(ctx)
        v.addLayout(btns)
        watch = QHBoxLayout()
        self.watch_chk = QCheckBox("👁 Vigilante", toolTip=(
            "Mientras la app está abierta, avisa (notificación y pestaña Avisos) de puertos "
            "nuevos abiertos a la red, procesos sospechosos, intentos de entrar por SSH, "
            "contraseñas fallidas y cambios en lo que se arranca solo. Sin root."))
        self.watch_chk.setChecked(bool(self.scfg.get("watch")))
        self.watch_chk.toggled.connect(self._set_watch)
        self.watch_label = QLabel()
        self.watch_label.setStyleSheet("color:#888")
        watch.addWidget(self.watch_chk)
        watch.addWidget(self.watch_label, 1)
        v.addLayout(watch)
        self._refresh_sys_label()
        return box

    def _build_alerts_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self.alert_list = QListWidget()
        self.alert_list.setToolTip("Avisos del vigilante. Doble clic: pedir al asistente que "
                                   "lo analice.")
        self.alert_list.itemDoubleClicked.connect(self._analyze_alert)
        lay.addWidget(self.alert_list, 1)
        row = QHBoxLayout()
        clear = QPushButton("Vaciar avisos")
        clear.clicked.connect(self._clear_alerts)
        row.addStretch()
        row.addWidget(clear)
        lay.addLayout(row)
        return w

    def _refresh_sys_label(self):
        if not hasattr(self, "sys_label"):
            return
        age = self.tools.snapshot_age()
        if age is not None and age < nm_systools.SNAPSHOT_TTL:
            txt = (f"🛡 Auditoría completa de hace {max(1, round(age / 60))} min: el asistente "
                   "ve todo el sistema.")
        else:
            txt = ("Vista de usuario: sin contraseña no se ve todo (procesos y puertos de root, "
                   "registros de acceso). «Auditoría completa» pide la contraseña una vez.")
        self.sys_label.setText(f"<span style='color:#666'>{html.escape(txt)}</span>")

    def _sys_ask(self, text: str):
        if self.worker and self.worker.isRunning():
            return
        self._start_turn(text)
        QTimer.singleShot(1000, self._refresh_sys_label)

    def _fill_scan_menu(self, menu: QMenu):
        menu.clear()
        for name, st in nm_sysaudit.scanners_status(self.tools.env).items():
            label = {"lynis": "Lynis", "rkhunter": "rkhunter", "chkrootkit": "chkrootkit",
                     "clamav": "ClamAV (elegir carpeta…)"}[name]
            if not st["installed"]:
                label += " — no instalado"
            elif st["needs_root"]:
                label += " 🔑"
            act = menu.addAction(label)
            act.setToolTip(st["what"])
            act.triggered.connect(lambda _c=False, n=name, s=st: self._run_scanner(n, s))

    def _run_scanner(self, name: str, st: dict):
        if not st["installed"]:
            QMessageBox.information(
                self, name, f"{name} no está instalado ({st['what']}).\n\nPara instalarlo, en "
                f"una terminal:\n\n    {st['install']}")
            return
        if name == "clamav":
            start = self.cfg.get("assistant", {}).get("folders", [{}])[0].get("path") \
                or str(Path.home())
            path = QFileDialog.getExistingDirectory(self, "Carpeta para ClamAV", start)
            if not path:
                return
            return self._sys_ask(f"Escanea {path} con ClamAV (run_scanner clamav) y explícame "
                                 "el resultado.")
        self._sys_ask(f"Ejecuta el escáner {name} (run_scanner) y explícame lo importante de "
                      "su informe, separando los falsos positivos conocidos.")

    def _open_quarantine(self):
        d = nm_sysaudit.quarantine_dir(self.tools.env)
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    # ------------------------------------------------------------- vigilante
    def _set_watch(self, on: bool):
        self.scfg["watch"] = bool(on)
        self._save_cfg()
        if self.watch_chk.isChecked() != bool(on):
            self.watch_chk.blockSignals(True)
            self.watch_chk.setChecked(bool(on))
            self.watch_chk.blockSignals(False)
        if on:
            if self.watcher is None:
                self.watcher = nm_syswatch.Watcher(self.tools.env)
            self.watch_timer.start()
            self.watch_label.setText("Tomando la foto de partida…")
            self._watch_tick()
        else:
            self.watch_timer.stop()
            self.watcher = None
            self.watch_label.setText("")

    def _watch_tick(self):
        if self._watch_busy or self.watcher is None:
            return
        self._watch_busy = True
        watcher = self.watcher
        self._in_thread(watcher.check, lambda res, err: self._watch_done(watcher, res, err))

    def _watch_done(self, watcher, alerts, err):
        self._watch_busy = False
        if watcher is not self.watcher:
            return                                  # se apagó mientras miraba
        if err is not None:
            self.watch_label.setText(f"⚠ Error del vigilante: {err}")
            return
        for a in alerts or []:
            self._add_alert(a)
        n = self.alert_list.count()
        self.watch_label.setText(f"Vigilando cada {self.watch_timer.interval() // 1000} s · "
                                 + (f"{n} avisos" if n else "sin avisos") + " · "
                                 + time.strftime("%H:%M:%S"))

    def _add_alert(self, a: dict):
        icon = SEV_ICON.get(a["severity"], "•")
        it = QListWidgetItem(f"{icon} {time.strftime('%H:%M', time.localtime(a['time']))} "
                             f"{a['title']}: {a['text']}")
        it.setToolTip(a["text"])
        it.setData(256, json.dumps(a, ensure_ascii=False))
        self.alert_list.insertItem(0, it)
        while self.alert_list.count() > MAX_ALERTS:
            self.alert_list.takeItem(self.alert_list.count() - 1)
        self._update_alert_tab()
        if a["severity"] in ("alta", "media"):
            self._notify(a)
        if a["severity"] == "alta":
            self._chat("error", f"👁 Vigilante: {a['title']}. {a['text']} (doble clic en el "
                                "aviso, en la pestaña Avisos, para que lo analice)")

    def _notify(self, a: dict):
        if not shutil.which("notify-send"):
            return
        urgency = "critical" if a["severity"] == "alta" else "normal"
        try:
            subprocess.Popen(["notify-send", "-u", urgency, "-a", "Local AI Manager", "-i",
                              "security-high" if a["severity"] == "alta" else "security-medium",
                              "👁 " + a["title"], a["text"][:300]],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            pass

    def _update_alert_tab(self):
        n = self.alert_list.count()
        self.bottom_tabs.setTabText(1, f"Avisos ({n})" if n else "Avisos")

    def _clear_alerts(self):
        self.alert_list.clear()
        self._update_alert_tab()

    def _analyze_alert(self, item):
        if self.worker and self.worker.isRunning():
            return
        a = json.loads(item.data(256))
        self._start_turn(f"El vigilante ha dado este aviso: «{a['title']}: {a['text']}». "
                         "Analízalo con las herramientas y dime si es peligroso y qué hacer.")

    def _save_cfg(self):
        try:
            from nm_common import save_config
            save_config(self.cfg)
        except OSError:
            pass

    # ------------------------------------------------------------- aplicar
    def _apply_security(self):
        active = [e for e in self.tools.plan if e["enabled"]]
        if not active:
            return
        n_root = sum(bool(e.get("root")) for e in active)
        msg = f"¿Aplicar {len(active)} {'acción' if len(active) == 1 else 'acciones'}?\n\n" + \
            "\n".join(f"• {e['label']}" + (" 🔑" if e.get("root") else "") for e in active[:12])
        if len(active) > 12:
            msg += f"\n… y {len(active) - 12} más"
        if n_root:
            msg += (f"\n\n🔑 {n_root} necesitan root: se pedirá tu contraseña una sola vez.")
        msg += ("\n\nCuarentena, autoarranques y claves SSH se restauran desde la cuarentena, y "
                "los ajustes del kernel y de SSH se deshacen pidiéndoselo al asistente. Terminar "
                "un proceso, bloquear una IP, desactivar un servicio o actualizar no se deshace "
                "solo.")
        if QMessageBox.question(self, "Aplicar acciones", msg) != QMessageBox.Yes:
            return
        self.apply_btn.setEnabled(False)
        self.clear_btn.setEnabled(False)
        slow = any(e["kind"] in ("install_updates", "install_tool", "enable_auto_updates")
                   for e in active)
        self._chat("info", "Aplicando…" + (" (pide la contraseña)" if n_root else "")
                   + (" Las instalaciones con apt pueden tardar varios minutos." if slow else ""))
        entries = [dict(e) for e in active]
        tools = self.tools
        self._in_thread(lambda: nm_systools.apply_security(entries, tools.env, tools.helper),
                        lambda res, err: self._security_applied(entries, res, err))

    def _security_applied(self, entries, res, err):
        if err is not None:
            done, errors = [], [f"{type(err).__name__}: {err}"]
        else:
            done, errors = res
        for m in done:
            self._chat("info", "✓ " + m)
        for m in errors:
            self._chat("error", m)
        ids = {e["id"] for e in entries}
        self.tools.plan[:] = [e for e in self.tools.plan if e["id"] not in ids]
        if done:
            self.tools._live.clear()
            if any(e["kind"] in nm_sysaudit.ROOT_ACTIONS for e in entries):
                self.tools.snapshot = None          # ya no refleja el sistema
                self._refresh_sys_label()
        if self.messages:
            note = (f"(Nota del sistema: el usuario aplicó {len(done)} acciones"
                    + (f" y fallaron {len(errors)}" if errors else "") + ".\n"
                    + "\n".join(["Hecho: " + m for m in done] + ["Error: " + m for m in errors])
                    + ")")
            self.messages.append({"role": "user", "content": note})
        self._refresh_plan()

    # comandos para el usuario que SÍ tienen una acción en el plan (no ps, grep, kill ni escaneos)
    _CMDS = re.compile(
        r"\bsysctl\b|/etc/sysctl|\bufw\s+(?:enable|default|deny|allow|reject)\b|"
        r"\bapt(?:-get)?\s+(?:install|upgrade|full-upgrade|dist-upgrade)\b|"
        r"\bsystemctl\s+(?:disable|mask|stop)\b|sshd_config|unattended-upgrade|"
        r"rkhunter\s+--propupd", re.I)
    # frases que dan por hecho algo que solo está propuesto
    _DONE = re.compile(
        r"\b(?:acci(?:ón|ones) aplicadas?|se ha(?:n)? (?:terminado|aplicado|instalado|bloqueado|"
        r"desactivado|cambiado|eliminado|puesto)|he (?:terminado|aplicado|instalado|bloqueado|"
        r"desactivado|cambiado|eliminado)|terminad[oa] el proceso|ya (?:est[áa]n? |he )"
        r"(?:terminad|aplicad|instalad|bloquead|desactivad|hech))", re.I)

    # herramientas de consulta que el asistente debe llamar él, no pedirle al usuario
    _TOOLREF = re.compile(r"\b(process_info|check_file|read_system_file|list_processes|"
                          r"network_connections|persistence_check|login_activity|"
                          r"system_config)\b")

    def _sys_nudge(self, last: str, new_plan: list) -> bool:
        """Si el asistente acaba dándole al usuario comandos que tienen acción en el plan, sin
        proponer nada, o le pide que use una herramienta que puede llamar él, se le pide UNA vez
        por mensaje que lo haga. Devuelve True si ha relanzado el turno."""
        if getattr(self, "_sys_nudged", False) or getattr(self.worker, "stop_flag", False):
            return False
        tool = self._TOOLREF.search(last or "")
        if tool:
            self._sys_nudged = True
            QTimer.singleShot(0, lambda: self._start_turn(
                f"(Nota del sistema: le has pedido al usuario que use {tool.group(1)}, pero esa "
                "herramienta la llamas TÚ. Llámala ahora con lo que hay que comprobar y corrige tu "
                "respuesta con lo que salga, diciendo en una frase qué cambia. No le nombres "
                "herramientas al usuario.)",
                shown=f"🔧 Le pido que compruebe él mismo con {tool.group(1)}…"))
            return True
        if new_plan or not self._CMDS.search(last):
            return False
        self._sys_nudged = True
        QTimer.singleShot(0, lambda: self._start_turn(
            "(Nota del sistema: le has dado al usuario comandos para que los ejecute él. Lo que "
            "tenga acción (set_sysctl, enable_firewall, ssh_harden, install_updates, install_tool, "
            "enable_auto_updates, disable_service, update_scanner_baseline…) y haga falta de "
            "verdad, PROPÓNLO con propose_action para que lo apruebe en el plan. No propongas "
            "terminar procesos sin haberlos examinado con process_info. Si nada de eso hace falta "
            "ahora, contesta en una sola línea, sin show_plan.)",
            shown="🔧 Le pido que lo proponga en el plan en vez de darte comandos…"))
        return True

    # programas conocidos que un modelo puede «ver» sin que estén en el equipo
    _APPS = ("Spotify", "Steam", "Discord", "Slack", "Chrome", "Chromium", "Firefox", "Brave",
             "Vivaldi", "Microsoft Edge", "TeamViewer", "AnyDesk", "RustDesk", "Zoom", "Teams",
             "Skype", "Telegram", "WhatsApp", "Dropbox", "OneDrive", "Nextcloud",
             "Docker", "VirtualBox", "VMware", "OBS", "VLC", "Thunderbird", "LibreOffice", "GIMP",
             "Plex", "Transmission", "qBittorrent", "NordVPN", "ProtonVPN", "WireGuard",
             "OpenVPN", "Apache", "nginx", "MySQL", "PostgreSQL", "KDE Connect", "GSConnect",
             "Syncthing", "Jellyfin", "Minecraft", "Lutris", "Heroic", "Wine")

    def _sys_ungrounded(self, last: str) -> list[str]:
        """Programas conocidos que el asistente nombra y que no salen en ningún resultado de las
        herramientas ni en lo que ha escrito el usuario. Avisa si hay alguno."""
        seen = " ".join(str(m.get("content") or "") for m in self.messages
                        if m.get("role") in ("tool", "user")).lower()
        made_up = [a for a in self._APPS
                   if re.search(rf"(?<![\w-]){re.escape(a)}(?![\w-])", last or "", re.I)
                   and a.lower() not in seen and a.lower().replace(" ", "") not in seen]
        if made_up:
            names = ", ".join(made_up)
            self._chat("error", f"⚠ Ojo: el asistente nombra {names}, pero no aparece en nada de "
                                "lo que ha consultado de tu equipo: puede ser inventado.")
            self.messages.append({"role": "user", "content": (
                f"(Nota del sistema: has nombrado {names}, que no aparece en ningún resultado de "
                "las herramientas. No lo inventes: si lo dijiste como dato de este equipo, "
                "corrígelo en tu próxima respuesta.)")})
        return made_up

    def _sys_false_done(self, last: str) -> bool:
        """Si da por hecho algo mientras hay cambios sin aplicar, se avisa al usuario y se le
        recuerda al modelo. Devuelve True si ha avisado."""
        pending = [e for e in self.tools.plan if e["enabled"]]
        if not pending or not self._DONE.search(last or ""):
            return False
        self._chat("error", f"⚠ Ojo: aún no se ha aplicado nada. Hay {len(pending)} "
                            f"{'cambio' if len(pending) == 1 else 'cambios'} esperando en el plan; "
                            "solo se hacen si pulsas «Aplicar».")
        self.messages.append({"role": "user", "content": (
            "(Nota del sistema: nada de lo que hay en el plan se ha aplicado todavía. No lo des "
            "por hecho hasta recibir el resultado de «Aplicar».)")})
        return True

    def _shutdown_system(self):
        self.watch_timer.stop()
        self.sys_timer.stop()
        self.watcher = None
