"""Independent native and offline AppSBX comparison with identical workloads."""
import hashlib
import platform
import errno
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
PROJECT = Path(__file__).resolve().parents[1]
ENV = {"PATH": "/usr/bin:/bin", "LANG": "C"}


def namespace(project, folder, app, name, render, store=None, *, staging):
    from appsbx.elf import prepare_runtime_bundle
    from appsbx.gpu import detect_hardware_gpu
    from appsbx.identity import ensure_identity
    from appsbx.profile import load_profile
    from appsbx.runtime import CPU_ROOT, prepare_plan, staged_cpu_mount

    profile = load_profile(project / "profiles/example.toml")
    from appsbx.hardware import CATALOG
    # Fix the benchmark input. Do not vary the mount count between guests.
    item = next(x for x in CATALOG if x.logical_cpus == 8)
    with patch("appsbx.hardware.CATALOG", (item,)):
        identity = ensure_identity(profile, folder)
    if identity.cpu_count != 8:
        raise RuntimeError("unexpected benchmark profile")
    gpu = detect_hardware_gpu() if render else None
    if gpu and gpu.render_node != render:
        raise ValueError("different physical render node selected")
    mode = "egl" if gpu else "none"
    command = ["/opt/app/work", name, "isolated"] + ([str(render)] if gpu else [])
    bundle = prepare_runtime_bundle(app, command, identity.state_dir, mode,
                                    identity.hardware.disk_size_mb, gpu_info=gpu, **({"artifact_store": store} if store else {}))
    plan = prepare_plan(profile, identity, app, command, "stub", bundle, mode,
                        gpu_mode="hardware" if gpu else "auto", gpu_info=gpu)
    if "--unshare-net" not in plan.argv or "DISPLAY" in plan.argv or "WAYLAND_DISPLAY" in plan.argv:
        raise RuntimeError("unexpected guest permissions")
    argv = staging.enter_context(staged_cpu_mount(plan)).argv
    if plan.cpu_mount_start is None or argv[plan.cpu_mount_start + 2] != CPU_ROOT:
        raise RuntimeError("expected a staged CPU mount")
    return argv, ENV, Path(argv[plan.cpu_mount_start + 1])


def measure(job, barrier, first, meter):
    name, command, environment = job
    wrapped = ["systemd-run", "--user", "--scope", "--quiet", "-p", "CPUAccounting=yes",
               "-p", "MemoryAccounting=yes", "-p", "RuntimeMaxSec=75s", "--", str(meter), *command]
    barrier.wait(timeout=20)
    lines = []
    phases = {}
    steady = None
    scope = None
    start = ready = result = finish = None
    with subprocess.Popen(wrapped, env={**environment, "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"},
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          start_new_session=True, text=True, errors="replace") as proc:
        for line in proc.stdout:
            line = line.strip()
            lines.append(line)
            if line.startswith("METER_START "):
                _, start, before, group = line.split()
                start = float(start)
                scope = Path("/sys/fs/cgroup") / group.lstrip("/")
            if scope and (line.startswith(("PHASE ", "STEADY ", "WORK_RESULT ")) or line == "WORK_READY"):
                label = line.split()[1] if line.startswith("PHASE ") else line.split()[0]
                elapsed = time.monotonic() - start
                try:
                    usage = int((scope/"cpu.stat").read_text().split()[1])
                    memory = int((scope/"memory.current").read_text()) / 1048576
                    phases[label] = [elapsed, (usage-int(before))/1e6, memory]
                except OSError as exc:
                    if exc.errno not in (errno.ENOENT, errno.ENODEV):
                        raise
                    phases[label] = [elapsed, None, None]
            if line.startswith("STEADY "):
                _, units, seconds = line.split()
                steady = int(units) / float(seconds)
            if line == "WORK_READY" and start:
                ready = time.monotonic() - start
            if line.startswith("WORK_RESULT "):
                result = line.split()
            if line.startswith("METER_END "):
                _, finish, cpu, peak = line.split()
                finish = float(finish)
    expected = ["WORK_RESULT", name, str(int(first)), "b71581b6d29303ba"]
    if (proc.returncode or not ready or not result or result[:4] != expected or not finish):
        raise RuntimeError(f"{name} failed: {lines[-12:]}")
    if float(cpu)/1e6 < 0.08:
        raise RuntimeError("implausible CPU charge")
    return dict(instance=name, phases=phases, steady_rate=steady, ready_ms=ready * 1000, elapsed_s=finish-start,
                begin=start, end=finish, host_cpu_s=float(cpu)/1e6, peak_scope_mib=int(peak)/1048576,
                compute_ms=float(result[4])*1000, io_ms=float(result[6])*1000,
                fps=240/float(result[5]) if float(result[5]) else None)


