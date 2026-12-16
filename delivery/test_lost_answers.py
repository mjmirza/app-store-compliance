"""A build upload or a publish request whose end is not known: settled from the store, and sent again only when it never
arrived. The store and Transporter are always stand-ins."""
import argparse
from datetime import datetime, timedelta
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import launchtower
from launchtower import database, dispatch_store, execute, history, save_config
from stores import StoreError


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        opened = database(self.folder)
        self.db = opened.__enter__()
        self.addCleanup(opened.__exit__, None, None, None)
        self.ipa = self.folder / "app.ipa"
        self.ipa.write_bytes(b"first")
        self.release = {"id": "release", "app": "app", "platform": "ios", "track": "production", "version": "1.0", "build": "1",
                        "publication": "manual", "artifact": str(self.ipa)}
        save_config(self.db, "profiles", {"id": "app", "repo": str(self.folder), "targets": {"ios": {
            "bundle": "org.example.app", "platform": "ios", "locales": ["ja"], "transporter_key_id": "KEY01"}}})
        save_config(self.db, "releases", self.release)

    def later(self, **passed):
        for row in self.db.execute("SELECT rowid, time FROM operations").fetchall():
            earlier = datetime.fromisoformat(row["time"]) - timedelta(**passed)
            self.db.execute("UPDATE operations SET time=? WHERE rowid=?", (earlier.isoformat(), row["rowid"]))

    def states(self, action):
        return [row["state"] for row in history(self.db, self.release, action)]


class UploadTests(Case):
    uploads, build, sent = (), None, 0

    def elements(self, path, params=None):
        self.assertEqual("/v1/apps/42/buildUploads", path)
        if isinstance(self.uploads, Exception):
            raise self.uploads
        return [{"type": "buildUploads", "id": "u1", "attributes": {
            "cfBundleShortVersionString": "1.0", "cfBundleVersion": "1", "platform": "IOS", "uploadedDate": "2026-12-16",
            "state": {"state": state, "errors": [{"code": "90001", "description": "icon"}] if state == "FAILED" else []}}}
                for state in self.uploads]

    def upload(self, ends=0):
        def transporter(*_, **__):
            self.sent += 1
            if ends is None:
                raise subprocess.TimeoutExpired([], 1, output=b"")
            return subprocess.CompletedProcess([], ends, b"", None)
        state = {"checks": [{"name": "artifact", "state": "pass", "sha256": launchtower.digest(self.ipa)}], "images": []}
        with patch("launchtower.snapshot", return_value=(state, {})), patch("launchtower.require_ready"), patch("stores.Apple") as store, \
             patch("launchtower.transporter_problem", return_value=None), patch("launchtower.run", side_effect=transporter):
            store = store.return_value
            store.app, store.client.elements = "42", self.elements
            store.status.return_value = {"state": "PREPARE_FOR_SUBMISSION", "build": None, "platform": "IOS"}
            store.available_build.return_value = self.build
            store.transporter.return_value = ["xcrun", "iTMSTransporter"]
            return execute(self.folder, self.db, argparse.Namespace(command="upload-build", id="release"))["state"]

    def cut_off(self):
        with self.assertRaisesRegex(ValueError, "時間内"):
            self.upload(ends=None)
        self.assertEqual(["unknown"], self.states("upload-build"))

    def test_a_cut_off_upload_that_never_arrived_is_sent_again_after_an_hour(self):
        self.cut_off()
        with self.assertRaisesRegex(ValueError, "分待って"):
            self.upload()
        self.assertEqual(1, self.sent)
        self.later(minutes=61)
        self.uploads = ("AWAITING_UPLOAD",)
        self.assertEqual("processing", self.upload())
        self.assertEqual((2, ["requested"]), (self.sent, self.states("upload-build")))
        # Transporter reported success this time: Apple gets a day before it is sent once more.
        self.later(hours=2)
        with self.assertRaisesRegex(ValueError, "分待って"):
            self.upload()
        self.assertEqual(2, self.sent)

    def test_an_upload_apple_has_is_not_sent_again(self):
        self.cut_off()
        self.later(days=3)
        for state in ("PROCESSING", "COMPLETE"):
            self.uploads = (state,)
            self.assertEqual("processing", self.upload())
        self.uploads = StoreError("HTTP 500", status=500)
        with self.assertRaisesRegex(ValueError, "読み取れません"):
            self.upload()
        self.assertEqual(1, self.sent)

    def test_a_refused_upload_names_the_reason_and_the_fixed_build_keeps_its_number(self):
        self.cut_off()
        self.uploads = ("FAILED",)
        with self.assertRaisesRegex(ValueError, "90001 icon"):
            self.upload()
        self.ipa.write_bytes(b"fixed")
        self.assertEqual("processing", self.upload())
        self.assertEqual(2, self.sent)

    def test_another_file_never_takes_the_number_of_a_build_that_may_have_arrived(self):
        self.cut_off()
        self.later(days=3)
        self.ipa.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "異なる成果物"):
            self.upload()
        self.ipa.write_bytes(b"first")
        with self.assertRaisesRegex(ValueError, "終了コード 1"):
            self.upload(ends=1)
        self.ipa.write_bytes(b"other")
        self.build = {"id": "b1", "attributes": {"processingState": "VALID"}}
        with self.assertRaisesRegex(ValueError, "異なる成果物"):
            self.upload()
        self.assertEqual(2, self.sent)


