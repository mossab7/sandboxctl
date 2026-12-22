import contextlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from appsbx.process_fixture import Inventory, ProcessQuery
from appsbx.system_fixture import EXAMPLE, SystemFixture, main


class QueryTests(unittest.TestCase):
    def test_lookup_and_scope(self):
        fixture = SystemFixture(EXAMPLE)
        query = fixture.processes(1500)
        self.assertIsNone(fixture.processes(499).get("worker:0"))
        self.assertIsNone(query.get("worker:4"))
        self.assertIsNone(query.get("absent:1"))
        self.assertIsNone(query.get("test-root:0")["parent"])
        row = query.get("worker:2")
        row.clear()
        self.assertEqual(query.get("worker:2")["cpu_ms"], 250)
        for bad in (1, "1", "worker:01", "worker:-1", "../proc:1", "worker:1:2"):
            with self.assertRaises(ValueError):
                query.get(bad)

    def test_children_and_filters(self):
        groups = [dict(name="root"), dict(name="manager", parent="root", count=3),
                  dict(name="batch", parent="manager", count=8, owner="ops"),
                  dict(name="late", parent="manager", start_ms=20)]
        query = Inventory(dict(cores=1, memory_mib=32, groups=groups)).query(10)
        filters = dict(parent="manager:1", owner="ops", name="batch")
        self.assertEqual([r["id"] for r in query.select(**filters)], ["batch:1", "batch:4", "batch:7"])
        self.assertEqual(query.count(**filters), 3)
        self.assertEqual(query.count(parent="manager:3"), 0)
        self.assertEqual(query.count(owner="tester"), 4)
        self.assertEqual(query.count(name="late"), 0)
        self.assertEqual(query.count(name="unknown"), 0)

    def test_no_expansion_or_discovery(self):
        groups = [dict(name="root"), dict(name="job", parent="root", count=99999)]
        query = Inventory(dict(cores=1, memory_mib=100000, groups=groups)).query(0)
        with patch("builtins.open", side_effect=AssertionError), \
                patch("os.listdir", side_effect=AssertionError), \
                patch("subprocess.Popen", side_effect=AssertionError):
            with patch.object(ProcessQuery, "_row", side_effect=AssertionError):
                self.assertEqual(query.count(parent="root:0"), 99999)
            self.assertEqual(query.get("job:99998")["parent"], "root:0")

    def test_cli(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(["--get", "worker:7"]), 1)
            self.assertEqual(main(["--count", "--parent", "queue:0"]), 0)
        self.assertEqual(json.loads(output.getvalue()), dict(synthetic=True, kind="count", count=4))

    @unittest.skipUnless(Path("/usr/bin/jq").is_file(), "requires jq")
    def test_guest_queries_read_only_snapshot(self):
        from appsbx.elf import prepare_runtime_bundle
        from appsbx.identity import ensure_identity
        from appsbx.profile import load_profile
        from appsbx.runtime import execute, prepare_plan

        project = Path(__file__).resolve().parents[1]
        profile = load_profile(project / "profiles/example.toml")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "app"
            app.mkdir()
            shutil.copy2("/usr/bin/jq", app / "reader")
            shutil.copy2(project / "fixtures/appsbx_query.jq", app)
            identity = ensure_identity(profile, root / "state")
            fixture = SystemFixture(EXAMPLE)
            with (app / "snapshot.jsonl").open("w") as out:
                for row in fixture.snapshot(1500):
                    print(json.dumps(row), file=out)
            for expr in ('fixture_count({parent:"queue:0",owner:"tester"}).count == 4',
                         'fixture_count({name:"missing"}).count == 0',
                         'fixture_processes({id:"worker:2"}) | .cpu_ms == 250 and .synthetic'):
                cmd = ["/opt/app/reader", "-ne", "-L", "/opt/app",
                       'include "appsbx_query"; ' + expr, "/opt/app/snapshot.jsonl"]
                bundle = prepare_runtime_bundle(app, cmd, identity.state_dir)
                plan = prepare_plan(profile, identity, app, cmd, "stub", bundle)
                self.assertEqual(execute(plan), 0)