def available():
    return int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines()
                    if line.startswith("MemAvailable:"))) / 1024


def footprint(root):
    blocks = {}
    for file in root.rglob("*"):
        info = file.lstat()
        blocks[info.st_dev, info.st_ino] = info.st_blocks
    return sum(blocks.values()) / 2048


def campaign(args, root, out):
    meter = root / "meter"
    app = root / "app"
    app.mkdir()
    cc = ["cc", "-Wall", "-Wextra", "-Werror", "-O2"]
    subprocess.run([*cc, PROJECT / "native/lifecycle_meter.c", "-o", meter], check=True)
    flags = ["-DGRAPHICS", "-lGL", "-lEGL", "-lgbm"] if args.render else []
    subprocess.run([*cc, PROJECT / "native/lifecycle.c", *flags, "-o", app / "work"], check=True)
    digest = hashlib.sha256((app / "work").read_bytes()).hexdigest()
    print(json.dumps(dict(kernel=platform.release(), graphics=bool(args.render), sha256=digest,
                          seconds=args.seconds, grouped_cpu=args.backend == "namespace",
                          profile_cpus=8 if args.backend=="namespace" else None, backend=args.backend)), file=out, flush=True)
    for width in args.widths:
        # Keep capacity for the desktop and other users. Never claim a skipped sample.
        budget = 128
        if available() < 640 + width * budget:
            raise RuntimeError("insufficient memory headroom")
        with tempfile.TemporaryDirectory(dir=root) as tmp, ExitStack() as staging, ThreadPoolExecutor(width) as pool:
            state = Path(tmp)
            for phase in ("cold", "warm", "sustained"):
                duration = args.seconds if phase == "sustained" else 0
                jobs = []
                trees = []
                start = time.monotonic()
                for index in range(width):
                    name = f"job-{index}"
                    folder = state / name
                    folder.mkdir(mode=0o700, exist_ok=True)
                    if args.backend == "namespace":
                        cmd, env, tree = namespace(PROJECT, folder, app, name, args.render,
                                                   state / "objects", staging=staging)
                        trees.append(tree)
                        sep = cmd.index("--")
                        cmd[sep:sep] = ["--setenv", "RUN_SECONDS", str(duration)]
                    else:
                        cmd = [str(app / "work"), name, "native"] + ([str(args.render)] if args.render else [])
                        env = {**ENV, "HOME": str(folder), "RUN_SECONDS": str(duration)}
                    jobs.append((name, cmd, env))
                setup = time.monotonic() - start
                barrier = threading.Barrier(width)
                futures = [pool.submit(measure, job, barrier, phase == "cold", meter) for job in jobs]
                rows = [f.result() for f in futures]
                if any(bool(r["fps"]) != bool(args.render) or (duration and not r["steady_rate"]) for r in rows):
                    raise RuntimeError("incomplete workload")
                if max(r["begin"] for r in rows) >= min(r["end"] for r in rows):
                    raise RuntimeError("jobs did not overlap")
                if duration:
                    overlap = min(r["begin"] + r["phases"]["STEADY"][0] for r in rows) - max(
                        r["begin"] + r["phases"]["steady"][0] for r in rows)
                    if overlap <= 0:
                        raise RuntimeError("steady workloads did not overlap")
                staged_mib = sum(footprint(tree) + tree.stat().st_blocks / 2048 for tree in trees)
                print(json.dumps(dict(width=width, phase=phase, setup_s=setup,
                                      disk_mib=footprint(state) + staged_mib, cpu_tree_mib=staged_mib,
                                      rows=rows)), file=out, flush=True)
                staging.close()
                print(args.backend, width, phase, "passed", flush=True)
    if hashlib.sha256((app / "work").read_bytes()).hexdigest() != digest:
        raise RuntimeError("workload changed during campaign")
    print(json.dumps({"verified": True}), file=out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", choices=("namespace", "native"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--render", type=Path)
    parser.add_argument("--seconds", type=int, choices=range(1, 31), default=6)
    parser.add_argument("--widths", nargs="+", type=int, choices=[1, 2, 4, 8], default=[1, 2, 4, 8])
    args = parser.parse_args()
    if args.render:
        from appsbx.gpu import detect_hardware_gpu
        if args.render != detect_hardware_gpu().render_node:
            parser.error("expected the selected DRM render node")
    with tempfile.TemporaryDirectory() as tmp, args.output.open("x") as out:
        campaign(args, Path(tmp), out)
