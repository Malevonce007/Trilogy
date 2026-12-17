import tempfile
import unittest
from pathlib import Path

from trilogy import autostart


class LaunchCommand(unittest.TestCase):
    def test_frozen_exe(self):
        cmd = autostart.launch_command(frozen=True, executable=r"C:\Program Files\Trilogy\Trilogy.exe")
        self.assertEqual(cmd, r'"C:\Program Files\Trilogy\Trilogy.exe" --minimized')

    def test_from_source_prefers_pythonw(self):
        with tempfile.TemporaryDirectory() as tmp:
            py = Path(tmp) / "python.exe"
            py.write_bytes(b"")
            (Path(tmp) / "pythonw.exe").write_bytes(b"")
            root = Path(tmp) / "my project"
            cmd = autostart.launch_command(frozen=False, executable=str(py), project_root=root)
            self.assertIn("pythonw.exe", cmd)
            self.assertIn(f'"{root / "main.py"}"', cmd)
            self.assertTrue(cmd.endswith(" --minimized"))

    def test_from_source_without_pythonw(self):
        with tempfile.TemporaryDirectory() as tmp:
            py = Path(tmp) / "python.exe"
            cmd = autostart.launch_command(frozen=False, executable=str(py), project_root=Path(tmp))
            self.assertIn("python.exe", cmd)
            self.assertNotIn("pythonw", cmd)
