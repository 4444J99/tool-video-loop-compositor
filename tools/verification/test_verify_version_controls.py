import json
import tempfile
import unittest
from pathlib import Path

from tools.verification.verify_version_controls import CONFIG, load_and_verify

class VersionControlsTest(unittest.TestCase):
    def altered(self, change):
        data = json.loads(CONFIG.read_text())
        change(data)
        temp = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False)
        json.dump(data, temp)
        temp.close()
        self.addCleanup(Path(temp.name).unlink)
        return Path(temp.name)

    def test_controls_ship_inside_the_package_so_an_installed_wheel_can_import_the_browser(self):
        import tomllib
        import simvltanea.browser.browser_shell as shell
        self.assertEqual(CONFIG, Path(shell.__file__).resolve().parent / "version_controls.json")
        self.assertTrue(CONFIG.is_file())
        pyproject = tomllib.loads((CONFIG.parents[3] / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertIn("version_controls.json", pyproject["tool"]["setuptools"]["package-data"]["simvltanea.browser"])

    def test_repository_config_is_valid(self):
        self.assertEqual(len(load_and_verify()), 20)

    def test_missing_slug_fails(self):
        path = self.altered(lambda data: data["versions"].pop())
        with self.assertRaisesRegex(ValueError, "missing"):
            load_and_verify(path)

    def test_empty_controls_fail(self):
        path = self.altered(lambda data: data["versions"][0].update(controls=[]))
        with self.assertRaisesRegex(ValueError, "nonempty"):
            load_and_verify(path)

    def test_missing_cited_file_fails(self):
        path = self.altered(lambda data: data["versions"][0]["controls"][0].update(source="missing.js"))
        with self.assertRaisesRegex(ValueError, "does not exist"):
            load_and_verify(path)

if __name__ == "__main__":
    unittest.main()
