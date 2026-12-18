"""Build settings read from the app folder, and how registering, `go` and `build-settings` use them."""
import json
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest import mock

import build_settings
from builds import build_commands
import launchtower

TEAM = "ABCDE12345"
REAL_TEAM = build_settings.distribution_team


def pbxproj(targets, sdk="iphoneos"):
    """A project file with these targets: (name, product type, bundle, extra settings)."""
    rows = ["P0 /* Project */ = {isa = PBXProject; buildConfigurationList = LP; };",
            "LP = {isa = XCConfigurationList; buildConfigurations = (\n\t\tRP /* Release */,\n\t); };",
            f"RP = {{isa = XCBuildConfiguration; name = Release; buildSettings = {{\n\t\t\tSDKROOT = {sdk};\n\t\t}}; }};"]
    for number, (name, kind, bundle, extra) in enumerate(targets):
        rows.append(f"T{number} /* {name} */ = {{\n\t\t\tisa = PBXNativeTarget;\n\t\t\tbuildConfigurationList = L{number} /* list for \"{name}\" */;\n"
                    f"\t\t\tname = {name};\n\t\t\tproductType = \"com.apple.product-type.{kind}\";\n\t\t}};")
        rows.append(f"L{number} = {{isa = XCConfigurationList; buildConfigurations = (D{number}, R{number}, ); }};")
        rows += [f"{key}{number} /* {label} */ = {{isa = XCBuildConfiguration; name = {label}; buildSettings = {{\n"
                 f"\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = \"{bundle}{suffix}\";\n{extra}\t\t\t}}; }};"
                 for key, label, suffix in (("D", "Debug", ".debug"), ("R", "Release", ""))]
    return "// !$*UTF8*$!\n{\n\tarchiveVersion = 1;\n\tobjects = {\n\t\t" + "\n\t\t".join(rows) + "\n\t};\n\trootObject = P0;\n}\n"


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.repo = self.base / "app"
        self.repo.mkdir()
        self.out = self.base / "out"
        # The certificates of the Mac that runs the tests must not decide a result.
        team = mock.patch.object(build_settings, "distribution_team", return_value=None)
        self.team = team.start()
        self.addCleanup(team.stop)

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def derive(self, others=(), account=False, **target):
        return build_settings.derive(self.repo, {"platform": "ios", "bundle": "com.example.app", "build_method": "xcode", **target},
                                     self.out, others, account=account)