class Store:
    """A version waiting for the developer's release. `lose` drops the answer before or after the store acts."""
    def __init__(self):
        self.remote = {"app": "42", "version_id": "v1", "build": "1", "state": "PENDING_DEVELOPER_RELEASE"}
        self.calls, self.lose = 0, None

    def status(self, release):
        return dict(self.remote)

    def describe(self, action, release, remote):
        return {"effect": action}

    def apply(self, action, remote, operation):
        self.calls += 1
        if self.lose != "request":
            self.remote["state"] = "PENDING_APPLE_RELEASE"
        if self.lose:
            raise StoreError("通信", uncertain=True)

    def reconciled(self, action, before, remote, release, operation):
        return remote["state"] == "PENDING_APPLE_RELEASE"


class PublishTests(Case):
    def publish(self, store, **options):
        state = {key: "x" for key in ("app", "platform", "bundle", "store_id", "version", "build", "track")} | {"checks": [], "images": []}
        return dispatch_store(self.db, self.release, "publish", store, state, {"metadata": "m"}, options.pop("approval", None), **options)

    def lost(self, how):
        store = Store()
        self.publish(store, approval=self.publish(store)["confirmation"], save_approval=True)
        store.lose = how
        with self.assertRaises(StoreError):
            self.publish(store, use_approval=True)
        store.lose = None
        return store

    def test_a_request_the_store_never_got_is_sent_again_with_the_same_approval(self):
        store = self.lost("request")
        with self.assertRaisesRegex(StoreError, "分待って"):
            self.publish(store, use_approval=True)
        self.later(minutes=11)
        self.assertEqual("received", self.publish(store, use_approval=True)["state"])
        self.assertEqual(2, store.calls)

    def test_a_request_the_store_got_or_another_build_is_not_sent_again(self):
        store = self.lost("answer")
        self.later(days=1)
        self.assertEqual("received", self.publish(store, use_approval=True)["state"])
        self.assertEqual(1, store.calls)

    def test_a_version_that_changed_meanwhile_stays_unsettled(self):
        store = self.lost("request")
        self.later(days=1)
        store.remote["build"] = "2"
        with self.assertRaisesRegex(StoreError, "確定できません"):
            self.publish(store, use_approval=True)
        self.assertEqual(1, store.calls)


if __name__ == "__main__":
    unittest.main()
