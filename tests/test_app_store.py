from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from appsbx.rootfs import AppImageInfo

from appsbx.app_store import ApplicationStore, OFFICIAL_LAUNCHER_URL, update_home_paths
from appsbx.profile import ProfileError


class ApplicationStoreTests(unittest.TestCase):
    def test_launcher_v2_stages_private_compatible_entrypoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "app"
            source.mkdir()
            binary = source / "ankama-launcher-2"
            binary.write_bytes(b"launcher")
            binary.chmod(0o755)
            store = ApplicationStore(root / "state")
            staged = store.stage_launcher(source)
            self.assertEqual(store.launcher_root(), staged)
            self.assertTrue((staged / "zaap").samefile(staged / binary.name))
            self.assertFalse((staged / "zaap").samefile(binary))
            self.assertFalse((source / "zaap").exists())

    def test_launcher_v2_keeps_private_update_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "download.AppImage"
            source.write_bytes(b"original")
            store = ApplicationStore(root / "state")

            def extract(image, destination):
                self.assertNotEqual(image, source)
                destination.mkdir()
                (destination / "ankama-launcher-2").touch(mode=0o755)
                return AppImageInfo(8, "a" * 64, 0)

            with patch("appsbx.app_store.extract_appimage", side_effect=extract):
                staged = store.stage_launcher(source)
            source.write_bytes(b"changed")
            self.assertEqual((staged / "Launcher.AppImage").read_bytes(), b"original")
            self.assertEqual(store.launcher_root(), staged)

    def test_launcher_v2_rejects_linked_entrypoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "app"
            source.mkdir()
            binary = source / "other"
            binary.touch(mode=0o755)
            (source / "ankama-launcher-2").symlink_to("other")
            with self.assertRaises(ProfileError):
                ApplicationStore(root / "state").stage_launcher(source)

    def test_storage_admission_and_interrupted_copy(self):
        import errno
        from types import SimpleNamespace
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ApplicationStore(root / "state")
            self._game(root / "source")
            empty = SimpleNamespace(f_frsize=4096, f_bavail=0, f_files=1, f_favail=0)
            with patch("os.fstatvfs", return_value=empty), self.assertRaisesRegex(ProfileError, "storage"):
                store.import_retro(root / "source")
            self.assertIsNone(store.game_root())
            snapshot = store.import_retro(root / "source")
            home = root / "other"
            home.mkdir(mode=0o700)
            with patch("os.fstatvfs", return_value=empty), self.assertRaisesRegex(ProfileError, "storage"):
                store.materialize_retro(home)
            with patch.object(store, "_copy_reflink_or_copy", side_effect=OSError(errno.ENOSPC, "full")):
                with self.assertRaisesRegex(ProfileError, "full"):
                    store.materialize_retro(home)
            self.assertEqual(store.game_root(), snapshot)
            self.assertFalse((home / ".config/Ankama/Retro").exists())
            self.assertFalse(list(home.rglob(".retro-view-*")))
            self.assertTrue(store.materialize_retro(home).is_dir())

    def test_auxiliary_metadata_excludes_private_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "source"
            self._game(home)
            repo = Path(".config/zaap/repositories/production/retro/main")
            files = ["information.json", "data/release.json", "release.json"]
            for name in files:
                path = home / repo / name
                data = json.loads(path.read_text())
                data["private"] = "fixture-secret"
                if name == "release.json":
                    data["id"] = {"token": "fixture-secret"}
                path.write_text(json.dumps(data))
            store = ApplicationStore(root / "state")
            store.import_retro(home)
            other = root / "other"
            other.mkdir(mode=0o700)
            store.materialize_retro(other)
            for path in [store.current, *(other / repo / name for name in files)]:
                self.assertNotIn("fixture-secret", path.read_text())

    def test_existing_private_view_rejects_linked_executable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._game(root / "source")
            store = ApplicationStore(root / "state")
            store.import_retro(root / "source")
            home = root / "home"
            home.mkdir(mode=0o700)
            executable = store.materialize_retro(home) / "dofus1electron"
            executable.unlink()
            executable.symlink_to(root / "source/.config/Ankama/Retro/dofus1electron")
            with self.assertRaises(ProfileError):
                store.materialize_retro(home)

    def test_missing_payload_reports_profile_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            game = self._game(root / "home")
            store = ApplicationStore(root / "state")
            (game / "resources.pak").unlink()
            with self.assertRaisesRegex(ProfileError, "resources.pak"):
                store.import_retro(root / "home")
            self.assertIsNone(store.game_root())

    def test_view_publication_recovery(self):
        from unittest.mock import patch
        from appsbx.app_store import GAME_VIEW_MARKER

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._game(root / "source")
            store = ApplicationStore(root / "state")
            snapshot = store.import_retro(root / "source")
            home = root / "home"
            home.mkdir(mode=0o700)
            view = home / ".config/Ankama/Retro"
            marker = view.parent / GAME_VIEW_MARKER
            replace = os.replace

            def interrupt(src, dst, **kwargs):
                if Path(dst).name == "Retro":
                    raise OSError("interrupted install")
                replace(src, dst, **kwargs)

            with patch("os.replace", interrupt), self.assertRaises((OSError, ProfileError)):
                store.materialize_retro(home)
            self.assertFalse(marker.exists())
            self.assertFalse(view.exists())

            def interrupt_marker(src, dst, **kwargs):
                if Path(dst).name == GAME_VIEW_MARKER:
                    raise OSError("interrupted marker")
                replace(src, dst, **kwargs)

            with patch("os.replace", interrupt_marker), self.assertRaises((OSError, ProfileError)):
                store.materialize_retro(home)
            self.assertTrue(view.exists())
            self.assertFalse(marker.exists())
            store.materialize_retro(home)
            self.assertEqual(json.loads(marker.read_text())["snapshot"], snapshot.name)

    def test_import_copies_validated_descriptor(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            game = self._game(root / "home")
            payload = game / "resources.pak"
            original = os.fstat

            def replace_after_stat(fd):
                result = original(fd)
                if not payload.is_symlink() and result.st_ino == payload.stat().st_ino:
                    payload.unlink()
                    payload.symlink_to(game / "migration.launcher.json")
                return result

            with patch("os.fstat", replace_after_stat):
                snapshot = ApplicationStore(root / "state").import_retro(root / "home")
            self.assertTrue(payload.is_symlink())
            self.assertEqual((snapshot / payload.name).read_bytes(), b"content")

    def test_no_linked_imports(self):
        for kind in ("asset", "parent", "payload", "manifest"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                home = root / "home"
                game = self._game(home)
                data = home / ".config/zaap/repositories/production/retro/main/data"
                if kind == "asset":
                    (data / "icon.png").symlink_to(game / "resources.pak")
                else:
                    path = {"parent": data, "payload": game / "resources.pak",
                            "manifest": game / "manifest.json"}[kind]
                    path.symlink_to(path.rename(path.with_name("original")))
                store = ApplicationStore(root / "state")
                with self.assertRaises(ProfileError):
                    store.import_retro(home)
                self.assertIsNone(store.game_root())

    def _game(self, home: Path) -> Path:
        root = home / ".config/Ankama/Retro"
        root.mkdir(parents=True)
        executable = root / "dofus1electron"
        executable.write_bytes(b"\x7fELF" + b"official game")
        executable.chmod(0o755)
        data = root / "resources.pak"
        data.write_bytes(b"content")
        release = root / "main"
        release.write_text("main\n", encoding="ascii")
        manifest = {
            "dofus1electron": {"size": executable.stat().st_size},
            "resources.pak": {"size": data.stat().st_size},
            "main": {"size": release.stat().st_size},
        }
        (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        # This resembles launcher-local state and must not be imported.
        (root / "migration.launcher.json").write_text('{"launcher":1}', encoding="utf-8")
        repository = home / ".config/zaap/repositories/production/retro/main"
        repository.mkdir(parents=True)
        (repository / "release.json").write_text(json.dumps({
            "_schemaVersion": 1, "gameId": 101, "gameName": "Retro", "gameOrder": 2,
            "gameUid": "retro", "location": "/home/source/.config/Ankama/Retro",
            "isInstalling": False, "repositoryVersion": "6.0_1.49.9.5673.465-64394b4",
            "version": "6.0_1.49.9.5673.465-64394b4", "accountToken": "must-not-cross-realms",
        }), encoding="utf-8")
        (repository / "information.json").write_text('{"_schemaVersion":1,"version":"hash"}', encoding="utf-8")
        (repository / "data").mkdir()
        (repository / "data" / "release.json").write_text('{"displayName":"Dofus Retro","multiAccount":true}', encoding="utf-8")
        return root

    def test_import_is_immutable_and_excludes_unlisted_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = self._game(root / "private-home")
            store = ApplicationStore(root / "state")
            imported = store.import_retro(root / "private-home")
            self.assertEqual(store.game_root(), imported)
            self.assertTrue((imported / "dofus1electron").is_file())
            self.assertFalse((imported / "migration.launcher.json").exists())
            self.assertFalse((imported / ".release.infos.json").exists())
            self.assertFalse(imported.stat().st_mode & 0o022)
            self.assertEqual((imported / "resources.pak").read_bytes(), b"content")
            self.assertEqual(imported, store.import_retro(root / "private-home"))

    def test_materialized_game_is_private_writable_and_has_release_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ApplicationStore(root / "state")
            # Keep the fixture construction explicit: the managed seed is
            # populated from one realm, while the second receives no files
            # except the approved manifest payload and release selector.
            self._game(root / "source-home")
            shared = store.import_retro(root / "source-home")
            second_home = root / "second-home"
            second_home.mkdir(mode=0o700)
            view = store.materialize_retro(second_home)
            self.assertTrue((view / "dofus1electron").is_file())
            self.assertEqual(
                json.loads((view / ".release.infos.json").read_text(encoding="utf-8")),
                {"gameUid": "retro", "release": "main"},
            )
            self.assertFalse((view / "migration.launcher.json").exists())
            self.assertNotEqual(view.resolve(), shared.resolve())
            self.assertTrue(os.access(view, os.W_OK))
            # The second materialization is idempotent and does not replace
            # data that Zaap has created inside its own private view.
            marker = view / "zaap-private-state"
            marker.write_text("realm-only", encoding="ascii")
            self.assertEqual(store.materialize_retro(second_home), view)
            self.assertEqual(marker.read_text(encoding="ascii"), "realm-only")

    def test_materialization_seeds_only_public_retro_install_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ApplicationStore(root / "state")
            self._game(root / "source-home")
            store.import_retro(root / "source-home")
            second = root / "second-home"
            second.mkdir(mode=0o700)
            store.materialize_retro(second)
            record_path = second / ".config/zaap/repositories/production/retro/main/release.json"
            record = json.loads(record_path.read_text(encoding="utf-8"))
            self.assertEqual(record["location"], "/home/tmp/.config/Ankama/Retro")
            self.assertEqual(record["gameUid"], "retro")
            self.assertNotIn("accountToken", record)
            self.assertTrue((second / ".config/zaap/repositories/production/retro/main/information.json").is_file())
            self.assertTrue((second / ".config/zaap/repositories/production/retro/main/data/release.json").is_file())
            self.assertFalse((second / ".config/zaap/Settings").exists())
            record_path.write_text('{"launcher":"owns-this"}', encoding="utf-8")
            store.materialize_retro(second)
            self.assertEqual(json.loads(record_path.read_text(encoding="utf-8")), {"launcher": "owns-this"})

    def test_launcher_downloads_display_data_instead_of_keeping_the_placeholder(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ApplicationStore(root / "state")
            self._game(root / "source-home")
            store.import_retro(root / "source-home")
            home = root / "home"
            home.mkdir(mode=0o700)
            store.materialize_retro(home)
            folder = home / ".config/zaap/repositories/production/retro/main"
            information = folder / "information.json"
            version = lambda: json.loads(information.read_text(encoding="utf-8"))["version"]
            self.assertEqual(version(), "")
            # Older releases marked the placeholder as current. Repair it.
            information.write_text('{"_schemaVersion":1,"version":"hash"}', encoding="utf-8")
            store.materialize_retro(home)
            self.assertEqual(version(), "")
            # Data that the launcher downloaded is never touched.
            information.write_text('{"_schemaVersion":1,"version":"hash"}', encoding="utf-8")
            (folder / "data/release.json").write_text('{"displayName":"Dofus Retro","style":{}}', encoding="utf-8")
            store.materialize_retro(home)
            self.assertEqual(version(), "hash")

    def test_existing_homes_move_to_the_current_sandbox_home(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ApplicationStore(root / "state")
            self._game(root / "source-home")
            store.import_retro(root / "source-home")
            # A shared record saved by an older release has the old location.
            store.current.write_text(store.current.read_text().replace("/home/tmp/", "/home/appsbx/"))
            home = root / "home"
            home.mkdir(mode=0o700)
            store.materialize_retro(home)
            record = home / ".config/zaap/repositories/production/retro/main/release.json"
            self.assertEqual(json.loads(record.read_text())["location"], "/home/tmp/.config/Ankama/Retro")
            record.write_text('{"location":"/home/appsbx/.config/Ankama/Retro","mine":1}')
            outside = root / "outside.txt"
            outside.write_text("/home/appsbx/x")
            (home / ".pki/nssdb").mkdir(parents=True)
            (home / ".pki/nssdb/pkcs11.txt").symlink_to(outside)
            self.assertEqual(update_home_paths(home), 1)
            self.assertEqual(json.loads(record.read_text()), {"location": "/home/tmp/.config/Ankama/Retro", "mine": 1})
            self.assertEqual(outside.read_text(), "/home/appsbx/x")
            self.assertEqual(update_home_paths(home), 0)

    def test_import_rejects_manifest_escape_or_missing_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "private-home"
            root = self._game(home)
            (root / "manifest.json").write_text(json.dumps({
                "dofus1electron": {"size": (root / "dofus1electron").stat().st_size},
                "../escape": {"size": 1},
            }), encoding="utf-8")
            with self.assertRaisesRegex(ProfileError, "unsafe entry"):
                ApplicationStore(Path(directory) / "state").import_retro(home)

    def test_import_rejects_incomplete_non_elf_game_executable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = root / "private-home"
            game = self._game(home)
            executable = game / "dofus1electron"
            executable.write_bytes(b"\0" * 4096)
            manifest = json.loads((game / "manifest.json").read_text(encoding="utf-8"))
            manifest["dofus1electron"]["size"] = executable.stat().st_size
            (game / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ProfileError, "not a Linux ELF"):
                ApplicationStore(root / "state").import_retro(home)

    def test_missing_first_run_game_directory_is_a_recoverable_absence(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "private-home"
            home.mkdir()
            with self.assertRaisesRegex(ProfileError, "game directory is unavailable"):
                ApplicationStore(Path(directory) / "state").import_retro(home)

    def test_staged_appdir_is_managed_and_source_is_not_used(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "official.AppDir"
            source.mkdir()
            executable = source / "zaap"
            executable.write_bytes(b"\x7fELF official launcher")
            executable.chmod(0o755)
            (source / "resources").mkdir()
            (source / "resources" / "app.asar").write_text("launcher", encoding="utf-8")
            store = ApplicationStore(root / "state")
            staged = store.stage_launcher(source)
            self.assertEqual(store.launcher_root(), staged)
            self.assertNotEqual(staged, source)
            self.assertFalse(staged.stat().st_mode & 0o022)
            executable.write_bytes(b"changed outside store")
            self.assertEqual((store.launcher_root() / "zaap").read_bytes(), b"\x7fELF official launcher")

    def test_group_writable_appdir_is_usable_after_staging(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source"
            source.mkdir()
            source.chmod(0o775)
            (source / "zaap").write_bytes(b"\x7fELFlauncher")
            (source / "zaap").chmod(0o775)
            store = ApplicationStore(Path(directory) / "state")
            staged = store.stage_launcher(source)
            self.assertEqual(store.launcher_root(), staged)
            # Selecting it again repairs a copy staged by an older release.
            staged.chmod(0o775)
            self.assertIsNone(store.launcher_root())
            store.stage_launcher(source)
            self.assertEqual(store.launcher_root(), staged)

    def test_staging_rejects_external_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "official.AppDir"
            source.mkdir()
            (source / "zaap").write_bytes(b"launcher")
            (source / "zaap").chmod(0o755)
            (source / "outside").symlink_to("/etc/passwd")
            with self.assertRaisesRegex(ProfileError, "outside"):
                ApplicationStore(root / "state").stage_launcher(source)

    def test_official_download_policy_rejects_insecure_and_foreign_urls(self):
        with self.assertRaisesRegex(ProfileError, "HTTPS"):
            ApplicationStore._validate_official_url("http://download.ankama.com/launcher")
        with self.assertRaisesRegex(ProfileError, "Ankama-controlled"):
            ApplicationStore._validate_official_url("https://example.invalid/launcher")
        ApplicationStore._validate_official_url("https://download.ankama.com/launcher/full/linux/x64")
        ApplicationStore._validate_official_url(OFFICIAL_LAUNCHER_URL)


if __name__ == "__main__":
    unittest.main()
