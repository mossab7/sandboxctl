"""Forwarding is limited to sandbox links and shared safely between them."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from appsbx import network_helper as helper

ROOT = Path(__file__).resolve().parents[1]


def lab():
    # Runs only under unshare, in a private network with a private /run.
    def ip(*args):
        subprocess.run(["ip", *args], check=True)

    def flag(name):
        return (Path("/proc/sys/net/ipv4") / name).read_text().strip()

    def write(name, value):
        (Path("/proc/sys/net/ipv4") / name).write_text(value)

    def tables():
        return subprocess.check_output(["nft", "list", "tables"], text=True)

    subprocess.run(["mount", "-t", "tmpfs", "tmpfs", "/run"], check=True)
    ip("link", "add", "wan0", "type", "dummy")
    write("ip_forward", "1")
    write("ip_forward", "0")
    for name in ("appsbx-h1", "appsbx-h2"):
        ip("link", "add", name, "type", "dummy")
        helper._enable_forwarding(name, "wan0")
    assert flag("ip_forward") == "0" and flag("conf/wan0/forwarding") == "1"
    assert "appsbx_guard_" in tables()
    # The first sandbox closes: the second still needs its connection.
    ip("link", "del", "appsbx-h1")
    helper._release_forwarding()
    assert flag("conf/wan0/forwarding") == "1" and "appsbx_guard_" in tables()
    ip("link", "del", "appsbx-h2")
    helper._release_forwarding()
    assert flag("conf/wan0/forwarding") == "0" and "appsbx_guard_" not in tables()
    # Docker or an administrator enables forwarding while a sandbox runs.
    ip("link", "add", "appsbx-h1", "type", "dummy")
    helper._enable_forwarding("appsbx-h1", "wan0")
    write("ip_forward", "1")
    ip("link", "del", "appsbx-h1")
    helper._release_forwarding()
    assert flag("conf/wan0/forwarding") == "1" and "appsbx_guard_" not in tables()
    # Forwarding that was on before a sandbox started is left alone.
    ip("link", "add", "appsbx-h1", "type", "dummy")
    helper._enable_forwarding("appsbx-h1", "wan0")
    assert "appsbx_guard_" not in tables()
    ip("link", "del", "appsbx-h1")
    helper._release_forwarding()
    assert flag("conf/wan0/forwarding") == "1"
    # The interface disappears while a sandbox uses it.
    write("ip_forward", "0")
    ip("link", "add", "appsbx-h1", "type", "dummy")
    helper._enable_forwarding("appsbx-h1", "wan0")
    ip("link", "del", "wan0")
    ip("link", "del", "appsbx-h1")
    helper._release_forwarding()
    assert "appsbx_guard_" not in tables() and not list(Path("/run/appsbx").glob("forwarding-*"))
    print(json.dumps("complete"))


class ForwardingTests(unittest.TestCase):
    def test_forwarding_is_shared_and_restored(self):
        environment = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "PYTHONPATH": str(ROOT), "LC_ALL": "C"}
        if os.getuid() == 0 or not all(shutil.which(tool, path=environment["PATH"])
                                       for tool in ("ip", "nft", "unshare")):
            self.skipTest("requires non-root Linux namespace tools")
        result = subprocess.run(["unshare", "-Urnm", sys.executable, __file__], env=environment,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual((result.returncode, result.stdout), (0, '"complete"\n'), result.stderr)


if __name__ == "__main__":
    lab()