class XcodeTests(Case):
    signing = f"\t\t\t\tCODE_SIGN_STYLE = Automatic;\n\t\t\t\tDEVELOPMENT_TEAM = {TEAM};\n"

    def project(self, *more, signing=None, name="App", **options):
        self.write(f"{name}.xcodeproj/project.pbxproj", pbxproj(
            [("App", "application", "com.example.app", self.signing if signing is None else signing),
             ("AppTests", "bundle.unit-test", "com.example.app.tests", ""), *more], **options))

    def scheme(self, name, blueprint):
        self.write(f"App.xcodeproj/xcshareddata/xcschemes/{name}.xcscheme",
                   '<Scheme><BuildAction><BuildActionEntries><BuildActionEntry buildForArchiving="YES">'
                   f'<BuildableReference BlueprintName="{blueprint}"/></BuildActionEntry></BuildActionEntries></BuildAction></Scheme>')

    def test_a_new_xcode_project_gets_everything_a_build_needs(self):
        self.project()
        found = self.derive()
        values = found["values"]
        self.assertEqual((str(self.repo / "App.xcodeproj"), "App", TEAM), (values["project"], values["scheme"], values["team_id"]))
        self.assertEqual([], found["open"])
        options = plistlib.loads(found["files"][Path(values["export_options"])])
        self.assertEqual(("app-store-connect", "automatic", TEAM, False),
                         tuple(options[key] for key in ("method", "signingStyle", "teamID", "manageAppVersionAndBuildNumber")))
        target = {"platform": "ios", "build_method": "xcode", **values}
        self.assertEqual(str(self.out / "export/*.ipa"), build_settings.artifact_pattern(self.repo, target))
        archive, export = build_commands({"repo": str(self.repo)}, target)
        self.assertEqual(["xcodebuild", "-project", values["project"], "-scheme", "App"], archive[:5])
        self.assertIn(values["export_options"], export)

    def test_a_workspace_is_built_instead_of_the_project(self):
        self.project()
        (self.repo / "App.xcworkspace").mkdir()
        values = self.derive()["values"]
        command = build_commands({"repo": str(self.repo)}, {"platform": "ios", "build_method": "xcode", **values})[0]
        self.assertEqual(["-workspace", str(self.repo / "App.xcworkspace")], command[1:3])
        self.assertNotIn("-project", command)

    def test_the_shared_scheme_that_archives_the_app_is_used(self):
        self.project()
        self.scheme("Release build", "App")
        self.scheme("Other", "AppTests")
        self.assertEqual("Release build", self.derive()["values"]["scheme"])
        self.scheme("Another", "App")
        found = self.derive()
        self.assertNotIn("scheme", found["values"])
        self.assertIn("Another、Release build", found["open"][0])

    def test_the_target_with_the_registered_bundle_is_chosen_or_none(self):
        self.project(("Lite", "application", "com.example.lite", self.signing))
        self.assertEqual("App", self.derive()["values"]["scheme"])
        found = self.derive(bundle="com.example.unknown")
        self.assertEqual({"archive", "export_path"}, set(found["values"]))
        self.assertIn("Lite", found["open"][0])
        self.assertEqual([], self.derive(bundle="com.example.unknown", scheme="Lite")["open"])

    def test_manual_signing_and_a_missing_team_are_left_to_decide(self):
        self.project(signing=self.signing.replace("Automatic", "Manual"))
        found = self.derive()
        self.assertNotIn("export_options", found["values"])
        self.assertIn("手動署名", found["open"][0])
        options = self.write("ci/ExportOptions.plist", "")
        options.write_bytes(plistlib.dumps({"method": "app-store", "teamID": TEAM}))
        self.assertEqual((str(options), {}), (self.derive()["values"]["export_options"], self.derive()["files"]))
        self.project(signing="")
        options.unlink()
        found = self.derive()
        self.assertIn("team_id", found["open"][0])
        self.assertIn("export_options", self.derive(team_id=TEAM)["values"])
        self.assertEqual([], self.derive(team_id=TEAM)["open"])

    def test_a_missing_team_comes_from_the_other_apps_or_the_one_certificate(self):
        self.project(signing="")
        self.team.return_value = "ZZZZZ99999"
        found = self.derive()
        self.assertEqual(("ZZZZZ99999", []), (found["values"]["team_id"], found["open"]))
        self.assertIn("証明書", found["evidence"]["team_id"])
        other = ("Other", {"platform": "macos", "team_id": TEAM})
        self.assertEqual(TEAM, self.derive([other])["values"]["team_id"])
        disagree = self.derive([other, ("Third", {"platform": "ios", "team_id": "YYYYY88888"})])
        self.assertNotIn("team_id", disagree["values"])
        self.project()
        self.assertEqual(TEAM, self.derive()["values"]["team_id"])

    def test_the_archive_is_told_the_team_only_when_the_project_names_none(self):
        self.project(signing="")
        target = {"platform": "ios", "build_method": "xcode", "team_id": TEAM, **self.derive(team_id=TEAM)["values"]}
        command = lambda: build_commands({"repo": str(self.repo)}, target)[0]
        self.assertIn(f"DEVELOPMENT_TEAM={TEAM}", command())
        config = self.write("Config/App.xcconfig", "DEVELOPMENT_TEAM = ABCDE12345\n")
        self.assertNotIn(f"DEVELOPMENT_TEAM={TEAM}", command())
        config.unlink()
        self.project()
        self.assertNotIn(f"DEVELOPMENT_TEAM={TEAM}", command())

    def test_one_distribution_team_is_read_from_the_identity_names(self):
        row = '  {0}) ABC "Apple Distribution: Example Inc. ({1})"\n'
        for text, expected in ((row.format(1, TEAM), TEAM), (row.format(1, TEAM) + row.format(2, "ZZZZZ99999"), None),
                               (f'  1) ABC "Apple Development: Example ({TEAM})"\n', None)):
            with mock.patch.object(build_settings.subprocess, "run", return_value=mock.Mock(stdout=text)):
                self.assertEqual(expected, REAL_TEAM())

    def test_a_project_that_cannot_be_read_leaves_the_question_open(self):
        for text in ("", "{", "{ objects = { A = ", "{ objects = (1, 2); }"):
            self.write("App.xcodeproj/project.pbxproj", text)
            found = self.derive()
            self.assertNotIn("project", found["values"])
            self.assertIn("見つかりません", found["open"][0])

    def test_flutter_takes_only_the_team_of_its_own_platform(self):
        self.write("ios/Runner.xcodeproj/project.pbxproj", pbxproj([("Runner", "application", "com.example.app", self.signing)]))
        self.write("macos/Runner.xcodeproj/project.pbxproj",
                   pbxproj([("Runner", "application", "com.example.app", self.signing.replace(TEAM, "ZZZZZ99999"))], sdk="macosx"))
        self.assertEqual({"team_id": TEAM}, self.derive(build_method="flutter")["values"])
        self.assertEqual("ZZZZZ99999", self.derive(build_method="flutter", platform="macos")["values"]["team_id"])


