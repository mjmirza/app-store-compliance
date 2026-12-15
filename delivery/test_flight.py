import argparse
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from flight import flight
from workflow import workflows
from launchtower import published_record, record

NON_GATING = {"additional_qa"}


def check(name, state="pass", **extra):
    return {"name": name, "state": state, **extra}


def step(code, state="waiting"):
    return {"code": code, "state": state, "title": code, "reason": "理由"}


def statuses(result):
    return {item["id"]: item["status"] for item in result["systems"]}


class FlightTest(unittest.TestCase):
    def test_unverified_is_never_complete_and_is_not_a_hold(self):
        for state in ("pending", "stale", "not_checked"):
            result = flight("production", [step("source", "blocked")], [check("source", state)], NON_GATING)
            self.assertEqual(statuses(result)["airframe"], "pending", state)
            self.assertEqual(result["state"], "preparing", state)

    def test_empty_system_is_not_counted_as_complete(self):
        result = flight("production", [step("account")], [check("source"), check("account", "pending")], NON_GATING)
        self.assertEqual(statuses(result), {"airframe": "complete", "payload": "none", "control": "pending", "trial": "none"})
        self.assertIn("2系統のうち1系統", result["headline"])

    def test_observed_problem_holds(self):
        result = flight("production", [step("metadata", "blocked")], [check("metadata", "blocked")], NON_GATING)
        self.assertEqual((result["state"], statuses(result)["payload"]), ("hold", "blocked"))
        self.assertEqual(flight("production", [step("review_feedback", "blocked")], [], NON_GATING)["state"], "hold")

    def test_hold_headline_does_not_name_a_task(self):
        # 次にする作業は journey.next だけが示す。見出しに別の作業名が並ぶと「次」が2つに見える。
        for phase, code in (("test", "distribution"), ("production", "metadata"), ("production", "review_feedback")):
            result = flight(phase, [{**step(code, "blocked"), "title": "固有の作業名"}], [check("metadata", "blocked")], NON_GATING)
            self.assertEqual(result["state"], "hold", (phase, code))
            self.assertNotIn("固有の作業名", result["headline"], (phase, code))
            self.assertIn("対応が必要", result["headline"], (phase, code))

    def test_store_wait_approval_and_publication_stay_distinct(self):
        checks = [check(name) for name in ("source", "metadata", "account", "device")]
        for code, expected in (("review", "countdown"), ("approval", "go"), ("publication", "confirming"),
                               ("complete", "launched")):
            self.assertEqual(flight("production", [step(code)], checks, NON_GATING)["state"], expected)

    def test_test_flight_is_not_a_launch(self):
        result = flight("test", [step("test_complete", "complete")], [], NON_GATING, flown=True)
        self.assertEqual((result["state"], statuses(result)["trial"]), ("hopped", "complete"))
        waiting = flight("test", [step("installation")], [check("device")], NON_GATING)
        self.assertEqual(statuses(waiting)["trial"], "partial")

    def test_unknown_check_is_kept_and_non_gating_does_not_block(self):
        checks = [check("account"), check("something_new", "pending"), check("qa", "pending", category="additional_qa")]
        result = flight("production", [step("something_new")], checks, NON_GATING)
        self.assertEqual((statuses(result)["control"], statuses(result)["trial"]), ("partial", "none"))


