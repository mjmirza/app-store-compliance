import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import chrome_trial


class ChromeTrial(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "extension"
        self.source.mkdir()
        self.archive = self.root / "trial.zip"
        self.manifest = {"manifest_version": 3, "version": "0.1", "icons": {"128": "icon.png"}}
        (self.source / "icon.png").write_bytes(b"fixture")
        self.pack()

    def pack(self):
        (self.source / "manifest.json").write_text(json.dumps(self.manifest))
        with zipfile.ZipFile(self.archive, "w") as package:
            for path in self.source.rglob("*"):
                if path.is_file():
                    package.write(path, path.relative_to(self.source))

    def test_local_only(self):
        result = chrome_trial.inspect(self.root, self.archive)
        self.assertFalse(result["submitted"])
        self.assertFalse(result["store_verified"])

    def test_stale(self):
        (self.source / "icon.png").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            chrome_trial.inspect(self.root, self.archive)

    def test_extra(self):
        with zipfile.ZipFile(self.archive, "a") as package:
            package.writestr("../extra", b"")
        with self.assertRaises(ValueError):
            chrome_trial.inspect(self.root, self.archive)

    def test_invalid_versions(self):
        for version in ["0", "01", "1.65536", "1.2.3.4.5"]:
            self.manifest["version"] = version
            self.pack()
            with self.assertRaises(ValueError):
                chrome_trial.inspect(self.root, self.archive)
