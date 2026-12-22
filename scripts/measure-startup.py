"""Repeated interleaved launch measurements using real, disposable catalog profiles."""
import argparse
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
from appsbx.hardware import CATALOG, generate_hardware
from appsbx.identity import _materialize_generated_identity, _new_identity
from appsbx.profile import load_profile
from appsbx.runtime import prepare_plan


def main(root, repeats):
    profile = load_profile(ROOT / "profiles/example.toml")
    app = root / "app"
    app.mkdir()
    shutil.copy2("/bin/true", app / "work")
    command = ["/opt/app/work"]
    plans = {}
    for n in sorted({item.logical_cpus for item in CATALOG}):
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
    for iteration in range(repeats + 1):
        for n in rng.sample(list(plans), len(plans)):
            argv = plans[n].argv
            start = time.monotonic_ns()
            subprocess.run(argv, check=True, env={"PATH": "/usr/bin:/bin", "LANG": "C"})
            elapsed = (time.monotonic_ns() - start) / 1e6
            print(json.dumps(dict(iteration=iteration, cores=n, binds=argv.count("--ro-bind"),
                                  elapsed_ms=elapsed)), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=12)
    with tempfile.TemporaryDirectory() as folder:
        main(Path(folder), parser.parse_args().repeats)
