import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

import health_terms
import play_account
import start
from intake import REGULATED

CLI = str(Path(__file__).with_name("launchtower.py"))


class AssessTests(unittest.TestCase):
    def test_a_personal_account_is_stopped_for_each_organization_only_declaration(self):
        for code in ("finance", "medical", "vpn", "government"):
            result = play_account.assess("personal", code)
            self.assertEqual("blocked", result["state"], code)
            self.assertIn("審査に提出すると", result["message"])
            self.assertIn("否認", result["message"])
            self.assertTrue(result["source_url"].startswith("https://support.google.com/"))

    def test_an_organization_account_is_not_stopped(self):
        self.assertEqual("ok", play_account.assess("organization", "finance,medical,vpn,government")["state"])

    def test_an_unknown_account_is_a_warning_not_a_block(self):
        for account in (None, "none"):
            self.assertEqual("warn", play_account.assess(account, "medical")["state"])

    def test_health_and_fitness_alone_is_only_something_to_check(self):
        result = play_account.assess("personal", "health")
        self.assertEqual("warn", result["state"])
        self.assertEqual("check", result["restricted"][0]["level"])
        self.assertEqual("ok", play_account.assess("personal", "none")["state"])
        self.assertEqual("ok", play_account.assess("personal", "news,foreground_service")["state"])
        self.assertEqual("ok", play_account.assess("personal", None)["state"])

    def test_every_restriction_names_its_page_and_day_and_is_a_known_answer_code(self):
        for item in play_account.facts()["restrictions"]:
            self.assertIn(item["code"], REGULATED)
            self.assertEqual("verified", item["status"])
            self.assertRegex(item["verified_on"], r"^\d{4}-\d\d-\d\d$")
            self.assertTrue(item["source_url"].startswith("https://support.google.com/googleplay/android-developer/answer/"))


