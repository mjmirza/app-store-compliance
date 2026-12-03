import argparse
import json
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import start as guide
from storegate import database, execute, fetch, save_config


class StartTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.folder = root / "workspace"
        self.repo = root / "app"
        self.repo.mkdir()
        for name in ("storegate.device_inventory",):
            patcher = patch(name, return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)

    def folder_reset(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name) / "workspace"

    def start(self, answers=None, **flags):
        args = argparse.Namespace(command="start", answers_json=None if answers is None else json.dumps(answers),
                                  **{"finish": False, "register": False, **flags})
        with database(self.folder) as db:
            return execute(self.folder, db, args)["start"]

    def answer_all(self, **extra):
        values = {"platforms": "android,ios", "app_source": "new", "name": "Simple Timer", "framework": "flutter",
                  "repo": str(self.repo), "bundle": "dev.storegatetest.simpletimer", "bundle_confirm": "yes",
                  "version": "1.0.0", "build": "1", "apple_account": "have", "play_account": "personal", "mac": "no",
                  "support_place": "github_pages", "policy_place": "github_pages", "public_ready": "no"}
        return self.start({**values, **extra})

    def test_a_registered_draft_gives_way_to_the_next_app(self):
        self.answer_all()
        self.start(finish=True)
        self.assertEqual("registered", self.start(register=True)["state"])
        report = self.start()
        self.assertEqual({}, report["answers"])
        self.assertEqual(1, report["round"]["number"])

    def test_first_round_asks_for_platforms_first_with_at_most_three_questions(self):
        report = self.start()
        self.assertEqual("in_progress", report["state"])
        self.assertEqual(["platforms", "app_source", "name"], [q["key"] for q in report["round"]["questions"]])
        self.assertEqual(1, report["round"]["number"])

    def test_rounds_advance_and_stay_resumable_across_calls(self):
        self.start({"platforms": "ios, android", "app_source": "new", "name": "Simple Timer"})
        report = self.start()
        self.assertEqual("ids", report["round"]["key"])
        self.assertEqual("android,ios", report["answers"]["platforms"])
        self.assertTrue(all(len(self.start()["round"]["questions"]) <= 3 for _ in range(1)))

    def test_pending_is_accepted_and_listed_but_blocks_registration_files(self):
        self.answer_all(version="pending")
        report = self.start()
        self.assertIn("最初の版", report["undecided"])
        self.assertEqual("incomplete", report["state"])
        with self.assertRaises(ValueError):
            self.start(finish=True)

    def test_urls_contacts_and_bad_ids_are_refused_and_nothing_is_saved(self):
        for answers in ({"name": "me@example.org"}, {"name": "https://example.org"}, {"bundle": "nodots"},
                        {"platforms": "windows"}, {"repo": "relative/path"}, {"unknown": "x"}):
            with self.assertRaises(ValueError):
                self.start(answers)
        self.assertEqual({}, self.start()["answers"])

    def test_the_id_comes_second_with_its_rules_shown_from_the_first_round(self):
        first = self.start()
        self.assertEqual(["android", "apple"], sorted({row["family"] for row in first["id_rules"]}))
        second = self.start({"platforms": "ios", "app_source": "new", "name": "Simple Timer"})
        self.assertEqual("ids", second["round"]["key"])
        self.assertEqual(["bundle"], [q["key"] for q in second["round"]["questions"]])
        self.assertEqual({"apple"}, {row["family"] for row in second["id_rules"]})
        self.assertIn("APPLE-BUNDLE-ID-CHARACTERS", [row["id"] for row in second["id_rules"]])

    def test_an_id_a_chosen_store_refuses_is_refused_with_the_reason_and_a_fix(self):
        self.start({"platforms": "ios,android", "app_source": "new", "name": "Simple Timer"})
        with self.assertRaises(ValueError) as caught:
            self.start({"bundle": "dev.storegatetest.simple_timer"})
        self.assertIn("Apple", str(caught.exception))
        self.assertIn("dev.storegatetest.simpletimer", str(caught.exception))
        self.assertNotIn("bundle", self.start()["answers"])
        self.start({"bundle": "dev.storegatetest.simpletimer"})

    def test_the_same_id_is_judged_per_chosen_store(self):
        for platforms, bundle, ok in (("android", "dev.store_gate.app", True), ("ios", "dev.store_gate.app", False),
                                      ("ios", "dev.store-gate.app", True), ("android", "dev.store-gate.app", False),
                                      ("android", "dev.1store.app", False), ("ios", "dev.1store.app", True)):
            with self.subTest(platforms=platforms, bundle=bundle):
                self.folder_reset()
                self.start({"platforms": platforms, "app_source": "new", "name": "Simple Timer"})
                if ok:
                    self.assertEqual(bundle, self.start({"bundle": bundle})["answers"]["bundle"])
                else:
                    with self.assertRaises(ValueError):
                        self.start({"bundle": bundle})

    def test_an_id_saved_before_the_rules_existed_blocks_registration_files(self):
        self.answer_all()
        with database(self.folder) as db:
            row = db.execute("SELECT data FROM settings WHERE id = ?", (guide.DRAFT_ID,)).fetchone()
            draft = json.loads(row["data"])
            draft["answers"]["bundle"] = "dev.storegatetest.simple_timer"
            save_config(db, "settings", draft)
        report = self.start()
        self.assertEqual("incomplete", report["state"])
        self.assertTrue(any("IDルール" in item for item in report["blockers"]))
        with self.assertRaises(ValueError):
            self.start(finish=True)

    def test_every_console_step_names_who_does_it_and_the_agent_uses_the_browser(self):
        report = self.answer_all(public_ready="no")
        who = {step["who"] for step in report["procedures"]}
        self.assertEqual({"browser", "person"}, who)
        browser = [step for step in report["procedures"] if step["who"] == "browser"]
        self.assertTrue(any("New App" in step["text"] for step in browser))
        self.assertTrue(any("Create app" in step["text"] for step in browser))
        for step in report["procedures"]:
            if any(word in step["text"] for word in ("契約", "規約", "発行", "承認", "加入")):
                self.assertEqual("person", step["who"], step["text"])
        self.assertEqual(len(report["procedures"]), len(report["your_tasks"]))
        self.assertTrue(all(task.startswith(("ブラウザ操作で進める：", "本人：")) for task in report["your_tasks"]))

    def test_bundle_must_be_confirmed_before_files_are_made(self):
        self.answer_all(bundle_confirm="no")
        self.assertEqual("incomplete", self.start()["state"])
        self.assertIn("変更できない前提", " ".join(self.start()["notes"]))

    def test_android_personal_account_shows_the_verified_wait_and_a_task(self):
        report = self.answer_all()
        ids = {item["id"]: item for item in report["waits"]}
        self.assertEqual("verified", ids["GOOGLE-PLAY-PERSONAL-CLOSED-TEST"]["state"])
        self.assertNotIn("GOOGLE-PLAY-ORGANIZATION-ACCOUNT", ids)
        self.assertTrue(any("12人" in task for task in report["your_tasks"]))
        self.assertTrue(any("Mac" in note for note in report["notes"]))
        self.assertTrue(any("公開リポジトリ" in note for note in report["notes"]))

    def test_finish_writes_files_without_registering_and_register_needs_finish_first(self):
        self.answer_all()
        with self.assertRaises(ValueError):
            self.start(register=True)
        result = self.start(finish=True)
        self.assertEqual("files_ready", result["state"])
        folder = Path(result["folder"])
        profile = json.loads((folder / "profile.json").read_text())
        self.assertEqual("simple-timer", profile["id"])
        self.assertEqual("appbundle", profile["targets"]["android"]["build_command"][2])
        self.assertEqual({"profile.json", "release-android-production.json", "release-android-closed.json",
                          "release-ios-production.json"}, {path.name for path in folder.iterdir()})
        with database(self.folder) as db:
            self.assertEqual([], db.execute("SELECT id FROM profiles").fetchall())

    def test_changing_an_answer_after_finish_requires_finishing_again(self):
        self.answer_all()
        self.start(finish=True)
        self.start({"version": "1.0.1"})
        with self.assertRaises(ValueError):
            self.start(register=True)

    def test_register_creates_local_records_and_resume_stops_pointing_at_the_guide(self):
        self.answer_all()
        self.start(finish=True)
        result = self.start(register=True)
        self.assertEqual("registered", result["state"])
        self.assertIn("simple-timer/android/1.0.0/1/closed", result["releases"])
        with database(self.folder) as db:
            profile = fetch(db, "profiles", "simple-timer")
            self.assertEqual("dev.storegatetest.simpletimer", profile["targets"]["ios"]["bundle"])
            release = fetch(db, "releases", "simple-timer/ios/1.0.0/1/production")
            self.assertEqual("production", release["track"])

    def test_resume_without_an_id_mentions_an_unfinished_guide(self):
        self.start({"platforms": "ios"})
        with database(self.folder) as db:
            result = execute(self.folder, db, argparse.Namespace(command="resume", id=None, phase=None, prepare=False,
                                                               run=False, apply_drafts=False, build_missing=False,
                                                               upload_build=False, submit=False, store=False,
                                                               device=None, device_id=None))
        self.assertIn("初回ガイド", result["start"])

    def test_every_state_keeps_the_keys_the_mac_app_decodes(self):
        top = {"state": str, "notes": list, "waits": list, "your_tasks": list, "blockers": list, "undecided": list, "next": str}

        def check(report):
            for key, kind in top.items():
                self.assertIsInstance(report[key], kind, key)
            for item in report["waits"]:
                for key in ("id", "title", "state", "message", "source_url"):
                    self.assertIsInstance(item[key], str, key)
            if report["round"]:
                for key in ("number", "of"):
                    self.assertIsInstance(report["round"][key], int)
                self.assertIsInstance(report["round"]["title"], str)
                for question in report["round"]["questions"]:
                    for key in ("key", "title", "hint"):
                        self.assertIsInstance(question[key], str, key)
                    for option in question["options"]:
                        self.assertIsInstance(option["value"], str)
                        self.assertIsInstance(option["label"], str)

        check(self.start())
        check(self.answer_all(version="pending"))
        self.answer_all()
        check(self.start())
        check(self.start(finish=True))
        check(self.start(register=True))


