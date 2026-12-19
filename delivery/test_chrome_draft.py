"""Regression coverage for duplicate uploads confirmed against the dashboard CRX."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

from chrome_draft import STORE_UPDATE_URL, verify_draft_crx
from chrome_draft_compare import start_comparison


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


    def test_comparison_worker_rejects_other_origins_and_a_changed_zip(self):
        for modify_zip in (False, True):
            with self.subTest(modify_zip=modify_zip), tempfile.TemporaryDirectory() as directory:
                archive = Path(directory) / "expected.zip"
                with ZipFile(archive, "w") as package:
                    package.writestr("manifest.json", '{"version":"1","manifest_version":3}')
                original = archive.read_bytes()
                crx = b"Cr24\x03\x00\x00\x00" + b"\x00" * 4 + original
                url = start_comparison({"archive": str(archive), "sha256": hashlib.sha256(original).hexdigest()})
                with urlopen(url, timeout=5) as form:
                    self.assertIn(b"Compare package", form.read())
                def post(origin):
                    return urlopen(Request(url, data=crx, headers={
                        "Origin": origin, "Content-Type": "application/octet-stream",
                    }), timeout=5)
                with self.assertRaises(HTTPError) as forbidden:
                    post("https://example.com")
                self.assertEqual(forbidden.exception.code, 403)
                forbidden.exception.close()
                if modify_zip:
                    archive.write_bytes(original + b"changed")
                    with self.assertRaises(HTTPError) as rejected:
                        post(url.rstrip("/"))
                    self.assertEqual(rejected.exception.code, 422)
                    rejected.exception.close()
                else:
                    with post(url.rstrip("/")) as accepted:
                        self.assertEqual(accepted.status, 200)
