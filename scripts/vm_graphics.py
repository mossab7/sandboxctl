"""Build a temporary initramfs from installed Linux and Mesa packages (Debian amd64)."""
from pathlib import Path
import re
import shutil
import subprocess


def build(root, version):
    if not re.fullmatch(r"[0-9][a-zA-Z0-9.-]+", version):
        raise ValueError("expected a kernel release, not a path")
    kernel = Path("/boot") / ("vmlinuz-" + version)
    if not kernel.is_file():
        raise ValueError("kernel not installed")
    native = Path(__file__).resolve().parents[1] / "native"
    tree = root / "image"
    for name in ("dev", "proc", "sys", "tmp", "modules"):
        (tree / name).mkdir(parents=True)
    (tree / "tmp").chmod(0o1777)
    subprocess.run(["cc", "-static", "-O2", str(native / "vm_graphics_init.c"),
                    "-o", str(tree / "init")], check=True)
    subprocess.run(["cc", "-O2", str(native / "graphics_check.c"), "-lGL", "-lEGL",
                    "-lX11", "-lgbm", "-o", str(tree / "graphics")], check=True)
    modules = []
    for driver in ("virtio_pci", "virtio_gpu"):
        lines = subprocess.check_output(["/usr/sbin/modprobe", "--set-version", version,
                                         "--show-depends", driver], text=True)
        for line in lines.splitlines():
            if not line.startswith("insmod "):
                raise ValueError("unsupported module dependency")
            source = Path(line.split()[1])
            if source.suffix != ".ko" or not source.is_relative_to(Path("/lib/modules") / version):
                raise ValueError("expected an uncompressed installed module")
            if source not in modules:
                shutil.copyfile(source, tree / "modules" / f"{len(modules)}.ko")
                modules.append(source)

    def stage(source):
        target = tree / source.relative_to("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(source, target)

    lib = Path("/usr/lib/x86_64-linux-gnu")
    stage(Path("/usr/share/glvnd/egl_vendor.d/50_mesa.json"))
    for binary in (tree / "graphics", lib / "libEGL_mesa.so.0", lib / "dri/virtio_gpu_dri.so"):
        if not binary.is_relative_to(tree):
            stage(binary)
        # Only the freshly compiled check and installed system DSOs are inspected.
        output = subprocess.check_output(["ldd", str(binary)], text=True,
                                         env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
        for path in re.findall(r"(/[^\s]+) \(0x", output):
            source = Path(path)
            if not source.is_relative_to("/lib") and not source.is_relative_to("/lib64"):
                if not source.is_relative_to("/usr/lib"):
                    raise ValueError("unexpected library location")
            stage(source)
    archive = root / "initrd"
    paths = sorted(str(item.relative_to(tree)) for item in tree.rglob("*"))
    with archive.open("wb") as out:
        subprocess.run(["cpio", "-o", "-H", "newc", "--owner=0:0", "--quiet"],
                       cwd=tree, input=("\n".join(paths) + "\n").encode(), stdout=out, check=True)
    return kernel, archive
