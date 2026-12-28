"""Rotate one unmodified desktop binary through five modes on an authorized X11 display."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from appsbx.elf import prepare_runtime_bundle
from appsbx.gpu import detect_hardware_gpu
from appsbx.host_display import detect_host_display
from appsbx.identity import ensure_identity
from appsbx.profile import load_profile
from appsbx.runtime import prepare_plan, execute
from appsbx.services import BOOT, POLICY, sample

MODES = ["native", "disabled", "placeholders", "broker", "both"]


CGROUP = Path("/sys/fs/cgroup") / Path("/proc/self/cgroup").read_text().strip().split("::/")[1]


def cpu_ms():
    # wait4 does not reliably charge the whole PID namespace to the launcher.
    counters = dict(line.split() for line in (CGROUP / "cpu.stat").read_text().splitlines())
    return int(counters["usage_usec"]) / 1000


def measure_memory(home):
    limit = time.monotonic() + 20
    while not (home / "ready").exists():
        if time.monotonic() > limit:
            raise TimeoutError("benchmark did not reach first frame")
        time.sleep(.003)
    pending = [os.getpid()]
    seen = set()
    pss = rss = missing = 0
    try:
        while pending:
            pid = pending.pop()
            if pid in seen:
                continue
            seen.add(pid)
            root = Path(f"/proc/{pid}")
            for task in (root / "task").iterdir():
                pending.extend(map(int, (task / "children").read_text().split()))
            if pid == os.getpid():
                continue
            try:
                values = (root / "smaps_rollup").read_text().splitlines()
            except PermissionError:
                missing += 1
                continue
            for line in values:
                if line.startswith("Pss:"):
                    pss += int(line.split()[1])
                if line.startswith("Rss:"):
                    rss += int(line.split()[1])
        return dict(pss_kib=pss, rss_kib=rss, unreadable=missing)
    finally:
        (home / "sampled").touch()


def main(rounds, tail_check):
    modes = ["disabled", "both"] if tail_check else MODES
    if (CGROUP / "cgroup.procs").read_text().split() != [str(os.getpid())]:
        raise RuntimeError("Run in a dedicated scope using systemd-run --user --scope -q")
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(1) as pool:
        root = Path(tmp)
        app = root / "app"
        app.mkdir()
        binary = app / "desktop"
        subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-O2",
                        *(["-DTAIL_CHECK"] if tail_check else []), str(PROJECT / "native/desktop_bench.c"),
                        "-lGL", "-lX11", "-o", str(binary)], check=True)
        profile = load_profile(PROJECT / "profiles/example.toml")
        identity = ensure_identity(profile, root / "state")
        gpu = detect_hardware_gpu()
        command = ["/opt/app/desktop"]
        bundle = prepare_runtime_bundle(app, command, identity.state_dir, "host",
                                        identity.hardware.disk_size_mb, gpu_info=gpu)
        plan = prepare_plan(profile, identity, app, command, "stub", bundle, "host",
                            host_display=detect_host_display(), gpu_mode="hardware", gpu_info=gpu)
        native = root / "native"
        native.mkdir()
        pid = os.getpid()
        key = f"proc:{BOOT}:{pid}:{sample(pid)['start']}"
        rows = []
        for trial in range(rounds+1):
            offset = trial % len(modes)
            for mode in modes[offset:] + modes[:offset]:
                policy = {}
                if mode in ("placeholders", "both"):
                    for i in range(10):
                        policy[f"system:test{i}"] = dict(mode="placeholder", name=f"test{i}", task=f"test{i}", fields=[])
                if mode in ("broker", "both"):
                    policy[key] = dict(mode="broker", name="Driver", task="driver", fields=["state", "cpu_ms"])
                path = identity.state_dir / POLICY
                if policy:
                    path.write_text(json.dumps(policy))
                else:
                    path.unlink(missing_ok=True)
                home = native if mode == "native" else identity.home_dir
                for name in ("ready", "result", "sampled"):
                    (home / name).unlink(missing_ok=True)
                memory = pool.submit(measure_memory, home)
                cpu = cpu_ms()
                start = time.monotonic()
                if mode == "native":
                    subprocess.run([binary], cwd=home, check=True, env=dict(os.environ, HOME=str(home)))
                else:
                    status = execute(plan)
                    if status:
                        raise RuntimeError(f"{mode} exited {status}")
                cost = cpu_ms()-cpu
                ready, fps, p50, p95, udp, app_cpu, x, draw = map(float, (home / "result").read_text().split())
                row = dict(mode=mode, trial=trial, startup_ms=round((ready-start)*1000, 2),
                           cpu_ms=round(cost, 2), app_cpu_ms=app_cpu, fps=fps, p50_us=p50, p95_us=p95,
                           udp_us=udp, x_p95_us=x, draw_p95_us=draw, **memory.result())
                print(json.dumps(row), flush=True)
                if trial:
                    rows.append(row)
        for mode in modes:
            print(mode, {k: round(statistics.median(r[k] for r in rows if r["mode"] == mode), 2)
                         for k in row if k not in ("mode", "trial")}, file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--tail-check", action="store_true")
    args = parser.parse_args()
    main(args.rounds, args.tail_check)
