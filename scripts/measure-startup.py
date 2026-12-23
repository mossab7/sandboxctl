"""Repeated interleaved launch measurements using real, disposable catalog profiles."""
import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import random
import resource
import select
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from appsbx.elf import prepare_runtime_bundle
from appsbx.hardware import CATALOG, generate_hardware
from appsbx.identity import _materialize_generated_identity, _new_identity
from appsbx.profile import load_profile
from appsbx.runtime import prepare_plan, staged_cpu_mount


def measure(argv, split):
    env = {"PATH": "/usr/bin:/bin", "LANG": "C"}
    # Single-threaded runner with no other child processes during a sample.
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.monotonic_ns()
    if split:
        with subprocess.Popen(argv, env=env, stdout=subprocess.PIPE) as child:
            if not select.select([child.stdout], [], [], 30)[0]:
                child.kill()
                raise TimeoutError("no guest readiness marker")
            marker = child.stdout.read(1)
            ready = time.monotonic_ns()
            try:
                status = child.wait(timeout=30)
            except subprocess.TimeoutExpired:
                child.kill()
                raise
            if status or marker != b"R":
                raise RuntimeError("guest startup probe failed")
    else:
        subprocess.run(argv, check=True, env=env)
    end = time.monotonic_ns()
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    result = dict(elapsed_ms=(end - start) / 1e6,
                  system_ms=(after.ru_stime - before.ru_stime) * 1000,
                  user_ms=(after.ru_utime - before.ru_utime) * 1000)
    if split:
        result.update(ready_ms=(ready - start) / 1e6, tail_ms=(end - ready) / 1e6)
    return result


def mount_cases(argv, source):
    """Keep the launch plan intact and add only disposable benchmark data."""
    source.mkdir(mode=0o700)
    target = "/run/appsbx/bench"
    files = []
    dirs = []
    for i in range(72):
        path = source / str(i)
        path.write_bytes(b"1\n")
        files.extend(["--ro-bind", str(path), f"{target}/{i}"])
    for i in range(48):
        dirs.extend(["--dir", f"{target}/d{i}"])
    pos = argv.index("--")
    extras = {"baseline": [], "dirs": dirs, "files": files,
              "tree": ["--ro-bind", str(source), target]}
    return {name: argv[:pos] + ["--dir", target] + args + argv[pos:]
            for name, args in extras.items()}


def compare_cpu(plans, repeats, rng):
    for iteration in range(repeats + 1):
        for cores in rng.sample(list(plans), len(plans)):
            plan = plans[cores]
            for grouped in rng.sample([False, True], 2):
                start = time.monotonic_ns()
                with (staged_cpu_mount(plan) if grouped else nullcontext(plan)) as current:
                    staged = time.monotonic_ns()
                    sample = measure(current.argv, True)
                total = (time.monotonic_ns() - start) / 1e6
                setup = (staged - start) / 1e6
                print(json.dumps(dict(iteration=iteration, cores=cores, grouped=grouped,
                                      binds=current.argv.count("--ro-bind"), setup_ms=setup,
                                      inclusive_ready_ms=setup + sample["ready_ms"],
                                      total_ms=total, **sample)), flush=True)


def main(root, repeats, split=False, mounts=False, compare=False):
    profile = load_profile(ROOT / "profiles/example.toml")
    app = root / "app"
    app.mkdir()
    if split or mounts or compare:
        subprocess.run(["cc", "-O2", ROOT / "native/startup_probe.c", "-o", app / "work"], check=True)
    else:
        shutil.copy2("/bin/true", app / "work")
    command = ["/opt/app/work"]
    plans = {}
    for n in sorted({item.logical_cpus for item in CATALOG}):
        if mounts and n != 8:
            continue
        item = next(item for item in CATALOG if item.logical_cpus == n)
        with patch("appsbx.hardware.CATALOG", (item,)):
            hardware = generate_hardware()
        state = root / str(n)
        state.mkdir(mode=0o700)
        identity = _new_identity(profile, state, hardware)
        _materialize_generated_identity(identity, profile)
        bundle = prepare_runtime_bundle(app, command, state, artifact_store=root / "store")
        plans[n] = prepare_plan(profile, identity, app, command, "stub", bundle)
    rng = random.Random(42)
    if compare:
        return compare_cpu(plans, repeats, rng)
    if mounts:
        cases = mount_cases(plans[8].argv, root / "data")
        for iteration in range(repeats + 1):
            for name in rng.sample(list(cases), len(cases)):
                argv = cases[name]
                print(json.dumps(dict(iteration=iteration, cores=8, case=name,
                                      binds=argv.count("--ro-bind"), **measure(argv, True))), flush=True)
        return
    for iteration in range(repeats + 1):
        for n in rng.sample(list(plans), len(plans)):
            argv = plans[n].argv
            sample = measure(argv, split)
            print(json.dumps(dict(iteration=iteration, cores=n, binds=argv.count("--ro-bind"),
                                  **sample)), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=12)
    parser.add_argument("--split", action="store_true", help="use a guest readiness marker instead of /bin/true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--compare-cpu", action="store_true",
                       help="compare direct mounts and staged offline CPU files including cleanup")
    group.add_argument("--mounts", action="store_true",
                        help="compare extra directory and read-only mount costs on one 8-CPU plan using the split probe")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        main(Path(folder), args.repeats, args.split, args.mounts, args.compare_cpu)
