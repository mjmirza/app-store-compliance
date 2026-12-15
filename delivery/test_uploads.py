import argparse
from pathlib import Path
import tempfile
import unittest

import uploads
from launchtower import ROOT, database, execute, save_config


class UploadPlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)

    def make(self, name, size):
        path = self.folder / name
        path.write_bytes(b"0" * size)
        return str(path)

    def test_big_aab_outside_scope_is_a_planned_manual_step_with_both_reasons(self):
        aab = self.make("app-release.aab", 11_600_000)
        result = uploads.plan([aab], "Play Console", readable_roots=[ROOT])
        self.assertEqual("manual_drag", result["route"])
        row = result["files"][0]
        self.assertEqual(["too_large", "outside_session_scope"], row["reasons"])
        step = result["manual_step"]
        self.assertIn("open -R", step["reveal_command"])
        self.assertIn("record-readback", step["readback"])
        self.assertIn("承認", step["stays_with_person"])
        self.assertEqual("app_owner", result["shrink"]["decision"])

    def test_exactly_ten_mb_is_refused_but_just_under_is_allowed(self):
        self.assertEqual("manual_drag", uploads.plan([self.make("a.aab", 10 * 1024 * 1024)], "x", [self.folder])["route"])
        self.assertEqual("browser_upload", uploads.plan([self.make("b.aab", 10 * 1024 * 1024 - 1)], "x", [self.folder])["route"])

    def test_small_file_in_scope_goes_through_the_browser_and_unknown_scope_is_not_a_pass(self):
        small = self.make("shot.png", 1000)
        self.assertEqual("browser_upload", uploads.plan([small], "x", [self.folder])["route"])
        unknown = uploads.plan([small], "x")
        self.assertEqual("unknown", unknown["files"][0]["scope"])
        self.assertIn("未確認", unknown["files"][0]["message"])

    def test_several_files_over_limit_together_are_sent_one_per_call(self):
        files = [self.make(f"s{i}.png", 6 * 1024 * 1024) for i in range(2)]
        result = uploads.plan(files, "x", [self.folder])
        self.assertEqual("browser_upload", result["route"])
        self.assertTrue(result["one_file_per_call"])

    def test_secrets_are_blocked_and_never_copied(self):
        names = ["upload.jks", "signing.properties", "key.properties", "AuthKey.p8", "my-keystore.bin", ".env"]
        paths = [self.make(name, 10) for name in names]
        result = uploads.plan(paths, "x", [self.folder])
        self.assertEqual("blocked", result["route"])
        self.assertEqual({"secret"}, {row["state"] for row in result["files"]})
        staged = uploads.stage(paths + [self.make("app.aab", 10)], self.folder / "stage")
        self.assertEqual(["app.aab"], [Path(item).name for item in staged["copied"]])
        self.assertEqual(sorted(names), sorted(staged["refused"]))

    def test_files_of_one_name_keep_their_folders_and_nothing_is_overwritten(self):
        for folder in ("phone", "tablet-7"):
            (self.folder / "shots" / folder).mkdir(parents=True)
        first, second = self.make("shots/phone/01.png", 10), self.make("shots/tablet-7/01.png", 20)
        stage = self.folder / "stage"
        staged = uploads.stage([first, second], stage)
        self.assertEqual({"phone/01.png": 10, "tablet-7/01.png": 20},
                         {str(Path(item).relative_to(stage)): Path(item).stat().st_size for item in staged["copied"]})
        again = uploads.stage([second, first], stage)
        self.assertEqual([], again["copied"])
        self.assertEqual(["tablet-7/01.png", "phone/01.png"], again["collided"])
        self.assertEqual(10, (stage / "phone/01.png").stat().st_size)
        twice = uploads.stage([first, first], self.folder / "other")
        self.assertEqual((1, ["01.png"]), (len(twice["copied"]), twice["collided"]))

    def test_a_link_to_a_key_is_neither_planned_nor_copied(self):
        key = Path(self.make("upload.jks", 10))
        link = self.folder / "app-release.aab"
        link.symlink_to(key)
        self.assertEqual("secret", uploads.inspect([str(link)], [self.folder])["files"][0]["state"])
        harmless = self.folder / "copy.aab"
        harmless.symlink_to(Path(self.make("real.aab", 10)))
        staged = uploads.stage([str(link), str(harmless)], self.folder / "stage")
        self.assertEqual([], staged["copied"])
        self.assertEqual(["app-release.aab", "copy.aab"], staged["refused"])

    def test_missing_file_blocks_without_raising(self):
        self.assertEqual("blocked", uploads.plan([str(self.folder / "none.aab")], "x")["route"])

    def test_shrink_is_only_offered_for_an_oversized_bundle(self):
        self.assertIsNone(uploads.plan([self.make("a.png", 100)], "x", [self.folder])["shrink"])

    def test_command_reports_through_execute_and_changes_nothing(self):
        aab = self.make("app.aab", 11_600_000)
        with database(self.folder) as db:
            save_config(db, "profiles", {"id": "fx", "name": "Fx", "repo": str(ROOT), "targets": {
                "android": {"platform": "android", "bundle": "org.example.fx", "locales": ["ja"], "build_method": "ci"}}})
            save_config(db, "releases", {"id": "fx/android/1/1/internal", "app": "fx", "platform": "android", "version": "1",
                                         "build": "1", "track": "internal", "regions": ["JP"], "artifact": aab})
            out = execute(self.folder, db, argparse.Namespace(command="upload-plan", id="fx/android/1/1/internal", file=None,
                                                              readable_root=[str(ROOT)], stage_dir=None))["upload_plan"]
        self.assertEqual("manual_drag", out["route"])
        self.assertIn("Play Console", out["manual_step"]["steps"][0])


if __name__ == "__main__":
    unittest.main()
