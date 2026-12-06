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
