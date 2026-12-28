"""Choose the browser that is copied into a sandbox to open web links.

The host's default browser is preferred. Only its root-owned program files are
staged. The host profile, cookies, passwords and extensions are never read.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
import subprocess


class BrowserError(ValueError):
    """No installed browser can be staged privately."""


@dataclass(frozen=True)
class Browser:
    name: str
    family: str  # "chromium" or "firefox": selects the command-line options.
    root: Path
    executable: Path

    @property
    def cache_key(self) -> str:
        """Change after a browser update, so links never use a stale copy."""
        info = self.executable.stat()
        value = f"{self.executable}:{info.st_size}:{info.st_mtime_ns}"
        return f"{self.name}-{hashlib.sha256(value.encode()).hexdigest()[:12]}"

    @property
    def profile_directory(self) -> str:
        # Chrome keeps its original name so existing sandboxes stay signed in.
        # Browsers must not open each other's profiles.
        return "appsbx-url-browser" + ("" if self.name == "chrome" else f"-{self.name}")


# name, family, desktop entry prefixes, possible executables. The entry order
# is the fallback order. The program tree is the executable's own directory.
CATALOG = (
    ("chrome", "chromium", ("google-chrome",), ("/opt/google/chrome/chrome",)),
    ("chromium", "chromium", ("chromium",), (
        "/usr/lib/chromium/chromium", "/usr/lib64/chromium-browser/chromium-browser",
        "/usr/lib64/chromium/chromium",
        "/snap/chromium/current/usr/lib/chromium-browser/chrome")),
    ("brave", "chromium", ("brave",), (
        "/opt/brave.com/brave/brave", "/snap/brave/current/opt/brave.com/brave/brave")),
    ("edge", "chromium", ("microsoft-edge",), ("/opt/microsoft/msedge/msedge",)),
    ("vivaldi", "chromium", ("vivaldi",), ("/opt/vivaldi/vivaldi-bin",)),
    ("firefox-esr", "firefox", ("firefox-esr",), ("/usr/lib/firefox-esr/firefox-esr",)),
    ("firefox", "firefox", ("firefox",), (
        "/usr/lib/firefox/firefox", "/usr/lib64/firefox/firefox", "/opt/firefox/firefox",
        "/snap/firefox/current/usr/lib/firefox/firefox")),
)
SUPPORTED = "Chrome, Chromium, Brave, Edge, Vivaldi or Firefox (system package or Snap)"


def _trusted(path: Path) -> bool:
    """Accept only files that an administrator installed."""
    info = path.stat()
    return info.st_uid == 0 and not info.st_mode & 0o022


def _installed(name: str, family: str, candidates: tuple[str, ...]) -> Browser | None:
    for candidate in candidates:
        try:
            # A Snap's "current" link resolves to its exact revision.
            executable = Path(candidate).resolve(strict=True)
            if (executable.is_file() and os.access(executable, os.X_OK)
                    and executable.name == Path(candidate).name
                    and _trusted(executable) and _trusted(executable.parent)):
                return Browser(name, family, executable.parent, executable)
        except OSError:
            continue
    return None


def default_desktop_entry() -> str:
    """Return the desktop entry that handles https links, or an empty string."""
    tool = shutil.which("xdg-mime")
    if tool is None:
        return ""
    try:
        result = subprocess.run([tool, "query", "default", "x-scheme-handler/https"],
                                capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip()


def select_browser() -> tuple[Browser, str | None]:
    """Return the browser to stage, and a note if it is not the default one."""
    entry = default_desktop_entry()
    preferred = next((item for item in CATALOG if entry.startswith(item[2])), None)
    if preferred is not None:
        browser = _installed(preferred[0], preferred[1], preferred[3])
        if browser is not None:
            return browser, None
    for name, family, _entries, candidates in CATALOG:
        browser = _installed(name, family, candidates)
        if browser is not None:
            reason = f"default browser {entry} cannot be used in a sandbox" if entry else "no default browser found"
            return browser, f"{reason}; using {name}"
    raise BrowserError(f"no supported browser is installed for sandbox links; install {SUPPORTED}, "
                       "or use --url-broker off")
