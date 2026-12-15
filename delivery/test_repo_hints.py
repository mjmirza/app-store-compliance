import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import repo_hints
from launchtower import database, execute


def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def flutter_app(root):
    write(root, "pubspec.yaml", "name: simple_timer\nversion: 1.2.0+7\ndependencies:\n  flutter:\n    sdk: flutter\n"
                                "  google_mobile_ads: ^5.0.0\n  firebase_analytics: ^11.0.0\n")
    write(root, "android/app/build.gradle.kts", 'android {\n  defaultConfig {\n    applicationId = "com.example.simple_timer"\n  }\n}\n')
    write(root, "android/app/src/main/AndroidManifest.xml",
          '<manifest>\n  <application\n      android:label="@string/app_name">\n  </application>\n</manifest>\n')
    write(root, "android/app/src/main/res/values/strings.xml", '<resources><string name="app_name">Simple Timer</string></resources>')
    write(root, "ios/Runner.xcodeproj/project.pbxproj",
          "SDKROOT = iphoneos;\nPRODUCT_BUNDLE_IDENTIFIER = com.example.simpleTimer;\n"
          "PRODUCT_BUNDLE_IDENTIFIER = com.example.simpleTimer.RunnerTests;\n")
    write(root, "lib/l10n/app_en.arb", "{}")
    write(root, "lib/l10n/app_ja.arb", "{}")
    # 依存物と例のアプリは読まない。
    write(root, "example/android/app/build.gradle", 'applicationId "com.example.other"\n')
    write(root, "Tests/QA/Info.plist", "<key>CFBundleDisplayName</key><string>QA Sandbox</string>")


def mac_app(root):
    write(root, "App.xcodeproj/project.pbxproj",
          'SDKROOT = macosx;\nPRODUCT_BUNDLE_IDENTIFIER = "com.example.notes";\n'
          'PRODUCT_BUNDLE_IDENTIFIER = "com.example.notes.widget";\nMARKETING_VERSION = 2.0;\n'
          'CURRENT_PROJECT_VERSION = 3;\nINFOPLIST_KEY_CFBundleDisplayName = "Example Notes";\n')
    (root / "App/ja.lproj").mkdir(parents=True)


class FindTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name)

    def values(self):
        return {key: item["value"] for key, item in repo_hints.find(self.repo).items()}

    def test_a_flutter_app_gives_its_ids_name_version_and_languages(self):
        flutter_app(self.repo)
        found = self.values()
        self.assertEqual(
            {"platforms": "android,ios", "app_source": "existing", "framework": "flutter", "name": "Simple Timer",
             "bundle": "com.example.simpleTimer", "sku": "com.example.simpleTimer", "package_name": "com.example.simple_timer",
             "version": "1.2.0", "build": "7", "locales": "ja,en", "default_language": "ja", "ads": "yes",
             "data": "transmitted", "data_types": "identifiers,usage"},
            found)
        self.assertTrue(repo_hints.find(self.repo)["data_types"]["partial"])

    def test_a_mac_project_leaves_out_the_extension_and_what_it_does_not_show(self):
        mac_app(self.repo)
        found = self.values()
        self.assertEqual(("macos", "xcode", "com.example.notes", "Example Notes", "2.0", "3", "ja"),
                         tuple(found[key] for key in ("platforms", "framework", "bundle", "name", "version", "build", "locales")))
        self.assertFalse({"ads", "data", "purchases", "package_name", "app_type", "price_type"} & set(found))

    def test_a_build_variable_is_never_recommended_as_the_name(self):
        write(self.repo, "ios/Runner.xcodeproj/project.pbxproj",
              "SDKROOT = iphoneos;\nPRODUCT_BUNDLE_IDENTIFIER = com.example.timer;\n")
        write(self.repo, "ios/Runner/Info.plist", "<key>CFBundleDisplayName</key><string>$(PRODUCT_NAME)</string>")
        write(self.repo, "android/app/build.gradle", 'applicationId "com.example.timer"\n')
        write(self.repo, "android/app/src/main/AndroidManifest.xml",
              '<manifest><application android:label="${appLabel}"></application></manifest>')
        self.assertNotIn("name", self.values())
        # A literal name found further on is still taken.
        write(self.repo, "ios/Runner.xcodeproj/project.pbxproj",
              "SDKROOT = iphoneos;\nPRODUCT_BUNDLE_IDENTIFIER = com.example.timer;\nINFOPLIST_KEY_CFBundleDisplayName = \"Timer\";\n")
        self.assertEqual("Timer", self.values()["name"])

    def test_values_that_disagree_are_not_recommended(self):
        write(self.repo, "a/build.gradle", 'applicationId "com.example.one"\n')
        write(self.repo, "b/build.gradle", 'applicationId "com.example.two"\n')
        write(self.repo, "a/src/main/AndroidManifest.xml", "<manifest/>")
        self.assertNotIn("bundle", self.values())

    def test_an_empty_or_missing_folder_recommends_nothing(self):
        self.assertEqual({}, repo_hints.find(self.repo))
        self.assertEqual({}, repo_hints.find(self.repo / "missing"))

    def test_linked_files_are_not_read(self):
        outside = self.repo / "outside"
        write(outside, "pubspec.yaml", "version: 9.9.9+9\n")
        app = self.repo / "app"
        write(app, "android/app/src/main/AndroidManifest.xml", "<manifest/>")
        (app / "pubspec.yaml").symlink_to(outside / "pubspec.yaml")
        self.assertNotIn("version", repo_hints.find(app))


class ProposalTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.folder, self.repo = root / "workspace", root / "app"
        flutter_app(self.repo)
        patcher = patch("launchtower.device_inventory", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def start(self, answers=None, **flags):
        args = argparse.Namespace(command="start", answers_json=None if answers is None else json.dumps(answers),
                                  **{"finish": False, "register": False, **flags})
        with database(self.folder) as db:
            return execute(self.folder, db, args)["start"]

    def test_recommendations_are_shown_with_their_evidence_and_nothing_is_saved_yet(self):
        report = self.start({"repo": str(self.repo)})
        self.assertEqual(("review", None), (report["state"], report["round"]))
        rows = {row["key"]: row for row in report["proposal"]}
        self.assertEqual(("com.example.simpleTimer", ["ios/Runner.xcodeproj/project.pbxproj"]),
                         (rows["bundle"]["value"], rows["bundle"]["evidence"]))
        self.assertEqual("android,ios", rows["platforms"]["value"])
        self.assertEqual("ja,en-US", rows["locales"]["value"])
        self.assertEqual("easy", rows["distribution"]["value"])
        self.assertNotIn("data_types", rows)
        self.assertIn("無料か有料か", report["later"])
        self.assertEqual({"repo"}, set(self.start()["answers"]))

    def test_the_screen_report_leaves_out_what_the_app_does_not_show(self):
        report = self.start({"repo": str(self.repo)}, screen=True)
        self.assertEqual(("review", [], None, None), (report["state"], report["procedures"], report["source"], report["pages"]))
        self.assertFalse({"environment", "suggestions", "dependencies"} & set(report))
        self.assertLessEqual({"suggestions", "dependencies"}, set(self.start()))

    def test_a_language_one_store_does_not_list_leaves_the_others_recommended(self):
        write(self.repo, "lib/l10n/app_xx.arb", "{}")
        rows = {row["key"]: row for row in self.start({"repo": str(self.repo)})["proposal"]}
        self.assertEqual("ja,en-US", rows["locales"]["value"])

    def test_accepting_saves_them_with_the_persons_changes_and_asks_only_the_rest(self):
        self.start({"repo": str(self.repo)})
        report = self.start({"name": "かんたんタイマー"}, adopt_proposal=True)
        answers = report["answers"]
        self.assertEqual(("かんたんタイマー", "com.example.simpleTimer", "com.example.simple_timer", "1.2.0"),
                         tuple(answers[key] for key in ("name", "bundle", "package_name", "version")))
        self.assertEqual(("in_progress", "basics"), (report["state"], report["round"]["key"]))
        self.assertEqual(["app_type", "price_type", "purchases"], [q["key"] for q in report["round"]["questions"]])
        self.assertNotIn("data_types", answers)

    def test_a_list_declaration_is_filled_in_but_still_asked(self):
        self.start({"repo": str(self.repo)})
        self.start(adopt_proposal=True)
        report = self.start({"price_type": "free", "purchases": "no", "app_type": "app", "bundle_confirm": "yes",
                             "pages_connect": "later", "pages_status": "planned", "contact_public": "pending",
                             "listing_copy": "later", "tester_plan": "self", "tester_emails": "later",
                             "apple_account": "have", "play_account": "personal", "mac": "no", "age": "general"})
        self.assertEqual("declare_detail", report["round"]["key"])
        question = {q["key"]: q for q in report["round"]["questions"]}["data_types"]
        self.assertEqual("identifiers,usage", question["default"])
        self.assertIn(repo_hints.PARTIAL_NOTE, question["hint"])
        # Accepting the defaults never saves what was found as the whole list: the person still answers it.
        saved = self.start(accept_defaults=True)
        self.assertNotIn("data_types", saved["answers"])
        self.assertIn("data_types", [q["key"] for q in saved["round"]["questions"]])

    def test_another_folder_drops_what_was_taken_from_the_first(self):
        self.start({"repo": str(self.repo)})
        self.start(adopt_proposal=True)
        other = self.repo.parent / "notes"
        mac_app(other)
        report = self.start({"repo": str(other)})
        self.assertEqual({"repo"}, set(report["answers"]))
        self.assertEqual("review", report["state"])

    def test_accepting_needs_a_folder_and_cannot_change_it(self):
        with self.assertRaises(ValueError):
            self.start(adopt_proposal=True)
        self.start({"repo": str(self.repo)})
        with self.assertRaises(ValueError):
            self.start({"repo": str(self.repo)}, adopt_proposal=True)


if __name__ == "__main__":
    unittest.main()
