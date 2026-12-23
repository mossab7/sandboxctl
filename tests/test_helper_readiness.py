import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from appsbx import diagnostic, install


class HelperReadinessTests(unittest.TestCase):
    def test_deployment_and_diagnostic_share_manifest(self):
        files = install.helper_files(install.PROJECT_ROOT)
        self.assertEqual(len(files), 3)
        with patch("subprocess.run") as run:
            commands = install.install_helper(install.PROJECT_ROOT, dry_run=True)
            self.assertEqual([c[-3:] for c in commands],
                             [[mode, str(src), str(dest)] for src, dest, mode in files])
            run.assert_not_called()

    def test_offline_inspection(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "source"
            dst = Path(tmp) / "installed"
            src.write_text("version-one")
            def errors():
                return diagnostic.helper_issues([(src, dst, "0755")], owner=os.getuid())
            self.assertIn("missing", errors()[0])
            dst.symlink_to(src)
            self.assertIn("regular", errors()[0])
            dst.unlink()
            dst.write_text("version-two")
            dst.chmod(0o755)
            self.assertIn("differs", errors()[0])
            dst.write_text(src.read_text())
            dst.chmod(0o777)
            self.assertIn("permissions", errors()[0])
            dst.chmod(0o755)
            self.assertEqual(errors(), [])
            self.assertIn("owner", diagnostic.helper_issues([(src, dst, "0755")], owner=-1)[0])
