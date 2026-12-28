"""PySide6 desktop controller for persistent Zaap sandbox instances."""

from __future__ import annotations

from html import escape
import os
from pathlib import Path
import re
import signal
import sys

from .instances import InstanceRecord, InstanceStore, active_interface_users, discover_egresses
from .app_store import ApplicationStore, StorageError
from .gpu import detect_hardware_gpu, GpuError
from .network import DEFAULT_EGRESS_DIR, load_egress_definition
from .paths import PROJECT_ROOT, state_root
from .profile import ProfileError, load_profiles


PROFILES_DIR = PROJECT_ROOT / "profiles"
GUI_STATE = state_root() / "gui-instances"
BASE_PROFILE_NAME = "example"
VNC_ENDPOINT_RE = re.compile(r"appsbx VNC: (127\.0\.0\.1::\d+) \(loopback only\)")

try:
    from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, QProcess, QProcessEnvironment, QIODevice, QSize, Qt, QTimer, Signal, Slot
    from PySide6.QtCore import QSettings, QPropertyAnimation, QThread
    from PySide6.QtGui import QColor, QIcon
    from .launcher_style import ElidedTitle, Choice, DARK, LIGHT, Panorama, button, icon, label, stylesheet
    from PySide6.QtWidgets import (
        QAbstractItemView, QApplication, QGraphicsOpacityEffect, QDialog, QDialogButtonBox, QFileDialog, QFrame,
        QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QLineEdit,
        QMainWindow, QMenu, QMessageBox, QPushButton, QProgressBar, QScrollArea, QSizePolicy, QTextEdit, QVBoxLayout, QWidget,
    )
    QT_AVAILABLE = True
except ModuleNotFoundError as error:
    if (error.name or "").split(".")[0] != "PySide6":
        raise
    QT_AVAILABLE = False


def _pid_alive(pid: int | None) -> bool:
    if pid is None or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


