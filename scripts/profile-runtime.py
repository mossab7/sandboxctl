"""Profile AppSBX preparation with isolated temporary state and trusted test inputs."""
import argparse
import cProfile
import json
from pathlib import Path
import pstats
import shutil
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from appsbx.elf import prepare_runtime_bundle
from appsbx.gpu import detect_hardware_gpu


def profile(mode, app, root, shared):
    gpu = detect_hardware_gpu() if mode != "none" else None
    report = {"mode": mode, "runs": []}
    for label in ("first", "second", "repeat"):
        state = root / ("one" if label == "first" else "two")
        profiler = cProfile.Profile()
        options = {"artifact_store": root / "store"} if shared else {}
        start = time.monotonic()
        profiler.enable()
        bundle = prepare_runtime_bundle(app, ["/opt/app/test"], state, mode, gpu_info=gpu, **options)
        profiler.disable()
        elapsed = time.monotonic() - start
        files = {}
        for path in root.rglob("*"):
            st = path.lstat()
            files[(st.st_dev, st.st_ino)] = st.st_blocks * 512
        stats = pstats.Stats(profiler)
        calls = {name: round(values[3], 5) for (_, _, name), values in stats.stats.items()
                 if name in {"_resolve_dependency", "build_guard", "_stage_host_path", "copyfile",
                             "_stage_resource_tree", "read_elf_info", "resolve", "read_bytes"}}
        report["runs"].append(dict(label=label, seconds=elapsed, bytes=sum(files.values()),
                                   cumulative_seconds=calls, staged=bundle.staged_libraries))
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["none", "host", "egl"], default="none")
    parser.add_argument("--shared", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        app = folder / "app"
        app.mkdir()
        shutil.copy2("/bin/true", app / "test")
        profile(args.mode, app, folder, args.shared)
