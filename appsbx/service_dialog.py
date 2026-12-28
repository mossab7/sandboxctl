"""Per-realm service grants. Discovery and process scans run off the Qt thread."""
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .instances import _atomic_json
from .processes import Synthetic, live, query
from .process_fixture import Inventory, EXAMPLE
from .services import FIELDS, POLICY, VIEWER, discover, load_policy, task_name, validate

CHECK = Qt.CheckState.Checked
OFF = Qt.CheckState.Unchecked
ROLE = Qt.ItemDataRole.UserRole
PAGE_SIZE = 150
MODES = ["Disabled", "Placeholder", "Metadata broker"]
CATEGORIES = {"system": "System units", "user": "User units", "bus": "System D-Bus",
              "session": "Session D-Bus", "proc": "Processes · this lifetime only"}


class ServicesDialog(QDialog):
    def __init__(self, root, name, parent=None):
        super().__init__(parent)
        self.root = root
        self.policy = load_policy(root)
        self.catalog = {}
        self.ordered = []
        self.page = 0
        self.current = None
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.finished.connect(lambda: self.pool.shutdown(wait=False, cancel_futures=True))
        self.resize(960, 630)
        self.setWindowTitle(f"Host Services · {name}")
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        config, viewer = QWidget(), QWidget()
        tabs.addTab(config, "Host Services")
        tabs.addTab(viewer, "Process viewer")
        options = QVBoxLayout(config)
        options.addWidget(QLabel("Check a row to add a placeholder. Metadata grants apply to every app in this sandbox on its next launch."))
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search services and descriptions")
        self.search.textChanged.connect(self.filter)
        bar.addWidget(self.search)
        self.selected_only = QCheckBox("Selected only")
        self.selected_only.toggled.connect(self.filter)
        bar.addWidget(self.selected_only)
        self.previous = QPushButton("Previous")
        self.next_page = QPushButton("Next")
        self.previous.clicked.connect(lambda: self.show_page(self.page - 1))
        self.next_page.clicked.connect(lambda: self.show_page(self.page + 1))
        self.range_label = QLabel()
        for widget in (self.previous, self.range_label, self.next_page):
            bar.addWidget(widget)
        self.refresh = QPushButton("Refresh")
        self.refresh.clicked.connect(self.scan)
        bar.addWidget(self.refresh)
        options.addLayout(bar)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Service", "Access", "Status", "CPU ms", "RSS KiB", "Description"])
        self.tree.setUniformRowHeights(True)
        self.tree.setColumnWidth(0, 265)
        self.tree.setColumnWidth(1, 150)
        self.tree.currentItemChanged.connect(self.select)
        self.tree.itemChanged.connect(self.checked)
        options.addWidget(self.tree)
        self.editor = QWidget()
        detail = QHBoxLayout(self.editor)
        self.mode = QComboBox()
        self.mode.addItems(MODES)
        self.task = QLineEdit()
        self.task.setMaxLength(15)
        self.task.setPlaceholderText("Task name · 15 bytes")
        detail.addWidget(self.mode)
        detail.addWidget(self.task)
        self.fields = {}
        for field, title in zip(FIELDS, ("Name", "State", "CPU time", "Memory", "Threads")):
            box = QCheckBox(title)
            box.clicked.connect(self.edit)
            self.fields[field] = box
            detail.addWidget(box)
        self.mode.activated.connect(self.edit)
        self.task.textEdited.connect(self.edit)
        self.editor.setEnabled(False)
        options.addWidget(self.editor)
        self.notice = QLabel()
        options.addWidget(self.notice)
        process_layout = QVBoxLayout(viewer)
        self.native = QCheckBox("Enable live viewing even with no services selected · applies on next launch")
        self.native.setChecked((root / VIEWER).is_file())
        process_layout.addWidget(self.native)
        self.example = QCheckBox("Include simulated example workload at 1 second")
        process_layout.addWidget(self.example)
        self.processes = QTreeWidget()
        self.processes.setHeaderLabels(["Source", "Guest PID", "Name / ID", "State", "CPU ms", "RSS KiB", "Threads"])
        self.processes.setColumnWidth(2, 220)
        process_layout.addWidget(self.processes)
        process_layout.addWidget(QLabel("Live rows require a service selection or live viewing. CPU time is cumulative."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.scan()
        self.snapshot = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.poll(tabs.currentIndex()))
        self.timer.start(600)
        self.finished.connect(self.timer.stop)

    def scan(self):
        self.refresh.setEnabled(False)
        self.notice.setText("Discovering services…")
        self.pending = self.pool.submit(discover)

    def poll(self, tab):
        if self.pending and self.pending.done():
            try:
                self.populate(self.pending.result())
            except Exception as exc:
                self.notice.setText(str(exc))
            self.pending = None
            self.refresh.setEnabled(True)
        if tab and self.snapshot is None:
            self.snapshot = self.pool.submit(live, self.root)
        elif self.snapshot and self.snapshot.done():
            try:
                rows = self.snapshot.result()
            except (OSError, ValueError):
                rows = []
            self.snapshot = None
            if self.example.isChecked():
                rows.extend(query(Synthetic(Inventory(EXAMPLE), 1000)))
            self.processes.clear()
            for row in rows:
                QTreeWidgetItem(self.processes, [str(row.get(k, row.get("id", "—") if k == "name" else "—"))
                                 for k in ("source", "pid", "name", "state", "cpu_ms", "rss_kib", "threads")])

    def populate(self, rows):
        self.catalog = rows
        for key, item in self.policy.items():
            rows.setdefault(key, dict(name=item["name"], state="Unavailable"))
        self.ordered = sorted(
            ((key, (row["name"] + " " + row.get("description", "")).casefold())
             for key, row in rows.items()),
            key=lambda pair: (pair[0] not in self.policy, pair[1]))
        self.filter()
        self.summary()

    def summary(self):
        self.notice.setText(f"{len(self.policy)} selected · Changes apply on the next launch. Disabled rows share nothing.")

    def filter(self):
        # Build matching rows directly. PySide 6.12.0 on Python 3.11 can
        # lose a reference to None per setHidden or item setter invocation.
        self.show_page(0)

    def show_page(self, page):
        text = self.search.text().casefold()
        selected = self.selected_only.isChecked()
        matches = [key for key, description in self.ordered
                   if text in description and (not selected or key in self.policy)]
        total = len(matches)
        self.page = max(0, min(page, (total - 1) // PAGE_SIZE))
        start = self.page * PAGE_SIZE
        self.previous.setEnabled(start > 0)
        self.next_page.setEnabled(start + PAGE_SIZE < total)
        self.range_label.setText(f"{start + 1}–{min(total, start + PAGE_SIZE)} of {total}" if total else "No matches")
        self.tree.blockSignals(True)
        self.current = None
        self.editor.setEnabled(False)
        self.tree.clear()
        groups = {}
        model = self.tree.model()
        visible = matches[start:start + PAGE_SIZE]
        for kind, category in CATEGORIES.items():
            for key in visible:
                row = self.catalog[key]
                if not key.startswith(kind + ":"):
                    continue
                description = row.get("description", "")
                if kind not in groups:
                    groups[kind] = QTreeWidgetItem(self.tree, [category])
                mode = self.index(self.policy.get(key, {}))
                item = QTreeWidgetItem(groups[kind], [row["name"], MODES[mode],
                    row["state"], str(row.get("cpu_ms", "—")), str(row.get("rss_kib", "—")), description])
                index = self.tree.indexFromItem(item)
                model.setData(index, key, ROLE)
                model.setData(index, row["name"] + " · " + description, Qt.ItemDataRole.ToolTipRole)
                model.setData(index, (CHECK if mode else OFF).value, Qt.ItemDataRole.CheckStateRole)
        self.tree.expandAll()
        self.tree.blockSignals(False)

    @staticmethod
    def index(rule):
        return {None: 0, "placeholder": 1, "broker": 2}[rule.get("mode")]

    def select(self, item):
        key = item.data(0, ROLE) if item else None
        self.current = item if key else None
        self.editor.setEnabled(bool(key))
        if key:
            rule = self.policy.get(key, {})
            self.mode.setCurrentIndex(self.index(rule))
            self.task.setText(rule.get("task", task_name(item.text(0))))
            for field, box in self.fields.items():
                box.setChecked(field in rule.get("fields", ["state"]))
            self.enable_fields()

    def enable_fields(self):
        self.task.setEnabled(self.mode.currentIndex() == 1)
        for box in self.fields.values():
            box.setEnabled(self.mode.currentIndex() == 2)

    def checked(self, item, column):
        if column == 0 and item.data(0, ROLE):
            self.tree.setCurrentItem(item)
            self.mode.setCurrentIndex(1 if item.checkState(0) == CHECK else 0)
            self.edit()

    def edit(self):
        if not self.current:
            return
        key = self.current.data(0, ROLE)
        mode = self.mode.currentIndex()
        if mode:
            self.policy[key] = dict(mode="placeholder" if mode == 1 else "broker",
                                    name=self.current.text(0), task=self.task.text(),
                                    fields=[k for k, v in self.fields.items() if v.isChecked()])
        else:
            self.policy.pop(key, None)
        self.tree.blockSignals(True)
        index = self.tree.indexFromItem(self.current)
        self.tree.model().setData(index, (CHECK if mode else OFF).value, Qt.ItemDataRole.CheckStateRole)
        self.tree.model().setData(index.siblingAtColumn(1), MODES[mode])
        self.tree.blockSignals(False)
        self.enable_fields()
        self.summary()
        if not mode and self.selected_only.isChecked():
            QTimer.singleShot(0, self.filter)

    def save(self):
        try:
            _atomic_json(self.root / POLICY, validate(self.policy))
            if self.native.isChecked():
                _atomic_json(self.root / VIEWER, True)
            else:
                (self.root / VIEWER).unlink(missing_ok=True)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Host Services", str(exc))
            return
        self.accept()
