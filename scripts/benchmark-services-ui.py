"""Offscreen dialog responsiveness on generated data, without host discovery."""
from pathlib import Path
import os
import statistics
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from appsbx.service_dialog import ServicesDialog

app = QApplication([])
with tempfile.TemporaryDirectory() as folder, patch("appsbx.service_dialog.discover", return_value={}):
    dialog = ServicesDialog(Path(folder), "Benchmark")
    dialog.timer.stop()
    dialog.show()
    app.processEvents()
    rows = {f"system:test{i}.service": dict(name=f"test{i}.service", state="running",
            description=f"Example worker {i}") for i in range(5000)}
    start = time.monotonic()
    dialog.populate(rows)
    app.processEvents()
    print("populate_ms", (time.monotonic()-start)*1000)
    times = []
    for text in ["work", "worker", "service", "test", ""]*4:
        start = time.monotonic()
        dialog.search.setText(text)
        app.processEvents()
        times.append((time.monotonic()-start)*1000)
    print("median_ms", statistics.median(times), "max_ms", max(times))
    dialog.reject()
