"""Safety properties for disposable offline guests and their private directories."""
from dataclasses import replace
import fcntl
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

from appsbx.display import (DisplayError, create_private_display, remove_private_display,
                            validate_private_display)
from appsbx.elf import prepare_runtime_bundle
from appsbx.identity import ensure_identity
from appsbx.profile import load_profile
from appsbx.runtime import prepare_plan

ROOT = Path(__file__).resolve().parents[1]


class IsolationBoundaries(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.profile = load_profile(ROOT / "profiles/example.toml")
        self.identity = ensure_identity(self.profile, self.root / "one")
        self.other = ensure_identity(self.profile, self.root / "two")
        self.app = self.root / "app"
        self.app.mkdir()
        self.cmd = ["/opt/app/check"]

    def bundle(self):
        shutil.copy2("/bin/true", self.app / "check")
        return prepare_runtime_bundle(self.app, self.cmd, self.identity.state_dir)

    def test_display_must_belong_to_same_instance(self):
        other = create_private_display(self.other.state_dir)
        bundle = self.bundle()
        script = bundle.root / "dummy"
        script.touch()
        with self.assertRaises(ValueError):
            prepare_plan(self.profile, self.identity, self.app, self.cmd, "stub",
                         replace(bundle, display_script=script), "xvfb",
                         display_socket_dir=other.x11_dir, display_number=other.display_number)

    def test_reject_replaced_display_root_during_cleanup(self):
        other = create_private_display(self.other.state_dir)
        alias = self.identity.state_dir / "displays"
        alias.symlink_to(other.root.parent)
        replaced = replace(other, root=alias / other.root.name, x11_dir=alias / other.root.name / "x11")
        remove_private_display(replaced, self.identity.state_dir)
        self.assertTrue(other.root.is_dir())
        with self.assertRaises(DisplayError):
            create_private_display(self.identity.state_dir)

    def test_reject_linked_socket_directory(self):
        display = create_private_display(self.identity.state_dir)
        saved = display.root / "saved"
        display.x11_dir.rename(saved)
        display.x11_dir.symlink_to(saved)
        with self.assertRaises(DisplayError):
            validate_private_display(display, self.identity.state_dir)

    def test_reject_link_in_game_mount_parent(self):
        bundle = self.bundle()
        shared = self.root / "shared"
        shared.mkdir(mode=0o700)
        for name in ("manifest.json", "dofus1electron"):
            (shared / name).touch()
        (self.identity.home_dir / ".config").symlink_to(self.other.home_dir)
        with self.assertRaises(ValueError):
            prepare_plan(self.profile, self.identity, self.app, self.cmd, "stub", bundle,
                         shared_game_root=shared)
        self.assertFalse((self.other.home_dir / "Ankama").exists())

    def test_unsafe_stale_owner_records_are_preserved(self):
        from appsbx.display import OWNER_FILE, cleanup_orphaned_displays
        session = create_private_display(self.identity.state_dir)
        for owner in ("[]", '{"pid":-1}', '{"pid":true}', '{"pid":999999999999999999999}',
                      '{"pid":999999999}' + ' ' * 1024):
            (session.root / OWNER_FILE).write_text(owner)
            cleanup_orphaned_displays(self.identity.state_dir)
            self.assertTrue(session.root.exists())

    def test_reject_linked_game_source_and_target(self):
        bundle = self.bundle()
        shared = self.root / "shared"
        shared.mkdir(mode=0o700)
        for name in ("manifest.json", "dofus1electron"):
            (shared / name).touch()
        alias = self.root / "alias"
        alias.symlink_to(shared)
        with self.assertRaises(ValueError):
            prepare_plan(self.profile, self.identity, self.app, self.cmd, "stub", bundle,
                         shared_game_root=alias)
        parent = self.identity.home_dir / ".config" / "Ankama"
        parent.mkdir(mode=0o700, parents=True)
        (parent / "Retro").symlink_to(self.other.home_dir)
        with self.assertRaises(ValueError):
            prepare_plan(self.profile, self.identity, self.app, self.cmd, "stub", bundle,
                         shared_game_root=shared)

    def test_forced_teardown_releases_child_and_private_state(self):
        subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-O2",
                        ROOT / "tests/fixtures/isolation_child.c", "-o", self.app / "check"], check=True)
        bundle = prepare_runtime_bundle(self.app, self.cmd, self.identity.state_dir)
        identities = [self.identity, self.other]
        plans = []
        for index, identity in enumerate(identities):
            (identity.home_dir / f"owner-{index}").write_text("private")
            plans.append(prepare_plan(self.profile, identity, self.app, self.cmd + [str(index)],
                                      "stub", bundle))
        jobs = []
        try:
            for plan in plans:
                jobs.append(subprocess.Popen(plan.argv, env={"LANG": "C", "PATH": "/usr/bin:/bin"},
                                             start_new_session=True))
            for proc, identity in zip(jobs, identities):
                deadline = time.monotonic() + 10
                while not (identity.home_dir / "ready").exists():
                    self.assertIsNone(proc.poll(), "guest isolation check failed")
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.02)
            for index, (proc, identity) in enumerate(zip(jobs, identities)):
                with (identity.home_dir / "held").open() as held:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(held, fcntl.LOCK_NB | fcntl.LOCK_EX)
                    proc.send_signal((signal.SIGKILL, signal.SIGTERM)[index])
                    proc.wait(timeout=5)
                    deadline = time.monotonic() + 5
                    while True:
                        try:
                            fcntl.flock(held, fcntl.LOCK_NB | fcntl.LOCK_EX)
                            break
                        except BlockingIOError:
                            self.assertLess(time.monotonic(), deadline, "orphan retained lock")
                            time.sleep(.02)
                    if index == 0:
                        self.assertIsNone(jobs[1].poll())
        finally:
            for proc in jobs:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=5)
