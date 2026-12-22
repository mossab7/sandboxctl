"""Offline, diskless QEMU initialization or optional guest rendering test."""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


def check(accelerator, render_node, boot):
    display, device = "none", "virtio-gpu-pci"
    if render_node is not None:
        if not re.fullmatch(r"/dev/dri/renderD[0-9]+", render_node):
            raise ValueError("expected a DRM render node")
        node = Path(render_node).lstat()
        if not stat.S_ISCHR(node.st_mode) or os.major(node.st_rdev) != 226 or os.minor(node.st_rdev) < 128:
            raise ValueError("not a DRM render device")
        display = f"egl-headless,rendernode={render_node}"
        device = "virtio-gpu-gl-pci"
    command = [
        "qemu-system-x86_64", "-no-user-config", "-nodefaults", "-S",
        "-machine", f"q35,accel={accelerator}", "-m", "128", "-smp", "1",
        "-display", display, "-nic", "none", "-device", f"{device},id=graphics",
        "-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny",
        "-qmp", "stdio",
    ]
    if boot:
        if not render_node:
            raise ValueError("--boot requires --render-node")
        from vm_graphics import build
        with tempfile.TemporaryDirectory() as directory:
            kernel, archive = build(Path(directory), boot)
            command.remove("-S")
            command[command.index("128")] = "768"
            command[-2:] = ["-serial", "stdio", "-no-reboot", "-kernel", str(kernel),
                            "-initrd", str(archive), "-append", "console=ttyS0 quiet panic=1"]
            result = subprocess.run(command, timeout=60, text=True, errors="replace",
                                    stdout=subprocess.PIPE, check=True)
            print(result.stdout[-1200:])
            if "VM_RENDER_PASS" not in result.stdout.splitlines():
                raise RuntimeError("guest rendering was not verified")
            return
    requests = ["qmp_capabilities", "query-kvm", "query-status", "query-pci", "quit"]
    payload = "".join(json.dumps({"execute": op, "id": op}) + "\n" for op in requests)
    result = subprocess.run(command, input=payload, text=True, stdout=subprocess.PIPE,
                            timeout=15, check=True)
    replies = [json.loads(line) for line in result.stdout.splitlines()]
    data = {msg["id"]: msg["return"] for msg in replies if "id" in msg and "return" in msg}
    if data["query-kvm"]["enabled"] != (accelerator == "kvm") or data["query-status"]["running"]:
        raise RuntimeError("unexpected accelerator or run state")
    if not any(dev.get("qdev_id") == "graphics" for bus in data["query-pci"] for dev in bus["devices"]):
        raise RuntimeError("virtual GPU was not attached")
    print(f"PASS {accelerator} paused machine with {device} (no guest boot or 3D workload)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("accelerator", choices=("tcg", "kvm"))
    parser.add_argument("--render-node", help="use an explicit host render node for headless virgl initialization")
    parser.add_argument("--boot", metavar="KERNEL_RELEASE",
                        help="boot the installed Linux kernel with an ephemeral test initramfs")
    args = parser.parse_args()
    try:
        check(args.accelerator, args.render_node, args.boot)
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(f"VM check failed: {exc}")
