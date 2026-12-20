import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from builds import declaration_source, git_source
from readback import android_app, device_readback
from launchtower import (GUARD_RULES, ROOT, audit_metadata, context_keys, database, execute, observe, record, rule_digests,
                       save_config, save_operation, snapshot, submit_with_saved_approval)
from stores import Apple


class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.db_context = database(self.folder)
        self.db = self.db_context.__enter__()
        self.addCleanup(self.db_context.__exit__, None, None, None)
        self.profile = {"id": "fixture", "name": "Fixture", "repo": str(ROOT), "targets": {
            platform: {"platform": platform, "bundle": "org.example.fixture", "locales": ["ja"], "build_method": "ci"}
            for platform in ("ios", "android")}}
        self.profile["targets"]["ios"]["store_id"] = "42"
        save_config(self.db, "profiles", self.profile)

    def release(self, platform="ios", track="production", **fields):
        identifier = f"fixture/{platform}/{fields.get('version', '1.0.12')}/{fields.get('build', '108')}/{track}"
        version = {"id": identifier, "app": "fixture", "platform": platform, "version": "1.0.12",
                   "build": "108", "track": track, "regions": ["JP"], **fields}
        save_config(self.db, "releases", version)
        return version

    def call(self, command, release, **kwargs):
        return execute(self.folder, self.db, argparse.Namespace(command=command, id=release["id"], **kwargs))

    def resume(self, release, **kwargs):
        data = {"phase": None, "prepare": False, "store": False, "device": None, "device_id": None, **kwargs}
        return self.call("resume", release, **data)["resume"]

    def observe(self, release, stage, **kwargs):
        return self.call("record-test", release, **{
            "stage": stage, "device": "Phone", "note": "fixture evidence", "outcome": "pass", "source": "tester",
            "operation": None, "os": None, "version": None, "build": None, "build_source": None, **kwargs})

    def test_test_waiting_still_exposes_independent_audits_and_device_scope(self):
        release = self.release("android", "internal", test_plan={"Phone": ["Open PDF", "Reopen after restart"]})
        self.observe(release, "distribution", device=None, source="store")
        self.observe(release, "participation")
        self.observe(release, "availability", note="Item not found", outcome="blocked")
        plan = self.resume(release)
        self.assertEqual((plan["steps"][0]["code"], plan["steps"][0]["owner"]), ("availability", "tester"))
        self.assertIn("--prepare", plan["runnable"][0]["command"])
        self.observe(release, "availability")
        self.observe(release, "installation", version="1.0.12", build="108", build_source="store")
        self.observe(release, "qa", operation="Open PDF")
        self.assertIn("Reopen after restart", self.resume(release)["steps"][0]["reason"])
        self.observe(release, "qa", operation="Reopen after restart")
        self.assertEqual(self.resume(release)["state"], "complete")
        result = {"source": "adb", "outcome": "mismatch", "version": "1.0.11", "build": "107",
                  "message": "Wrong version"}
        with patch("launchtower.device_readback", return_value=result) as inspect:
            resumed = self.resume(release, device="Phone", device_id="fixture-serial")
            inspect.assert_called_once_with(self.profile["targets"]["android"], release, "fixture-serial")
        self.assertEqual(resumed["steps"][0]["code"], "device_mismatch")
        self.assertNotIn("fixture-serial", json.dumps(resumed))
        self.assertIn("observed_at", resumed["readbacks"]["devices"]["Phone"])
        failure = {"source": "adb", "outcome": "unconfirmed", "message": "Disconnected"}
        with patch("launchtower.device_readback", return_value=failure):
            retry = self.resume(release, device="Phone", device_id="fixture-serial")
        self.assertEqual(retry["steps"][0]["code"], "device_mismatch")
        self.assertEqual(retry["readbacks"]["history"][0]["outcome"], "unconfirmed")
        self.assertEqual(retry["readbacks"]["devices"]["Phone"]["outcome"], "mismatch")
        self.assertTrue(any(row.get("identity_unconfirmed") for row in self.call("test-status", release)["testing"]["history"]))

    def test_resume_continues_after_failed_store_and_local_checks(self):
        release = self.release(metadata=str(self.folder))
        with patch("launchtower.store_readback", return_value={"source": "app_store_connect_api", "outcome": "unconfirmed",
                                                             "message": "denied"}), \
             patch("launchtower.device_readback", return_value={"source": "devicectl", "outcome": "matches"}), \
             patch("launchtower.audit_source", side_effect=subprocess.TimeoutExpired("fixture", 10)) as source, \
             patch("launchtower.audit_metadata") as metadata, patch("launchtower.audit") as project:
            resumed = self.resume(release, store=True, prepare=True, device="Phone", device_id="fixture-a")
        self.assertEqual([(item["check"], item["outcome"]) for item in resumed["progress"]],
                         [("store", "unconfirmed"), ("device", "matches"), ("source", "unconfirmed"), ("metadata", "checked")])
        source.assert_called_once()
        metadata.assert_called_once()
        project.assert_not_called()
        self.assertFalse(resumed["runnable"])
        self.assertFalse(self.db.execute("SELECT 1 FROM operations").fetchall())

    def test_resume_reads_store_when_source_is_unavailable(self):
        self.profile["repo"] = str(self.folder / "missing-project")
        save_config(self.db, "profiles", self.profile)
        release = self.release("android", "internal")
        receipt = {"source": "play_api", "outcome": "observed", "state": "RELEASE_LIFECYCLE_STATE_PUBLISHED"}
        with patch("launchtower.store_readback", return_value=receipt):
            result = self.resume(release, store=True, prepare=True)
        self.assertTrue(result["local_issue"])
        self.assertEqual(result["steps"][0]["code"], "participation")
        listed = execute(self.folder, self.db, argparse.Namespace(command="list"))["releases"][0]
        self.assertEqual(listed["workflow"]["phases"]["test"][0]["code"], "participation")

    def test_production_can_prepare_while_store_review_waits(self):
        release = self.release(metadata=str(self.folder))
        review = {"source": "app_store_connect_api", "outcome": "observed", "state": "IN_REVIEW", "build": "108"}
        with patch("launchtower.store_readback", return_value=review):
            plan = self.resume(release, phase="production", store=True)
        self.assertEqual(plan["steps"][0]["code"], "review")
        self.assertEqual(len(plan["runnable"]), 1)
        self.assertIn("--prepare", plan["runnable"][0]["command"])

    def test_resume_readback_settles_prior_apple_request_without_sending_again(self):
        release = self.release(build="111", publication="automatic")
        before = {"app": "42", "version_id": "version-record", "state": "PREPARE_FOR_SUBMISSION", "build": "111", "platform": "IOS"}
        save_operation(self.db, release, "submit", "original-confirmation", "unknown", {"before": before, "submission_id": "submission"})
        receipt = {**before, "source": "app_store_connect_api", "outcome": "observed", "state": "WAITING_FOR_REVIEW"}
        row = {"data": {"id": "submission", "attributes": {"platform": "IOS", "state": "WAITING_FOR_REVIEW"}}}
        item = {"relationships": {"appStoreVersion": {"data": {"type": "appStoreVersions", "id": "version-record"}}}}
        with patch.object(Apple, "__init__", return_value=None), patch.object(Apple, "client", create=True) as client, \
             patch.object(Apple, "apply") as write:
            client.request.return_value = row
            client.elements.return_value = [item]
            with patch("launchtower.store_readback", return_value={**receipt, "build": "110"}):
                self.resume(release, phase="production", store=True)
            client.request.assert_not_called()
            self.assertEqual(self.db.execute("SELECT state FROM operations WHERE action='submit'").fetchone()[0], "unknown")
            with patch("launchtower.store_readback", return_value=receipt):
                result = self.resume(release, phase="production", store=True)
        write.assert_not_called()
        self.assertEqual(self.db.execute("SELECT state FROM operations WHERE action='submit'").fetchone()[0], "received")
        self.assertEqual(result["steps"][0]["code"], "review")

    def test_failed_audit_can_be_retried_explicitly_without_automatic_retry_loop(self):
        release = self.release("android", "internal")
        with patch("launchtower.audit_source", side_effect=subprocess.TimeoutExpired("fixture", 10)):
            first = self.resume(release, prepare=True)
        self.assertEqual(next(check["state"] for check in first["checks"] if check["name"] == "source"), "not_checked")
        plan = self.resume(release)
        self.assertEqual(plan["workflow"]["pending_audits"], ["source"])
        self.assertEqual(plan["runnable"], [])
        with patch("launchtower.audit_source") as restored:
            self.assertEqual(self.resume(release, prepare=True)["progress"], [{"check": "source", "outcome": "checked"}])
            restored.assert_called_once()

    def test_test_complete_requires_identity_even_after_qa_passes(self):
        release = self.release("android", "internal", test_plan={"Phone": ["Open PDF"]})
        self.observe(release, "distribution", device=None, source="store")
        for stage in ("participation", "availability", "installation"):
            self.observe(release, stage)
        self.observe(release, "qa", operation="Open PDF")
        self.assertEqual(self.resume(release)["steps"][0]["code"], "device_identity")
        result = {"source": "adb", "outcome": "matches", "version": "1.0.12", "build": "108",
                  "message": "Verified installed build"}
        with patch("launchtower.device_readback", return_value=result):
            self.assertEqual(self.resume(release, device="Phone", device_id="fixture")["state"], "complete")

    def test_review_summary_distinguishes_local_baseline_from_approval(self):
        release = self.release(price="free", publication="automatic")

        def packet(baseline=False, action="submit"):
            return self.call("approval-packet", release, action=action, baseline=baseline)["approval_packet"]

        first = packet()
        summary = first["review_summary"]
        self.assertIsNone(summary["source"])
        self.assertEqual([row["label"] for row in summary["rows"]], ["提出先", "予定地域", "価格", "公開方式"])
        self.assertNotIn("production", summary["rows"][0]["value"])
        self.assertEqual(summary["rows"][2]["value"], "無料")
        self.assertIn("自動公開", summary["effect"])
        self.assertNotIn("review_summary", packet(action="publish"))
        self.assertEqual(packet(True)["review_summary"]["source"], "保存した比較基準")
        self.assertFalse(self.db.execute("SELECT 1 FROM operations").fetchall())
        save_operation(self.db, release, "authorization-submit", "fixture", "approved",
                       {"sections": first["sections"] + [{"id": "live_terms", "title": "価格", "rows": []}]})
        release = self.release(price="JPY 300", publication="manual")
        changed = packet(True)
        self.assertEqual(changed["changes"], [])
        summary = changed["review_summary"]
        self.assertEqual(summary["source"], "前回の承認")
        self.assertEqual([item["id"] for item in summary["changes"]], ["release"])
        self.assertIn("価格", summary["changes"][0]["labels"])
        self.assertNotIn("自動公開", summary["effect"])

    def test_approval_packet_compares_content_without_granting_approval(self):
        metadata = self.folder / "metadata"
        current = metadata / "ja"
        current.mkdir(parents=True)
        (current / "listing.json").write_text(json.dumps({"description": "First", "review_notes": "private fixture"}))
        outside = self.folder / "outside.txt"
        outside.write_text("outside fixture")
        (current / "name.txt").symlink_to(outside)
        release = self.release(metadata=str(metadata), price="free", publication="manual")
        with patch("launchtower.store_readback") as store:
            original = self.call("approval-packet", release, action="submit", baseline=True)["approval_packet"]
            self.assertTrue(original["baseline_at"])
            self.assertNotIn("private fixture", json.dumps(original))
            self.assertNotIn("outside fixture", json.dumps(original))
            (current / "listing.json").write_text(json.dumps({"description": "Updated"}))
            revised = self.call("approval-packet", release, action="submit", baseline=False)["approval_packet"]
            store.assert_not_called()
        self.assertEqual(original["baseline_at"], revised["baseline_at"])
        change = next(item for item in revised["changes"] if item["id"] == "listing")
        self.assertIn("ja · 説明", change["labels"])
        details = next(row for row in change["values"] if row["label"] == "ja · 説明")
        self.assertEqual((details["before"], details["after"]), (["First"], ["Updated"]))
        self.assertTrue(self.call("approval-packet", release, action="publish", baseline=False)["approval_packet"]["baseline_at"] is None)
        self.assertFalse(self.db.execute("SELECT 1 FROM operations").fetchall())

    def test_play_packet_includes_same_build_test_evidence_without_passing_production_qa(self):
        internal = self.release("android", "internal")
        production = self.release("android", "production")
        self.observe(internal, "installation", version="1.0.12", build="108", build_source="store")
        self.observe(internal, "qa", operation="Open PDF")
        packet = self.call("approval-packet", production, action="submit", baseline=False)["approval_packet"]
        evidence = next(section["rows"] for section in packet["sections"] if section["id"] == "evidence")
        self.assertTrue(any("internal" in row["label"] and "Open PDF" in row["label"] for row in evidence))
        self.assertTrue(any(row["label"] == "提出版の実機確認" and row["value"].startswith("未確認") for row in evidence))

    def test_packet_reads_platform_specific_description_file(self):
        metadata = self.folder / "metadata"
        locale = metadata / "ja"
        locale.mkdir(parents=True)
        (locale / "description.txt").write_text("Apple description")
        (locale / "full_description.txt").write_text("Play description")
        for platform, text in (("ios", "Apple description"), ("android", "Play description")):
            with self.subTest(platform=platform):
                release = self.release(platform, metadata=str(metadata))
                packet = self.call("approval-packet", release, action="submit", baseline=False)["approval_packet"]
                listing = next(item["rows"] for item in packet["sections"] if item["id"] == "listing")
                self.assertEqual(next(row["value"] for row in listing if row["label"] == "ja · 説明"), text)

    def test_running_app_mismatch_blocks_qa_until_runtime_is_rechecked(self):
        release = self.release(build="111", test_plan={"Phone": ["Open PDF"]})
        self.call("record-readback", release, surface="test_store", device=None, version="1.0.12", build="111",
                  source="https://appstoreconnect.apple.com/apps/42/testflight", state="IN_BETA_TESTING", note=None)
        self.observe(release, "participation")
        self.observe(release, "availability")
        self.observe(release, "installation", version="1.0.12", build="111", build_source="device")
        self.call("record-readback", release, surface="running_app", device="Phone", version="1.0.12", build="110",
                  note="Settings / About", source=None, state=None)
        state = self.resume(release, phase="test")
        self.assertEqual(state["steps"][0]["code"], "running_app_mismatch")
        self.assertIn("110", state["steps"][0]["reason"])
        with self.assertRaisesRegex(ValueError, "起動中アプリ"):
            self.observe(release, "qa", operation="Open PDF")
        self.call("record-readback", release, surface="running_app", device="Phone", version="1.0.12", build="111",
                  note="Settings / About after relaunch", source=None, state=None)
        self.observe(release, "qa", operation="Open PDF")
        self.assertEqual(self.resume(release, phase="test")["state"], "complete")

    def test_readback_and_test_notes_refuse_addresses_urls_phones_and_secrets_without_repeating_them(self):
        release = self.release(build="111", test_plan={"Phone": ["Open PDF"]})
        for note in ["連絡先 person＠example.com", "taro (at) example (dot) jp", "HTTPS://example.com/x", "090-1234-5678", "pw=abc"]:
            with self.subTest(note=note):
                with self.assertRaises(ValueError) as caught:
                    self.call("record-readback", release, surface="running_app", device="Phone", version="1.0.12",
                              build="111", note=note, source=None, state=None)
                self.assertNotIn(note, str(caught.exception))
                with self.assertRaises(ValueError) as caught:
                    self.observe(release, "participation", note=note)
                self.assertNotIn(note, str(caught.exception))

    def test_testflight_recovery_does_not_reuse_qa_from_before_a_build_conflict(self):
        release = self.release(build="111", test_plan={"Phone": ["Open PDF"]})
        self.call("record-readback", release, surface="test_store", device=None, version="1.0.12", build="111",
                  source="https://appstoreconnect.apple.com/apps/42/testflight", state="IN_BETA_TESTING", note=None)
        self.observe(release, "participation")
        self.observe(release, "availability")
        self.observe(release, "installation", version="1.0.12", build="111", build_source="store")
        self.observe(release, "qa", operation="Open PDF")
        for surface in ("device", "running_app"):
            self.call("record-readback", release, surface=surface, device="Phone", version="1.0.12", build="110",
                      note="Old build", source=None, state=None)
        for surface in ("device", "running_app"):
            self.call("record-readback", release, surface=surface, device="Phone", version="1.0.12", build="111",
                      note="Verified after TestFlight update", source=None, state=None)
        self.assertEqual(self.resume(release, phase="test")["steps"][0]["code"], "qa")
        self.observe(release, "qa", operation="Open PDF")
        self.assertEqual(self.resume(release, phase="test")["state"], "complete")

    def test_run_completes_independent_qa_and_audits_during_play_propagation(self):
        self.profile["targets"]["android"]["qa_command"] = ["fixture-qa"]
        save_config(self.db, "profiles", self.profile)
        release = self.release("android", "alpha", build="110", test_plan={"Phone": ["Open PDF"]})
        self.observe(release, "distribution", device=None, source="store")
        self.observe(release, "participation")
        self.observe(release, "availability", outcome="waiting", note="Opted in; delivery not yet available")
        artifact = {"name": "artifact", "state": "pass", "sha256": "c" * 64}
        with patch("launchtower.artifact_status", return_value=artifact), patch("launchtower.audit_source") as audit,              patch("launchtower.run", return_value=Mock(returncode=0)) as run, patch("launchtower.store_readback") as store:
            result = self.resume(release, run=True)
            audit.assert_called_once()
            run.assert_called_once()
            store.assert_not_called()
        self.assertEqual(result["steps"][0]["category"], "store_wait")
        self.assertTrue(any(item["check"] == "registered_qa" and item["outcome"] == "pass" for item in result["progress"]))

    def test_approved_apple_build_preparation_does_not_wait_for_listing_assets(self):
        target = self.profile["targets"]["ios"]
        target.update(provider="fixture", issuer_id="fixture", transporter_key_id="fixture", auth_env="FIXTURE_ASC")
        save_config(self.db, "profiles", self.profile)
        release = self.release(build="111", artifact=str(self.folder / "release.ipa"))
        artifact = {"name": "artifact", "state": "pass", "sha256": "c" * 64, "format": ".ipa"}
        _, keys = snapshot(self.db, self.profile, release)
        record(self.db, release, "account", keys["account"], "pass", {"message": "fixture"})
        observed = {"app": "42", "version_id": "version-record", "state": "PREPARE_FOR_SUBMISSION",
                    "build": None, "source": "app_store_connect_api", "outcome": "observed"}
        with patch.dict("os.environ", {"FIXTURE_ASC": "fixture"}), patch("launchtower.artifact_status", return_value=artifact), \
             patch("launchtower.store_readback", return_value=observed):
            result = self.resume(release, phase="production", store=True)
        self.assertIn("upload_build", {step["code"] for step in result["runnable"]})
        self.assertNotIn("apple_draft", {step["code"] for step in result["runnable"]})
        self.assertFalse(any(row["check"] == "upload_build" for row in result["progress"]))

    def test_submit_flag_only_acts_on_production_apple_runs(self):
        observed = {"source": "app_store_connect_api", "outcome": "unconfirmed", "message": "fixture"}
        submitted = {"check": "submit", "outcome": "received"}
        ios = self.release(metadata=str(self.folder))
        android = self.release("android", "production", metadata=str(self.folder))
        with patch("launchtower.store_readback", return_value=observed), patch("launchtower.audit_source"), \
             patch("launchtower.audit_metadata"), patch("launchtower.audit_build_preflight"), \
             patch("launchtower.submit_with_saved_approval", return_value=submitted) as submit:
            self.resume(ios, phase="production", run=True, store=True)
            submit.assert_not_called()
            result = self.resume(ios, phase="production", run=True, store=True, submit=True)
            submit.assert_called_once()
            self.assertEqual(submit.call_args.args[2]["id"], ios["id"])
            self.assertIn(submitted, result["progress"])
            self.resume(android, phase="production", run=True, store=True, submit=True)
            self.resume(ios, phase="test", run=True, store=True, submit=True)
            submit.assert_called_once()

    def test_submit_flag_needs_a_single_release_with_run_and_store(self):
        ios = self.release(metadata=str(self.folder))
        with patch("launchtower.submit_with_saved_approval") as submit:
            for options in ({"run": False, "store": False}, {"run": True, "store": False}, {"run": False, "store": True}):
                with self.assertRaisesRegex(ValueError, "審査送信"):
                    self.resume(ios, phase="production", submit=True, **options)
            submit.assert_not_called()

    def test_saved_approval_submission_never_saves_or_publishes(self):
        with patch("launchtower.execute") as run:
            run.return_value = {"state": "received", "remote": {}}
            self.assertEqual(submit_with_saved_approval(self.folder, self.db, {"id": "fixture"}),
                             {"check": "submit", "outcome": "received"})
            arguments = run.call_args.args[2]
            self.assertEqual((arguments.command, arguments.use_approval, arguments.save_approval, arguments.approve),
                             ("submit", True, None, None))
            self.assertTrue(run.call_args.kwargs["already_locked"])
            run.return_value = {"state": "approval_changed", "confirmation": "abc", "summary": {},
                                "changed_inputs": ["review_pack"]}
            row = submit_with_saved_approval(self.folder, self.db, {"id": "fixture"})
            self.assertEqual((row["outcome"], row["confirmation"], row["changed_inputs"]),
                             ("approval_changed", "abc", ["review_pack"]))
            self.assertIn("--save-approval", row["message"])
            run.return_value = {"state": "confirmation_required", "confirmation": "def", "summary": {}}
            self.assertEqual(submit_with_saved_approval(self.folder, self.db, {"id": "fixture"})["changed_inputs"], [])
            run.side_effect = ValueError("not ready")
            self.assertEqual(submit_with_saved_approval(self.folder, self.db, {"id": "fixture"}),
                             {"check": "submit", "outcome": "unconfirmed", "message": "not ready"})
            run.side_effect = OSError("secret path")
            unknown = submit_with_saved_approval(self.folder, self.db, {"id": "fixture"})
            self.assertEqual(unknown["outcome"], "unconfirmed")
            self.assertNotIn("secret path", unknown["message"])

    def test_confirmed_test_regression_blocks_same_play_production_build(self):
        alpha = self.release("android", "alpha", build="110", test_plan={"Phone": ["Open PDF"]})
        production = self.release("android", "production", build="110")
        self.observe(alpha, "installation", version="1.0.12", build="110", build_source="device")
        self.observe(alpha, "qa", operation="Open PDF", outcome="blocked", severity="high", note="Crash on device")
        self.observe(alpha, "installation", version="1.0.12", build="110", build_source="device", note="Reinstalled")
        self.observe(alpha, "qa", operation="Open PDF", outcome="blocked", severity="medium", note="Retest still failed")
        status = self.call("status", production)
        self.assertTrue(any(item["name"] == "test_regressions" and item["state"] == "blocked" for item in status["checks"]))
        self.observe(alpha, "qa", operation="Open PDF", note="Rechecked successfully on device")
        self.assertFalse(any(item["name"] == "test_regressions" for item in self.call("status", production)["checks"]))

    def test_optional_qa_runner_failure_is_not_an_observed_app_defect(self):
        target = self.profile["targets"]["ios"]
        target.update(qa_command=["fixture-qa"], qa_required=False)
        save_config(self.db, "profiles", self.profile)
        release = self.release()
        artifact = {"name": "artifact", "state": "pass", "sha256": "c" * 64}
        with patch("launchtower.artifact_status", return_value=artifact), \
             patch("launchtower.run", side_effect=subprocess.TimeoutExpired("fixture", 10)):
            status = self.call("qa", release)
        row = next(item for item in status["checks"] if item["name"] == "qa")
        self.assertEqual((row["state"], row["category"]), ("not_checked", "unverified_risk"))
        self.assertEqual(row["outcome"], "runner_unavailable")
        self.assertTrue(any(step.get("command") == ["qa", release["id"]]
                            for step in status["workflow"]["phases"]["production"]))

    def test_listing_high_findings_are_not_a_pass(self):
        listing = self.folder / "listing"
        listing.mkdir()
        (listing / "name.txt").write_text("Fixture", encoding="utf-8")
        release = self.release(metadata=str(listing))
        self.resume(release, phase="production", prepare=True)
        metadata = next(check for check in self.call("status", release)["checks"] if check["name"] == "metadata")
        self.assertIn("[HIGH]", metadata["message"])
        self.assertEqual(metadata["state"], "blocked")

    def test_inconclusive_url_probe_requires_review_instead_of_passing_or_proving_a_defect(self):
        listing = self.folder / "listing"
        listing.mkdir()
        release = self.release(metadata=str(listing))
        target = self.profile["targets"]["ios"]
        _, keys = snapshot(self.db, self.profile, release)
        with patch("launchtower.run", return_value=Mock(returncode=3, stdout=b"URL reachability could not be verified")) as runner:
            audit_metadata(self.db, release, target, keys["metadata"])
        self.assertIn("--release-check", runner.call_args.args[0])
        metadata = next(check for check in self.call("status", release)["checks"] if check["name"] == "metadata")
        self.assertEqual(metadata["state"], "not_checked")

    def test_required_qa_runner_failure_remains_required(self):
        target = self.profile["targets"]["ios"]
        target.update(qa_command=["fixture-qa"])
        save_config(self.db, "profiles", self.profile)
        release = self.release()
        artifact = {"name": "artifact", "state": "pass", "sha256": "c" * 64}
        with patch("launchtower.artifact_status", return_value=artifact), \
             patch("launchtower.run", return_value=Mock(returncode=2)):
            status = self.call("qa", release)
        row = next(item for item in status["checks"] if item["name"] == "qa")
        self.assertEqual((row["state"], row["category"]), ("not_checked", "required"))
        self.assertEqual(row["exit_code"], 2)

    def test_required_qa_failure_after_a_pass_requires_a_new_result(self):
        self.profile["targets"]["ios"].update(qa_command=["fixture-qa"], qa_required=True)
        save_config(self.db, "profiles", self.profile)
        release = self.release()
        artifact = {"name": "artifact", "state": "pass", "sha256": "c" * 64}
        with patch("launchtower.artifact_status", return_value=artifact), \
             patch("launchtower.run", side_effect=[Mock(returncode=0), Mock(returncode=1), Mock(returncode=0)]):
            self.call("qa", release)
            failed = self.call("qa", release)
            passed = self.call("qa", release)
        self.assertEqual(next(check["state"] for check in failed["checks"] if check["name"] == "qa"), "not_checked")
        self.assertEqual(next(check["state"] for check in passed["checks"] if check["name"] == "qa"), "pass")

    def test_play_production_conflict_reopens_alpha_defect_and_prevents_deferral(self):
        alpha = self.release("android", "alpha", build="110", test_plan={"Phone": ["Open PDF"]})
        production = self.release("android", "production", build="110")
        self.observe(alpha, "distribution", device=None, source="store")
        self.observe(alpha, "participation")
        self.observe(alpha, "availability")
        self.observe(alpha, "installation", version="1.0.12", build="110", build_source="device")
        self.observe(alpha, "qa", operation="Open PDF", outcome="blocked", severity="high", note="Crash")
        self.observe(alpha, "qa", operation="Open PDF", note="Retest passed")
        self.call("record-readback", production, surface="device", device="Phone", version="1.0.12", build="109",
                  note="Previous build", source=None, state=None)
        self.assertIn("test_regressions", {row["name"] for row in self.call("status", production)["checks"]})
        self.assertEqual(self.resume(alpha)["steps"][0]["code"], "device_mismatch")
        self.call("record-readback", alpha, surface="device", device="Phone", version="1.0.12", build="110",
                  note="Updated and verified", source=None, state=None)
        artifact = {"name": "artifact", "state": "pass", "sha256": "c" * 64}
        with patch("launchtower.artifact_status", return_value=artifact), self.assertRaisesRegex(ValueError, "再検証"):
            self.call("defer-test-qa", alpha, device="Phone", operation="Open PDF", note="Owner deferred")
        self.observe(alpha, "qa", operation="Open PDF", note="Retest passed")
        self.assertNotIn("test_regressions", {row["name"] for row in self.call("status", production)["checks"]})

    def test_qa_deferral_is_a_gap_and_expires_after_artifact_change(self):
        release = self.release(test_plan={"iPad": ["Largest text size"]})
        self.observe(release, "distribution", device=None, source="store")
        artifact = {"name": "artifact", "state": "pass", "sha256": "a" * 64}
        with patch("launchtower.artifact_status", return_value=artifact):
            response = self.call("defer-test-qa", release, device="iPad", operation="Largest text size",
                                 note="Owner deferred; physical iPad at largest text size remains unverified.")
            self.assertEqual(response["testing"]["stages"]["qa"], [])
            self.assertTrue(response["testing"]["qa_decisions"])
            self.assertIn("保留", self.resume(release, phase="test")["steps"][0]["title"])
            artifact["sha256"] = "b" * 64
            self.assertFalse(self.call("test-status", release)["testing"]["qa_decisions"])

    def test_manual_audit_decision_is_finding_and_artifact_specific(self):
        release = self.release()
        artifact = {"name": "artifact", "state": "pass", "sha256": "a" * 64}
        findings = [{"id": "FIXTURE-AUDIT", "severity": "high", "title": title, "file": "fixture.swift", "fix": "Verify"}
                    for title in ("Dormant capability", "Actual defect")]
        with patch("launchtower.artifact_status", return_value=artifact):
            _, keys = snapshot(self.db, self.profile, release)
            record(self.db, release, "source", keys["source"], "blocked",
                   {"message": "fixture", "findings": findings, "audit_complete": True})
            source = next(item for item in self.call("status", release)["checks"] if item["name"] == "source")
            first = source["findings"][0]["finding_key"]
            result = self.call("review-finding", release, finding=first, outcome="not_applicable",
                               note="Capability excluded from signed package", evidence="fixture report")
            source = next(item for item in result["checks"] if item["name"] == "source")
            self.assertEqual(source["finding_counts"]["unresolved"]["high"], 1)
            self.assertEqual(source["state"], "blocked")
            artifact["sha256"] = "b" * 64
            source = next(item for item in self.call("status", release)["checks"] if item["name"] == "source")
            self.assertTrue(source["findings"][0]["review_stale"])
            self.assertEqual(source["finding_counts"]["unresolved"]["high"], 2)

    def test_read_only_beta_and_device_probes_scope_exact_build(self):
        release = self.release()
        apple = Apple.__new__(Apple)
        apple.app = "42"
        apple.target = self.profile["targets"]["ios"]
        apple.client = Mock()
        apple.client.request.side_effect = [
            {"data": {"id": "42", "attributes": {"bundleId": "org.example.fixture"}}},
            {"data": {"attributes": {"internalBuildState": "MISSING_EXPORT_COMPLIANCE"}}},
        ]
        with patch.object(apple, "available_build", return_value={"id": "build-108",
                          "attributes": {"processingState": "VALID"}}) as available:
            self.assertEqual(apple.test_status(release)["state"], "MISSING_EXPORT_COMPLIANCE")
            available.assert_called_once_with(release, "IOS")
        self.assertTrue(all(len(call.args) == 1 for call in apple.client.request.call_args_list))
        apps = {"result": {"apps": [{"bundleIdentifier": "org.example.other", "version": "1.0.12", "bundleVersion": "108"},
                                    {"bundleIdentifier": "org.example.fixture", "version": "1.0.12", "bundleVersion": "108"}]}}
        with patch("readback.run", return_value=Mock(returncode=0, stdout=json.dumps(apps).encode())):
            self.assertEqual(device_readback(self.profile["targets"]["ios"], release, "device")["outcome"], "matches")
        adb = b"Packages:\n  Package [org.example.fixture] (hash):\n    versionCode=108 minSdk=23\n    versionName=1.0.12\n"
        self.assertEqual(android_app(adb, "org.example.fixture"), ("1.0.12", "108"))
        with self.assertRaises(ValueError):
            android_app(adb, "org.example.other")

    def test_confirmed_high_finding_is_not_hidden_by_a_packaged_resolution(self):
        release = self.release(build="111")
        artifact = {"name": "artifact", "state": "pass", "sha256": "a" * 64}
        finding = {"id": "FIXTURE-AUDIT", "severity": "high", "title": "SDK manifest", "file": "fixture.xcprivacy",
                   "fix": "Verify", "resolution": {"artifact_sha256": artifact["sha256"], "packaged_manifest": "SDK.xcprivacy"}}
        with patch("launchtower.artifact_status", return_value=artifact):
            _, keys = snapshot(self.db, self.profile, release)
            record(self.db, release, "source", keys["source"], "pass", {"message": "fixture", "findings": [finding], "audit_complete": True})
            source = next(item for item in self.call("status", release)["checks"] if item["name"] == "source")
            result = self.call("review-finding", release, finding=source["findings"][0]["finding_key"],
                               outcome="confirmed_issue", note="A second declaration still uses an invalid reason.", evidence="fixture SDK report")
        source = next(item for item in result["checks"] if item["name"] == "source")
        self.assertEqual(source["state"], "blocked")
        self.assertIn("confirmed_issue", source["findings"][0])

    def test_apple_territory_read_only_validates_full_availability_data(self):
        apple = Apple.__new__(Apple)
        apple.app = "42"
        apple.client = Mock()
        apple.client.request.return_value = {"data": {"type": "appAvailabilities", "id": "availability-42"}}
        def territory(code, available):
            return {"type": "territoryAvailabilities", "attributes": {"available": available},
                    "relationships": {"territory": {"data": {"type": "territories", "id": code}}}}
        apple.client.elements.return_value = [territory("JPN", True), territory("BRA", False)]
        self.assertEqual(apple.configured_territories(), ["JPN"])
        apple.client.request.assert_called_once_with("/v1/apps/42/appAvailabilityV2")
        args = apple.client.elements.call_args.args
        self.assertEqual(args[0], "/v2/appAvailabilities/availability-42/territoryAvailabilities")
        self.assertEqual(args[1]["include"], "territory")
        apple.client.elements.return_value = [territory("JPN", True), territory("JPN", False)]
        with self.assertRaises(ValueError):
            apple.configured_territories()


PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict><key>CFBundleName</key><string>Fixture</string></dict></plist>
"""
CAMERA = PLIST.replace("</dict>", "<key>NSCameraUsageDescription</key><string>Scan receipts</string></dict>")


def git(folder, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                    "-c", "core.hooksPath=/dev/null", *args], cwd=folder, check=True, capture_output=True)


class EvidenceScopeTests(unittest.TestCase):
    """What a person confirmed follows what the confirmation is about. A README edit, an untracked note or an update of
    Launch Tower's own rules does not take it back; a change a declaration can depend on still does."""

    PERSON = ("declarations", "checklist", "declaration_plan", "device", "storefront")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.app = self.folder / "app"
        (self.app / "Runner").mkdir(parents=True)
        (self.app / "README.md").write_text("Fixture\n")
        (self.app / "Runner/App.swift").write_text("struct App {}\n")
        (self.app / "Runner/Info.plist").write_text(PLIST)
        git(self.app, "init", "-q")
        git(self.app, "add", ".")
        git(self.app, "commit", "-qm", "first")
        context = database(self.folder)
        self.db = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.profile = {"id": "fixture", "name": "Fixture", "repo": str(self.app), "targets": {"ios": {
            "platform": "ios", "bundle": "org.example.fixture", "locales": ["ja"], "build_method": "ci", "store_id": "42"}}}
        save_config(self.db, "profiles", self.profile)
        self.release = {"id": "fixture/ios/1.0.12/108/production", "app": "fixture", "platform": "ios",
                        "version": "1.0.12", "build": "108", "track": "production", "regions": ["JP"]}
        save_config(self.db, "releases", self.release)
        self.artifact = {"name": "artifact", "state": "pass", "sha256": "a" * 64}
        artifact = patch("launchtower.artifact_status", side_effect=lambda target, release, db=None, memo=None: dict(self.artifact))
        artifact.start()
        self.addCleanup(artifact.stop)

    def call(self, command, **kwargs):
        return execute(self.folder, self.db, argparse.Namespace(command=command, id=self.release["id"], **kwargs))

    def confirm(self, *checks):
        for check in checks or self.PERSON:
            self.call("attest", check=check, outcome="pass", note="Confirmed in the store console.", region=None)

    def audited(self):
        """Record a passing source audit for the current tree, as `resume --prepare` would."""
        _, keys = snapshot(self.db, self.profile, self.release)
        record(self.db, self.release, "source", keys["source"], "pass", {"message": "fixture audit"})

    def states(self):
        state, keys = snapshot(self.db, self.profile, self.release)
        checks = {item["name"]: item for item in state["checks"]}
        checks["declaration_plan"] = observe(self.db, self.release, "declaration_plan", keys["declaration_plan"], "")
        return {name: checks[name]["state"] for name in ("source", *self.PERSON)}, checks, state

    def test_attest_refuses_a_note_with_an_address_url_phone_or_secret(self):
        for note in ["連絡先 person＠example.com", "taro (at) example (dot) jp", "HTTPS://example.com/x", "090-1234-5678", "pw=abc"]:
            with self.subTest(note=note), self.assertRaises(ValueError) as caught:
                self.call("attest", check="device", outcome="pass", note=note, region=None)
            self.assertNotIn(note, str(caught.exception))

    def test_readme_edit_and_untracked_note_keep_what_the_person_confirmed(self):
        self.confirm()
        self.audited()
        self.assertEqual(set(self.states()[0].values()), {"pass"})
        (self.app / "README.md").write_text("Fixture, now with a longer description.\n")
        (self.app / "notes.txt").write_text("call the reviewer back\n")
        (self.app / "Runner/App.swift").write_text("struct App { let title = \"Fixture\" }\n")
        states, _, state = self.states()
        # ソース監査は自動でやり直す対象なので古い扱いになる。人の確認はそのまま。
        self.assertEqual(states.pop("source"), "stale")
        self.assertEqual(set(states.values()), {"pass"})
        self.assertIn("source", state["workflow"]["automatic_audits"])
        git(self.app, "add", ".")
        git(self.app, "commit", "-qm", "docs and code")
        self.assertEqual(set(self.states()[0].values()) - {"stale"}, {"pass"})

    def test_rules_update_reruns_the_audit_and_only_recommends_looking_at_the_checklist_again(self):
        self.confirm()
        self.audited()
        updated = {**rule_digests(), "data/regulatory-deadlines.json": "0" * 64}
        with patch("launchtower.rule_digests", return_value=updated):
            states, checks, state = self.states()
            self.assertEqual(states.pop("source"), "stale")
            self.assertEqual(set(states.values()), {"pass"})
            advice = checks["checklist"]["rules_updated"]
            self.assertEqual(advice["rules"], ["規制の期限データ"])
            self.assertIn("記録は有効なまま", advice["message"])
            self.assertNotIn("rules", checks["checklist"])
            steps = state["workflow"]["phases"]["production"]
            followup = next(item for item in steps if item["code"] == "checklist_rules")
            self.assertEqual((followup["check_category"], followup["state"]), ("decision", "waiting"))
            self.assertNotEqual(steps[0]["code"], "checklist_rules")
            # 確認し直せば、おすすめは消える。
            self.confirm("checklist")
            self.assertNotIn("rules_updated", self.states()[1]["checklist"])
        self.assertIn("rules_updated", self.states()[1]["checklist"])

    def test_a_weak_but_passing_listing_is_offered_as_work_that_stops_nothing(self):
        _, keys = snapshot(self.db, self.profile, self.release)
        record(self.db, self.release, "metadata", keys["metadata"], "pass", {"message": (
            "  [LOW] BOTH-LISTING-WEAK  (subtitle, ja)\n      the subtitle is empty\n      fix. Say what it is for\n"
            "  [LOW] BOTH-LISTING-COUNT-CLAIM  (description, ja)\n      states counts\n")})
        _, checks, state = self.states()
        self.assertEqual("pass", checks["metadata"]["state"])
        steps = state["workflow"]["phases"]["production"]
        offered = next(item for item in steps if item["code"] == "listing_strength")
        self.assertEqual(("decision", "waiting"), (offered["check_category"], offered["state"]))
        self.assertIn("ja のサブタイトル（the subtitle is empty）→ 誰の何を", offered["reason"])
        self.assertNotIn("counts", offered["reason"])
        self.assertNotEqual("listing_strength", steps[0]["code"])
        record(self.db, self.release, "metadata", keys["metadata"], "pass", {"message": "Clean."})
        self.assertNotIn("listing_strength", [item["code"] for item in self.states()[2]["workflow"]["phases"]["production"]])

    def test_every_script_the_guard_calls_is_followed_by_the_audit(self):
        guard = (ROOT / "agent-os/hooks/launchtower-guard.sh").read_text()
        helpers = set(re.findall(r"resolve_helper ([\w-]+\.py)", guard))
        self.assertIn("guard-context.py", helpers)
        self.assertLessEqual({f"scripts/{name}" for name in helpers}, set(GUARD_RULES))

    def test_changes_a_declaration_can_depend_on_still_take_it_back(self):
        changes = {
            "purpose string": lambda: (self.app / "Runner/Info.plist").write_text(CAMERA),
            "untracked privacy manifest": lambda: (self.app / "Runner/PrivacyInfo.xcprivacy").write_text(PLIST),
            "dependency": lambda: (self.app / "Podfile.lock").write_text("PODS:\n  - Analytics (1.0)\n"),
            "entitlement": lambda: (self.app / "Runner/Runner.entitlements").write_text(PLIST),
        }
        for label, change in changes.items():
            with self.subTest(change=label):
                self.confirm()
                change()
                states, _, _ = self.states()
                self.assertEqual({name: states[name] for name in ("declarations", "checklist", "declaration_plan")},
                                 dict.fromkeys(("declarations", "checklist", "declaration_plan"), "stale"))
                self.assertEqual((states["device"], states["storefront"]), ("pass", "pass"))

    def test_a_new_artifact_takes_back_what_was_checked_on_the_old_one(self):
        self.confirm()
        self.artifact["sha256"] = "b" * 64
        states = self.states()[0]
        self.assertEqual({name: states[name] for name in ("checklist", "device", "storefront")},
                         dict.fromkeys(("checklist", "device", "storefront"), "stale"))
        # 申告は同梱のPrivacy Manifestが変わったときに失効する。ビルドし直しただけでは失効しない。
        self.assertEqual(states["declarations"], "pass")
        self.artifact["privacy_manifests"] = {"Frameworks/Analytics.framework/PrivacyInfo.xcprivacy": "c" * 64}
        self.assertEqual(self.states()[0]["declarations"], "stale")

    def test_turning_a_first_submission_on_or_off_reruns_the_listing_audit(self):
        target = self.profile["targets"]["ios"]

        def metadata_key(**fields):
            return context_keys(self.profile, target, {**self.release, **fields}, git_source(self.app), [],
                                dict(self.artifact))[0]["metadata"]

        self.assertNotEqual(metadata_key(first=True), metadata_key(first=False))
        self.assertEqual(metadata_key(first=False), metadata_key())
        android = {**target, "platform": "android"}
        self.assertEqual(context_keys(self.profile, android, {**self.release, "first": True}, git_source(self.app), [],
                                      dict(self.artifact))[0]["metadata"],
                         context_keys(self.profile, android, {**self.release, "first": False}, git_source(self.app), [],
                                      dict(self.artifact))[0]["metadata"])

    def test_the_data_tables_the_guard_and_the_listing_audit_read_rerun_their_audits(self):
        target = self.profile["targets"]["ios"]

        def keys(**changed):
            return context_keys(self.profile, target, self.release, git_source(self.app), [], dict(self.artifact),
                                rules={**rule_digests(), **changed})[0]

        before = keys()
        vocabulary = keys(**{"data/listing-vocabulary.json": "0" * 64})
        self.assertNotEqual(before["metadata"], vocabulary["metadata"])
        self.assertEqual(before["source"], vocabulary["source"])
        purposes = keys(**{"data/guard-purpose-strings.json": "0" * 64})
        self.assertNotEqual(before["source"], purposes["source"])
        self.assertEqual(before["metadata"], purposes["metadata"])
        # What a person confirmed is not taken back by a rules update.
        for name in ("declaration_plan", "declarations", "checklist", "device"):
            self.assertEqual(before[name], vocabulary[name])
            self.assertEqual(before[name], purposes[name])

    def test_confirmations_under_the_inputs_used_before_are_carried_while_still_true(self):
        target = self.profile["targets"]["ios"]

        def legacy_keys():
            state, _ = snapshot(self.db, self.profile, self.release)
            return context_keys(self.profile, target, self.release, git_source(self.app), state["images"],
                                dict(self.artifact), declared=declaration_source(self.app))[1]

        legacy = legacy_keys()
        for name in ("declaration_plan", "declarations", "checklist"):
            record(self.db, self.release, name, legacy[name], "pass", {"message": "Recorded before the change."})
        with patch("preflight.Apple"):
            plan = next(row for row in self.call("preflight", store=False)["preflight"]["checks"]
                        if row["name"] == "declaration_plan")
        self.assertEqual(plan["state"], "pass")
        states, checks, _ = self.states()
        self.assertEqual((states["declarations"], states["checklist"]), ("pass", "pass"))
        self.assertEqual(checks["checklist"]["message"], "Recorded before the change.")
        self.assertNotIn("rules_updated", checks["checklist"])
        # 引き継いだ記録は、その後の関係ない変更でも残る。
        (self.app / "README.md").write_text("Edited after the upgrade.\n")
        states = self.states()[0]
        self.assertEqual({name: states[name] for name in ("declarations", "checklist", "declaration_plan")},
                         dict.fromkeys(("declarations", "checklist", "declaration_plan"), "pass"))

    def test_a_confirmation_already_stale_before_the_upgrade_is_not_carried(self):
        state, _ = snapshot(self.db, self.profile, self.release)
        legacy = context_keys(self.profile, self.profile["targets"]["ios"], self.release, git_source(self.app),
                              state["images"], dict(self.artifact), declared=declaration_source(self.app))[1]
        record(self.db, self.release, "declarations", legacy["declarations"], "pass", {"message": "Before the edit."})
        # 何が変わったか分からないので、引き継がない。
        (self.app / "README.md").write_text("Edited before the upgrade.\n")
        self.assertEqual(self.states()[0]["declarations"], "stale")

    def test_a_reviewed_finding_survives_an_unrelated_edit_and_a_rules_update(self):
        finding = {"id": "FIXTURE-AUDIT", "severity": "high", "title": "Dormant capability", "file": "Runner/App.swift",
                   "fix": "Verify"}
        report = {"message": "fixture", "findings": [finding], "audit_complete": True}
        _, keys = snapshot(self.db, self.profile, self.release)
        record(self.db, self.release, "source", keys["source"], "blocked", report)
        source = next(item for item in self.call("status")["checks"] if item["name"] == "source")
        result = self.call("review-finding", finding=source["findings"][0]["finding_key"], outcome="not_applicable",
                           note="The capability is never reached.", evidence="Signed IPA inspection")
        self.assertEqual(next(item for item in result["checks"] if item["name"] == "source")["state"], "pass")
        (self.app / "README.md").write_text("Edited.\n")
        updated = {**rule_digests(), "agent-os/hooks/launchtower-guard.sh": "0" * 64}
        with patch("launchtower.rule_digests", return_value=updated):
            # 監査をやり直して同じ指摘が出れば、判定はそのまま使える。
            _, keys = snapshot(self.db, self.profile, self.release)
            record(self.db, self.release, "source", keys["source"], "blocked", report)
            source = self.states()[1]["source"]
        self.assertEqual(source["state"], "pass")
        self.assertIn("resolution", source["findings"][0])
        self.assertNotIn("review_stale", source["findings"][0])
        # 成果物が変われば判定し直す。
        self.artifact["sha256"] = "b" * 64
        _, keys = snapshot(self.db, self.profile, self.release)
        record(self.db, self.release, "source", keys["source"], "blocked", report)
        source = self.states()[1]["source"]
        self.assertEqual(source["state"], "blocked")
        self.assertTrue(source["findings"][0]["review_stale"])