if QT_AVAILABLE:

    class InstanceListModel(QAbstractListModel):
        """Small Qt model backing the visible instance list."""

        def __init__(self, records: list[InstanceRecord] | None = None, parent: QObject | None = None):
            super().__init__(parent)
            self.records = records or []

        def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
            return 0 if parent.isValid() else len(self.records)

        def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
            if not index.isValid() or not 0 <= index.row() < len(self.records):
                return None
            record = self.records[index.row()]
            if role == Qt.ItemDataRole.DisplayRole:
                return f"{record.name} — {record.state}"
            if role == Qt.ItemDataRole.UserRole:
                return record
            return None

        def replace(self, records: list[InstanceRecord]) -> None:
            self.beginResetModel()
            self.records = records
            self.endResetModel()


    class InstanceController(QObject):
        recordChanged = Signal(str)
        message = Signal(str)
        processFinished = Signal(str, int)

        def __init__(self, store: InstanceStore, parent: QObject | None = None):
            super().__init__(parent)
            self.store = store
            self.gpu_mode = "hardware"
            self.processes: dict[str, QProcess] = {}
            self.pending_delete: set[str] = set()
            self.stopping: set[str] = set()
            self._shutting_down = False
            self._recover()

        def _record(self, key: str) -> InstanceRecord:
            for record in self.store.list():
                if record.key == key:
                    return record
            raise ProfileError("instance no longer exists")

        def shared_interface_users(self, record: InstanceRecord) -> list[InstanceRecord]:
            """Return active records using the same resolved host interface."""
            return active_interface_users(record, self.store.list(), DEFAULT_EGRESS_DIR)

        def _recover(self) -> None:
            for record in self.store.list():
                if record.pid and _pid_alive(record.pid):
                    if record.state == "Running" and record.error is None:
                        continue
                    record.state = "Running"
                    record.error = None
                elif record.state in {"Running", "Starting"}:
                    record.state = "Stopped"
                    record.pid = None
                    record.vnc_endpoint = None
                else:
                    continue
                self.store.update(record)

        def launch(self, record: InstanceRecord, *, private_game: bool = False) -> None:
            if record.key in self.processes:
                return
            if record.state in {"Running", "Starting"} or (record.pid and _pid_alive(record.pid)):
                return
            self.stopping.discard(record.key)
            process = None
            log = None
            try:
                command = [
                    str(PROJECT_ROOT / "sandboxctl"), "run",
                    "--profile", BASE_PROFILE_NAME,
                    "--instance-id", str(record.profile_id),
                    "--profile-name", record.profile_name,
                    "--identity-dir", str(self.store.identity_dir(record)),
                    "--mode", "real", "--egress", record.network, "--force-egress",
                    "--display", "host",
                    # OAuth opens in the staged private browser, in the same
                    # Bubblewrap/network namespace as Zaap. Never delegate
                    # authentication URLs to the host desktop.
                    "--url-broker", "browser",
                    "--gpu-mode", self.gpu_mode,
                    *( ["--private-game"] if private_game else [] ),
                    "--execute", "--",
                    "/opt/app/zaap",
                ]
                log_path = self.store._instance_dir(record.key) / "run.log"
                log_path.parent.mkdir(mode=0o700, exist_ok=True)
                log = log_path.open("a", encoding="utf-8")
                process = QProcess(self)
                process.setProgram(command[0])
                process.setArguments(command[1:])
                process.setWorkingDirectory(str(PROJECT_ROOT))
                environment = QProcessEnvironment()
                environment.insert("PATH", "/usr/bin:/bin")
                environment.insert("LANG", "C")
                environment.insert("LC_ALL", "C")
                environment.insert("PYTHONPATH", str(PROJECT_ROOT))
                # The GUI record and the CLI must resolve the same managed
                # state root. This is controller-only plumbing: Bubblewrap
                # clears the target application's environment afterwards.
                environment.insert("APPSBX_STATE_ROOT", str(state_root()))
                # These variables are available only to the host-side
                # controller/VNC viewer. runtime.execute() supplies a clean
                # environment to the sandboxed application.
                for name in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR",
                             "DBUS_SESSION_BUS_ADDRESS",
                             # Needed only to look up the default browser.
                             "HOME", "XDG_CURRENT_DESKTOP", "XDG_CONFIG_HOME",
                             "XDG_CONFIG_DIRS", "XDG_DATA_DIRS"):
                    value = os.environ.get(name)
                    if value:
                        environment.insert(name, value)
                # QProcess has no interactive terminal for sudo's password
                # prompt. Ask the desktop policy agent to authorize only the
                # already restricted root-owned network helper instead.
                environment.insert("APPSBX_PRIVILEGE_BACKEND", "pkexec")
                process.setProcessEnvironment(environment)
                process.setStandardOutputFile(str(log_path), QIODevice.OpenModeFlag.Append)
                process.setStandardErrorFile(str(log_path), QIODevice.OpenModeFlag.Append)
                process.readyReadStandardError.connect(lambda key=record.key: self._read_output(key))
                process.finished.connect(lambda code, _status, key=record.key: self._finished(key, code))
                process.errorOccurred.connect(lambda error, key=record.key: self._process_error(key, error))
                self.processes[record.key] = process
                record.state = "Starting"
                record.pid = None
                record.vnc_endpoint = None
                record.error = None
                self.store.update(record)
                process.start()
                if not process.waitForStarted(3000):
                    raise ProfileError(process.errorString() or "sandbox process could not start")
                record.pid = process.processId()
                if record.display_backend == "host":
                    # Host display mode has no VNC endpoint to announce.
                    record.state = "Running"
                self.store.update(record)
                self.recordChanged.emit(record.key)
                QTimer.singleShot(250, lambda key=record.key, path=log_path: self._poll_log(key, path))
                log.close()
            except Exception as exc:
                if process is not None and process.state() != QProcess.ProcessState.NotRunning:
                    process.terminate()
                if process is not None:
                    self.processes.pop(record.key, None)
                try:
                    if log is not None:
                        log.close()
                except OSError:
                    pass
                record.state = "Error"
                record.error = str(exc)
                record.pid = None
                self.store.update(record)
                self.message.emit(str(exc))
                self.recordChanged.emit(record.key)

        @Slot(str)
        def _read_output(self, key: str) -> None:
            process = self.processes.get(key)
            if process is None:
                return
            data = bytes(process.readAllStandardError()).decode("utf-8", "replace")
            match = VNC_ENDPOINT_RE.search(data)
            if match:
                record = self._record(key)
                record.vnc_endpoint = match.group(1)
                record.state = "Running"
                self.store.update(record)
                self.recordChanged.emit(key)

        def _poll_log(self, key: str, path: Path) -> None:
            process = self.processes.get(key)
            if process is None:
                return
            try:
                text = path.read_text(encoding="utf-8", errors="replace")[-20_000:]
            except OSError:
                text = ""
            match = VNC_ENDPOINT_RE.search(text)
            if match:
                record = self._record(key)
                if record.vnc_endpoint != match.group(1):
                    record.vnc_endpoint = match.group(1)
                    record.state = "Running"
                    self.store.update(record)
                    self.recordChanged.emit(key)
            if process.state() != QProcess.ProcessState.NotRunning:
                QTimer.singleShot(500, lambda: self._poll_log(key, path))

        def _process_error(self, key: str, error: QProcess.ProcessError) -> None:
            if error == QProcess.ProcessError.FailedToStart:
                record = self._record(key)
                record.state = "Error"
                record.error = "sandboxctl could not be started"
                self.store.update(record)
                self.recordChanged.emit(key)

        def _finished(self, key: str, code: int) -> None:
            process = self.processes.pop(key, None)
            intentional_stop = key in self.stopping or self._shutting_down
            self.stopping.discard(key)
            record = self._record(key)
            record.pid = None
            record.vnc_endpoint = None
            if key in self.pending_delete:
                self.pending_delete.remove(key)
                try:
                    self.store.delete(record)
                except Exception as exc:
                    record.state = "Error"
                    record.error = str(exc)
                    self.store.update(record)
                    self.message.emit(str(exc))
            else:
                record.state = "Stopped" if code == 0 or intentional_stop else "Error"
                record.error = None if record.state == "Stopped" else f"sandboxctl exited with status {code}"
                self.store.update(record)
            self.processFinished.emit(key, code)
            self.recordChanged.emit(key)

        def shutdown(self) -> None:
            """Stop controller-owned launches before Qt destroys QProcess objects."""
            if self._shutting_down:
                return
            self._shutting_down = True
            for key, process in list(self.processes.items()):
                self.stopping.add(key)
                try:
                    if process.state() != QProcess.ProcessState.NotRunning:
                        process.terminate()
                        if not process.waitForFinished(8000):
                            process.kill()
                            process.waitForFinished(3000)
                except RuntimeError:
                    # The C++ object may already be gone during interpreter
                    # shutdown; the normal finished path has no object call.
                    pass
                try:
                    record = self._record(key)
                    record.pid = None
                    record.vnc_endpoint = None
                    record.state = "Stopped"
                    record.error = None
                    self.store.update(record)
                except (ProfileError, RuntimeError):
                    pass
            self.processes.clear()

        def _kill_if_running(self, key: str, process: QProcess) -> None:
            if self.processes.get(key) is not process:
                return
            try:
                if process.state() != QProcess.ProcessState.NotRunning:
                    process.kill()
            except RuntimeError:
                pass

        def stop(self, record: InstanceRecord) -> None:
            process = self.processes.get(record.key)
            if process is not None:
                self.stopping.add(record.key)
                try:
                    process.terminate()
                except RuntimeError:
                    return
                QTimer.singleShot(5000, lambda key=record.key, child=process: self._kill_if_running(key, child))
                return
            if record.pid and _pid_alive(record.pid):
                try:
                    os.kill(record.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            record.vnc_endpoint = None
            record.state = "Stopped"
            self.store.update(record)
            self.recordChanged.emit(record.key)
            if record.pid:
                QTimer.singleShot(1000, lambda key=record.key: self._finish_external_stop(key))

        def _finish_external_stop(self, key: str) -> None:
            try:
                record = self._record(key)
            except ProfileError:
                return
            if record.pid and _pid_alive(record.pid):
                QTimer.singleShot(1000, lambda: self._finish_external_stop(key))
                return
            record.pid = None
            self.store.update(record)
            if key in self.pending_delete:
                self.pending_delete.remove(key)
                self.delete(record)
                return
            self.recordChanged.emit(key)

        def delete(self, record: InstanceRecord) -> None:
            if record.key in self.processes or (record.pid and _pid_alive(record.pid)):
                self.pending_delete.add(record.key)
                self.stop(record)
                return
            try:
                self.store.delete(record)
            except (ProfileError, OSError) as exc:
                self.message.emit(str(exc))
            self.recordChanged.emit(record.key)

        def log_text(self, record: InstanceRecord) -> str:
            path = self.store._instance_dir(record.key) / "run.log"
            try:
                return path.read_text(encoding="utf-8", errors="replace")[-100_000:]
            except OSError:
                return "No log is available yet."


    class StorageJob(QThread):
        """Run filesystem operations without blocking the Qt event dispatcher."""
        def __init__(self, operation):
            super().__init__()
            self.operation = operation
            self.error = None
            self.result = None

        def run(self):
            try:
                self.result = self.operation()
            except Exception as exc:
                self.error = exc


    class StorageProgress(QDialog):
        def __init__(self, parent, title):
            super().__init__(parent)
            self.setWindowTitle("AppSBX")
            self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
            self.setFixedWidth(400)
            layout = QVBoxLayout(self)
            layout.setContentsMargins(24, 22, 24, 22)
            layout.setSpacing(16)
            layout.addWidget(label(title, "title"))
            progress = QProgressBar()
            progress.setRange(0, 0)
            layout.addWidget(progress)
            layout.addWidget(label("Keep AppSBX open while files are checked and copied.", "muted", wrap=True))

        def reject(self):
            # A copy cannot be abandoned while a worker owns the store.
            pass


    class LogDialog(QDialog):
        def __init__(self, title, text, parent=None):
            super().__init__(parent)
            self.setWindowTitle(title)
            self.resize(720, 520)
            layout = QVBoxLayout(self)
            layout.setContentsMargins(22, 20, 22, 20)
            layout.setSpacing(14)
            layout.addWidget(label("Sandbox details", "heading"))
            editor = QTextEdit(self)
            editor.setReadOnly(True)
            editor.setPlainText(text)
            editor.setObjectName("detailsLog")
            layout.addWidget(editor)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            buttons.rejected.connect(self.reject)
            layout.addWidget(buttons)


    class DeleteRealmDialog(QDialog):
        def __init__(self, record, parent=None):
            super().__init__(parent)
            self.setWindowTitle("Delete sandbox")
            self.setFixedWidth(440)
            layout = QVBoxLayout(self)
            layout.setContentsMargins(26, 24, 26, 24)
            layout.setSpacing(16)
            layout.addWidget(label("Delete sandbox?", "heading"))
            layout.addWidget(label(f"This permanently removes {record.name}, including its private "
                                   "identity, saved logins and local game data.", "muted", wrap=True))
            actions = QHBoxLayout()
            cancel = button("Cancel", "", self.reject)
            cancel.setDefault(True)
            actions.addStretch()
            actions.addWidget(cancel)
            actions.addWidget(button("Delete sandbox", "danger", self.accept))
            layout.addLayout(actions)


    class RealmNameDialog(QDialog):
        def __init__(self, title, prompt, value, parent=None):
            super().__init__(parent)
            self.setWindowTitle(title)
            self.setFixedWidth(426)
            layout = QVBoxLayout(self)
            layout.setContentsMargins(24, 24, 24, 24)
            layout.setSpacing(12)
            layout.addWidget(label(title, "heading"))
            if not title.startswith("Rename"):
                description = ("This copies settings only. Identity, logins and local data start fresh."
                               if title.startswith("Clone") else
                               "Your sandbox gets its own identity, storage and sign-in session.")
                layout.addWidget(label(description, "muted", wrap=True))
            layout.addSpacing(8)
            layout.addWidget(label(prompt, "mini"))
            self.field = QLineEdit(value)
            self.field.setAccessibleName(prompt)
            self.field.setMaxLength(48)
            self.field.selectAll()
            layout.addWidget(self.field)
            self.route = None
            if title.startswith("Create"):
                self.route = Choice("Network path")
                for name, display in parent.egresses:
                    self.route.addItem(display, name)
                layout.addWidget(label("Network path", "mini"))
                layout.addWidget(self.route)
            layout.addSpacing(10)
            actions = QHBoxLayout()
            actions.addStretch()
            actions.addWidget(button("Cancel", "", self.reject))
            confirm = button(title.split()[0], "primary", self.accept)
            confirm.setDefault(True)
            self.field.textChanged.connect(lambda text: confirm.setEnabled(bool(text.strip())))
            actions.addWidget(confirm)
            layout.addLayout(actions)

        def text(self):
            return self.field.text()


    class InstanceCard(QFrame):
        networkChanged = Signal(str, str)
        launchClicked = Signal(str)
        stopClicked = Signal(str)
        cloneClicked = Signal(str)
        renameClicked = Signal(str)
        deleteClicked = Signal(str)
        detailsClicked = Signal(str)
        servicesClicked = Signal(str)

        def __init__(self, record, egresses, interface_users, palette, parent=None):
            super().__init__(parent)
            self.record = record
            self.setObjectName("row")
            layout = QHBoxLayout(self)
            layout.setContentsMargins(18, 14, 12, 14)
            layout.setSpacing(14)
            symbols = (("mountain", "#68dec5"), ("bolt", "#ffc580"), ("leaf", "#b3db88"),
                       ("compass", "#87baff"), ("star", "#c1a1ff"), ("shield", "#f998ab"))
            symbol, tint = symbols[(record.profile_id - 1) % len(symbols)]
            avatar = QLabel()
            avatar.setPixmap(icon(symbol, tint, 25).pixmap(25, 25))
            avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
            avatar.setFixedSize(46, 46)
            avatar.setStyleSheet(f"background: {QColor(tint).darker(355).name()}; border-radius: 12px")
            layout.addWidget(avatar)
            info = QVBoxLayout()
            info.setSpacing(3)
            title = ElidedTitle(record.name)
            title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            title.setToolTip(record.name)
            self.status = label("●  " + record.state, "status")
            self.status.setProperty("state", record.state.lower())
            info.addWidget(title)
            info.addWidget(self.status)
            layout.addLayout(info, 1)
            routes = QVBoxLayout()
            routes.setSpacing(2)
            self.network = Choice(f"Network for {record.name}")
            self.network.setMinimumWidth(138)
            self.network.setMaximumWidth(250)
            for name, display in egresses:
                short = re.sub(r"^(.+) \(.*: ([^()]+)\)$", r"\1  ·  \2", display)
                self.network.addItem(short.removesuffix(" (detected interface)"), name)
                self.network.setItemData(self.network.count() - 1, display, Qt.ItemDataRole.ToolTipRole)
            current = self.network.findData(record.network)
            self.network.setCurrentIndex(current)
            self.network.setPlaceholderText("Select network")
            self.network.setToolTip(self.network.itemData(current, Qt.ItemDataRole.ToolTipRole) if current >= 0
                                    else f"Unavailable network: {record.network}")
            self.network.currentIndexChanged.connect(
                lambda _: self.networkChanged.emit(record.key, self.network.currentData()))
            routes.addWidget(self.network)
            if record.network in interface_users:
                routes.addWidget(label("Shared network", "warning"))
            layout.addLayout(routes, 1)
            running = record.state in {"Running", "Starting"} or record.pid is not None
            self.launch = button(" Launch", "primary", lambda: self.launchClicked.emit(record.key))
            self.launch.setIcon(icon("play", "#0d2b29", 15))
            self.launch.setEnabled(not running and current >= 0)
            self.launch.setVisible(not running)
            if current < 0:
                self.launch.setToolTip("Select an available network before launching.")
            self.stop = button(" Stop", "danger", lambda: self.stopClicked.emit(record.key))
            self.stop.setIcon(icon("stop", palette["error"], 15))
            self.stop.setEnabled(running)
            self.stop.setVisible(running)
            for action in (self.launch, self.stop):
                action.setFixedWidth(112)
                action.setAccessibleName(f"{action.text().strip()} {record.name}")
                layout.addWidget(action)
            more = QPushButton()
            more.setObjectName("more")
            more.setIcon(icon("more", palette["muted"], 20))
            more.setIconSize(QSize(20, 20))
            more.setAccessibleName(f"Actions for {record.name}")
            more.setToolTip("Sandbox actions")
            menu = QMenu(more)
            menu.addAction("Host Services", lambda: self.servicesClicked.emit(record.key))
            menu.addAction("Details and log", lambda: self.detailsClicked.emit(record.key))
            menu.addAction("Rename", lambda: self.renameClicked.emit(record.key))
            menu.addAction("Clone", lambda: self.cloneClicked.emit(record.key))
            menu.addSeparator()
            menu.addAction("Delete sandbox…", lambda: self.deleteClicked.emit(record.key))
            more.setMenu(menu)
            layout.addWidget(more)
            self.network.setEnabled(not running and bool(egresses))
            self.setToolTip(record.error or "")



    class MainWindow(QMainWindow):
        SECTIONS = {"realms": "Library", "network": "Network", "activity": "Activity", "settings": "Settings"}

        def __init__(self):
            super().__init__()
            self.setWindowTitle("AppSBX")
            self.setWindowIcon(icon("brand", "#61e3bf", 32))
            self.resize(1180, 760)
            self.setMinimumSize(760, 540)
            profiles = load_profiles(PROFILES_DIR)
            if BASE_PROFILE_NAME not in profiles:
                raise ProfileError(f"missing base profile: {BASE_PROFILE_NAME}")
            self.egresses = discover_egresses(DEFAULT_EGRESS_DIR)
            self.store = InstanceStore(GUI_STATE, PROFILES_DIR, profiles[BASE_PROFILE_NAME])
            self.application_store = ApplicationStore(state_root())
            self.section = "realms"
            self.model = InstanceListModel(parent=self)
            self.controller = InstanceController(self.store, self)
            self.private_game_updates = set()
            self.storage_busy = False
            self.controller.recordChanged.connect(lambda _: self.refresh())
            self.controller.processFinished.connect(self._private_game_finished)
            self.controller.message.connect(lambda message: QMessageBox.warning(self, "Sandbox", message))
            self.preferences = QSettings(str(GUI_STATE / "appearance.ini"), QSettings.Format.IniFormat)
            self.compact = False

            central = QWidget()
            self.setCentralWidget(central)
            root = QHBoxLayout(central)
            root.setContentsMargins(0, 0, 0, 0)
            root.setSpacing(0)
            self.sidebar = QFrame()
            self.sidebar.setObjectName("sidebar")
            root.addWidget(self.sidebar)
            self._build_sidebar()
            self.page = QWidget()
            self.page.setObjectName("page")
            root.addWidget(self.page, 1)
            self.content = QVBoxLayout(self.page)
            self.content.setSpacing(18)
            self._build_library()
            self._build_settings()
            self._build_overview()
            self._adapt()
            self.set_theme(self.preferences.value("theme", "dark"), save=False)
            self.show_section("realms")
            self._apply_egresses(self.egresses)
            self.egress_timer = QTimer(self)
            self.egress_timer.setInterval(5000)
            self.egress_timer.timeout.connect(self.refresh_egresses)
            self.egress_timer.start()

        def _build_sidebar(self):
            self.side = QVBoxLayout(self.sidebar)
            self.side.setSpacing(7)
            brand = QHBoxLayout()
            brand.setSpacing(10)
            mark = QLabel()
            mark.setPixmap(icon("brand", "#61e3bf", 33).pixmap(33, 33))
            mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
            mark.setFixedSize(46, 44)
            brand.addWidget(mark)
            self.logo = label("AppSBX", "logo")
            brand.addWidget(self.logo)
            brand.addStretch()
            self.side.addLayout(brand)
            self.side.addSpacing(26)
            self.navigation = {}
            for key, title in self.SECTIONS.items():
                nav = button("  " + title, "nav", lambda checked=False, k=key: self.show_section(k))
                nav.setCheckable(True)
                nav.setIconSize(QSize(20, 20))
                nav.setToolTip(title)
                nav.setAccessibleName(title)
                self.side.addWidget(nav)
                self.navigation[key] = nav
            self.side.addStretch()
            self.system = QFrame()
            system_layout = QVBoxLayout(self.system)
            system_layout.setContentsMargins(14, 0, 0, 12)
            system_layout.setSpacing(9)
            system_layout.addWidget(label("SESSION", "caption"))
            self.running_stat = label("", "muted")
            self.network_stat = label("", "muted")
            system_layout.addWidget(self.running_stat)
            system_layout.addWidget(self.network_stat)
            self.side.addWidget(self.system)
            line = QFrame()
            line.setObjectName("divider")
            line.setFixedHeight(1)
            self.side.addWidget(line)
            self.theme_button = button("", "nav", self.toggle_theme)
            self.theme_button.setIconSize(QSize(20, 20))
            self.side.addWidget(self.theme_button)

        def _build_library(self):
            self.hero = Panorama()
            banner = QVBoxLayout(self.hero)
            banner.setSpacing(6)
            banner.setContentsMargins(32, 12, 24, 12)
            banner.addStretch()
            self.hero_title = label("Ankama Launcher", "heroTitle")
            banner.addWidget(self.hero_title)
            self.description = label("Separate logins, local files and network paths.", "heroDescription")
            banner.addWidget(self.description)
            banner.addSpacing(15)
            self.new_button = button("  New sandbox", "primary", self.new_instance)
            self.new_button.setIcon(icon("plus", "#0d2b29", 19))
            self.new_button.setIconSize(QSize(19, 19))
            self.new_button.setMinimumSize(158, 42)
            banner.addWidget(self.new_button, 0, Qt.AlignmentFlag.AlignLeft)
            banner.addStretch()
            self.content.addWidget(self.hero)
            header = QHBoxLayout()
            header.setSpacing(10)
            self.heading = label("", "heading")
            header.addWidget(self.heading)
            header.addStretch()
            self.search = QLineEdit()
            self.search.setPlaceholderText("Search sandboxes")
            self.search.setAccessibleName("Search sandboxes")
            self.search.setClearButtonEnabled(True)
            self.search.setFixedWidth(210)
            self.search_icon = self.search.addAction(QIcon(), QLineEdit.ActionPosition.LeadingPosition)
            self.search.textChanged.connect(self.refresh)
            header.addWidget(self.search)
            self.sort = Choice("Sort by")
            self.sort.setFixedWidth(124)
            self.sort.addItem("Name", "name")
            self.sort.addItem("Status", "status")
            self.sort.currentIndexChanged.connect(self.refresh)
            header.addWidget(self.sort)
            self.content.addLayout(header)
            self.notice = label("", "muted", wrap=True)
            self.content.addWidget(self.notice)
            self.list_widget = QListWidget()
            self.list_widget.setAccessibleName("Sandboxes")
            self.list_widget.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
            self.list_widget.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
            self.list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.content.addWidget(self.list_widget, 1)
            self.empty = QWidget()
            empty = QVBoxLayout(self.empty)
            empty.setSpacing(10)
            empty.addStretch()
            self.empty_icon = QLabel()
            self.empty_title = label("", "title")
            self.empty_hint = label("", "muted", wrap=True)
            for widget in (self.empty_icon, self.empty_title, self.empty_hint):
                widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
                empty.addWidget(widget)
            self.empty_action = button("", "", self._empty_action)
            empty.addWidget(self.empty_action, 0, Qt.AlignmentFlag.AlignCenter)
            empty.addStretch()
            self.content.addWidget(self.empty, 1)

        def _scroll_area(self):
            scroll = QScrollArea()
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            body = QWidget()
            body.setObjectName("scrollContent")
            scroll.setWidget(body)
            layout = QVBoxLayout(body)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(12)
            self.content.addWidget(scroll, 1)
            return scroll, layout

        def _build_settings(self):
            self.settings, layout = self._scroll_area()
            graphics = QFrame()
            graphics.setObjectName("panel")
            grid = QGridLayout(graphics)
            grid.setContentsMargins(20, 18, 20, 18)
            grid.setHorizontalSpacing(12)
            grid.setVerticalSpacing(14)
            grid.addWidget(label("Graphics", "title"), 0, 0)
            self.graphics = Choice("Graphics for new launches")
            self.graphics.addItem("Hardware", "hardware")
            self.graphics.addItem("Software", "software")
            self.graphics.currentIndexChanged.connect(self._choose_graphics)
            self.graphics.setFixedWidth(156)
            grid.addWidget(self.graphics, 0, 1)
            try:
                detect_hardware_gpu()
                status = "GPU detected · unverified"
            except (GpuError, OSError):
                status = "GPU unavailable"
            self.gpu_stat = label(status, "muted")
            grid.addWidget(self.gpu_stat, 1, 0)
            self.test_gpu = button("Test GLX", "", self._test_glx)
            self.test_gpu.setToolTip("Check hardware GLX with the host display and one render node")
            self.glx_process = QProcess(self)
            self.glx_process.setWorkingDirectory(str(PROJECT_ROOT))
            self.glx_process.finished.connect(self._glx_finished)
            self.glx_process.errorOccurred.connect(self._glx_error)
            grid.addWidget(self.test_gpu, 1, 1)
            layout.addWidget(graphics)
            files = QFrame()
            files.setObjectName("panel")
            storage = QVBoxLayout(files)
            storage.setContentsMargins(20, 18, 20, 18)
            storage.setSpacing(14)
            storage.addWidget(label("Application files", "title"))
            self.info_panel = QTextEdit()
            self.info_panel.setReadOnly(True)
            self.info_panel.setObjectName("storageSummary")
            self.info_panel.setMinimumHeight(132)
            self.info_panel.setMaximumHeight(145)
            self.info_panel.setAccessibleName("Managed application paths")
            storage.addWidget(self.info_panel)
            actions = QHBoxLayout()
            self.launcher_button = QPushButton("Choose launcher")
            self.launcher_button.setObjectName("primary")
            sources = QMenu(self.launcher_button)
            sources.addAction("Extracted AppDir…", lambda: self.choose_launcher(False))
            sources.addAction("AppImage file…", lambda: self.choose_launcher(True))
            self.launcher_button.setMenu(sources)
            self.prepare_game_button = button("Prepare shared game", "", self.prepare_shared_game)
            self.update_game_button = button("Update shared game…", "", self.update_shared_game)
            for control in (self.launcher_button, self.prepare_game_button, self.update_game_button):
                actions.addWidget(control)
            actions.addStretch()
            storage.addLayout(actions)
            layout.addWidget(files)
            layout.addStretch()

        def _build_overview(self):
            self.overview, self.events = self._scroll_area()
            self.events.setAlignment(Qt.AlignmentFlag.AlignTop)

        def _populate_overview(self):
            while self.events.count():
                self.events.takeAt(0).widget().deleteLater()
            if self.section == "network":
                for name, display in self.egresses:
                    users = [r.name for r in self.model.records if r.network == name and r.state in {"Running", "Starting"}]
                    self._entry("network", display, "Active sandboxes: " + (", ".join(users) or "None"))
                if not self.egresses:
                    self._entry("network", "No available network paths",
                                "Check your connection and configured egress definitions. This list refreshes automatically.")
            else:
                for r in self.model.records:
                    self._entry("box", r.name, r.state + (f" · {r.error}" if r.error else ""), r.key)
                if not self.model.records:
                    self._entry("activity", "No activity yet", "Create a sandbox in your library to get started.")

        def _entry(self, symbol, title, text, key=None):
            panel = QFrame()
            panel.setObjectName("panel")
            row = QHBoxLayout(panel)
            row.setContentsMargins(20, 18, 20, 18)
            row.setSpacing(16)
            badge = QLabel()
            badge.setPixmap(icon(symbol, self.colors["accent"], 24).pixmap(24, 24))
            row.addWidget(badge)
            lines = QVBoxLayout()
            lines.addWidget(label(title, "title", wrap=True))
            lines.addWidget(label(text, "muted", wrap=True))
            row.addLayout(lines, 1)
            if key:
                row.addWidget(button("Details and log", "", lambda: self.details(key)))
            self.events.addWidget(panel)

        def _adapt(self):
            self.compact = self.width() < 1000
            compact = self.compact
            self.sidebar.setFixedWidth(76 if compact else 215)
            pad = 12 if compact else 16
            self.side.setContentsMargins(pad, 22, pad, 16)
            self.logo.setVisible(not compact)
            self.system.setVisible(not compact)
            for key, nav in self.navigation.items():
                nav.setText("" if compact else "  " + self.SECTIONS[key])
            self.theme_button.setText("" if compact else "  " + self.theme_button.toolTip())
            pad = 20 if compact else 32
            self.content.setContentsMargins(pad, pad, pad, 12)
            self.hero.setFixedHeight(max(168, min(268, int(self.height() * .31), int((self.width() - self.sidebar.width() - 2 * pad) * .27))))
            self.hero_title.setProperty("compact", compact or self.height() < 630)
            self.hero_title.style().unpolish(self.hero_title)
            self.hero_title.style().polish(self.hero_title)
            self.description.setVisible(self.height() >= 630 and self.width() >= 875)
            self.search.setFixedWidth(184 if compact else 218)

        def resizeEvent(self, event):
            super().resizeEvent(event)
            if hasattr(self, "hero"):
                self._adapt()

        def toggle_theme(self):
            self.set_theme("light" if self.theme == "dark" else "dark")

        def set_theme(self, theme, save=True):
            self.theme = "light" if theme == "light" else "dark"
            if save:
                self.preferences.setValue("theme", self.theme)
            self.colors = DARK if self.theme == "dark" else LIGHT
            self.setStyleSheet(stylesheet(self.colors))
            target = "Light mode" if self.theme == "dark" else "Dark mode"
            self.theme_button.setToolTip(target)
            self.theme_button.setAccessibleName(target)
            self.theme_button.setText("" if self.compact else "  " + target)
            self.theme_button.setIcon(icon("sun" if self.theme == "dark" else "moon", self.colors["muted"]))
            self.search_icon.setIcon(icon("search", self.colors["muted"]))
            for i in range(self.sort.count()):
                self.sort.setItemIcon(i, icon("sort", self.colors["muted"]))
            if self.heading.text():
                self.show_section(self.section)

        def show_section(self, section):
            changed = self.section != section
            self.section = section
            for key, nav in self.navigation.items():
                nav.setChecked(key == section)
                nav.setIcon(icon(key, self.colors["accent" if key == section else "muted"], 20))
            library = section == "realms"
            settings = section == "settings"
            for widget in (self.hero, self.new_button, self.search, self.sort):
                widget.setVisible(library)
            for widget in (self.settings, self.launcher_button, self.prepare_game_button, self.update_game_button):
                widget.setVisible(settings)
            self.overview.setVisible(not library and not settings)
            self.heading.setText("Sandboxes" if library else self.SECTIONS[section])
            self.refresh()
            if changed and self.isVisible():
                # Brief fade only when navigating. Release the effect at rest.
                effect = QGraphicsOpacityEffect(self.page)
                self.page.setGraphicsEffect(effect)
                fade = QPropertyAnimation(effect, b"opacity", effect)
                fade.setDuration(145)
                fade.setStartValue(.68)
                fade.setEndValue(1.0)
                fade.finished.connect(lambda: self.page.setGraphicsEffect(None))
                fade.start()

        def _choose_graphics(self, index):
            self.controller.gpu_mode = self.graphics.itemData(index)

        def _test_glx(self):
            self.test_gpu.setEnabled(False)
            self.gpu_stat.setText("Testing GLX…")
            self.glx_process.start(sys.executable, ["-m", "appsbx.diagnostic", "--graphics", "glx"])

        def _glx_finished(self, code, status):
            success = status == QProcess.ExitStatus.NormalExit and code == 0
            self.gpu_stat.setText("GLX verified" if success else "GLX not verified")
            if self.glx_process.isOpen():
                details = bytes(self.glx_process.readAllStandardError()).decode(errors="replace")
                self.gpu_stat.setToolTip(details[-512:])
                self.glx_process.readAllStandardOutput()
            self.test_gpu.setEnabled(True)

        def _glx_error(self, error):
            self.gpu_stat.setText("GLX not verified")
            self.test_gpu.setEnabled(True)

        def _copy_files(self, title, operation):
            if self.storage_busy:
                raise StorageError("Another copy is already running.")
            dialog = StorageProgress(self, title)
            job = StorageJob(operation)
            job.finished.connect(dialog.accept)
            self.storage_busy = True
            try:
                job.start()
                dialog.exec()
            finally:
                job.wait()
                dialog.deleteLater()
                self.storage_busy = False
            if job.error is not None:
                raise job.error
            return job.result

        def choose_launcher(self, image=False):
            """Stage a launcher selected through the native file chooser."""
            if image:
                path, _ = QFileDialog.getOpenFileName(
                    self, "Select Ankama Launcher AppImage", str(Path.home()),
                    "AppImage files (*.AppImage *.appimage);;All files (*)",
                )
            else:
                path = QFileDialog.getExistingDirectory(
                    self, "Select extracted Ankama Launcher AppDir", str(Path.home()),
                    QFileDialog.Option.ShowDirsOnly,
                )
            if not path:
                return
            selected = Path(path)
            try:
                staged = self._copy_files("Adding launcher…", lambda: self.application_store.stage_launcher(selected))
            except (OSError, ProfileError) as exc:
                QMessageBox.critical(self, "Launcher not added", str(exc))
                return
            QMessageBox.information(self, "Launcher ready", f"The launcher was copied into managed storage:\n{staged}")
            self.show_section("settings")

        @Slot()
        def prepare_shared_game(self) -> None:
            """Publish one verified, downloaded game payload for stopped realms."""
            records = self.store.list()
            if any(record.state in {"Running", "Starting"} for record in records):
                QMessageBox.warning(self, "Shared game is busy", "Stop every sandbox before preparing or updating shared game files.")
                return
            for record in records:
                try:
                    home = self.store.identity_dir(record) / "home"
                    game = self._copy_files("Preparing game…", lambda: self.application_store.import_retro(home))
                except StorageError as exc:
                    QMessageBox.warning(self, "Storage unavailable", str(exc))
                    return
                except ProfileError:
                    continue
                QMessageBox.information(
                    self,
                    "Shared game ready",
                    "Verified Dofus files are ready as a private game seed for new sandboxes.\n\n"
                    "Each sandbox receives its own writable game view, so Zaap can keep its release "
                    "state and updates separate.\n\n"
                    f"Managed seed: {game}",
                )
                self.show_section("settings")
                return
            QMessageBox.warning(self, "No downloaded game found", "Download Dofus once through Zaap in a sandbox, close it, then choose Prepare shared game.")

        @Slot()
        def update_shared_game(self) -> None:
            """Start one private update session, then atomically publish it."""
            records = self.store.list()
            if any(record.state in {"Running", "Starting"} for record in records):
                QMessageBox.warning(self, "Shared game is busy", "Stop every sandbox before starting a coordinated game update.")
                return
            if not records:
                QMessageBox.warning(self, "No sandbox available", "Create a sandbox first.")
                return
            record = records[0]
            answer = QMessageBox.question(
                self, "Update shared game",
                f"Zaap will open in {record.name} with its private game directory. Download the update and close Zaap. AppSBX will check the files and use them for new installs. Existing private installations stay unchanged.",
                QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Open,
                QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Open:
                return
            self.private_game_updates.add(record.key)
            self.controller.launch(record, private_game=True)

        @Slot(str, int)
        def _private_game_finished(self, key: str, code: int) -> None:
            if key not in self.private_game_updates:
                return
            self.private_game_updates.remove(key)
            if code != 0:
                QMessageBox.warning(self, "Game update was not published", "The private update session did not exit cleanly.")
                return
            try:
                record = self._record(key)
                home = self.store.identity_dir(record) / "home"
                game = self._copy_files("Publishing update…", lambda: self.application_store.import_retro(home))
            except (ProfileError, StopIteration) as exc:
                QMessageBox.warning(self, "Game update was not published", str(exc))
                return
            QMessageBox.information(self, "Shared game updated", f"Game files are ready for new installations:\n{game}")
            self.show_section("settings")

        def closeEvent(self, event) -> None:
            if self.storage_busy:
                event.ignore()
                return
            if self.glx_process.state() != QProcess.ProcessState.NotRunning:
                self.glx_process.terminate()
                if not self.glx_process.waitForFinished(3000):
                    event.ignore()
                    return
            self.controller.shutdown()
            event.accept()

        def _empty_action(self):
            if self.search.text():
                self.search.clear()
            elif not self.egresses:
                self.show_section("network")
            else:
                self.new_instance()

        def refresh(self):
            records = self.store.list()
            self.model.replace(records)
            running = sum(r.state in {"Running", "Starting"} or r.pid is not None for r in records)
            self.running_stat.setText(f"{running} running")
            self.network_stat.setText(f"{len(self.egresses)} network path" + ("" if len(self.egresses) == 1 else "s"))
            self.new_button.setEnabled(bool(self.egresses))
            self.new_button.setToolTip("" if self.egresses else "Connect a network path first")
            library = self.section == "realms"
            self.notice.setVisible(not library or (bool(records) and not self.egresses))
            if not library:
                self.list_widget.hide()
                self.empty.hide()
                self.notice.setText({
                    "settings": "Choose graphics for new launches in this session and manage application files.",
                    "network": "Each sandbox uses its selected network path. There is no automatic fallback.",
                    "activity": "Current status and runtime logs for each sandbox.",
                }[self.section])
                if self.section == "settings":
                    try:
                        launcher = self.application_store.launcher_root()
                        game = self.application_store.game_root()
                        launcher_text = str(launcher) if launcher else "Choose an extracted AppDir or an official AppImage."
                        game_text = str(game) if game else "Download Dofus in a sandbox and close it before preparing the game."
                        muted = self.colors["muted"]
                        self.info_panel.setHtml(
                            f'<span style="font-weight:700; font-size:11px; color:{muted}">ANKAMA LAUNCHER PATH</span>'
                            f'<br>{escape(launcher_text)}<br><br>'
                            f'<span style="font-weight:700; font-size:11px; color:{muted}">SHARED GAME</span>'
                            f'<br>{escape(game_text)}'
                        )
                    except (ProfileError, OSError) as exc:
                        self.info_panel.setPlainText(f"Could not read managed storage.\n{exc}")
                else:
                    self._populate_overview()
                return
            self.notice.setText("No network paths available. Check Network before launching.")
            position = self.list_widget.verticalScrollBar().value()
            self.list_widget.clear()
            query = self.search.text().strip().casefold()
            matches = [r for r in records if query in r.name.casefold() or query in r.profile_name.casefold()]
            by_status = self.sort.currentData() == "status"
            matches.sort(key=lambda r: (by_status and r.state not in {"Running", "Starting"}, r.name.casefold()))
            self.list_widget.setVisible(bool(matches))
            self.empty.setVisible(not matches)
            if not matches:
                if query:
                    symbol, title, hint, action = "search", "No matches", "Try a different sandbox name.", "Clear search"
                elif not self.egresses:
                    symbol, title, hint, action = ("network", "Connect a network path",
                        "A network path is required before creating a sandbox.", "View network")
                else:
                    symbol, title, hint, action = ("box", "Create your first sandbox",
                        "Choose a name and a network path to get started.", "Create sandbox")
                self.empty_icon.setPixmap(icon(symbol, self.colors["accent"], 44).pixmap(44, 44))
                self.empty_title.setText(title)
                self.empty_hint.setText(hint)
                self.empty_action.setText(action)
            for record in matches:
                shared = {r.network for r in records if r.key != record.key and r.state in {"Running", "Starting"}}
                card = InstanceCard(record, self.egresses, shared, self.colors)
                card.networkChanged.connect(self.network_changed)
                card.launchClicked.connect(self.launch)
                card.stopClicked.connect(self.stop)
                card.cloneClicked.connect(self.clone)
                card.renameClicked.connect(self.rename)
                card.deleteClicked.connect(self.delete)
                card.detailsClicked.connect(self.details)
                card.servicesClicked.connect(self.services)
                item = QListWidgetItem(self.list_widget)
                item.setSizeHint(QSize(0, 94 if record.network in shared else 88))
                wrapper = QWidget()
                layout = QVBoxLayout(wrapper)
                layout.setContentsMargins(0, 0, 0, 10)
                layout.addWidget(card)
                self.list_widget.setItemWidget(item, wrapper)
            self.list_widget.verticalScrollBar().setValue(position)

        @Slot()
        def refresh_egresses(self) -> None:
            """Pick up newly connected interfaces without restarting the GUI."""
            self._apply_egresses(discover_egresses(DEFAULT_EGRESS_DIR))

        def _apply_egresses(self, current):
            names = {name for name, _label in current}
            migrated = False
            for record in self.store.list():
                if record.network in names:
                    continue
                try:
                    old = load_egress_definition(record.network, DEFAULT_EGRESS_DIR)
                except Exception:
                    old = None
                replacement = None
                if old is not None:
                    replacement = next(
                        (name for name, _label in current
                         if name == f"auto-{old.interface}"),
                        None,
                    )
                if replacement is not None:
                    record.network = replacement
                    self.store.update(record)
                    migrated = True
            if current != self.egresses or migrated:
                self.egresses = current
                self.new_button.setEnabled(bool(current))
                self.refresh()

        def _record(self, key: str) -> InstanceRecord:
            return next(item for item in self.store.list() if item.key == key)

        @Slot()
        def new_instance(self) -> None:
            suggestion = f"Zaap {len(self.store.list()) + 1}"
            dialog = RealmNameDialog("Create sandbox", "Name this sandbox:", suggestion, self)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            try:
                record = self.store.create(dialog.route.currentData(), dialog.text())
                self.search.clear()
            except Exception as exc:
                QMessageBox.critical(self, "Could not create instance", str(exc))
                return
            self.refresh()

        @Slot(str, str)
        def network_changed(self, key: str, network: str) -> None:
            try:
                record = self._record(key)
                if record.state in {"Running", "Starting"}:
                    return
                record.network = network
                self.store.update(record)
            except Exception as exc:
                QMessageBox.warning(self, "Network selection", str(exc))
            self.refresh()

        @Slot(str)
        def launch(self, key: str) -> None:
            try:
                record = self._record(key)
                duplicate = self.controller.shared_interface_users(record)
                if duplicate:
                    names = ", ".join(item.name for item in duplicate)
                    warning = QMessageBox(self)
                    warning.setIcon(QMessageBox.Icon.Warning)
                    warning.setWindowTitle("Network Interface Already in Use")
                    warning.setText(
                        f"Another active sandbox ({names}) is using the selected interface.\n\n"
                        "Both instances may share the same network egress or public IP. "
                        "Separate interfaces do not guarantee separate public IP addresses.\n\n"
                        "Continue anyway?"
                    )
                    warning.setStandardButtons(
                        QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes
                    )
                    warning.button(QMessageBox.StandardButton.Cancel).setText("Cancel Launch")
                    warning.button(QMessageBox.StandardButton.Yes).setText("Continue Anyway")
                    answer = warning.exec()
                    if answer != QMessageBox.StandardButton.Yes:
                        return
                # Re-read immediately before starting to reduce races between
                # the warning and the backend launch.
                record = self._record(key)
                self.controller.launch(record)
            except Exception as exc:
                QMessageBox.critical(self, "Launch failed", str(exc))
            self.refresh()

        @Slot(str)
        def stop(self, key: str) -> None:
            self.controller.stop(self._record(key))
            self.refresh()

        @Slot(str)
        def clone(self, key: str) -> None:
            """Clone only the realm settings; state and identity remain fresh."""
            try:
                source = self._record(key)
                dialog = RealmNameDialog("Clone sandbox", "Name the new sandbox:", f"{source.name} copy", self)
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    return
                self.store.clone(source, dialog.text())
            except Exception as exc:
                QMessageBox.critical(self, "Could not clone sandbox", str(exc))
                return
            self.refresh()

        @Slot(str)
        def rename(self, key: str) -> None:
            record = self._record(key)
            dialog = RealmNameDialog("Rename sandbox", "Choose a new display name:", record.name, self)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            try:
                # The persisted profile key deliberately stays stable: it is
                # the identity/state binding, whereas this is a display label.
                requested = " ".join(dialog.text().split())
                if not requested:
                    raise ProfileError("sandbox name cannot be empty")
                if any(item.key != record.key and item.name.casefold() == requested.casefold() for item in self.store.list()):
                    raise ProfileError("a sandbox with that name already exists")
                record.name = requested
                self.store.update(record)
            except Exception as exc:
                QMessageBox.warning(self, "Rename sandbox", str(exc))
            self.refresh()

        @Slot(str)
        def services(self, key: str) -> None:
            from .service_dialog import ServicesDialog
            record = self._record(key)
            try:
                dialog = ServicesDialog(self.store.identity_dir(record), record.name, self)
                try:
                    dialog.exec()
                finally:
                    dialog.deleteLater()
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Host Services", str(exc))

        @Slot(str)
        def details(self, key: str) -> None:
            record = self._record(key)
            try:
                identity = self.store.ensure_identity(record)
                overview = (
                    f"SANDBOX\n{record.name}\n\nSTATUS\n{record.state}\n\nNETWORK\n{record.network}\n\n"
                    f"IDENTITY\n{identity.hostname}\n{identity.hardware.platform}\n"
                    f"{identity.hardware.cpu_model} · {identity.hardware.ram_mb // 1024} GB RAM\n\n"
                    f"STORAGE\n{identity.hardware.disk_model} · {identity.hardware.disk_size_mb:,} MiB (declared)\n\n"
                    f"GRAPHICS\nNext launch: {self.controller.gpu_mode}\n\nRUNTIME LOG\n"
                )
            except Exception as exc:
                overview = f"SANDBOX\n{record.name}\n\nDETAILS UNAVAILABLE\n{exc}\n\nRUNTIME LOG\n"
            LogDialog(f"{record.name} details", overview + self.controller.log_text(record), self).exec()

        @Slot(str)
        def delete(self, key: str) -> None:
            record = self._record(key)
            if DeleteRealmDialog(record, self).exec() == QDialog.DialogCode.Accepted:
                self.controller.delete(record)
                self.refresh()


def _start_with_qt() -> int:
    from .install import INSTALL_MARKER, LAUNCHER_MARKER, create_venv, launcher_paths

    if os.environ.get("APPSBX_QT_RETRY"):
        print("PySide6 is still unavailable. Run ./install.sh --yes --update.", file=sys.stderr)
        return 2

    env = os.environ.copy()
    launcher, _ = launcher_paths()
    if (not env.get("APPSBX_WRAPPER_RETRY") and not (PROJECT_ROOT / INSTALL_MARKER).exists()
            and launcher.is_file()
            and os.access(launcher, os.X_OK)
            and LAUNCHER_MARKER in launcher.read_text(encoding="utf-8", errors="replace")):
        env["APPSBX_WRAPPER_RETRY"] = "1"
        os.execve(launcher, [str(launcher), *sys.argv[1:]], env)

    python = PROJECT_ROOT / ".venv/bin/python"
    if not python.exists() or Path(sys.prefix) == PROJECT_ROOT / ".venv":
        print("Installing PySide6 in the AppSBX virtual environment…", file=sys.stderr)
        create_venv(PROJECT_ROOT)
        env["APPSBX_QT_RETRY"] = "1"
    os.execve(python, [str(python), str(PROJECT_ROOT / "appsbx-gui"), *sys.argv[1:]], env)


def main() -> int:
    if not QT_AVAILABLE:
        return _start_with_qt()
    os.environ.pop("APPSBX_QT_RETRY", None)
    os.environ.pop("APPSBX_WRAPPER_RETRY", None)
    app = QApplication(sys.argv)
    # Convert Ctrl+C into the same orderly shutdown used by the window close
    # button. Without this, QProcess wrappers can disappear while their
    # sandbox descendants continue running.
    signal.signal(signal.SIGINT, lambda _signum, _frame: app.quit())
    try:
        window = MainWindow()
    except Exception as exc:
        QMessageBox.critical(None, "appsbx", str(exc))
        return 2
    window.show()
    app.aboutToQuit.connect(window.controller.shutdown)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
