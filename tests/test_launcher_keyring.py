from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from appsbx.elf import prepare_runtime_bundle
from appsbx.identity import ensure_identity
from appsbx.keyring import prompt, unlock
from appsbx.profile import load_profile
from appsbx.runtime import execute, prepare_plan


class LauncherKeyringTests(unittest.TestCase):
    @unittest.skipUnless(all(shutil.which(tool) for tool in
                            ("zenity", "xdotool", "xvfb-run", "xauth")), "requires desktop test tools")
    def test_dialog_in_gui_c_locale(self):
        # Run the actual prompt on a private display with the GUI's minimal locale.
        script = """
import subprocess, tempfile
from pathlib import Path
from appsbx.keyring import prompt
with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp)
    file = home / ".local/share/keyrings/login.keyring"
    file.parent.mkdir(parents=True)
    file.touch()
    # A chained xdotool command retains the search result as its target.
    # Zenity may destroy it on key-down. Send through the private display's
    # keyboard after focus so key-up does not address a destroyed window.
    driver = subprocess.Popen(["sh", "-ec",
        "xdotool search --sync --onlyvisible --name AppSBX windowfocus --sync; "
        "exec xdotool key Escape"])
    try:
        try:
            prompt("zaap-1-i2", home)
        except ValueError as exc:
            assert "cancelled" in str(exc), exc
        else:
            raise AssertionError("expected cancel")
        assert driver.wait(timeout=2) == 0
    finally:
        if driver.poll() is None:
            driver.kill()
        driver.wait()
"""
        result = subprocess.run(
            ["xvfb-run", "-a", "timeout", "8", sys.executable, "-c", script],
            cwd=Path(__file__).resolve().parents[1],
            env={"PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"},
            capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    @patch("appsbx.keyring.subprocess.run")
    def test_dialog_failure_is_not_cancellation(self, run):
        run.return_value = subprocess.CompletedProcess([], 255, b"")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "Zenity.*255"):
                prompt("example", Path(tmp))

    @patch("appsbx.keyring.subprocess.run")
    def test_cancel_empty(self, run):
        with tempfile.TemporaryDirectory() as tmp:
            for rc, data in [(1, b""), (0, b"\n")]:
                run.return_value = subprocess.CompletedProcess([], rc, data)
                with self.assertRaises(ValueError):
                    prompt("example", Path(tmp))

    @patch("appsbx.keyring.prompt", side_effect=AssertionError("unexpected prompt"))
    @patch("appsbx.keyring._desktop")
    def test_instance_keys_independent_persistent_and_deleted(self, desktop, _prompt):
        from appsbx.instances import InstanceStore
        from appsbx.profile import ProfileError
        vault = {}

        def service(action, identifier, password=b""):
            if action == "store":
                vault[identifier] = password
            elif action == "clear":
                vault.pop(identifier, None)
            return vault.get(identifier, b"")

        desktop.side_effect = service
        profiles = Path(__file__).parents[1] / "profiles"
        with tempfile.TemporaryDirectory() as tmp:
            store = InstanceStore(Path(tmp), profiles, load_profile(profiles / "example.toml"))
            first = store.create("wifi")
            second = store.clone(first)
            def get(record):
                return unlock(record.profile_name, store.identity_dir(record) / "home")[0]

            a, b = get(first), get(second)
            self.assertNotEqual(a, b)
            self.assertEqual(a, get(first))
            self.assertRegex(a, b"^[0-9a-f]{64}$")
            self.assertNotIn(a, (store.identity_dir(first) / "launcher-keyring.id").read_bytes())
            desktop.side_effect = ValueError("locked")
            with self.assertRaises(ValueError):
                get(first)
            with self.assertRaises(ProfileError):
                store.delete(first)
            self.assertTrue(store.identity_dir(first).exists())
            desktop.side_effect = service
            store.delete(first)
            self.assertEqual([b], list(vault.values()))
            self.assertEqual(b, get(second))
            store.delete(second)
            self.assertFalse(vault)

    @patch("appsbx.keyring._desktop", return_value=b"")
    def test_unverified_store_fails_closed(self, desktop):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "verify"):
                unlock("example", Path(tmp) / "home")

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
            self.assertTrue((bundle.root / "usr/bin/grep").is_file())
            self.assertTrue(list(bundle.root.rglob("librt.so.1")))
            plan = prepare_plan(profile, identity, app, command, "stub", bundle)
            self.assertTrue((identity.home_dir / "Desktop").is_dir())
            marker = identity.home_dir / "launched"
            password = os.urandom(32).hex().encode()
            for supplied, expected in [(password, True), (b"wrong", False), (password, True)]:
                with patch("appsbx.keyring.unlock", return_value=(supplied, None)):
                    self.assertEqual(execute(plan) == 0, expected)
                self.assertEqual(marker.exists(), expected)
                marker.unlink(missing_ok=True)
                self.assertNotIn(password.decode(), repr(plan))
            with patch("appsbx.keyring._desktop", return_value=b""), \
                    patch("appsbx.keyring.prompt", side_effect=[b"wrong", password]), \
                    patch("appsbx.keyring.remember") as remember:
                self.assertNotEqual(execute(plan), 0)
                remember.assert_not_called()
                self.assertEqual(execute(plan), 0)
                remember.assert_called_once()
                self.assertEqual(remember.call_args.args[1], password)