class HealthTermsTests(unittest.TestCase):
    def test_hits_name_the_file_and_line_and_nothing_found_suggests_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            self.assertEqual([], health_terms.candidates(repo))
            (repo / "lib").mkdir()
            (repo / "lib" / "strings.arb").write_text('{\n  "a": "ok",\n  "b": "今日の服薬を記録",\n  "c": "BMIを計算"\n}\n')
            (repo / "lib" / "main.dart").write_text("final x = 1;\nThread.sleep(10);\n// sleep tracking page\n")
            (repo / "node_modules").mkdir()
            (repo / "node_modules" / "x.json").write_text('{"a": "服薬"}')
            rows = {row["id"]: row for row in health_terms.candidates(repo)}
        self.assertEqual({"medication_treatment", "activity_fitness", "sleep"}, set(rows))
        self.assertEqual({"file": "lib/strings.arb", "line": 3, "term": "服薬"}, rows["medication_treatment"]["hits"][0])
        self.assertEqual(4, rows["activity_fitness"]["hits"][0]["line"])
        self.assertEqual(3, rows["sleep"]["hits"][0]["line"])
        self.assertTrue(rows["medication_treatment"]["org_only"])
        self.assertFalse(rows["sleep"]["org_only"])

    def test_the_flutter_engine_folder_is_skipped_by_its_path_and_a_cut_search_is_marked(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            (repo / "ios" / "Flutter").mkdir(parents=True)
            (repo / "ios" / "Flutter" / "notes.md").write_text("服薬\n")
            (repo / "lib" / "Flutter").mkdir(parents=True)
            (repo / "lib" / "Flutter" / "notes.md").write_text("服薬\n")
            rows = health_terms.candidates(repo)
            self.assertEqual(["lib/Flutter/notes.md"], [hit["file"] for row in rows for hit in row["hits"]])
            self.assertNotIn("truncated", health_terms.report(repo))
            (repo / "lib" / "more.md").write_text("ok\n")
            with unittest.mock.patch.object(health_terms, "FILES", 1):
                report = health_terms.report(repo)
        self.assertTrue(report["truncated"])
        self.assertIn("根拠にはなりません", report["truncated_note"])

    def test_the_report_says_candidates_are_not_a_verdict(self):
        with tempfile.TemporaryDirectory() as folder:
            report = health_terms.report(folder)
        self.assertIn("候補であり判定ではありません", report["note"])
        self.assertTrue(report["source_url"].startswith("https://"))

    def test_every_category_has_a_definition_and_words(self):
        for item in health_terms.catalog()["categories"]:
            self.assertTrue(item["terms"] and item["definition"])


class StartTests(unittest.TestCase):
    def test_the_account_kind_is_kept_on_the_android_target_and_warns_in_the_notes(self):
        values = {"platforms": "android", "name": "Timer", "framework": "gradle", "repo": str(Path(__file__).parent),
                  "bundle": "com.example.timer", "bundle_confirm": "yes", "version": "1.0.0", "build": "1",
                  "play_account": "personal", "regulated": "medical", "data": "local",
                  "default_language": "ja", "app_type": "app", "price_type": "free"}
        _, profile, _ = start.files(values)
        self.assertEqual("personal", profile["targets"]["android"]["play_account"])
        self.assertTrue(any("個人アカウントでは公開できない" in note for note in start.declaration_notes(values)))
        values["play_account"] = "organization"
        self.assertFalse(any("個人アカウント" in note for note in start.declaration_notes(values)))

    def test_new_answer_codes_are_accepted(self):
        self.assertEqual("medical,vpn", start.clean("regulated", "vpn, medical"))


class CliTests(unittest.TestCase):
    def test_a_registered_app_is_stopped_before_review_and_can_be_moved_to_organization(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def run(*argv):
                result = subprocess.run([sys.executable, CLI, "--workspace", str(root / "ws"), *argv],
                                        capture_output=True, text=True, check=True)
                return json.loads(result.stdout)

            (root / "p.json").write_text(json.dumps({"id": "a", "name": "A", "repo": folder, "targets": {
                "android": {"bundle": "com.example.a", "build_method": "ci", "play_account": "personal"}}}))
            (root / "r.json").write_text(json.dumps({"app": "a", "platform": "android", "version": "1.0", "build": "1",
                                                     "track": "production"}))
            (root / "strings.txt").write_text("今日の服薬を記録")
            run("register", str(root / "p.json"))
            identifier = run("release", str(root / "r.json"))["id"]

            answered = run("intake", identifier, "--answers-json", '{"regulated": "medical"}')
            self.assertEqual("blocked", answered["play_account_restriction"]["state"])
            script = run("play-script", identifier)
            self.assertIn("否認", script["stop"])
            health = next(item for item in script["screens"] if item["screen"] == "health")
            self.assertEqual("blocked", health["account_restriction"]["state"])
            self.assertTrue(health["decide"][0].startswith("【停止】"))
            names = {item["name"]: item for item in run("resume", identifier)["resume"]["checks"]}
            self.assertEqual("blocked", names["play_account"]["state"])

            suggested = run("suggest-answers", identifier)
            self.assertEqual("medication_treatment", suggested["health_candidates"]["candidates"][0]["id"])
            self.assertIn("候補に基づく参考", suggested["play_account_restriction"]["message"])

            moved = run("play-account", "a", "--set", "organization")["play_account"]
            self.assertEqual("organization", moved["account"])
            again = run("intake", identifier)
            self.assertNotIn("play_account_restriction", again)
            self.assertNotIn("stop", run("play-script", identifier))
            self.assertNotIn("play_account", {item["name"]: item for item in run("resume", identifier)["resume"]["checks"]})

    def test_a_vpn_found_in_the_source_is_named_against_a_personal_account(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def run(*argv):
                result = subprocess.run([sys.executable, CLI, "--workspace", str(root / "ws"), *argv],
                                        capture_output=True, text=True, check=True)
                return json.loads(result.stdout)

            (root / "AndroidManifest.xml").write_text(
                '<manifest><uses-permission android:name="android.permission.BIND_VPN_SERVICE"/></manifest>')
            (root / "p.json").write_text(json.dumps({"id": "v", "name": "V", "repo": folder, "targets": {
                "android": {"bundle": "com.example.v", "build_method": "ci", "play_account": "personal"}}}))
            (root / "r.json").write_text(json.dumps({"app": "v", "platform": "android", "version": "1.0", "build": "1",
                                                     "track": "production"}))
            run("register", str(root / "p.json"))
            identifier = run("release", str(root / "r.json"))["id"]
            suggested = run("suggest-answers", identifier)
            self.assertEqual("blocked", suggested["play_account_restriction"]["state"])
            self.assertEqual(["vpn"], [row["code"] for row in suggested["play_account_restriction"]["restricted"]])
            self.assertIn("候補に基づく参考", suggested["play_account_restriction"]["message"])

    def test_a_registered_app_without_a_kind_gets_a_warning_and_can_set_it_later(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def run(*argv):
                result = subprocess.run([sys.executable, CLI, "--workspace", str(root / "ws"), *argv],
                                        capture_output=True, text=True, check=True)
                return json.loads(result.stdout)

            (root / "p.json").write_text(json.dumps({"id": "a", "name": "A", "repo": folder, "targets": {
                "android": {"bundle": "com.example.a", "build_method": "ci",
                            "declarations": {"regulated": "vpn"}}}}))
            run("register", str(root / "p.json"))
            before = run("play-account", "a")["play_account"]
            self.assertEqual("unknown", before["account"])
            self.assertEqual("warn", before["assessment"]["state"])
            after = run("play-account", "a", "--set", "personal")["play_account"]
            self.assertEqual("blocked", after["assessment"]["state"])


if __name__ == "__main__":
    unittest.main()
