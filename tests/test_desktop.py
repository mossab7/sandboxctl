"""Exercise the actual Qt views with disposable storage and no privileged launch."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from appsbx import gui


@unittest.skipUnless(gui.QT_AVAILABLE, "requires PySide6")
class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = gui.QApplication.instance() or gui.QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.routes = [("wifi", "Wi-Fi")]
        for name, value in (("GUI_STATE", root / "instances"),
                            ("state_root", lambda: root),
                            ("discover_egresses", lambda *_: self.routes.copy())):
            ctx = patch.object(gui, name, value)
            ctx.start()
            self.addCleanup(ctx.stop)
        self.w = gui.MainWindow()
        self.addCleanup(self.w.close)
        self.w.show()
        self.app.processEvents()

    def card(self):
        item = self.w.list_widget.item(0)
        return self.w.list_widget.itemWidget(item).findChild(gui.InstanceCard)

    def test_create_search_and_route_loss(self):
        w = self.w
        self.assertTrue(w.empty.isVisible())
        def create():
            dialog = self.app.activeModalWidget()
            dialog.field.setText("Atlas")
            dialog.accept()
        gui.QTimer.singleShot(0, create)
        w.new_button.click()
        record, = w.store.list()
        self.assertEqual((record.name, record.network), ("Atlas", "wifi"))
        with patch.object(w.controller, "launch") as launch:
            self.card().launch.click()
            self.assertEqual(launch.call_args.args[0].key, record.key)
        w.search.setText("missing")
        self.assertTrue(w.empty.isVisible())
        w.empty_action.click()
        self.assertEqual(w.list_widget.count(), 1)
        self.routes.clear()
        w.refresh_egresses()
        self.assertFalse(w.new_button.isEnabled())
        self.assertFalse(self.card().launch.isEnabled())
        self.assertEqual(w.store.list()[0].network, "wifi")

    def test_no_routes_and_navigation(self):
        self.routes.clear()
        w = self.w
        w.refresh_egresses()
        self.assertFalse(w.new_button.isEnabled())
        w.empty_action.click()
        self.assertEqual(w.section, "network")
        for section in ("activity", "settings", "realms"):
            w.navigation[section].click()
            self.assertEqual(w.section, section)
        self.assertEqual(w.store.list(), [])

    def test_theme_persistence_and_compact_navigation(self):
        w = self.w
        w.theme_button.click()
        self.assertEqual(w.theme, "light")
        w.preferences.sync()
        other = gui.MainWindow()
        self.addCleanup(other.close)
        self.assertEqual(other.theme, "light")
        w.resize(760, 540)
        self.app.processEvents()
        self.assertTrue(w.compact)
        for nav in w.navigation.values():
            self.assertTrue(nav.isVisible())
            self.assertFalse(nav.icon().isNull())
            self.assertTrue(nav.accessibleName())
        w.resize(1180, 760)
        self.app.processEvents()
        self.assertFalse(w.compact)

    def test_storage_progress_dispatches_events_and_clears_errors(self):
        import threading
        tick = threading.Event()
        gui.QTimer.singleShot(30, tick.set)
        self.assertTrue(self.w._copy_files("Checking", lambda: tick.wait(3)))
        with self.assertRaisesRegex(OSError, "unavailable"):
            self.w._copy_files("Checking", lambda: (_ for _ in ()).throw(OSError("unavailable")))
        self.assertFalse(self.w.storage_busy)
        self.assertEqual(self.w._copy_files("Retrying", lambda: 17), 17)

    def test_recovery_writes_only_changed_records(self):
        store = self.w.store
        record = store.create("wifi", "Stopped")
        with patch.object(store, "update", wraps=store.update) as update:
            self.w.controller._recover()
            update.assert_not_called()
        record.state = "Starting"
        store.update(record)
        self.w.controller._recover()
        self.assertEqual(store.list()[0].state, "Stopped")


@unittest.skipUnless(gui.QT_AVAILABLE and os.environ.get("DISPLAY"), "requires PySide6 and X11")
class NativeStartupTests(unittest.TestCase):
    def test_qt_xcb_plugin_loads(self):
        import subprocess
        import sys
        # A platform plugin failure aborts the interpreter. Isolate it from
        # the rest of the suite and override the usual offscreen test backend.
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, "-c",
                            "from PySide6.QtWidgets import QApplication; "
                            "app = QApplication([]); assert app.platformName() == 'xcb'"],
                           cwd=tmp, env=dict(os.environ, QT_QPA_PLATFORM="xcb"),
                           check=True, timeout=15)
