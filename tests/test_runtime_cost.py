from pathlib import Path
import hashlib
import shutil
import tempfile
import unittest
from unittest.mock import patch

from appsbx import elf


class RuntimeCostTests(unittest.TestCase):
    def test_streaming_keys_keep_existing_cache_format(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "payload"
            for n in (0, 1, 262144, 262145, 1000000):
                data = b"A" * n
                file.write_bytes(data)
                with patch.object(Path, "read_bytes", side_effect=AssertionError):
                    self.assertEqual(elf._bundle_key(file), hashlib.sha256(data).hexdigest()[:20])

    def test_same_size_change_invalidates_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder) / "app"
            app.mkdir()
            payload = app / "work"
            shutil.copy2("/bin/true", payload)
            state = Path(folder) / "state"
            def prepare():
                return elf.prepare_runtime_bundle(app, ["/opt/app/work"], state).root
            with payload.open("ab") as stream:
                stream.write(b"x")
            first = prepare()
            self.assertEqual(first, prepare())
            with payload.open("r+b") as stream:
                stream.seek(-1, 2)
                stream.write(b"y")
            self.assertNotEqual(first, prepare())

    def test_software_renderer_cannot_change_hardware_policy(self):
        with self.assertRaisesRegex(elf.ELFError, "Xvfb"):
            elf.prepare_runtime_bundle(Path("."), [], Path("."), "egl", software_glx=True)

    @unittest.skipUnless(shutil.which("Xvfb") and Path("/usr/include/GL/glx.h").is_file()
                         and Path("/usr/include/gbm.h").is_file()
                         and elf._find_system_library("dri/swrast_dri.so"), "requires Mesa and Xvfb")
    def test_private_glx_pixels_without_gpu(self):
        from appsbx.diagnostic import main
        with patch("appsbx.diagnostic.detect_hardware_gpu", side_effect=AssertionError), \
             patch("appsbx.diagnostic.detect_host_display", side_effect=AssertionError):
            self.assertEqual(main(["--graphics", "xvfb-glx"]), 0)
