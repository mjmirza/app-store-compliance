"""Regression coverage for duplicate uploads confirmed against the dashboard CRX."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from chrome_draft import STORE_UPDATE_URL, verify_draft_crx


class DraftPackageTest(unittest.TestCase):
    def test_compares_payload_and_only_allows_known_store_additions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "archive.zip"
            downloaded = root / "draft.crx"
            manifest = {"version": "0.1.0", "manifest_version": 3}
            with ZipFile(archive, "w") as package:
                package.writestr("manifest.json", json.dumps(manifest))
                package.writestr("background.js", "original")
            for content, url, extra in (
                ("original", STORE_UPDATE_URL, None),
                ("changed", STORE_UPDATE_URL, None),
                ("original", "https://example.com/unexpected", None),
                ("original", STORE_UPDATE_URL, "_metadata/unknown"),
            ):
                with self.subTest(content=content, url=url, extra=extra):
                    buffer = io.BytesIO()
                    with ZipFile(buffer, "w") as package:
                        package.writestr("manifest.json", json.dumps(dict(manifest, update_url=url)))
                        package.writestr("background.js", content)
                        package.writestr("_metadata/verified_contents.json", "{}")
                        if extra:
                            package.writestr(extra, "")
                    downloaded.write_bytes(b"Cr24\x03\x00\x00\x00" + b"\x00" * 4 + buffer.getvalue())
                    if content == "original" and url == STORE_UPDATE_URL and extra is None:
                        verify_draft_crx(archive, downloaded)
                    else:
                        with self.assertRaises(ValueError):
                            verify_draft_crx(archive, downloaded)
