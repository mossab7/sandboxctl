from __future__ import annotations
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import unittest

from appsbx.syscall_guard import GUARD_NAME, GUARD_SOURCE, build_guard


ROOT = Path(__file__).parents[1]
PROBE = ROOT / "tests" / "fixtures" / "syscall_guard_probe.c"


@unittest.skipUnless(shutil.which("cc"), "C compiler is required for syscall-guard integration test")
class SyscallGuardTests(unittest.TestCase):
    def test_libc_and_direct_syscalls_receive_identical_synthetic_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            library = build_guard(root)
            self.assertEqual(library.name, GUARD_NAME)
            executable = root / "probe"
            subprocess.run(["cc", "-O2", "-Wall", "-Wextra", str(PROBE), "-o", str(executable)], check=True)
            environment = os.environ | {
                "LD_PRELOAD": str(library),
                "APPSBX_UNAME_NODENAME": "appsbx-test-node",
                "APPSBX_UNAME_RELEASE": "appsbx-test-release",
                "APPSBX_UNAME_VERSION": "#1 SMP appsbx-test",
                "APPSBX_UNAME_MACHINE": "x86_64",
                "APPSBX_SYSINFO_TOTALRAM": str(8192 * 1024 * 1024),
                "APPSBX_CPU_COUNT": "6",
            }
            output = subprocess.check_output([str(executable)], text=True, env=environment).strip().split("|")
            self.assertEqual(output[:4], ["appsbx-test-node", "appsbx-test-node", "appsbx-test-release", "appsbx-test-release"])
            self.assertEqual(output[4:6], [str(8192 * 1024 * 1024)] * 2)
            self.assertEqual(output[6:], ["6", "6"])

            child_output = subprocess.check_output([str(executable), "--child"], text=True, env=environment).strip().split("|")
            self.assertEqual(child_output[:4], ["appsbx-test-node", "appsbx-test-node", "appsbx-test-release", "appsbx-test-release"])
            self.assertEqual(child_output[4:6], [str(8192 * 1024 * 1024)] * 2)
            self.assertEqual(child_output[6:], ["6", "6"])

    def _environment(self, library):
        return os.environ | {
            "LD_PRELOAD": str(library), "APPSBX_UNAME_NODENAME": "node", "APPSBX_UNAME_RELEASE": "release",
            "APPSBX_SYSINFO_TOTALRAM": str(1 << 30), "APPSBX_CPU_COUNT": "2",
        }

    def test_source_has_no_warnings_with_and_without_fortify(self):
        for option in ("-D_FORTIFY_SOURCE=2", "-U_FORTIFY_SOURCE"):
            subprocess.run(["cc", "-shared", "-fPIC", "-O2", "-Wall", "-Wextra", "-Werror", "-std=c11",
                            "-U_FORTIFY_SOURCE", option, str(GUARD_SOURCE), "-o", "/dev/null"], check=True)

    def test_payload_exit_status_and_signals_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            environment = self._environment(build_guard(Path(directory)))
            run = lambda script: subprocess.run(["/bin/sh", "-c", script], env=environment, timeout=10).returncode
            self.assertEqual(run("exit 7"), 7)
            self.assertEqual(run("kill -KILL $$"), -signal.SIGKILL)
            process = subprocess.Popen(["/bin/sh", "-c", "trap 'exit 3' TERM; echo ready; while :; do sleep 0.1; done"],
                                       env=environment, stdout=subprocess.PIPE, text=True)
            with process.stdout:
                self.assertEqual(process.stdout.readline(), "ready\n")
                process.terminate()
                self.assertEqual(process.wait(timeout=10), 3)

    def test_orphaned_descendants_are_still_served(self):
        with tempfile.TemporaryDirectory() as directory:
            environment = self._environment(build_guard(Path(directory)))
            output = subprocess.check_output(
                ["/bin/sh", "-c", "(sh -c 'sleep 0.3; uname -r' &); sleep 1"], env=environment, text=True, timeout=10)
            self.assertEqual(output, "release\n")
