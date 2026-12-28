"""Portable installer and read-only host diagnostics for appsbx.

This module deliberately does not change sandbox policy.  It prepares a
per-user copy and Python environment, then offers an explicit, auditable
privileged step for the already-restricted real-network helper.
"""

from __future__ import annotations

import argparse
import ctypes
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import Iterable

from .capabilities import capability_dicts
from .app_store import ApplicationStore
from .browser import BrowserError, select_browser
from .syscall_guard import SyscallGuardError, build_guard


PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_RELATIVE = Path("apps/zaap.AppDir")
SYSTEM_STATE_ROOT = Path("/var/lib/appsbx")
APPARMOR_DIRECTORY = Path("/etc/apparmor.d")
APPARMOR_RESTRICTION = Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")
BWRAP_PROFILE = """# Managed by appsbx installer
abi <abi/4.0>,
include <tunables/global>

profile bwrap /usr/bin/bwrap flags=(unconfined) {
  userns,
}
"""
BWRAP_QUESTION = """
This system blocks Bubblewrap, the tool that creates every AppSBX sandbox.
AppSBX can add an AppArmor profile that allows it.

  What it changes:  adds {path} and loads it
  What it exposes:  every program can then create sandboxes through Bubblewrap,
                    not only AppSBX. This loosens a protection that makes some
                    kernel bugs harder to exploit.
  To undo it:       sudo apparmor_parser -R {path} && sudo rm {path}

Without it, no sandbox can start. Allow Bubblewrap? [y/N] """
HELPER_DESTINATION = Path("/usr/libexec/appsbx-net-helper")
HELPER_NETWORK_DESTINATION = Path("/usr/libexec/network.py")
MIN_PYTHON = (3, 10)
INSTALL_MARKER = ".appsbx-install"
STATE_MARKER = ".appsbx-state"
LAUNCHER_MARKER = "# Managed by appsbx installer\n"


@dataclass(frozen=True)
class Host:
    distribution: str
    version: str
    architecture: str
    package_manager: str | None
    python: str
    supported_payload: bool


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str


PACKAGE_MAP: dict[str, dict[str, tuple[str, ...]]] = {
    "apt": {
        "core": ("procps", "coreutils", "python3", "python3-venv", "python3-pip", "bubblewrap", "iproute2", "nftables", "util-linux", "policykit-1", "libxcb-cursor0", "gnome-keyring", "dbus", "zenity", "libsecret-1-0", "python3-gi", "gir1.2-secret-1", "gcc", "libc6-dev", "squashfs-tools", "xdg-utils"),
        "network": ("iptables", "network-manager"),
        "display": ("xvfb", "x11vnc", "tigervnc-viewer", "x11-xkb-utils"),
        "gpu": ("mesa-utils", "libgl1-mesa-dri", "libegl1", "libdrm2"),
    },
    "dnf": {
        "core": ("procps-ng", "coreutils", "python3", "bubblewrap", "iproute", "nftables", "util-linux", "polkit", "gnome-keyring", "dbus", "zenity", "libsecret", "python3-gobject", "gcc", "glibc-devel", "squashfs-tools", "xdg-utils"),
        "network": ("iptables-nft", "NetworkManager"),
        "display": ("xorg-x11-server-Xvfb", "x11vnc", "tigervnc"),
        "gpu": ("mesa-dri-drivers", "mesa-libGL", "mesa-libEGL", "libdrm"),
    },
    "pacman": {
        "core": ("procps-ng", "coreutils", "python", "bubblewrap", "iproute2", "nftables", "util-linux", "polkit", "gnome-keyring", "dbus", "zenity", "libsecret", "python-gobject", "gcc", "squashfs-tools", "xdg-utils"),
        "network": ("iptables-nft", "networkmanager"),
        "display": ("xorg-server-xvfb", "x11vnc", "tigervnc"),
        "gpu": ("mesa", "libglvnd", "libdrm"),
    },
    "zypper": {
        "core": ("procps", "coreutils", "python311", "bubblewrap", "iproute2", "nftables", "util-linux", "polkit", "gnome-keyring", "dbus", "zenity", "libsecret", "python3-gobject", "typelib-1_0-Secret-1", "gcc", "glibc-devel", "squashfs", "xdg-utils"),
        "network": ("iptables", "NetworkManager"),
        "display": ("xorg-x11-server", "x11vnc", "tigervnc"),
        "gpu": ("Mesa-dri", "Mesa-libGL1", "libdrm2"),
    },
}


