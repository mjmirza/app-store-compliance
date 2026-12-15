import argparse
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from intake import play_console_script, region_label, save_answers
import regions
import start as guide
from launchtower import database, execute, release_from

VALIDATE = Path(__file__).resolve().parent.parent / "scripts" / "validate.py"
TOOL = {"price_type": "free", "purchases": "no", "app_type": "app", "data": "local", "age": "adults", "sensitive_content": "none"}


class RuleTests(unittest.TestCase):
    def test_a_free_tool_loses_only_the_country_that_asks_every_app(self):
        values = {**TOOL, "distribution": "easy"}
        self.assertEqual(["CN"], regions.release_fields(values, "ios", "production")["region_excludes"])
        self.assertEqual({"region_scope": "worldwide"}, regions.release_fields(values, "android", "closed"))
        self.assertEqual([], regions.assess(values, "android")["check"])

    def test_games_and_sales_add_their_countries_per_store(self):
        values = {**TOOL, "distribution": "easy", "app_type": "game", "purchases": "yes", "sensitive_content": "some"}
        self.assertEqual(["BR", "VN"], regions.release_fields(values, "android", "production")["region_excludes"])
        self.assertEqual(["CN", "VN"], regions.release_fields(values, "ios", "production")["region_excludes"])
        self.assertIn("KR", regions.codes(regions.assess(values, "android")["check"]))

    def test_unsettled_conditions_and_unverified_rules_never_remove_a_country(self):
        found = regions.assess({}, "android")
        self.assertEqual([], found["excluded"])
        self.assertIn("VN", regions.codes(found["check"]))
        located = regions.assess({**TOOL, "data": "transmitted", "data_types": "location"}, "android")
        self.assertEqual([], located["excluded"])
        self.assertIn("KR", regions.codes(located["check"]))
        unverified = [{"country": "XX", "store": "any", "applies_when": "any", "action": "exclude", "status": "unverified"}]
        self.assertEqual([], regions.assess(TOOL, "android", unverified)["excluded"])

    def test_the_other_choices_and_internal_tests(self):
        self.assertEqual({"region_scope": "worldwide"}, regions.release_fields({**TOOL, "distribution": "all"}, "ios", "production"))
        self.assertEqual({"regions": ["JP", "US"]}, regions.release_fields(
            {"distribution": "specific", "distribution_countries": "JP,US"}, "android", "closed"))
        self.assertEqual({}, regions.release_fields({**TOOL, "distribution": "easy"}, "android", "internal"))
        self.assertEqual({}, regions.release_fields({"distribution": "pending"}, "android", "production"))
        with self.assertRaises(ValueError):
            regions.parse_countries("JPN")


class ReleaseTests(unittest.TestCase):
    def test_the_release_keeps_the_exclusions_and_the_checklist_round_trips(self):
        profile = {"id": "a", "targets": {"android": {"platform": "android"}}}
        base = {"app": "a", "platform": "android", "version": "1.0.0", "build": "1"}
        release = release_from(Path("/tmp/x.json"), profile, {**base, "track": "closed", "region_scope": "worldwide",
                                                             "region_excludes": ["VN", "BR"]})
        self.assertEqual("全世界（除外: BR, VN）", region_label(release))
        screen = [item for item in play_console_script({}, release, [], "") if item["screen"] == "countries"][0]
        self.assertIn("Closed testing", screen["path"])
        with self.assertRaises(ValueError):
            release_from(Path("/tmp/x.json"), profile, {**base, "track": "closed", "region_excludes": ["VN"]})
        production = {"platform": "android", "track": "production"}
        target = {"bundle": "a.b"}
        save_answers(production, target, {"regions": "全世界（除外: CN）"}, "now")
        self.assertEqual((["CN"], "worldwide"), (production["region_excludes"], production["region_scope"]))
        save_answers(production, target, {"regions": "JP"}, "now")
        self.assertNotIn("region_excludes", production)


class StartTests(unittest.TestCase):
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

    def test_the_countries_are_asked_early_with_a_default_and_reach_the_files_and_steps(self):
        keys = [key for key, _, _ in guide.ROUNDS]
        self.assertEqual(keys.index("money") + 1, keys.index("regions"))
        self.start({"repo": str(self.repo), "platforms": "android,ios", "app_source": "new", "name": "Simple Timer"})
        self.start({"bundle": "dev.storegatetest.simpletimer", "package_name": "same"})
        report = self.start({"default_language": "ja", "locales": "ja", "sku": "simple-timer", "app_type": "app",
                             "price_type": "free", "purchases": "no"})
        self.assertEqual("regions", report["round"]["key"])
        self.assertEqual("easy", report["round"]["questions"][0]["default"])
        report = self.start({"distribution": "easy"})
        steps = "\n".join(step["text"] for step in report["procedures"])
        for word in ("Closed testing", "Test and release > Production", "App Availability", "次の国は外す: CN"):
            self.assertIn(word, steps)
        self.assertIn("中国本土（CN）", "\n".join(report["notes"]))
        values = {**report["answers"], "framework": "flutter", "repo": str(self.repo), "bundle_confirm": "yes",
                  "version": "1.0.0", "build": "1", "play_account": "personal"}
        _, profile, releases = guide.files(values)
        self.assertEqual("easy", profile["targets"]["android"]["distribution"])
        self.assertEqual(["CN"], releases["release-ios-production.json"]["region_excludes"])
        for name in ("release-android-closed.json", "release-android-production.json"):
            self.assertEqual("worldwide", releases[name]["region_scope"])

    def test_named_countries_are_asked_only_when_chosen(self):
        self.start({"platforms": "android"})
        report = self.start({"distribution": "specific"})
        self.assertIn("distribution", report["answers"])
        self.assertTrue(guide.applies(guide.FIELDS["distribution_countries"], report["answers"]))
        self.assertFalse(guide.applies(guide.FIELDS["distribution_countries"], {"distribution": "easy"}))


class ValidateTests(unittest.TestCase):
    def test_an_unverified_rule_may_not_exclude(self):
        spec = importlib.util.spec_from_file_location("validate_regions", VALIDATE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.validate_distribution_regions()
        self.assertEqual([], module.errors)
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "rules.json"
            rule = {**regions.rules()[0], "status": "unverified"}
            data.write_text(json.dumps({"region_rules": [rule]}))
            module.REGION_RULES = str(data)
            module.validate_distribution_regions()
        self.assertTrue(any("must not exclude" in error for error in module.errors))


if __name__ == "__main__":
    unittest.main()
