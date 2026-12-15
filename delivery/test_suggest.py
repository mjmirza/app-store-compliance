import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import start
from intake import checklist, save_answers
from suggest import suggestions

CLI = str(Path(__file__).with_name("launchtower.py"))


class SuggestTests(unittest.TestCase):
    def test_a_sample_app_or_a_test_folder_never_makes_a_suggestion_whatever_its_case(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            for place in ("Example", "examples", "third_party", "ios/RunnerTests", "android/app/src/androidTest"):
                (repo / place).mkdir(parents=True)
                (repo / place / "pubspec.yaml").write_text("dependencies:\n  google_mobile_ads: ^5\n")
            self.assertEqual([], suggestions(repo))
            (repo / "pubspec.yaml").write_text("dependencies:\n  google_mobile_ads: ^5\n")
            self.assertEqual(["pubspec.yaml"], [item.split(":")[0] for item in
                                                next(row for row in suggestions(repo) if row["key"] == "ads")["evidence"]])

    def test_hits_carry_evidence_and_nothing_found_suggests_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            self.assertEqual([], suggestions(repo))
            (repo / "pubspec.yaml").write_text("dependencies:\n  google_mobile_ads: ^5\n")
            (repo / "AndroidManifest.xml").write_text(
                '<!-- android.permission.READ_CONTACTS --><uses-permission android:name="android.permission.FOREGROUND_SERVICE"/>')
            (repo / "node_modules").mkdir()
            (repo / "node_modules" / "package.json").write_text('{"dependencies":{"openai":"1"}}')
            rows = {row["key"]: row for row in suggestions(repo)}
        self.assertEqual({"ads", "data", "data_types", "regulated"}, set(rows))
        self.assertEqual("foreground_service", rows["regulated"]["value"])
        self.assertTrue(rows["ads"]["evidence"][0].startswith("pubspec.yaml"))


class DataDeclarationTests(unittest.TestCase):
    def test_types_are_asked_only_when_data_leaves_the_device(self):
        values = start.update({}, {"platforms": "ios", "data": "local"})["answers"]
        self.assertFalse(start.applies(start.FIELDS["data_types"], values))
        values["data"] = "transmitted"
        self.assertTrue(start.applies(start.FIELDS["data_types"], values))
        self.assertEqual("location,usage", start.clean("data_types", "usage, location"))
        with self.assertRaises(ValueError):
            start.clean("regulated", "none,news")

    def test_a_registered_release_gets_the_new_questions(self):
        release = {"id": "a/ios/1/1/production", "platform": "ios", "track": "production"}
        target = {"bundle": "com.example.a", "declarations": {"data": "transmitted"}}
        fields = {item["key"]: item["state"] for item in checklist(release, target)["fields"]}
        self.assertEqual("missing", fields["data_types"])
        save_answers(release, target, {"data_types": "usage", "regulated": "none"}, "now")
        with self.assertRaises(ValueError):
            save_answers(release, target, {"data_types": "everything"}, "now")


class StepRecordTests(unittest.TestCase):
    def test_a_recorded_screen_goes_stale_when_its_values_change(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def run(*argv):
                result = subprocess.run([sys.executable, CLI, "--workspace", str(root / "ws"), *argv],
                                        capture_output=True, text=True, check=True)
                return json.loads(result.stdout)

            (root / "p.json").write_text(json.dumps({"id": "a", "name": "A", "repo": folder, "targets": {
                "android": {"bundle": "com.example.a", "build_method": "ci"}}}))
            (root / "r.json").write_text(json.dumps({"app": "a", "platform": "android", "version": "1.0", "build": "1"}))
            run("register", str(root / "p.json"))
            identifier = run("release", str(root / "r.json"))["id"]

            def ads():
                return next(item for item in run("play-script", identifier)["screens"] if item["screen"] == "ads")

            self.assertIsNone(ads()["recorded"])
            run("record-screen", identifier, "--screen", "ads", "--note", "saved on screen")
            self.assertEqual("recorded", ads()["recorded"]["state"])
            run("intake", identifier, "--answers-json", '{"ads": "yes"}')
            self.assertEqual("stale", ads()["recorded"]["state"])


if __name__ == "__main__":
    unittest.main()
