import json
from pathlib import Path
import unittest

from appsbx.system_fixture import SystemFixture

CONFIG = Path(__file__).resolve().parents[1] / "fixtures/timed-system.json"


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads(CONFIG.read_text())

    def test_replay_boundary_and_usage(self):
        fixture = SystemFixture(self.config)
        for when, count, threads, rss, cpu, state in [
            (2500, 2, 2, 24, 2000, "stopped"), (499, 2, 2, 24, 0, "pending"),
            (500, 4, 4, 88, 0, "running"), (1500, 4, 6, 152, 500, "running"),
            (2000, 4, 6, 152, 1250, "running"), (3000, 1, 1, 8, 2000, "stopped")]:
            summary, dispatcher, pool, *rows = fixture.snapshot(when)
            stats = summary["resources"]
            self.assertEqual((len(rows), stats["threads"], stats["rss_mib"], stats["total_cpu_ms"],
                              pool["state"]), (count, threads, rss, cpu, state))
            self.assertEqual(stats["cpu_ms"], sum(r["cpu_ms"] for r in rows))
            self.assertEqual(fixture.processes(when).count(), count)
            self.assertEqual(fixture.processes(when).count(parent="queue:0"), pool["instances"])
            self.assertEqual(fixture.processes(when).get("worker:1") is not None, state == "running")

    def test_invalid_events(self):
        for change in ({"end_ms": 4000}, {"end_ms": 500}, {"changes": [{"at_ms": 500, "threads": 3}]},
                       {"changes": [{"at_ms": 2500, "rss_mib": 1}]},
                       {"changes": [{"at_ms": 1000, "rss_mib": 128}]},
                       {"changes": [{"at_ms": 800, "threads": 2, "cpu_ms_per_s": 1100}]}):
            config = json.loads(CONFIG.read_text())
            config["groups"][-1].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                SystemFixture(config)

    def test_dependencies(self):
        for deps in (["pool"], ["missing"], ["off"], ["dispatcher", "dispatcher"]):
            self.config["services"]["off"] = None
            self.config["services"]["pool"]["requires"] = deps
            with self.assertRaises(ValueError):
                SystemFixture(self.config)
        self.config["services"] = {"late": "worker", "early": {"group": "queue", "requires": ["late"]}}
        with self.assertRaises(ValueError):
            SystemFixture(self.config)

    def test_simultaneous_resource_reuse(self):
        self.config["groups"].append(dict(name="next", parent="root", start_ms=2500, rss_mib=232))
        self.assertEqual(SystemFixture(self.config).summary(2500)["resources"]["free_mib"], 0)
