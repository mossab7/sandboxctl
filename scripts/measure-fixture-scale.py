"""Measure optional JSONL fixture cost with a streaming offline guest and fresh scopes."""
from contextlib import nullcontext
import json
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from appsbx.elf import prepare_runtime_bundle
from appsbx.guest_fixture import guest_snapshot, GUEST_PATH
from appsbx.hardware import CATALOG
from appsbx.identity import ensure_identity
from appsbx.process_fixture import MAX_ROWS
from appsbx.profile import load_profile
from appsbx.runtime import prepare_plan, staged_cpu_mount


def plan_for(root, count):
    app = root / "app"
    profile = load_profile(ROOT / "profiles/example.toml")
    item = next(x for x in CATALOG if x.logical_cpus == 8)
    with patch("appsbx.hardware.CATALOG", (item,)):
        identity = ensure_identity(profile, root / "one")
    if identity.cpu_count != 8:
        raise RuntimeError("benchmark profile changed")
    cmd = ["/opt/app/count", "-l", GUEST_PATH if count else "/dev/null"]
    bundle = prepare_runtime_bundle(app, cmd, identity.state_dir)
    return prepare_plan(profile, identity, app, cmd, "stub", bundle)


def measure(root, count):
    scope = Path("/sys/fs/cgroup") / Path("/proc/self/cgroup").read_text().strip().split("::")[1].lstrip("/")
    if not scope.name.startswith("run-") or not scope.name.endswith(".scope"):
        raise RuntimeError("expected a fresh systemd-run scope")
    plan = plan_for(root, count)
    config = json.loads((ROOT / "fixtures/timed-system.json").read_text())
    config["hardware"]["memory_mib"] = MAX_ROWS + 32
    config["groups"][-1] = dict(name="worker", parent="queue", start_ms=500, end_ms=2500, count=max(1, count - 2))
    with staged_cpu_mount(plan) as staged:
        start = time.monotonic_ns()
        with (guest_snapshot(staged, config, 2000) if count else nullcontext(staged)) as current:
            setup = (time.monotonic_ns() - start) / 1e6
            size = Path(current.argv[current.argv.index(GUEST_PATH)-1]).stat().st_size if count else 0
            output = subprocess.check_output(current.argv, timeout=20, env={"PATH": "/usr/bin:/bin", "LANG": "C"})
            if int(output.split()[0]) != (count + 3 if count else 0):
                raise RuntimeError("incomplete guest read")
        elapsed = (time.monotonic_ns() - start) / 1e6
    print(json.dumps(dict(rows=count, setup_ms=setup, elapsed_ms=elapsed, bytes=size,
                          peak_mib=int((scope / "memory.peak").read_text()) / 1048576)))


def campaign(root):
    (root / "app").mkdir()
    shutil.copy2("/usr/bin/wc", root / "app/count")
    for count in (0, 4):
        plan_for(root, count)
    rng = random.Random(42)
    for trial in range(5):
        for count in rng.sample([0, 4, 1000, 10000, MAX_ROWS], 5):
            output = subprocess.check_output(["systemd-run", "--user", "--scope", "--quiet",
                                              "-p", "MemoryAccounting=yes", sys.executable,
                                              __file__, str(root), str(count)], timeout=60)
            print(json.dumps(dict(trial=trial, **json.loads(output))), flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 3:
        measure(Path(sys.argv[1]), int(sys.argv[2]))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            campaign(Path(tmp))
