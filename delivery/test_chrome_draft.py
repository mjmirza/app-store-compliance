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

    def test_audit_requires_comparison_and_redacts_free_text(self):
        from chrome_draft_evidence import prepare, PAGES
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.zip"
            with ZipFile(path, "w") as archive:
                archive.writestr("manifest.json", '{"version":"1"}')
            package = dict(version="1", archive=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            audit = prepare(Path(directory), "a" * 32, package, False)
            result = Path(audit["path"])
            self.assertEqual(result.stat().st_mode & 0o777, 0o600)
            url = start_comparison(package, audit)
            data = dict(state="draft_verified", stage="preflight", pages=sorted(PAGES), issues=[],
                        revision="4", previousRevision="3", saved=["ja"], differences=0, text="not for logs")

            def send(route, body, kind="application/json"):
                with urlopen(Request(url + route, data=body, headers={
                    "Origin": url.rstrip("/"), "Content-Type": kind,
                }), timeout=5) as response:
                    self.assertEqual(response.status, 200)

            with self.assertRaises(HTTPError) as rejected:
                send("evidence", json.dumps(data).encode())
            rejected.exception.close()
            self.assertEqual(json.loads(result.read_text())["state"], "pending")
            crx = b"Cr24\x03" + bytes(7) + path.read_bytes()
            send("", crx, "application/octet-stream")
            self.assertTrue(json.loads(result.read_text())["crx_matched"])
            for change in (dict(pages=[]), dict(issues=["not for logs"])):
                with self.assertRaises(HTTPError) as rejected:
                    send("evidence", json.dumps(dict(data, **change)).encode())
                rejected.exception.close()
            send("evidence", json.dumps(data).encode())
            saved = json.loads(result.read_text())
            self.assertEqual(saved["preflight"], "passed")
            self.assertEqual(saved["crx_sha256"], hashlib.sha256(crx).hexdigest())
            self.assertNotIn("not for logs", result.read_text())

    def test_incomplete_and_attention_are_distinct(self):
        from chrome_draft_evidence import finalize, PAGES
        record = dict(crx_matched=True)
        data = dict(state="stopped", stage="listing", pages=[], saved=[], issues=[], differences=0)
        self.assertEqual(finalize(record, data)["preflight"], "incomplete")
        data.update(state="draft_verified", stage="preflight", pages=list(PAGES), revision="3",
                    issues=["privacy.required"])
        self.assertEqual(finalize(record, data)["preflight"], "attention")

    def test_discovery_rejects_partial_target_and_records_only_item(self):
        from chrome_draft import browser_script
        from chrome_draft_evidence import finalize
        for args in ({"publisher": "a"}, {"item": "a" * 32}):
            with self.assertRaisesRegex(ValueError, "両方"):
                browser_script(None, None, **args)
        data = dict(state="stopped", stage="account", pages=[], saved=[], issues=[], differences=0,
                    item="a" * 32, account="not for logs")
        result = finalize({"item": None}, data)
        self.assertEqual(result["discovery"], "automatic")
        self.assertEqual(result["item"], data["item"])
        self.assertNotIn("account", result)
        with self.assertRaises(ValueError):
            finalize({"item": "b" * 32}, data)
        with self.assertRaises(ValueError):
            finalize({"item": None}, dict(data, item="not for logs"))
