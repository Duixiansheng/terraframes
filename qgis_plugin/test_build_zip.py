"""Verify QGIS ZIP layout and explicit release checks without editing real metadata."""
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

BASE = Path(__file__).resolve().parent
ENGINE_SOURCES = ("inventory", "batch_processing", "temporal", "grid_processing", "scene_core")


class ZipBuilderTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.script = self.root / "qgis_plugin" / "build_zip.py"
        shutil.copytree(BASE / "terraframes_qgis", self.script.parent / "terraframes_qgis")
        shutil.copy2(BASE / "build_zip.py", self.script)
        for name in ENGINE_SOURCES:
            shutil.copy2(BASE.parent / (name + ".py"), self.root)
        self.package = self.script.parent / "terraframes_qgis"
        self.output = self.root / "out.zip"

    def run_builder(self, *flags):
        return subprocess.run([sys.executable, str(self.script), "--output", str(self.output), *flags],
                              capture_output=True, text=True)

    def test_preview_layout_and_license_if_present(self):
        (self.package / "LICENSE").write_text("Fixture only", encoding="utf-8")
        (self.package / ".hidden.txt").write_text("Do not package", encoding="utf-8")
        ran = self.run_builder()
        self.assertEqual(ran.returncode, 0, ran.stderr)
        with ZipFile(self.output) as archive:
            self.assertIsNone(archive.testzip())
            paths = archive.namelist()
            for name in ("LICENSE", "metadata.txt", "__init__.py", "plugin.py"):
                self.assertIn("terraframes_qgis/" + name, paths)
            self.assertEqual({p.split("/")[0] for p in paths}, {"terraframes_qgis"})
            self.assertNotIn("terraframes_qgis/.hidden.txt", paths)

    def test_release_missing_approval_leaves_output_alone(self):
        (self.package / "LICENSE").unlink(missing_ok=True)
        self.output.write_bytes(b"previous artifact")
        ran = self.run_builder("--release")
        self.assertNotEqual(ran.returncode, 0)
        self.assertIn("LICENSE", ran.stderr)
        self.assertEqual(self.output.read_bytes(), b"previous artifact")

    def test_release_validated_in_isolated_fixture(self):
        (self.package / "LICENSE").write_text("Fixture only", encoding="utf-8")
        meta = self.package / "metadata.txt"
        contents = meta.read_text(encoding="utf-8").replace("email=", "email=qa@example.invalid")
        meta.write_text(contents, encoding="utf-8")
        ran = self.run_builder("--release")
        self.assertNotEqual(ran.returncode, 0)
        self.assertIn("experimental=True", ran.stderr)
        meta.write_text(contents.replace("experimental=True", "experimental=False"), encoding="utf-8")
        ran = self.run_builder("--release")
        self.assertEqual(ran.returncode, 0, ran.stderr)
        with ZipFile(self.output) as archive:
            self.assertIn("terraframes_qgis/LICENSE", archive.namelist())


if __name__ == "__main__":
    unittest.main()
