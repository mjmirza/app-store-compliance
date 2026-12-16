"""Sending an update of a published Google Play app for review through the Play API. Play is always a fake here."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from builds import digest
import launchtower
from stores import Google, StoreError
import workflow

LIVE = "RELEASE_LIFECYCLE_STATE_PUBLISHED"
REVIEW = "RELEASE_LIFECYCLE_STATE_IN_REVIEW"
LISTING = {"title": "name", "shortDescription": "short_description", "fullDescription": "full_description"}


class Play:
    """Edits, tracks and what the store shows. `fail` maps the end of a path to the error it answers once."""
    def __init__(self, sha):
        self.sha, self.edits, self.calls, self.fail, self.number = sha, {}, [], {}, 0
        self.live = [{"versionCodes": ["6"], "name": "1.1", "status": "completed"}]
        self.pictures = [{"sha256": "f" * 64}]
        self.shown = {"6": LIVE}

    def request(self, path, method="GET", data=None, params=None, media=None):
        self.calls.append((method, path.split("/com.example.app", 1)[1], params))
        for ending in [key for key in self.fail if path.endswith(key)]:
            raise self.fail.pop(ending)
        if path.endswith("/tracks/production/releases"):
            return {"releases": [{"track": "production", "releaseLifecycleState": state, "activeArtifacts": [{"versionCode": build}]}
                                 for build, state in self.shown.items()]}
        if path.endswith("/edits"):
            self.number += 1
            self.edits = {f"e{self.number}": {"releases": list(self.live), "images": list(self.pictures), "listing": {"video": "v"}}}
            return {"id": f"e{self.number}"}
        name = path.split("/edits/")[1].split("/")[0].split(":")[0]
        if name not in self.edits:
            raise StoreError("なし", status=404)
        edit = self.edits[name]
        if path.endswith(":commit"):
            self.live, self.pictures, self.edits = edit["releases"], edit["images"], {}
            self.shown["7"] = REVIEW
        elif path.endswith("/bundles"):
            return {"versionCode": 7, "sha256": self.sha} if method == "POST" else {"bundles": []}
        elif path.endswith("phoneScreenshots"):
            if method == "DELETE":
                edit["images"] = []
            if method == "POST":
                edit["images"].append({"sha256": digest(media[0])})
            return {"images": edit["images"]}
        elif "/listings/" in path:
            if method == "PUT":
                edit["listing"] = data
            return edit["listing"]
        elif path.endswith("/tracks/production"):
            if method == "PUT":
                edit["releases"] = data["releases"]
            return {"track": "production", "releases": edit["releases"]}
        return {}

    def commits(self):
        return [params for method, path, params in self.calls if path.endswith(":commit")]


class Fixture(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "ja-JP").mkdir()
        for name in LISTING.values():
            (root / "ja-JP" / (name + ".txt")).write_text(name)
        (root / "app.aab").write_bytes(b"aab")
        (root / "shot.png").write_bytes(b"png")
        sha = digest(root / "app.aab")
        self.release = {"id": "app/android/1.2/7/production", "app": "app", "platform": "android", "version": "1.2", "build": "7",
                        "track": "production", "artifact": str(root / "app.aab"), "metadata": str(root), "first": False,
                        "publication": "automatic", "price": "free", "regions": ["JP"], "purchases": False}
        self.images = [{"locale": "ja-JP", "slot": "phone", "order": 1, "path": str(root / "shot.png"), "sha256": digest(root / "shot.png")}]
        self.state = {"app": "app", "platform": "android", "bundle": "com.example.app", "store_id": "com.example.app", "version": "1.2",
                      "build": "7", "track": "production", "checks": [{"name": "artifact", "state": "pass", "sha256": sha}],
                      "images": self.images, "console": "", "store": "Google Play", "readbacks": {}}
        self.play, self.managed = Play(sha), None
        database = launchtower.database(root / "workspace")
        self.db = database.__enter__()
        self.addCleanup(database.__exit__, None, None, None)
        launchtower.save_config(self.db, "releases", self.release)

    def dispatch(self, approval=None, action="submit"):
        adapter = Google.__new__(Google)
        adapter.app, adapter.client = "com.example.app", self.play
        if launchtower.play_production({"play_staging": True}, self.release):
            adapter.plan(self.release, self.images, ["ja-JP"], self.state["checks"][0]["sha256"], self.managed)
        return launchtower.dispatch_store(self.db, self.release, action, adapter, self.state, {"metadata": "m"}, approval)

    def send(self):
        return self.dispatch(self.dispatch()["confirmation"])

    def request(self):
        return launchtower.history(self.db, self.release, "submit")[0]


class SubmitTests(Fixture):
    def test_nothing_is_written_before_the_approval_and_the_approved_content_is_sent(self):
        asked = self.dispatch()
        self.assertEqual("confirmation_required", asked["state"])
        self.assertIn("自動で公開", asked["summary"]["after_review"])
        self.assertEqual(["6"], asked["summary"]["play_release"]["replaces"])
        self.assertEqual({"GET"}, {method for method, _, _ in self.play.calls})
        result = self.dispatch(asked["confirmation"])
        self.assertEqual(("received", REVIEW), (result["state"], result["remote"]["state"]))
        self.assertEqual([{"changesInReviewBehavior": "ERROR_IF_IN_REVIEW"}], self.play.commits())
        self.assertEqual([{"versionCodes": ["7"], "name": "1.2", "status": "completed"}], self.play.live)
        self.assertEqual([{"sha256": self.images[0]["sha256"]}], self.play.pictures)
        self.assertEqual("received", self.dispatch(asked["confirmation"])["state"])
        self.assertEqual(1, len(self.play.commits()))

    def test_a_manual_release_needs_managed_publishing_read_as_on(self):
        self.release["publication"] = "manual"
        for self.managed in (None, False):
            with self.assertRaisesRegex(StoreError, "公開の管理"):
                self.dispatch()
        self.managed = True
        self.assertEqual("received", self.send()["state"])

    def test_a_first_release_and_a_version_already_in_the_store_stay_on_the_console(self):
        self.play.shown = {}
        with self.assertRaisesRegex(StoreError, "初回の公開"):
            self.dispatch()
        for state in (REVIEW, LIVE, "RELEASE_LIFECYCLE_STATE_NOT_APPROVED"):
            self.play.shown = {"7": state}
            with self.subTest(state=state), self.assertRaisesRegex(StoreError, "Play Consoleで確認"):
                self.dispatch()
        self.release["first"] = True
        with self.assertRaisesRegex(StoreError, "Play Consoleでの操作"):
            self.dispatch()
        self.assertEqual([], self.play.commits())

    def test_a_failure_before_the_commit_is_never_unknown_and_can_be_sent_again(self):
        approval = self.dispatch()["confirmation"]
        for ending in ("/edits", "/bundles", ":validate"):
            self.play.fail = {ending: StoreError("通信", uncertain=True)}
            with self.subTest(ending=ending), self.assertRaisesRegex(StoreError, "審査には送っていません"):
                self.dispatch(approval)
            self.assertEqual("rejected", self.request()["state"])
        self.assertEqual("received", self.dispatch(approval)["state"])

    def test_a_refused_commit_says_where_to_look(self):
        approval = self.dispatch()["confirmation"]
        self.play.fail = {":commit": StoreError("HTTP 400", status=400)}
        with self.assertRaisesRegex(StoreError, "Publishing overview"):
            self.dispatch(approval)
        self.assertEqual("rejected", self.request()["state"])

    def test_a_lost_answer_is_settled_from_the_store(self):
        approval = self.dispatch()["confirmation"]
        self.play.fail = {":commit": StoreError("通信", uncertain=True)}
        with self.assertRaises(StoreError):
            self.dispatch(approval)
        self.assertEqual(("unknown", "e1"), (self.request()["state"], json.loads(self.request()["data"])["edit"]))
        with self.assertRaisesRegex(StoreError, "分待ってから"):
            self.dispatch(approval)
        with self.db:
            self.db.execute("UPDATE operations SET time=?", ((datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),))
        self.assertEqual("received", self.dispatch(approval)["state"])

    def test_a_lost_answer_after_a_real_commit_is_never_sent_twice(self):
        approval = self.dispatch()["confirmation"]
        self.play.fail = {":commit": StoreError("通信", uncertain=True)}
        with self.assertRaises(StoreError):
            self.dispatch(approval)
        with self.db:
            self.db.execute("UPDATE operations SET time=?", ((datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),))
        self.play.edits = {}
        with self.assertRaisesRegex(StoreError, "確定できません"):
            self.dispatch(approval)
        self.play.shown["7"] = REVIEW
        self.dispatch(action="store-status")
        self.assertEqual("received", self.request()["state"])

    def test_a_staged_rollout_is_left_to_the_person(self):
        self.play.live = [{"versionCodes": ["6"], "name": "1.1", "status": "inProgress", "userFraction": 0.1}]
        with self.assertRaisesRegex(StoreError, "別の配信"):
            self.send()
        self.assertEqual([], self.play.commits())


class CommandTests(Fixture):
    """The same submission through the command line: only the local checks and Play itself are stand-ins."""
    def setUp(self):
        super().setUp()
        self.workspace = Path(self.release["metadata"]) / "workspace"
        launchtower.save_config(self.db, "profiles", {"id": "app", "name": "App", "repo": self.release["metadata"], "targets": {"android": {
            "platform": "android", "bundle": "com.example.app", "store_id": "com.example.app", "build_method": "gradle", "provider": "Example",
            "play_console_developer_id": "123", "play_console_app_id": "456", "locales": ["ja-JP"]}}})

    def call(self, *argv):
        with patch.object(launchtower, "snapshot", lambda *_, **__: (self.state, {"metadata": "m", "storefront": "s"})), \
             patch("stores.Client", lambda *_: self.play):
            return launchtower.run_parsed(launchtower.parse(["--workspace", str(self.workspace), *argv]))

    def test_from_switching_it_on_to_the_review(self):
        self.release["publication"] = "manual"
        launchtower.save_config(self.db, "releases", self.release)
        identifier = self.release["id"]
        self.assertEqual("console_required", self.call("draft", identifier)[1]["state"])
        self.assertTrue(self.call("play-api", "app", "--set", "on")[1]["play_api"]["enabled"])
        code, drafted = self.call("draft", identifier)
        self.assertEqual((0, "uncommitted_edit_verified"), (code, drafted.get("state")), drafted)
        self.assertEqual([], self.play.commits())
        self.assertIn("公開の管理", self.call("submit", identifier)[1]["error"])
        url = "https://play.google.com/console/u/0/developers/123/app/456/publishing"
        self.assertEqual(1, self.call("record-store-state", identifier, "managed_publishing", "--value", "complete", "--source", url)[0])
        code, recorded = self.call("record-store-state", identifier, "managed_publishing", "--value", "on", "--source", url)
        self.assertEqual(0, code, recorded)
        asked = self.call("submit", identifier)[1]
        self.assertEqual("confirmation_required", asked.get("state"), asked)
        self.assertEqual("approval_saved", self.call("submit", identifier, "--save-approval", asked["confirmation"])[1]["state"])
        self.assertEqual([], self.play.commits())
        self.assertEqual("received", self.call("submit", identifier, "--use-approval")[1]["state"])
        self.assertEqual(1, len(self.play.commits()))

    def test_an_old_reading_of_managed_publishing_is_not_relied_on(self):
        target = {"platform": "android", "bundle": "com.example.app", "store_id": "com.example.app"}
        _, scope = launchtower.store_state_scopes(target, self.release)
        for hours, expected in ((1, True), (25, None)):
            launchtower.storestate.save(self.db, self.release, scope, "managed_publishing", "on", "x", "", "",
                                        (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat())
            self.assertIs(expected, launchtower.managed_publishing(self.db, target, self.release))


class StepTests(unittest.TestCase):
    release = {"id": "app/android/1.2/7/production", "platform": "android", "track": "production", "build": "7", "version": "1.2",
               "publication": "manual"}

    def codes(self, managed=None, edit="validated", open_check=None, enabled=True, remote="not_observed"):
        settings = {"play_production": enabled, "play_staging": enabled, "managed_publishing": managed, "play_edit_state": edit,
                    "api_ready": True}
        checks = [{"name": name, "state": "pass"} for name in ("metadata", "screenshots", "artifact", "source", "account")]
        if open_check:
            checks.append({"name": open_check, "state": "pending", "message": "x"})
        state = {"checks": checks, "draft_settings": settings, "intake": {"saved_at": "x"}, "store_states": [], "regions": []}
        receipt = {"outcome": "observed", "state": remote}
        return ([row["code"] for row in workflow.production_steps(self.release, state, receipt)],
                [row["code"] for row in workflow.draft_steps(self.release, state, receipt, "production")])

    def test_the_draft_then_managed_publishing_then_the_approval(self):
        self.assertIn("play_edit", self.codes(edit=None)[1])
        self.assertIn("play_edit", self.codes(edit="changed")[1])
        self.assertEqual((["managed_publishing"], []), self.codes())
        self.assertEqual((["approval"], []), self.codes(managed=True))
        self.assertEqual((["store_build"], ["local_draft"]), self.codes(managed=True, enabled=False))


if __name__ == "__main__":
    unittest.main()
