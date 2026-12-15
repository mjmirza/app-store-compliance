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

    def test_cli_needs_exactly_one_target(self):
        with tempfile.TemporaryDirectory() as folder, database(Path(folder)) as db:
            for kwargs in ({"id": None, "repo": None}, {"id": "x", "repo": self.repo}):
                with self.assertRaises(ValueError):
                    execute(Path(folder), db, argparse.Namespace(command="fix-plan", **kwargs))
            result = execute(Path(folder), db, argparse.Namespace(command="fix-plan", id=None, repo=self.repo))
        self.assertFalse(result["fix_plan"]["applied"])


if __name__ == "__main__":
    unittest.main()
