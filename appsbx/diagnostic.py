"""Local profile checks and a disposable two-home write isolation test."""
import argparse
import json
from pathlib import Path
import secrets
import stat
import shutil
import tempfile
import subprocess

from .display import create_private_display, remove_private_display

from .elf import prepare_runtime_bundle
from .gpu import detect_hardware_gpu
from .host_display import detect_host_display
from .hardware import CATALOG, HardwareProfile
from .identity import ensure_identity, _new_identity, _materialize_generated_identity
from .profile import load_profile
from .resources import Limits, add_limits, requested_limits
from .runtime import execute, prepare_plan


def helper_issues(files, *, owner=0):
    """Check the default install without invoking the helper or modifying networking."""
    issues = []
    for source, target, mode in files:
        try:
            info = target.lstat()
        except FileNotFoundError:
            issues.append(f"{target} missing")
            continue
        if not stat.S_ISREG(info.st_mode):
            issues.append(f"{target} expected regular file")
        elif info.st_uid != owner:
            issues.append(f"{target} unexpected owner")
        elif stat.S_IMODE(info.st_mode) != int(mode, 8):
            issues.append(f"{target} unexpected permissions (expected {mode})")
        elif info.st_size != source.stat().st_size or target.read_bytes() != source.read_bytes():
            issues.append(f"{target} differs from {source.name}")
    return issues


def check_profile(path: Path) -> HardwareProfile:
    raw = json.loads(path.read_bytes())
    if not isinstance(raw, dict):
        raise ValueError("expected a hardware object or identity record")
    return HardwareProfile.from_dict(raw.get("hardware", raw))


def check_isolation(root: Path) -> None:
    profile = load_profile(Path(__file__).resolve().parents[1] / "profiles/example.toml")
    app = root / "app"
    app.mkdir()
    shutil.copy2("/bin/sh", app / "check")
    token = secrets.token_hex(16)
    first = ensure_identity(profile, root / "first")
    second = ensure_identity(profile, root / "second")
    marker = first.home_dir / "private-marker"
    marker.write_text(token)
    for identity, expected in ((second, "second"), (first, "first")):
        bundle = prepare_runtime_bundle(app, ["/opt/app/check"], identity.state_dir.parent)
        command = """
            set -eu
            cd "$HOME"
            if [ "$1" = first ]; then
                [ -f private-marker ] && [ ! -e receipt ] || exit 21
            else
                [ ! -e private-marker ] || exit 22
            fi
            printf '%s' "$1" > receipt
        """
        plan = prepare_plan(profile, identity, app,
                            ["/opt/app/check", "-c", command, "check", expected], "stub", bundle)
        if execute(plan) != 0:
            raise RuntimeError("guest isolation check failed")
    if marker.read_text() != token or any(
        (identity.home_dir / "receipt").read_text() != label
        for identity, label in ((first, "first"), (second, "second"))
    ):
        raise RuntimeError("private home contents changed unexpectedly")


def check_processes(root: Path) -> None:
    """A target shell must see itself, a live child and ps, but no host marker."""
    profile = load_profile(Path(__file__).resolve().parents[1] / "profiles/example.toml")
    app = root / "app"
    app.mkdir()
    shutil.copy2("/bin/sh", app / "check")
    identity = ensure_identity(profile, root / "state")
    command = ["/opt/app/check", "-c", """
        set -eu
        sleep 30 &
        child=$!
        trap 'kill "$child" 2>/dev/null || :; wait "$child" 2>/dev/null || :' EXIT
        printf '%s %s' "$$" "$child" > "$HOME/ids"
        ps aux > "$HOME/aux"
        ps -ef > "$HOME/full"
        ps -eww -o pid=,ppid=,comm=,args= > "$HOME/listing"
        ps > "$HOME/default-ps"
        ps -eL -o pid=,lwp=,comm= > "$HOME/threads"
        kill -0 "$child"
        for dir in /proc/[0-9]*; do
            printf '%s\\n' "${dir##*/}"
        done > "$HOME/proc-pids"
        for item in self "$child"; do
            while read -r key value rest; do
                case "$key" in
                    Pid:|PPid:) printf '%s %s\\n' "$key" "$value" ;;
                esac
            done < "/proc/$item/status" > "$HOME/status-$item"
        done
        for tool in top pgrep pidof; do
            command -v "$tool" || :
        done > "$HOME/optional-tools"
    """]
    bundle = prepare_runtime_bundle(app, command, identity.state_dir)
    plan = prepare_plan(profile, identity, app, command, "stub", bundle)
    marker = "host-" + secrets.token_hex(16)
    with subprocess.Popen([marker, "60"], executable="/usr/bin/sleep") as host:
        try:
            if execute(plan) or host.poll() is not None:
                raise RuntimeError("process listing or host control failed")
            listing = (identity.home_dir / "listing").read_text()
            parent, child = (identity.home_dir / "ids").read_text().split()
            for filename in ("aux", "full"):
                output = (identity.home_dir / filename).read_text()
                visible = {line.split()[1] for line in output.splitlines()[1:] if line.strip()}
                if marker in output or not {"1", parent, child} <= visible:
                    raise RuntimeError(f"unexpected ps {filename} output")
            proc_ids = set((identity.home_dir / "proc-pids").read_text().split())
            if not {"1", parent, child} <= proc_ids:
                raise RuntimeError("unexpected process membership in disposable guest")
            for item, expected in (("self", parent), (child, child)):
                status = dict(line.split() for line in
                              (identity.home_dir / f"status-{item}").read_text().splitlines())
                if status.get("Pid:") != expected or (item == child and status.get("PPid:") != parent):
                    raise RuntimeError("unexpected procfs parentage")
            threads = (identity.home_dir / "threads").read_text()
            if not proc_ids <= {line.split()[0] for line in threads.splitlines()}:
                raise RuntimeError("missing expected guest thread")
            rows = {pid: (ppid, name) for pid, ppid, name, *_ in
                    (line.split(None, 3) for line in listing.splitlines())}
            if (marker in listing or not proc_ids <= rows.keys() or parent not in rows or "1" not in rows
                    or rows.get(child) != (parent, "sleep") or (parent, "ps") not in rows.values()):
                raise RuntimeError("unexpected process visibility or parentage")
        finally:
            host.terminate()
    print("PASS guest ps, threads, procfs and child membership. Host control excluded.")


