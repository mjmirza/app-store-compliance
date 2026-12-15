import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import pages
import start as guide
from launchtower import ROOT, database, execute, save_config


def git(folder, *argv):
    subprocess.run(["git", "-C", str(folder), *argv], check=True, capture_output=True)


class PagesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "app"
        self.repo.mkdir()
        self.folder = self.root / "workspace"

    def start(self, answers=None, **flags):
        args = argparse.Namespace(command="start", answers_json=None if answers is None else json.dumps(answers),
                                  **{"finish": False, "register": False, **flags})
        with database(self.folder) as db:
            return execute(self.folder, db, args)["start"]

    def early(self, **extra):
        self.start({"platforms": "android", "app_source": "new", "name": "Simple Timer"})
        self.start({"bundle": "dev.storegatetest.simpletimer"})
        self.start({"default_language": "ja", "locales": "ja", "sku": "simple-timer", "package_name": "same", "app_type": "app", "price_type": "free", "purchases": "no"})
        return self.start({"bundle_confirm": "yes", "framework": "flutter", "repo": str(self.repo), "distribution": "easy", **extra})

    def gh_pages_repo(self, *names):
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@example.com")
        git(self.repo, "config", "user.name", "t")
        (self.repo / "README.md").write_text("app", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "app")
        git(self.repo, "checkout", "-q", "--orphan", "gh-pages")
        git(self.repo, "rm", "-rqf", ".")
        for name in names:
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text("<html></html>", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "pages")
        git(self.repo, "checkout", "-q", "main")

    def test_a_policy_page_on_the_gh_pages_branch_is_noticed_without_the_network(self):
        self.gh_pages_repo("privacy.html", "support.html")
        found = pages.published_pages(self.repo)
        self.assertEqual("gh-pages", found["ref"])
        self.assertEqual(["privacy.html"], found["policy"])
        self.assertEqual(["support.html"], found["support"])
        recommended = pages.recommend(self.repo)
        self.assertEqual("existing", recommended["place"])
        self.assertTrue(any("privacy.html" in reason for reason in recommended["reasons"]))
        self.assertIn("local_published_pages", pages.check(self.repo, [], fetch=lambda url: 200))

    def test_a_gh_pages_branch_without_policy_pages_is_not_called_published(self):
        self.gh_pages_repo("index.html")
        self.assertIsNone(pages.published_pages(self.repo))
        self.assertIsNone(pages.published_pages(self.root / "missing"))

    def test_the_place_is_asked_right_after_the_app_folder_and_before_the_version(self):
        report = self.early()
        self.assertEqual("pages", report["round"]["key"])
        keys = [q["key"] for q in report["round"]["questions"]]
        self.assertEqual(["pages_place"], keys)
        place = report["round"]["questions"][0]
        self.assertEqual(["existing", "github_pages", "own_site", "later", "pending"], [o["value"] for o in place["options"]])
        for word in ("URL", "メール"):
            self.assertIn(word, place["hint"])
        self.assertIn("リリースビルドを作る前", place["hint"])

    def test_the_recommendation_follows_the_folder_without_the_network(self):
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.assertEqual("github_pages", pages.recommend(self.repo)["place"])
        git(self.repo, "remote", "add", "origin", "https://github.com/example/app.git")
        self.assertTrue(pages.inspect(self.repo)["github_remote"])
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "privacy-policy.md").write_text("x")
        # A draft of the policy is not a published site: GitHub Pages stays the recommendation.
        self.assertEqual("github_pages", pages.recommend(self.repo)["place"])
        (self.repo / "CNAME").write_text("pages.example.com\n")
        self.assertEqual("existing", pages.recommend(self.repo)["place"])
        self.assertEqual("github_pages", pages.recommend(self.repo)["default"])
        report = self.early()
        question = report["round"]["questions"][0]
        labels = {o["value"]: o["label"] for o in question["options"]}
        self.assertTrue(labels["existing"].endswith("（おすすめ）"))
        self.assertTrue(labels["github_pages"].endswith("（既定）"))
        self.assertEqual("github_pages", question["default"])
        self.assertEqual("existing", report["pages"]["recommended"]["place"])
        self.assertNotIn("example/app", json.dumps(report, ensure_ascii=False))

    def test_a_decided_place_asks_whether_it_is_live_and_later_does_not(self):
        self.early()
        report = self.start({"pages_place": "github_pages"})
        self.assertEqual(["pages_connect", "pages_status"], [q["key"] for q in report["round"]["questions"]])
        self.assertEqual(["gh_login", "browser", "existing_auth", "later", "pending"],
                         [o["value"] for o in report["round"]["questions"][0]["options"]])
        report = self.start({"pages_connect": "later"})
        self.assertEqual(["pages_status"], [q["key"] for q in report["round"]["questions"]])
        self.assertEqual("contacts", self.start({"pages_status": "planned"})["round"]["key"])

    def test_the_connection_question_is_not_asked_for_other_places(self):
        self.early()
        report = self.start({"pages_place": "own_site"})
        self.assertEqual(["pages_status"], [q["key"] for q in report["round"]["questions"]])

    def test_accepting_the_defaults_takes_github_pages_and_keeps_the_choice_open(self):
        report = self.early()
        self.assertEqual("pages", report["round"]["key"])
        report = self.start(accept_defaults=True)
        self.assertEqual("github_pages", report["answers"]["pages_place"])
        self.assertEqual(["pages_connect", "pages_status"], [q["key"] for q in report["round"]["questions"]])
        # The connection is never defaulted: the person chooses how to connect.
        again = self.start(accept_defaults=True)
        self.assertNotIn("pages_connect", again["answers"])
        self.assertEqual(["pages_connect", "pages_status"], [q["key"] for q in again["round"]["questions"]])
        self.assertEqual("browser", self.start({"pages_connect": "browser"}, accept_defaults=True)["answers"]["pages_connect"])

    def test_an_explicit_answer_beats_the_default(self):
        self.early()
        report = self.start({"pages_place": "own_site"}, accept_defaults=True)
        self.assertEqual("own_site", report["answers"]["pages_place"])

    def test_the_plan_fact_comes_from_the_dated_data_file_and_unread_facts_stay_unverified(self):
        fact = pages.plan_fact()
        self.assertEqual("verified", fact["state"])
        self.assertTrue(fact["source_url"].startswith("https://docs.github.com/"))
        self.assertIn("公開リポジトリ", fact["message"])
        gone = pages.plan_fact({})
        self.assertEqual("unverified", gone["state"])
        self.assertNotIn("Pro", gone["message"])
        entries = pages.hosting_facts()
        self.assertEqual("unverified", entries["GITHUB-CLI-AUTH-LOGIN"]["status"])
        self.assertNotIn("verified_on", entries["GITHUB-CLI-AUTH-LOGIN"])

    def test_the_connection_is_explained_per_choice_and_asks_for_no_secret(self):
        for method in ("gh_login", "browser", "existing_auth", "later"):
            report = self.early(pages_place="github_pages", pages_connect=method)
            connection = report["pages"]["connection"]
            self.assertEqual(method, connection["method"])
            self.assertTrue(connection["steps"])
            text = json.dumps(connection, ensure_ascii=False)
            self.assertIn("あなた", text)
            for secret in ("ghp_", "password=", "token="):
                self.assertNotIn(secret, text)
            self.assertTrue(any(step["approval"] for step in connection["publish_steps"]))
            self.start(pages_connect=method)
            self.folder = self.root / "workspace"
            with database(self.folder) as db:
                db.execute("DELETE FROM settings WHERE id = ?", (guide.DRAFT_ID,))
                db.commit()

    def test_a_missing_remote_gh_and_sign_in_are_noticed_without_the_network(self):
        called = []
        original = pages.probe
        pages.probe = lambda *a, **k: called.append(a)
        self.addCleanup(setattr, pages, "probe", original)
        empty = self.root / "emptyhome"
        empty.mkdir()
        old = {k: pages.os.environ.get(k) for k in ("GH_CONFIG_DIR", "GH_TOKEN", "GITHUB_TOKEN")}
        pages.os.environ["GH_CONFIG_DIR"] = str(empty)
        pages.os.environ.pop("GH_TOKEN", None)
        pages.os.environ.pop("GITHUB_TOKEN", None)
        self.addCleanup(lambda: [pages.os.environ.__setitem__(k, v) if v else pages.os.environ.pop(k, None) for k, v in old.items()])
        signals = pages.connection_signals(self.repo)
        self.assertFalse(signals["github_remote"])
        self.assertFalse(signals["gh_sign_in_hint"])
        codes = [item["code"] for item in pages.connection_problems("gh_login", {**signals, "gh_installed": False})]
        self.assertEqual(["no_remote", "gh_missing", "push_and_pages_unverified"], codes)
        codes = [item["code"] for item in pages.connection_problems("gh_login", {**signals, "gh_installed": True})]
        self.assertIn("gh_not_signed_in", codes)
        (empty / "hosts.yml").write_text("github.com:\n    user: example\n")
        self.assertTrue(pages.connection_signals(self.repo)["gh_sign_in_hint"])
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        git(self.repo, "remote", "add", "origin", "https://github.com/example/app.git")
        https = pages.connection_signals(self.repo)
        self.assertEqual("https", https["remote_protocol"])
        self.assertIn("https_remote", [item["code"] for item in pages.connection_problems("existing_auth", https)])
        self.assertEqual([], called)

    def test_the_connection_check_reads_only_and_reports_states_not_values(self):
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        git(self.repo, "remote", "add", "origin", "git@github.com:example/app.git")
        seen = []

        def runner(argv):
            seen.append(argv)
            if argv[:3] == ["gh", "auth", "status"]:
                return 0, "Logged in as someone-secret token ghp_FAKE", ""
            if argv[:3] == ["gh", "repo", "view"]:
                return 0, json.dumps({"visibility": "PRIVATE", "viewerPermission": "READ"}), ""
            if argv[:2] == ["gh", "api"]:
                return 1, "", "gh: Not Found (HTTP 404)"
            return 0, "abc refs/heads/main", ""
        original = pages.shutil.which
        pages.shutil.which = lambda name: "/usr/bin/gh"
        self.addCleanup(setattr, pages.shutil, "which", original)
        result = pages.connection_check(self.repo, runner)
        self.assertEqual(("signed_in", "denied", "not_enabled", "reachable"),
                         (result["gh"], result["push"], result["pages"], result["remote"]))
        self.assertEqual("private", result["repository"]["visibility"])
        shown = json.dumps(result, ensure_ascii=False)
        for leaked in ("someone-secret", "ghp_FAKE", "example/app", "refs/heads"):
            self.assertNotIn(leaked, shown)
        for argv in seen:
            self.assertTrue(argv[0] in ("gh", "git"))
            self.assertFalse({"push", "create", "edit", "login", "--method", "POST", "PUT", "PATCH", "DELETE"} & set(argv), argv)
        self.assertTrue(any("push" in step or "権限" in step for step in result["next"]))

    def test_the_connection_check_without_gh_or_remote_says_what_to_do(self):
        original = pages.shutil.which
        pages.shutil.which = lambda name: None
        self.addCleanup(setattr, pages.shutil, "which", original)
        result = pages.connection_check(self.repo, lambda argv: (None, "", ""))
        self.assertEqual(("gh_missing", "no_remote", "unknown"), (result["gh"], result["remote"], result["pages"]))
        self.assertTrue(any("リモート" in step for step in result["next"]))

    def test_the_pages_connect_command_needs_a_folder_for_the_check_and_prints_choices_without_a_method(self):
        with database(self.folder) as db:
            shown = execute(self.folder, db, argparse.Namespace(command="pages-connect", repo=None, method=None, check=False))["pages_connect"]
            self.assertEqual(4, len(shown["choices"]))
            with self.assertRaises(ValueError):
                execute(self.folder, db, argparse.Namespace(command="pages-connect", repo=None, method="gh_login", check=True))

    def test_publishing_steps_are_in_the_procedures_and_marked_for_approval(self):
        self.early(pages_place="github_pages", pages_connect="gh_login", pages_status="planned")
        tasks = "\n".join(self.start()["your_tasks"])
        self.assertIn("gh auth login", tasks)
        self.assertIn("承認", tasks)
        self.assertIn("Settings > Pages", tasks)
        self.assertIn("pages-check", tasks)

    def test_later_skips_the_status_and_is_called_out_with_its_deadline(self):
        self.early()
        report = self.start({"pages_place": "later"})
        self.assertEqual("contacts", report["round"]["key"])
        self.assertTrue(report["pages"]["undecided"])
        self.assertTrue(any("置き場所が未定" in note and "リリースビルドを作る前" in note for note in report["notes"]))
        self.assertTrue(any("置き場所を決める" in task for task in report["your_tasks"]))

    def test_no_url_or_address_can_be_saved_in_the_draft(self):
        self.early()
        for bad in ("https://example.com/privacy", "me@example.com"):
            with self.assertRaises(ValueError):
                self.start({"pages_place": bad})

    def test_the_policy_is_written_to_the_profile_and_survives_registration(self):
        self.early(pages_place="github_pages", pages_connect="browser", pages_status="planned")
        self.start({"version": "1.0.0", "build": "1", "play_account": "personal"})
        self.start(finish=True)
        written = json.loads((self.folder / "starts" / "simple-timer" / "profile.json").read_text())
        target = written["targets"]["android"]
        self.assertEqual(("github_pages", "planned", "browser"),
                         (target["public_pages"], target["public_pages_status"], target["public_pages_connect"]))
        self.assertNotIn("http", json.dumps(written))
        self.assertEqual("registered", self.start(register=True)["state"])

    def test_check_uses_the_network_only_through_the_given_fetcher(self):
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        git(self.repo, "remote", "add", "origin", "git@github.com:example/app.git")
        seen = []

        def fetch(url):
            seen.append(url)
            return 404 if url.endswith("example/app") else 200
        result = pages.check(self.repo, ["https://pages.example.com/privacy", "http://insecure.example.com/x"], fetch)
        self.assertEqual("private_or_missing", result["repository"]["state"])
        self.assertEqual(["open", "rejected"], [row["state"] for row in result["urls"]])
        self.assertNotIn("/privacy", json.dumps(result))
        self.assertEqual(2, len(seen))
        self.assertEqual("public", pages.check(self.repo, [], lambda url: 200)["repository"]["state"])

    def test_start_itself_never_calls_the_network(self):
        called = []
        original = pages.probe
        pages.probe = lambda *a, **k: called.append(a)
        self.addCleanup(setattr, pages, "probe", original)
        self.early(pages_place="github_pages", pages_connect="gh_login", pages_status="live")
        self.start()
        self.assertEqual([], called)

    def test_pages_check_command_refuses_without_a_target(self):
        with database(self.folder) as db:
            with self.assertRaises(ValueError):
                execute(self.folder, db, argparse.Namespace(command="pages-check", repo=None, url=[]))
            result = execute(self.folder, db, argparse.Namespace(command="pages-check", repo=None, url=["ftp://x.example.com/a"]))
        self.assertEqual("rejected", result["pages_check"]["urls"][0]["state"])


class ResumeShowsPagesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        context = database(self.folder)
        self.db = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def resume(self, **target):
        profile = {"id": "fixture", "name": "Fixture", "repo": str(ROOT), "targets": {"ios": {
            "platform": "ios", "bundle": "org.example.fixture", "locales": ["ja"], "build_method": "ci", "store_id": "42", **target}}}
        save_config(self.db, "profiles", profile)
        release = {"id": "fixture/ios/1.0.0/1/production", "app": "fixture", "platform": "ios", "version": "1.0.0",
                   "build": "1", "track": "production", "regions": ["JP"]}
        save_config(self.db, "releases", release)
        args = argparse.Namespace(command="resume", id=release["id"], phase="production", prepare=False, store=False,
                                  device=None, device_id=None)
        return execute(self.folder, self.db, args)["resume"]

    def pages_step(self, plan):
        return [item for item in plan["steps"] if item["code"] == "public_pages"]

    def test_an_undecided_place_is_a_blocked_owner_step_with_the_deadline(self):
        found = self.pages_step(self.resume(public_pages="later", public_pages_status="undecided"))
        self.assertEqual(1, len(found))
        self.assertEqual(("owner", "blocked"), (found[0]["owner"], found[0]["state"]))
        self.assertIn("未定", found[0]["reason"])
        self.assertIn("リリースビルドを作る前", found[0]["reason"])

    def test_a_decided_but_unpublished_place_waits_and_a_live_one_does_not_appear(self):
        found = self.pages_step(self.resume(public_pages="github_pages", public_pages_status="planned"))
        self.assertEqual("waiting", found[0]["state"])
        self.assertEqual([], self.pages_step(self.resume(public_pages="own_site", public_pages_status="live")))
        self.assertEqual([], self.pages_step(self.resume()))

    def test_a_value_outside_the_choices_is_refused(self):
        from launchtower import profile_from
        profile = {"id": "fixture", "name": "Fixture", "repo": str(ROOT), "targets": {"android": {
            "bundle": "org.example.fixture", "build_method": "ci", "public_pages": "somewhere"}}}
        path = self.folder / "profile.json"
        path.write_text(json.dumps(profile))
        with self.assertRaises(ValueError):
            profile_from(path)


if __name__ == "__main__":
    unittest.main()
