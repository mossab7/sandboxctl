from __future__ import annotations

import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from appsbx import install
from appsbx.paths import state_root


class InstallTests(unittest.TestCase):
    def test_gui_bootstrap(self):
        from appsbx import gui

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wrapper = root / "wrapper"
            with (mock.patch.object(gui, "PROJECT_ROOT", root),
                  mock.patch.object(install, "launcher_paths", return_value=(wrapper, None)),
                  mock.patch.object(install, "create_venv") as create,
                  mock.patch.object(os, "execve", side_effect=SystemExit) as execute,
                  mock.patch.dict(os.environ, {}, clear=True)):
                with self.assertRaises(SystemExit):
                    gui._start_with_qt()
                create.assert_called_once_with(root)
                self.assertEqual(execute.call_args.args[0], root / ".venv/bin/python")
                wrapper.write_text("#!/bin/bash\n" + install.LAUNCHER_MARKER)
                wrapper.chmod(0o700)
                with self.assertRaises(SystemExit):
                    gui._start_with_qt()
                self.assertEqual(execute.call_args.args[0], wrapper)
                self.assertEqual(create.call_count, 1)
                os.environ.update(execute.call_args.args[2])
                with self.assertRaises(SystemExit):
                    gui._start_with_qt()
                self.assertEqual(create.call_count, 2)
                os.environ.update(execute.call_args.args[2])
                self.assertEqual(gui._start_with_qt(), 2)

    def test_gui_install_checks_qt_after_installing_requirements(self):
        root = Path("/example")
        commands = install.create_venv(root, dry_run=True)
        self.assertEqual(commands[-2][-2:], ["-r", str(root / "requirements-gui.txt")])
        self.assertEqual(commands[-1][0], str(root / ".venv/bin/python"))
        self.assertIn("PySide6", commands[-1][-1])

    def test_debian_x11_cursor_library_is_required(self):
        for optional in (False, True):
            self.assertIn("libxcb-cursor0", install.package_plan("apt", include_optional=optional))

    def test_build_and_extraction_tools_are_installed_everywhere(self):
        for manager in install.PACKAGE_MAP:
            packages = install.package_plan(manager, include_optional=False)
            self.assertIn("gcc", packages)
            self.assertTrue({"squashfs-tools", "squashfs"} & set(packages))

    def test_check_reports_launch_blockers(self):
        denied = mock.Mock(returncode=1, stdout="", stderr="bwrap: setting up uid map: Permission denied")
        with mock.patch.object(install.subprocess, "run", return_value=denied):
            result = install.check_namespaces()
        self.assertEqual(result.status, "error")
        self.assertIn("Permission denied", result.detail)
        with mock.patch.object(install, "select_browser", side_effect=install.BrowserError("none")):
            self.assertEqual(install.check_browser().status, "error")
        with mock.patch.object(install, "build_guard", side_effect=install.SyscallGuardError("no compiler")):
            self.assertEqual(install.check_syscall_guard().status, "error")

    def test_detect_package_manager_uses_supported_precedence(self):
        available = {"dnf": "/usr/bin/dnf", "pacman": "/usr/bin/pacman"}
        self.assertEqual(install.detect_package_manager(available.get), "dnf")
        self.assertIsNone(install.detect_package_manager(lambda _name: None))

    def test_package_plan_and_command_are_distro_specific(self):
        packages = install.package_plan("apt")
        self.assertIn("bubblewrap", packages)
        self.assertIn("nftables", packages)
        self.assertEqual(install.package_command("apt", ("bubblewrap",))[0:3], ["sudo", "apt-get", "install"])
        self.assertEqual(install.package_plan(None), [])

    def test_state_root_defaults_and_rejects_relative_override(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(state_root().name, "sandbox-state")
        with mock.patch.dict(os.environ, {"APPSBX_STATE_ROOT": "relative"}, clear=True):
            with self.assertRaisesRegex(ValueError, "absolute"):
                state_root()
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.dict(os.environ, {"APPSBX_STATE_ROOT": directory}, clear=True):
                self.assertEqual(state_root(), Path(directory).resolve())

    def test_copy_verifies_bundled_payload_and_creates_private_state(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = base / "source"
            executable = source / "apps/zaap.AppDir/zaap"
            executable.parent.mkdir(parents=True)
            executable.write_bytes(b"\x7fELF\x02minimal-payload")
            executable.chmod(0o700)
            destination = base / "installed"
            state = base / "state"
            install.install_user_copy(source, destination, state)
            self.assertTrue((destination / "apps/zaap.AppDir/zaap").is_file())
            self.assertEqual(state.stat().st_mode & 0o777, 0o700)
            self.assertTrue((destination / install.INSTALL_MARKER).is_file())
            self.assertTrue((state / install.STATE_MARKER).is_file())

    def test_copy_can_install_engine_without_a_proprietary_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = base / "source"
            source.mkdir()
            destination = base / "installed"
            install.install_user_copy(source, destination, base / "state", allow_missing_payload=True)
            self.assertTrue((destination / install.INSTALL_MARKER).is_file())

    def test_failed_upgrade_keeps_application_and_unmanaged_sibling(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            app, state, src = base / "app", base / "state", base / "src"
            src.mkdir()
            (src / "version").write_text("old")
            install.install_user_copy(src, app, state, allow_missing_payload=True)
            (src / "version").write_text("new")
            sibling = base / "app.new"
            sibling.mkdir()
            (sibling / "keep").touch()
            with self.assertRaises(ValueError):
                install.install_user_copy(src, app, state, replace=True)
            self.assertEqual((app / "version").read_text(), "old")
            self.assertTrue((sibling / "keep").exists())
            with (mock.patch.object(install, "PROJECT_ROOT", src),
                  mock.patch.object(install, "create_venv", side_effect=OSError("no wheels")),
                  self.assertRaisesRegex(OSError, "no wheels")):
                install.main(["install", "--update", "--prefix", str(app), "--state-dir", str(state),
                              "--skip-system-packages", "--skip-network-helper", "--skip-launcher-download"])
            self.assertEqual((app / "version").read_text(), "old")

    def test_launcher_quotes_custom_paths_and_remembers_state(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            state = base / "state with $spaces"
            state.mkdir()
            (state / install.STATE_MARKER).touch()
            with mock.patch.object(install, "launcher_paths", return_value=(base / "run", base / "entry")):
                install.write_launchers(base / "test app", state)
                self.assertEqual(install._remembered_state_dir(), state)
                subprocess.run(["bash", "-n", str(base / "run")], check=True)

    def test_uninstall_refuses_unmanaged_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "unmanaged"):
                install.uninstall(Path(directory) / "not-appsbx", Path(directory) / "state", remove_state=False, dry_run=True)

    def test_dry_run_does_not_copy_or_create_venv(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "app"
            with mock.patch.object(install, "PROJECT_ROOT", Path(__file__).parents[1]):
                exit_code = install.main([
                    "install", "--prefix", str(root), "--state-dir", str(Path(directory) / "state"),
                    "--dry-run", "--skip-system-packages", "--skip-network-helper",
                ])
            self.assertEqual(exit_code, 0)
            self.assertFalse(root.exists())

    def _bubblewrap(self, *, answer=None, accepted=False, blocked=True, existing=None, dry_run=False, fail=False):
        """Run the Bubblewrap step with every privileged command replaced."""
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            if existing is not None:
                (folder / "bwrap").write_text(existing, encoding="utf-8")
            calls = []

            def run(command, check):
                calls.append(command[1])
                if fail and command[1] == "apparmor_parser":
                    raise subprocess.CalledProcessError(1, command)

            stdin = mock.Mock()
            stdin.isatty.return_value = answer is not None
            stdin.readline.return_value = answer or ""
            errors = io.StringIO()
            with mock.patch.object(install, "APPARMOR_DIRECTORY", folder), \
                    mock.patch.object(install, "_bubblewrap_is_blocked", return_value=blocked), \
                    mock.patch.object(install, "check_namespaces", return_value=install.Check("bubblewrap", "ok", "")), \
                    mock.patch.object(install.subprocess, "run", side_effect=run), \
                    mock.patch.object(install.sys, "stdin", stdin), \
                    mock.patch.object(install.sys, "stderr", errors):
                try:
                    install.setup_bubblewrap(accepted=accepted, dry_run=dry_run)
                except subprocess.CalledProcessError:
                    calls.append("raised")
            return calls, errors.getvalue()

    def test_bubblewrap_is_allowed_only_after_a_clear_yes(self):
        changed = ["install", "apparmor_parser"]
        for answer in ("y\n", "YES\n"):
            calls, text = self._bubblewrap(answer=answer)
            self.assertEqual(calls, changed)
            self.assertIn("every program", text)
            self.assertIn("To undo it", text)
        for answer in ("\n", "n\n", "sure\n", ""):
            self.assertEqual(self._bubblewrap(answer=answer)[0], [])
        calls, text = self._bubblewrap()
        self.assertEqual(calls, [])
        self.assertIn("--allow-bubblewrap", text)
        self.assertEqual(self._bubblewrap(accepted=True), (changed, ""))

    def test_bubblewrap_step_leaves_other_systems_and_profiles_alone(self):
        self.assertEqual(self._bubblewrap(accepted=True, blocked=False), ([], ""))
        self.assertEqual(self._bubblewrap(accepted=True, dry_run=True), ([], ""))
        calls, text = self._bubblewrap(accepted=True, existing="profile bwrap {}")
        self.assertEqual(calls, [])
        self.assertIn("not changed", text)
        # A profile that cannot be loaded is not left behind.
        self.assertEqual(self._bubblewrap(accepted=True, fail=True)[0],
                         ["install", "apparmor_parser", "rm", "raised"])

    def test_general_consent_does_not_cover_bubblewrap(self):
        for option, accepted in (([], False), (["--allow-bubblewrap"], True)):
            with mock.patch.object(install, "setup_bubblewrap", side_effect=ValueError("stop")) as step, \
                    mock.patch.object(install, "package_plan", return_value=[]):
                with self.assertRaisesRegex(ValueError, "stop"):
                    install.main(["install", "--yes", *option])
            self.assertEqual(step.call_args.kwargs["accepted"], accepted)

    def test_blocked_bubblewrap_is_detected(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            restriction = folder / "restriction"
            profiles = folder / "profiles"
            profiles.mkdir()
            result = lambda status: mock.patch.object(
                install, "check_namespaces", return_value=install.Check("bubblewrap", status, ""))
            with mock.patch.object(install, "APPARMOR_RESTRICTION", restriction), \
                    mock.patch.object(install, "APPARMOR_DIRECTORY", profiles), \
                    mock.patch.object(install.shutil, "which", return_value="/usr/bin/bwrap"):
                with result("error"):
                    self.assertFalse(install._bubblewrap_is_blocked())
                    restriction.write_text("1\n", encoding="ascii")
                    self.assertTrue(install._bubblewrap_is_blocked())
                (profiles / "bwrap").write_text(install.BWRAP_PROFILE, encoding="utf-8")
                with result("ok"):
                    self.assertFalse(install._bubblewrap_is_blocked())

    def test_data_folder_in_use_is_kept_without_an_argument(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            shared, home, custom = base / "shared", base / "home", base / "custom"
            launcher = base / "bin/appsbx-gui"
            other = os.getuid() + 1
            shared.mkdir()

            def used(path):
                path.mkdir()
                (path / install.STATE_MARKER).write_text("appsbx persistent state\n", encoding="ascii")

            with mock.patch.object(install, "SYSTEM_STATE_ROOT", shared), \
                    mock.patch.object(install, "home_state_dir", return_value=home), \
                    mock.patch.object(install, "launcher_paths", return_value=(launcher, base / "entry")):
                self.assertEqual(install.default_state_dir(), shared / "data")
                used(home)
                self.assertEqual(install.default_state_dir(), home)
                used(shared / "data")
                self.assertEqual(install.default_state_dir(), shared / "data")
                used(custom)
                install.write_launchers(base / "app", custom)
                self.assertEqual(install.default_state_dir(), custom)
                # Another account's folder is never reused.
                with mock.patch.object(install.os, "getuid", return_value=other):
                    self.assertEqual(install.default_state_dir(), shared / f"data-{other}")

    def test_system_data_folder_is_private_and_created_once(self):
        with tempfile.TemporaryDirectory() as directory:
            shared = Path(directory)
            with mock.patch.object(install, "SYSTEM_STATE_ROOT", shared):
                commands = install.prepare_state_dir(shared / "data", dry_run=True)
                self.assertEqual(commands[-1][-3:], ["-m", "0700", str(shared / "data")])
                (shared / "data").mkdir()
                self.assertEqual(install.prepare_state_dir(shared / "data"), [])
                self.assertEqual(install.prepare_state_dir(shared / "other/data"), [])

    def test_purge_empties_a_data_folder_below_a_root_owned_parent(self):
        if os.getuid() == 0:
            self.skipTest("root can always remove the folder")
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            app, parent = base / "app", base / "system"
            state = parent / "data"
            for path, marker, text in ((app, install.INSTALL_MARKER, "appsbx installed application\n"),
                                       (state, install.STATE_MARKER, "appsbx persistent state\n")):
                path.mkdir(parents=True)
                (path / marker).write_text(text, encoding="ascii")
            (state / "nested").mkdir()
            parent.chmod(0o500)
            try:
                with mock.patch.object(install, "launcher_paths", return_value=(base / "a", base / "b")):
                    install.uninstall(app, state, remove_state=True, dry_run=False)
                self.assertEqual(list(state.iterdir()), [])
                self.assertFalse(app.exists())
            finally:
                parent.chmod(0o700)

    def test_launcher_uses_explicit_state_root(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            launchers = install.write_launchers(
                base / "app", base / "state", dry_run=False,
                local_bin=base / "bin", data_home=base / "data",
            )
            self.assertIn("APPSBX_STATE_ROOT=" + str(base / "state"), launchers[0].read_text(encoding="utf-8"))
            self.assertIn(install.LAUNCHER_MARKER, launchers[0].read_text(encoding="utf-8"))
            self.assertTrue(launchers[1].is_file())


if __name__ == "__main__":
    unittest.main()
