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


class RequestTests(unittest.TestCase):
    """What the Mac app hands to an AI assistant for the next step: a text to paste and a folder to open."""
    RELEASE = {"id": "timer/ios/1.0/3/production", "app": "timer", "platform": "ios", "version": "1.0", "build": "3"}
    FINDING = "== Guard ==\n  [HIGH]     APPLE-EXPORT-COMPLIANCE-MISSING  not set\n      fix. x\n"

    def step(self, code, state="blocked", owner="operator", reason=None):
        return {"code": code, "title": code, "owner": owner, "state": state, "reason": reason or self.FINDING, "resume_when": "確認する"}

    def test_a_finding_becomes_a_text_with_the_commands_of_this_engine_and_ledger(self):
        with tempfile.TemporaryDirectory() as folder:
            found = autopilot.request(self.step("source"), self.RELEASE, {}, "Simple Timer", folder, Path(folder, "w s"))
        self.assertEqual(folder, found["folder"])
        tool = f"python3 {Path(autopilot.__file__).resolve().with_name('launchtower.py')} --workspace '{folder}/w s' "
        lines = found["text"].splitlines()
        self.assertEqual("Simple Timer の App Store（iOS）向けのソースコードの指摘を、Launch Tower の手順で直してください。", lines[0])
        self.assertIn("バージョン: 1.0（ビルド 3）", lines)
        self.assertIn("止まっている理由: APPLE-EXPORT-COMPLIANCE-MISSING not set", lines)
        self.assertIn("進め方: " + autopilot.HOW["source"][1], lines)
        self.assertIn(tool + "fix-plan timer/ios/1.0/3/production", lines)
        self.assertIn(tool + "go timer --no-build", lines)
        self.assertEqual(["- " + rule for rule in autopilot.REQUEST_RULES], lines[-len(autopilot.REQUEST_RULES):])
        self.assertNotIn("--to-store", found["text"])

    def test_only_work_the_audits_settle_is_handed_over(self):
        self.assertEqual({"source", "build_preflight", "metadata", "screenshots"}, set(autopilot.ASKED))
        self.assertLessEqual(set(autopilot.ASKED), set(autopilot.HOW))
        for code in ("account", "artifact", "public_pages", "review_feedback", "listing_copy", "approval"):
            with self.subTest(code=code):
                self.assertIsNone(autopilot.request(self.step(code), self.RELEASE, {"listing_copy": "draft"}, "T"))

    def test_an_audit_that_has_not_run_or_has_passed_is_not_handed_over(self):
        for state in ("waiting", "ready", "complete"):
            with self.subTest(state=state):
                self.assertIsNone(autopilot.request(self.step("source", state), self.RELEASE, {}, "T"))
        # Pictures that are not there yet are work, not a finding.
        self.assertIn("text", autopilot.request(self.step("screenshots", "waiting", reason="画像がありません"), self.RELEASE, {}, "T"))
        self.assertIsNone(autopilot.request(self.step("screenshots", "complete"), self.RELEASE, {}, "T"))

    def test_the_persons_own_step_is_not_handed_over(self):
        self.assertIsNone(autopilot.request(self.step("source", owner="owner"), self.RELEASE, {}, "T"))
        unsigned = self.step("artifact", reason=autopilot.UNSIGNED + "。")
        self.assertIsNone(autopilot.request(unsigned, self.RELEASE, {}, "T"))

    def test_the_listing_request_names_the_folder_the_languages_and_the_rules(self):
        with tempfile.TemporaryDirectory() as folder:
            listing, pack = Path(folder, "listing"), Path(folder, "pack")
            listing.mkdir()
            release = {**self.RELEASE, "platform": "android", "metadata": str(listing), "pack": str(pack)}
            target = {"locales": ["ja-JP", "en-US"], "listing_copy": "draft", "listing_tone": "polite"}
            found = autopilot.request(self.step("metadata"), release, target, "T", folder)
            lines = found["text"].splitlines()
            self.assertEqual(str(listing), found["folder"])
            self.assertEqual("T の Google Play向けの紹介文を、Launch Tower の手順で用意してください。", lines[0])
            self.assertIn(f"紹介文のフォルダ: {listing}", lines)
            self.assertIn("掲載する言語: ja-JP、en-US", lines)
            self.assertIn("文体: 丁寧", lines)
            for rule in guide.listing_copy.RULES:
                self.assertIn(rule, found["text"])
            # Without a workspace the commands use the default one, and a step with no command names only the check.
            self.assertIn(f"python3 {Path(autopilot.__file__).resolve().with_name('launchtower.py')} go timer --no-build", lines)
            self.assertNotIn("使うコマンド:", lines)
            # A folder that is not there is not offered.
            shots = autopilot.request(self.step("screenshots", "waiting"), release, target, "T", folder)
            self.assertNotIn("folder", shots)
            self.assertIn("device-capture --help", shots["text"])
            # The person who writes the listing gets the folder and no text.
            self.assertEqual({"folder": str(listing)}, autopilot.request(self.step("metadata"), release, {**target, "listing_copy": "self"}, "T"))
            self.assertIsNone(autopilot.request(self.step("metadata"), {**release, "metadata": str(pack)}, {"listing_copy": "self"}, "T"))

    def test_the_first_line_uses_the_words_of_the_mac_app(self):
        # The Mac app shows the first line of the text under its own title for the step, so both name the work alike.
        screen = Path(autopilot.__file__).resolve().parent.parent.joinpath("desktop", "Sources", "SimpleStatus.swift").read_text(encoding="utf-8")
        self.assertEqual(set(autopilot.ASKED), set(autopilot.LEAD))
        for code, (what, verb) in autopilot.LEAD.items():
            with self.subTest(code=code):
                self.assertIn(f'case "{code}": AskWords(title: "{what}を', screen)
                first = autopilot.request(self.step(code), self.RELEASE, {}, "T")["text"].splitlines()[0]
                self.assertEqual(f"T の App Store（iOS）向けの{what}を、Launch Tower の手順で{verb}ください。", first)

    def test_the_view_puts_the_request_on_the_next_step_only(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as folder:
            db = sqlite3.connect(Path(folder, "delivery.sqlite3"))
            self.addCleanup(db.close)
            state = {"app": "Simple Timer", "repo": folder, "workflow": {"journey": {
                "production": {"next": self.step("source")}, "test": {"next": self.step("account")}, "closed": {"next": None}}}}
            launchtower.attach_requests(db, {}, self.RELEASE, state)
            trips = state["workflow"]["journey"]
            # SQLite names the ledger by its real path, which differs from the temporary folder's name behind a link (macOS).
            self.assertIn(f"--workspace {Path(folder).resolve()} fix-plan", trips["production"]["next"]["ask"]["text"])
            self.assertIn("Simple Timer の ", trips["production"]["next"]["ask"]["text"])
            self.assertNotIn("ask", trips["test"]["next"])
            memory = sqlite3.connect(":memory:")
            self.addCleanup(memory.close)
            bare = {"workflow": {"journey": {"production": {"next": self.step("source")}}}}
            launchtower.attach_requests(memory, {}, self.RELEASE, bare)
            text = bare["workflow"]["journey"]["production"]["next"]["ask"]["text"]
            self.assertNotIn("--workspace", text)
            self.assertIn("timer の ", text)


class QuestionTests(unittest.TestCase):
    """What the Mac app's simple view asks on its own screen: one open question of the step, as two or three buttons."""
    RELEASE = {"id": "timer/ios/1.0/3/production", "app": "timer", "platform": "ios", "version": "1.0", "build": "3"}

    def profile(self, **target):
        return {"id": "timer", "name": "Simple Timer", "repo": "/nowhere",
                "targets": {"ios": {"platform": "ios", "bundle": "com.example.timer", "build_method": "xcode", **target}}}

    def ask(self, code, state="blocked", **target):
        return autopilot.question({"code": code, "state": state}, self.profile(**target), self.RELEASE)

    def test_an_undecided_answer_is_asked_with_its_own_choices(self):
        found = self.ask("public_pages", public_pages="later")
        self.assertEqual(("pages_place", "ポリシーとサポートのページを、どこに置きますか？"), (found["key"], found["title"]))
        self.assertEqual(["existing", "github_pages", "own_site"], [item["value"] for item in found["options"]])
        self.assertEqual(found, self.ask("public_pages"))  # an answer that was never given is as open as "later"
        self.assertEqual(["draft", "self"], [item["value"] for item in self.ask("listing_copy", listing_copy="later")["options"]])
        self.assertEqual(["self", "others"], [item["value"] for item in self.ask("testers", tester_plan="pending")["options"]])
        contact = self.ask("contacts", contact_public="pending")
        self.assertEqual(["app", "shared", "personal"], [item["value"] for item in contact["options"]])
        self.assertIn("ストアに表示されます", contact["detail"])
        self.assertNotIn("detail", found)

    def test_a_follow_up_goes_to_the_sheet_and_a_settled_step_asks_nothing(self):
        # The place is decided; whether the pages are live is answered on the sheet with every open question.
        self.assertEqual({"key": "pages_connect", "options": []},
                         self.ask("public_pages", "waiting", public_pages="github_pages", public_pages_status="planned"))
        self.assertEqual({"key": "pages_status", "options": []},
                         self.ask("public_pages", "waiting", public_pages="own_site", public_pages_status="planned"))
        self.assertEqual("contact_private", self.ask("contacts", contact_public="shared")["key"])
        self.assertIsNone(self.ask("public_pages", public_pages="existing", public_pages_status="live", public_pages_connect="gh_login"))
        self.assertIsNone(self.ask("listing_copy", listing_copy="self"))
        self.assertIsNone(self.ask("public_pages", "complete", public_pages="later"))
        self.assertIsNone(self.ask("account"))

    def test_the_buttons_are_the_choices_of_the_question_without_decide_later(self):
        self.assertEqual(set(autopilot.QUESTIONS), set(launchtower.DECIDED))
        for code, (keys, title, _, words) in autopilot.QUESTIONS.items():
            with self.subTest(code=code):
                choices = [item["value"] for item in guide.FIELDS[keys[0]]["options"]]
                self.assertEqual(set(words), set(choices) - autopilot.UNDECIDED)
                self.assertTrue(2 <= len(words) <= 3 and title.endswith("？"))
                self.assertTrue(all(key in guide.TRACKED for key in keys))
                # Every button is short enough for the screen, and none is an address, a URL or a code.
                self.assertTrue(all(0 < len(label) <= 12 and "@" not in label and "://" not in label for label in words.values()))

    def test_a_choice_without_words_sends_the_person_to_the_sheet(self):
        longer = [*guide.FIELDS["tester_plan"]["options"], {"value": "team", "label": "社内の全員"}]
        with patch.dict(guide.FIELDS["tester_plan"], {"options": longer}):
            self.assertEqual({"key": "tester_plan", "options": []}, self.ask("testers", tester_plan="pending"))

    def test_the_view_puts_the_question_on_the_next_step_and_the_answer_settles_it(self):
        with tempfile.TemporaryDirectory() as folder, launchtower.database(Path(folder)) as db:
            launchtower.save_config(db, "profiles", self.profile(public_pages="later"))
            state = {"workflow": {"journey": {
                "production": {"next": {"code": "public_pages", "state": "blocked"}},
                "test": {"next": {"code": "account", "state": "waiting"}}, "closed": {"next": None}}}}
            launchtower.attach_requests(db, {}, self.RELEASE, state)
            trips = state["workflow"]["journey"]
            self.assertEqual("pages_place", trips["production"]["next"]["question"]["key"])
            self.assertNotIn("question", trips["test"]["next"])
            # The same answer the sheet would save: only the question's own key, and the question is not asked again.
            profile = launchtower.fetch(db, "profiles", "timer")
            updated, added, kept = guide.apply_missing(profile, self.RELEASE, {"pages_place": "github_pages"})
            self.assertEqual((["ios.public_pages"], []), (added, kept))
            self.assertEqual("pages_connect", autopilot.question({"code": "public_pages", "state": "waiting"}, updated, self.RELEASE)["key"])


if __name__ == "__main__":
    unittest.main()
