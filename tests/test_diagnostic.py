import json
from pathlib import Path
import tempfile
import unittest

from appsbx.hardware import CATALOG_PATH, HardwareProfile, generate_hardware, load_catalog


class ConfigurationTests(unittest.TestCase):
    def test_invalid_profile_types(self):
        data = generate_hardware().to_dict()
        for key, value in (("catalog_schema_version", True), ("ram_mb", float(data["ram_mb"])),
                           ("mac", None), ("hostname", [])):
            with self.subTest(field=key), self.assertRaises(ValueError):
                HardwareProfile.from_dict({**data, key: value})

    def test_invalid_catalog(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.json"
            for field, value in (("cores", 0), ("bios", []), ("mhz", True)):
                data = json.loads(CATALOG_PATH.read_text())
                data["templates"][0][field] = value
                path.write_text(json.dumps(data))
                with self.subTest(field=field), self.assertRaises((ValueError, RuntimeError)):
                    load_catalog(path)

    def test_diagnostic_checks_saved_profile(self):
        from appsbx.diagnostic import main
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "identity.json"
            data = generate_hardware().to_dict()
            path.write_text(json.dumps({"hardware": data}))
            self.assertEqual(main(["--profile", str(path)]), 0)
            path.write_text(json.dumps({**data, "physical_cores": 0}))
            self.assertEqual(main(["--profile", str(path)]), 1)

    @unittest.skipUnless(Path("/usr/bin/Xvfb").is_file() and Path("/usr/include/X11/Xlib.h").is_file(),
                         "requires Xvfb and X11 development headers")
    def test_profile_workloads(self):
        from dataclasses import asdict, replace
        from appsbx.diagnostic import main
        from appsbx.hardware import CATALOG
        for category in sorted({item.hardware_class for item in CATALOG}):
            choices = [item for item in CATALOG if item.hardware_class == category]
            item = max(choices, key=lambda c: (c.logical_cpus, c.ram_mb, c.disk_size_mb))
            with self.subTest(category=category), tempfile.TemporaryDirectory() as directory:
                hw = replace(generate_hardware(), **asdict(item))
                self.assertEqual(hw.hardware_class, category)
                path = Path(directory) / "hardware.json"
                path.write_text(json.dumps(hw.to_dict()))
                self.assertEqual(main(["--profile", str(path), "--workload"]), 0)


class ProcessTests(unittest.TestCase):
    def test_guest_process_listing(self):
        from appsbx.diagnostic import main
        self.assertEqual(main(["--processes"]), 0)


class PrivateDisplayLifetimeTests(unittest.TestCase):
    @unittest.skipUnless(Path("/usr/bin/Xvfb").is_file() and Path("/usr/include/X11/Xlib.h").is_file(),
                         "requires Xvfb and X11 development headers")
    def test_reconnect_after_last_client_leaves(self):
        from appsbx.diagnostic import main
        self.assertEqual(main(["--workload", "--soak-seconds", "2"]), 0)

    def test_soak_requires_bounded_workload(self):
        from appsbx.diagnostic import main
        self.assertEqual(main(["--soak-seconds", "2"]), 1)
        self.assertEqual(main(["--workload", "--soak-seconds", "601"]), 1)
