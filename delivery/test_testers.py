import argparse
import contextlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import start as guide
import testers
from launchtower import database, execute

ADDRESS_A, ADDRESS_B = "alice.tester@example.com", "bob.tester@example.com"
SAMPLE = f"{ADDRESS_A}, {ADDRESS_B}\n{ADDRESS_A.upper()} not-an-address"


class TesterTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.folder, self.repo = root / "workspace", root / "app"
        self.repo.mkdir()
        patcher = patch("launchtower.device_inventory", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def start(self, answers=None, **flags):
        args = argparse.Namespace(command="start", answers_json=None if answers is None else json.dumps(answers),
                                  **{"finish": False, "register": False, **flags})
        with database(self.folder) as db:
            return execute(self.folder, db, args)["start"]

    def all_answers(self, **extra):
        values = {"platforms": "android,ios", "app_source": "new", "name": "Simple Timer", "framework": "flutter",
                  "repo": str(self.repo), "bundle": "dev.storegatetest.simpletimer", "bundle_confirm": "yes",
                  "version": "1.0.0", "build": "1", "default_language": "ja", "locales": "ja", "sku": "simple-timer", "package_name": "same", "app_type": "app", "price_type": "free", "purchases": "no", "distribution": "easy",
                  "apple_account": "have", "play_account": "personal", "mac": "no", "pages_place": "later", "contact_public": "pending", "listing_copy": "later",
                  "data": "local", "ads": "no", "age": "general", "sensitive_content": "none", "ugc": "no", "ai": "no",
                  "account_creation": "no", "app_access": "na", "rights": "owned", "encryption": "exempt", "regulated": "none",
                  "apple_category": "PRODUCTIVITY", "copyright_holder": "Example Inc."}
        return self.start({**values, **extra})

    def test_the_testers_are_asked_before_the_first_version_with_the_count_only_for_plan_b(self):
        self.all_answers()
        report = self.start()
        self.assertEqual("testers", report["round"]["key"])
        self.assertEqual(["tester_plan"], [q["key"] for q in report["round"]["questions"]])
        plan = report["round"]["questions"][0]
        self.assertEqual(["self", "others", "pending"], [o["value"] for o in plan["options"]])
        self.assertIn("保存もしません", plan["hint"])
        report = self.start({"tester_plan": "others"})
        self.assertEqual(["tester_count", "tester_emails"], [q["key"] for q in report["round"]["questions"]])
        report = self.start({"tester_plan": "self"})
        self.assertEqual("testers", report["round"]["key"])
        self.assertEqual(["tester_emails"], [q["key"] for q in report["round"]["questions"]])

    def test_plan_a_on_a_personal_play_account_points_to_the_verified_closed_test_rule(self):
        report = self.all_answers(tester_plan="self", tester_emails="ready")
        text = "\n".join(report["notes"])
        self.assertIn("12人以上が14日以上", text)
        self.assertIn("support.google.com/googleplay/android-developer/answer/14151465", text)
        self.assertIn("Apple（TestFlight）", text)
        self.assertIn("未確認", text)

    def test_plan_b_below_the_minimum_is_flagged_and_enough_testers_is_not(self):
        short = self.all_answers(tester_plan="others", tester_count="5", tester_emails="later")
        self.assertTrue(any("最低12人に届きません" in note for note in short["notes"]))
        self.start({"tester_count": "12"})
        enough = self.start()
        self.assertFalse(any("届きません" in note for note in enough["notes"]))

    def test_an_organization_account_waits_are_unconfirmed_and_not_asserted(self):
        report = self.all_answers(play_account="organization", tester_plan="self", tester_emails="later")
        self.assertFalse(any("12人以上が14日以上" in note for note in report["notes"]))
        self.assertTrue(any("組織アカウントの待機条件は未確認" in note for note in report["notes"]))

    def test_an_undecided_plan_is_called_out_and_does_not_block_registration(self):
        report = self.all_answers(tester_plan="pending")
        self.assertEqual("ready", report["state"])
        self.assertTrue(any("テスターが未定" in note for note in report["notes"]))

    def test_an_address_is_refused_everywhere_without_echoing_it_or_saving_it(self):
        for key, value in (("tester_count", ADDRESS_A), ("tester_plan", ADDRESS_A), ("tester_emails", ADDRESS_A)):
            with self.assertRaises(ValueError) as caught:
                self.start({key: value})
            self.assertNotIn("example.com", str(caught.exception))
        self.all_answers(tester_plan="others", tester_count="12", tester_emails="ready")
        self.start(finish=True)
        self.start(register=True)
        for path in self.folder.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"@example.com", path.read_bytes(), str(path.name))

    def test_the_profile_keeps_the_plan_and_count_and_the_procedures_name_the_list(self):
        report = self.all_answers(tester_plan="others", tester_count="12", tester_emails="ready")
        self.assertTrue(any("simple-timer-testers" in step["text"] for step in report["procedures"]))
        self.assertTrue(any(step["who"] == "person" and "ストア画面に入力する直前" in step["text"] for step in report["procedures"]))
        self.start(finish=True)
        written = json.loads((self.folder / "starts" / "simple-timer" / "profile.json").read_text())
        for platform in ("android", "ios"):
            self.assertEqual(("others", "12", "ready"), tuple(written["targets"][platform][k] for k in ("tester_plan", "tester_count", "tester_emails")))
        self.assertEqual("registered", self.start(register=True)["state"])

    def test_resume_shows_the_testers_as_undecided_and_clears_when_ready(self):
        self.all_answers(tester_plan="pending")
        self.start(finish=True)
        ids = self.start(register=True)["releases"]
        closed = [i for i in ids if i.endswith("closed")][0]
        with database(self.folder) as db:
            args = argparse.Namespace(command="resume", id=closed, phase=None, prepare=False, store=False, device=None, device_id=None)
            text = json.dumps(execute(self.folder, db, args), ensure_ascii=False)
        self.assertIn("テスターが未定", text)

    def test_tester_check_counts_without_returning_any_address_and_the_workspace_has_none(self):
        result = testers.check(SAMPLE)
        self.assertEqual({"count": 2, "invalid": 1, "invalid_positions": [4], "duplicates": 1}, {k: result[k] for k in ("count", "invalid", "invalid_positions", "duplicates")})
        self.assertFalse(result["play_personal_minimum"]["met"])
        self.assertNotIn("example.com", json.dumps(result, ensure_ascii=False))
        self.assertTrue(testers.check(", ".join(f"user{n}@example.com" for n in range(12)))["play_personal_minimum"]["met"])
        out = io.StringIO()
        with patch("sys.stdin", io.StringIO(SAMPLE)), contextlib.redirect_stdout(out):
            with database(self.folder) as db:
                printed = execute(self.folder, db, argparse.Namespace(command="tester-check"))
        self.assertEqual(2, printed["testers"]["count"])
        self.assertNotIn("example.com", json.dumps(printed) + out.getvalue())
        for path in self.folder.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"example.com", path.read_bytes())

    def test_the_list_name_is_short_and_derived_from_the_app(self):
        self.assertEqual("simple-timer-testers", testers.list_name("simple-timer"))
        self.assertLessEqual(len(testers.list_name("x" * 90)), 48)


if __name__ == "__main__":
    unittest.main()
