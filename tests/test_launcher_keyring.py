from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from appsbx.elf import prepare_runtime_bundle
from appsbx.identity import ensure_identity
from appsbx.keyring import prompt
from appsbx.profile import load_profile
from appsbx.runtime import execute, prepare_plan


class LauncherKeyringTests(unittest.TestCase):
    @patch("appsbx.keyring.subprocess.run")
    def test_prompt_confirmation_and_existing_keyring(self, run):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run.return_value = subprocess.CompletedProcess([], 0, b"example\n")
            self.assertEqual(prompt("example", root), b"example")
            self.assertEqual(run.call_count, 2)
            file = root / ".local/share/keyrings/login.keyring"
            file.parent.mkdir(parents=True)
            file.touch()
            self.assertEqual(prompt("example", root), b"example")
            self.assertEqual(run.call_count, 3)

    @patch("appsbx.keyring.subprocess.run")
    def test_cancel_empty_and_mismatch(self, run):
        with tempfile.TemporaryDirectory() as tmp:
            for answers in ([(1, b"")], [(0, b"\n")], [(0, b"a"), (0, b"b")]):
                run.side_effect = [subprocess.CompletedProcess([], rc, data) for rc, data in answers]
                with self.assertRaises(ValueError):
                    prompt("example", Path(tmp))

    @unittest.skipUnless(shutil.which("gnome-keyring-daemon"), "requires GNOME Keyring")
    def test_private_bus_reopen_and_reject_wrong_password(self):
        profile = load_profile(Path(__file__).parents[1] / "profiles/example.toml")
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            identity = ensure_identity(profile, state)
            app = Path(tmp) / "app"
            app.mkdir()
            shutil.copy2("/bin/sh", app / "zaap")
            os.link(app / "zaap", app / "ankama-launcher-2")
            command = ["/opt/app/zaap", "-c", """
                case "$DBUS_SESSION_BUS_ADDRESS" in unix:path=/run/appsbx/session-bus*) ;; *) exit 2;; esac
                test "$DBUS_SYSTEM_BUS_ADDRESS" = unix:path=/run/appsbx/disabled-system-bus || exit 3
                if read -r leftover; then exit 4; fi
                : > "$HOME/launched"
            """]
            bundle = prepare_runtime_bundle(app, command, state)
            plan = prepare_plan(profile, identity, app, command, "stub", bundle)
            marker = identity.home_dir / "launched"
            password = os.urandom(32).hex().encode()
            for supplied, expected in [(password, True), (b"wrong", False), (password, True)]:
                with patch("appsbx.keyring.prompt", return_value=supplied):
                    self.assertEqual(execute(plan) == 0, expected)
                self.assertEqual(marker.exists(), expected)
                marker.unlink(missing_ok=True)
                self.assertNotIn(password.decode(), repr(plan))
