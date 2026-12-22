from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from appsbx.gpu import detect_hardware_gpu, gpu_cache_key, GpuError
from appsbx.hardware import generate_hardware
from appsbx.profile import load_profile
from appsbx.resources import Limits, resource_plan
from appsbx.runtime import LaunchPlan, _execution_command


class ResourceTests(unittest.TestCase):
    def test_opt_in_limits(self):
        plan = LaunchPlan(["bwrap", "--", "true"], (), {}, "stub")
        self.assertEqual(_execution_command(plan), plan.argv)
        plan.limits = Limits(75, 256, 64)
        cmd = _execution_command(plan)
        self.assertIn("--property=CPUQuota=75%", cmd)
        self.assertIn("--property=TasksMax=64", cmd)
        self.assertIn("--property=MemoryMax=256M", cmd)
        self.assertEqual(cmd[-3:], plan.argv)
        plan.network_mode = "real"
        with self.assertRaisesRegex(ValueError, "prepared network plan"):
            _execution_command(plan)
        for args in [(0,), (-1,), (True,), (100, 1), (100, 256, -1)]:
            with self.assertRaises(ValueError):
                Limits(*args)

    def test_verify_all_requested_limits(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            limits = Limits(75, 256, 64)
            values = {"cpu.max": "75000 100000", "memory.max": str(256 * 1048576), "pids.max": "64"}
            for key, value in values.items():
                (path / key).write_text(value)
            limits.verify(path)
            for key, value in values.items():
                (path / key).write_text("max 100000" if key == "cpu.max" else "max")
                with self.assertRaises(ValueError):
                    limits.verify(path)
                (path / key).write_text(value)

    def test_plan_uses_catalog_without_turning_sizes_into_limits(self):
        profile = load_profile(Path(__file__).parents[1] / "profiles/example.toml")
        hw = generate_hardware()
        plan = resource_plan(profile, hw, Limits())
        self.assertEqual(plan["declared"]["ram_mib"], hw.ram_mb)
        self.assertEqual(plan["declared"]["disk_mib"], hw.disk_size_mb)
        self.assertIn("disk_mib", plan["ignored_legacy_differences"])
        self.assertFalse(any(plan["requested_limits"].values()))

    @patch("appsbx.gpu._valid_render_node", return_value=True)
    def test_node_selection_and_cache(self, _valid):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            library = root / "iris_dri.so"
            library.write_bytes(b"v1")
            for index, driver in enumerate(("unsupported", "i915", "i915"), 128):
                name = f"renderD{index}"
                (root / name).touch()
                dev = root / "sys" / name / "device"
                (dev / "drm" / name).mkdir(parents=True)
                (dev / driver).mkdir()
                (dev / "driver").symlink_to(driver)

            def select():
                return detect_hardware_gpu(dev_root=root, sys_root=root / "sys", library_roots=(root,))

            first = select()
            self.assertEqual(first.render_node.name, "renderD129")
            key = gpu_cache_key(first)
            first.render_node.unlink()
            second = select()
            self.assertEqual(second.render_node.name, "renderD130")
            second_key = gpu_cache_key(second)
            self.assertNotEqual(key, second_key)
            library.write_bytes(b"replacement")
            self.assertNotEqual(second_key, gpu_cache_key(second))
            library.unlink()
            with self.assertRaises(GpuError):
                select()
