import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from journey import STAGES, journey

NON_GATING = {"additional_qa"}
KEYS = [key for key, _ in STAGES]


def step(code, owner="operator", state="waiting", **extra):
    return {"code": code, "title": code, "owner": owner, "state": state, **extra}


def states(result):
    return [item["state"] for item in result["stages"]]


class JourneyTest(unittest.TestCase):
    def check(self, result, current, turn, next_code, expected):
        self.assertEqual([item["key"] for item in result["stages"]], KEYS)
        self.assertEqual((result["current"], result["turn"], result["next"] and result["next"]["code"]),
                         (current, turn, next_code))
        self.assertEqual(states(result), expected.split())
        self.assertEqual([item["owner"] for item in result["stages"]],
                         [turn if key == current else "none" for key in KEYS])

    def test_normal_progress_points_at_the_earliest_open_stage(self):
        result = journey("production", [step("storefront"), step("artifact"),
                                        step("local_draft", "ai", "ready"), step("screenshots")], NON_GATING)
        self.check(result, "prepare", "ai", "local_draft", "done done current upcoming skipped upcoming upcoming")

    def test_hold_is_attention_and_blocked_work_comes_first(self):
        result = journey("production", [step("source", "ai", "ready"), step("metadata", state="blocked")], NON_GATING)
        self.check(result, "prepare", "operator", "metadata", "done done attention upcoming skipped upcoming upcoming")

    def test_rejection_returns_to_the_earlier_stage(self):
        feedback = step("review_feedback", state="blocked")
        self.check(journey("production", [feedback], NON_GATING), "review", "operator", "review_feedback",
                   "done done done done skipped attention upcoming")
        self.check(journey("production", [feedback, step("metadata", state="blocked")], NON_GATING),
                   "prepare", "operator", "metadata", "done done attention upcoming skipped upcoming upcoming")

    def test_store_and_tester_waits_are_not_our_turn(self):
        review = [step("review", "store"), step("source", "ai", "ready")]
        self.check(journey("production", review, NON_GATING), "review", "store", "review",
                   "done done done done skipped waiting upcoming")
        self.check(journey("test", [step("installation", "tester")], NON_GATING), "test", "tester", "installation",
                   "done done done done waiting skipped skipped")

    def test_approval_for_publication_belongs_to_publish(self):
        for action, expected in (("submit", "review"), ("publish", "publish")):
            approval = step("approval", "owner", command=["approval-packet", "x", "--action", action])
            result = journey("production", [approval], NON_GATING)
            self.assertEqual(result["current"], expected)
            self.assertEqual(result["next"].get("review_summary", False), action == "submit")

    def test_everything_complete(self):
        self.check(journey("production", [step("complete", "none", "complete")], NON_GATING),
                   "publish", "none", None, "done done done done skipped done done")
        self.check(journey("test", [step("test_complete", "none", "complete")], NON_GATING),
                   "test", "none", None, "done done done done done skipped skipped")

    def test_non_gating_work_does_not_pull_the_position_back(self):
        result = journey("production", [step("store_readback", "ai", "ready"),
                                        step("qa", check_category="additional_qa")], NON_GATING)
        self.assertEqual(result["current"], "review")

    def test_unanswered_intake_comes_before_everything(self):
        result = journey("production", [step("account"), step("source", "ai", "ready")], NON_GATING, True)
        self.check(result, "setup", "owner", "intake", "current upcoming upcoming upcoming skipped upcoming upcoming")
        self.assertEqual(result["next"]["title"], "最初の質問に答える")
        # 公開まで確認済みなら、質問が残っていても現在地を戻さない。
        done = journey("production", [step("complete", "none", "complete")], NON_GATING, True)
        self.assertEqual((done["current"], done["next"]), ("publish", None))

    def test_store_result_comes_before_the_unanswered_intake(self):
        # ストアが版を持っている間は、発射台と同じ先頭の工程が現在地になる（試運転で「審査中なのに最初の質問」と出た不具合）。
        cases = ((step("review", "store"), "review", "waiting"),
                 (step("approval", "owner", command=["approval-packet", "x", "--action", "publish"]), "publish", "current"),
                 (step("publication", "ai", "ready"), "publish", "current"),
                 (step("review_feedback", state="blocked"), "review", "attention"))
        for lead, stage, position in cases:
            result = journey("production", [lead, step("metadata"), step("source", "ai", "ready")], NON_GATING, True)
            self.assertEqual((result["current"], result["next"]["code"]), (stage, lead["code"]), lead["code"])
            self.assertEqual(next(item["state"] for item in result["stages"] if item["key"] == stage), position, lead["code"])

    def test_rejection_stays_at_review_when_earlier_work_is_only_unconfirmed(self):
        # 発射台は却下を NO-GO と言う。手前の段階に止まっている工程がなければ、現在地も審査の要対応に置く。
        result = journey("production", [step("review_feedback", state="blocked"), step("screenshots"),
                                        step("source", "ai", "ready")], NON_GATING)
        self.check(result, "review", "operator", "review_feedback", "done done done done skipped attention upcoming")

    def test_next_carries_what_the_screen_needs(self):
        chosen = step("qa", "tester", "blocked", reason="r", resume_when="w", device="Pixel", command=["qa", "x"])
        self.assertEqual(journey("test", [chosen], NON_GATING)["next"],
                         {"code": "qa", "title": "qa", "owner": "tester", "state": "blocked", "reason": "r",
                          "resume_when": "w", "device": "Pixel", "command": ["qa", "x"]})

    def test_store_screen_work_of_the_current_stage_is_listed_together(self):
        steps = [step("account"), step("registration", "owner"), step("source", "ai", "ready"),
                 step("declarations"), step("storefront")]
        following = journey("production", steps, NON_GATING)["next"]
        # The next step first, then the rest of the same stage. Later stages cannot be done on this visit.
        self.assertEqual(following["at_store"], [{"code": "account", "title": "account"},
                                                 {"code": "registration", "title": "registration"}])
        later = journey("production", [step("declarations"), step("checklist"), step("store_declarations", state="complete"),
                                       step("child_law_attestation", "owner", "blocked"), step("storefront")], NON_GATING)["next"]
        self.assertEqual([item["code"] for item in later["at_store"]], ["child_law_attestation", "declarations"])
        # Work that is not the person's, not on a store's screen, or does not gate is left out.
        for chosen in (step("source", "ai", "ready"), step("checklist"), step("review", "store"), step("conditions", "owner")):
            with self.subTest(code=chosen["code"]):
                self.assertNotIn("at_store", journey("production", [chosen, step("account", "ai", "ready")], NON_GATING)["next"])
        extra = step("declarations", check_category="additional_qa")
        self.assertEqual([item["code"] for item in journey("production", [step("store_declarations"), extra], NON_GATING)["next"]["at_store"]],
                         ["store_declarations"])
        self.assertNotIn("at_store", journey("production", [step("account")], NON_GATING, intake_pending=True)["next"])

    def test_later_blocked_work_is_counted_without_moving_the_position(self):
        result = journey("production", [step("source", "ai", "ready"), step("review_feedback", state="blocked"),
                                        step("store_state", state="blocked"), step("upload_build")], NON_GATING)
        self.assertEqual(result["current"], "prepare")
        self.assertEqual([item["attention"] for item in result["stages"]], [0, 0, 0, 0, 0, 2, 0])


