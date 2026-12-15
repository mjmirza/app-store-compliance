"""What a list or status view may reuse, and what it may not.

A view reuses a recorded full verification of a signed artifact only while nothing the verification reads has changed,
and reads each repository once. A command that gates a store step never reads the record. The views must show exactly
what they showed before the reuse existed."""
import argparse
import json
import os
import re
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import launchtower
from builds import Artifact
from jdk import JDK
from launchtower import ROOT, artifact_status, database, execute, save_config

TARGET = {"platform": "ios", "bundle": "org.example.view", "locales": ["ja"], "build_method": "ci", "team_id": "TEAM1"}


class ArtifactRecordTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        context = database(self.folder)
        self.db = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.artifact = self.folder / "App.ipa"
        self.artifact.write_bytes(b"signed bytes")
        self.release = {"id": "view/ios/1.0/1/production", "app": "view", "platform": "ios", "track": "production",
                        "artifact": str(self.artifact), "version": "1.0", "build": "1"}
        self.calls = []

    def identity(self, path, target, jdk=None):
        self.calls.append((Path(path), jdk))
        if not Path(path).exists():
            raise ValueError("成果物がありません。")
        return Artifact(target["bundle"], "1.0", "1", "iphoneos18.0", "ab" * 32, {"PrivacyInfo.xcprivacy": "cd" * 32})

    def status(self, memo=None, target=TARGET):
        with patch.object(launchtower, "file_identity", side_effect=self.identity):
            return artifact_status(target, self.release, self.db, memo)

    def test_a_view_reads_the_record_and_shows_the_same_result(self):
        first = self.status(memo={})
        second = self.status(memo={})
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(first, second)
        self.assertEqual(first["state"], "pass")
        with patch.object(launchtower, "file_identity", side_effect=self.identity):
            unrecorded = artifact_status(TARGET, self.release)
        self.assertEqual(first, unrecorded)

    def test_a_gating_command_always_verifies_in_full_and_refreshes_the_record(self):
        self.status()
        self.status()
        self.assertEqual(len(self.calls), 2)
        self.status(memo={})
        self.assertEqual(len(self.calls), 2, "the view should use what the gating command verified")

    def test_rewriting_the_artifact_verifies_again(self):
        self.status(memo={})
        time.sleep(0.01)
        self.artifact.write_bytes(b"signed bytes")  # same bytes, new modification and change time
        self.status(memo={})
        self.assertEqual(len(self.calls), 2)

    def test_replacing_the_artifact_by_another_file_verifies_again(self):
        self.status(memo={})
        replacement = self.folder / "other.ipa"
        replacement.write_bytes(b"signed bytes")
        os.replace(replacement, self.artifact)
        self.status(memo={})
        self.assertEqual(len(self.calls), 2)

    def test_any_change_of_the_target_verifies_again(self):
        self.status(memo={})
        self.status(memo={}, target={**TARGET, "team_id": "TEAM2"})
        self.status(memo={}, target={**TARGET, "required_entries": ["Info.plist"]})
        self.assertEqual(len(self.calls), 3)

    def test_a_change_of_the_verification_code_verifies_again(self):
        with tempfile.TemporaryDirectory() as root:
            for name in launchtower.ARTIFACT_VERIFIER_FILES:
                (Path(root) / name).parent.mkdir(parents=True, exist_ok=True)
                (Path(root) / name).write_text("version 1")
            with patch.object(launchtower, "ROOT", Path(root)):
                self.status(memo={})
                self.status(memo={})
                (Path(root) / launchtower.ARTIFACT_VERIFIER_FILES[0]).write_text("version 2")
                self.status(memo={})
        self.assertEqual(len(self.calls), 2)

    def test_an_archive_folder_is_followed_entry_by_entry(self):
        archive = self.folder / "App.xcarchive"
        (archive / "Products/Applications/App.app").mkdir(parents=True)
        binary = archive / "Products/Applications/App.app/App"
        binary.write_bytes(b"one")
        self.release["artifact"] = str(archive)
        self.status(memo={})
        self.status(memo={})
        time.sleep(0.01)
        binary.write_bytes(b"two")
        self.status(memo={})
        (archive / "Products/Applications/App.app/new").write_bytes(b"")
        self.status(memo={})
        self.assertEqual(len(self.calls), 3)

    def test_an_old_or_unreadable_record_is_not_used(self):
        self.status(memo={})
        old = (datetime.now(timezone.utc) - timedelta(hours=launchtower.ARTIFACT_CHECK_HOURS, minutes=1)).isoformat()
        self.db.execute("UPDATE artifact_checks SET time=?", (old,))
        self.status(memo={})
        self.assertEqual(len(self.calls), 2)
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        self.db.execute("UPDATE artifact_checks SET time=?", (future,))
        self.status(memo={})
        self.assertEqual(len(self.calls), 3)
        self.db.execute("UPDATE artifact_checks SET data='not json', time=?", (datetime.now(timezone.utc).isoformat(),))
        self.status(memo={})
        self.db.execute("UPDATE artifact_checks SET data='{\"unexpected\": 1}'")
        self.status(memo={})
        self.assertEqual(len(self.calls), 5)

    def test_old_records_are_removed_when_a_new_one_is_written(self):
        old = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        with self.db:
            self.db.execute("INSERT INTO artifact_checks VALUES ('stale', '{}', ?)", (old,))
        self.status(memo={})
        keys = [row["key"] for row in self.db.execute("SELECT key FROM artifact_checks")]
        self.assertNotIn("stale", keys)
        self.assertEqual(len(keys), 1)

    def test_a_failed_verification_is_not_recorded(self):
        with patch.object(launchtower, "file_identity", side_effect=ValueError("署名を確認できません。")):
            failed = artifact_status(TARGET, self.release, self.db, {})
        self.assertEqual(failed["state"], "blocked")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM artifact_checks").fetchone()[0], 0)
        self.status(memo={})
        self.assertEqual(len(self.calls), 1)

    def test_a_record_that_cannot_be_read_or_written_only_means_verifying_again(self):
        broken = sqlite3.connect(":memory:")
        broken.row_factory = sqlite3.Row  # no artifact_checks table at all
        with patch.object(launchtower, "file_identity", side_effect=self.identity):
            result = artifact_status(TARGET, self.release, broken, {})
            again = artifact_status(TARGET, self.release, broken, {})
        self.assertEqual((result["state"], again["state"]), ("pass", "pass"))
        self.assertEqual(len(self.calls), 2)
        broken.close()
        launchtower.save_artifact_check(broken, "key", self.identity(self.artifact, TARGET))
        self.assertIsNone(launchtower.saved_artifact_check(broken, "key"))

    def test_a_missing_artifact_is_never_answered_from_a_record(self):
        self.status(memo={})
        self.artifact.unlink()
        result = self.status(memo={})
        self.assertEqual(result["state"], "blocked")
        self.assertEqual(len(self.calls), 2, "a missing artifact goes to the full verification, which reports it")

    def test_android_resolves_the_jdk_once_per_view_and_passes_it_on(self):
        bundle = self.folder / "app.aab"
        bundle.write_bytes(b"aab")
        target = {**TARGET, "platform": "android", "signer_sha256": "00"}
        release = {**self.release, "platform": "android", "artifact": str(bundle)}
        jdk = JDK(Path("/jdk"), "21.0.1", "aarch64", "java_home")
        memo = {}
        with patch("builds.resolve_jdk", return_value=jdk) as resolve, \
                patch.object(launchtower, "file_identity", side_effect=self.identity):
            artifact_status(target, release, self.db, memo)
            artifact_status(target, {**release, "id": "second"}, self.db, memo)
        self.assertEqual(resolve.call_count, 1)
        self.assertEqual(len(self.calls), 1)
        self.assertIs(self.calls[0][1], jdk)

    def test_the_record_follows_the_jdk_that_would_be_used(self):
        bundle = self.folder / "app.aab"
        bundle.write_bytes(b"aab")
        target = {**TARGET, "platform": "android", "signer_sha256": "00"}
        release = {**self.release, "platform": "android", "artifact": str(bundle)}
        with patch.object(launchtower, "file_identity", side_effect=self.identity):
            for version in ("21.0.1", "21.0.1", "17.0.9"):
                with patch("builds.resolve_jdk", return_value=JDK(Path("/jdk"), version, "aarch64", "java_home")):
                    artifact_status(target, release, self.db, {})
        self.assertEqual(len(self.calls), 2)

    def test_a_jdk_that_cannot_be_found_is_reported_as_before(self):
        bundle = self.folder / "app.aab"
        bundle.write_bytes(b"aab")
        target = {**TARGET, "platform": "android", "signer_sha256": "00"}
        with patch("builds.resolve_jdk", side_effect=ValueError("利用できるJDKがありません。")):
            result = artifact_status(target, {**self.release, "platform": "android", "artifact": str(bundle)}, self.db, {})
        self.assertEqual((result["state"], result["message"]), ("blocked", "利用できるJDKがありません。"))


