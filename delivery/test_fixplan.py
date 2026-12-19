import argparse
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest

from fixplan import proposals
from launchtower import database, execute


def tree_hash(root):
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(root).rglob("*")) if p.is_file() and ".git/" not in str(p)}


class FixPlanTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name) / "app"
        for path, text in {"ios/Runner/Info.plist": "<plist><dict></dict></plist>",
                           "android/app/build.gradle.kts": "android { buildTypes { release { } } }",
                           "lib/main.dart": "void main() {}"}.items():
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / path).write_text(text)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)

    def by_code(self):
        return {item["code"]: item for item in proposals(self.repo)}

    def test_every_known_gap_is_proposed_with_a_change_and_nothing_is_written(self):
        before = tree_hash(self.repo)
        found = self.by_code()
        self.assertEqual(before, tree_hash(self.repo))
        for code in ("APPLE-EXPORT-COMPLIANCE-MISSING", "ANDROID-R8-OPTIMIZATION-MISSING",
                     "GOOGLE-MISSING-PRIVACY-POLICY", "SIGNING-SECRET-NOT-IGNORED"):
            self.assertEqual("needed", found[code]["state"], code)
            self.assertFalse(found[code]["applied"])
        self.assertIn("isMinifyEnabled = true", found["ANDROID-R8-OPTIMIZATION-MISSING"]["change"])
        self.assertTrue(found["APPLE-EXPORT-COMPLIANCE-MISSING"]["owner_decision"])
        self.assertTrue(found["GOOGLE-MISSING-PRIVACY-POLICY"]["owner_decision"])

    def test_fixed_project_reports_ok_and_target_sdk_is_left_to_the_artifact(self):
        (self.repo / "ios/Runner/Info.plist").write_text("<key>ITSAppUsesNonExemptEncryption</key><false/>")
        (self.repo / "android/app/build.gradle.kts").write_text("release { isMinifyEnabled = true }")
        (self.repo / "lib/main.dart").write_text("const privacyPolicyUrl = 'x';")
        (self.repo / "android/.gitignore").write_text("key.properties\n*.jks\n*.keystore\n")
        found = self.by_code()
        for code in ("APPLE-EXPORT-COMPLIANCE-MISSING", "ANDROID-R8-OPTIMIZATION-MISSING",
                     "GOOGLE-MISSING-PRIVACY-POLICY", "SIGNING-SECRET-NOT-IGNORED"):
            self.assertEqual("ok", found[code]["state"], code)
        self.assertEqual("not_checked", found["GOOGLE-TARGET-API"]["state"])
        self.assertIn("AAB", found["GOOGLE-TARGET-API"]["why"])

    def test_tracked_signing_file_is_named_but_its_contents_are_never_read(self):
        secret = "storePassword=SECRETVALUE"
        (self.repo / "android/key.properties").write_text(secret)
        subprocess.run(["git", "-C", str(self.repo), "add", "-f", "android/key.properties"], check=True)
        found = self.by_code()["SIGNING-SECRET-TRACKED"]
        self.assertIn("android/key.properties", found["file"])
        self.assertNotIn("SECRETVALUE", repr(proposals(self.repo)))

    def xcode(self, settings, plist="<plist><dict></dict></plist>", swift="import SwiftUI"):
        """An Xcode project with one app target, whose two configurations carry `settings`."""
        repo = Path(self.repo).parent / "native"
        blocks = "".join(f"\t\tC{number} = {{\n\t\t\tisa = XCBuildConfiguration;\n\t\t\tbuildSettings = {{\n"
                         f"\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = com.example.app;\n{lines}\t\t\t}};\n\t\t}};\n"
                         for number, lines in enumerate(settings))
        for path, text in {"App.xcodeproj/project.pbxproj": blocks, "App/Info.plist": plist, "App/App.swift": swift,
                           "AppTests/Policy.swift": "let privacyPolicy = 1"}.items():
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text(text)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        return repo, {item["code"]: item for item in proposals(repo)}

    GENERATED = "\t\t\t\tGENERATE_INFOPLIST_FILE = YES;\n"
    EXEMPT = "\t\t\t\tINFOPLIST_KEY_ITSAppUsesNonExemptEncryption = NO;\n"

    def test_an_xcode_project_gets_its_own_proposals_and_no_android_ones(self):
        repo, found = self.xcode([self.GENERATED, self.GENERATED])
        self.assertEqual({"APPLE-EXPORT-COMPLIANCE-MISSING", "APPLE-5.1.1-MISSING-PRIVACY-POLICY", "APPLE-PRIVACY-NUTRITION-LABELS"}, set(found))
        for item in found.values():
            self.assertEqual("needed", item["state"])
            self.assertTrue(item["owner_decision"])
        self.assertEqual("App.xcodeproj/project.pbxproj", found["APPLE-EXPORT-COMPLIANCE-MISSING"]["file"])
        self.assertIn("INFOPLIST_KEY_", found["APPLE-EXPORT-COMPLIANCE-MISSING"]["change"])
        before = tree_hash(repo)
        proposals(repo)
        self.assertEqual(before, tree_hash(repo))

    def test_an_xcode_key_counts_only_when_every_configuration_has_it(self):
        half = self.xcode([self.GENERATED + self.EXEMPT, self.GENERATED])[1]
        self.assertEqual("needed", half["APPLE-EXPORT-COMPLIANCE-MISSING"]["state"])
        repo = self.xcode([self.GENERATED + self.EXEMPT] * 2, swift="let privacyPolicyURL = 1")[0]
        (repo / "App/PrivacyInfo.xcprivacy").write_text("<key>NSPrivacyCollectedDataTypes</key><array/>")
        self.assertEqual({"ok"}, {item["state"] for item in proposals(repo)})

    def test_an_info_plist_xcode_does_not_generate_is_the_file_to_change(self):
        named = "\t\t\t\tINFOPLIST_FILE = App/Info.plist;\n"
        found = self.xcode([named, named])[1]["APPLE-EXPORT-COMPLIANCE-MISSING"]
        self.assertEqual(("needed", "App/Info.plist"), (found["state"], found["file"]))
        self.assertIn("<false/>", found["change"])
        found = self.xcode([named, named], plist="<key>ITSAppUsesNonExemptEncryption</key><false/>")[1]
        self.assertEqual("ok", found["APPLE-EXPORT-COMPLIANCE-MISSING"]["state"])

    def test_cli_needs_exactly_one_target(self):
        with tempfile.TemporaryDirectory() as folder, database(Path(folder)) as db:
            for kwargs in ({"id": None, "repo": None}, {"id": "x", "repo": self.repo}):
                with self.assertRaises(ValueError):
                    execute(Path(folder), db, argparse.Namespace(command="fix-plan", **kwargs))
            result = execute(Path(folder), db, argparse.Namespace(command="fix-plan", id=None, repo=self.repo))
        self.assertFalse(result["fix_plan"]["applied"])


if __name__ == "__main__":
    unittest.main()