class ListedJourneyTest(unittest.TestCase):
    def test_list_carries_a_journey_for_each_phase(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            targets = {name: {"bundle": "org.example.j", "build_method": "ci"} for name in ("ios", "android")}
            files = {"profile": {"id": "j", "name": "J", "repo": str(root), "targets": targets},
                     "ios": {"app": "j", "version": "1.0", "build": "1", "platform": "ios", "track": "production",
                             "price": "free"},
                     "android": {"app": "j", "version": "1.0", "build": "1", "platform": "android",
                                 "track": "internal", "price": "free"}}
            for name, data in files.items():
                (root / f"{name}.json").write_text(json.dumps(data))
            # Git でないフォルダは「監査を取得できない」状態になるので、実際の案件と同じ形にする。
            for command in (["init", "-q"], ["add", "profile.json"],
                            ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "fixture"]):
                subprocess.run(["git", "-C", folder, *command], check=True, capture_output=True)

            def run(*args):
                command = [sys.executable, str(Path(__file__).with_name("launchtower.py")), "--workspace",
                           str(root / "w"), *args]
                return json.loads(subprocess.run(command, capture_output=True, text=True, check=True).stdout)

            run("register", str(root / "profile.json"))
            for name in targets:
                run("release", str(root / f"{name}.json"))
            seen = set()
            for release in run("list")["releases"]:
                workflow = release["workflow"]
                self.assertEqual(set(workflow["journey"]), set(workflow["phases"]))
                for phase, result in workflow["journey"].items():
                    seen.add(phase)
                    self.assertEqual([item["key"] for item in result["stages"]], KEYS)
                    self.assertEqual(sum(state in ("current", "waiting", "attention") for state in states(result)), 1)
                    # 登録直後は開始時の質問が未回答なので、どの phase でもそれが最初の一手。
                    self.assertEqual((result["current"], result["next"]["code"]), ("setup", "intake"),
                                     (release["platform"], phase, result))
                    # 質問の後も、未確認のアカウントはテスト phase でも完了扱いにしない。
                    self.assertNotEqual(result["stages"][1]["state"], "done")
            self.assertEqual(seen, {"test", "production"})


if __name__ == "__main__":
    unittest.main()
