"""Defensive regression checks using only disposable local profiles and test tasks."""
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from appsbx import services
from appsbx.service_broker import Broker, launch
from tests.test_services import BASE, RULE, TASK, identity, serving


def wait_for(predicate, seconds=8):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(.05)
    return False


class Hardening(unittest.TestCase):
    def test_ownership_changes(self):
        first = "MainPID=1\nId=unit.service\nActiveState=active"
        with patch.object(services, "command", side_effect=[first, first.replace("PID=1", "PID=2")]):
            self.assertEqual(services.discover({"user:unit.service": RULE}), {})
        with patch.object(services, "command", side_effect=["org.test 1 init", "org.test 2 other"]):
            self.assertEqual(services.discover({"bus:org.test": RULE}), {})

    @unittest.skipUnless(hasattr(os, "pidfd_open"), "requires pidfds")
    def test_changed_between_snapshot_and_pidfd(self):
        async def run():
            key = identity(os.getpid())
            row = services.sample(os.getpid())
            broker = Broker(None, {key: RULE})
            with patch("appsbx.service_broker.sample", return_value=dict(start=row["start"]+1)):
                broker.refresh({key: row})
            self.assertFalse(broker.fds)
            self.assertEqual(broker.cache["0"], dict(source="host", id="0", state="stopped"))
        asyncio.run(run())

    def test_reject_invalid_policy_and_missing_pid_boundary(self):
        # Invalid policies must not create any capabilities or processes.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(ValueError), launch(root, {"proc:test": dict(RULE, fields=["exe"])}, BASE):
                self.fail()
            with self.assertRaises(ValueError), launch(root, {}, ["bwrap", "--", "/bin/true"]):
                self.fail()
            self.assertEqual(list(root.iterdir()), [])

    def test_unregistered_broker_rejects_valid_token(self):
        async def run(folder):
            broker = Broker(folder, {identity(os.getpid()): RULE})
            ready = asyncio.Event()
            server = asyncio.create_task(broker.run(ready))
            await asyncio.wait_for(ready.wait(), 3)
            reader, writer = await asyncio.open_unix_connection(folder / "socket")
            try:
                writer.write(broker.token.encode() + b" list\n")
                self.assertEqual(await asyncio.wait_for(reader.read(), 3), b"")
            finally:
                writer.close()
                broker.stop()
                await server
        with tempfile.TemporaryDirectory() as directory:
            asyncio.run(run(Path(directory)))

    def test_partial_startup_no_pidfd_leak(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = len(os.listdir("/proc/self/fd"))
            with patch("appsbx.service_broker.Broker.publish", side_effect=OSError("test failure")):
                with self.assertRaises(OSError), serving(root, {identity(os.getpid()): RULE}):
                    self.fail()
            self.assertEqual(len(os.listdir("/proc/self/fd")), original)
            self.assertEqual(list(root.iterdir()), [])

    def test_registration_credential_retired_and_duplicate_launch_denied(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rules = {identity(os.getpid()): RULE}
            with launch(root, rules, BASE + ["/usr/bin/cat"]) as argv:
                folder = Path(argv[argv.index("/run/appsbx-services") - 1])
                bootstrap = (folder / "key").read_bytes()
                self.assertEqual((folder / "socket").stat().st_mode & 0o777, 0o600)
                with self.assertRaises(BlockingIOError), launch(root, rules, BASE):
                    self.fail()
                with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                    try:
                        proc.stdin.write(b"hello\n")
                        proc.stdin.flush()
                        self.assertEqual(proc.stdout.readline(), b"hello\n")
                        self.assertFalse((folder / "tasks").exists())
                        self.assertNotEqual(bootstrap, (folder / "key").read_bytes())
                        self.assertEqual((folder / "key").stat().st_mode & 0o777, 0o600)
                    finally:
                        proc.stdin.close()
            self.assertFalse(folder.exists())

    def test_bad_frames_and_disconnected_subscribers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with serving(root, {identity(os.getpid()): RULE}) as broker:
                prefix = broker.token.encode() + b" "
                for payload in (b"\n", b"x"*300+b"\n", prefix+b"list", b"wrong stats 0\n"):
                    with socket.socket(socket.AF_UNIX) as peer:
                        peer.settimeout(3)
                        peer.connect(str(root / "socket"))
                        peer.sendall(payload)
                        peer.shutdown(socket.SHUT_WR)
                        self.assertFalse(peer.recv(4096))
                with socket.socket(socket.AF_UNIX) as peer:
                    peer.connect(str(root / "socket"))
                    peer.sendall(prefix + b"subscribe\n")
                    self.assertTrue(peer.recv(4096))
            self.assertFalse(broker.watchers)
            self.assertFalse(broker.handlers)
            self.assertFalse(broker.fds)

    def test_supervisor_partial_initialization(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with launch(root, {"system:test": TASK}, BASE + ["/usr/bin/true"]) as argv:
                folder = Path(argv[argv.index("/run/appsbx-services") - 1])
                (folder / "tasks").write_text("first\ninvalid-too-long-for-a-task\n")
                result = subprocess.run(argv, timeout=10)
                self.assertEqual(result.returncode, 125)
            self.assertFalse(folder.exists())
            self.assertFalse((root / services.LIVE).exists())

    def test_large_inventory_paging_and_selection(self):
        try:
            from appsbx.service_dialog import ServicesDialog, CHECK, PAGE_SIZE
            from PySide6.QtWidgets import QApplication
        except ModuleNotFoundError:
            self.skipTest("Requires Qt")
        app = QApplication.instance() or QApplication([])
        rows = {f"system:test{i}.service": dict(name=f"test{i}.service", state="running")
                for i in range(5000)}
        with tempfile.TemporaryDirectory() as directory, patch("appsbx.service_dialog.discover", return_value={}):
            root = Path(directory)
            dialog = ServicesDialog(root, "Large")
            dialog.timer.stop()
            dialog.populate(rows)
            self.assertEqual(dialog.tree.topLevelItem(0).childCount(), PAGE_SIZE)
            dialog.next_page.click()
            self.assertEqual(dialog.page, 1)
            item = dialog.tree.topLevelItem(0).child(0)
            key = "system:" + item.text(0)
            item.setCheckState(0, CHECK)
            dialog.selected_only.setChecked(True)
            self.assertEqual(dialog.tree.topLevelItem(0).childCount(), 1)
            dialog.save()
            self.assertEqual(list(services.load_policy(root)), [key])
            self.assertFalse(services.load_policy(root / "another"))
            dialog.deleteLater()
            app.processEvents()

    def test_controller_sigkill(self):
        code = """
import json, os, subprocess, sys
from pathlib import Path
from tests.test_services import BASE, RULE, TASK, identity
from appsbx.service_broker import launch
from appsbx.services import LIVE
root = Path(sys.argv[1])
rules = {identity(os.getpid()): RULE, 'system:demo': TASK}
with launch(root, rules, BASE + ['/usr/bin/cat']) as args:
    guest = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    guest.stdin.write(b'ok\\n')
    guest.stdin.flush()
    assert guest.stdout.readline() == b'ok\\n'
    print(json.dumps([args[args.index('/run/appsbx-services') - 1],
                      json.loads((root / LIVE).read_text())]), flush=True)
    sys.stdin.readline()
"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with subprocess.Popen([sys.executable, "-c", code, directory], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE) as controller:
                try:
                    folder, reg = json.loads(controller.stdout.readline())
                finally:
                    controller.kill()
                    controller.wait(timeout=5)
            self.assertTrue(wait_for(lambda: not Path(folder).exists() and not (root / services.LIVE).exists()))
            for key in reg["children"]:
                pid, start = map(int, key.split(":"))
                self.assertTrue(wait_for(lambda: (services.sample(pid) or {}).get("start") != start))