def steady(payload):
    """The payload without the free space a capacity check reads, which moves between two runs."""
    return json.loads(re.sub(r"空き [0-9.]+ ?[KMGT]i?B", "空き N", launchtower.encoded(payload)))


class ArtifactSignatureTests(unittest.TestCase):
    def test_a_link_to_an_artifact_changes_its_signature_when_the_file_it_points_to_is_rebuilt(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "out").mkdir()
            built = root / "out" / "app-release.aab"
            built.write_bytes(b"first build")
            link = root / "app-release.aab"
            link.symlink_to(built)
            before = launchtower.artifact_signature(link)
            built.unlink()
            built.write_bytes(b"second, longer build")
            self.assertNotEqual(before, launchtower.artifact_signature(link))

    def test_a_link_to_an_app_folder_follows_the_files_inside_it(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            bundle = root / "build" / "Runner.app"
            bundle.mkdir(parents=True)
            (bundle / "Info.plist").write_bytes(b"one")
            link = root / "Runner.app"
            link.symlink_to(bundle, target_is_directory=True)
            before = launchtower.artifact_signature(link)
            (bundle / "Info.plist").write_bytes(b"two, changed")
            self.assertNotEqual(before, launchtower.artifact_signature(link))


class ViewReuseTests(unittest.TestCase):
    """list and status reuse within one view; nothing else changes."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        context = database(self.folder)
        self.db = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        profile = {"id": "view", "name": "View", "repo": str(ROOT), "targets": {
            platform: {"platform": platform, "bundle": "org.example.view", "locales": ["ja"], "build_method": "ci"}
            for platform in ("ios", "android")}}
        save_config(self.db, "profiles", profile)
        for platform, track in (("ios", "production"), ("android", "internal"), ("android", "production")):
            save_config(self.db, "releases", {"id": f"view/{platform}/1.0/1/{track}", "app": "view", "platform": platform,
                                              "version": "1.0", "build": "1", "track": track, "regions": ["JP"]})

    def test_list_reads_each_repository_once(self):
        with patch.object(launchtower, "git_source", wraps=launchtower.git_source) as source, \
                patch.object(launchtower, "declaration_source", wraps=launchtower.declaration_source) as declared:
            listed = execute(self.folder, self.db, argparse.Namespace(command="list"))
        self.assertEqual(len(listed["releases"]), 3)
        self.assertEqual((source.call_count, declared.call_count), (1, 1))

    def test_list_and_status_show_what_they_showed_without_reuse(self):
        def unshared(memo, repo):
            return launchtower.git_source(repo), launchtower.declaration_source(repo)

        listed = execute(self.folder, self.db, argparse.Namespace(command="list"))
        status = execute(self.folder, self.db, argparse.Namespace(command="status", id="view/android/1.0/1/internal"))
        with patch.object(launchtower, "repo_reads", side_effect=unshared):
            plain = execute(self.folder, self.db, argparse.Namespace(command="list"))
            plain_status = execute(self.folder, self.db, argparse.Namespace(command="status", id="view/android/1.0/1/internal"))
        self.assertEqual(steady(listed), steady(plain))
        self.assertEqual(steady(status), steady(plain_status))

    def test_list_survives_a_release_that_cannot_be_read(self):
        save_config(self.db, "releases", {"id": "view/ios/2.0/2/production", "app": "missing-profile", "platform": "ios",
                                          "version": "2.0", "build": "2", "track": "production"})
        listed = execute(self.folder, self.db, argparse.Namespace(command="list"))
        self.assertEqual(len(listed["releases"]), 4)
        broken = next(item for item in listed["releases"] if item["id"] == "view/ios/2.0/2/production")
        self.assertEqual(broken["checks"], [])

    def test_gating_commands_pass_no_view_memo(self):
        seen = []
        original = launchtower.snapshot

        def spy(db, profile, release, **kwargs):
            seen.append(kwargs.get("memo"))
            return original(db, profile, release, **kwargs)

        with patch.object(launchtower, "snapshot", side_effect=spy):
            execute(self.folder, self.db, argparse.Namespace(command="check", id="view/ios/1.0/1/production"))
        self.assertTrue(seen)
        self.assertTrue(all(memo is None for memo in seen))


if __name__ == "__main__":
    unittest.main()
