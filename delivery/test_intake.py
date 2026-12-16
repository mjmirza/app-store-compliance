import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from builds import BUILD_FREE_BYTES
from preflight import device_inventory
from launchtower import database, execute, fetch, snapshot
from stores import StoreError


class IntakeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.folder = root / "workspace"
        self.repo = root / "repo"
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@example.org", "commit", "-qm", "fixture", "--allow-empty"], check=True)
        self.profile_file = root / "profile.json"
        self.release_file = root / "release.json"
        self.settings = {"app": "fixture", "platform": "ios", "version": "1.0.12", "build": "108",
                         "regions": ["JP"], "price": "free", "publication": "manual", "purchases": False, "first": True}
        self.profile_file.write_text(json.dumps({"id": "fixture", "name": "Synthetic Fixture", "repo": str(self.repo),
            "targets": {
                "ios": {"bundle": "org.example.fixture", "store_id": "123", "provider": "fixture",
                        "build_method": "xcode", "export_path": "exports", "preflight": ["fixture-check"]},
                "android": {"bundle": "org.example.fixture", "store_id": "org.example.fixture", "provider": "fixture",
                            "build_method": "ci"},
            }}))
        self.call("register", file=self.profile_file)
        inventory = patch("launchtower.device_inventory", return_value=None)
        inventory.start()
        self.addCleanup(inventory.stop)
        self.register()

    def call(self, command, **kwargs):
        defaults = {"id": getattr(self, "release_id", None)}
        with database(self.folder) as db:
            return execute(self.folder, db, argparse.Namespace(command=command, **(defaults | kwargs)))

    def register(self):
        self.release_file.write_text(json.dumps(self.settings))
        registration = self.call("release", file=self.release_file)
        self.release_id = registration["id"]
        return registration["intake"]

    def intake(self):
        return self.call("intake", answers_json=None, revision=None)["intake"]

    def save(self, answers, **kwargs):
        with patch("launchtower.audit_source"), patch("launchtower.audit_build_preflight"), \
             patch("launchtower.store_readback") as store:
            result = self.call("intake", answers_json=json.dumps(answers), **({"revision": None} | kwargs))
            store.assert_not_called()
        return result

    def test_prefill_save_and_restart_keep_scope_and_actual_release_conditions(self):
        start = self.intake()
        self.assertIsNone(start["saved_at"])
        self.assertEqual(self.fields(start)["price"]["state"], "prefilled")
        self.assertEqual(self.fields(start)["age"]["state"], "missing")
        self.assertEqual([item["key"] for item in start["fields"] if item["primary"]],
                         ["first", "price", "regions", "purchases", "publication"])
        result = self.save({"regions": "JP, US", "price": "pending", "ipad": "none",
                            "tester_group": "self", "delivery_method": "email", "test_plan": "iPhone QA: Open PDF"})
        fields = self.fields(self.intake())
        self.assertEqual(fields["price"]["state"], "undecided")
        self.assertEqual(fields["ipad"]["value"], "none")
        self.assertEqual({item["check"] for item in result["resume"]["progress"]}, {"build_preflight", "source"})
        with database(self.folder) as db:
            release = fetch(db, "releases", self.release_id)
            self.assertEqual(release["regions"], ["JP", "US"])
            self.assertNotIn("price", release)
            self.assertEqual(release["test_plan"], {"iPhone QA": ["Open PDF"]})
            self.assertEqual(db.execute("SELECT count(*) FROM operations").fetchone()[0], 0)
        packet = self.call("approval-packet", action="submit", baseline=False)["approval_packet"]
        self.assertIn("開始時の回答", [section["title"] for section in packet["sections"]])
        with self.assertRaisesRegex(ValueError, "更新されました"):
            self.save({"price": "free"}, revision=start["revision"])

    def test_import_keeps_answers_marks_edited_settings_and_never_reuses_other_scope(self):
        self.save({"ads": "no", "price": "JPY 400"})
        self.settings["price"] = "JPY 500"
        fields = self.fields(self.register())
        self.assertEqual((fields["price"]["state"], fields["price"]["value"]), ("changed", "JPY 500"))
        self.assertEqual(fields["ads"]["value"], "no")
        profile = json.loads(self.profile_file.read_text())
        profile["targets"]["ios"]["store_id"] = "456"
        self.profile_file.write_text(json.dumps(profile))
        self.call("register", file=self.profile_file)
        self.assertIsNone(self.intake()["saved_at"])
        self.assertEqual(self.fields(self.intake())["ads"]["state"], "missing")

    def test_form_refuses_contact_values_and_accepts_not_applicable(self):
        with self.assertRaisesRegex(ValueError, "連絡先"):
            self.save({"test_plan": "sensitive@example.org: Open PDF"})
        self.assertIsNone(self.intake()["saved_at"])
        self.assertEqual(self.fields(self.save({"app_access": "na", "test_plan": "na"})["intake"])["app_access"]["state"], "saved")

    def test_workspace_region_default_only_applies_to_new_production_without_explicit_regions(self):
        self.assertIsNone(self.call("defaults", regions=None)["defaults"]["regions"])
        self.call("defaults", regions="worldwide")
        self.assertEqual(self.call("defaults", regions=None)["defaults"]["regions"], "worldwide")
        self.settings.pop("regions")
        self.assertEqual(self.fields(self.register())["regions"]["value"], "JP")
        self.settings["build"] = "109"
        self.assertEqual(self.fields(self.register())["regions"]["value"], "全世界")
        self.settings.update(platform="android", track="alpha")
        self.register()
        with database(self.folder) as db:
            self.assertNotIn("region_scope", fetch(db, "releases", self.release_id))
        self.settings.update(track="production", regions=["JP", "US"])
        self.assertEqual(self.fields(self.register())["regions"]["value"], "JP, US")
        self.call("defaults", regions="unset")
        self.settings.update(build="110")
        self.settings.pop("regions")
        self.assertEqual(self.fields(self.register())["regions"]["state"], "missing")

    def test_worldwide_plan_is_complete_and_names_where_the_store_regions_are_read(self):
        result = self.save({"regions": "worldwide"})
        self.assertEqual(self.fields(result["intake"])["regions"]["value"], "全世界")
        conditions = next(row for row in result["resume"]["checks"] if row["name"] == "conditions")
        # 全世界という予定は、それだけで決まっている。約175か国の一覧を人が打つまで止めない。
        self.assertEqual(conditions["state"], "pass")
        self.assertIn("公式ストア", conditions["message"])
        packet = self.call("approval-packet", action="submit", baseline=False)["approval_packet"]
        rows = [row for section in packet["sections"] for row in section["rows"] if row["label"] == "予定地域"]
        self.assertEqual(rows[0]["value"], "全世界（ストアの配信対象地域を照合待ち）")

        self.settings.update(region_scope="worldwide", regions=["US", "JP"])
        self.register()
        result = self.save({"regions": "全世界", "ads": "no"})
        conditions = next(row for row in result["resume"]["checks"] if row["name"] == "conditions")
        self.assertEqual(conditions["state"], "pass")
        with database(self.folder) as db:
            self.assertEqual(fetch(db, "releases", self.release_id)["regions"], ["JP", "US"])
        self.save({"regions": "JP"})
        with database(self.folder) as db:
            self.assertNotIn("region_scope", fetch(db, "releases", self.release_id))

    def test_capacity_and_missing_auth_only_flag_affected_work(self):
        self.save({"ipad": "none"})
        def free(path):
            path = Path(path)
            return path, 30 * 1024**2 if path.resolve() in (self.folder.resolve(), (self.repo / "exports").resolve()) else BUILD_FREE_BYTES * 2
        with patch("preflight.disk_for", side_effect=free), patch("preflight.Apple") as network:
            response = self.call("preflight", store=False)["preflight"]
            result = self.call("resume", phase="production", prepare=False, store=False, device=None, device_id=None)["resume"]
            network.assert_not_called()
        checks = {item["name"]: item for item in response["checks"]}
        self.assertEqual(checks["authentication"]["outcome"], "reference_missing")
        self.assertEqual(checks["ipad"]["outcome"], "none")
        self.assertEqual({row["scope"] for row in checks.values() if row["name"].startswith("capacity") and row["state"] == "blocked"},
                         {"workspace_write", "build"})
        self.assertIn("--prepare", result["runnable"][0]["command"])
        self.assertTrue(all(row["scope"]["build"] == "108" for row in result["steps"]))

    def test_read_only_auth_keeps_last_verified_evidence_after_expiry(self):
        with patch("preflight.Apple") as adapter:
            adapter.return_value.status.return_value = {"state": "PREPARE_FOR_SUBMISSION"}
            self.call("preflight", store=True)
            adapter.return_value.status.side_effect = StoreError("fixture", status=401)
            result = self.call("preflight", store=True)
            self.assertEqual(adapter.return_value.status.call_count, 2)
        rows = {item["name"]: item for item in result["preflight"]["checks"]}
        self.assertEqual(rows["store_probe"]["outcome"], "sign_in_required")
        self.assertEqual(rows["store_probe_verified"]["state"], "pass")
        self.assertTrue(rows["store_probe_verified"]["observed_at"])

    def test_preflight_reads_apple_territory_configuration_without_overwriting_release_regions(self):
        with patch("preflight.Apple") as ctor:
            adapter = ctor.return_value
            adapter.status.return_value = {"state": "registration_required", "app": "123"}
            adapter.configured_territories.return_value = ["JPN", "USA"]
            result = self.call("preflight", store=True)["preflight"]
            adapter.configured_territories.assert_called_once_with()
            self.call("approval-packet", action="submit", baseline=True)
            adapter.configured_territories.side_effect = StoreError("Forbidden", status=403)
            retry = self.call("preflight", store=True)["preflight"]
        conditions = {row["key"]: row for row in result["store_conditions"]}
        self.assertEqual(conditions["apple_territories"]["value"], ["JPN", "USA"])
        self.assertTrue(conditions["apple_territories"]["observed_at"])
        self.assertEqual(conditions["regions"]["value"], "unknown")
        retry_rows = {row["key"]: row for row in retry["store_conditions"]}
        self.assertIn("unavailable_since", retry_rows["apple_territories"])
        self.assertEqual(retry_rows["apple_territories"]["value"], ["JPN", "USA"])
        self.assertEqual(self.call("status")["regions"], ["JP"])
        packet = self.call("approval-packet", action="submit", baseline=False)["approval_packet"]
        self.assertTrue(any("再取得不可" in value for change in packet["changes"]
                            for row in change["values"] for value in row["after"]))

    def test_device_inventory_keeps_connection_and_readability_distinct(self):
        target = {"platform": "android"}
        for sample, outcome in [((0, 1, 0), "unreadable"), ((0, 0, 1), "disconnected"), ((1, 1, 0), "connected")]:
            with self.subTest(sample=sample), patch("adb_inventory.connected_devices", return_value=sample):
                self.assertEqual(device_inventory(target)["outcome"], outcome)
        with patch("adb_inventory.connected_devices", side_effect=OSError):
            self.assertEqual(device_inventory(target)["outcome"], "unconfirmed")

    def test_review_signin_follows_the_access_answer_and_takes_values_only_from_the_environment(self):
        names = ("LAUNCHTOWER_REVIEW_SIGNIN_NAME", "LAUNCHTOWER_REVIEW_SIGNIN_PASSWORD")
        with self.assertRaisesRegex(ValueError, "未定"):
            self.call("review-signin")
        self.save({"app_access": "na"})
        with patch("stores.Apple") as adapter, patch.dict(os.environ, {}, clear=False):
            for name in names:
                os.environ.pop(name, None)
            adapter.return_value.sync_review_signin.return_value = {"state": "review_signin_not_required"}
            self.assertEqual(self.call("review-signin")["state"], "review_signin_not_required")
            self.assertEqual(adapter.return_value.sync_review_signin.call_args.args[1:], (False, None))
            self.save({"app_access": "required"})
            with self.assertRaises(StoreError) as failure:
                self.call("review-signin")
            self.assertIn("環境変数", str(failure.exception))
            os.environ.update(zip(names, ("reviewer@example.com", "dummy-pass")))
            adapter.return_value.sync_review_signin.return_value = {"state": "review_signin_saved"}
            self.assertEqual(self.call("review-signin"), {"state": "review_signin_saved"})
            self.assertEqual(adapter.return_value.sync_review_signin.call_args.args[1:], (True, {
                "demoAccountName": "reviewer@example.com", "demoAccountPassword": "dummy-pass"}))
        with database(self.folder) as db:
            stored = "".join(str(row) for table in ("releases", "profiles", "settings")
                             for row in db.execute(f"select * from {table}").fetchall())
        self.assertNotIn("dummy-pass", stored)
        self.assertNotIn("reviewer@example.com", stored)

        self.settings.update(platform="android", track="production")
        self.register()
        self.save({"app_access": "required"})
        with patch("stores.Google") as api:
            result = self.call("review-signin")
            api.assert_not_called()
        self.assertEqual(result["state"], "browser")
        self.assertIn("support.google.com", result["source"])
        self.assertTrue(any("5組" in step for step in result["steps"]))

    def test_play_script_enters_only_what_the_answers_settle(self):
        with self.assertRaisesRegex(ValueError, "Google Play"):
            self.call("play-script")
        listing = self.repo / "listing"
        (listing / "ja").mkdir(parents=True)
        self.settings.update(platform="android", track="production", metadata=str(listing))
        self.register()
        before = {item["screen"]: item for item in self.call("play-script")["screens"]}
        self.assertEqual(before["ads"]["enter"], [])
        self.assertTrue(before["ads"]["decide"])
        (listing / "ja" / "privacy_url.txt").write_text("https://example.com/privacy\n")
        self.save({"ads": "no", "app_access": "required", "age": "adults", "account_creation": "yes", "data": "local"})
        result = self.call("play-script")["screens"]
        screens = {item["screen"]: item for item in result}
        value = lambda key: [row["value"] for row in screens[key]["enter"]]
        self.assertEqual(value("privacy_policy"), ["https://example.com/privacy"])
        self.assertEqual(value("ads"), ["No"])
        self.assertEqual(value("target_audience"), ["18 and over"])
        self.assertEqual(value("countries"), ["JP"])
        self.assertTrue(any("account_deletion_url.txt" in item for item in screens["data_safety"]["decide"]))
        self.assertTrue(all(item["source"].startswith("https://support.google.com/") and item["readback"] for item in result))
        (listing / "account_deletion_url.txt").write_text("https://example.com/delete")
        again = {item["screen"]: item for item in self.call("play-script")["screens"]}
        self.assertIn({"field": "Account deletion URL", "value": "https://example.com/delete"}, again["data_safety"]["enter"])

    def test_data_safety_is_checked_first_and_sent_only_on_request(self):
        with self.assertRaisesRegex(ValueError, "Google Play"):
            self.call("data-safety", send=False)
        listing = self.repo / "listing"
        listing.mkdir()
        self.settings.update(platform="android", track="production", metadata=str(listing))
        self.register()
        with patch("stores.Google") as api:
            with self.assertRaisesRegex(StoreError, "data_safety.csv"):
                self.call("data-safety", send=True)
            (listing / "data_safety.csv").write_text(
                "Question ID (machine readable),Response ID (machine readable),Response value,Answer requirement,"
                "Human-friendly question label\nPSL_DATA_COLLECTION_COLLECTS_PERSONAL_DATA,,FALSE,REQUIRED,Collects?\n")
            checked = self.call("data-safety", send=False)
            api.assert_not_called()
            self.assertEqual((checked["state"], checked["rows"], checked["answered"]), ("checked", 1, 1))
            api.return_value.send_safety_labels.return_value = {"state": "sent_not_read_back"}
            sent = self.call("data-safety", send=True)
            self.assertEqual(sent["state"], "sent_not_read_back")
            self.assertIn("PSL_DATA_COLLECTION", api.return_value.send_safety_labels.call_args.args[0])
            self.assertIn("developers.google.com", sent["source"])

    def test_ordinary_apple_draft_and_play_activation_have_distinct_boundaries(self):
        self.save({"age": "pending", "account_setup": "agreement"})
        with patch("launchtower.require_ready") as requirements, patch("stores.Apple") as adapter:
            adapter.return_value.sync_draft.return_value = {"state": "draft_verified"}
            self.assertEqual(self.call("draft")["state"], "draft_verified")
            self.assertIn("intake_production", requirements.call_args.args[1])
            adapter.return_value.apply.assert_not_called()
        with database(self.folder) as db:
            release = fetch(db, "releases", self.release_id)
            profile = fetch(db, "profiles", release["app"])
            state = snapshot(db, profile, release)[0]
        self.assertIn("intake_production", [row["name"] for row in state["checks"]])
        tasks = state["workflow"]["phases"]["production"]
        self.assertEqual(next(row["category"] for row in tasks if row["code"] == "registration"), "owner_action")

        self.settings.update(platform="android", track="alpha")
        self.register()
        with patch("launchtower.store_readback", return_value={"source": "play_api", "outcome": "observed",
                   "state": "RELEASE_LIFECYCLE_STATE_NOT_SENT_FOR_REVIEW", "versionCode": "108"}), \
             patch("stores.Google") as api:
            plan = self.call("resume", phase="test", prepare=False, store=True, device=None, device_id=None)["resume"]
            api.assert_not_called()
        self.assertEqual(plan["steps"][0]["category"], "owner_action")
        self.assertEqual(plan["steps"][0]["code"], "test_approval")
        self.assertNotIn("command", plan["steps"][0])

    def test_confirmed_policy_reused_by_selection_without_copying_build_facts(self):
        self.save({"price": "free", "publication": "automatic", "age": "children"})
        earlier = self.release_id
        self.settings.update(build="111")
        self.settings.pop("price")
        self.settings.pop("publication")
        self.register()
        with patch("launchtower.audit_source"), patch("launchtower.audit_build_preflight"):
            report = self.call("intake", answers_json=None, revision=None, reuse_from=earlier,
                               reuse=["price", "publication"])["intake"]
        fields = self.fields(report)
        self.assertEqual(fields["publication"]["value"], "automatic")
        self.assertEqual(fields["publication"]["reused_from"], earlier)
        self.assertEqual(fields["age"]["state"], "missing")
        self.assertEqual(self.fields(self.register())["publication"]["value"], "automatic")
        with self.assertRaisesRegex(ValueError, "確認済みの項目"):
            self.call("intake", answers_json=None, revision=None, reuse_from=earlier, reuse=["age"])

    def test_play_production_conditions_are_reused_but_track_declarations_are_scoped(self):
        source = "https://play.google.com/console/developers/12/app/34/app-dashboard"
        self.settings.update(platform="android", track="alpha", build="110")
        self.bind_play_console()
        self.register()
        self.call("record-store-conditions", source=source, values_json=json.dumps({
            "production_access": "closed_test_required", "minimum_testers": 12, "minimum_days": 14,
            "opted_in_testers": 0, "regions": ["JP"],
            "declarations": {"data_safety": "draft", "child_law_attestation": "pending"}}))
        self.settings.update(track="production")
        self.register()
        result = self.call("status")
        conditions = {item["key"]: item for item in result["store_conditions"]}
        self.assertEqual(conditions["opted_in_testers"]["value"], 0)
        self.assertEqual(conditions["regions"]["value"], "unknown")
        self.assertEqual(conditions["declarations"]["value"], "unknown")
        self.assertEqual(conditions["minimum_days"]["source"], source)
        self.assertIn("production_access", {item["name"] for item in result["checks"]})
        self.call("record-store-conditions", source=source, values_json='{"production_access":"unknown"}')
        refreshed = {item["key"]: item for item in self.call("preflight", store=False)["preflight"]["store_conditions"]}
        self.assertIn("unavailable_since", refreshed["production_access"])
        self.assertEqual(refreshed["production_access"]["value"], "closed_test_required")
        self.call("record-store-conditions", source=source, values_json='{"production_access":"granted"}')
        self.assertNotIn("production_access", {item["name"] for item in self.call("status")["checks"]})

    def test_first_play_production_access_is_never_inferred_from_missing_history(self):
        self.settings.update(platform="android", track="production", build="110")
        self.bind_play_console()
        self.register()
        status = self.call("status")
        access = next((row for row in status["checks"] if row["name"] == "production_access"), {})
        self.assertEqual(access.get("state"), "pending")
        self.assertEqual(access.get("value"), "unknown")
        self.assertIn("Play Console", access["message"])
        self.call("record-store-conditions", source="https://play.google.com/console/u/0/developers/12/app/34/app-dashboard",
                  values_json='{"production_access":"not_required"}')
        self.assertNotIn("production_access", {item["name"] for item in self.call("status")["checks"]})

    def test_apple_store_conditions_reject_another_app_url(self):
        with self.assertRaisesRegex(ValueError, "アプリID"):
            self.call("record-store-conditions", source="https://appstoreconnect.apple.com/apps/456/distribution/ios/version/inflight",
                      values_json='{"regions":["JP"]}')

    def test_play_store_conditions_reject_account_only_url_for_app_observation(self):
        self.settings.update(platform="android", track="production", build="110")
        self.bind_play_console()
        self.register()
        with self.assertRaisesRegex(ValueError, "対象アプリ"):
            self.call("record-store-conditions", source="https://play.google.com/console/developers/12/app-list",
                      values_json='{"production_access":"granted"}')

    def test_kickoff_groups_selected_platforms_without_asking_known_answers_again(self):
        self.save({"age": "children", "publication": "automatic"})
        ios = self.release_id
        self.settings.update(platform="android", track="alpha", build="110")
        self.register()
        alpha = self.release_id
        self.save({"tester_group": "closed", "delivery_method": "direct"})
        self.settings.update(track="production", build="109")
        self.register()
        with patch("launchtower.probe_store") as store:
            result = self.call("kickoff", ids=[alpha, ios, ios], store=False)
        store.assert_not_called()
        self.assertEqual(result["platforms"], ["android", "ios"])
        self.assertEqual([row["id"] for row in result["releases"]], [alpha, ios])
        ios_questions = {field["key"] for field in result["releases"][1]["open_questions"]}
        self.assertIn("rights", ios_questions)
        self.assertNotIn("age", ios_questions)
        self.assertNotIn("publication", ios_questions)
        alpha_questions = {field["key"] for field in result["releases"][0]["open_questions"]}
        self.assertIn("tester_roster", alpha_questions)
        self.assertNotIn("delivery_method", alpha_questions)

    def test_kickoff_never_probes_changed_store_registration(self):
        profile = json.loads(self.profile_file.read_text())
        profile["targets"]["ios"]["store_id"] = "999"
        self.profile_file.write_text(json.dumps(profile))
        self.call("register", file=self.profile_file)
        with patch("launchtower.probe_store") as adapter:
            row = self.call("kickoff", ids=[self.release_id], store=True)["releases"][0]
        adapter.assert_not_called()
        self.assertIn("再登録", row["preflight"]["error"])
        self.assertEqual(row["open_questions"], [])

    def test_play_access_rejects_other_console_app_and_requires_bound_target(self):
        self.settings.update(platform="android", track="production", build="110")
        self.register()
        with self.assertRaisesRegex(ValueError, "Console.*ID"):
            self.call("record-store-conditions", source="https://play.google.com/console/developers/12/app/34/app-dashboard",
                      values_json='{"production_access":"not_required"}')
        self.bind_play_console()
        self.register()
        for path in ("developers/99/app/34", "developers/12/app/99"):
            with self.assertRaisesRegex(ValueError, "対象アプリ"):
                self.call("record-store-conditions", source=f"https://play.google.com/console/{path}/app-dashboard",
                          values_json='{"production_access":"not_required"}')

    def bind_play_console(self):
        profile = json.loads(self.profile_file.read_text())
        profile["targets"]["android"].update(play_console_developer_id="12", play_console_app_id="34")
        self.profile_file.write_text(json.dumps(profile))
        self.call("register", file=self.profile_file)

    def test_region_readback_reports_unplanned_storefronts_without_replacing_plan(self):
        self.settings.update(regions=["JP"], publication="automatic")
        self.register()
        self.call("record-store-conditions", source="https://appstoreconnect.apple.com/apps/123/distribution/ios/version/inflight",
                  values_json='{"regions":["JP","BR"]}')
        result = self.call("status")
        row = next((item for item in result["checks"] if item["name"] == "store_regions"), {})
        self.assertEqual(row.get("state"), "blocked")
        self.assertEqual(row.get("unexpected"), ["BR"])
        self.assertEqual(result["regions"], ["JP"])

    @staticmethod
    def fields(intake):
        return {item["key"]: item for item in intake["fields"]}
