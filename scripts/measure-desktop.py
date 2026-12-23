"""Measure one fresh window with real temporary records. Run once per process."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
parser.add_argument("--capture", type=Path)
args = parser.parse_args()
sys.path.insert(0, str(args.source.resolve()))


def measure(tmp):
    os.environ.update(APPSBX_STATE_ROOT=tmp, XDG_CONFIG_HOME=tmp, QT_QPA_PLATFORM="offscreen")
    from appsbx import gui
    from PySide6.QtTest import QTest
    app = gui.QApplication([])
    profiles = gui.load_profiles(gui.PROFILES_DIR)
    store = gui.InstanceStore(gui.GUI_STATE, gui.PROFILES_DIR, profiles[gui.BASE_PROFILE_NAME])
    routes = gui.discover_egresses(gui.DEFAULT_EGRESS_DIR)
    if not routes:
        raise RuntimeError("need an available network path for temporary records")
    for name in ("Atlas", "Orchid", "Silverpine"):
        store.create(routes[0][0], name)
    start = time.perf_counter()
    window = gui.MainWindow()
    window.resize(1180, 760)
    window.show()
    app.processEvents()
    elapsed = (time.perf_counter() - start) * 1000
    if window.list_widget.count() != 3:
        raise RuntimeError("expected three visible entries")
    QTest.qWait(400)
    print(json.dumps(dict(first_events_ms=elapsed, peak_kib=int(Path("/proc/self/status").read_text().split("VmHWM:")[1].split()[0]))))
    if args.capture:
        args.capture.mkdir(parents=True, exist_ok=True)

        def capture(name):
            QTest.qWait(350)
            if not window.grab().save(str(args.capture / (name + ".png"))):
                raise RuntimeError("screenshot failed")

        capture("library")
        window.show_section("settings")
        capture("settings")
        if hasattr(window, "set_theme"):
            window.show_section("realms")
            window.set_theme("light")
            capture("light")
            window.resize(760, 540)
            capture("compact")
    window.close()


with tempfile.TemporaryDirectory() as folder:
    measure(folder)
