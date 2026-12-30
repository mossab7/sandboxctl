import asyncio
from contextlib import contextmanager
import threading
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import unittest
from unittest import mock

from appsbx import services as svc
from appsbx.processes import live, query, Synthetic
from appsbx.process_fixture import Inventory, EXAMPLE
from appsbx.service_broker import Broker, write_key, launch
from appsbx.service_client import requests

TASK = dict(mode="placeholder", task="test-worker", name="Test", fields=[])
RULE = dict(mode="broker", task="test", name="Private name", fields=["state", "threads"])
BASE = ["bwrap", "--die-with-parent", "--unshare-user", "--unshare-pid", "--unshare-net",
        "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev", "--"]


def identity(pid):
    return f"proc:{svc.BOOT}:{pid}:{svc.sample(pid)['start']}"


@contextmanager
def serving(folder, policy):
    # Protocol-only tests emulate an already registered peer. Namespace tests
    # exercise the production handshake through launch() and real Bubblewrap.
    broker = Broker(folder, policy)
    broker.registry = {"test": True}
    broker.init = (os.getpid(), svc.sample(os.getpid())["start"])
    write_key(broker)
    ready = threading.Event()
    errors = []

    def start():
        try:
            asyncio.run(broker.run(ready))
        except Exception as exc:
            errors.append(exc)
            ready.set()

    thread = threading.Thread(target=start, daemon=True)
    thread.start()
    ready.wait()
    try:
        if errors:
            raise errors[0]
        with mock.patch("appsbx.service_broker.namespace_init", return_value=broker.init):
            yield broker
    finally:
        if thread.is_alive() and not broker.loop.is_closed():
            broker.loop.call_soon_threadsafe(broker.stop)
        thread.join()
        (folder / "key").unlink(missing_ok=True)
        (folder / "socket").unlink(missing_ok=True)


