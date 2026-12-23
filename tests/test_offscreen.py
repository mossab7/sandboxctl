"""Render-only namespace policy tests. No VM package or display required."""
from pathlib import Path
import os
import shutil
import tempfile
import unittest

from appsbx.elf import ELFError, prepare_runtime_bundle
from appsbx.gpu import detect_hardware_gpu
from appsbx.identity import ensure_identity
from appsbx.profile import load_profile
from appsbx.runtime import prepare_plan


class OffscreenTests(unittest.TestCase):
    def test_reject_incompatible_backends(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            profile = load_profile(Path(__file__).parents[1] / "profiles/example.toml")
            identity = ensure_identity(profile, folder / "state")
            with self.assertRaisesRegex(ELFError, "render node"):
                prepare_runtime_bundle(folder, [], folder, "egl")
            with self.assertRaisesRegex(ELFError, "visible"):
                prepare_runtime_bundle(folder, [], folder, "egl", url_broker=True)
            for network, gpu in [("real", "hardware"), ("stub", "software")]:
                with self.assertRaisesRegex(ValueError, "offscreen EGL"):
                    prepare_plan(profile, identity, folder, [], network,
                                 display_backend="egl", gpu_mode=gpu)

    @unittest.skipUnless(any(Path("/dev/dri").glob("renderD*")), "no render device")
    def test_no_desktop_access_or_display_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            app = folder / "app"
            app.mkdir()
            shutil.copy2("/bin/true", app / "test")
            profile = load_profile(Path(__file__).parents[1] / "profiles/example.toml")
            identity = ensure_identity(profile, folder / "state")
            gpu = detect_hardware_gpu()
            command = ["/opt/app/test"]
            bundle = prepare_runtime_bundle(app, command, identity.state_dir, "egl", gpu_info=gpu)
            for asset in ("usr/share/icons", "usr/share/X11", "usr/share/fonts", "usr/bin/Xvfb"):
                self.assertFalse((bundle.root / asset).exists())
            plan = prepare_plan(profile, identity, app, command, "stub", bundle, "egl",
                                gpu_mode="hardware", gpu_info=gpu)
            self.assertIn("--unshare-net", plan.argv)
            self.assertEqual(plan.argv.count("--dev-bind"), 1)
            self.assertIn(str(gpu.render_node), plan.argv)
            for key in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "/dev/dri/card0"):
                self.assertNotIn(key, plan.argv)
            self.assertEqual(plan.argv[-1], command[0])

    @unittest.skipUnless(os.environ.get("APPSBX_TEST_GLX") == "1",
                         "requires an authorized hardware X11 display")
    def test_hardware_glx_with_primary_opens_denied(self):
        from appsbx.diagnostic import main
        self.assertEqual(main(["--graphics", "glx"]), 0)
