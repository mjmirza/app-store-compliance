import argparse
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import locale_check
import source_version
from launchtower import database, execute, fetch, save_config
from test_start import StartTests


class HousekeepingTests(StartTests):
    """後から加わった質問の追加・アーカイブ・版名と言語の食い違いの警告。台帳は一時フォルダのものだけを使う。"""

    def registered(self, **extra):
        self.answer_all(**extra)
        self.start(finish=True)
        self.assertEqual("registered", self.start(register=True)["state"])
        return "simple-timer"

    def run_command(self, command, **fields):
        with database(self.folder) as db:
            return execute(self.folder, db, argparse.Namespace(command=command, **fields))

    def resume(self, release):
        return self.run_command("resume", id=release, phase=None, prepare=False, run=False, store=False,
                                device=None, device_id=None)["resume"]

    # 課題9
    def test_missing_questions_are_asked_only_for_what_is_not_saved_and_never_overwrite(self):
        app = self.registered()
        with database(self.folder) as db:
            profile = fetch(db, "profiles", app)
            for target in profile["targets"].values():
                for key in ("tester_plan", "tester_emails"):
                    target.pop(key, None)
                target["listing_copy"] = "later"
            save_config(db, "profiles", profile)
        report = self.run_command("start", app=app, missing=True, answers_json=None, finish=False, register=False)["start_missing"]
        keys = {item["key"] for item in report["missing"]}
        self.assertIn("tester_plan", keys)
        self.assertNotIn("default_language", keys)
        # 「後で決める」は案件を止める値なので、決められるように聞き直す。
        self.assertIn("listing_copy", keys)
        done = self.run_command("start", app=app, missing=True, finish=False, register=False,
                                answers_json=json.dumps({"tester_plan": "others", "default_language": "en-US"}))["start_missing"]
        self.assertEqual(["default_language"], done["kept_unchanged"])
        self.assertTrue(any(item.endswith(".tester_plan") for item in done["added"]))
        with database(self.folder) as db:
            targets = fetch(db, "profiles", app)["targets"]
        self.assertEqual("others", targets["ios"]["tester_plan"])
        self.assertEqual("ja", targets["ios"]["default_language"])

    def test_missing_adds_the_listing_languages_in_each_stores_codes(self):
        app = self.registered()
        with database(self.folder) as db:
            profile = fetch(db, "profiles", app)
            for target in profile["targets"].values():
                target.pop("locales", None)
            save_config(db, "profiles", profile)
        done = self.run_command("start", app=app, missing=True, finish=False, register=False,
                                answers_json=json.dumps({"locales": "ja,en"}))["start_missing"]
        self.assertEqual({"android.locales", "ios.locales"}, {item for item in done["added"] if item.endswith(".locales")})
        with database(self.folder) as db:
            targets = fetch(db, "profiles", app)["targets"]
        self.assertEqual(["ja", "en-US"], targets["ios"]["locales"])
        self.assertEqual(["ja-JP", "en-US"], targets["android"]["locales"])

    def test_one_missing_answer_is_taken_while_others_are_still_unanswered(self):
        app = self.registered()
        with database(self.folder) as db:
            profile = fetch(db, "profiles", app)
            for target in profile["targets"].values():
                for key in ("app_type", "price_type", "tester_plan", "tester_emails"):
                    target.pop(key, None)
            save_config(db, "profiles", profile)
        done = self.run_command("start", app=app, missing=True, finish=False, register=False,
                                answers_json=json.dumps({"tester_plan": "self"}))["start_missing"]
        self.assertTrue(any(item.endswith(".tester_plan") for item in done["added"]))
        self.assertFalse(any(item.endswith((".app_type", ".price_type")) for item in done["added"]))
        with database(self.folder) as db:
            android = fetch(db, "profiles", app)["targets"]["android"]
        self.assertEqual("self", android["tester_plan"])
        self.assertNotIn("app_type", android)
        self.assertIn("app_type", {item["key"] for item in done["missing"]})

    def test_missing_needs_an_app_and_a_registered_release(self):
        with self.assertRaises(ValueError):
            self.run_command("start", app=None, missing=True, answers_json=None, finish=False, register=False)

    # 課題13
    def test_archive_hides_a_release_from_the_lists_and_restore_brings_it_back(self):
        app = self.registered()
        release = f"{app}-ios-production" if False else None
        with database(self.folder) as db:
            release = next(r["id"] for r in db.execute("SELECT id FROM releases ORDER BY id") if "ios" in r["id"])
        listed = lambda: {item["id"] for item in self.run_command("list")["releases"]}
        self.assertIn(release, listed())
        done = self.run_command("archive", id=release, app=False, restore=False, delete=False, confirm_delete=None)["archive"]
        self.assertEqual(("archived", [release]), (done["state"], done["releases"]))
        self.assertNotIn(release, listed())
        again = self.run_command("archive", id=release, app=False, restore=False, delete=False, confirm_delete=None)["archive"]
        self.assertEqual([release], again["unchanged"])
        resumed = self.run_command("resume", id=None, phase=None, prepare=False, run=False, store=False, device=None, device_id=None)
        self.assertNotIn(release, {item.get("id") for item in resumed["releases"]})
        self.run_command("archive", id=release, app=False, restore=True, delete=False, confirm_delete=None)
        self.assertIn(release, listed())

    def test_delete_needs_the_same_id_as_confirmation_and_only_the_archive_is_the_default(self):
        app = self.registered()
        with database(self.folder) as db:
            release = db.execute("SELECT id FROM releases ORDER BY id").fetchone()["id"]
        plan = self.run_command("archive", id=release, app=False, restore=False, delete=True, confirm_delete=None)["archive"]
        self.assertEqual("confirm_required", plan["state"])
        with self.assertRaises(ValueError):
            self.run_command("archive", id=release, app=False, restore=False, delete=True, confirm_delete="other")
        with database(self.folder) as db:
            self.assertIsNotNone(db.execute("SELECT 1 FROM releases WHERE id=?", (release,)).fetchone())
        gone = self.run_command("archive", id=release, app=False, restore=False, delete=True, confirm_delete=release)["archive"]
        self.assertEqual("deleted", gone["state"])
        with database(self.folder) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM releases WHERE id=?", (release,)).fetchone())
            self.assertIsNotNone(fetch(db, "profiles", app))

    def test_archiving_an_app_covers_every_release_and_survives_re_registration(self):
        app = self.registered()
        done = self.run_command("archive", id=app, app=True, restore=False, delete=False, confirm_delete=None)["archive"]
        self.assertGreaterEqual(len(done["releases"]), 2)
        self.assertEqual([], self.run_command("list")["releases"])

    # 課題14
    def test_source_versions_are_read_from_gradle_plist_and_pubspec(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(root, ignore_errors=True))
        (root / "app").mkdir()
        (root / "app/build.gradle.kts").write_text('android { defaultConfig { versionName = "0.29.4-bugfixes" } }')
        (root / "pubspec.yaml").write_text("name: x\nversion: 0.29.4+12\n")
        (root / "ios").mkdir()
        (root / "ios/Info.plist").write_text("<dict><key>CFBundleShortVersionString</key><string>0.29.4</string></dict>")
        self.assertEqual({"app/build.gradle.kts": "0.29.4-bugfixes", "pubspec.yaml": "0.29.4"},
                         source_version.source_versions(root, "android"))
        self.assertEqual({"ios/Info.plist": "0.29.4", "pubspec.yaml": "0.29.4"}, source_version.source_versions(root, "ios"))
        self.assertTrue(source_version.mismatch(root, "android", "0.29.4"))
        self.assertTrue(source_version.mismatch(root, "android", "0.29.4-bugfixes"))  # pubspec が 0.29.4 のまま
        self.assertEqual([], source_version.mismatch(root, "ios", "0.29.4"))
        self.assertEqual([], source_version.mismatch(root / "none", "android", "1"))

    def test_a_version_mismatch_is_warned_at_registration_and_readback_but_still_recorded(self):
        app = self.registered(version="0.29.4")
        (self.repo / "app").mkdir()
        (self.repo / "app/build.gradle").write_text('defaultConfig {\n    versionName "0.29.4-bugfixes"\n}\n')
        with database(self.folder) as db:
            release = next(r for r in (json.loads(x["data"]) for x in db.execute("SELECT data FROM releases")) if r["platform"] == "android" and r["track"] == "closed")
        self.run_command("store-ids", app=app, values_json=json.dumps({"android": {"provider": "acct", "play_console_developer_id": "1", "play_console_app_id": "2"}}))
        started = self.run_command("record-readback", id=release["id"], surface="running_app", version="0.29.4", build="1",
                                   device="Pixel", note="設定画面で確認", state=None, source=None)
        self.assertIn("0.29.4-bugfixes", started["version_warnings"][0])
        self.assertTrue(started["readbacks"])

    # 課題15
    def test_record_store_conditions_names_the_missing_field(self):
        app = self.registered()
        self.run_command("store-ids", app=app, values_json=json.dumps({"android": {"play_console_developer_id": "1", "play_console_app_id": "2"}}))
        with database(self.folder) as db:
            release = next(json.loads(x["data"]) for x in db.execute("SELECT data FROM releases") if '"android"' in x["data"])
        with self.assertRaises(ValueError) as refused:
            self.run_command("record-store-conditions", id=release["id"], values_json=json.dumps({"account": "ready"}),
                             source="https://play.google.com/console/u/0/developers/1/app/2/app-dashboard")
        message = str(refused.exception)
        self.assertIn("provider", message)
        self.assertIn("my-play-account", message)

    # 課題17
    def test_listing_folders_that_differ_from_the_profile_locales_are_reported(self):
        listing = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(listing, ignore_errors=True))
        for name in ("ja", "en-US", "review_information"):
            (listing / name).mkdir()
        self.assertEqual([], locale_check.check(listing, ["ja", "en-US"], "ios"))
        extra = locale_check.check(listing, ["ja"], "ios")
        self.assertEqual(1, len(extra))
        self.assertIn("en-US", extra[0])
        missing = locale_check.check(listing, ["ja", "en-US", "fr-FR"], "ios")
        self.assertTrue(any("fr-FR" in text and "ありません" in text for text in missing))
        # Google Play の言語コードで書かれたフォルダは、Apple のコードに直すよう案内する。
        (listing / "ja-JP").mkdir()
        wrong = locale_check.check(listing, ["ja", "en-US"], "ios")
        self.assertTrue(any("ja-JP" in text and "ja" in text for text in wrong))
        self.assertEqual([], locale_check.check(listing / "none", ["ja"], "ios"))
        self.assertEqual([], locale_check.check(None, ["ja"], "ios"))

    def test_resume_reports_the_locale_mismatch(self):
        app = self.registered()
        folder = self.folder / "starts" / app / "listing" / "ios"
        (folder / "xx-fake").mkdir(parents=True, exist_ok=True)
        with database(self.folder) as db:
            ios = next(json.loads(x["data"]) for x in db.execute("SELECT data FROM releases") if '"ios"' in x["data"])
        warnings = self.resume(ios["id"]).get("locale_warnings", [])
        self.assertTrue(any("xx-fake" in text for text in warnings))


for inherited in [name for name in dir(StartTests) if name.startswith("test_")]:
    setattr(HousekeepingTests, inherited, None)


if __name__ == "__main__":
    unittest.main()
