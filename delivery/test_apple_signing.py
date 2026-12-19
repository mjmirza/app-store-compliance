"""The Apple sign-in and certificates are checked before the first build, and each missing one is explained."""
import argparse
import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import apple_signing
import autopilot
import launchtower

TEAM = "ABCDE12345"
READ = f"App Store Connect team IDs for account (null) are (\n    {TEAM}\n)\n"


class SigningReadinessTests(unittest.TestCase):
    def found(self, output, code=0):
        return patch("apple_signing.subprocess.run", return_value=subprocess.CompletedProcess([], code, stdout=output, stderr=""))

    def test_certificates_are_read_by_kind_and_team(self):
        with self.found(f'1) AA "Apple Distribution: A Person ({TEAM})"\n2) BB "3rd Party Mac Developer Installer: A Person ({TEAM})"\n'
                        '3) CC "Apple Development: A Person (ZZZZZ99999)"\n'):
            self.assertEqual({"distribution": {TEAM}, "installer": {TEAM}}, apple_signing.certificates())
        with self.found("", 1):
            self.assertIsNone(apple_signing.certificates())

    def test_the_sign_in_is_only_called_ok_or_missing_on_what_xcode_said(self):
        self.assertEqual("ok", apple_signing.read_sign_in("", READ, TEAM))
        self.assertEqual("missing", apple_signing.read_sign_in("Your session has expired. Please log in.", READ, TEAM))
        for log, team in (("", TEAM), (READ, "ZZZZZ99999"), ("error: offline", None)):
            self.assertEqual("unknown", apple_signing.read_sign_in("", log, team))

    def test_the_probe_removes_the_log_that_names_the_account(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name) / "Check_1.xcdistributionlogs"
            folder.mkdir()
            (folder / "IDEDistribution.verbose.log").write_text(READ)
            with self.found(f'Created bundle at path "{folder}".') as run:
                self.assertEqual("ok", apple_signing.ask_xcode(TEAM)["sign_in"])
            self.assertFalse(folder.exists())
            self.assertNotIn("-allowProvisioningUpdates", run.call_args.args[0])

    def rows(self, platforms, held, state="ok", profile="unknown", bundles=None):
        with patch("apple_signing.sys.platform", "darwin"), patch("apple_signing.shutil.which", return_value="/usr/bin/xcodebuild"), \
                patch("apple_signing.certificates", return_value=held), patch("apple_signing.ask_xcode", return_value={"sign_in": state, "profile": profile}):
            return apple_signing.checks(platforms, TEAM, bundles=bundles)

    def test_the_installer_certificate_is_asked_for_macos_only_and_explained(self):
        rows = self.rows({"ios", "macos"}, {"distribution": {TEAM}, "installer": set()})
        self.assertEqual([], apple_signing.steps(rows, "ios"))
        step, = apple_signing.steps(rows, "macos")
        self.assertIn(".pkg", step["reason"])
        self.assertIn("Manage Certificates", step["resume_when"])
        left = autopilot.handoff([({"id": "x", "app": "a", "platform": "macos"}, {}, [step])])
        self.assertEqual(["mac_setup"], [item["code"] for item in left["person"]])
        self.assertEqual(step["resume_when"], left["person"][0]["do"])
        self.assertNotIn("installer", [row["name"] for row in self.rows({"ios"}, {"distribution": {TEAM}, "installer": set()})])

    def test_what_cannot_be_read_is_unknown_and_holds_nothing(self):
        rows = self.rows({"macos"}, None, "unknown")
        self.assertEqual({"unknown"}, {row["state"] for row in rows})
        self.assertEqual([], apple_signing.steps(rows, "macos"))
        self.assertEqual([], self.rows({"android"}, None))

    def test_a_profile_is_missing_only_when_a_signed_in_xcode_said_so(self):
        said = "error: exportArchive No profiles for 'com.example.app' were found"
        for output, code, signed_in, state in ((said, 70, "ok", "missing"), (said, 70, "missing", "unknown"), (said, 70, "unknown", "unknown"),
                                               ("No profiles for 'com.example.other' were found", 70, "ok", "unknown"),
                                               ("error: offline", 70, "ok", "unknown"), ("** EXPORT SUCCEEDED **", 0, "ok", "ok")):
            with self.subTest(output=output, signed_in=signed_in), self.found(output, code), \
                    patch("apple_signing.read_sign_in", return_value=signed_in):
                self.assertEqual(state, apple_signing.ask_xcode(TEAM, "com.example.app", "ios")["profile"])

    def test_each_platform_names_its_own_missing_profile(self):
        held = {"distribution": {TEAM}, "installer": {TEAM}}
        rows = self.rows({"ios", "macos"}, held, profile="missing", bundles={"ios": "com.example.app", "macos": "com.example.app"})
        for platform, label in (("ios", "iOS"), ("macos", "macOS")):
            step, = apple_signing.steps(rows, platform)
            self.assertIn(f"com.example.app、{label}", step["title"])
            self.assertIn("Bundle ID", step["resume_when"])
        self.assertNotIn("profile", [row["name"] for row in self.rows({"ios"}, held)])

    def test_manual_signing_needs_no_sign_in(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "options.plist"
            path.write_bytes(plistlib.dumps({"signingStyle": "manual"}))
            self.assertFalse(apple_signing.automatic(path))
        self.assertTrue(apple_signing.automatic(None))


class GoSigningTests(unittest.TestCase):
    def run_go(self, state):
        """go_run on one macOS version whose source is clean and that has no artifact, with the sign-in in `state`."""
        calls = []
        release = {"id": "a/macos/1/1/production", "app": "a", "platform": "macos", "version": "1", "build": "1", "track": "production"}
        profile = {"id": "a", "repo": "/nowhere", "targets": {"macos": {"build_method": "xcode", "team_id": TEAM, "bundle": "com.example.app", "locales": ["ja"]}}}

        def fake(folder, db, args, **rest):
            calls.append(args)
            return {"resume": {"state": "waiting", "steps": [], "progress": [], "checks": [
                {"name": "source", "state": "pass"}, {"name": "artifact", "state": "pending"}]}}

        class Rows:
            def execute(self, *args):
                return [{"data": launchtower.json.dumps(release)}]
        rows = [{**apple_signing.SIGN_IN, "state": state, "platforms": ["macos"]}]
        with patch.object(launchtower, "execute", fake), patch.object(launchtower, "wait_for_host"), \
                patch.object(launchtower, "fill_build_settings", return_value={}), \
                patch.object(launchtower, "fetch", lambda db, table, name: profile if table == "profiles" else release), \
                patch.object(launchtower, "version_warnings", return_value={}), \
                patch("start.missing_report", return_value={"missing": []}), \
                patch("apple_signing.checks", return_value=rows) as checked:
            result = launchtower.go_run(Path("/nowhere"), Rows(), argparse.Namespace(to_store=False, no_build=False, wait=0), profile)
        self.assertEqual({"macos": "com.example.app"}, checked.call_args.kwargs["bundles"])
        return result, [call for call in calls if call.build_missing]

    def test_an_expired_sign_in_is_the_persons_first_work_and_no_build_starts(self):
        result, built = self.run_go("missing")
        self.assertEqual([], built)
        self.assertEqual("mac_setup", result["left"]["person"][0]["code"])
        self.assertIn("本人の作業", result["next"])

    def test_a_ready_or_unreadable_mac_builds(self):
        for state in ("ok", "unknown"):
            result, built = self.run_go(state)
            self.assertEqual(1, len(built))
            self.assertEqual([], result["left"]["person"])


if __name__ == "__main__":
    unittest.main()