def _os_release(path: Path = Path("/etc/os-release")) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                key, value = line.split("=", 1)
                values[key] = value.strip().strip('"')
    except OSError:
        pass
    return values


def detect_package_manager(which=shutil.which) -> str | None:
    for name, executable in (("apt", "apt-get"), ("dnf", "dnf"), ("pacman", "pacman"), ("zypper", "zypper")):
        if which(executable):
            return name
    return None


def detect_host(*, os_release: Path = Path("/etc/os-release"), which=shutil.which) -> Host:
    release = _os_release(os_release)
    architecture = platform.machine().lower()
    return Host(
        distribution=release.get("PRETTY_NAME", release.get("ID", "unknown Linux")),
        version=release.get("VERSION_ID", "unknown"),
        architecture=architecture,
        package_manager=detect_package_manager(which),
        python=".".join(map(str, sys.version_info[:3])),
        supported_payload=architecture in {"x86_64", "amd64"},
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_payload(root: Path) -> Check:
    executable = root / APP_RELATIVE / "zaap"
    if not executable.is_file() or not os.access(executable, os.X_OK):
        return Check("bundled-app", "error", f"Zaap executable is missing or not executable: {executable}")
    try:
        with executable.open("rb") as handle:
            header = handle.read(5)
    except OSError as exc:
        return Check("bundled-app", "error", str(exc))
    if header[:4] != b"\x7fELF" or header[4] != 2:
        return Check("bundled-app", "error", "bundled Zaap payload is not a 64-bit ELF executable")
    return Check("bundled-app", "ok", f"x86-64 payload present; sha256={_sha256(executable)}")


def check_namespaces() -> Check:
    """Start the same kind of namespaces that every sandbox needs."""
    name = "bubblewrap"
    try:
        result = subprocess.run(
            ["bwrap", "--ro-bind", "/", "/", "--unshare-user", "--unshare-net", "--cap-drop", "ALL", "true"],
            capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        return Check(name, "error", f"Bubblewrap cannot run: {exc}")
    if result.returncode == 0:
        return Check(name, "ok", "a test sandbox started")
    detail = f"Bubblewrap cannot create a sandbox: {result.stderr.strip()[:200]}"
    if _apparmor_restricts_namespaces():
        detail += (". AppArmor restricts user namespaces on this system. Run ./install.sh --update --yes in a "
                   "terminal and allow Bubblewrap, or see README.md, Ubuntu 24.04 and later")
    return Check(name, "error", detail)


def _apparmor_restricts_namespaces() -> bool:
    try:
        return APPARMOR_RESTRICTION.read_text(encoding="ascii").strip() == "1"
    except OSError:
        return False


def _bubblewrap_profile_exists() -> bool:
    """Look for any installed profile that already covers Bubblewrap."""
    try:
        return any("/usr/bin/bwrap" in item.read_text(encoding="utf-8", errors="replace")
                   for item in APPARMOR_DIRECTORY.iterdir() if item.is_file())
    except OSError:
        return False


def _bubblewrap_is_blocked() -> bool:
    if not _apparmor_restricts_namespaces() or shutil.which("bwrap") != "/usr/bin/bwrap":
        return False
    if check_namespaces().status == "error":
        return True
    # A terminal inside an exempt application, such as some editors, passes the
    # exemption on. The test then succeeds although a normal launch would fail.
    try:
        label = Path("/proc/self/attr/current").read_text(encoding="ascii").strip("\0\n ")
    except OSError:
        return False
    return label != "unconfined" and not _bubblewrap_profile_exists()


def _allow_bubblewrap(accepted: bool) -> bool:
    """Ask for this one change. General consent such as --yes does not cover it."""
    if accepted:
        return True
    path = APPARMOR_DIRECTORY / "bwrap"
    if not sys.stdin.isatty():
        print("appsbx: AppArmor blocks Bubblewrap, so sandboxes cannot start. Run the installer in a terminal, "
              "or review README.md and add --allow-bubblewrap", file=sys.stderr)
        return False
    print(BWRAP_QUESTION.format(path=path), end="", file=sys.stderr, flush=True)
    if sys.stdin.readline().strip().lower() in {"y", "yes"}:
        return True
    print("appsbx: Bubblewrap stays blocked. Run the installer again to change this.", file=sys.stderr)
    return False


def setup_bubblewrap(*, accepted: bool = False, dry_run: bool = False) -> list[list[str]]:
    """Offer to allow Bubblewrap where AppArmor blocks it."""
    if not _bubblewrap_is_blocked():
        return []
    path = APPARMOR_DIRECTORY / "bwrap"
    try:
        existing = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        existing = None
    if existing not in (None, BWRAP_PROFILE):
        print(f"appsbx: {path} exists but does not allow Bubblewrap; it was not changed. "
              "See README.md, Ubuntu 24.04 and later", file=sys.stderr)
        return []
    if not dry_run and not _allow_bubblewrap(accepted):
        return []
    load = ["sudo", "apparmor_parser", "-r", str(path)]
    with tempfile.NamedTemporaryFile("w", prefix="appsbx-bwrap-", encoding="utf-8") as profile:
        profile.write(BWRAP_PROFILE)
        profile.flush()
        commands = [["sudo", "install", "-o", "root", "-g", "root", "-m", "0644", profile.name, str(path)], load]
        if not dry_run:
            subprocess.run(commands[0], check=True)
            try:
                subprocess.run(load, check=True)
            except subprocess.CalledProcessError:
                if existing is None:
                    subprocess.run(["sudo", "rm", "-f", str(path)], check=False)
                raise
    if not dry_run and check_namespaces().status == "error":
        print("appsbx: the profile is loaded, but Bubblewrap still cannot create a sandbox. "
              "Run ./install.sh check for details", file=sys.stderr)
    return commands


def check_syscall_guard() -> Check:
    """Build the guard and use it from a child process, as launches do."""
    name = "syscall-guard"
    try:
        with tempfile.TemporaryDirectory(prefix="appsbx-check-") as directory:
            library = build_guard(Path(directory))
            result = subprocess.run(
                ["/bin/sh", "-c", "uname -r; exit $?"], capture_output=True, text=True, timeout=10,
                env={"PATH": "/usr/bin:/bin", "LD_PRELOAD": str(library), "APPSBX_UNAME_NODENAME": "check",
                     "APPSBX_UNAME_RELEASE": "appsbx-check", "APPSBX_SYSINFO_TOTALRAM": "1073741824",
                     "APPSBX_CPU_COUNT": "1"})
    except (SyscallGuardError, OSError, subprocess.SubprocessError) as exc:
        return Check(name, "error", str(exc))
    if result.returncode != 0 or result.stdout.strip() != "appsbx-check":
        return Check(name, "error", f"the guard does not work in child processes: {result.stderr.strip()[:200]}")
    return Check(name, "ok", "built and verified in a child process")


def check_browser() -> Check:
    try:
        browser, note = select_browser()
    except BrowserError as exc:
        return Check("browser", "error", str(exc))
    return Check("browser", "warning" if note else "ok", note or f"links open in {browser.name} ({browser.executable})")


def diagnostics(root: Path = PROJECT_ROOT) -> tuple[Host, list[Check]]:
    host = detect_host()
    checks: list[Check] = [
        Check("architecture", "ok" if host.supported_payload else "error",
              "bundled Zaap is x86-64" if host.supported_payload else f"unsupported architecture: {host.architecture}"),
        Check("python", "ok" if sys.version_info >= MIN_PYTHON else "error",
              f"requires Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+; found {host.python}"),
        Check("package-manager", "ok" if host.package_manager else "warning",
              host.package_manager or "no supported package manager detected"),
        # The payload is normally downloaded into managed storage instead.
        validate_payload(root) if (root / APP_RELATIVE).exists() else
        Check("bundled-app", "ok", "not bundled; the installer downloads the official launcher"),
        check_namespaces(),
        check_syscall_guard(),
        Check("appimage-extraction", "ok" if shutil.which("unsquashfs") else "error",
              "unsquashfs found" if shutil.which("unsquashfs") else "unsquashfs is missing; install squashfs-tools"),
        check_browser(),
    ]
    try:
        ctypes.CDLL("libxcb-cursor.so.0")
    except OSError as exc:
        detail = f"Qt X11 startup requires libxcb-cursor.so.0 ({exc})"
        if host.package_manager == "apt":
            detail += ". Install libxcb-cursor0"
        checks.append(Check("qt-xcb-cursor", "error", detail))
    else:
        checks.append(Check("qt-xcb-cursor", "ok", "libxcb-cursor.so.0 loaded"))
    for item in capability_dicts():
        if item["name"] in {"bwrap", "ip", "nft", "nsenter", "setpriv", "Xvfb", "x11vnc", "vncviewer"}:
            checks.append(Check(f"tool:{item['name']}", "ok" if item["available"] else "warning", str(item["detail"])))
    render_nodes = sorted(Path("/dev/dri").glob("renderD*"))
    checks.append(Check("gpu-render-node", "ok" if render_nodes else "warning",
                        ", ".join(map(str, render_nodes)) or "no hardware GPU render node found; software mode remains available"))
    return host, checks


def package_plan(manager: str | None, *, include_optional: bool = True) -> list[str]:
    if manager not in PACKAGE_MAP:
        return []
    groups = ("core", "network", "display", "gpu") if include_optional else ("core",)
    return [package for group in groups for package in PACKAGE_MAP[manager][group]]


def package_command(manager: str, packages: Iterable[str]) -> list[str]:
    values = list(packages)
    if manager == "apt":
        return ["sudo", "apt-get", "install", "--yes", *values]
    if manager == "dnf":
        return ["sudo", "dnf", "install", "--assumeyes", *values]
    if manager == "pacman":
        return ["sudo", "pacman", "-S", "--needed", "--noconfirm", *values]
    if manager == "zypper":
        return ["sudo", "zypper", "--non-interactive", "install", *values]
    raise ValueError("unsupported package manager")


def default_data_dir() -> Path:
    # Desktop launchers are often invoked from environments that set XDG_DATA_HOME
    # to /tmp (for example, terminal sandboxes). An implicit installation must
    # survive that environment and a reboot. Users who need another location
    # can still pass --prefix explicitly.
    return Path.home() / ".local" / "share" / "appsbx"


def home_state_dir() -> Path:
    return Path.home() / ".local" / "state" / "appsbx"


def _is_state_dir(path: Path) -> bool:
    try:
        return path.stat().st_uid == os.getuid() and (path / STATE_MARKER).is_file()
    except OSError:
        return False


def _remembered_state_dir() -> Path | None:
    """Return the data folder that the installed launcher uses."""
    try:
        text = launcher_paths()[0].read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    prefix = "export APPSBX_STATE_ROOT="
    value = next((line[len(prefix):] for line in text.splitlines() if line.startswith(prefix)), "")
    try:
        # Older wrappers wrote an unquoted absolute path.
        path = Path(value if value.startswith("/") else shlex.split(value)[0])
    except (ValueError, IndexError):
        return None
    return path if LAUNCHER_MARKER in text and path.is_absolute() and _is_state_dir(path) else None


def default_state_dir() -> Path:
    """Keep the data folder already in use, or choose one outside the home.

    A sandbox can read the host paths of its mounts, so a folder in the home
    directory would show the username.
    """
    shared = SYSTEM_STATE_ROOT / "data"
    try:
        if shared.stat().st_uid != os.getuid():
            shared = SYSTEM_STATE_ROOT / f"data-{os.getuid()}"
    except FileNotFoundError:
        pass
    return _remembered_state_dir() or next(
        (path for path in (shared, home_state_dir()) if _is_state_dir(path)), shared)


def prepare_state_dir(path: Path, *, dry_run: bool = False) -> list[list[str]]:
    """Create a data folder below the root-owned system location."""
    if path.parent != SYSTEM_STATE_ROOT or path.is_dir():
        return []
    commands = [
        ["sudo", "install", "-d", "-o", "root", "-g", "root", "-m", "0755", str(SYSTEM_STATE_ROOT)],
        ["sudo", "install", "-d", "-o", str(os.getuid()), "-g", str(os.getgid()), "-m", "0700", str(path)],
    ]
    if not dry_run:
        for command in commands:
            subprocess.run(command, check=True)
    return commands


def _copy_ignore(_directory: str, names: list[str]) -> set[str]:
    ignored = {".git", ".venv", "my_pyside_env", "pyside-setup", "sandbox-state", "dist", "__pycache__"}
    return {name for name in names if name in ignored or name.endswith((".pyc", ".log", ".txt")) and name.startswith(("gui-", "hardware", "software"))}


def managed_install(path: Path) -> bool:
    marker = path / INSTALL_MARKER
    return (not path.is_symlink() and not marker.is_symlink() and marker.is_file()
            and marker.read_text(encoding="ascii") == "appsbx installed application\n")


def install_user_copy(source: Path, destination: Path, state_dir: Path, *, replace: bool = False,
                      allow_missing_payload: bool = False) -> None:
    if destination.is_symlink() or state_dir.is_symlink():
        raise ValueError("installation and state directories must not be symlinks")
    if state_dir.resolve().is_relative_to(destination.resolve()):
        raise ValueError("keep persistent state outside the installation directory")
    if destination.resolve().is_relative_to(source.resolve()):
        raise ValueError("choose an installation directory outside the checkout")
    backup = destination.with_name(destination.name + ".previous")
    if destination.exists():
        if not replace:
            raise ValueError(f"installation already exists: {destination}; use --update")
        if not managed_install(destination):
            raise ValueError("refusing to replace a directory not installed by appsbx")
        if backup.is_symlink() or (backup.exists() and not managed_install(backup)):
            raise ValueError(f"refusing to remove unexpected previous installation: {backup}")
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(state_dir, 0o700)
    marker = state_dir / STATE_MARKER
    if marker.is_symlink():
        raise ValueError("refusing a linked state marker")
    if not marker.exists():
        marker.write_text("appsbx persistent state\n", encoding="ascii")
        marker.chmod(0o600)

    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Never delete a pre-existing sibling such as app.new. Validate the
    # complete copy before moving a working installation out of the way.
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        staging = Path(folder) / "app"
        shutil.copytree(source, staging, symlinks=True, ignore=_copy_ignore)
        payload = validate_payload(staging)
        if payload.status != "ok" and not allow_missing_payload:
            raise ValueError(payload.detail)
        if payload.status == "ok" and _sha256(source / APP_RELATIVE / "zaap") != _sha256(staging / APP_RELATIVE / "zaap"):
            raise ValueError("copied Zaap payload integrity check failed")
        (staging / INSTALL_MARKER).write_text("appsbx installed application\n", encoding="ascii")
        updating = destination.exists()
        if updating:
            if backup.exists():
                shutil.rmtree(backup)
            destination.replace(backup)
        try:
            staging.replace(destination)
        except OSError:
            if updating:
                backup.replace(destination)
            raise


def create_venv(root: Path, *, dry_run: bool = False) -> list[list[str]]:
    venv = root / ".venv"
    python = str(venv / "bin/python")
    commands = [
        [python, "-m", "pip", "install", "--upgrade", "pip"],
        [python, "-m", "pip", "install", "-r", str(root / "requirements-gui.txt")],
        [python, "-c", "from PySide6 import QtCore, QtGui, QtWidgets, QtSvg"],
    ]
    if Path(sys.prefix) != venv:
        commands.insert(0, [sys.executable, "-m", "venv", str(venv)])
    if not dry_run:
        for command in commands:
            subprocess.run(command, check=True)
    return commands


def launcher_paths(*, local_bin: Path | None = None, data_home: Path | None = None) -> tuple[Path, Path]:
    """Return durable default launcher locations.

    Explicit arguments exist for packaging/tests; environment variables are
    deliberately not implicit installer destinations because they may point to
    an ephemeral session directory.
    """
    local_bin = local_bin or (Path.home() / ".local" / "bin")
    desktop_dir = (data_home or (Path.home() / ".local" / "share")) / "applications"
    return local_bin / "appsbx-gui", desktop_dir / "appsbx.desktop"


def write_launchers(root: Path, state_dir: Path, *, dry_run: bool = False,
                    local_bin: Path | None = None, data_home: Path | None = None) -> list[Path]:
    launcher, desktop = launcher_paths(local_bin=local_bin, data_home=data_home)
    body = (f"#!/usr/bin/env bash\n{LAUNCHER_MARKER}set -euo pipefail\n"
            f"export APPSBX_STATE_ROOT={shlex.quote(str(state_dir))}\n"
            f"exec {shlex.quote(str(root / '.venv/bin/python'))} -I "
            f"{shlex.quote(str(root / 'appsbx-gui'))} \"$@\"\n")
    entry = LAUNCHER_MARKER + "[Desktop Entry]\nType=Application\nName=appsbx Zaap Instances\nComment=Manage isolated Zaap instances\nExec=" + str(launcher) + "\nTryExec=" + str(launcher) + "\nTerminal=false\nCategories=Game;Utility;\n"
    if not dry_run:
        launcher.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        desktop.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if launcher.is_symlink() or desktop.is_symlink():
            raise ValueError("refusing to write a linked launcher")
        launcher.write_text(body, encoding="utf-8")
        launcher.chmod(0o700)
        desktop.write_text(entry, encoding="utf-8")
    return [launcher, desktop]


def helper_files(root: Path) -> list[tuple[Path, Path, str]]:
    return [
        (root / "appsbx/resources.py", Path("/usr/libexec/appsbx-scope.py"), "0644"),
        (root / "appsbx/network_helper.py", HELPER_DESTINATION, "0755"),
        (root / "appsbx/network.py", HELPER_NETWORK_DESTINATION, "0644"),
    ]


def install_helper(root: Path, *, dry_run: bool = False) -> list[list[str]]:
    commands = [
        ["sudo", "install", "-D", "-o", "root", "-g", "root", "-m", mode, str(src), str(dest)]
        for src, dest, mode in helper_files(root)
    ]
    if not dry_run:
        for command in commands:
            subprocess.run(command, check=True)
    return commands


def uninstall(root: Path, state_dir: Path, *, remove_state: bool, dry_run: bool) -> list[Path]:
    expected = [(root, INSTALL_MARKER, "appsbx installed application\n")]
    backup = root.with_name(root.name + ".previous")
    if managed_install(backup):
        expected.append((backup, INSTALL_MARKER, "appsbx installed application\n"))
    if remove_state:
        expected.append((state_dir, STATE_MARKER, "appsbx persistent state\n"))
    targets: list[Path] = []
    for target, marker_name, expected_content in expected:
        marker = target / marker_name
        try:
            valid = (not target.is_symlink() and not marker.is_symlink() and marker.is_file()
                     and marker.read_text(encoding="ascii") == expected_content)
        except OSError:
            valid = False
        if not valid:
            raise ValueError(f"refusing to remove an unmanaged directory: {target}")
        targets.append(target)
    launcher, desktop = launcher_paths()
    for path in (launcher, desktop):
        if path.exists():
            try:
                managed = LAUNCHER_MARKER in path.read_text(encoding="utf-8")
            except OSError:
                managed = False
            if not managed:
                raise ValueError(f"refusing to remove an unmanaged launcher: {path}")
            targets.append(path)
    if not dry_run:
        for target in targets:
            if target.exists():
                if target.is_dir() and os.access(target.parent, os.W_OK):
                    shutil.rmtree(target)
                elif target.is_dir():
                    # Only an administrator can remove the empty folder itself.
                    for item in list(target.iterdir()):
                        if item.is_dir() and not item.is_symlink():
                            shutil.rmtree(item)
                        else:
                            item.unlink()
                else:
                    target.unlink()
    return targets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m appsbx.install")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("check")
    plan = sub.add_parser("plan")
    plan.add_argument("--minimal", action="store_true")
    install = sub.add_parser("install")
    install.add_argument("--prefix", type=Path, default=default_data_dir() / "app")
    install.add_argument("--state-dir", type=Path, help="data folder (default: the one in use, else {})".format(SYSTEM_STATE_ROOT / "data"))
    install.add_argument("--update", action="store_true")
    install.add_argument("--skip-system-packages", action="store_true")
    install.add_argument("--skip-network-helper", action="store_true")
    install.add_argument("--dry-run", action="store_true")
    install.add_argument("--yes", action="store_true", help="allow requested package-manager and helper commands")
    install.add_argument("--allow-bubblewrap", action="store_true",
                         help="allow Bubblewrap in AppArmor without asking; see README.md for what this exposes")
    install.add_argument("--launcher", type=Path, help="official Zaap AppDir or AppImage to stage into managed storage")
    install.add_argument("--no-launcher-prompt", action="store_true", help="do not offer an interactive launcher selection")
    install.add_argument("--skip-launcher-download", action="store_true", help="defer official launcher download to the GUI")
    remove = sub.add_parser("uninstall")
    remove.add_argument("--prefix", type=Path, default=default_data_dir() / "app")
    remove.add_argument("--state-dir", type=Path, help="data folder (default: the one in use, else {})".format(SYSTEM_STATE_ROOT / "data"))
    remove.add_argument("--purge-state", action="store_true")
    remove.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.action in {"install", "uninstall"} and args.state_dir is None:
        args.state_dir = default_state_dir()
        if (args.action == "install" and args.skip_network_helper and not args.state_dir.is_dir()
                and args.state_dir.parent == SYSTEM_STATE_ROOT):
            # Without administrator rights only the home directory is available.
            args.state_dir = home_state_dir()
    if args.action == "check":
        host, checks = diagnostics()
        print(json.dumps({"host": asdict(host), "checks": [asdict(item) for item in checks]}, indent=2, sort_keys=True))
        return 0 if all(item.status != "error" for item in checks) else 2
    host = detect_host()
    packages = package_plan(host.package_manager, include_optional=not getattr(args, "minimal", False))
    if args.action == "plan":
        print(json.dumps({"host": asdict(host), "packages": packages, "package_command": package_command(host.package_manager, packages) if host.package_manager else None}, indent=2, sort_keys=True))
        return 0
    if args.action == "uninstall":
        print(json.dumps({"removed": [str(item) for item in uninstall(args.prefix, args.state_dir, remove_state=args.purge_state, dry_run=args.dry_run)], "dry_run": args.dry_run}, sort_keys=True))
        return 0
    if not host.supported_payload:
        parser.error(f"the bundled Zaap payload supports x86-64 only; detected {host.architecture}")
    if sys.version_info < MIN_PYTHON:
        parser.error(f"Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+ is required")
    needs_privilege = (not args.skip_system_packages and bool(packages)) or not args.skip_network_helper
    if needs_privilege and not args.dry_run and not args.yes:
        parser.error("privileged setup needs confirmation; review `plan` then rerun with --yes, or skip the requested setup steps")
    launcher = args.launcher
    if not args.skip_system_packages and packages and not args.dry_run:
        subprocess.run(package_command(host.package_manager, packages), check=True)
    bubblewrap_commands = [] if args.skip_system_packages else setup_bubblewrap(
        accepted=args.allow_bubblewrap, dry_run=args.dry_run)
    state_commands = prepare_state_dir(args.state_dir, dry_run=args.dry_run)
    updating = args.prefix.exists() and not args.dry_run
    if not args.dry_run:
        # A distributable may intentionally omit Ankama's proprietary payload.
        # The GUI can stage the user's official copy after installation.
        install_user_copy(PROJECT_ROOT, args.prefix, args.state_dir, replace=args.update,
                          allow_missing_payload=True)
    try:
        commands = create_venv(args.prefix, dry_run=args.dry_run)
    except (OSError, subprocess.CalledProcessError, KeyboardInterrupt):
        if not args.dry_run and managed_install(args.prefix):
            shutil.rmtree(args.prefix)
            if updating:
                args.prefix.with_name(args.prefix.name + ".previous").replace(args.prefix)
        raise
    launchers = write_launchers(args.prefix, args.state_dir, dry_run=args.dry_run)
    staged_launcher = None
    if not args.dry_run:
        application_store = ApplicationStore(args.state_dir)
        staged_launcher = (application_store.stage_launcher(launcher)
                           if launcher is not None
                           else None if args.skip_launcher_download
                           else application_store.download_and_stage_official_launcher())
    helper = []
    if not args.skip_network_helper:
        helper = install_helper(args.prefix, dry_run=args.dry_run)
    print(json.dumps({"installed": str(args.prefix), "state": str(args.state_dir), "venv_commands": commands, "launchers": [str(item) for item in launchers], "configured_launcher": str(staged_launcher) if staged_launcher else None, "helper_commands": [*bubblewrap_commands, *state_commands, *helper], "dry_run": args.dry_run}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
