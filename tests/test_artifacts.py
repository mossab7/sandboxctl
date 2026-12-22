from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import tempfile
import unittest

from appsbx.artifacts import ArtifactStore
from appsbx.elf import prepare_runtime_bundle
from appsbx.syscall_guard import GUARD_NAME


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = ArtifactStore(self.root / "objects")

    def test_private_store_and_concurrent_publication(self):
        binary = Path("/usr/bin/true")
        def copy(n):
            return self.store.stage(binary, self.root / str(n))
        with ThreadPoolExecutor(4) as pool:
            files = list(pool.map(copy, range(12)))
        for path in files:
            self.assertTrue(path.samefile(files[0]))
            self.assertFalse(binary.samefile(path))
            self.assertEqual(binary.read_bytes(), path.read_bytes())
            self.assertFalse(path.stat().st_mode & 0o222)
        first = next(self.store.root.iterdir())
        first.chmod(0o644)
        with self.assertRaises(ValueError):
            copy(20)
        self.store.root.chmod(0o755)
        with self.assertRaises(ValueError):
            ArtifactStore(self.store.root)

    def test_writable_inputs_are_not_shared(self):
        source = self.root / "mutable"
        source.write_text("private")
        source.chmod(0o666)
        a = self.store.stage(source, self.root / "a")
        b = self.store.stage(source, self.root / "b")
        self.assertFalse(a.samefile(b))
        self.assertFalse(list(self.store.root.iterdir()))

    def test_independent_bundles_reuse_only_system_files(self):
        app = self.root / "payload"
        app.mkdir()
        shutil.copy("/usr/bin/true", app / "program")
        def prepare(name, capacity):
            return prepare_runtime_bundle(app, ["/opt/app/program"], self.root / name,
                                          synthetic_disk_mb=capacity, artifact_store=self.store.root).root
        first = prepare("first", 80000)
        second = prepare("second", 100000)
        self.assertNotEqual(first, second)
        self.assertFalse((first / "usr/bin/df").samefile(second / "usr/bin/df"))
        self.assertNotEqual((first / "usr/bin/df").read_bytes(), (second / "usr/bin/df").read_bytes())
        self.assertTrue(any(file.is_file() and not file.is_symlink() and file.samefile(
            second / file.relative_to(first)) for file in first.rglob("*.so*")))
        for bundle in (first, second):
            self.assertTrue((bundle / "usr/lib/appsbx" / GUARD_NAME).is_file())
            self.assertFalse((bundle / "opt/app/program").exists())
        self.assertEqual(first, prepare("first", 80000))

    def test_rejects_asset_links_outside_allowed_tree(self):
        from appsbx.elf import ELFError, _stage_resource_tree
        assets = self.root / "assets"
        assets.mkdir()
        (assets / "theme").symlink_to("/etc/passwd")
        with self.assertRaisesRegex(ELFError, "leaves approved roots"):
            _stage_resource_tree(assets, self.root / "bundle", (assets,), store=self.store)

    def test_cache_rejects_symlink_and_existing_destination(self):
        target = self.root / "target"
        target.write_text("must remain intact")
        link = self.root / "dest"
        link.symlink_to(target)
        with self.assertRaises(FileExistsError):
            self.store.stage(Path("/usr/bin/true"), link)
        self.assertEqual(target.read_text(), "must remain intact")
        copy = self.store.stage(Path("/usr/bin/true"), self.root / "first")
        obj = next(self.store.root.iterdir())
        obj.unlink()
        obj.symlink_to(copy)
        with self.assertRaises(ValueError):
            self.store.stage(Path("/usr/bin/true"), self.root / "second")

    def test_prune_only_unused_dependency_copies(self):
        bundle = self.root / "live"
        self.store.stage(Path("/usr/bin/true"), bundle)
        fake = self.store.root / ("a" * 64)
        fake.symlink_to(bundle)
        self.assertEqual(self.store.prune(apply=True)["removed"], 0)
        self.assertTrue(bundle.is_file())
        bundle.unlink()
        self.assertEqual(self.store.prune()["unused"], 1)
        self.assertEqual(self.store.prune(apply=True)["removed"], 1)
        self.assertTrue(fake.is_symlink())
        self.assertEqual(self.store.prune()["objects"], 0)
