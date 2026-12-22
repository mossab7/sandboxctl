import contextlib
import io
import json
import unittest
from unittest.mock import patch

from appsbx.process_fixture import EXAMPLE, Inventory, MAX_ROWS, main


class FixtureTests(unittest.TestCase):
    def test_virtual_clock_and_accounting(self):
        inventory = Inventory(EXAMPLE)
        self.assertEqual(len(list(inventory.snapshot(499))), 2)
        rows = list(inventory.snapshot(1500))
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(r["synthetic"] for r in rows))
        self.assertEqual(sum(r["rss_mib"] for r in rows), 152)
        self.assertEqual(rows[-1]["cpu_ms"], 250)
        self.assertEqual(rows[-1]["threads"], 2)
        self.assertEqual(rows, list(inventory.snapshot(1500)))
        with self.assertRaises(ValueError):
            list(inventory.snapshot(-1))

    def test_round_robin_parents(self):
        groups = [EXAMPLE["groups"][0], dict(EXAMPLE["groups"][1], count=2),
                  EXAMPLE["groups"][2]]
        rows = list(Inventory(dict(EXAMPLE, groups=groups)).snapshot(500))
        self.assertEqual([r["parent"] for r in rows[-4:]], ["queue:0", "queue:1"] * 2)
        self.assertEqual(len({r["id"] for r in rows}), len(rows))
        self.assertIsNone(rows[0]["parent"])

    def test_invalid_fixtures(self):
        for change in ({"count": True}, {"rss_mib": -1}, {"threads": 0}, {"parent": "worker"},
                       {"parent": "unknown"}, {"name": "queue"}, {"start_ms": 99},
                       {"rss_mib": 200}, {"cpu_ms_per_s": 600}, {"host_pid": 2},
                       {"count": MAX_ROWS}, {"threads": 1, "cpu_ms_per_s": 1001, "count": 1}):
            groups = [EXAMPLE["groups"][0], dict(EXAMPLE["groups"][1], start_ms=100),
                      dict(EXAMPLE["groups"][2], **change)]
            with self.subTest(change=change), self.assertRaises(ValueError):
                Inventory(dict(EXAMPLE, groups=groups))

    def test_large_group_is_lazy(self):
        groups = [{"name": "root"}, {"name": "task", "parent": "root", "count": MAX_ROWS-1}]
        inventory = Inventory(dict(EXAMPLE, groups=groups, memory_mib=MAX_ROWS))
        self.assertEqual(len(inventory.groups), 2)
        stream = inventory.snapshot(0)
        self.assertIs(iter(stream), stream)
        self.assertEqual(next(stream)["id"], "root:0")
        self.assertEqual(next(stream)["id"], "task:0")

    def test_no_host_queries_or_process_creation(self):
        with contextlib.ExitStack() as stack:
            for name in ("builtins.open", "io.open", "os.listdir", "os.scandir", "os.fork",
                         "subprocess.Popen", "os.getpid", "os.readlink", "os.sysconf"):
                stack.enter_context(patch(name, side_effect=AssertionError(name)))
            self.assertEqual(len(list(Inventory(EXAMPLE).snapshot(1000))), 6)

    def test_cli_json_lines(self):
        out = io.StringIO()
        data = io.TextIOWrapper(io.BytesIO(json.dumps(EXAMPLE).encode()))
        with patch("sys.stdin", data), contextlib.redirect_stdout(out):
            self.assertEqual(main(["--stdin", "--at-ms", "0"]), 0)
        self.assertEqual([json.loads(line)["id"] for line in out.getvalue().splitlines()],
                         ["test-root:0", "queue:0"])