class TruthTest(unittest.TestCase):
    def test_review_with_unverified_systems_is_not_a_countdown(self):
        result = flight("production", [step("review")], [check("source", "pending")], NON_GATING)
        self.assertEqual(result["state"], "reviewing")
        self.assertIn("1系統のうち0系統", result["headline"])

    def test_review_without_any_checked_system_is_not_a_countdown(self):
        # 確認対象が0件なら「全系統が点検済み」とは言えない。
        for checks in ([], [check("qa", "pass", category="additional_qa")], [check("publication")]):
            result = flight("production", [step("review")], checks, NON_GATING)
            self.assertEqual(result["state"], "reviewing", checks)
            self.assertNotIn("カウントダウン", result["headline"], checks)

    def test_review_with_every_system_checked_is_a_countdown(self):
        result = flight("production", [step("review")], [check("source"), check("account")], NON_GATING)
        self.assertEqual((result["state"], result["label"]), ("countdown", "カウントダウン"))

    def test_held_or_never_installed_test_does_not_fly(self):
        result = flight("test", [step("test_complete", "complete")], [], NON_GATING)
        self.assertEqual((result["state"], statuses(result)["trial"]), ("recorded", "pending"))

    def test_publication_stays_after_later_checks_go_stale(self):
        result = flight("production", [step("source", "blocked")], [check("source", "stale")], NON_GATING, published=True)
        self.assertEqual(result["state"], "launched")
        self.assertIn("確認済みでないもの", result["reason"])
        self.assertEqual(statuses(result)["airframe"], "pending")

    def test_later_problem_is_named_while_preparing(self):
        result = flight("production", [step("source")], [check("source", "pending"), check("metadata", "blocked")], NON_GATING)
        self.assertEqual(result["label"], "打ち上げ準備中・要対応")

    def test_only_a_manual_correction_withdraws_a_publication_record(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE evidence (release, name, digest, state, data, time, PRIMARY KEY(release, name, digest))")
        release = {"id": "r"}

        def add(state, source):
            record(db, release, "publication", "same", state, {"source": source})
            return published_record(db, release)

        self.assertFalse(add("blocked", "apple_public_storefront"))
        self.assertTrue(add("pass", "apple_public_storefront"))
        self.assertTrue(add("blocked", "apple_public_storefront"))
        self.assertFalse(add("blocked", "manual"))

        # この行を持たない以前の公開記録も、同じ条件の再照会で消えない。
        add("pass", "apple_public_storefront")
        db.execute("DELETE FROM evidence WHERE name='published_record'")
        self.assertTrue(add("blocked", "apple_public_storefront"))

    def test_store_mismatch_holds_and_later_problems_stop_the_hop(self):
        self.assertEqual(flight("production", [step("store_build", "blocked")], [], NON_GATING)["state"], "hold")
        result = flight("test", [step("test_complete", "complete")], [check("qa", "blocked")], NON_GATING, flown=True)
        self.assertEqual((result["state"], result["label"]), ("recorded", "要対応"))


class JourneyAgreementTest(unittest.TestCase):
    """発射台のホールドと現在地パネルの要対応は、同じ工程（テスト工程の前提条件を含む）から判定する。"""
    STAGES = {name: [] for name in ("distribution", "participation", "availability", "installation", "qa")}

    def workflow(self, platform, checks, stages=None):
        release = {"id": "r", "app": "a", "platform": platform, "version": "1.0", "build": "1", "track": "internal"}
        state = {"checks": [check(name, value, message="m") for name, value in checks.items()],
                 "testing": {"stages": {**self.STAGES, **(stages or {})}}, "intake": {"saved_at": "t", "fields": []}}
        result = workflows(release, state, {})
        return result["flight"]["test"], result["journey"]["test"]

    def assert_agree(self, platform, checks, stages=None):
        tower, panel = self.workflow(platform, checks, stages)
        attention = next(item["state"] for item in panel["stages"] if item["key"] == panel["current"]) == "attention"
        self.assertEqual(tower["state"] == "hold", attention, (platform, checks, tower["label"], panel["current"]))
        return tower

    def test_blocked_prerequisite_holds_on_both_platforms(self):
        passed = dict.fromkeys(("account", "account_setup", "source", "build_preflight", "artifact"), "pass")
        for name in ("account_setup", "artifact"):
            for platform in ("ios", "android"):
                tower = self.assert_agree(platform, {**passed, name: "blocked"})
                self.assertEqual(tower["state"], "hold", (platform, name))

    def test_unconfirmed_prerequisite_before_a_blocked_distribution_is_not_a_hold(self):
        # 現在地パネルが「先にアカウントを確認する」と示している間は、発射台もホールドと言わない。
        checks = {**dict.fromkeys(("account_setup", "source", "build_preflight", "artifact"), "pass"), "account": "pending"}
        tower = self.assert_agree("ios", checks, {"distribution": [{"outcome": "blocked", "note": "n"}]})
        self.assertEqual(tower["label"], "打ち上げ準備中・要対応")


class StoreResultAgreementTest(unittest.TestCase):
    """ストアで読み戻した版の状態を、発射台（flight）と現在地パネル（journey）が同じように伝える。
    試運転（2026-12-14）では、審査中・公開済みでも現在地が「最初の質問に答える」のまま、承認済みで発射台が準備中に戻った。"""
    TARGETS = {
        "android": ({"bundle": "org.example.fixture", "store_id": "org.example.fixture", "provider": "google",
                     "play_console_developer_id": "111", "play_console_app_id": "222"},
                    "https://play.google.com/console/u/0/developers/111/app/222/app-dashboard"),
        "ios": ({"bundle": "org.example.fixture", "store_id": "1234567890"},
                "https://appstoreconnect.apple.com/apps/1234567890/distribution"),
    }

    def status_after(self, platform, *values):
        from launchtower import ROOT, database, execute, save_config
        target, console = self.TARGETS[platform]
        with tempfile.TemporaryDirectory() as name, database(Path(name)) as db:
            save_config(db, "profiles", {"id": "fixture", "name": "F", "repo": str(ROOT), "targets": {platform: {
                "platform": platform, "locales": ["ja-JP"], "build_method": "ci", **target}}})
            release = {"id": f"fixture/{platform}/1.0.0/5/production", "app": "fixture", "platform": platform,
                       "version": "1.0.0", "build": "5", "track": "production", "regions": ["JP"]}
            save_config(db, "releases", release)

            def call(command, **extra):
                return execute(Path(name), db, argparse.Namespace(command=command, id=release["id"], **extra))
            for value in values:
                call("record-store-state", item="release", value=value, source=console, note=None, version="1.0.0", build="5")
            workflow = call("status")["workflow"]
            return workflow["flight"]["production"], workflow["journey"]["production"]

    def test_each_store_result_moves_the_tower_and_the_panel_together(self):
        # 開始時の確認リストは未回答、手元の確認も未完了のまま。ストアの結果が両方の先頭に立つ。
        expected = {"in_review": ("reviewing", "review", "review"), "approved": ("go", "publish", "approval"),
                    "rejected": ("hold", "review", "review_feedback"), "published": ("confirming", "publish", "publication")}
        for platform in self.TARGETS:
            for value, (state, stage, code) in expected.items():
                tower, panel = self.status_after(platform, value)
                self.assertEqual((tower["state"], panel["current"], panel["next"]["code"]), (state, stage, code),
                                 (platform, value, tower["label"]))
                here = next(item["state"] for item in panel["stages"] if item["key"] == panel["current"])
                self.assertEqual(tower["state"] == "hold", here == "attention", (platform, value))

    def test_rejection_after_approval_is_a_no_go(self):
        tower, panel = self.status_after("ios", "approved", "rejected")
        self.assertEqual((tower["label"], panel["next"]["code"]), ("NO-GO", "review_feedback"))


class FreshReleaseTest(unittest.TestCase):
    def test_just_registered_release_is_preparing_not_hold(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            targets = {name: {"bundle": "org.example.f", "build_method": "ci"} for name in ("ios", "android")}
            files = {"profile": {"id": "f", "name": "F", "repo": str(root), "targets": targets}}
            files.update({name: {"app": "f", "version": "1.0", "build": "1", "platform": name, "track": "production",
                                 "price": "free"} for name in targets})
            for name, data in files.items():
                (root / f"{name}.json").write_text(json.dumps(data))

            def run(*args):
                command = [sys.executable, str(Path(__file__).with_name("launchtower.py")), "--workspace", str(root / "w"), *args]
                return json.loads(subprocess.run(command, capture_output=True, text=True, check=True).stdout)

            run("register", str(root / "profile.json"))
            for name in targets:
                run("release", str(root / f"{name}.json"))
            for release in run("list")["releases"]:
                for phase, result in release["workflow"]["flight"].items():
                    self.assertEqual(result["state"], "preparing", (release["platform"], phase, result["headline"]))
                    self.assertNotIn("blocked", statuses(result).values(), (release["platform"], phase))
                    # 監査できなかった（Gitでない）ソースは未確認。発射台が要対応と言わないものを、現在地も要対応と数えない。
                    panel = release["workflow"]["journey"][phase]
                    self.assertFalse([item["key"] for item in panel["stages"] if item["attention"] or item["state"] == "attention"],
                                     (release["platform"], phase))


if __name__ == "__main__":
    unittest.main()


class TrialProgressTest(unittest.TestCase):
    """テスト記録が途中まで合格したら、試験は一部確認として進んで見える。完了の判定は変えない。"""
    STAGES = {name: [] for name in ("distribution", "participation", "availability", "installation", "qa")}

    def run_workflow(self, release, stages=None, **testing):
        state = {"checks": [check("source", "pending", message="m")], "regions": [],
                 "testing": {"stages": {**self.STAGES, **(stages or {})}, **testing},
                 "intake": {"saved_at": "t", "fields": []}}
        return workflows({"id": "r", "app": "a", "version": "1.0", "build": "1", **release}, state, {})

    def test_partial_records_move_the_trial_system(self):
        release = {"platform": "ios", "track": "production", "test_plan": {"phone": ["login", "purchase"]}}
        empty = self.run_workflow(release)["flight"]["test"]
        self.assertEqual(statuses(empty)["trial"], "pending")
        joined = {"participation": [{"device": "phone", "outcome": "pass"}],
                  "availability": [{"device": "phone", "outcome": "pass"}]}
        result = self.run_workflow(release, joined)["flight"]["test"]
        trial = next(item for item in result["systems"] if item["id"] == "trial")
        self.assertEqual((trial["status"], trial["passed"]), ("partial", 2))
        # 操作確認の一部だけでは、まだ完了ではない。
        partway = {**joined, "installation": [{"device": "phone", "outcome": "pass", "version": "1.0", "build": "1"}],
                   "qa": [{"device": "phone", "operation": "login", "outcome": "pass"}]}
        self.assertEqual(statuses(self.run_workflow(release, partway)["flight"]["test"])["trial"], "partial")

    def test_blocked_record_still_reads_as_attention(self):
        release = {"platform": "ios", "track": "production", "test_plan": {"phone": ["login"]}}
        stages = {"participation": [{"device": "phone", "outcome": "blocked", "note": "見つからない"}]}
        self.assertEqual(statuses(self.run_workflow(release, stages)["flight"]["test"])["trial"], "blocked")

    def test_progress_never_completes_before_the_record_is_complete(self):
        self.assertEqual(statuses(flight("test", [step("qa")], [], NON_GATING, progress=["pass", "pass"]))["trial"],
                         "partial")
        done = flight("test", [step("test_complete", "complete")], [], NON_GATING, flown=True, progress=["pass", "pending"])
        self.assertEqual(statuses(done)["trial"], "complete")


class DefaultPhaseTest(unittest.TestCase):
    """本番の版は、テスト配信に手を付けるまで本番配信のタブで開く。"""
    STAGES = TrialProgressTest.STAGES

    def default(self, release, stages=None, **testing):
        state = {"checks": [check("source", "pending", message="m")], "regions": [],
                 "testing": {"stages": {**self.STAGES, **(stages or {})}, **testing},
                 "intake": {"saved_at": "t", "fields": []}}
        return workflows({"id": "r", "app": "a", "version": "1.0", "build": "1", **release}, state, {})["default_phase"]

    def test_production_only_release_opens_production(self):
        self.assertEqual(self.default({"platform": "ios", "track": "production"}), "production")

    def test_started_testing_opens_test(self):
        release = {"platform": "ios", "track": "production"}
        self.assertEqual(self.default({**release, "test_plan": {"phone": ["login"]}}), "test")
        self.assertEqual(self.default(release, invite="https://testflight.apple.com/join/x"), "test")
        self.assertEqual(self.default(release, {"participation": [{"device": "phone", "outcome": "pass"}]}), "test")

    def test_test_track_still_opens_test(self):
        self.assertEqual(self.default({"platform": "android", "track": "internal"}), "test")