def workload_size(hw: HardwareProfile) -> tuple[int, int, int]:
    workers = min(hw.logical_cpus, 16)
    memory = max(workers, min(hw.ram_mb // 1024, 64))
    return workers, memory, min(hw.disk_size_mb // 1024, 1024)


def check_workload(root: Path, hardware: HardwareProfile | None, limits: Limits = Limits(),
                   soak_seconds: int = 0) -> None:
    project = Path(__file__).resolve().parents[1]
    profile = load_profile(project / "profiles/example.toml")
    app = root / "app"
    app.mkdir()
    subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-pthread",
                    str(project / "native/workload.c"), "-lX11", "-o", str(app / "workload")],
                   check=True, timeout=60)
    (root / "state").mkdir(mode=0o700)
    identity = _new_identity(profile, root / "state", hardware)
    _materialize_generated_identity(identity, profile)
    hw = identity.hardware
    workers, memory, io = workload_size(hw)
    print(f"RUN {hw.catalog_id} workers={workers} memory={memory}MiB file={io}KiB", flush=True)
    command = ["/opt/app/workload", str(workers), str(memory), str(io)]
    if soak_seconds:
        command.append(str(soak_seconds))
    bundle = prepare_runtime_bundle(app, command, identity.state_dir, "xvfb", hw.disk_size_mb)
    display = create_private_display(identity.state_dir)
    try:
        plan = prepare_plan(profile, identity, app, command, "stub", bundle, "xvfb",
                            display_socket_dir=display.x11_dir, display_number=display.display_number)
        plan.limits = limits
        status = execute(plan)
        if status:
            raise RuntimeError(f"guest workload exited with status {status}")
        if (identity.home_dir / "work.bin").read_bytes() != b"Z" * (io * 1024):
            raise RuntimeError("host verification of guest file failed")
        print("PASS host verification of private file")
    finally:
        remove_private_display(display, identity.state_dir)


def check_graphics(root: Path, hardware: HardwareProfile | None, backend: str) -> None:
    project = Path(__file__).resolve().parents[1]
    profile = load_profile(project / "profiles/example.toml")
    software = backend == "xvfb-glx"
    gpu = None if software else detect_hardware_gpu()
    display = detect_host_display() if backend == "glx" else None
    mode = "xvfb" if software else "host" if display else "egl"
    app = root / "app"
    app.mkdir()
    subprocess.run(["cc", "-O2", "-Wall", "-Wextra", str(project / "native/graphics_check.c"),
                    "-lGL", "-lEGL", "-lX11", "-lgbm", "-o", str(app / "graphics")],
                   check=True, timeout=60)
    state = root / "state"
    state.mkdir(mode=0o700)
    identity = _new_identity(profile, state, hardware)
    _materialize_generated_identity(identity, profile)
    command = ["/opt/app/graphics", backend, str(gpu.render_node) if gpu else "none"]
    bundle = prepare_runtime_bundle(app, command, state, mode, identity.hardware.disk_size_mb,
                                    gpu_info=gpu, software_glx=software)
    private = create_private_display(state) if software else None
    try:
        plan = prepare_plan(profile, identity, app, command, "stub", bundle, mode,
                            host_display=display, gpu_mode="software" if software else "hardware",
                            gpu_info=gpu, display_socket_dir=private.x11_dir if private else None,
                            display_number=private.display_number if private else 99)
        status = execute(plan)
        if status:
            raise RuntimeError(f"{backend} graphics verification failed ({status})")
    finally:
        if private:
            remove_private_display(private, state)


def check_online(root: Path, egress: str, glx=False):
    """Explicit live test through the real helper and a disposable private home."""
    from dataclasses import replace
    import os
    import ssl
    from .install import PROJECT_ROOT, helper_files
    from .network import build_plan, write_dns_resolv_conf

    if os.environ.get("APPSBX_NETWORK_HELPER"):
        raise ValueError("online diagnostic requires the default installed helper")
    issues = helper_issues(helper_files(PROJECT_ROOT))
    if issues:
        raise ValueError("; ".join(issues))
    profile = replace(load_profile(PROJECT_ROOT / "profiles/example.toml"), profile_id=253)
    network = build_plan(profile.profile_id, "real", egress)
    identity = ensure_identity(profile, root / "state")
    resolver = write_dns_resolv_conf(identity.state_dir, network.definition)
    app = root / "app"
    app.mkdir()
    certs = ssl.get_default_verify_paths().openssl_cafile
    if not certs or not Path(certs).is_file():
        raise ValueError("system CA certificate bundle unavailable")
    shutil.copyfile(certs, app / "ca.pem")
    gpu = detect_hardware_gpu() if glx else None
    display = detect_host_display() if glx else None
    mode = "host" if glx else "none"
    extra = (["-DAPPSBX_ONLINE_GLX", str(PROJECT_ROOT / "native/graphics_check.c"),
              "-lGL", "-lEGL", "-lX11", "-lgbm"] if glx else [])
    subprocess.run(["cc", "-O2", "-Wall", "-Wextra", str(PROJECT_ROOT / "native/online_check.c"),
                    *extra, "-lssl", "-lcrypto", "-o", str(app / "online")], check=True, timeout=60)
    command = ["/opt/app/online"]
    if glx:
        command.extend(["glx", str(gpu.render_node)])
    bundle = prepare_runtime_bundle(app, command, identity.state_dir, mode, gpu_info=gpu)
    plan = prepare_plan(profile, identity, app, command, "real", bundle, mode,
                        gpu_info=gpu, gpu_mode="hardware" if glx else "auto", host_display=display,
                        network_plan=network, resolv_conf=resolver)
    print(f"Checking www.ankama.com over {network.definition.interface}", flush=True)
    status = execute(plan)
    if status:
        raise RuntimeError(f"online check failed ({status})")
    names = network.names
    if (Path("/run/netns", names.netns).exists() or
            Path("/sys/class/net", names.host_veth).exists()):
        raise RuntimeError("network cleanup incomplete")
    print("PASS namespace and veth removed")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--online", metavar="EGRESS",
                        help="use real selected egress for an IPv4 DNS and TLS check to www.ankama.com")
    parser.add_argument("--network-install", action="store_true",
                        help="compare the default installed helper files with this checkout without launching them")
    parser.add_argument("--profile", type=Path, help="hardware JSON or identity.json")
    parser.add_argument("--processes", action="store_true", help="verify PID namespace using ps")
    parser.add_argument("--isolation", action="store_true", help="launch two disposable stub guests")
    parser.add_argument("--workload", action="store_true", help="run a bounded guest workload with Xvfb")
    parser.add_argument("--soak-seconds", type=int, default=0,
                        help="with --workload, reconnect and check private X11 pixels each second (1 to 600)")
    parser.add_argument("--graphics", choices=("glx", "egl", "gles", "xvfb-glx"),
                        help="test hardware or private software GLX, host display only for glx")
    add_limits(parser)
    args = parser.parse_args(argv)
    print(f"PASS catalog loaded ({len(CATALOG)} configurations)", flush=True)
    try:
        if args.soak_seconds and (not args.workload or not 1 <= args.soak_seconds <= 600):
            raise ValueError("--soak-seconds requires --workload and a duration from 1 to 600")
        if args.network_install:
            from .install import PROJECT_ROOT, helper_files
            issues = helper_issues(helper_files(PROJECT_ROOT))
            if issues:
                raise ValueError("; ".join(issues))
            print("PASS default network helper files match this checkout")
        limits = requested_limits(args)
        if limits.enabled() and (not args.workload or args.graphics or args.isolation or args.processes or args.network_install or args.online):
            raise ValueError("limits require --workload alone")
        hardware = check_profile(args.profile) if args.profile else None
        if hardware:
            print("PASS hardware profile")
        if args.online is not None:
            if args.graphics not in (None, "glx") or args.profile:
                raise ValueError("--online supports the default profile and optional --graphics glx")
            with tempfile.TemporaryDirectory() as directory:
                check_online(Path(directory), args.online, args.graphics == "glx")
        if args.workload:
            with tempfile.TemporaryDirectory() as directory:
                check_workload(Path(directory), hardware, limits, args.soak_seconds)
        if args.graphics and args.online is None:
            with tempfile.TemporaryDirectory() as directory:
                check_graphics(Path(directory), hardware, args.graphics)
        if args.processes:
            with tempfile.TemporaryDirectory() as directory:
                check_processes(Path(directory))
        if args.isolation:
            with tempfile.TemporaryDirectory() as directory:
                check_isolation(Path(directory))
            print("PASS private home isolation")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"FAIL {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
