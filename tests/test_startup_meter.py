import runpy
import unittest
from pathlib import Path

measure = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/measure-startup.py"))["measure"]


class StartupMeterTests(unittest.TestCase):
    def test_split_accounts_for_entire_launch(self):
        row = measure(["/usr/bin/printf", "R"], True)
        self.assertGreater(row["ready_ms"], 0)
        self.assertGreaterEqual(row["tail_ms"], 0)
        self.assertAlmostEqual(row["elapsed_ms"], row["ready_ms"] + row["tail_ms"])

    def test_marker_and_success_are_both_required(self):
        for argv in (["/bin/true"], ["/bin/echo", "X"], ["/bin/sh", "-c", "printf R; exit 1"]):
            with self.subTest(argv=argv), self.assertRaises(RuntimeError):
                measure(argv, True)

    def test_default_needs_no_marker(self):
        self.assertNotIn("ready_ms", measure(["/bin/true"], False))
