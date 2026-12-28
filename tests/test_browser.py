from pathlib import Path
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from appsbx import browser
from appsbx.elf import _browser_modules, _stage_resource_tree, _write_login_handler, _write_private_xdg_open
from appsbx.runtime import _runtime_mount_args


class BrowserTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def _browser(self, name, family):
        root = self.root / name
        root.mkdir()
        executable = root / name
        executable.write_bytes(b"program")
        executable.chmod(0o755)
        return browser.Browser(name, family, root, executable)

    def _select(self, entry, installed):
        found = lambda name, family, _paths: self.items[name] if name in installed else None
        self.items = {name: browser.Browser(name, family, Path("/x"), Path("/x/y"))
                      for name, family, _entries, _paths in browser.CATALOG}
        with patch.object(browser, "default_desktop_entry", return_value=entry), \
                patch.object(browser, "_installed", found):
            chosen, note = browser.select_browser()
        return chosen.name, note

    def test_default_browser_is_preferred(self):
        everything = {item[0] for item in browser.CATALOG}
        for entry, name in (("firefox_firefox.desktop", "firefox"), ("firefox-esr.desktop", "firefox-esr"),
                            ("google-chrome.desktop", "chrome"), ("chromium_chromium.desktop", "chromium"),
                            ("brave-browser.desktop", "brave"), ("microsoft-edge.desktop", "edge"),
                            ("vivaldi-stable.desktop", "vivaldi")):
            self.assertEqual(self._select(entry, everything), (name, None))

    def test_unsupported_default_falls_back_with_a_note(self):
        name, note = self._select("org.mozilla.firefox.desktop", {"brave"})
        self.assertEqual(name, "brave")
        self.assertIn("org.mozilla.firefox.desktop", note)
        with self.assertRaisesRegex(browser.BrowserError, "install"):
            self._select("", set())

    def test_only_administrator_owned_browsers_are_accepted(self):
        item = self._browser("firefox", "firefox")
        with patch.object(browser, "_trusted", return_value=True):
            self.assertIsNotNone(browser._installed("firefox", "firefox", (str(item.executable),)))
        if os.getuid():
            self.assertIsNone(browser._installed("firefox", "firefox", (str(item.executable),)))

    def test_update_changes_cache_key_and_profiles_are_separate(self):
        item = self._browser("firefox", "firefox")
        before = item.cache_key
        item.executable.write_bytes(b"newer program")
        self.assertNotEqual(item.cache_key, before)
        self.assertEqual(self._browser("chrome", "chromium").profile_directory, "appsbx-url-browser")
        self.assertEqual(item.profile_directory, "appsbx-url-browser-firefox")

    def test_firefox_links_use_a_private_bus_and_valid_shell(self):
        item = self._browser("firefox", "firefox")
        helper = _write_private_xdg_open(self.root / "bundle", item, launcher2=True)
        subprocess.run(["/bin/sh", "-n", str(helper)], check=True)
        body = helper.read_text()
        self.assertIn("unix:path=/run/appsbx/browser-bus", body)
        self.assertIn('--new-tab "$url"', body)
        self.assertNotIn("--user-data-dir", body)
        _write_login_handler(self.root / "bundle")
        entry = self.root / "bundle/usr/share/applications/appsbx-login.desktop"
        self.assertIn("Exec=/usr/bin/xdg-open %u", entry.read_text())

    def test_firefox_library_list_cannot_leave_the_program(self):
        item = self._browser("firefox", "firefox")
        (item.root / "libxul.so").touch()
        listing = item.root / "dependentlibs.list"
        listing.write_text("libxul.so\n")
        self.assertEqual(_browser_modules(item), [item.executable, item.root / "libxul.so"])
        listing.write_text("../libxul.so\n")
        with self.assertRaisesRegex(ValueError, "invalid"):
            _browser_modules(item)

    def test_links_leaving_the_program_are_omitted(self):
        item = self._browser("chromium", "chromium")
        (item.root / "settings").symlink_to("/etc/passwd")
        (item.root / "inside").symlink_to("chromium")
        with self.assertRaises(ValueError):
            _stage_resource_tree(item.root, self.root / "strict", (item.root,))
        _stage_resource_tree(item.root, self.root / "bundle", (item.root,), drop_external_links=True)
        staged = self.root / "bundle" / item.root.relative_to("/")
        self.assertFalse((staged / "settings").is_symlink())
        self.assertTrue((staged / "inside").is_symlink())

    def test_browser_trees_are_mounted_without_replacing_the_application(self):
        for name in ("opt/app", "opt/brave.com", "snap/firefox"):
            (self.root / name).mkdir(parents=True)
        args = _runtime_mount_args(self.root)
        self.assertIn("/opt/brave.com", args)
        self.assertIn("/snap", args)
        self.assertNotIn("/opt/app", args)
        self.assertNotIn("/opt", args)


if __name__ == "__main__":
    unittest.main()
