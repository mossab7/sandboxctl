import copy
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from appsbx.system_fixture import EXAMPLE, SystemFixture


class SystemTests(unittest.TestCase):
    def test_accounting(self):
        fixture = SystemFixture(EXAMPLE)
        for clock in (0, 499, 500, 501, 1500, 1987):
            system, *records = fixture.snapshot(clock)
            self.assertTrue(all(row["synthetic"] for row in [system, *records]))
            tasks = [row for row in records if row["kind"] == "process"]
            stats, hw = system["resources"], system["hardware"]
            self.assertEqual(len(tasks), stats["processes"])
            for key in ("threads", "cpu_ms_per_s", "cpu_ms", "rss_mib"):
                self.assertEqual(stats[key], sum(row[key] for row in tasks))
            self.assertEqual(stats["rss_mib"] + stats["free_mib"], hw["memory_mib"])
            self.assertEqual(stats["cpu_ms_per_s"] + stats["idle_ms_per_s"], 1000 * hw["cores"])
            self.assertEqual(stats["disk_used_mib"] + stats["disk_free_mib"], hw["disk_mib"])
            for service in (r for r in records if r["kind"] == "service"):
                self.assertEqual(service["instances"], sum(t["name"] == service["group"] for t in tasks))

    def test_services(self):
        fixture = SystemFixture(EXAMPLE)
        self.assertEqual([r["state"] for r in fixture.snapshot(499) if r["kind"] == "service"],
                         ["running", "pending", "disabled"])
        pool = next(r for r in fixture.snapshot(500) if r.get("name") == "pool")
        self.assertEqual((pool["state"], pool["instances"], pool["since_ms"]), ("running", 4, 500))

    def test_budget_and_references(self):
        for change in ({"services": {"test": "missing"}}, {"disk_used_mib": 4097},
                       {"hardware": dict(EXAMPLE["hardware"], cores=1)},
                       {"hardware": dict(EXAMPLE["hardware"], memory_mib=20)},
                       {"hardware": dict(EXAMPLE["hardware"], disk_mib=False)},
                       {"system": {}}, {"services": []}, {"unknown": 1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                SystemFixture(dict(EXAMPLE, **change))

    def test_summary_does_not_expand_or_query_host(self):
        config = copy.deepcopy(EXAMPLE)
        config["groups"] = [{"name": "root"}, {"name": "batch", "parent": "root", "count": 99999}]
        config["hardware"]["memory_mib"] = 100000
        config["services"] = {"scheduler": "batch"}
        with patch("appsbx.process_fixture.Inventory.snapshot", side_effect=AssertionError), \
                patch("subprocess.Popen", side_effect=AssertionError), \
                patch("builtins.open", side_effect=AssertionError), \
                patch("os.listdir", side_effect=AssertionError):
            fixture = SystemFixture(config)
            config["hardware"]["cores"] = 0
            fixture.summary(0)["hardware"].clear()
            self.assertEqual(fixture.summary(0)["resources"]["processes"], 100000)

    @unittest.skipUnless(Path("/usr/bin/jq").is_file(), "requires jq")
    def test_guest_consumer(self):
        from appsbx.elf import prepare_runtime_bundle
        from appsbx.identity import ensure_identity
        from appsbx.profile import load_profile
        from appsbx.runtime import execute, prepare_plan

        profile = load_profile(Path(__file__).resolve().parents[1] / "profiles/example.toml")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "app"
            app.mkdir()
            shutil.copy2("/usr/bin/jq", app / "inspect")
            identity = ensure_identity(profile, root / "state")
            fixture = SystemFixture(EXAMPLE)
            for clock in (499, 1500):
                with (app / f"{clock}.jsonl").open("w") as out:
                    for row in fixture.snapshot(clock):
                        print(json.dumps(row), file=out)
            query = """
                .[0] as $sys | [.[] | select(.kind == "process")] as $tasks |
                all(.[]; .synthetic == true) and
                ($sys.hardware.memory_mib == 512) and
                ($sys.resources.processes == ($tasks | length)) and
                ($sys.resources.cpu_ms == ([$tasks[].cpu_ms] | add)) and
                ($sys.resources.rss_mib == ([$tasks[].rss_mib] | add)) and
                (first(.[] | select(.name == "pool")).instances ==
                    (if $sys.uptime_ms < 500 then 0 else 4 end))
            """
            for clock in (499, 1500):
                cmd = ["/opt/app/inspect", "-es", query, f"/opt/app/{clock}.jsonl"]
                bundle = prepare_runtime_bundle(app, cmd, identity.state_dir)
                plan = prepare_plan(profile, identity, app, cmd, "stub", bundle)
                self.assertEqual(execute(plan), 0)

            # A second guest application has access to the same fixture files.
            # Reading them must not add tasks to procfs or the ps output.
            shutil.copy2("/bin/sh", app / "viewer")
            cmd = ["/opt/app/viewer", "-c", """
                set -eu
                read -r header < /opt/app/1500.jsonl
                case "$header" in *test-lab*) ;; *) exit 1 ;; esac
                ps -e -o comm= > "$HOME/commands"
                for path in /proc/[0-9]*/comm; do
                    read -r name < "$path"
                    echo "$name"
                done > "$HOME/names"
                for file in /proc/cpuinfo /proc/meminfo /proc/uptime; do
                    read -r value < "$file"
                    [ -n "$value" ]
                done
                for tool in systemctl uname free ps; do
                    if command -v "$tool" >/dev/null; then echo "$tool"; fi
                done > "$HOME/tools"
            """]
            bundle = prepare_runtime_bundle(app, cmd, identity.state_dir)
            plan = prepare_plan(profile, identity, app, cmd, "stub", bundle)
            self.assertEqual(execute(plan), 0)
            for file in ("commands", "names"):
                names = set((identity.home_dir / file).read_text().split())
                self.assertIn("viewer", names)
                self.assertFalse(names.intersection(g["name"] for g in EXAMPLE["groups"]))
            tools = (identity.home_dir / "tools").read_text().split()
            self.assertIn("ps", tools)
            print("Available guest query tools", tools)
