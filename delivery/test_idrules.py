import json
from datetime import date
from pathlib import Path
import tempfile
import unittest

import idrules
from launchtower import profile_from


def write(root, entries):
    path = Path(root) / "rules.json"
    path.write_text(json.dumps({"id_rules": entries}), encoding="utf-8")
    return path


class IdRulesTests(unittest.TestCase):
    def test_a_verified_rule_names_its_source_and_the_day_it_was_read(self):
        entries = json.loads(idrules.DATA.read_text(encoding="utf-8"))["id_rules"]
        self.assertTrue(entries)
        for entry in entries:
            self.assertTrue(entry["source_url"].startswith("https://"), entry["id"])
            if entry["status"] == "verified":
                self.assertTrue(entry["verified_on"] and entry["source_note"], entry["id"])
            else:
                for key in ("pattern", "max_length", "verified_on"):
                    self.assertNotIn(key, entry, f"{entry['id']} is unverified but states {key}")

    def test_the_character_rules_in_the_data_are_the_ones_the_code_applies(self):
        entries = {e["id"]: e for e in json.loads(idrules.DATA.read_text(encoding="utf-8"))["id_rules"]}
        self.assertEqual("[A-Za-z0-9.-]+", entries["APPLE-BUNDLE-ID-CHARACTERS"]["pattern"])
        self.assertEqual("[A-Za-z][A-Za-z0-9_]*", entries["ANDROID-APPLICATION-ID-FORMAT"]["pattern"])
        for char in "_ /@":
            self.assertFalse(idrules.APPLE_CHARACTER.fullmatch(char))
        for char in "aZ9.-":
            self.assertTrue(idrules.APPLE_CHARACTER.fullmatch(char))

    def test_an_id_that_looks_like_an_address_is_refused_without_repeating_it_or_suggesting_a_fix(self):
        for value in ("me@example.com", "me＠example.com", "me%40example.com", "https://example.com"):
            for platforms in (["ios"], ["android"], ["ios", "android"]):
                with self.subTest(value=value, platforms=platforms):
                    problem = idrules.bundle_problem(value, platforms)
                    self.assertTrue(problem)
                    self.assertNotIn("me", problem.replace("メール", ""))
                    self.assertNotIn("例　", problem)

    def test_underscore_is_apple_only_trouble_and_hyphen_is_android_only_trouble(self):
        self.assertIsNotNone(idrules.bundle_problem("dev.example.simple_timer", ["ios"]))
        self.assertIsNone(idrules.bundle_problem("dev.example.simple_timer", ["android"]))
        self.assertIsNone(idrules.bundle_problem("dev.example.simple-timer", ["ios"]))
        self.assertIsNotNone(idrules.bundle_problem("dev.example.simple-timer", ["android"]))
        self.assertIsNotNone(idrules.bundle_problem("dev.example.1timer", ["android"]))
        self.assertIsNone(idrules.bundle_problem("dev.example.1timer", ["ios"]))
        self.assertIsNone(idrules.bundle_problem("dev.example.timer", ["ios", "android"]))

    def test_nothing_chosen_yet_is_judged_by_both_stores(self):
        self.assertEqual(["android", "apple"], idrules.families_of([]))
        self.assertIsNotNone(idrules.bundle_problem("dev.example.simple_timer", []))

    def test_the_id_needs_two_non_empty_segments(self):
        for value in ("timer", "dev..timer", ".timer", "dev.timer."):
            self.assertIsNotNone(idrules.bundle_problem(value, ["ios"]), value)

    def test_the_message_offers_a_fix_only_when_it_is_valid_for_every_store(self):
        message = idrules.bundle_problem("dev.example.simple_timer", ["ios", "android"])
        self.assertIn("dev.example.simpletimer", message)
        self.assertNotIn("例　", idrules.bundle_problem("dev.example.1_timer", ["ios", "android"]) or "")

    def test_rules_are_limited_to_the_chosen_store_family(self):
        self.assertEqual({"apple"}, {row["family"] for row in idrules.id_rules(["macos"])})
        self.assertEqual({"android"}, {row["family"] for row in idrules.id_rules(["android"])})

    def test_unverified_rules_state_no_format_and_say_where_to_look(self):
        rows = {row["id"]: row for row in idrules.id_rules(["ios", "android"], today=date(2026, 12, 7))}
        open_rule = rows["GOOGLE-PLAY-DEFAULT-LANGUAGE-CHANGE"]
        self.assertEqual("unverified", open_rule["state"])
        self.assertIn("公式ページで確認", open_rule["message"])
        self.assertTrue(open_rule["source_url"].startswith("https://"))
        for rule in ("APPLE-SKU-FORMAT", "APPLE-BUNDLE-ID-CHANGE", "APPLE-APP-NAME-LENGTH", "APPLE-PRIMARY-LANGUAGE-AND-PRICE"):
            self.assertEqual("verified", rows[rule]["state"], rule)
            self.assertIn("2026-12-07", rows[rule]["message"])
        self.assertTrue(rows["APPLE-BUNDLE-ID-CHANGE"]["irreversible"] and rows["APPLE-SKU-FORMAT"]["irreversible"])
        self.assertFalse(rows["APPLE-PRIMARY-LANGUAGE-AND-PRICE"]["irreversible"])

    def test_an_old_reading_is_marked_stale_and_a_future_one_is_not_trusted(self):
        entry = {"id": "X", "family": "apple", "field": "bundle_id", "status": "verified", "title": "t",
                 "requirement": "r", "source_url": "https://example.com", "verified_on": "2026-01-01"}
        with tempfile.TemporaryDirectory() as root:
            path = write(root, [entry, {**entry, "id": "Y", "verified_on": "2027-01-01"}])
            rows = {row["id"]: row for row in idrules.id_rules(["ios"], today=date(2026, 12, 2), path=path)}
        self.assertEqual("stale", rows["X"]["state"])
        self.assertEqual("unverified", rows["Y"]["state"])

    def test_an_unreadable_file_is_shown_as_unverified_instead_of_raising(self):
        rows = idrules.id_rules(["ios"], path=Path("/nonexistent/rules.json"))
        self.assertEqual(["unverified"], [row["state"] for row in rows])

    def test_registration_refuses_an_id_the_target_store_refuses(self):
        with tempfile.TemporaryDirectory() as root:
            repo = Path(root) / "app"
            repo.mkdir()

            def profile(platform, bundle):
                path = Path(root) / f"{platform}.json"
                path.write_text(json.dumps({"id": "timer", "name": "Timer", "repo": str(repo), "targets": {
                    platform: {"bundle": bundle, "build_method": "flutter"}}}))
                return path

            self.assertEqual("timer", profile_from(profile("android", "dev.example.simple_timer"))["id"])
            with self.assertRaises(ValueError) as caught:
                profile_from(profile("ios", "dev.example.simple_timer"))
            self.assertIn("Apple", str(caught.exception))
            with self.assertRaises(ValueError):
                profile_from(profile("android", "dev.example.simple-timer"))


if __name__ == "__main__":
    unittest.main()
