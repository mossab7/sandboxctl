"""Real, offline guest applications consuming separate test-only snapshots."""
from contextlib import ExitStack
from dataclasses import replace
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from appsbx.elf import prepare_runtime_bundle
from appsbx.guest_fixture import GUEST_PATH, guest_snapshot
from appsbx.identity import ensure_identity
from appsbx.profile import load_profile
from appsbx.runtime import LaunchPlan, prepare_plan

ROOT = Path(__file__).resolve().parents[1]


class GuestFixtureTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((ROOT / "fixtures/timed-system.json").read_text())

    def test_requires_offline_plan_and_cleans_up_on_error(self):
        base = LaunchPlan(["bwrap", "--unshare-net", "--", "test"], (), {}, "stub")
        for plan in (replace(base, network_mode="real"), replace(base, argv=["bwrap", "--", "test"])):
            with self.assertRaises(ValueError), guest_snapshot(plan, self.config, 500):
                self.fail("unexpected launch")
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            with guest_snapshot(base, self.config, 500) as plan:
                path = Path(plan.argv[plan.argv.index(GUEST_PATH)-1])
                self.assertEqual(path.stat().st_mode & 0o777, 0o400)
                with self.assertRaises(ValueError), guest_snapshot(plan, self.config, 0):
                    self.fail("duplicate fixture")
                raise RuntimeError("interrupted")
        self.assertFalse(path.exists())
        self.assertNotIn(GUEST_PATH, base.argv)

    @unittest.skipUnless(Path("/usr/bin/jq").is_file(), "requires jq")
    def test_concurrent_profiles(self):
        profile = load_profile(ROOT / "profiles/example.toml")
        with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
            root = Path(folder)
            app = root / "app"
            app.mkdir()
            shutil.copy2("/usr/bin/jq", app / "inspect")
            query = """
                .[0] as $system |
                [.[] | select(.kind == "process")] as $rows |
                first(.[] | select(.name == "pool")) as $pool |
                if (all(.[]; .synthetic == true) and
                    ([$rows[].rss_mib] | add) == $system.resources.rss_mib and
                    ([$rows[].cpu_ms] | add) == $system.resources.cpu_ms and
                    ($rows | length) == $system.resources.processes and
                    ($system.resources.rss_mib + $system.resources.free_mib) == $system.hardware.memory_mib)
                then [$system.system.name, $system.uptime_ms, $system.hardware.memory_mib,
                      $system.resources.threads, $pool.state] else error("accounting") end
            """
            jobs = []
            for name, clock, ram in [("alpha", 2000, 256), ("beta", 2500, 512)]:
                config = dict(self.config, system=dict(self.config["system"], name=name),
                              hardware=dict(self.config["hardware"], memory_mib=ram))
                identity = ensure_identity(profile, root / name)
                cmd = ["/opt/app/inspect", "-es", query, GUEST_PATH]
                bundle = prepare_runtime_bundle(app, cmd, identity.state_dir)
                plan = prepare_plan(profile, identity, app, cmd, "stub", bundle)
                snapshot = stack.enter_context(guest_snapshot(plan, config, clock))
                jobs.append(snapshot.argv)
                self.assertNotIn(GUEST_PATH, plan.argv[:plan.argv.index("--")])
            env = {"PATH": "/usr/bin:/bin", "LANG": "C"}
            processes = [stack.enter_context(subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE,
                                                               text=True)) for cmd in jobs]
            for process, expected in zip(processes, (["alpha", 2000, 256, 6, "running"],
                                                      ["beta", 2500, 512, 2, "stopped"])):
                output, _ = process.communicate(timeout=20)
                self.assertEqual(process.returncode, 0)
                self.assertEqual(json.loads(output), expected)

    def test_read_only_snapshot_and_kernel_visibility(self):
        profile = load_profile(ROOT / "profiles/example.toml")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            app = root / "app"
            app.mkdir()
            shutil.copy2("/bin/sh", app / "viewer")
            identity = ensure_identity(profile, root / "instance")
            cmd = ["/opt/app/viewer", "-c", """
                set -eu
                if [ -r "$1" ]; then
                    read -r header < "$1"
                    case "$header" in *lab-one*) ;; *) exit 1 ;; esac
                    if (printf x >> "$1") 2>/dev/null; then exit 2; fi
                    echo present
                else
                    echo absent
                fi
                ps -e -o comm=
                for path in /proc/[0-9]*/comm; do
                    read -r name < "$path"
                    echo "$name"
                done
            """, "viewer", GUEST_PATH]
            bundle = prepare_runtime_bundle(app, cmd, identity.state_dir)
            plan = prepare_plan(profile, identity, app, cmd, "stub", bundle)
            def check(current, label):
                result = subprocess.check_output(current.argv, env={"PATH": "/usr/bin:/bin", "LANG":"C"},
                                                 timeout=20, text=True).splitlines()
                self.assertEqual(result[0], label)
                self.assertIn("viewer", result)
                self.assertNotIn("worker", result)
                self.assertNotIn("queue", result)
            with guest_snapshot(plan, self.config, 2000) as enabled:
                check(enabled, "present")
            check(plan, "absent")
