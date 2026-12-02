import json
from datetime import date
from pathlib import Path
import tempfile
import unittest

from leadtimes import lead_times, DATA

TODAY = date(2026, 12, 2)


class LeadTimeTests(unittest.TestCase):
    def rows(self, platform, saved=None, today=TODAY):
        return {item["id"]: item for item in lead_times(platform, saved, today)}

    def test_play_personal_wait_is_verified_and_names_its_source(self):
        row = self.rows("android")["GOOGLE-PLAY-PERSONAL-CLOSED-TEST"]
        self.assertEqual("verified", row["state"])
        self.assertIn("12", row["message"])
        self.assertIn("14", row["message"])
        self.assertTrue(row["source_url"].startswith("https://support.google.com/"))
        self.assertTrue(row["message"].startswith("個人アカウントの場合"))

    def test_unverified_entries_state_no_number(self):
        rows = self.rows("android")
        self.assertEqual("unverified", rows["GOOGLE-PLAY-ORGANIZATION-ACCOUNT"]["state"])
        self.assertEqual("unverified", self.rows("ios")["APPLE-DEVELOPER-ENROLLMENT"]["state"])
        for item in (rows["GOOGLE-PLAY-ORGANIZATION-ACCOUNT"], self.rows("ios")["APPLE-DEVELOPER-ENROLLMENT"]):
            self.assertNotRegex(item["message"], r"\d")

    def test_observed_production_access_hides_the_play_wait_but_unknown_does_not(self):
        for value in ("granted", "not_required"):
            self.assertEqual({}, self.rows("android", {"production_access": {"value": value}}))
        self.assertIn("GOOGLE-PLAY-PERSONAL-CLOSED-TEST", self.rows("android", {"production_access": {"value": "unknown"}}))
        self.assertIn("GOOGLE-PLAY-PERSONAL-CLOSED-TEST", self.rows("android", {"production_access": {"value": "closed_test_required"}}))

    def test_old_reading_is_flagged_for_recheck(self):
        row = self.rows("android", today=date(2027, 7, 1))["GOOGLE-PLAY-PERSONAL-CLOSED-TEST"]
        self.assertEqual("stale", row["state"])

    def test_missing_or_broken_file_never_raises_or_invents_a_wait(self):
        with tempfile.TemporaryDirectory() as folder:
            broken = Path(folder) / "x.json"
            broken.write_text("{")
            for path in (Path(folder) / "none.json", broken):
                rows = lead_times("android", None, TODAY, path)
                self.assertEqual(["unverified"], [item["state"] for item in rows])

    def test_shipped_file_is_valid_json_with_one_entry_per_id(self):
        entries = json.loads(DATA.read_text())["lead_times"]
        self.assertEqual(len(entries), len({item["id"] for item in entries}))


if __name__ == "__main__":
    unittest.main()
