"""Managed immutable launcher and game payloads.

The store is deliberately outside every realm directory.  It contains only
official program bytes, never a realm HOME, cookies, keyrings, logs, or
launcher settings.  A game snapshot is accepted only when its own official
manifest enumerates every imported path.
"""
from __future__ import annotations

from contextlib import contextmanager
from functools import wraps
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import secrets
import stat
import tempfile
import fcntl
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .profile import ProfileError
from .rootfs import RootfsError, extract_appimage, inspect_appimage

STORE_MARKER = ".appsbx-game-store"
LAUNCHER_MARKER = ".appsbx-launcher-store"
GAME_RELATIVE = Path(".config/Ankama/Retro")
SANDBOX_HOME = "/home/tmp"
OLD_SANDBOX_HOME = "/home/appsbx"
# Files that keep absolute paths into the sandbox home between launches.
HOME_PATH_RECORDS = (
    ".config/zaap/repositories/production/*/*/release.json",
    ".config/Dofus Retro/Pepper Data/Shockwave Flash/WritableRoot/#Security/FlashPlayerTrust/*.cfg",
    ".local/share/appsbx-url-browser-*/extensions.json",
    ".local/share/appsbx-url-browser-*/pkcs11.txt",
    ".pki/nssdb/pkcs11.txt",
)
GAME_VIEW_MARKER = ".appsbx-game-view.json"
RETRO_REPOSITORY_RELATIVE = Path(".config/zaap/repositories/production/retro")
RETRO_PUBLIC_ASSETS = (
    "data/cover.jpg", "data/home_cover.jpg", "data/icon.png", "data/logo.png",
    "data/shop-big.png", "data/shortcut.ico",
)
# The old support-page endpoint now redirects to an account-gated web page.
# This is the current Ankama-owned production artifact endpoint.
OFFICIAL_LAUNCHER_URL = (
    "https://launcher.cdn.ankama.com/installers/production/"
    "Ankama%20Launcher-Setup-x86_64.AppImage"
)
MAX_LAUNCHER_BYTES = 2 * 1024 * 1024 * 1024
OFFICIAL_DOWNLOAD_HOSTS = {
    "download.ankama.com", "launcher.cdn.ankama.com", "ankama.com", "www.ankama.com",
}


class StorageError(ProfileError):
    """Backing store admission or allocation failed."""


def _admit_copy(destination: Path, entries: dict, manifest_size: int) -> None:
    """Budget a full copy even when reflinks might be available."""
    with _directory(destination) as fd:
        fs = os.fstatvfs(fd)
    block = fs.f_frsize or fs.f_bsize
    required = manifest_size + 4 * 1024 * 1024
    for metadata in entries.values():
        size = metadata.get("size") if isinstance(metadata, dict) else None
        if type(size) is not int or size < 0:
            raise ProfileError("invalid payload size in manifest")
        required += ((size + block - 1) // block + 1) * block
    if required > fs.f_bavail * block or (fs.f_files and fs.f_favail < len(entries) + 4):
        raise StorageError("insufficient storage for a complete game copy")


def _serialize_copies(method):
    @wraps(method)
    def locked(self, home):
        with _directory(self.root, create=True) as fd:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self._ensure_root()
            return method(self, home)
    return locked


def _profile_errors(method):
    @wraps(method)
    def guarded(self, home):
        try:
            return method(self, home)
        except ProfileError:
            raise
        except (OSError, ValueError) as exc:
            if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT):
                raise StorageError(f"Game storage allocation failed: {exc.strerror}") from exc
            raise ProfileError(f"Retro operation failed for {home}: {exc}") from exc
    return guarded


