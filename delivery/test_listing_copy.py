import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import listing_copy
import start as guide
from launchtower import database, execute

AUDIT = Path(__file__).resolve().parent.parent / "scripts" / "metadata-audit.py"


class ListingCopyTests(unittest.TestCase):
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
                  "contact_public": "pending", "tester_plan": "self", "tester_emails": "later"}
        return self.start({**values, **extra})

    def test_the_round_comes_after_the_contacts_and_before_the_testers(self):
        keys = [key for key, _, _ in guide.ROUNDS]
        self.assertLess(keys.index("contacts"), keys.index("listing"))
        self.assertLess(keys.index("listing"), keys.index("testers"))
        self.answers()
        report = self.start()
        self.assertEqual("listing", report["round"]["key"])
        self.assertEqual(["listing_copy"], [q["key"] for q in report["round"]["questions"]])
        question = report["round"]["questions"][0]
        self.assertEqual(["draft", "self", "later", "pending"], [o["value"] for o in question["options"]])
        self.assertIn("README・ソース・既存資料のみ", question["options"][0]["label"])
        self.assertIn("事実と違う機能や未検証の主張は書かない", question["options"][0]["label"])

    def test_asking_for_a_draft_asks_the_languages_and_an_optional_tone(self):
        self.answers()
        report = self.start({"listing_copy": "draft"})
        self.assertEqual(["listing_languages", "listing_tone"], [q["key"] for q in report["round"]["questions"]])
        self.assertEqual(["ja", "ja_en", "pending"], [o["value"] for o in report["round"]["questions"][0]["options"]])
        self.assertIn("none", [o["value"] for o in report["round"]["questions"][1]["options"]])
        for choice in ("self", "later"):
            self.start({"listing_copy": choice})
            self.assertNotEqual(["listing_languages", "listing_tone"], [q["key"] for q in (self.start().get("round") or {"questions": []})["questions"]])

    def test_a_draft_names_the_safety_rules_the_limits_and_the_audit_step(self):
        report = self.answers(listing_copy="draft", listing_languages="ja_en", listing_tone="polite")
        text = "\n".join(report["notes"])
        for word in ("価格・割引・順位", "他のストアや他のアプリ", "まだ実装していない機能", "絵文字・全大文字", "日本語と英語",
                     "metadata-audit.py", "承認済みにしません"):
            self.assertIn(word, text)
        summary = report["listing_copy"]
        self.assertFalse(summary["approved"])
        self.assertEqual({"google", "apple"}, set(summary["limits"]))
        steps = "\n".join(step["text"] for step in report["procedures"])
        self.assertIn("確認するまで承認済みにしない", steps)
        self.assertIn("ストアへの入力・公開は、確認のあと", steps)

    def test_a_self_written_listing_adds_no_draft_steps(self):
        report = self.answers(listing_copy="self")
        steps = "\n".join(step["text"] for step in report["procedures"])
        self.assertNotIn("掲載文の下書き", steps)
        self.assertIsNone(report["listing_copy"]["after_draft"])
        self.assertIn("自分で書きます", "\n".join(report["notes"]))

    def test_the_limits_equal_the_ones_the_metadata_audit_enforces(self):
        spec = importlib.util.spec_from_file_location("metadata_audit", AUDIT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.FIELD_LIMITS, listing_copy.LIMITS["apple"])
        self.assertEqual(module.GOOGLE_FIELD_LIMITS, listing_copy.LIMITS["google"])
        # Apple counts keywords in bytes, and both sides say so
        self.assertEqual(set(module.BYTE_LIMITED), {f for f, u in listing_copy.UNITS["apple"].items() if u == "bytes"})
        self.assertEqual("100バイト", listing_copy.limit_label("apple", "keywords"))
        self.assertEqual("30文字", listing_copy.limit_label("apple", "name"))
        self.assertEqual("80文字", listing_copy.limit_label("google", "short_description"))
        for store, reads in listing_copy.LIMIT_SOURCES.items():
            self.assertEqual(set(listing_copy.LIMITS[store]), {f for read in reads for f in read["fields"]})
            for read in reads:
                self.assertTrue(read["source_url"].startswith("https://"))

    def test_a_draft_says_that_apple_keywords_are_counted_in_bytes(self):
        summary = listing_copy.summary({"listing_copy": "draft", "platforms": "ios,android"})
        self.assertEqual({"apple": {"keywords": "bytes"}}, summary["limit_units"])
        self.assertEqual({}, listing_copy.summary({"listing_copy": "draft", "platforms": "android"})["limit_units"])

    def test_only_the_chosen_stores_limits_are_shown(self):
        report = self.answers(platforms="android", listing_copy="draft")
        self.assertEqual({"google"}, set(report["listing_copy"]["limits"]))

    def test_an_answer_outside_the_choices_is_refused(self):
        self.answers()
        with self.assertRaises(ValueError):
            self.start({"listing_copy": "write-anything"})

    def test_the_choice_is_saved_in_the_profile_and_no_listing_text_is_stored(self):
        self.answers(listing_copy="draft", listing_languages="ja_en", listing_tone="concise")
        self.start(finish=True)
        written = json.loads((self.folder / "starts" / "simple-timer" / "profile.json").read_text())
        for platform in ("android", "ios"):
            target = written["targets"][platform]
            self.assertEqual(("draft", "ja_en", "concise"), tuple(target[k] for k in ("listing_copy", "listing_languages", "listing_tone")))
        self.assertEqual("registered", self.start(register=True)["state"])

    def test_registration_refuses_an_unknown_listing_value(self):
        self.answers(listing_copy="later")
        self.start(finish=True)
        path = self.folder / "starts" / "simple-timer" / "profile.json"
        profile = json.loads(path.read_text())
        profile["targets"]["android"]["listing_copy"] = "Best app ever"
        path.write_text(json.dumps(profile))
        with database(self.folder) as db:
            with self.assertRaises(ValueError):
                execute(self.folder, db, argparse.Namespace(command="register", file=path))

    def resume_text(self, platform_word, **extra):
        self.answers(**extra)
        self.start(finish=True)
        ids = self.start(register=True)["releases"]
        production = [i for i in ids if platform_word in i and "production" in i][0]
        with database(self.folder) as db:
            args = argparse.Namespace(command="resume", id=production, phase=None, prepare=False, store=False, device=None, device_id=None)
            return json.dumps(execute(self.folder, db, args), ensure_ascii=False)

    def test_resume_blocks_production_while_the_writer_is_undecided(self):
        text = self.resume_text("android", listing_copy="later")
        self.assertIn("掲載文の書き手が未定", text)

    def test_resume_keeps_a_draft_waiting_for_the_person_and_shows_the_rules(self):
        text = self.resume_text("android", listing_copy="draft")
        self.assertIn("確認するまで承認済みにしません", text)
        self.assertIn("metadata-audit.py", text)
        self.assertIn("ストアへの入力・公開は、あなたの承認のあと", text)

    def test_a_draft_stops_blocking_once_the_listing_audit_passes(self):
        self.assertEqual("pending", listing_copy.check_message({"listing_copy": "draft"})[0])
        state, message = listing_copy.check_message({"listing_copy": "draft"}, audited=True)
        self.assertEqual("pass", state)
        self.assertIn("承認済みの掲載文として扱いません", message)
        self.assertEqual("blocked", listing_copy.check_message({"listing_copy": "later"}, audited=True)[0])

    def test_undecided_answers_can_be_settled_after_registering_and_decided_ones_stay(self):
        self.answers(listing_copy="later")
        self.start(finish=True)
        self.start(register=True)
        def missing(answers=None):
            with database(self.folder) as db:
                return execute(self.folder, db, argparse.Namespace(command="start", app="simple-timer", missing=True, finish=False, register=False,
                                                                  answers_json=json.dumps(answers) if answers else None))["start_missing"]
        self.assertIn("listing_copy", [item["key"] for item in missing()["missing"]])
        self.assertIn("android.listing_copy", missing({"listing_copy": "self"})["added"])
        self.assertEqual(["listing_copy"], missing({"listing_copy": "draft"})["kept_unchanged"])

    def test_the_audit_output_is_read_into_advice_for_each_field(self):
        listing = self.repo / "listing" / "ja"
        listing.mkdir(parents=True)
        for name, text in (("name", "写真アプリ"), ("description", "写真アプリです。"), ("subtitle", ""), ("keywords", "写真")):
            (listing / f"{name}.txt").write_text(text)
        output = subprocess.run([sys.executable, str(AUDIT), str(listing.parent)], capture_output=True, text=True).stdout
        points = listing_copy.weak_points(output, "apple")
        self.assertEqual(["ja の説明", "ja のサブタイトル", "ja のキーワード"], [point.split("（")[0] for point in points])
        self.assertTrue(all(point.split("→ ")[1] for point in points))

    def test_play_pictures_below_the_recommendation_bar_are_advice(self):
        def phones(count, side=1080):
            return [{"slot": "phone", "locale": "ja-JP", "width": side, "height": side * 2}] * count
        self.assertEqual([], listing_copy.weak_points("", "google", phones(4)))
        self.assertIn("2枚", listing_copy.weak_points("", "google", phones(2))[0])
        self.assertIn("0枚", listing_copy.weak_points("", "google", phones(4, 720))[0])
        self.assertEqual([], listing_copy.weak_points("", "apple", phones(2)))

    def test_every_field_with_a_limit_says_what_to_write(self):
        for store, fields in listing_copy.LIMITS.items():
            self.assertEqual(set(fields), {field for field, _ in listing_copy.WRITE[store]})
            self.assertTrue(set(fields) <= set(listing_copy.FIELD_NAMES))

    def test_resume_has_no_listing_check_when_the_person_writes_it(self):
        text = self.resume_text("android", listing_copy="self")
        self.assertNotIn("掲載文の書き手", text)


if __name__ == "__main__":
    unittest.main()
