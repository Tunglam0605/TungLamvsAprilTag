"""Behavior checks for the production PTZ overlay installer (stdlib runner)."""
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "deploy_live_ptz.py"


class DeployPtzTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name) / "production"
        self.bundle = pathlib.Path(self.temp.name) / "bundle"
        for directory in (self.root / "src", self.root / "config", self.bundle / "src"):
            directory.mkdir(parents=True)
        self.before, self.after = b"value = 1\n", b"value = 2\n"
        (self.root / "src" / "feature.py").write_bytes(self.before)
        (self.bundle / "src" / "feature.py").write_bytes(self.after)
        (self.root / "config" / "monitoring.toml").write_text(
            '[[cameras]]\nid = "crane"\nrole = "live_monitor"\nsource = "rtsp://private"\n'
            '[[cameras]]\nid = "fixed"\nrole = "warehouse_vision"\n', encoding="utf-8",
        )
        (self.bundle / "manifest.json").write_text(json.dumps({"files": [{
            "path": "src/feature.py",
            "before_sha256": hashlib.sha256(self.before).hexdigest(),
            "after_sha256": hashlib.sha256(self.after).hexdigest(),
        }]}), encoding="utf-8")

    def run_install(self, *arguments):
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root),
                               "--bundle", str(self.bundle), *arguments],
                              capture_output=True, text=True)

    def test_default_is_dry_run(self):
        result = self.run_install("--enable-camera", "crane")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "src" / "feature.py").read_bytes(), self.before)
        self.assertNotIn("ptz_enabled", (self.root / "config" / "monitoring.toml").read_text())

    def test_apply_backs_up_and_changes_only_requested_camera(self):
        original = (self.root / "config" / "monitoring.toml").read_bytes()
        result = self.run_install("--enable-camera", "crane", "--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "src" / "feature.py").read_bytes(), self.after)
        config = (self.root / "config" / "monitoring.toml").read_text()
        self.assertIn("ptz_enabled = true", config)
        self.assertEqual(config.count("ptz_enabled"), 1)
        backup = next((self.root / "ptz-backups").iterdir())
        self.assertEqual((backup / "config" / "monitoring.toml").read_bytes(), original)
        self.assertEqual((backup / "src" / "feature.py").read_bytes(), self.before)

    def test_source_drift_rejects_before_any_mutation(self):
        (self.root / "src" / "feature.py").write_bytes(b"new unrelated revision\n")
        result = self.run_install("--enable-camera", "crane", "--apply")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Production changed since snapshot", result.stderr)
        self.assertFalse((self.root / "ptz-backups").exists())
        self.assertNotIn("ptz_enabled", (self.root / "config" / "monitoring.toml").read_text())

    def test_warehouse_camera_cannot_be_enabled(self):
        result = self.run_install("--enable-camera", "fixed", "--apply")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.root / "src" / "feature.py").read_bytes(), self.before)

    def test_separate_config_root_is_updated_and_backed_up(self):
        config_root = pathlib.Path(self.temp.name) / "active-config"
        (config_root / "config").mkdir(parents=True)
        active = config_root / "config" / "monitoring.toml"
        original = (self.root / "config" / "monitoring.toml").read_bytes()
        active.write_bytes(original)
        result = self.run_install("--config-root", str(config_root),
                                  "--enable-camera", "crane", "--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"ptz_enabled = true", active.read_bytes())
        self.assertEqual((self.root / "config" / "monitoring.toml").read_bytes(), original)
        backup = next((self.root / "ptz-backups").iterdir())
        self.assertEqual((backup / "config" / "monitoring.toml").read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