@contextmanager
def _directory(path: Path, *, create=False):
    """Walk each component without following links, retaining the final fd."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor or ".", flags)
    try:
        for part in path.parts[bool(path.anchor):]:
            if part == "..":
                raise ProfileError("unsafe directory traversal")
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise ProfileError(f"unsafe path in {path}") from exc
        raise
    finally:
        os.close(fd)


def _regular(path: Path):
    with _directory(path.parent) as parent:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ProfileError(f"expected regular file: {path}")
            return os.fdopen(fd, "rb")
        except Exception:
            os.close(fd)
            raise


def _read(path: Path) -> bytes:
    with _regular(path) as stream:
        return stream.read()


@contextmanager
def _publish(path: Path, mode=0o600, *, replace=True):
    """Publish only closed, complete files in the pinned destination directory."""
    with _directory(path.parent, create=True) as parent:
        temporary = ".publish-" + secrets.token_hex(12)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode, dir_fd=parent)
        try:
            with os.fdopen(fd, "wb") as output:
                yield output
            if replace:
                os.replace(temporary, path.name, src_dir_fd=parent, dst_dir_fd=parent)
            else:
                os.link(temporary, path.name, src_dir_fd=parent, dst_dir_fd=parent)
        finally:
            try:
                os.unlink(temporary, dir_fd=parent)
            except FileNotFoundError:
                pass


def _write_json(path: Path, data: object):
    with _publish(path) as output:
        output.write((json.dumps(data, sort_keys=True) + "\n").encode())


def update_home_paths(home: Path) -> int:
    """Point records saved under the previous sandbox home at the current one.

    Without this the launcher would look for its installed games in a folder
    that no longer exists.  Links and unreadable files are left alone.
    """
    old, new = (OLD_SANDBOX_HOME + "/").encode(), (SANDBOX_HOME + "/").encode()
    changed = 0
    for pattern in HOME_PATH_RECORDS:
        for path in sorted(home.glob(pattern)):
            try:
                contents = _read(path)
            except (OSError, ProfileError):
                continue
            if old in contents:
                with _publish(path) as output:
                    output.write(contents.replace(old, new))
                changed += 1
    return changed


def _finish_view(view: Path):
    pending = view / (GAME_VIEW_MARKER + ".pending")
    try:
        data = json.loads(_read(pending))
    except FileNotFoundError:
        return
    _write_json(view.parent / GAME_VIEW_MARKER, data)
    pending.unlink()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


class ApplicationStore:
    """Owner-only store for read-only, verified game snapshots."""

    def __init__(self, state_root: Path):
        self.root = (state_root / "application-store").resolve()
        self.games = self.root / "games"
        self.current = self.games / "retro-current.json"
        self.launchers = self.root / "launcher"
        self.launcher_config = self.launchers / "current.json"
        self.downloads = self.root / "downloads"
        self.launcher_download = self.downloads / "Ankama-Launcher-x86_64.AppImage"
        self.launcher_download_metadata = self.downloads / "Ankama-Launcher-x86_64.json"

    def _ensure_root(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.root, 0o700)
        marker = self.root / STORE_MARKER
        if not marker.exists():
            marker.write_text("appsbx immutable game store\n", encoding="ascii")
            os.chmod(marker, 0o600)
        elif marker.read_text(encoding="ascii") != "appsbx immutable game store\n":
            raise ProfileError("managed game-store marker is invalid")

    def launcher_root(self) -> Path | None:
        """Return the selected launcher only when it remains in this store."""
        try:
            data = json.loads(self.launcher_config.read_text(encoding="utf-8"))
            root = (self.launchers / str(data["directory"])).resolve(strict=True)
            if (not _inside(root, self.launchers.resolve()) or root.is_symlink()
                    or root.stat().st_mode & 0o022):
                return None
            executable = root / "zaap"
            if not executable.is_file() or executable.is_symlink() or not os.access(executable, os.X_OK):
                return None
            return root
        except (OSError, ValueError, TypeError):
            return None

    @staticmethod
    def _safe_copytree(source: Path, destination: Path) -> None:
        """Copy an AppDir without retaining symlinks that escape its root."""
        source = source.resolve(strict=True)
        for directory, names, files in os.walk(source, followlinks=False):
            directory_path = Path(directory)
            for name in [*names, *files]:
                candidate = directory_path / name
                if candidate.is_symlink():
                    try:
                        target = candidate.resolve(strict=True)
                    except OSError as exc:
                        raise ProfileError("launcher AppDir has a broken symlink") from exc
                    if not _inside(target, source):
                        raise ProfileError("launcher AppDir has a symlink outside the selected AppDir")
        shutil.copytree(source, destination, symlinks=True, copy_function=shutil.copy2)

    @staticmethod
    def _tighten_tree(root: Path) -> None:
        # Include the root itself: launcher_root() rejects a group-writable
        # directory, which is what a umask of 002 produces.
        os.chmod(root, 0o755)
        for path in sorted(root.rglob("*"), reverse=True):
            if path.is_symlink():
                continue
            if path.is_dir():
                os.chmod(path, 0o755)
            elif path.is_file():
                mode = path.stat().st_mode
                os.chmod(path, 0o755 if mode & stat.S_IXUSR else 0o644)

    def stage_launcher(self, selected: Path) -> Path:
        """Copy/extract a user-selected AppDir or AppImage into managed state.

        The sandbox subsequently sees only the managed copy.  The original
        selected path is never bind-mounted, so a later replacement of it
        cannot change the executed launcher.
        """
        try:
            selected = selected.expanduser().resolve(strict=True)
        except OSError as exc:
            raise ProfileError("selected Ankama Launcher path is unavailable") from exc
        self._ensure_root()
        self.launchers.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.launchers, 0o700)
        temporary = Path(tempfile.mkdtemp(prefix=".launcher-", dir=self.launchers))
        staged = temporary / "zaap.AppDir"
        image = temporary / "Launcher.AppImage"
        image_info = None
        try:
            if selected.is_dir():
                self._safe_copytree(selected, staged)
            elif selected.is_file():
                try:
                    # Extract the same private snapshot that Launcher 2 uses
                    # for its startup update check, never the live download.
                    shutil.copyfile(selected, image)
                    image_info = extract_appimage(image, staged)
                except (RootfsError, OSError) as exc:
                    raise ProfileError("selected file is not a supported AppImage") from exc
            else:
                raise ProfileError("select an extracted AppDir or an AppImage file")
            executable = staged / "zaap"
            # Launcher 2 changed its binary name. Keep both names in the
            # private copy without modifying the source or running AppRun.
            if not executable.exists() and not executable.is_symlink():
                modern = staged / "ankama-launcher-2"
                if not modern.is_symlink() and modern.is_file() and os.access(modern, os.X_OK):
                    os.link(modern, executable, follow_symlinks=False)
            if not executable.is_file() or executable.is_symlink() or not os.access(executable, os.X_OK):
                raise ProfileError("selected launcher needs an executable zaap or ankama-launcher-2 file")
            digest = _sha256(executable)[:24]
            modern = staged / "ankama-launcher-2"
            if image_info and not modern.is_symlink() and modern.is_file() and executable.samefile(modern):
                destination = staged / image.name
                if destination.exists() or destination.is_symlink():
                    raise ProfileError("launcher contains a reserved AppImage path")
                image.rename(destination)
                digest = image_info.sha256[:24]
            elif image_info:
                image.unlink()
            self._tighten_tree(staged)
            target_name = f"zaap-{digest}"
            target = self.launchers / target_name
            if target.exists():
                # Repair copies staged before the root's mode was tightened.
                if not target.is_symlink():
                    os.chmod(target, 0o755)
                shutil.rmtree(temporary)
            else:
                os.replace(staged, target)
                temporary.rmdir()
            self.launcher_config.write_text(
                json.dumps({"directory": target_name, "zaap_sha256": _sha256(target / "zaap")}, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            os.chmod(self.launcher_config, 0o600)
            return target
        except Exception:
            shutil.rmtree(temporary, ignore_errors=True)
            raise

    @staticmethod
    def _validate_official_url(url: str) -> None:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port:
            raise ProfileError("official launcher download URL must use plain HTTPS")
        hostname = (parsed.hostname or "").lower()
        if hostname not in OFFICIAL_DOWNLOAD_HOSTS and not hostname.endswith(".ankama.com"):
            raise ProfileError("official launcher download left Ankama-controlled hosts")

    def download_and_stage_official_launcher(self, url: str = OFFICIAL_LAUNCHER_URL) -> Path:
        """Fetch Ankama's published Linux AppImage into managed storage.

        The official support page publishes the stable endpoint but not a
        signed checksum. TLS, a strict redirect allow-list, AppImage parsing,
        and a recorded SHA-256 therefore provide transport/integrity checks;
        they are not presented as publisher-signature verification.
        """
        existing = self.launcher_root()
        if existing is not None:
            return existing
        self._validate_official_url(url)
        self._ensure_root()
        self.downloads.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.downloads, 0o700)
        if self.launcher_download.is_file():
            try:
                inspect_appimage(self.launcher_download)
                return self.stage_launcher(self.launcher_download)
            except (RootfsError, OSError, ProfileError):
                self.launcher_download.unlink(missing_ok=True)
                self.launcher_download_metadata.unlink(missing_ok=True)

        class _Redirects(HTTPRedirectHandler):
            def redirect_request(inner, request, fp, code, message, headers, newurl):
                self._validate_official_url(newurl)
                return super().redirect_request(request, fp, code, message, headers, newurl)

        temporary = self.launcher_download.with_suffix(".AppImage.part")
        temporary.unlink(missing_ok=True)
        request = Request(url, headers={"User-Agent": "appsbx-installer/1"})
        try:
            with build_opener(_Redirects()).open(request, timeout=60) as response, temporary.open("xb") as output:
                final_url = response.geturl()
                self._validate_official_url(final_url)
                length = response.headers.get("Content-Length")
                if length is not None and (not length.isdigit() or int(length) > MAX_LAUNCHER_BYTES):
                    raise ProfileError("official launcher download has an invalid or excessive size")
                received = 0
                while chunk := response.read(1024 * 1024):
                    received += len(chunk)
                    if received > MAX_LAUNCHER_BYTES:
                        raise ProfileError("official launcher download exceeds the safety limit")
                    output.write(chunk)
            info = inspect_appimage(temporary)
            os.replace(temporary, self.launcher_download)
            self.launcher_download_metadata.write_text(json.dumps({
                "source": final_url, "sha256": info.sha256, "bytes": info.size,
            }, sort_keys=True) + "\n", encoding="utf-8")
            os.chmod(self.launcher_download_metadata, 0o600)
            return self.stage_launcher(self.launcher_download)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise

    def game_root(self) -> Path | None:
        """Return the active immutable payload after validating its marker."""
        try:
            data = json.loads(_read(self.current))
            name = data.get("snapshot") if isinstance(data, dict) else None
            if not isinstance(name, str) or not name.startswith("retro-") or Path(name).name != name:
                return None
            root = self.games / name
            with _regular(root / "manifest.json"):
                pass
            if not _inside(root, self.games.resolve()) or not (root / "manifest.json").is_file():
                return None
            if root.is_symlink() or root.stat().st_mode & 0o022:
                return None
            return root
        except (OSError, ValueError, TypeError):
            return None

    def _current_data(self) -> dict[str, object] | None:
        try:
            data = json.loads(_read(self.current))
        except (OSError, ValueError, TypeError):
            return None
        return data if isinstance(data, dict) else None

    def _write_current(self, snapshot: str, manifest_digest: str, repository_release: dict[str, object] | None) -> None:
        """Atomically record an immutable seed and safe, public install state."""
        data: dict[str, object] = {"snapshot": snapshot, "manifest_sha256": manifest_digest}
        if repository_release is not None:
            data["repository_release"] = repository_release
        _write_json(self.current, data)

    @staticmethod
    def _public_release(envelope: dict) -> dict:
        """Apply the same field limits to fresh imports and older cached records."""
        release = envelope["release"]
        raw = envelope["record"]
        record = {key: value for key, value in raw.items() if key in {
            "_schemaVersion", "gameId", "gameName", "gameOrder", "gameUid", "location",
            "isInstalling", "isUpdating", "isRepairing", "isDirty", "repositoryVersion", "version",
        } and type(value) in (str, int, bool)}
        record["name"] = release
        # Shared records may have been saved under a previous sandbox home.
        record["location"] = f"{SANDBOX_HOME}/{GAME_RELATIVE}"
        record["id"] = "retro" + release
        fragments = raw.get("installedFragments")
        if isinstance(fragments, list):
            record["installedFragments"] = [item for item in fragments if isinstance(item, str)]
        info = envelope.get("information")
        version = info.get("version") if isinstance(info, dict) else None
        details = envelope.get("data_release")
        multi = details.get("multiAccount") if isinstance(details, dict) else None
        return {
            "release": release, "record": record,
            "information": {"_schemaVersion": 1, "version": version if isinstance(version, str) else ""},
            "data_release": {"displayName": "Dofus Retro", "multiAccount": multi if type(multi) is bool else True},
        }

    @staticmethod
    def _repository_release(source_home: Path, release: str) -> dict[str, object] | None:
        """Read only Zaap's public Retro installation record."""
        if release in (".", "..") or not release or len(release) > 64:
            return None
        path = source_home / RETRO_REPOSITORY_RELATIVE / release / "release.json"
        try:
            raw = json.loads(_read(path))
        except ProfileError:
            raise
        except (OSError, ValueError, TypeError):
            return None
        if not isinstance(raw, dict) or raw.get("gameUid") != "retro":
            return None
        version = raw.get("version")
        repository_version = raw.get("repositoryVersion", version)
        if not isinstance(version, str) or not isinstance(repository_version, str):
            return None
        allowed_version = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
        if (not version or not repository_version or len(version) > 128 or len(repository_version) > 128
                or any(char not in allowed_version for char in version + repository_version)):
            return None
        game_id, game_order = raw.get("gameId", 101), raw.get("gameOrder", 2)
        if not isinstance(game_id, int) or not isinstance(game_order, int):
            return None
        fragments = raw.get("installedFragments", ["configuration", "main", "linux", "remastered"])
        if not isinstance(fragments, list) or not all(isinstance(item, str) for item in fragments):
            fragments = ["configuration", "main", "linux", "remastered"]
        record = {
            "name": release,
            "_schemaVersion": 1, "gameId": game_id, "gameName": "Retro", "gameOrder": game_order,
            "gameUid": "retro", "location": f"{SANDBOX_HOME}/{GAME_RELATIVE}",
            "installedFragments": fragments, "isInstalling": False, "isUpdating": False,
            "isRepairing": False, "isDirty": False,
            "repositoryVersion": repository_version, "version": version,
        }
        information, data_release = {"_schemaVersion": 1, "version": ""}, {"displayName": "Dofus Retro", "multiAccount": True}
        try:
            info = json.loads(_read(path.parent / "information.json"))
            if isinstance(info, dict) and isinstance(info.get("version"), str): information = info
            details = json.loads(_read(path.parent / "data/release.json"))
            if isinstance(details, dict): data_release = details
        except ProfileError:
            raise
        except (OSError, ValueError, TypeError):
            pass
        return ApplicationStore._public_release({
            "release": release, "record": record, "information": information, "data_release": data_release,
        })

    def _seed_repository_release(self, home: Path, data: dict[str, object] | None) -> None:
        """Seed the safe per-realm installation record without overwriting it."""
        if data is None:
            return
        envelope = data.get("repository_release")
        if not isinstance(envelope, dict):
            return
        release, record = envelope.get("release"), envelope.get("record")
        if (not isinstance(release, str) or release in ("", ".", "..") or len(release) > 64
                or any(char not in "abcdefghijklmnopqrstuvwxyz0123456789._-" for char in release)
                or not isinstance(record, dict) or record.get("gameUid") != "retro"):
            return
        target_root = home / RETRO_REPOSITORY_RELATIVE / release
        target = target_root / "release.json"
        with _directory(target_root, create=True):
            pass
        if target.is_symlink():
            raise ProfileError("profile launcher repository is unsafe")
        # Fill only missing public metadata; never replace launcher-owned data.
        public = self._public_release(envelope)
        information, details = target_root / "information.json", target_root / "data/release.json"
        # The seeded display data is only a placeholder. With a current version
        # beside it the launcher would keep the placeholder and not show the
        # game, so leave the version empty to make it download the real data.
        public["information"]["version"] = ""
        self._expire_placeholder(information, details, public["data_release"])
        files = {
            target: public["record"],
            information: public["information"],
            details: public["data_release"],
        }
        for output, contents in files.items():
            if output.exists() and output == target:
                try: existing = json.loads(_read(output))
                except (OSError, ValueError, TypeError): existing = None
                if (not isinstance(existing, dict) or existing.get("gameUid") != "retro" or existing.get("installedFragments")
                        or existing.get("isUpdating") or existing.get("isRepairing") or existing.get("isDirty")):
                    continue
            elif output.exists(): continue
            if not isinstance(contents, dict) or output.is_symlink(): continue
            _write_json(output, contents)
        assets_root = envelope.get("assets")
        expected = "retro-assets-" + str(data.get("snapshot")).removeprefix("retro-")
        if assets_root == expected and Path(expected).name == expected:
            for relative in RETRO_PUBLIC_ASSETS:
                self._copy_asset(self.games / assets_root / relative, target_root / relative, 0o600)

    @staticmethod
    def _expire_placeholder(information: Path, details: Path, placeholder: object) -> None:
        """Repair homes where an older release marked the placeholder current."""
        try:
            saved = json.loads(_read(information))
            if json.loads(_read(details)) != placeholder or not isinstance(saved, dict) or not saved.get("version"):
                return
        except ProfileError:
            raise
        except (OSError, ValueError, TypeError):
            return
        _write_json(information, {"_schemaVersion": 1, "version": ""})

    @staticmethod
    def _copy_asset(source: Path, target: Path, mode: int):
        try:
            stream = _regular(source)
        except FileNotFoundError:
            return
        with stream:
            try:
                with _publish(target, mode, replace=False) as output:
                    shutil.copyfileobj(stream, output)
            except FileExistsError:
                with _regular(target):
                    pass

    @staticmethod
    def _release_descriptor(snapshot: Path) -> dict[str, str] | None:
        """Return the non-secret release selector carried by the payload.

        Zaap writes ``.release.infos.json`` before deciding whether a populated
        Retro directory is installed.  That file is launcher state, so it does
        not belong in the shared snapshot.  The official payload's small
        ``main`` selector is enough to construct the same per-realm marker.
        """
        try:
            release = _read(snapshot / "main").decode("ascii").strip()
        except OSError:
            return None
        if release in (".", "..") or not release or len(release) > 64 or any(char not in "abcdefghijklmnopqrstuvwxyz0123456789._-" for char in release):
            return None
        return {"gameUid": "retro", "release": release}

    @staticmethod
    def _copy_reflink_or_copy(source: Path, destination: Path) -> bool:
        """Copy a regular payload file, preferring a filesystem CoW reflink.

        Reflinks retain per-realm write isolation while avoiding duplicated
        blocks on btrfs/XFS and other supporting filesystems.  A byte copy is
        the portable fallback; neither path ever links mutable files between
        realms.
        """
        # Linux's FICLONE ioctl.  Keep the numeric ABI local rather than adding
        # a dependency solely for an optional storage optimisation.
        ficlone = 0x40049409
        try:
            with _regular(source) as input_file, destination.open("xb") as output_file:
                mode = 0o600 | (os.fstat(input_file.fileno()).st_mode & 0o100)
                try:
                    fcntl.ioctl(output_file.fileno(), ficlone, input_file.fileno())
                    os.fchmod(output_file.fileno(), mode)
                    return True
                except OSError:
                    output_file.seek(0)
                    input_file.seek(0)
                    shutil.copyfileobj(input_file, output_file, length=1024 * 1024)
                    os.fchmod(output_file.fileno(), mode)
            return False
        except Exception:
            destination.unlink(missing_ok=True)
            raise

    @staticmethod
    def _private_game_is_usable(root: Path) -> bool:
        try:
            with _regular(root / "manifest.json"), _regular(root / "dofus1electron"):
                return True
        except FileNotFoundError:
            return False

    @_profile_errors
    @_serialize_copies
    def materialize_retro(self, home: Path) -> Path:
        """Create a writable, profile-private Retro view of the shared seed.

        The immutable store is deliberately not mounted over a realm HOME:
        Zaap needs to maintain a release marker and may update its own game
        files.  Each realm instead receives a private CoW/copy materialization
        containing only manifest-verified program bytes.  Account state and
        launcher state are never imported from another realm.
        """
        snapshot = self.game_root()
        if snapshot is None:
            raise ProfileError("no verified shared Dofus payload is available")
        current_data = self._current_data()
        if not current_data or current_data.get("snapshot") != snapshot.name:
            raise ProfileError("shared game changed during setup; retry launch")
        try:
            home_root = home
            with _directory(home):
                pass
        except OSError as exc:
            raise ProfileError("profile home is unavailable") from exc
        if home_root.is_symlink() or home_root.stat().st_mode & 0o022:
            raise ProfileError("profile home is unsafe")
        destination = home_root / GAME_RELATIVE
        parent = destination.parent
        with _directory(parent, create=True) as fd:
            os.fchmod(fd, 0o700)
        if destination.exists() or destination.is_symlink():
            if destination.is_symlink() or not destination.is_dir():
                raise ProfileError("profile game directory is unsafe")
            if self._private_game_is_usable(destination):
                _finish_view(destination)
                self._seed_repository_release(home_root, current_data)
                return destination
            # Runtime setup can leave an empty Retro directory before a shared
            # payload exists.  Remove only that empty shell; never overwrite
            # unknown user data or an incomplete installation.
            if any(destination.iterdir()):
                raise ProfileError("profile game directory is incomplete; repair it before launching")
            destination.rmdir()
        try:
            manifest_bytes = _read(snapshot / "manifest.json")
            manifest = json.loads(manifest_bytes)
        except (OSError, ValueError) as exc:
            raise ProfileError("verified shared Dofus manifest is invalid") from exc
        if not isinstance(manifest, dict):
            raise ProfileError("verified shared Dofus manifest is invalid")
        _admit_copy(parent, manifest, len(manifest_bytes))
        temporary = Path(tempfile.mkdtemp(prefix=".retro-view-", dir=parent))
        reflinked = 0
        copied = 0
        try:
            for raw, metadata in manifest.items():
                relative = Path(raw)
                if (not isinstance(raw, str) or relative.is_absolute() or ".." in relative.parts
                        or not isinstance(metadata, dict) or not isinstance(metadata.get("size"), int)):
                    raise ProfileError("verified shared Dofus manifest is unsafe")
                source = snapshot / relative
                target = temporary / relative
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                if self._copy_reflink_or_copy(source, target):
                    reflinked += 1
                else:
                    copied += 1
            (temporary / "manifest.json").write_bytes(manifest_bytes)
            descriptor = self._release_descriptor(snapshot)
            if descriptor is not None:
                (temporary / ".release.infos.json").write_text(
                    json.dumps(descriptor, separators=(",", ":")) + "\n", encoding="utf-8"
                )
                os.chmod(temporary / ".release.infos.json", 0o600)
            # Carry pending metadata through the directory rename for retry.
            _write_json(temporary / (GAME_VIEW_MARKER + ".pending"), {
                "snapshot": snapshot.name, "reflink_files": reflinked, "copied_files": copied,
            })
            os.replace(temporary, destination)
            _finish_view(destination)
            self._seed_repository_release(home_root, current_data)
            return destination
        except Exception:
            shutil.rmtree(temporary, ignore_errors=True)
            raise

    @_profile_errors
    @_serialize_copies
    def import_retro(self, home: Path) -> Path:
        """Promote a completed official Retro payload without importing state.

        The official manifest is a strict allow-list.  The importer does not
        copy auxiliary files (including migration/account metadata) merely
        because they happen to live beside the installed game.
        """
        try:
            home_root = home
            source = home / GAME_RELATIVE
            with _directory(source):
                pass
        except OSError as exc:
            raise ProfileError("official game directory is unavailable") from exc
        if not source.is_dir() or source.is_symlink() or not _inside(source, home_root):
            raise ProfileError("official game directory is unavailable")
        manifest = source / "manifest.json"
        try:
            manifest_bytes = _read(manifest)
            entries = json.loads(manifest_bytes)
        except (OSError, ValueError) as exc:
            raise ProfileError("official game manifest is invalid") from exc
        if not isinstance(entries, dict) or "dofus1electron" not in entries:
            raise ProfileError("official game manifest has no Dofus executable")
        with _directory(self.games, create=True) as fd:
            os.fchmod(fd, 0o700)
        digest = hashlib.sha256(manifest_bytes).hexdigest()
        snapshot = "retro-" + digest[:24]
        destination = self.games / snapshot
        with tempfile.TemporaryDirectory(prefix=".retro-", dir=self.games) as directory:
            staging = Path(directory)
            reuse = destination.exists()
            if reuse:
                with _directory(destination):
                    pass
            else:
                _admit_copy(staging, entries, len(manifest_bytes))
                (staging / "manifest.json").write_bytes(manifest_bytes)
                (staging / "manifest.json").chmod(0o444)
            for raw, metadata in entries.items():
                relative = Path(raw)
                if (not relative.parts or relative.is_absolute() or ".." in relative.parts
                        or not isinstance(metadata, dict) or not isinstance(metadata.get("size"), int)):
                    raise ProfileError("official game manifest contains an unsafe entry")
                with _regular(source / relative) as stream:
                    info = os.fstat(stream.fileno())
                    if info.st_size != metadata["size"]:
                        raise ProfileError("official game payload size does not match its manifest")
                    if raw == "dofus1electron":
                        if not info.st_mode & 0o111:
                            raise ProfileError("official Dofus executable is not executable")
                        if stream.read(4) != b"\x7fELF":
                            raise ProfileError("official Dofus executable is not a Linux ELF file")
                        stream.seek(0)
                    if not reuse:
                        target = staging / relative
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with target.open("xb") as output:
                            shutil.copyfileobj(stream, output)
                            if output.tell() != info.st_size:
                                raise ProfileError("payload changed during import")
                            os.fchmod(output.fileno(), 0o555 if info.st_mode & 0o111 else 0o444)
            if not reuse:
                for folder in staging.rglob("*"):
                    if folder.is_dir():
                        folder.chmod(0o555)
                os.replace(staging, destination)
        release = self._release_descriptor(destination)
        repository_release = self._repository_release(home_root, release["release"]) if release else None
        assets_name = f"retro-assets-{snapshot.removeprefix('retro-')}"
        assets_target = self.games / assets_name
        with _directory(assets_target, create=True):
            pass
        for relative in RETRO_PUBLIC_ASSETS:
            source_asset = home_root / RETRO_REPOSITORY_RELATIVE / (release["release"] if release else "main") / relative
            self._copy_asset(source_asset, assets_target / relative, 0o444)
        if repository_release is not None:
            repository_release["assets"] = assets_name
        self._write_current(snapshot, digest, repository_release)
        return destination