class Services(unittest.TestCase):
    def test_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(svc.load_policy(Path(directory)), {})
        for rule in [dict(TASK, task="a"*16), dict(TASK, task="bad\n"), dict(RULE, fields=["argv"]),
                     dict(RULE, fields=[]), dict(RULE, mode="write")]:
            with self.assertRaises(ValueError):
                svc.validate({"system:test": rule})
        self.assertEqual(len(svc.task_name("abcdefghijklmno-long.service")), 15)
        with self.assertRaises(ValueError):
            svc.validate({f"system:{i}": TASK for i in range(1001)})

    def test_pid_reuse(self):
        key = identity(os.getpid())
        with mock.patch.object(svc, "sample", return_value=dict(start=1)):
            self.assertEqual(svc.discover({key: RULE}), {})

    def test_synthetic(self):
        rows = list(query(Synthetic(Inventory(EXAMPLE), 1000)))
        self.assertTrue(rows)
        self.assertTrue(all("pid" not in row and row["source"] == "simulated" for row in rows))

    def test_service_restart(self):
        async def run():
            key = "system:demo.service"
            broker = Broker(None, {key: RULE})
            events = asyncio.Queue()
            broker.watchers.add(events)
            with mock.patch.object(os, "pidfd_open", side_effect=OSError, create=True):
                for start in (1, 2):
                    broker.refresh({key: dict(pid=42, start=start, state="running", threads=4)})
                self.assertEqual(json.loads(events.get_nowait())["event"], "restart")
                broker.refresh({})
                self.assertEqual(json.loads(events.get_nowait())["event"], "stopped")
        asyncio.run(run())

    def test_auth_fields_lifecycle(self):
        with (tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b,
              subprocess.Popen(["sleep", "10"]) as target):
            try:
                policy = {identity(target.pid): RULE, "system:demo.service": TASK}
                with serving(Path(a), policy) as first, serving(Path(b), {}) as second:
                    self.assertEqual(next(requests(folder=Path(b))), [])
                    self.assertEqual(next(requests("stats 0", Path(a))),
                                     dict(id="0", source="host", state="running", threads=1))
                    for op in ("stats 1", "stats /proc/self", "stop 0", "register"):
                        self.assertEqual(next(requests(op, Path(a))), {"error": "denied"})
                    for token in (second.token, "bad"):
                        with socket.socket(socket.AF_UNIX) as s:
                            s.settimeout(3)
                            s.connect(a + "/socket")
                            s.sendall((token + " list\n").encode())
                            self.assertEqual(s.recv(100), b"")
                    stream = requests("subscribe", Path(a))
                    self.assertEqual(len(next(stream)), 1)
                    target.terminate()
                    target.wait()
                    self.assertEqual(next(stream)["event"], "stopped")
                    stream.close()
                self.assertFalse(first.fds)
            finally:
                if target.poll() is None:
                    target.terminate()

    def test_mixed_namespace(self):
        policy = {"system:demo.service": TASK, identity(os.getpid()): RULE}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = "ps -eo pid,comm; /run/appsbx-services/services stats 0; exec cat"
            with launch(root, policy, BASE + ["/usr/bin/bash", "-c", script]) as args:
                mount = Path(args[args.index("/run/appsbx-services") - 1])
                with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                    try:
                        lines = []
                        while line := proc.stdout.readline():
                            if line.startswith(b"{"):
                                break
                            lines.append(line)
                        self.assertIn(b"test-worker", b"".join(lines))
                        self.assertEqual(json.loads(line)["source"], "host")
                        rows = live(root)
                        self.assertEqual({r["source"] for r in rows}, {"host", "native", "placeholder"})
                        child, = [r for r in rows if r["source"] == "placeholder"]
                        self.assertEqual(child["name"], TASK["task"])
                        self.assertNotIn("pid", next(r for r in rows if r["source"] == "host"))
                        children = json.loads((root / svc.LIVE).read_text())["children"]
                    finally:
                        proc.stdin.close()
                    self.assertEqual(proc.wait(timeout=5), 0)
            self.assertFalse(mount.exists())
            self.assertEqual(live(root), [])
            self.assertTrue(all(not svc.sample(pid.split(":")[0]) for pid in children))

    def test_cross_namespace_with_copied_capability(self):
        # Even an intentionally shared mount and valid key cannot cross PID namespaces.
        with tempfile.TemporaryDirectory() as directory:
            policy = {identity(os.getpid()): RULE}
            with launch(Path(directory), policy, BASE + ["/usr/bin/cat"]) as args:
                mount = args[args.index("/run/appsbx-services") - 1]
                with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                    try:
                        proc.stdin.write(b"ready\n")
                        proc.stdin.flush()
                        self.assertEqual(proc.stdout.readline(), b"ready\n")
                        other = BASE[:-1] + ["--ro-bind", mount, "/run/appsbx-services", "--",
                                            "/run/appsbx-services/services", "list"]
                        attempt = subprocess.run(other, capture_output=True, timeout=5)
                        self.assertNotEqual(attempt.returncode, 0)
                        self.assertEqual(attempt.stdout, b"")
                        self.assertFalse(attempt.stderr)
                    finally:
                        proc.stdin.close()

    def test_discovery(self):
        def fake(tool, flag, *args):
            if flag == "--user":
                return ""
            if tool == "systemctl":
                return "MainPID=1\nId=test.service\nDescription=Test unit\nActiveState=active"
            return "org.example.Test 1 init root\n:1.0 1 init root"
        with mock.patch.object(svc, "command", side_effect=fake):
            rows = svc.discover()
        self.assertIn(identity(os.getpid()), rows)
        self.assertIn("bus:org.example.Test", rows)
        self.assertNotIn("bus::1.0", rows)
        self.assertEqual(rows["system:test.service"]["description"], "Test unit")

    def test_live_without_host_services(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(live(root), [])
            code = "import subprocess, sys; sys.exit(subprocess.call(sys.argv[3:]))"
            args = ["python3", "-c", code, "--identity-dir", directory, *BASE, "/usr/bin/cat"]
            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                try:
                    proc.stdin.write(b"ready\n")
                    proc.stdin.flush()
                    self.assertEqual(proc.stdout.readline(), b"ready\n")
                    rows = live(root)
                    self.assertEqual({r["source"] for r in rows}, {"native"})
                    self.assertEqual({r["name"] for r in rows}, {"bwrap", "cat"})
                    self.assertEqual(min(r["pid"] for r in rows), 1)
                    self.assertEqual(live(root / "other"), [])
                finally:
                    proc.stdin.close()
            self.assertEqual(live(root), [])

    def test_groups(self):
        def unit(name, pid=1):
            return dict(name=name, pid=pid)
        rows = {"system:NetworkManager.service": unit("NetworkManager.service"),
                "system:systemd-resolved.service": unit("systemd-resolved.service"),
                "system:systemd-logind.service": unit("systemd-logind.service"),
                "system:systemd-sysctl.service": unit("systemd-sysctl.service", 0),
                "system:dbus.service": unit("dbus.service"),
                "bus:org.freedesktop.login1": unit("org.freedesktop.login1"),
                "system:example.service": unit("example.service"),
                "proc:x:1:1": unit("NetworkManager")}
        groups = svc.group_members(rows)
        self.assertEqual(groups["Network"], ["system:NetworkManager.service", "system:systemd-resolved.service"])
        self.assertEqual(groups["Operating system"], ["system:systemd-logind.service"])
        self.assertEqual(groups["D-Bus"], ["system:dbus.service", "bus:org.freedesktop.login1"])
        self.assertEqual(svc.task_name("org.freedesktop.login1"), "login1")
        self.assertEqual(svc.task_name("snapd.apparmor.service"), "snapd.apparmor")

    def test_group_selection(self):
        try:
            from appsbx.service_dialog import ServicesDialog, CHECK, OFF, PARTIAL
            from PySide6.QtWidgets import QApplication
        except ModuleNotFoundError:
            self.skipTest("Requires Qt")
        app = QApplication.instance() or QApplication([])
        keys = ["system:avahi-daemon.service", "system:cron.service", "system:ssh.service"]
        rows = {key: dict(name=key[7:], pid=1, state="running") for key in keys}
        with tempfile.TemporaryDirectory() as directory, mock.patch("appsbx.service_dialog.discover", return_value={}):
            dialog = ServicesDialog(Path(directory), "Groups")
            dialog.timer.stop()
            dialog.policy = {keys[2]: dict(RULE, name="ssh.service")}
            dialog.populate(rows)
            def heading():
                return dialog.tree.topLevelItem(0)
            self.assertEqual(heading().checkState(0), PARTIAL)
            network = dialog.groups["Network"]
            disabled, placeholder, broker = network.menu().actions()
            self.assertEqual(broker.text(), "Metadata broker · 1 of 2")
            broker.trigger()
            self.assertEqual(set(dialog.policy), {keys[0], keys[2]})
            self.assertEqual({rule["mode"] for rule in dialog.policy.values()}, {"broker"})
            self.assertEqual(dialog.policy[keys[2]]["fields"], RULE["fields"])
            self.assertEqual([a.isChecked() for a in (disabled, placeholder, broker)], [False, False, True])
            self.assertTrue(network.text().startswith("✓"))
            svc.validate(dialog.policy)
            placeholder.trigger()
            self.assertEqual({rule["mode"] for rule in dialog.policy.values()}, {"placeholder"})
            self.assertEqual(dialog.policy[keys[2]]["fields"], RULE["fields"])
            before = dict(dialog.policy)
            with mock.patch("appsbx.service_dialog.BROKER_LIMIT", 1):
                broker.trigger()
            self.assertEqual(dialog.policy, before)
            self.assertIn("not changed", dialog.notice.text())
            self.assertTrue(placeholder.isChecked())
            self.assertFalse(broker.isChecked())
            heading().setCheckState(0, CHECK)
            app.processEvents()
            self.assertEqual(set(dialog.policy), set(keys))
            self.assertEqual(heading().checkState(0), CHECK)
            disabled.trigger()
            self.assertEqual(set(dialog.policy), {keys[1]})
            self.assertFalse(network.text().startswith("✓"))
            dialog.search.setText("cron")
            heading().setCheckState(0, OFF)
            app.processEvents()
            self.assertEqual(dialog.policy, {})
            dialog.save()
            dialog.deleteLater()
            app.processEvents()

    def test_placeholder_only_and_termination(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy = {"system:demo.service": TASK}
            with launch(root, policy, BASE + ["/usr/bin/cat"]) as args:
                with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                    try:
                        proc.stdin.write(b"ready\n")
                        proc.stdin.flush()
                        self.assertEqual(proc.stdout.readline(), b"ready\n")
                        rows = live(root)
                        self.assertEqual({r["source"] for r in rows}, {"native", "placeholder"})
                        registry = json.loads((root / svc.LIVE).read_text())
                        child = int(next(iter(registry["children"])).split(":")[0])
                        parent = svc.sample(child)["parent"]
                        os.kill(parent, 15)
                        self.assertNotEqual(proc.wait(timeout=5), 0)
                        self.assertIsNone(svc.sample(child))
                    finally:
                        proc.stdin.close()

    def test_guarded_launch(self):
        from tests.test_appsbx import load_profile, EXAMPLE, ensure_identity, prepare_runtime_bundle, prepare_plan, execute
        profile = load_profile(EXAMPLE)
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state"
            ident = ensure_identity(profile, state)
            app = Path(directory) / "app"
            app.mkdir()
            shutil.copy2("/bin/sh", app / "test")
            bundle = prepare_runtime_bundle(app, ["/opt/app/test"], state)
            plan = prepare_plan(profile, ident, app, ["/opt/app/test", "-c",
                "/run/appsbx-services/services list > $HOME/result"], "stub", bundle)
            (ident.state_dir / svc.POLICY).write_text(json.dumps({"system:test": TASK, identity(os.getpid()): RULE}))
            self.assertEqual(execute(plan), 0)
            self.assertEqual(json.loads((ident.home_dir / "result").read_text())[0]["state"], "running")

    def test_dialog(self):
        try:
            from appsbx.service_dialog import ServicesDialog, CHECK
            from PySide6.QtWidgets import QApplication
        except ModuleNotFoundError:
            self.skipTest("Requires Qt")
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as directory, mock.patch("appsbx.service_dialog.discover", return_value={}):
            root = Path(directory)
            dialog = ServicesDialog(root, "Demo")
            dialog.populate({"system:test.service": dict(name="test.service", state="running")})
            dialog.search.setText("missing")
            self.assertEqual(dialog.tree.topLevelItemCount(), 0)
            dialog.search.setText("test")
            item = dialog.tree.topLevelItem(0).child(0)
            item.setCheckState(0, CHECK)
            self.assertEqual(dialog.policy["system:test.service"]["mode"], "placeholder")
            dialog.mode.setCurrentIndex(2)
            dialog.edit()
            dialog.save()
            self.assertEqual(svc.load_policy(root)["system:test.service"]["fields"], ["state"])
            self.assertFalse(svc.load_policy(root / "other"))
            dialog.deleteLater()
            app.processEvents()
