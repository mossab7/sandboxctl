"""Explicit, read-only snapshots for controlled offline applications."""
from contextlib import contextmanager
from dataclasses import replace
import json
from pathlib import Path
import tempfile

from .system_fixture import SystemFixture

GUEST_PATH = "/run/appsbx/test-system.jsonl"


@contextmanager
def guest_snapshot(plan, config, at_ms):
    """Use the returned plan only within this context. No persistent instance state."""
    if plan.network_mode != "stub" or "--" not in plan.argv:
        raise ValueError("test snapshot requires a prepared offline launch")
    separator = plan.argv.index("--")
    if "--unshare-net" not in plan.argv[:separator] or GUEST_PATH in plan.argv[:separator]:
        raise ValueError("expected an isolated plan without a snapshot")
    fixture = SystemFixture(config)
    with tempfile.TemporaryDirectory(prefix="appsbx-test-") as folder:
        path = Path(folder) / "snapshot"
        with path.open("x", encoding="utf-8") as out:
            for row in fixture.snapshot(at_ms):
                print(json.dumps(row, separators=(",", ":")), file=out)
        path.chmod(0o400)
        argv = plan.argv.copy()
        argv[separator:separator] = ["--ro-bind", str(path), GUEST_PATH]
        yield replace(plan, argv=argv)
