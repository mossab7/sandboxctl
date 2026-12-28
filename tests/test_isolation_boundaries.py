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
from appsbx.runtime import CPU_ROOT, execute, prepare_plan, staged_cpu_mount
from appsbx.network import private_bwrap_arguments
from appsbx.profile import ProfileError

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

    def test_cpu_tree_is_private_complete_and_read_only(self):
        subprocess.run(["cc", "-Wall", "-Werror", ROOT / "tests/fixtures/check_cpu_mount.c",
                        "-o", self.app / "check"], check=True)
        bundle = prepare_runtime_bundle(self.app, self.cmd, self.identity.state_dir)
        plan = prepare_plan(self.profile, self.identity, self.app, self.cmd, "stub", bundle)
        (self.identity.files_dir / "unrelated").write_text("private")
        expected = {Path(p).relative_to(CPU_ROOT): src.read_bytes()
                    for p, src in plan.identity_files.items() if p.startswith(CPU_ROOT + "/")}
        original = plan.argv.copy()
        with staged_cpu_mount(plan) as staged:
            folder = Path(staged.argv[plan.cpu_mount_start + 1])
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
            self.assertEqual({p.relative_to(folder): p.read_bytes()
                              for p in folder.rglob("*") if p.is_file()}, expected)
            self.assertEqual(staged.argv.count("--ro-bind"), original.count("--ro-bind") - len(expected) + 1)
            with staged_cpu_mount(plan) as second:
                self.assertNotEqual(str(folder), second.argv[plan.cpu_mount_start + 1])
        self.assertFalse(folder.exists())
        self.assertEqual(execute(plan), 0)
        self.assertEqual(plan.argv, original)

    def test_cpu_staging_rejects_links_and_modified_layout(self):
        plan = prepare_plan(self.profile, self.identity, self.app, self.cmd, "stub", self.bundle())
        with self.assertRaises(ValueError), staged_cpu_mount(replace(plan, argv=["extra", *plan.argv])):
            self.fail("accepted changed layout")
        source = plan.identity_files[CPU_ROOT + "/online"]
        source.unlink()
        source.symlink_to(self.other.file_paths()[CPU_ROOT + "/online"])
        with self.assertRaises((ProfileError, OSError)), staged_cpu_mount(plan):
            self.fail("followed linked CPU source")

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

    def _probe(self, root, command, limits=None):
        """Run one program in a real offline sandbox whose files are in root."""
        profile = self.profile
        app = root / "app"
        app.mkdir(exist_ok=True)
        for name in ("grep", "sh"):
            shutil.copy2(f"/bin/{name}", app / name)
        identity = ensure_identity(profile, root / "state")
        bundle = prepare_runtime_bundle(app, command, identity.state_dir)
        plan = prepare_plan(profile, identity, app, command, "stub", bundle)
        return execute(replace(plan, limits=limits) if limits else plan)

    def test_host_paths_are_absent_from_process_command_lines(self):
        with tempfile.TemporaryDirectory(prefix="appsbx-hostpath-") as directory:
            root = Path(directory)
            search = ["/opt/app/grep", "-qa"]
            # The control proves that process 1 is visible and readable. The
            # command itself is listed there, so no pattern may match itself.
            self.assertEqual(self._probe(root, [*search, "b[w]rap", "/proc/1/cmdline"]), 0)
            self.assertEqual(self._probe(root, [*search, "ro-[b]ind", "/proc/1/cmdline"]), 1)
            self.assertEqual(self._probe(root, [*search, "appsbx-[h]ostpath-", "/proc/1/cmdline"]), 1)

    def test_private_arguments_are_closed_before_the_application_starts(self):
        with tempfile.TemporaryDirectory() as directory:
            script = 'for fd in /proc/self/fd/*; do case "${fd##*/}" in 0|1|2) ;; *) ' \
                     '[ ! -e "$fd" ] || exit 9;; esac; done'
            self.assertEqual(self._probe(Path(directory), ["/opt/app/sh", "-c", script]), 0)

    def test_private_arguments_round_trip(self):
        command = ["bwrap", "--setenv", "NAME", "two words\n", "--setenv", "EMPTY", "", "--", "/opt/app/x", "--"]
        short, descriptor = private_bwrap_arguments(command)
        with open(descriptor, "rb") as stream:
            self.assertEqual(stream.read().split(b"\0")[:-1], [item.encode() for item in command[1:7]])
        self.assertEqual(short, ["bwrap", "--args", str(descriptor), "--", "/opt/app/x", "--"])
