"""`go`: one sheet of answers, then the local work, then what is left for each side."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import autopilot
import launchtower
import start as guide

ANSWERS = {"default_language": "ja", "price_type": "free", "features": "none", "contact_public": "app", "tester_plan": "self",
           "play_account": "personal", "data": "local", "age": "general", "regulated": "none", "rights": "owned",
           "android_devices": "phone", "support": "reply"}


class GoTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()
        self.repo = self.app("timer", "com.example.timer", "Simple Timer")

    def app(self, folder, bundle, name, dependency=""):
        repo = self.base / folder
        manifest = repo / "app/src/main/AndroidManifest.xml"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(f'<manifest><application android:label="{name}"/></manifest>')
        (repo / "app/build.gradle").write_text(
            f'android {{ defaultConfig {{\napplicationId "{bundle}"\nversionCode 3\nversionName "1.2.0"\n}} }}\n'
            f'dependencies {{ {dependency} }}\n')
        for argv in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x"]):
            subprocess.run(["git", "-C", str(repo), *argv], check=True)
        return repo

    def go(self, *argv):
        code, result = launchtower.run_parsed(launchtower.parse(
            ["--workspace", str(self.workspace), "go", *map(str, argv)]))
        return result["go"] if code == 0 else result

    def keys(self, page, part="questions"):
        return [item["key"] for item in page[part]]

    def register(self, repo=None, **changes):
        repo = repo or self.repo
        page = self.go(repo)
        answers = {key: value for key, value in {**ANSWERS, **changes}.items()
                   if key in self.keys(page) or key in changes}
        return self.go(repo, "--no-build", "--accept", page["confirmation"], "--answers-json", json.dumps(answers))

    def rows(self, table):
        with launchtower.database(self.workspace) as db:
            return [json.loads(row["data"]) for row in db.execute(f"SELECT data FROM {table} ORDER BY id")]

    def test_one_reply_registers_the_app_and_divides_what_is_left(self):
        page = self.go(self.repo)
        self.assertEqual("answers_needed", page["state"])
        self.assertEqual([], self.rows("profiles"))
        shown = {row["key"]: row["value"] for row in page["recommended"]}
        self.assertEqual(("com.example.timer", "1.2.0", "3"), (shown["bundle"], shown["version"], shown["build"]))
        self.assertTrue(all(row["evidence"] for row in page["recommended"]))
        self.assertIn("com.example.timer", [row["value"] for row in page["fixed_after_creation"]])
        result = self.register()
        self.assertEqual("in_progress", result["state"])
        profile = self.rows("profiles")[0]
        self.assertEqual({"ads": "no", "ugc": "no", "ai": "no", "account_creation": "no", "app_access": "na",
                          "sensitive_content": "none"},
                         {key: profile["targets"]["android"]["declarations"][key] for key, _, _ in autopilot.FEATURES
                          if key != "purchases"})
        production = next(row for row in self.rows("releases") if row["track"] == "production")
        self.assertEqual(("reply", "phone"), tuple(production["intake"]["answers"][key] for key in ("support", "supported_devices")))
        self.assertIs(False, production["purchases"])
        agent = [item["code"] for item in result["left"]["agent"]]
        self.assertLess(agent.index("metadata"), agent.index("artifact"))
        self.assertIn("public_pages", agent)
        self.assertNotIn("listing_copy", agent)
        self.assertIn("contacts", [item["code"] for item in result["left"]["person"]])
        # Running it again asks nothing and changes no answer.
        self.assertEqual("in_progress", self.go("simple-timer", "--no-build")["state"])
        self.assertEqual(profile, self.rows("profiles")[0])

    def test_nothing_is_saved_without_the_value_of_the_sheet_the_person_saw(self):
        answers = json.dumps(ANSWERS)
        for argv in (("--answers-json", answers), ("--accept", "0" * 12, "--answers-json", answers)):
            self.assertIn("--accept", self.go(self.repo, *argv)["error"])
        page = self.go(self.repo)
        (self.repo / "app/build.gradle").write_text('applicationId "com.example.other"\nversionCode 3\nversionName "1.2.0"\n')
        self.assertIn("確認値", self.go(self.repo, "--accept", page["confirmation"], "--answers-json", answers)["error"])
        self.assertEqual([], self.rows("profiles"))

    def test_a_partial_reply_asks_only_the_rest(self):
        page = self.go(self.repo)
        page = self.go(self.repo, "--accept", page["confirmation"], "--answers-json", json.dumps({"price_type": "paid", "features": "none"}))
        self.assertEqual("answers_needed", page["state"])
        self.assertIn("base_price", self.keys(page))
        self.assertFalse({"price_type", "features", "ads"} & set(self.keys(page)))
        self.assertEqual([], self.rows("profiles"))

    def test_undecided_addresses_and_unknown_features_are_refused(self):
        page = self.go(self.repo)
        for answers in ({"data": "pending"}, {"features": "none,ads"}, {"features": ""}, {"features": "location"},
                        {"support": "pending"}, {"bundle_confirm": "yes"}, {"contact_public": "person@example.com"}):
            result = self.go(self.repo, "--accept", page["confirmation"], "--answers-json", json.dumps(answers))
            self.assertIn("error", result, answers)
            self.assertNotIn("person@example.com", json.dumps(result))
        self.assertEqual(page["confirmation"], self.go(self.repo)["confirmation"])

    def test_a_feature_seen_in_the_source_is_not_hidden_in_the_group(self):
        repo = self.app("ads", "com.example.ads", "Ads", 'implementation "com.google.android.gms:play-services-ads:24.0.0"')
        page = self.go(repo)
        group = next(item for item in page["questions"] if item["key"] == "features")
        self.assertNotIn("ads", [option["value"] for option in group["options"]])
        self.assertIn("yes", [row["value"] for row in page["recommended"] if row["key"] == "ads"])

    def test_a_changed_id_is_shown_again_before_registering(self):
        page = self.go(self.repo)
        again = self.go(self.repo, "--accept", page["confirmation"], "--answers-json",
                        json.dumps({**{k: v for k, v in ANSWERS.items() if k in self.keys(page)}, "platforms": "ios", "bundle": "com.example.ios"}))
        self.assertEqual("answers_needed", again["state"])
        self.assertIn("sku", self.keys(again, "recommended"))
        self.assertEqual([], self.rows("profiles"))

    def test_the_next_app_is_not_asked_about_the_person_again(self):
        first = self.go(self.repo)
        self.register()
        other = self.app("notes", "com.example.notes", "Simple Notes")
        page = self.go(other)
        about_the_person = {"default_language", "play_account", "contact_public", "support"}
        self.assertLessEqual(about_the_person, set(self.keys(first)))
        self.assertFalse(about_the_person & set(self.keys(page)))
        shown = {row["key"]: row for row in page["recommended"]}
        self.assertEqual(["登録済みの「Simple Timer」と同じ"], shown["play_account"]["evidence"])
        # What the app does is never carried over.
        self.assertLessEqual({"data", "age", "features", "regulated", "rights"}, set(self.keys(page)))

    def test_accounts_that_differ_are_asked(self):
        def saved(name, kind):
            return {"id": name, "name": name, "repo": "/x", "targets": {"android": {"play_account": kind, "contact_public": "shared", "contact_ready": "ready"}}}
        known = autopilot.account_answers([saved("a", "personal"), saved("b", "organization")], [])
        self.assertNotIn("play_account", known)
        self.assertEqual("ready", known["contact_ready"][0])

    def run_with(self, checks, *argv):
        """Run `go` on a registered app with the engine's resume replaced: returns its result and the calls made."""
        if not self.rows("profiles"):
            self.register()
        calls, real = [], launchtower.execute

        def fake(folder, db, args, **rest):
            if args.command != "resume":
                return real(folder, db, args, **rest)
            calls.append(args)
            return {"resume": {"id": args.id, "state": "waiting", "steps": [], "progress": [],
                               "checks": [{"name": name, "state": state} for name, state in checks.items()]}}
        with patch.object(launchtower, "execute", fake), patch.object(launchtower, "wait_for_host"):
            return self.go(self.repo, *argv), calls

    def test_the_build_waits_for_the_source_and_the_store_needs_its_own_flag(self):
        result, calls = self.run_with({"source": "blocked", "artifact": "pending"})
        self.assertIn("build_held", result)
        self.assertFalse([call for call in calls if call.build_missing or call.store or call.submit or call.apply_drafts])

    def test_a_clean_source_is_built_without_touching_the_store(self):
        _, calls = self.run_with({"source": "pass", "artifact": "pending"})
        self.assertTrue([call for call in calls if call.build_missing])
        self.assertFalse([call for call in calls if call.store or call.submit or call.apply_drafts or call.upload_build])

    def test_to_store_passes_every_step_of_the_existing_run(self):
        _, calls = self.run_with({"source": "pass", "artifact": "pass"}, "--no-build", "--to-store")
        sent = [call for call in calls if call.store]
        self.assertEqual(2, len(sent))
        self.assertTrue(all(call.submit and call.apply_drafts and call.upload_build and not call.build_missing for call in sent))

    def test_the_same_version_on_another_track_uses_the_file_already_built(self):
        self.register()
        with launchtower.database(self.workspace) as db:
            closed = next(json.loads(row["data"]) for row in db.execute("SELECT data FROM releases ORDER BY id"))
            self.assertEqual("closed", closed["track"])
            launchtower.save_config(db, "releases", {**closed, "artifact": "/built/app.aab"})
        self.run_with({"source": "pass", "artifact": "pass"}, "--no-build")
        self.assertEqual(["/built/app.aab"] * 2, [row["artifact"] for row in self.rows("releases")])

    def test_one_version_that_fails_does_not_stop_the_other(self):
        self.register()
        real = launchtower.resume_release

        def failing(db, profile, release, *rest, **more):
            if release["track"] == "closed":
                raise ValueError("照合できません。")
            return real(db, profile, release, *rest, **more)
        with patch.object(launchtower, "resume_release", failing):
            result = self.go(self.repo, "--no-build")
        self.assertIn("照合できない版があります", result["next"])
        self.assertTrue(result["left"]["agent"])