class GradleTests(Case):
    def module(self, name="app", extra="", plugin='id("com.android.application")'):
        self.write("gradlew", "")
        self.write("build.gradle.kts", 'plugins {\n    id("com.android.application") version "8" apply false\n}\n')
        self.write(f"{name}/build.gradle.kts", f'plugins {{\n    {plugin}\n}}\nandroid {{\n    defaultConfig {{\n'
                   f'        applicationId = "com.example.app"\n    }}\n{extra}}}\n')

    def android(self, **target):
        return self.derive(platform="android", build_method="gradle", **target)

    def test_the_application_module_gives_the_task_and_the_output(self):
        for name, plugin, task in (("app", 'id("com.android.application")', ":app:bundleRelease"),
                                   ("apps/phone", "alias(libs.plugins.android.application)", ":apps:phone:bundleRelease")):
            with self.subTest(name=name):
                self.module(name, plugin=plugin)
                values = self.android()["values"]
                self.assertEqual(task, values["gradle_task"])
                self.assertEqual(str(self.repo / name / "build/outputs/bundle/release/*.aab"), build_settings.artifact_pattern(
                    self.repo, {"platform": "android", "build_method": "gradle", **values}))
                (self.repo / name / "build.gradle.kts").unlink()

    def test_product_flavors_are_not_guessed(self):
        self.module(extra='    flavorDimensions += "tier"\n')
        found = self.android()
        self.assertNotIn("gradle_task", found["values"])
        self.assertTrue(any("productFlavors" in text for text in found["open"]))
        self.assertFalse(any("productFlavors" in text for text in self.android(gradle_task=":app:bundleProRelease")["open"]))
        self.assertEqual(str(self.repo / "app/build/outputs/bundle/proRelease/*.aab"), build_settings.artifact_pattern(
            self.repo, {"platform": "android", "build_method": "gradle", "gradle_task": ":app:bundleProRelease"}))

    def test_account_values_come_from_the_other_apps_only_when_they_agree(self):
        self.module()
        jar = self.write("bundletool.jar", "")
        other = {"platform": "android", "provider": "play", "auth_env": "PLAY_KEY", "bundletool": str(jar)}
        others = [("A", other), ("B", {**other, "auth_env": "OTHER_KEY"}), ("C", {"platform": "ios", "provider": "apple"})]
        values = self.android(others=others, account=True)["values"]
        self.assertEqual(("play", str(jar)), (values["provider"], values["bundletool"]))
        self.assertNotIn("auth_env", values)
        self.assertNotIn("provider", self.android(others=others)["values"])


class RegisteredTests(Case):
    """Against the real command line, with a registered app."""
    def setUp(self):
        super().setUp()
        GradleTests.module(self, extra="    productFlavors {\n    }\n")
        self.save("profile", {"id": "app", "name": "App", "repo": str(self.repo), "targets": {
            "android": {"bundle": "com.example.app", "store_id": "com.example.app", "build_method": "gradle", "locales": ["ja-JP"]}}}, "register")
        self.save("release", {"app": "app", "platform": "android", "version": "1.0", "build": "1", "track": "production"}, "release")

    def call(self, *argv):
        return launchtower.run_parsed(launchtower.parse(["--workspace", str(self.base / "workspace"), *map(str, argv)]))

    def save(self, name, value, command):
        (self.base / "workspace").mkdir(exist_ok=True)
        path = self.base / f"{name}.json"
        path.write_text(json.dumps(value))
        self.assertEqual(0, self.call(command, path)[0])

    def saved(self, table):
        with launchtower.database(self.base / "workspace") as db:
            return json.loads(db.execute(f"SELECT data FROM {table}").fetchone()["data"])

    def test_a_setting_given_by_hand_moves_the_output_with_it(self):
        self.call("build-settings", "app")
        self.assertIsNone(self.saved("releases")["artifact_pattern"])
        for variant in ("Pro", "Lite"):
            code, _ = self.call("build-settings", "app", "--values-json", json.dumps({"android": {"gradle_task": f":app:bundle{variant}Release"}}))
            self.assertEqual(0, code)
            self.assertTrue(self.saved("releases")["artifact_pattern"].endswith(f"/{variant.lower()}Release/*.aab"))
        self.assertEqual(":app:bundleLiteRelease", self.saved("profiles")["targets"]["android"]["gradle_task"])

    def test_what_is_not_a_build_setting_is_refused(self):
        for values in ({"android": {"signer_sha256": "a" * 64}}, {"android": {"gradle_task": "clean"}}, {"ios": {"scheme": "App"}}, {}):
            with self.subTest(values=values):
                self.assertNotEqual(0, self.call("build-settings", "app", "--values-json", json.dumps(values))[0])

    def test_an_output_the_person_registered_is_kept(self):
        self.save("release", {"app": "app", "platform": "android", "version": "1.0", "build": "1", "track": "production",
                              "artifact_pattern": str(self.base / "mine/*.aab")}, "release")
        self.call("build-settings", "app", "--values-json", '{"android": {"gradle_task": ":app:bundleProRelease"}}')
        self.assertEqual(str(self.base / "mine/*.aab"), self.saved("releases")["artifact_pattern"])


if __name__ == "__main__":
    unittest.main()
