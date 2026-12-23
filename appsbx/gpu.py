"""Conservative host GPU discovery for the hardware-rendering backend.

This module deliberately exposes only a DRM *render* node.  It does not read
or mount the host GPU control nodes, sysfs tree, or arbitrary driver paths.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import stat


class GpuError(ValueError):
    """The host GPU cannot be exposed safely to a sandbox instance."""


@dataclass(frozen=True)
class GpuInfo:
    render_node: Path
    kernel_driver: str
    mesa_driver: str
    driver_library: Path
    sysfs_device: Path
    sysfs_render_node: Path


_RENDER_NODE = re.compile(r"^renderD[0-9]+$")
_DRIVER_MAP = {
    "i915": "iris",
    "amdgpu": "radeonsi",
    "nouveau": "nouveau",
    "vmwgfx": "vmwgfx",
    "virtio_gpu": "virtio_gpu",
}


def _valid_render_node(path: Path) -> bool:
    """Require a real DRM render node, never a symlink or card/control node."""
    if path.parent != Path("/dev/dri") or not _RENDER_NODE.fullmatch(path.name):
        return False
    try:
        info = path.stat(follow_symlinks=False)
    except OSError:
        return False
    return (
        stat.S_ISCHR(info.st_mode)
        and os.major(info.st_rdev) == 226
        and os.minor(info.st_rdev) >= 128
        and not path.is_symlink()
        and os.access(path, os.R_OK | os.W_OK)
    )


def detect_hardware_gpu(
    *,
    dev_root: Path = Path("/dev/dri"),
    sys_root: Path = Path("/sys/class/drm"),
    library_roots: tuple[Path, ...] = (
        Path("/usr/lib/x86_64-linux-gnu/dri"),
        Path("/usr/lib/aarch64-linux-gnu/dri"),
    ),
) -> GpuInfo:
    """Discover one usable GPU without falling back to llvmpipe/SwiftShader."""
    failures = []
    for node in sorted(dev_root.glob("renderD*")):
        if not _valid_render_node(node):
            continue
        try:
            return _candidate(node, sys_root, library_roots)
        except (GpuError, OSError, RuntimeError) as exc:
            failures.append(f"{node.name}: {exc}")
    raise GpuError("; ".join(failures) or "hardware GPU mode requires an accessible DRM render node")


def gpu_cache_key(info: GpuInfo) -> str:
    """Separate driver upgrades and devices using the same Mesa module."""
    node = info.render_node.stat()
    driver = info.driver_library.stat()
    stamp = (info, node.st_rdev, node.st_ino, info.sysfs_device.stat().st_ino,
             driver.st_dev, driver.st_ino, driver.st_size, driver.st_ctime_ns)
    return hashlib.sha256(repr(stamp).encode()).hexdigest()[:24]


def _candidate(node: Path, sys_root: Path, library_roots: tuple[Path, ...]) -> GpuInfo:
    driver_link = sys_root / node.name / "device" / "driver"
    try:
        sysfs_device = (sys_root / node.name / "device").resolve(strict=True)
        kernel_driver = driver_link.resolve(strict=True).name
        sysfs_render_node = (sysfs_device / "drm" / node.name).resolve(strict=True)
    except OSError as exc:
        raise GpuError(f"cannot identify kernel driver for {node.name}") from exc
    mesa_driver = _DRIVER_MAP.get(kernel_driver)
    if mesa_driver is None:
        raise GpuError(f"unsupported GPU kernel driver for hardware mode: {kernel_driver}")
    library = next(
        (root / f"{mesa_driver}_dri.so" for root in library_roots
         if (root / f"{mesa_driver}_dri.so").is_file()),
        None,
    )
    if library is None:
        raise GpuError(f"Mesa DRI driver is unavailable: {mesa_driver}_dri.so")
    return GpuInfo(node, kernel_driver, mesa_driver, library, sysfs_device, sysfs_render_node)


def glx_card_metadata(gpu: GpuInfo) -> tuple[Path, str] | None:
    """Match DRM siblings by PCI device and kernel number, never by index arithmetic."""
    drm = gpu.sysfs_render_node.parent
    if drm != gpu.sysfs_device / "drm":
        raise GpuError("unexpected DRM device topology")
    for entry in sorted(drm.glob("card*")):
        if not re.fullmatch(r"card[0-9]+", entry.name) or entry.is_symlink():
            continue
        card = Path("/dev/dri") / entry.name
        try:
            info = card.lstat()
        except FileNotFoundError:
            continue
        number = f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
        if (not stat.S_ISCHR(info.st_mode) or os.major(info.st_rdev) != 226
                or os.minor(info.st_rdev) >= 64
                or (entry / "dev").read_text().strip() != number):
            raise GpuError("invalid primary DRM metadata source")
        return card, number
    return None
