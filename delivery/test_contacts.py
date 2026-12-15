import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import contacts
import start as guide
from launchtower import database, execute

ADDRESS = "support-simple-timer@example.com"


class ContactTests(unittest.TestCase):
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

    def answers(self, **extra):
        values = {"platforms": "android,ios", "app_source": "new", "name": "Simple Timer", "framework": "flutter",
                  "repo": str(self.repo), "bundle": "dev.storegatetest.simpletimer", "bundle_confirm": "yes",
                  "version": "1.0.0", "build": "1", "default_language": "ja", "locales": "ja", "sku": "simple-timer", "package_name": "same", "app_type": "app", "price_type": "free", "purchases": "no", "distribution": "easy",
                  "apple_account": "have", "play_account": "personal", "mac": "no", "pages_place": "later",
                  "tester_plan": "self", "tester_emails": "later", "listing_copy": "later",
                  "data": "local", "ads": "no", "age": "general", "sensitive_content": "none", "ugc": "no", "ai": "no",
                  "account_creation": "no", "app_access": "na", "rights": "owned", "encryption": "exempt", "regulated": "none",
                  "apple_category": "PRODUCTIVITY", "copyright_holder": "Example Inc."}
        return self.start({**values, **extra})

    def test_the_contact_round_comes_after_the_pages_round_and_before_the_testers(self):
        keys = [key for key, _, _ in guide.ROUNDS]
        self.assertLess(keys.index("pages"), keys.index("contacts"))
        self.assertLess(keys.index("contacts"), keys.index("testers"))
        self.answers()
        report = self.start()
        self.assertEqual("contacts", report["round"]["key"])
        self.assertEqual(["contact_public"], [q["key"] for q in report["round"]["questions"]])
        question = report["round"]["questions"][0]
        self.assertEqual(["app", "shared", "personal", "pending"], [o["value"] for o in question["options"]])
        self.assertIn("保存もしません", question["hint"])
        self.assertIn("support-<アプリ名>@<自分のドメイン>", question["options"][0]["label"])

    def test_an_undecided_public_policy_skips_the_follow_ups_and_names_where_it_stops(self):
        report = self.answers(contact_public="pending")
        self.assertEqual("ready", report["state"])
        text = "\n".join(report["notes"])
        self.assertIn("連絡先メールが未定", text)
        self.assertIn("コンテンツのレーティング質問票の連絡先", text)
        self.assertIn("審査に提出する前", text)
        self.assertTrue(any(step["who"] == "person" and "連絡先メールの方針を決める" in step["text"] for step in report["procedures"]))

    def test_a_decided_policy_asks_for_the_private_policy_and_readiness(self):
        self.answers(contact_public="app")
        report = self.start()
        self.assertEqual(["contact_private", "contact_ready"], [q["key"] for q in report["round"]["questions"]])
        private = report["round"]["questions"][0]
        self.assertEqual("same", private["options"][0]["value"])
        self.assertIn("審査機関・ストアにだけ渡る", private["title"])

    def test_the_summary_separates_public_screens_from_review_only_screens_with_sources(self):
        report = self.answers(contact_public="shared", contact_private="same", contact_ready="ready")
        rows = {row["key"]: row for row in report["contacts"]["kinds"]}
        self.assertEqual("public", rows["play_support"]["audience"])
        self.assertEqual("public", rows["apple_support"]["audience"])
        self.assertEqual("private", rows["play_content_rating"]["audience"])
        self.assertEqual("private", rows["apple_review"]["audience"])
        self.assertEqual("shared", rows["play_content_rating"]["policy"])
        for row in rows.values():
            self.assertEqual("verified", row["fact"]["state"], row["key"])
            self.assertTrue(row["fact"]["source_url"].startswith("https://"))
            self.assertRegex(row["fact"]["verified_on"], r"\d{4}-\d{2}-\d{2}")
        self.assertIn("IARC", rows["play_content_rating"]["fact"]["message"])

    def test_a_personal_address_on_a_public_screen_is_warned_as_public(self):
        report = self.answers(contact_public="personal", contact_private="same", contact_ready="ready")
        text = "\n".join(report["notes"])
        self.assertIn("公開情報になります", text)
        review_only = self.start({"contact_public": "app", "contact_private": "personal"})
        self.assertFalse(any("公開情報になります" in note for note in review_only["notes"]))
        self.assertTrue(any("審査機関・ストアにだけ渡りますが" in note for note in review_only["notes"]))

    def test_an_app_specific_policy_shows_the_shape_and_creation_steps_until_the_address_exists(self):
        report = self.answers(contact_public="app", contact_private="same", contact_ready="to_create")
        text = "\n".join(report["notes"])
        self.assertIn("support-simple-timer@<自分のドメイン>", text)
        self.assertIn("アドレスがまだありません", text)
        self.assertIn("ストア画面に入力する前", text)
        steps = "\n".join(step["text"] for step in report["procedures"])
        self.assertIn("サインイン・2段階認証・パスキーはあなたが行います", steps)
        self.assertIn("Launch Towerの資料では未確認", steps)
        ready = self.start({"contact_ready": "ready"})
        self.assertFalse(any("アドレスがまだありません" in note for note in ready["notes"]))

    def test_the_browser_steps_are_per_screen_and_apple_only_appears_for_apple_targets(self):
        report = self.answers(contact_public="app", contact_private="same", contact_ready="ready")
        browser = [step["text"] for step in report["procedures"] if step["who"] == "browser"]
        self.assertTrue(any("レーティング質問票" in text for text in browser))
        self.assertTrue(any("Store listing contact details" in text for text in browser))
        self.assertTrue(any("App Review" in text for text in browser))
        android_only = self.answers(platforms="android", contact_public="app", contact_private="same", contact_ready="ready")
        self.assertFalse(any("App Review" in step["text"] for step in android_only["procedures"]))
        self.assertEqual({"play_developer_account", "play_developer_public", "play_support", "play_content_rating"},
                         {row["key"] for row in android_only["contacts"]["kinds"]})

    def test_an_address_is_refused_without_echoing_or_saving_it(self):
        self.answers()
        for key in ("contact_public", "contact_private", "contact_ready"):
            with self.assertRaises(ValueError) as caught:
                self.start({key: ADDRESS})
            self.assertNotIn("example.com", str(caught.exception))
            self.assertNotIn("support-simple", str(caught.exception))
        with self.assertRaises(ValueError) as caught:
            self.start({"name": ADDRESS})
        self.assertNotIn("example.com", str(caught.exception))

    def test_no_address_reaches_the_report_the_files_or_the_workspace(self):
        report = self.answers(contact_public="app", contact_private="same", contact_ready="to_create")
        self.assertNotIn("example.com", json.dumps(report, ensure_ascii=False))
        self.assertNotIn("@example.", json.dumps(report, ensure_ascii=False))
        self.start(finish=True)
        written = json.loads((self.folder / "starts" / "simple-timer" / "profile.json").read_text())
        for platform in ("android", "ios"):
            target = written["targets"][platform]
            self.assertEqual(("app", "same", "to_create"), tuple(target[k] for k in ("contact_public", "contact_private", "contact_ready")))
        self.assertEqual("registered", self.start(register=True)["state"])
        for path in self.folder.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"example.com", path.read_bytes(), path.name)

    def test_resume_blocks_production_on_an_undecided_contact_and_shows_the_screens_it_stops(self):
        self.answers(contact_public="pending")
        self.start(finish=True)
        ids = self.start(register=True)["releases"]
        production = [i for i in ids if "android" in i and "production" in i][0]
        with database(self.folder) as db:
            args = argparse.Namespace(command="resume", id=production, phase=None, prepare=False, store=False, device=None, device_id=None)
            text = json.dumps(execute(self.folder, db, args), ensure_ascii=False)
        self.assertIn("連絡先メールが未定", text)
        self.assertIn("レーティング質問票", text)
        self.assertNotIn("example.com", text)

    def test_resume_asks_to_create_the_address_when_the_policy_is_set_but_the_address_is_not_ready(self):
        self.answers(contact_public="app", contact_private="same", contact_ready="to_create")
        self.start(finish=True)
        ids = self.start(register=True)["releases"]
        production = [i for i in ids if "ios" in i and "production" in i][0]
        with database(self.folder) as db:
            args = argparse.Namespace(command="resume", id=production, phase=None, prepare=False, store=False, device=None, device_id=None)
            text = json.dumps(execute(self.folder, db, args), ensure_ascii=False)
        self.assertIn("アドレスがまだ作成済みではありません", text)

    def test_every_fact_is_tied_to_a_page_and_an_unverified_one_states_nothing(self):
        facts = contacts.contact_facts()
        for key, fact_id in contacts.FACT_IDS.items():
            self.assertIn(fact_id, facts, key)
            self.assertEqual("verified", facts[fact_id]["status"])
        unverified = contacts.fact_row("APPLE-DEVELOPER-ACCOUNT-CONTACT")
        self.assertEqual("unverified", unverified["state"])
        self.assertNotIn("verified_on", unverified)
        self.assertEqual("unverified", contacts.fact_row("NO-SUCH-FACT")["state"])
        self.assertNotIn("@", Path(contacts.DATA).read_text(encoding="utf-8"))

    def test_the_store_ids_and_registration_accept_no_address_as_a_policy(self):
        self.answers(contact_public="pending")
        self.start(finish=True)
        path = self.folder / "starts" / "simple-timer" / "profile.json"
        profile = json.loads(path.read_text())
        profile["targets"]["android"]["contact_public"] = ADDRESS
        path.write_text(json.dumps(profile))
        with database(self.folder) as db:
            with self.assertRaises(ValueError) as caught:
                execute(self.folder, db, argparse.Namespace(command="register", file=path))
        self.assertNotIn("example.com", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