class HandoffTests(unittest.TestCase):
    def step(self, code, owner, **more):
        return {"code": code, "title": code, "owner": owner, "state": "waiting", "reason": "理由", "resume_when": "確認する", **more}

    def test_each_side_gets_its_own_work_and_the_same_work_is_listed_once(self):
        steps = [self.step("checklist", "operator"), self.step("authentication", "operator"), self.step("review", "store"),
                 self.step("qa", "ai", command=["qa", "x"]), self.step("approval", "owner"), self.step("old", "ai", state="complete")]
        rows = [({"id": name, "app": "a"}, {}, steps) for name in ("a/1", "a/2")]
        left = autopilot.handoff(rows)
        self.assertEqual({"agent": ["qa", "checklist"], "person": ["authentication", "approval"], "store": ["review"]},
                         {side: [item["code"] for item in items] for side, items in left.items()})
        self.assertEqual(["a/1", "a/2"], left["store"][0]["releases"])
        self.assertIn("エージェントの作業が2件", autopilot.outcome(left))

    def test_undecided_listing_and_pages_stay_with_the_person(self):
        steps = [self.step("listing_copy", "owner"), self.step("public_pages", "owner")]
        undecided = autopilot.handoff([({"id": "a", "app": "a"}, {"public_pages": "undecided"}, steps)])
        self.assertEqual(2, len(undecided["person"]))
        decided = autopilot.handoff([({"id": "a", "app": "a"}, {"public_pages": "github_pages", "listing_copy": "draft"}, steps)])
        self.assertEqual(2, len(decided["agent"]))

    def test_an_audit_is_cut_down_to_the_findings(self):
        text = ("== Guard ==\n  [HIGH]     APPLE-EXPORT-COMPLIANCE-MISSING  not set\n      fix. x\n"
                "[HIGH] in 15 days. Indonesia. Regulation (mandatory 2026-12-31)\n")
        self.assertEqual("APPLE-EXPORT-COMPLIANCE-MISSING not set", autopilot.short("source", text))


if __name__ == "__main__":
    unittest.main()