class SourceStateTests(unittest.TestCase):
    def git(self, *argv, cwd=None):
        subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *argv],
                       cwd=cwd or self.repo, check=True, capture_output=True)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "app"
        self.repo.mkdir()
        (self.repo / "a.txt").write_text("one")

    def committed(self):
        self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("commit", "-qm", "first")

    def with_remote(self, url=None):
        bare = self.root / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        self.git("remote", "add", "origin", url or str(bare))
        return bare

    def state(self):
        return guide.source_state(self.repo)

    def test_each_stage_of_backup_is_told_apart(self):
        self.assertEqual("no_git", self.state()["state"])
        self.committed()
        self.assertEqual("no_remote", self.state()["state"])
        self.with_remote()
        (self.repo / "b.txt").write_text("two")
        self.assertEqual(("uncommitted", 1), (self.state()["state"], self.state()["count"]))
        self.git("add", "-A")
        self.git("commit", "-qm", "second")
        self.assertEqual("no_upstream", self.state()["state"])
        self.git("push", "-q", "-u", "origin", "main")
        self.assertEqual("ok", self.state()["state"])
        (self.repo / "c.txt").write_text("three")
        self.git("add", "-A")
        self.git("commit", "-qm", "third")
        self.assertEqual(("unpushed", 1), (self.state()["state"], self.state()["count"]))

    def test_a_remote_address_is_never_kept_or_shown(self):
        self.committed()
        self.with_remote("https://user:SECRETTOKEN@example.invalid/x.git")
        shown = repr([guide.source_state(self.repo), guide.SOURCE_MESSAGES])
        self.assertNotIn("SECRETTOKEN", shown)
        self.assertNotIn("example.invalid", shown)

    def test_a_missing_folder_or_git_error_never_raises(self):
        self.assertIn(guide.source_state(self.root / "none")["state"], ("no_git", "unknown"))

    def test_the_guide_warns_in_its_notes_until_the_source_is_pushed(self):
        values = {"repo": str(self.repo)}
        self.assertTrue(any("Git管理されていません" in note for note in guide.notes(values, 1)))
        self.committed()
        self.assertTrue(any("リモートが設定されていません" in note for note in guide.notes(values, 1)))
        self.with_remote()
        self.git("push", "-q", "-u", "origin", "main")
        self.assertFalse(set(guide.SOURCE_MESSAGES.values()) & set(guide.notes(values, 1)))
        self.assertEqual([], [note for note in guide.notes(values, 1) if "リモート" in note or "Git管理" in note])
        report = guide.report({"answers": {**values}})
        self.assertEqual("ok", report["source"]["state"])
        self.assertIsNone(guide.report({"answers": {}})["source"])


