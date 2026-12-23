"""Alternate unchanged and fixture-enabled offline launches of one prebuilt bundle."""
from contextlib import nullcontext
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import tracemalloc

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from appsbx.elf import prepare_runtime_bundle
from appsbx.guest_fixture import guest_snapshot
from appsbx.identity import ensure_identity
from appsbx.profile import load_profile
from appsbx.runtime import prepare_plan, staged_cpu_mount


def main(root):
    config = json.loads((ROOT / "fixtures/timed-system.json").read_text())
    app = root / "app"
    app.mkdir()
    shutil.copy2("/bin/true", app / "work")
    profile = load_profile(ROOT / "profiles/example.toml")
    identity = ensure_identity(profile, root / "state")
    cmd = ["/opt/app/work"]
    bundle = prepare_runtime_bundle(app, cmd, identity.state_dir)
    plan = prepare_plan(profile, identity, app, cmd, "stub", bundle)
    env = {"PATH": "/usr/bin:/bin", "LANG": "C"}
    tracemalloc.start()
    with guest_snapshot(plan, config, 2000):
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        start = time.process_time()
        time.sleep(2)
        idle = 100 * (time.process_time() - start) / 2
    print(json.dumps(dict(profile_cpus=identity.cpu_count, traced_peak_bytes=peak,
                          idle_controller_percent=idle)))
    for pair in range(21):
        for enabled in (bool(pair % 2), not bool(pair % 2)):
            start = time.perf_counter_ns()
            with staged_cpu_mount(plan) as staged, (
                guest_snapshot(staged, config, 2000) if enabled else nullcontext(staged)
            ) as current:
                setup = time.perf_counter_ns()
                subprocess.run(current.argv, env=env, check=True)
            print(json.dumps(dict(pair=pair, enabled=enabled, setup_ms=(setup-start)/1e6,
                                  total_ms=(time.perf_counter_ns()-start)/1e6)), flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        main(Path(tmp))
