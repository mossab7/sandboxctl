import ipaddress
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from appsbx.network import NetworkPlan, EgressDefinition, resource_names
from appsbx.network_helper import _scope_payload, _child_command
from appsbx.resources import Limits, verify_home_volume
from appsbx.runtime import LaunchPlan, _execution_command


class CapacityTests(unittest.TestCase):
    def test_scope_after_network_transition(self):
        net = NetworkPlan(1, "real", ipaddress.ip_network("10.2.0.0/30"), resource_names(1),
                          "test", (), EgressDefinition("test", "eth0", None, ()))
        plan = LaunchPlan(["bwrap", "--", "true"], (), {}, "real", network_plan=net,
                          limits=Limits(75, 256, 64))
        with patch.dict(os.environ, APPSBX_NETWORK_HELPER="/usr/bin/true"), \
                patch("appsbx.runtime._authorization_prefix", return_value=["sudo"]):
            cmd = _execution_command(plan)
        self.assertEqual(cmd[0], "sudo")
        self.assertEqual(cmd[-8:], ["--limits", "75", "256", "64", "--", *plan.argv])
        payload = _scope_payload(plan.argv, [75, 256, 64], 1000, 123)
        with patch("appsbx.network_helper.shutil_which", side_effect=lambda s: "/usr/bin/" + s):
            child = _child_command("test", 1000, 1000, payload)
        self.assertLess(child.index("--no-new-privs"), child.index("--scope"))
        self.assertEqual(child[-3:], plan.argv)

    def test_scope_rejects_changed_network(self):
        script = Path(__file__).resolve().parents[1] / "appsbx/resources.py"
        result = subprocess.run([sys.executable, script, "1", "100", "256", "64", "/usr/bin/true"],
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Network namespace changed", result.stderr)

    def test_no_implicit_capacity(self):
        with TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "separate"):
                verify_home_volume(Path(tmp), 1000000)

    def test_private_mount(self):
        if subprocess.call(["unshare", "-Urm", "true"], stderr=subprocess.DEVNULL):
            self.skipTest("user mounts unavailable")
        with TemporaryDirectory() as tmp:
            subprocess.run(["unshare", "-Urm", sys.executable, "-c", """
import errno, sys, subprocess
from pathlib import Path
from appsbx.resources import verify_home_volume
a,b = [Path(sys.argv[1]) / name for name in ('first','second')]
for folder in (a,b):
    folder.mkdir()
    subprocess.run(['mount','-t','tmpfs','-o','size=2m,mode=700','tmpfs',folder], check=True)
assert verify_home_volume(a,2) == 2097152
try:
    verify_home_volume(a,1)
except ValueError:
    pass
else:
    raise AssertionError('oversized home accepted')
try:
    (a/'fill').write_bytes(b'x' * 3145728)
except OSError as exc:
    assert exc.errno == errno.ENOSPC
else:
    raise AssertionError('home not bounded')
(b/'data').write_text('private')
assert (b/'data').read_text() == 'private'
""", tmp], check=True)

    def test_scope_must_belong_to_caller(self):
        from appsbx.network_helper import _check_scope_owner, NetworkError
        with patch.dict(os.environ, {"PKEXEC_UID": str(os.getuid())}, clear=True):
            _check_scope_owner(os.getuid(), os.getgid())
            with self.assertRaises(NetworkError):
                _check_scope_owner(os.getuid() + 1, os.getgid())
            with self.assertRaises(NetworkError):
                _check_scope_owner(os.getuid(), os.getgid() + 1)

    @unittest.skipUnless(Path("/run/user", str(os.getuid()), "systemd/private").exists(),
                         "local systemd user manager required")
    def test_scope_keeps_private_network(self):
        if subprocess.call(["unshare", "--user", "--map-current-user", "--net", "true"],
                           stderr=subprocess.DEVNULL):
            self.skipTest("network namespace unavailable")
        script = Path(__file__).resolve().parents[1] / "appsbx/resources.py"
        output = subprocess.check_output([
            "unshare", "--user", "--map-current-user", "--net", "sh", "-ec",
            '''exec /usr/bin/python3 -I "$1" --scope "$(stat -Lc%i /proc/self/ns/net)" \
               100 256 64 /usr/bin/readlink /proc/self/ns/net''', "check", script],
            env={"PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}, text=True)
        self.assertIn("Verified cgroup limits", output)
        self.assertIn("net:[", output)
        self.assertNotIn(os.readlink("/proc/self/ns/net"), output)
