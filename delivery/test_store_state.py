import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from launchtower import ROOT, database, execute, fetch, save_config
import storestate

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

    def drop_ids(self, *names, platform="android"):
        for name in names:
            self.profile["targets"][platform].pop(name)
        save_config(self.db, "profiles", self.profile)

    def fill(self, **ids):
        return execute(self.folder, self.db, argparse.Namespace(command="store-ids", app="fixture",
                                                                values_json=json.dumps({"android": ids})))

    def test_filling_an_empty_id_keeps_what_was_recorded_before_it(self):
        self.drop_ids("play_console_developer_id", "play_console_app_id", "provider")
        release = self.release("closed")
        self.call("record-readback", release, surface="running_app", version="1.0.0", build="5", device="Pixel",
                  note="設定画面で確認", state=None, source=None)
        self.assertTrue(self.resume(release)["readbacks"]["running_apps"])
        before = self.resume(release)["testing"]
        self.fill(play_console_developer_id="111", play_console_app_id="222")
        after = self.resume(release)
        self.assertTrue(after["readbacks"]["running_apps"])
        self.assertEqual(before["stages"], after["testing"]["stages"])
        # 2回に分けて埋めても、前の記録も途中の記録も残る。
        self.state(release, "release", "published", version="1.0.0", build="5")
        self.fill(provider="google")
        self.state(release, "data_safety", "complete")
        self.fill(auth_env="PLAY_KEY")
        last = self.resume(release)
        self.assertTrue(last["readbacks"]["running_apps"])
        self.assertEqual("5", last["readbacks"]["test_store"]["build"])
        self.assertEqual({"data_safety"}, {item["item"] for item in last["store_states"]})

    def test_changing_an_id_does_not_carry_the_records_of_the_other_app(self):
        self.drop_ids("play_console_developer_id", "play_console_app_id")
        release = self.release("closed")
        self.call("record-readback", release, surface="running_app", version="1.0.0", build="5", device="Pixel",
                  note="設定画面で確認", state=None, source=None)
        self.fill(play_console_developer_id="111", play_console_app_id="222")
        profile = fetch(self.db, "profiles", "fixture")
        target = {key: value for key, value in profile["targets"]["android"].items() if key not in ("platform", "ids_filled")}
        source = self.folder / "profile.json"
        for app_id, kept in (("222", True), ("333", False)):
            source.write_text(json.dumps({"id": "fixture", "name": "Fixture", "repo": str(ROOT), "targets": {
                "android": {**target, "play_console_app_id": app_id}}}))
            execute(self.folder, self.db, argparse.Namespace(command="register", file=source))
            release = self.release("closed")  # 登録先を変えた版は、登録し直すまで何も読めない。
            self.assertEqual(kept, bool(self.resume(release)["readbacks"]["running_apps"]), app_id)

    def test_an_app_store_declaration_needs_the_apple_id_but_no_transporter_provider(self):
        self.profile["targets"]["ios"] = {"platform": "ios", "bundle": "org.example.fixture", "locales": ["ja"],
                                          "build_method": "ci", "store_id": "123"}
        save_config(self.db, "profiles", self.profile)
        release = self.release("production", id="fixture/ios/1.0.0/5/production", platform="ios")
        page = "https://appstoreconnect.apple.com/apps/123/distribution/info"
        self.assertEqual({"item": "age_rating", "value": "complete"},
                         self.state(release, "age_rating", "complete", source=page)["recorded"])
        with self.assertRaises(ValueError):
            self.state(release, "age_rating", "complete", source=page.replace("123", "999"))
        self.drop_ids("store_id", platform="ios")
        with self.assertRaises(ValueError) as refused:
            self.state(release, "age_rating", "complete", source=page)
        self.assertNotIn("provider", str(refused.exception))

    def account(self, release):
        return next(item for item in self.call("status", release)["checks"] if item["name"] == "account")

    def conditions(self, release, source=CONSOLE, **values):
        self.call("record-store-conditions", release, values_json=json.dumps(values), source=source)

    def test_account_and_agreements_read_on_the_app_page_after_registration_stand_in_for_the_confirmation(self):
        release = self.release("closed")
        self.conditions(release, account="ready", agreements="active")
        self.assertEqual(self.account(release)["state"], "pass")

    def test_an_account_reading_on_a_page_that_is_not_the_apps_does_not_pass_the_version(self):
        release = self.release("closed")
        self.conditions(release, source="https://play.google.com/console/u/0/developers/111/users-and-permissions",
                        account="ready", agreements="active")
        self.assertEqual(self.account(release)["state"], "pending")

    def test_an_account_reading_from_before_the_version_or_too_old_does_not_pass_it(self):
        later = self.release("closed", build="6", registered_at="2999-01-01T00:00:00+00:00")
        self.conditions(later, account="ready", agreements="active")
        self.assertEqual(self.account(later)["state"], "pending")
        release = self.release("closed")
        old = "2020-01-01T00:00:00+00:00"
        self.db.execute("UPDATE store_conditions SET time=?", (old,))
        self.db.commit()
        self.assertEqual(self.account(release)["state"], "pending")

    def test_registering_a_version_records_when_and_keeps_it_on_re_registration(self):
        release = self.release("closed")
        self.assertNotIn("registered_at", release)
        folder = self.folder / "release.json"
        folder.write_text(json.dumps({key: release[key] for key in ("app", "platform", "version", "build", "track")}))
        first = execute(self.folder, self.db, argparse.Namespace(command="release", file=folder))
        stamp = json.loads(self.db.execute("SELECT data FROM releases WHERE id=?", (first["id"],)).fetchone()["data"])["registered_at"]
        execute(self.folder, self.db, argparse.Namespace(command="release", file=folder))
        again = json.loads(self.db.execute("SELECT data FROM releases WHERE id=?", (first["id"],)).fetchone()["data"])
        self.assertEqual(again["registered_at"], stamp)

    def test_a_declaration_read_for_one_version_is_not_shown_for_another(self):
        first = self.release("production")
        self.state(first, "data_safety", "complete")
        second = self.release("production", build="6", version="1.0.0")
        self.assertNotIn("data_safety", {item["item"] for item in self.state(second)["store_states"]})
        self.assertIn("data_safety", {item["item"] for item in self.state(first)["store_states"]})

    def test_listing_text_needs_the_local_listing_folder_it_was_compared_with(self):
        release = self.release("production")
        with self.assertRaisesRegex(ValueError, "metadata"):
            self.state(release, "listing_text", "complete")
        listing = self.folder / "listing"
        (listing / "android" / "ja-JP").mkdir(parents=True)
        (listing / "android" / "ja-JP" / "title.txt").write_text("Fixture")
        release = self.release("production", metadata=str(listing))
        self.state(release, "listing_text", "complete")
        (listing / "android" / "ja-JP" / "title.txt").write_text("Fixture 2")
        row = next(item for item in self.state(release)["store_states"] if item["item"] == "listing_text")
        self.assertEqual(row["state"], "stale")

    def test_deleting_a_version_removes_its_store_readings_and_registering_it_again_starts_clean(self):
        release = self.release("production")
        self.state(release, "data_safety", "complete")
        self.state(release, "pricing", "complete")
        self.state(release, "health_apps", "not_applicable")
        self.conditions(release, account="ready", agreements="active", declarations={"data_safety": "complete"})
        execute(self.folder, self.db, argparse.Namespace(command="archive", id=release["id"], app=False, restore=False,
                                                         delete=True, confirm_delete=release["id"]))
        release = self.release("production")
        items = {item["item"] for item in self.state(release)["store_states"]}
        self.assertEqual(items, {"health_apps"})
        fields = {row["field"] for row in self.db.execute("SELECT field FROM store_conditions")}
        self.assertEqual(fields, {"account", "agreements"})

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

    def test_listing_text_sent_for_review_is_recorded_as_in_review_and_no_other_item_takes_it(self):
        metadata = self.folder / "listing"
        (metadata / "ja-JP").mkdir(parents=True)
        (metadata / "ja-JP" / "full_description.txt").write_text("First")
        release = self.release("production", metadata=str(metadata))
        self.assertEqual({"item": "listing_text", "value": "in_review"},
                         self.state(release, "listing_text", "in_review")["recorded"])
        rows = self.resume(release)["store_states"]
        self.assertTrue(storestate.in_store(rows, "listing_text"))
        self.assertFalse(storestate.complete(rows, "listing_text"))  # 審査中は「済み」ではない。
        (metadata / "ja-JP" / "full_description.txt").write_text("Second")
        self.assertFalse(storestate.in_store(self.resume(release)["store_states"], "listing_text"))
        for item in ("data_safety", "pricing", "tester_list"):
            with self.assertRaises(ValueError, msg=item):
                self.state(release, item, "in_review")

    def test_a_tester_list_read_back_as_assigned_clears_the_wait_for_addresses(self):
        self.profile["targets"]["android"].update(tester_plan="self", tester_count="1", tester_emails="later")
        save_config(self.db, "profiles", self.profile)
        release = self.release("closed")

        def testers():
            return [item["state"] for item in self.resume(release)["checks"] if item["name"] == "testers"]
        self.assertEqual(["pending"], testers())
        with self.assertRaises(ValueError):  # アドレスはメモにも残さない。
            self.state(release, "tester_list", "complete", note="tester@example.com を追加")
        self.state(release, "testers", "complete", note="リスト1件、ユーザー1件")
        row = next(item for item in self.resume(release)["store_states"] if item["item"] == "tester_list")
        self.assertEqual(("complete", "リスト1件、ユーザー1件"), (row["value"], row["note"]))
        self.assertEqual([], testers())
        # 方針が未定のままなら、読み戻しがあっても止める。
        self.profile["targets"]["android"]["tester_plan"] = "pending"
        save_config(self.db, "profiles", self.profile)
        self.assertEqual(["blocked"], testers())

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
