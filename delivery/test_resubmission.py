"""A submission whose answer was lost, and one App Review returned, against a pretend App Store Connect that keeps state."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

import launchtower
from launchtower import database, dispatch_store, execute, save_config
from stores import Apple, StoreError
import workflow

TARGET = {"platform": "ios", "bundle": "org.example.fixture", "store_id": "42", "locales": ["ja"], "build_method": "ci"}
TERMS = {"store_territories": ["JPN"], "store_price_schedule": {"base_territory": "JPN", "prices": []}}


class Connect:
    """One app version and its review submissions. Only the writes a resubmission needs are answered."""

    def __init__(self):
        self.version, self.build = "READY_FOR_REVIEW", "7"
        self.submissions = {"s1": {"state": "READY_FOR_REVIEW", "submittedDate": None, "item": "READY_FOR_REVIEW"}}
        self.writes, self.lose, self.refuse = [], None, None

    def request(self, path, method="GET", data=None, params=None):
        if method != "GET":
            return self.write(path, method, data)
        if path == "/v1/apps/42":
            return {"data": {"id": "42", "attributes": {"bundleId": TARGET["bundle"]}}}
        if path == "/v1/appStoreVersions/v1/build":
            return {"data": {"id": "b" + self.build, "attributes": {"version": self.build, "processingState": "VALID"}}}
        if found := re.fullmatch(r"/v1/reviewSubmissions/(\w+)", path):
            return {"data": self.row(found[1])}
        if path.endswith("/preReleaseVersion"):
            return {"data": {"attributes": {"version": "1.0", "platform": "IOS"}}}
        raise AssertionError(path)

    def row(self, name):
        one = self.submissions[name]
        return {"id": name, "attributes": {"platform": "IOS", "state": one["state"], "submittedDate": one["submittedDate"]}}

    def elements(self, path, params=None):
        if path == "/v1/apps/42/appStoreVersions":
            return [{"id": "v1", "attributes": {"platform": "IOS", "versionString": "1.0", "appVersionState": self.version,
                                                "releaseType": "MANUAL"}}]
        if path == "/v1/reviewSubmissions":
            return [self.row(name) for name in self.submissions]
        if found := re.fullmatch(r"/v1/reviewSubmissions/(\w+)/items", path):
            item = self.submissions[found[1]]["item"]
            return [{"id": "i-" + found[1], "attributes": {"state": item},
                     "relationships": {"appStoreVersion": {"data": {"type": "appStoreVersions", "id": "v1"}}}}] if item else []
        if path == "/v1/builds":
            return [{"id": "b" + params["filter[version]"], "attributes": {"version": params["filter[version]"], "processingState": "VALID"}}]
        if path.endswith("/buildUploads"):
            return []
        raise AssertionError(path)

    def write(self, path, method, data):
        attributes = data["data"].get("attributes") or {}
        self.writes.append((path, attributes))
        if self.refuse:
            raise self.refuse
        if found := re.fullmatch(r"/v1/reviewSubmissionItems/i-(\w+)", path):
            self.submissions[found[1]]["item"] = "READY_FOR_REVIEW"
            return {}
        name = re.fullmatch(r"/v1/reviewSubmissions/(\w+)", path)[1]
        if self.lose != "request":
            self.send(name)
        if self.lose:
            raise StoreError("ストアとの通信結果を確認できません。再照会してください。", True)
        return {}

    def send(self, name="s1"):
        self.submissions[name].update(state="WAITING_FOR_REVIEW", submittedDate=datetime.now(timezone.utc).isoformat())
        self.version = "WAITING_FOR_REVIEW"

    def reject(self, name="s1"):
        self.submissions[name].update(state="UNRESOLVED_ISSUES", item="REJECTED")
        self.version = "REJECTED"

    @property
    def sent(self):
        return [path for path, attributes in self.writes if attributes.get("submitted")]


class ResubmissionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        opened = database(self.folder)
        self.db = opened.__enter__()
        self.addCleanup(opened.__exit__, None, None, None)
        save_config(self.db, "profiles", {"id": "app", "name": "App", "repo": str(self.folder), "targets": {"ios": TARGET}})
        self.release = self.register("7")
        self.connect = Connect()
        self.apple = Apple.__new__(Apple)
        self.apple.client, self.apple.target, self.apple.app = self.connect, TARGET, "42"
        for name, value in (("configured_territories", TERMS["store_territories"]), ("price_schedule", TERMS["store_price_schedule"]),
                            ("localizations", {})):
            stub = patch.object(self.apple, name, return_value=value)
            stub.start()
            self.addCleanup(stub.stop)

    def register(self, build):
        release = {"id": f"app/ios/1.0/{build}/production", "app": "app", "platform": "ios", "track": "production", "version": "1.0",
                   "build": build, "price": "free", "regions": ["JP"], "purchases": False, "publication": "manual"}
        save_config(self.db, "releases", release)
        return release

    def submit(self, **options):
        state = {key: "x" for key in ("app", "platform", "bundle", "store_id", "version", "build", "track", "console")}
        state.update(checks=[], images=[], readbacks={}, regions=["JP"])
        # The packet is built from files; what it contains has its own tests.
        with patch("launchtower.packet_sections", return_value=[]):
            return dispatch_store(self.db, self.release, "submit", self.apple, state, {"metadata": "m"}, options.pop("approval", None),
                                  TARGET, **options)

    def approve(self):
        self.submit(approval=self.submit()["confirmation"], save_approval=True)

    def send(self):
        return self.submit(use_approval=True)

    def later(self, **passed):
        """Let time pass for the requests already recorded."""
        for row in self.db.execute("SELECT rowid, time FROM operations").fetchall():
            earlier = datetime.fromisoformat(row["time"]) - timedelta(**passed)
            self.db.execute("UPDATE operations SET time=? WHERE rowid=?", (earlier.isoformat(), row["rowid"]))

    def states(self, action="submit"):
        return sorted(row["state"] for row in launchtower.history(self.db, self.release, action))

    def read(self, release=None):
        with patch("readback.Apple", return_value=self.apple):
            return launchtower.read_apple_results(self.db, launchtower.fetch(self.db, "profiles", "app"), release or self.release)

    def record(self, release=None, **given):
        return execute(self.folder, self.db, argparse.Namespace(
            command="record-rejection", id=(release or self.release)["id"], **{"guideline": None, "note": "", "fixed": None, **given}))

    # --- the answer was lost

    def lost(self, how):
        self.approve()
        self.connect.lose = how
        with self.assertRaisesRegex(StoreError, "通信結果"):
            self.send()
        self.connect.lose = None
        self.assertEqual(["unknown"], self.states())

    def test_a_request_the_store_never_got_is_sent_again_with_the_same_approval(self):
        self.lost("request")
        with self.assertRaisesRegex(StoreError, "まだ反映されていません。.*分待って"):
            self.send()
        self.assertEqual(1, len(self.connect.sent))
        self.later(minutes=11)
        self.assertEqual("received", self.send()["state"])
        self.assertEqual(["/v1/reviewSubmissions/s1"] * 2, self.connect.sent)
        self.assertEqual("received", self.send()["state"])
        self.assertEqual(2, len(self.connect.sent))

    def test_a_request_the_store_did_get_is_never_sent_again(self):
        self.lost("answer")
        self.later(days=2)
        self.assertEqual("received", self.send()["state"])
        self.assertEqual(1, len(self.connect.sent))

    def test_a_changed_version_or_submission_stays_unsettled(self):
        self.lost("request")
        self.later(days=1)
        for change in ({"build": "8"}, {"submissions": {"s1": {"state": "COMPLETE", "submittedDate": None, "item": "REMOVED"}}}):
            with patch.multiple(self.connect, **change), self.assertRaisesRegex(StoreError, "確定できません"):
                self.send()
        self.assertEqual(["unknown"], self.states())
        self.assertEqual(1, len(self.connect.sent))

    def test_without_an_approval_the_request_is_closed_but_not_repeated(self):
        plan = self.submit()
        self.connect.lose = "request"
        with self.assertRaises(StoreError):
            self.submit(approval=plan["confirmation"])
        self.later(minutes=11)
        self.assertEqual("confirmation_required", self.send()["state"])
        self.assertEqual(["not_sent"], self.states())
        self.assertEqual(1, len(self.connect.sent))

    # --- App Review returned it

    def returned(self):
        self.approve()
        self.send()
        self.connect.reject()
        self.read()

    def ready(self):
        self.record(guideline="2.1", fixed="サンプルの起動時の停止を直した。")
        self.apple.review_draft(self.apple.status(self.release), create=True)

    def test_a_returned_version_goes_back_in_the_same_submission_after_a_new_approval(self):
        self.returned()
        with self.assertRaisesRegex(StoreError, "review-draft"):
            self.send()
        self.ready()
        self.assertEqual({"resolved": True}, self.connect.writes[-1][1])
        plan = self.send()
        self.assertEqual("approval_changed", plan["state"])
        self.assertEqual(1, len(self.connect.sent))
        self.approve()
        self.assertEqual("received", self.send()["state"])
        self.assertEqual(["/v1/reviewSubmissions/s1"] * 2, self.connect.sent)
        self.assertEqual(["s1"], list(self.connect.submissions))

    def test_the_fix_is_in_what_the_person_approves(self):
        self.returned()
        self.ready()
        with patch("launchtower.packet_sections", return_value=[]):
            shown = launchtower.review_sections(self.db, TARGET, self.release, {"readbacks": {}}, "submit", "m")
        self.assertEqual(["2.1", "サンプルの起動時の停止を直した。"], [row["value"] for row in shown[-1]["rows"]])

    def test_a_second_rejection_needs_its_own_fix(self):
        self.returned()
        self.ready()
        self.approve()
        self.send()
        self.connect.reject()
        self.read()
        self.assertIsNone(launchtower.rejection_fix(self.db, TARGET, self.release))
        with self.assertRaisesRegex(ValueError, "指摘番号"):
            self.record(fixed="別の箇所も直した。")
        self.record(guideline="5.1.1", fixed="別の箇所も直した。")
        self.assertEqual(["5.1.1"], launchtower.rejection_fix(self.db, TARGET, self.release)["guidelines"])

    def test_a_lost_resubmission_is_not_taken_for_a_new_rejection(self):
        self.returned()
        self.ready()
        self.approve()
        self.connect.lose = "request"
        with self.assertRaises(StoreError):
            self.send()
        self.connect.lose = None
        self.assertEqual("REJECTED", self.connect.version)
        with self.assertRaisesRegex(StoreError, "まだ反映されていません"):
            self.send()
        self.later(minutes=11)
        self.assertEqual("received", self.send()["state"])
        self.assertEqual(3, len(self.connect.sent))

    def test_a_refused_resolve_names_the_screen_and_sends_nothing(self):
        self.returned()
        self.connect.refuse = StoreError("ストアAPIのHTTP 409。", False, 409)
        with self.assertRaisesRegex(StoreError, "Add for Review"):
            self.ready()
        self.assertEqual(1, len(self.connect.sent))

    def test_a_fix_needs_a_rejection_that_was_read_and_holds_no_address(self):
        with self.assertRaisesRegex(ValueError, "--store"):
            self.record(guideline="2.1", fixed="直した。")
        self.returned()
        with self.assertRaises(ValueError):
            self.record(guideline="2.1", fixed="person@example.com に連絡した。")
        with self.assertRaisesRegex(ValueError, "--guideline"):
            self.record()
        self.assertEqual([], self.states("rejection-fix"))

    def test_a_version_the_person_withdrew_needs_no_guideline(self):
        self.approve()
        self.send()
        self.connect.version = "DEVELOPER_REJECTED"
        self.connect.submissions["s1"].update(state="COMPLETE", item="REMOVED")
        self.read()
        self.assertEqual("fix_recorded", self.record(fixed="説明文を直してから出し直す。")["state"])
        self.assertEqual(["closed_by_rejection"], self.states())

    def test_review_draft_refuses_a_returned_version_without_a_fix(self):
        self.returned()
        with patch("stores.Apple", return_value=self.apple), patch("launchtower.snapshot", return_value=({"checks": []}, {"storefront": "s"})), \
                self.assertRaisesRegex(ValueError, "--fixed"):
            execute(self.folder, self.db, argparse.Namespace(command="review-draft", id=self.release["id"]))
        self.record(guideline="2.1", fixed="直した。")
        with patch("stores.Apple", return_value=self.apple), patch("launchtower.snapshot", return_value=({"checks": []}, {"storefront": "s"})):
            self.assertEqual({"draft": "s1"}, execute(self.folder, self.db, argparse.Namespace(command="review-draft", id=self.release["id"])))

    def test_a_rebuilt_version_uses_the_notes_of_the_rejected_build(self):
        self.returned()
        self.record(guideline="2.1")
        rebuilt = self.register("8")
        self.read(rebuilt)
        self.assertEqual(["2.1"], self.record(rebuilt, fixed="作り直した。")["guidelines"])

    # --- what resume shows

    def steps(self, release, fixed, build="7", checks=()):
        state = {"checks": list(checks), "regions": ["JP"], "rejection_fixed": fixed, "intake": {"saved_at": "x", "fields": []},
                 "draft_settings": {"api_ready": True, "upload_ready": True, "listing_verified": True, "review_verified": False}}
        receipt = {"outcome": "observed", "state": "REJECTED", "build": build, "build_state": "VALID", "source": "app_store_connect_api"}
        rows = workflow.production_steps(release, state, receipt)
        state["checks"] = [{"name": name, "state": "pass"} for name in ("metadata", "screenshots")]
        return [item["code"] for item in rows + workflow.draft_steps(release, state, receipt, "production")]

    def test_resume_moves_on_only_after_the_fix_is_recorded(self):
        self.assertEqual(["review_feedback"], self.steps(self.release, False))
        self.assertEqual(["approval", "review_draft"], self.steps(self.release, True))

    def test_a_rebuilt_version_is_offered_for_upload_in_place_of_the_rejected_build(self):
        rebuilt = self.register("8")
        self.assertNotIn("upload_build", self.steps(rebuilt, False))
        self.assertIn("upload_build", self.steps(rebuilt, True))


if __name__ == "__main__":
    unittest.main()
