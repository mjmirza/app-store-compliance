import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import start as guide
from storegate import BUNDLE, database, execute, fetch


class StartTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.folder = root / "workspace"
        self.repo = root / "app"
        self.repo.mkdir()
        for name in ("storegate.device_inventory",):
            patcher = patch(name, return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)

    def start(self, answers=None, **flags):
        args = argparse.Namespace(command="start", answers_json=None if answers is None else json.dumps(answers),
                                  **{"finish": False, "register": False, **flags})
        with database(self.folder) as db:
            return execute(self.folder, db, args)["start"]

    def answer_all(self, **extra):
        values = {"platforms": "android,ios", "app_source": "new", "name": "Simple Timer", "framework": "flutter",
                  "repo": str(self.repo), "bundle": "dev.storegatetest.simple_timer", "bundle_confirm": "yes",
                  "version": "1.0.0", "build": "1", "apple_account": "have", "play_account": "personal", "mac": "no",
                  "support_place": "github_pages", "policy_place": "github_pages", "public_ready": "no"}
        return self.start({**values, **extra})

    def test_first_round_asks_for_platforms_first_with_at_most_three_questions(self):
        report = self.start()
        self.assertEqual("in_progress", report["state"])
        self.assertEqual(["platforms", "app_source", "name"], [q["key"] for q in report["round"]["questions"]])
        self.assertEqual(1, report["round"]["number"])

    def test_rounds_advance_and_stay_resumable_across_calls(self):
        self.start({"platforms": "ios, android", "app_source": "new", "name": "Simple Timer"})
        report = self.start()
        self.assertEqual("identity", report["round"]["key"])
        self.assertEqual("android,ios", report["answers"]["platforms"])
        self.assertTrue(all(len(self.start()["round"]["questions"]) <= 3 for _ in range(1)))

    def test_pending_is_accepted_and_listed_but_blocks_registration_files(self):
        self.answer_all(version="pending")
        report = self.start()
        self.assertIn("最初の版", report["undecided"])
        self.assertEqual("incomplete", report["state"])
        with self.assertRaises(ValueError):
            self.start(finish=True)

    def test_urls_contacts_and_bad_ids_are_refused_and_nothing_is_saved(self):
        for answers in ({"name": "me@example.org"}, {"name": "https://example.org"}, {"bundle": "nodots"},
                        {"platforms": "windows"}, {"repo": "relative/path"}, {"unknown": "x"}):
            with self.assertRaises(ValueError):
                self.start(answers)
        self.assertEqual({}, self.start()["answers"])

    def test_bundle_pattern_matches_the_registration_rule(self):
        self.assertEqual(BUNDLE.pattern, guide.BUNDLE.pattern)

    def test_bundle_must_be_confirmed_before_files_are_made(self):
        self.answer_all(bundle_confirm="no")
        self.assertEqual("incomplete", self.start()["state"])
        self.assertIn("変更できません", " ".join(self.start()["notes"]))

    def test_android_personal_account_shows_the_verified_wait_and_a_task(self):
        report = self.answer_all()
        ids = {item["id"]: item for item in report["waits"]}
        self.assertEqual("verified", ids["GOOGLE-PLAY-PERSONAL-CLOSED-TEST"]["state"])
        self.assertNotIn("GOOGLE-PLAY-ORGANIZATION-ACCOUNT", ids)
        self.assertTrue(any("12人" in task for task in report["your_tasks"]))
        self.assertTrue(any("Mac" in note for note in report["notes"]))
        self.assertTrue(any("公開リポジトリ" in note for note in report["notes"]))

    def test_finish_writes_files_without_registering_and_register_needs_finish_first(self):
        self.answer_all()
        with self.assertRaises(ValueError):
            self.start(register=True)
        result = self.start(finish=True)
        self.assertEqual("files_ready", result["state"])
        folder = Path(result["folder"])
        profile = json.loads((folder / "profile.json").read_text())
        self.assertEqual("simple-timer", profile["id"])
        self.assertEqual("appbundle", profile["targets"]["android"]["build_command"][2])
        self.assertEqual({"profile.json", "release-android-production.json", "release-android-closed.json",
                          "release-ios-production.json"}, {path.name for path in folder.iterdir()})
        with database(self.folder) as db:
            self.assertEqual([], db.execute("SELECT id FROM profiles").fetchall())

    def test_changing_an_answer_after_finish_requires_finishing_again(self):
        self.answer_all()
        self.start(finish=True)
        self.start({"version": "1.0.1"})
        with self.assertRaises(ValueError):
            self.start(register=True)

    def test_register_creates_local_records_and_resume_stops_pointing_at_the_guide(self):
        self.answer_all()
        self.start(finish=True)
        result = self.start(register=True)
        self.assertEqual("registered", result["state"])
        self.assertIn("simple-timer/android/1.0.0/1/closed", result["releases"])
        with database(self.folder) as db:
            profile = fetch(db, "profiles", "simple-timer")
            self.assertEqual("dev.storegatetest.simple_timer", profile["targets"]["ios"]["bundle"])
            release = fetch(db, "releases", "simple-timer/ios/1.0.0/1/production")
            self.assertEqual("production", release["track"])

    def test_resume_without_an_id_mentions_an_unfinished_guide(self):
        self.start({"platforms": "ios"})
        with database(self.folder) as db:
            result = execute(self.folder, db, argparse.Namespace(command="resume", id=None, phase=None, prepare=False,
                                                               run=False, apply_drafts=False, build_missing=False,
                                                               upload_build=False, submit=False, store=False,
                                                               device=None, device_id=None))
        self.assertIn("初回ガイド", result["start"])

    def test_every_state_keeps_the_keys_the_mac_app_decodes(self):
        top = {"state": str, "notes": list, "waits": list, "your_tasks": list, "blockers": list, "undecided": list, "next": str}

        def check(report):
            for key, kind in top.items():
                self.assertIsInstance(report[key], kind, key)
            for item in report["waits"]:
                for key in ("id", "title", "state", "message", "source_url"):
                    self.assertIsInstance(item[key], str, key)
            if report["round"]:
                for key in ("number", "of"):
                    self.assertIsInstance(report["round"][key], int)
                self.assertIsInstance(report["round"]["title"], str)
                for question in report["round"]["questions"]:
                    for key in ("key", "title", "hint"):
                        self.assertIsInstance(question[key], str, key)
                    for option in question["options"]:
                        self.assertIsInstance(option["value"], str)
                        self.assertIsInstance(option["label"], str)

        check(self.start())
        check(self.answer_all(version="pending"))
        self.answer_all()
        check(self.start())
        check(self.start(finish=True))
        check(self.start(register=True))


if __name__ == "__main__":
    unittest.main()
