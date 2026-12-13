import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from storegate import ROOT, database, execute, save_config

CONSOLE = "https://play.google.com/console/u/0/developers/111/app/222/app-dashboard"


class StoreStateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        context = database(self.folder)
        self.db = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.profile = {"id": "fixture", "name": "Fixture", "repo": str(ROOT), "targets": {"android": {
            "platform": "android", "bundle": "org.example.fixture", "locales": ["ja-JP"], "build_method": "ci",
            "store_id": "org.example.fixture", "provider": "google", "play_console_developer_id": "111",
            "play_console_app_id": "222"}}}
        save_config(self.db, "profiles", self.profile)

    def release(self, track="closed", **fields):
        release = {"id": f"fixture/android/1.0.0/{fields.get('build', '5')}/{track}", "app": "fixture", "platform": "android",
                   "version": "1.0.0", "build": "5", "track": track, "regions": ["JP"], **fields}
        save_config(self.db, "releases", release)
        return release

    def call(self, command, release, **kwargs):
        return execute(self.folder, self.db, argparse.Namespace(command=command, id=release["id"], **kwargs))

    def state(self, release, item=None, value=None, **kwargs):
        data = {"item": item, "value": value, "source": CONSOLE if item else None, "note": None, "version": None,
                "build": None, **kwargs}
        return self.call("record-store-state", release, **data)

    def resume(self, release):
        return self.call("resume", release, phase=None, prepare=False, store=False, device=None, device_id=None)["resume"]

    def test_declarations_read_back_from_the_console_are_kept_as_evidence(self):
        release = self.release("production")
        result = self.state(release, "data_safety", "complete", note="保存済みを確認")
        self.assertEqual(result["recorded"], {"item": "data_safety", "value": "complete"})
        row = next(item for item in result["store_states"] if item["item"] == "data_safety")
        self.assertEqual((row["state"], row["source"], row["evidence"]), ("recorded", CONSOLE, "store_console_readback"))
        # 既存の「ストアの申告」にも載る。
        fields = self.resume(release)["store_conditions"]
        self.assertTrue(any(item["key"] == "declarations" for item in fields))
        self.assertEqual(next(item for item in self.resume(release)["store_states"] if item["item"] == "data_safety")["value"], "complete")
        # 別名（レーティング・広告）も同じ項目として取り込む。
        self.state(release, "content_rating", "complete")
        self.state(release, "ads", "not_applicable")
        self.assertEqual({item["item"] for item in self.state(release)["store_states"]},
                         {"data_safety", "age_rating", "advertising"})

    def test_pending_declaration_still_blocks_and_complete_one_does_not(self):
        release = self.release("closed")
        self.state(release, "data_safety", "pending")
        checks = {item["name"]: item for item in self.resume(release)["checks"]}
        self.assertEqual(checks["store_declarations"]["state"], "blocked")
        self.state(release, "data_safety", "complete")
        self.assertNotIn("store_declarations", {item["name"] for item in self.resume(release)["checks"]})

    def test_listing_text_reading_goes_stale_when_the_local_listing_changes(self):
        metadata = self.folder / "listing"
        (metadata / "ja-JP").mkdir(parents=True)
        (metadata / "ja-JP" / "full_description.txt").write_text("First")
        release = self.release("production", metadata=str(metadata))
        self.state(release, "listing_text", "complete")
        self.assertEqual(self.resume(release)["store_states"][0]["state"], "recorded")
        (metadata / "ja-JP" / "full_description.txt").write_text("Second")
        self.assertEqual(self.resume(release)["store_states"][0]["state"], "stale")

    def test_release_state_goes_to_the_store_readback_resume_uses(self):
        release = self.release("production")
        self.state(release, "release", "in_review", version="1.0.0", build="5")
        resume = self.resume(release)
        self.assertEqual(resume["readbacks"]["production_store"]["state"], "RELEASE_LIFECYCLE_STATE_IN_REVIEW")
        self.assertEqual(resume["readbacks"]["production_store"]["source"], "console")
        with self.assertRaises(ValueError):
            self.state(release, "release", "in_review", version="9.9.9", build="5")

    def test_refuses_unknown_items_bad_sources_and_private_notes(self):
        release = self.release("closed")
        for kwargs in ({"item": "nonsense", "value": "complete"},
                       {"item": "ads", "value": "done"},
                       {"item": "ads", "value": "complete", "source": "https://example.com/console"},
                       {"item": "ads", "value": "complete", "note": "連絡先 person@example.com"},
                       {"item": "ads", "value": "complete", "note": "https://example.com/x"},
                       {"item": "ads", "value": "complete", "note": "連絡先 person＠example.com"},
                       {"item": "ads", "value": "complete", "note": "person%40example.com"},
                       {"item": "ads", "value": "complete", "note": "taro at example dot com"},
                       {"item": "ads", "value": "complete", "note": "HTTPS://example.com/x"},
                       {"item": "ads", "value": "complete", "note": "www.example.com を確認"},
                       {"item": "ads", "value": "complete", "note": "担当 090-1234-5678"},
                       {"item": "ads", "value": "complete", "note": "pw=abc"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.state(release, **{"item": None, "value": None, **kwargs})
        self.assertEqual(self.state(release)["store_states"], [])
        self.assertFalse(self.db.execute("SELECT 1 FROM store_states").fetchall())

    def test_test_track_gets_an_approval_packet_with_artifact_declarations_and_readings(self):
        release = self.release("closed", price="free", publication="manual")
        self.state(release, "data_safety", "complete", note="確認した")
        self.state(release, "release", "draft", version="1.0.0", build="5")
        packet = self.call("approval-packet", release, action="submit", baseline=False)["approval_packet"]
        ids = [item["id"] for item in packet["sections"]]
        for needed in ("release", "artifact", "evidence", "store_states", "store"):
            self.assertIn(needed, ids)
        store = next(item["rows"] for item in packet["sections"] if item["id"] == "store")
        self.assertIn("テストトラック（closed）", next(row["value"] for row in store if row["label"] == "操作"))
        self.assertIn("RELEASE_LIFECYCLE_STATE_NOT_SENT_FOR_REVIEW", next(row["value"] for row in store if row["label"] == "ストアの記録"))
        self.assertNotIn("person@example.com", json.dumps(packet))

    def test_artifact_gone_after_upload_is_its_own_state(self):
        release = self.release("closed", artifact=str(self.folder / "gone.aab"))
        before = next(item for item in self.resume(release)["checks"] if item["name"] == "artifact")
        self.assertEqual(before["state"], "blocked")
        self.state(release, "release", "in_review", version="1.0.0", build="5")
        plan = self.resume(release)
        artifact = next(item for item in plan["checks"] if item["name"] == "artifact")
        self.assertEqual(artifact["state"], "no_local_copy")
        self.assertIn("控え", artifact["message"])
        self.assertEqual(artifact["uploaded"]["source"], "test_store")
        # 提出前の確認票も落ちずに「控えなし」と出す。
        packet = self.call("approval-packet", release, action="submit", baseline=False)["approval_packet"]
        rows = next(item["rows"] for item in packet["sections"] if item["id"] == "artifact")
        self.assertIn("控えなし", rows[0]["value"])

    def test_no_upload_record_keeps_the_missing_artifact_blocked(self):
        release = self.release("closed")
        artifact = next(item for item in self.resume(release)["checks"] if item["name"] == "artifact")
        self.assertEqual(artifact["state"], "pending")
        other_build = self.release("closed", artifact=str(self.folder / "gone.aab"), build="6")
        self.state(other_build, "release", "in_review", version="1.0.0", build="6")
        self.assertEqual(next(item for item in self.resume(release)["checks"] if item["name"] == "artifact")["state"], "pending")


if __name__ == "__main__":
    unittest.main()
