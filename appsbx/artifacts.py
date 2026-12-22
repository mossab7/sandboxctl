"""Owner-private copies of packaged, read-only runtime dependencies."""
from contextlib import contextmanager
import errno
import re
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import stat
import tempfile

from .syscall_guard import GUARD_SOURCE, GUARD_NAME, build_guard


class ArtifactStore:
    def __init__(self, root: Path):
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("runtime object directory must be private")
        self.root = root

    @contextmanager
    def _lock(self, operation):
        fd = os.open(self.root, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, operation)
            yield
        finally:
            os.close(fd)

    def prune(self, *, apply=False):
        """Only unreferenced dependency objects. Leave build trees untouched."""
        objects = unused = allocated = reclaimable = 0
        with self._lock(fcntl.LOCK_EX):
            for path in self.root.iterdir():
                if not re.fullmatch("[0-9a-f]{64}", path.name):
                    continue
                info = path.lstat()
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_mode & 0o222):
                    continue
                objects += 1
                allocated += info.st_blocks * 512
                if info.st_nlink == 1:
                    unused += 1
                    reclaimable += info.st_blocks * 512
                    if apply:
                        path.unlink()
        return dict(objects=objects, allocated_bytes=allocated, unused=unused,
                    reclaimable_bytes=reclaimable, removed=unused if apply else 0)

    def stage(self, source, destination):
        with self._lock(fcntl.LOCK_SH):
            return self._stage(source, destination)

    def _stage(self, source, destination):
        """Called only for validated distro dependencies, never guest data."""
        info = os.stat(source, follow_symlinks=False)
        if (info.st_uid != 0 or not stat.S_ISREG(info.st_mode)
                or info.st_mode & 0o6022 or not info.st_mode & 0o004):
            return shutil.copy2(source, destination)
        mode = info.st_mode & 0o555
        key = (info.st_dev, info.st_ino, info.st_ctime_ns, info.st_size, mode)
        obj = self.root / hashlib.sha256(repr(key).encode()).hexdigest()
        try:
            stored = obj.lstat()
        except FileNotFoundError:
            # The destination belongs to an unpublished private staging tree.
            # Publish only a completely copied, read-only file. Concurrent
            # builders link to whichever finished first.
            # Exclusive creation prevents following or truncating an existing
            # link when two data trees contain the same destination.
            with open(source, "rb") as src, open(destination, "xb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            current = os.stat(source, follow_symlinks=False)
            if not os.path.samestat(info, current) or current.st_ctime_ns != info.st_ctime_ns:
                raise ValueError("runtime dependency changed while staging")
            os.chmod(destination, mode)
            try:
                os.link(destination, obj, follow_symlinks=False)
                return destination
            except FileExistsError:
                os.unlink(destination)
                stored = obj.lstat()
            except OSError as exc:
                if exc.errno not in {errno.EXDEV, errno.EMLINK, errno.EOPNOTSUPP}:
                    raise
                return destination
        if (stored.st_mode != (stat.S_IFREG | mode) or stored.st_uid != os.getuid()
                or stored.st_size != info.st_size):
            raise ValueError("unsafe cached runtime dependency")
        try:
            os.link(obj, destination, follow_symlinks=False)
        except OSError as exc:
            if exc.errno not in {errno.EXDEV, errno.EMLINK, errno.EOPNOTSUPP}:
                raise
            shutil.copyfile(obj, destination)
            os.chmod(destination, mode)
        return destination

    def stage_guard(self, bundle):
        """Reuse a completed build only for the default system compiler."""
        compiler = shutil.which("cc")
        if os.environ.get("CC") or compiler not in {"/usr/bin/cc", "/bin/cc"}:
            return build_guard(bundle)
        cc = os.stat(compiler)
        key = hashlib.sha256(GUARD_SOURCE.read_bytes() + Path(__file__).with_name(
            "syscall_guard.py").read_bytes() + repr((cc.st_ino, cc.st_ctime_ns)).encode()).hexdigest()
        built = self.root / ("guard-" + key)
        lock = os.open(self.root, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not built.exists():
                with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                    build_guard(Path(tmp))
                    os.rename(Path(tmp) / "usr/lib/appsbx", built)
        finally:
            os.close(lock)
        target = bundle / "usr/lib/appsbx" / GUARD_NAME
        target.parent.mkdir(parents=True, exist_ok=True)
        for dest in (target, target.with_suffix(".sha256")):
            source = built / dest.name
            info = source.lstat()
            if (built.is_symlink() or not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.getuid() or info.st_mode & 0o222):
                raise ValueError("unsafe cached build")
            shutil.copy2(source, dest)
        return target