class StoreIdTests(unittest.TestCase):
    setUp = StartTests.setUp
    start = StartTests.start
    answer_all = StartTests.answer_all

    def registered(self):
        self.answer_all()
        self.start(finish=True)
        self.start(register=True)
        self.jar = Path(self.folder).parent / "bundletool.jar"
        self.jar.write_bytes(b"not a real jar")

    def ids(self, values=None):
        args = argparse.Namespace(command="store-ids", app="simple-timer",
                                  values_json=None if values is None else json.dumps(values))
        with database(self.folder) as db:
            return execute(self.folder, db, args)["store_ids"]

    def missing(self, platform):
        return {item["key"] for item in self.ids()["platforms"][platform]["missing"]}

    def test_guide_lists_missing_ids_with_where_to_find_them_and_no_values(self):
        self.registered()
        report = self.ids()
        self.assertIn("store_id", self.missing("ios"))
        self.assertIn("signer_sha256", self.missing("android"))
        self.assertNotIn("store_id", self.missing("android"))
        self.assertTrue(all(item["where"] for item in report["platforms"]["ios"]["missing"]))

    def test_filling_ids_updates_the_profile_and_keeps_saved_answers(self):
        self.registered()
        release = "simple-timer/ios/1.0.0/1/production"
        with database(self.folder) as db:
            execute(self.folder, db, argparse.Namespace(command="intake", id=release, revision=None,
                                                        answers_json=json.dumps({"first": "yes"})))
        result = self.ids({"ios": {"store_id": "1234567890", "team_id": "ABCDE12345"},
                           "android": {"play_console_developer_id": "111", "play_console_app_id": "222",
                                       "signer_sha256": ":".join(["AB"] * 32), "bundletool": str(self.jar),
                                       "provider": "my-play"}})
        self.assertIn(release, result["releases_updated"])
        self.assertNotIn("store_id", self.missing("ios"))
        with database(self.folder) as db:
            intake = execute(self.folder, db, argparse.Namespace(command="intake", id=release, revision=None,
                                                                 answers_json=None))["intake"]
            profile = fetch(db, "profiles", "simple-timer")
        first = next(item for item in intake["fields"] if item["key"] == "first")
        self.assertEqual(("yes", "saved"), (first["value"], first["state"]))
        self.assertEqual("1234567890", profile["targets"]["ios"]["store_id"])
        self.assertEqual("ABCDE12345", profile["targets"]["ios"]["team_id"])
        self.assertEqual("111", profile["targets"]["android"]["play_console_developer_id"])

    def test_values_that_look_like_secrets_urls_or_contacts_are_refused(self):
        self.registered()
        for values in ({"ios": {"store_id": "me@example.org"}}, {"ios": {"team_id": "https://example.org"}},
                       {"ios": {"issuer_id": "-----BEGIN PRIVATE KEY-----"}}, {"ios": {"p8": "x"}},
                       {"android": {"signer_sha256": "abc"}}, {"android": {"bundletool": "relative.jar"}},
                       {"android": {"bundletool": "/no/such/file.jar"}}, {"android": {"auth_env": "lower case"}},
                       {"windows": {"store_id": "1"}}, {}):
            with self.assertRaises(ValueError, msg=str(values)):
                self.ids(values)
        self.assertIn("store_id", self.missing("ios"))

    def test_an_id_that_is_already_set_is_never_changed_here(self):
        self.registered()
        self.ids({"ios": {"store_id": "1234567890"}})
        self.ids({"ios": {"store_id": "1234567890"}})
        with self.assertRaises(ValueError):
            self.ids({"ios": {"store_id": "9999999999"}})

    def test_output_keeps_the_keys_the_mac_app_decodes(self):
        self.registered()
        for report in (self.ids(), self.ids({"ios": {"store_id": "1234567890"}})):
            self.assertIsInstance(report["app"], str)
            for platform in report["platforms"].values():
                self.assertIsInstance(platform["set"], list)
                for item in platform["missing"]:
                    for key in ("key", "title", "where"):
                        self.assertIsInstance(item[key], str, key)
        updated = self.ids({"ios": {"team_id": "ABCDE12345"}})
        self.assertIsInstance(updated["releases_updated"], list)
        self.assertIsInstance(updated["next"], str)

    def test_preflight_stops_asking_for_the_filled_ids(self):
        self.registered()
        self.ids({"ios": {"store_id": "1234567890", "team_id": "ABCDE12345"}})
        with database(self.folder) as db:
            checks = execute(self.folder, db, argparse.Namespace(
                command="preflight", id="simple-timer/ios/1.0.0/1/production", store=False))["preflight"]["checks"]
        names = {item["name"]: item["state"] for item in checks}
        self.assertNotEqual("blocked", names["signing_inputs"])
        self.assertNotEqual("blocked", names["registration"])


if __name__ == "__main__":
    unittest.main()
