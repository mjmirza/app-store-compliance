import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import plistlib
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse
import zlib
import zipfile

from assets import inspect_images
from builds import android_identity, build_host, digest, file_identity, lock, packaged_privacy_manifests
from jdk import JDK, resolve_jdk
from approval import section
from launchtower import (ROOT, audit, audit_metadata, contexts, database, dispatch_store, execute, guard_result, import_qa, migrate,
                       pack_digest, privacy_corrections, record, record_rejection, review_stage, review_watch,
                       save_config, snapshot, sync_apple_info, sync_apple_pack, sync_apple_review, sync_apple_terms)
from stores import (Apple, Google, StoreError, apple_declarations_from_pack, apple_storefront, review_contact_from_env,
                    review_notes_from_pack, review_signin_from_env)


def png(width=320, height=480, color=2):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    channels = 4 if color == 6 else 3
    rows = (b"\0" + b"\xff" * width * channels) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class MockStore:
    def __init__(self):
        self.remote = {"app": "12", "build": "1", "state": "draft"}
        self.calls = 0
        self.error = None

    def status(self, release):
        return dict(self.remote)

    def describe(self, action, release, remote):
        return {"effect": action}

    def apply(self, action, remote, operation):
        self.calls += 1
        if self.error:
            raise self.error
        self.remote["state"] = "in_review"

    def reconciled(self, action, before, remote, release, operation):
        return remote["state"] == "in_review" and remote["build"] == release["build"]


class DeliveryTests(unittest.TestCase):
    @contextmanager
    def workspace(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            with database(path) as db:
                yield path, db

    def test_migration_preserves_source_and_history(self):
        with self.workspace() as (folder, db):
            path = folder / "delivery-workspace.json"
            raw = json.dumps({"projects": [{"id": "A1", "name": "Mac project", "records": [{"note": "old build"}]}]})
            path.write_text(raw)
            self.assertEqual(migrate(db, path), 1)
            self.assertEqual(migrate(db, path), 0)
            item = execute(folder, db, argparse.Namespace(command="legacy", legacy_id="a1"))
            self.assertEqual(item["records"][0]["note"], "old build")
            self.assertEqual(path.read_text(), raw)

    def test_build_requires_free_space_on_repository_and_temporary_volumes(self):
        with tempfile.TemporaryDirectory() as folder:
            scratch = Path(folder)
            repo = scratch / "repo"
            repo.mkdir()
            enough = 20 * 1024**3
            for low_space_path, diagnostic in ((scratch, "一時ディレクトリ"), (repo, "ビルド先")):
                with self.subTest(path=low_space_path):
                    def usage(path):
                        return Mock(free=1024 if path == low_space_path else enough)

                    with (patch.dict("builds.os.environ", {"TMPDIR": folder}),
                          patch("builds.shutil.disk_usage", side_effect=usage),
                          patch("builds.run") as run_command):
                        with self.assertRaisesRegex(ValueError, diagnostic), build_host(repo):
                            self.fail("A build must not run with insufficient free space")
                        run_command.assert_not_called()

    def test_concurrent_process_cannot_enter_lock(self):
        with self.workspace() as (folder, _):
            path = folder / "app.lock"
            with lock(path):
                result = subprocess.run(
                    ["python3", "-c", f"from builds import android_identity, lock, packaged_privacy_manifests; lock({str(path)!r}).__enter__()"],
                    cwd=Path(__file__).parent, capture_output=True, text=True)
                self.assertIn("同じ操作が実行中です", result.stderr)
            with lock(path):
                pass

    def test_play_assets_require_icon_feature_and_ordered_screenshots(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            manifest = root / "07_submission/image-manifest.json"
            manifest.parent.mkdir()
            entries = []

            def add(name, width, height, color):
                path = root / "02_images" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                data = png(width, height, color)
                path.write_bytes(data)
                entries.append({"file": str(path.relative_to(root)), "width": width, "height": height,
                                "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
                manifest.write_text(json.dumps({"images": entries}))
                return path

            shot = add("screenshots/google-play/phone/frame-01.png", 320, 480, 2)
            images, issues = inspect_images(root, "android", ["ja"], "ja", {})
            self.assertEqual([item["slot"] for item in images], ["phone"])
            self.assertEqual(len(issues), 3)
            self.assertTrue(any("icon" in issue for issue in issues))
            self.assertTrue(any("feature" in issue for issue in issues))
            add("screenshots/google-play/phone/frame-02.png", 320, 480, 2)
            add("promo/google-play/feature.png", 1024, 500, 2)
            add("icon/google-play/icon.png", 512, 512, 2)
            self.assertTrue(inspect_images(root, "android", ["ja"], "ja", {})[1])
            entries.pop()
            add("icon/google-play/icon.png", 512, 512, 6)
            images, issues = inspect_images(root, "android", ["ja"], "ja", {})
            self.assertEqual(issues, [])
            self.assertEqual([item["slot"] for item in images], ["feature", "icon", "phone", "phone"])
            # Without a planned count the phone takes what Google Play takes, 2 to 8 in order; a planned count stays exact.
            kept = list(entries)
            for number in range(3, 9):
                add(f"screenshots/google-play/phone/frame-{number:02}.png", 1080, 1920, 2)
            self.assertEqual([], inspect_images(root, "android", ["ja"], "ja", {})[1])
            self.assertTrue(inspect_images(root, "android", ["ja"], "ja", {"phone": 2})[1])
            entries.pop(-2)
            manifest.write_text(json.dumps({"images": entries}))
            self.assertTrue(any("2〜8" in issue for issue in inspect_images(root, "android", ["ja"], "ja", {})[1]))
            entries[:] = kept
            manifest.write_text(json.dumps({"images": entries}))
            add("screenshots/google-play/tablet-10/frame-01.png", 1920, 1200, 2)
            self.assertTrue(any("tablet-10" in issue for issue in inspect_images(root, "android", ["ja"], "ja", {})[1]))
            images, issues = inspect_images(root, "android", ["ja"], "ja", {"tablet-10": 1})
            self.assertEqual(issues, [])
            self.assertEqual([item["slot"] for item in images], ["feature", "icon", "phone", "phone", "tablet-10"])
            add("screenshots/google-play/tablet-7/frame-01.png", 800, 1280, 2)
            self.assertTrue(any("frame-01" in issue for issue in
                                inspect_images(root, "android", ["ja"], "ja", {"tablet-10": 1, "tablet-7": 1})[1]))
            entries.pop()
            # Inside the tablet sides but longer than Google Play's 2.3:1: refused like the import step refuses it.
            add("screenshots/google-play/tablet-7/frame-01.png", 1080, 2560, 2)
            self.assertTrue(any("frame-01" in issue for issue in
                                inspect_images(root, "android", ["ja"], "ja", {"tablet-10": 1, "tablet-7": 1})[1]))
            entries.pop()
            add("screenshots/google-play/tablet-7/frame-01.png", 1200, 1920, 2)
            self.assertEqual([], inspect_images(root, "android", ["ja"], "ja", {"tablet-10": 1, "tablet-7": 1})[1])
            entries.pop()
            manifest.write_text(json.dumps({"images": entries}))
            shot.write_bytes(shot.read_bytes()[:-1] + b"\x00")
            self.assertTrue(inspect_images(root, "android", ["ja"], "ja", {})[1])
            self.assertEqual(inspect_images(root, "ios", ["ja"], "ja", {}), ([], []))

    def test_play_production_draft_previews_audited_inputs_without_store_access(self):
        with self.workspace() as (folder, db):
            locale = folder / "ja-JP"
            locale.mkdir()
            for file, value in {"name": "Fixture", "short_description": "Short", "full_description": "Long"}.items():
                (locale / (file + ".txt")).write_text(value)
            profile = {"id": "fixture", "targets": {"android": {"bundle": "org.example.app", "locales": ["ja-JP"],
                                                             "play_staging": True}}}
            release = {"id": "release", "app": "fixture", "platform": "android", "track": "production",
                       "metadata": str(folder), "version": "1.0.0", "build": "1"}
            save_config(db, "profiles", profile)
            save_config(db, "releases", release)
            checks = [{"name": "account", "state": "pending"}, {"name": "screenshots", "state": "pass"},
                      {"name": "metadata", "state": "pass"}]
            state = {"checks": checks, "images": [], "console": "https://play.google.com/console"}
            with patch("launchtower.snapshot", return_value=(state, {})), patch("stores.Google") as store:
                result = execute(folder, db, argparse.Namespace(command="draft", id="release"))
                store.assert_not_called()
            self.assertEqual(result["state"], "console_required")
            self.assertEqual(result["listing"]["ja-JP"]["title"], "Fixture")
            self.assertEqual(result["release_notes"], {})

    def test_play_test_draft_passes_contact_from_the_environment_and_names_what_it_left(self):
        names = ("LAUNCHTOWER_PLAY_CONTACT_EMAIL", "LAUNCHTOWER_PLAY_CONTACT_PHONE", "LAUNCHTOWER_PLAY_CONTACT_WEBSITE")
        with self.workspace() as (folder, db):
            profile = {"id": "fixture", "targets": {"android": {"bundle": "org.example.app", "locales": ["ja-JP"],
                                                             "play_staging": True}}}
            release = {"id": "release", "app": "fixture", "platform": "android", "track": "internal",
                       "metadata": str(folder), "version": "1.0.0", "build": "1"}
            save_config(db, "profiles", profile)
            save_config(db, "releases", release)
            state = {"checks": [{"name": "artifact", "state": "pass", "sha256": "a" * 64}], "images": []}
            staged = {"state": "uncommitted_edit_verified", "release_notes": [], "contact": ["contactEmail"]}
            with patch("launchtower.snapshot", return_value=(state, {})), patch("launchtower.require_ready"), \
                 patch("stores.Google") as store, patch.dict(os.environ, {}, clear=False):
                for name in names:
                    os.environ.pop(name, None)
                os.environ[names[0]] = "support@example.com"
                store.return_value.new_edit.return_value = "e1"
                store.return_value.stage_edit.return_value = dict(staged)
                result = execute(folder, db, argparse.Namespace(command="draft", id="release"))
                self.assertEqual(store.return_value.stage_edit.call_args.args[-1], {"contactEmail": "support@example.com"})
            self.assertEqual([item["item"] for item in result["skipped"]],
                             ["play_contact_phone", "play_contact_website", "release_notes"])
            self.assertIn(names[1], result["skipped"][0]["reason"])
            stored = "".join(str(row) for table in ("releases", "profiles", "operations")
                             for row in db.execute(f"select * from {table}").fetchall())
            self.assertNotIn("support@example.com", stored + json.dumps(result))

    def test_a_failed_transporter_run_is_logged_masked_and_can_be_sent_again(self):
        import subprocess as sp
        with self.workspace() as (folder, db):
            ipa = folder / "app.ipa"
            ipa.write_bytes(b"ipa")
            profile = {"id": "fixture", "repo": str(folder), "targets": {"ios": {
                "bundle": "org.example.app", "platform": "ios", "locales": ["ja"], "transporter_key_id": "KEY01"}}}
            release = {"id": "release", "app": "fixture", "platform": "ios", "track": "production",
                       "version": "1.0.0", "build": "1", "artifact": str(ipa)}
            save_config(db, "profiles", profile)
            save_config(db, "releases", release)
            state = {"checks": [{"name": "artifact", "state": "pass", "sha256": digest(ipa)}], "images": []}

            def uploads():
                return [row["state"] for row in db.execute(
                    "SELECT state FROM operations WHERE release='release' AND action='upload-build'")]

            def upload():
                return execute(folder, db, argparse.Namespace(command="upload-build", id="release"))

            with patch("launchtower.snapshot", return_value=(state, {})), patch("launchtower.require_ready"), \
                 patch("stores.Apple") as store:
                store.return_value.status.return_value = {"state": "PREPARE_FOR_SUBMISSION", "build": None, "platform": "IOS"}
                store.return_value.available_build.return_value = None
                store.return_value.transporter.return_value = ["xcrun", "iTMSTransporter", "-m", "upload"]
                with patch("launchtower.shutil.which", return_value=None):
                    with self.assertRaisesRegex(ValueError, "xcrun"):
                        upload()
                with patch("launchtower.shutil.which", return_value="/usr/bin/xcrun"), \
                     patch("launchtower.appleauth.transporter_key", return_value=None):
                    with self.assertRaisesRegex(ValueError, "private_keys"):
                        upload()
                self.assertEqual([], uploads())
                failed = sp.CompletedProcess([], 1, b"ERROR ITMS-90000 password=example-secret-value\n", None)
                with patch("launchtower.shutil.which", return_value="/usr/bin/xcrun"), \
                     patch("launchtower.appleauth.transporter_key", return_value=Path("key")), \
                     patch("launchtower.run", side_effect=[failed, sp.CompletedProcess([], 0, b"", None)]):
                    with self.assertRaisesRegex(ValueError, "終了コード 1") as caught:
                        upload()
                    self.assertEqual(["failed"], uploads())
                    (log,) = (folder / "logs").rglob("*.log")
                    self.assertIn("ITMS-90000", log.read_text())
                    self.assertNotIn("example-secret-value", log.read_text() + str(caught.exception))
                    self.assertEqual("processing", upload()["state"])
                self.assertEqual(["requested"], uploads())

    def test_a_play_edit_from_other_inputs_or_one_play_dropped_is_thrown_away_and_opened_again(self):
        from stores import StoreError
        with self.workspace() as (folder, db):
            profile = {"id": "fixture", "targets": {"android": {"bundle": "org.example.app", "platform": "android",
                                                             "locales": ["ja-JP"], "play_staging": True}}}
            release = {"id": "release", "app": "fixture", "platform": "android", "track": "internal",
                       "metadata": str(folder), "version": "1.0.0", "build": "1"}
            save_config(db, "profiles", profile)
            save_config(db, "releases", release)
            state = {"checks": [{"name": "artifact", "state": "pass", "sha256": "a" * 64}], "images": []}
            staged = {"state": "uncommitted_edit_verified", "release_notes": ["ja-JP"]}

            def edits():
                return {row["state"]: json.loads(row["data"]).get("edit") for row in
                        db.execute("SELECT state, data FROM operations WHERE release='release' AND action='play-edit'")}

            with patch("launchtower.require_ready"), patch("stores.Google") as store, patch.dict(os.environ, {}, clear=False):
                store.return_value.new_edit.side_effect = ["e1", "e2", "e3"]
                store.return_value.stage_edit.return_value = dict(staged)
                with patch("launchtower.snapshot", return_value=(state, {"metadata": "first"})):
                    execute(folder, db, argparse.Namespace(command="draft", id="release"))
                self.assertEqual({"validated": "e1"}, edits())
                # The listing changed: the old edit is thrown away, never committed, and a new one is opened.
                with patch("launchtower.snapshot", return_value=(state, {"metadata": "second"})):
                    execute(folder, db, argparse.Namespace(command="draft", id="release"))
                store.return_value.discard_edit.assert_called_once_with("e1")
                self.assertEqual({"discarded": "e1", "validated": "e2"}, edits())
                # Play dropped the edit: one new edit, then the call is repeated.
                dropped = StoreError("gone", status=404)
                store.return_value.stage_edit.side_effect = [dropped, dict(staged)]
                with patch("launchtower.snapshot", return_value=(state, {"metadata": "second"})):
                    execute(folder, db, argparse.Namespace(command="draft", id="release"))
                self.assertEqual("e3", store.return_value.stage_edit.call_args.args[0])
                store.return_value.discard_edit.reset_mock()
                with patch("launchtower.snapshot", return_value=(state, {"metadata": "second"})):
                    result = execute(folder, db, argparse.Namespace(command="draft", id="release", discard_edit=True))
            self.assertEqual(("edits_discarded", 1), (result["state"], result["discarded"]))
            store.return_value.discard_edit.assert_called_once_with("e3")
            store.return_value.commit.assert_not_called()

    def test_an_apple_production_draft_is_recorded_only_after_every_part_and_keeps_what_was_not_sent(self):
        with self.workspace() as (folder, db):
            profile = {"id": "fixture", "targets": {"ios": {"bundle": "org.example.app", "platform": "ios", "locales": ["ja"]}}}
            release = {"id": "release", "app": "fixture", "platform": "ios", "track": "production",
                       "metadata": str(folder), "version": "1.0.0", "build": "1"}
            save_config(db, "profiles", profile)
            save_config(db, "releases", release)
            state = {"checks": [], "images": []}
            keys = {"metadata": "m"}

            def drafts():
                return db.execute("SELECT state, data FROM operations WHERE release='release' AND action='listing-draft'").fetchall()

            with patch("launchtower.snapshot", return_value=(state, keys)), patch("launchtower.require_ready"), \
                 patch("stores.Apple") as store, patch("launchtower.sync_apple_info", return_value={}), \
                 patch("launchtower.sync_apple_terms", return_value={}), \
                 patch("launchtower.sync_apple_pack", side_effect=ValueError("pack failed")), \
                 patch("launchtower.sync_apple_review", return_value={"skipped": [{"item": "review_contact", "reason": "x"}]}):
                store.return_value.sync_draft.return_value = {"state": "draft_verified"}
                with self.assertRaisesRegex(ValueError, "pack failed"):
                    execute(folder, db, argparse.Namespace(command="draft", id="release"))
                self.assertEqual([], drafts())
                with patch("launchtower.sync_apple_pack", return_value={}):
                    result = execute(folder, db, argparse.Namespace(command="draft", id="release"))
            self.assertEqual(["review_contact"], [item["item"] for item in result["skipped"]])
            (recorded,) = drafts()
            # Without the review contact the draft is not finished, so it is offered again and never counted as done.
            self.assertEqual("partial", recorded["state"])
            self.assertEqual({"skipped": ["review_contact"], "required": ["review_contact"]}, json.loads(recorded["data"]))

    def test_test_rollout_preserves_availability_and_device_qa_history(self):
        with self.workspace() as (folder, db):
            profile = {"id": "fixture", "name": "Fixture", "repo": str(ROOT),
                       "targets": {"android": {"bundle": "org.example.app", "platform": "android", "locales": ["ja"]}}}
            release = {"id": "fixture/android/1.0.12/108/internal", "app": "fixture", "platform": "android",
                       "version": "1.0.12", "build": "108", "track": "internal"}
            save_config(db, "profiles", profile)
            save_config(db, "releases", release)

            def cli(*arguments, success=True):
                result = subprocess.run([sys.executable, str(ROOT / "delivery/launchtower.py"), "--workspace",
                                         str(folder), arguments[0], release["id"], *arguments[1:]],
                                        text=True, capture_output=True, check=False)
                self.assertEqual(result.returncode, 0 if success else 1, result.stdout + result.stderr)
                return json.loads(result.stdout)

            def observe_test(stage, outcome, source, note, *options, success=True):
                return cli("record-test", stage, "--outcome", outcome, "--source", source, "--note", note,
                           *options, success=success)

            link = "https://play.google.com/apps/testing/org.example.app"
            self.assertEqual(cli("test-link", "--url", link)["testing"]["invite"], link)
            cli("test-link", "--url", "https://play.google.com/apps/testing/org.example.other", success=False)
            cli("test-link", "--url", "https://play.google.com.evil.test/apps/testing/org.example.app", success=False)
            observe_test("distribution", "pass", "store", "Internal track active")
            observe_test("participation", "pass", "tester", "Opted in", "--device", "Phone")
            blocked = observe_test("availability", "blocked", "tester", "Item not found", "--device", "Phone")
            self.assertEqual(blocked["testing"]["stages"]["distribution"][0]["outcome"], "pass")
            self.assertEqual(blocked["testing"]["stages"]["participation"][0]["outcome"], "pass")
            self.assertEqual(blocked["testing"]["stages"]["availability"][0]["outcome"], "blocked")
            self.assertFalse(blocked["testing"]["stages"]["installation"])
            observe_test("availability", "pass", "tester", "Page opened later", "--device", "Phone")
            observe_test("qa", "pass", "tester", "Opened", "--device", "Phone", "--operation", "Open PDF", success=False)
            observe_test("installation", "pass", "tester", "Installed", "--device", "Phone", "--version", "1.0.11",
                         success=False)
            installation = ("--device", "Phone", "--os", "Android 16", "--version", "1.0.12",
                            "--build", "108", "--build-source", "store")
            observe_test("installation", "pass", "tester", "Installed from Play", *installation)
            observe_test("qa", "pass", "tester", "Opened", "--device", "Phone", "--operation", "Open PDF")
            observe_test("qa", "pass", "tester", "Opened", "--device", "Phone", "--operation", "Open PDF")
            observe_test("qa", "blocked", "tester", "PDF absent", "--device", "Phone", "--operation", "Open after restart")
            status = cli("status")
            progress = status["testing"]
            self.assertEqual(progress["invite"], link)
            self.assertEqual([entry["note"] for entry in progress["history"]], ["Item not found"])
            self.assertEqual({entry["operation"]: entry["outcome"] for entry in progress["stages"]["qa"]},
                             {"Open PDF": "pass", "Open after restart": "blocked"})
            self.assertTrue(all(entry["build_source"] == "store" and entry["version"] == "1.0.12"
                                for entry in progress["stages"]["qa"]))
            checks = {entry["name"]: entry["state"] for entry in status["checks"]}
            self.assertEqual(checks["device"], "pending")
            self.assertNotIn("qa", checks)
            revised = observe_test("qa", "pass", "tester", "Opened after retry", "--device", "Phone",
                                   "--operation", "Open after restart")["testing"]
            self.assertEqual(revised["stages"]["qa"][0]["note"], "Opened after retry")
            self.assertEqual(revised["stages"]["qa"][0]["build_source"], "store")
            self.assertEqual(revised["history"][0]["note"], "PDF absent")
            observe_test("installation", "blocked", "tester", "Store app no longer installed", "--device", "Phone")
            self.assertFalse(cli("status")["testing"]["stages"]["qa"])
            self.assertIsNone(cli("test-link", "--clear")["testing"]["invite"])
            profile["repo"] = str(folder)
            save_config(db, "profiles", profile)
            self.assertEqual(cli("test-status")["testing"]["stages"]["availability"][0]["outcome"], "pass")
            listed = execute(folder, db, argparse.Namespace(command="list"))["releases"][0]
            self.assertTrue(listed["testing"]["stages"]["availability"])

    def test_a_release_that_cannot_be_read_never_breaks_the_list(self):
        """A build that did not copy a rule file raised before the profile was read, and each release came back with
        its stored intake. Launch Tower could not decode that shape and showed an empty list instead."""
        with self.workspace() as (folder, db):
            target = {"bundle": "org.example.app", "platform": "ios", "locales": ["ja"], "store_id": "42"}
            profile = {"id": "fixture", "name": "Fixture", "repo": str(ROOT), "targets": {"ios": target}}
            release = {"id": "fixture/ios/1.0/1/production", "app": "fixture", "platform": "ios", "version": "1.0",
                       "build": "1", "track": "production",
                       "intake": {"identity": {}, "saved_at": "2026-12-01T00:00:00+00:00", "reused_from": {},
                                  "submitted": {}, "answers": {}}}
            save_config(db, "profiles", profile)
            save_config(db, "releases", release)
            listing = argparse.Namespace(command="list")
            with patch.dict("launchtower.GUARD_RULES", {"scripts/not-copied.py": "写していない補助"}):
                [item] = execute(folder, db, listing)["releases"]
            self.assertEqual(set(item), {"id", "app", "platform", "version", "build", "track", "regions", "next",
                                         "checks", "images"})
            self.assertEqual((item["id"], item["version"], item["build"]), (release["id"], "1.0", "1"))
            self.assertIn("写していない補助", item["next"])
            # A failure after the profile was read still answers the intake in the shape the screen reads.
            with patch("launchtower.snapshot", side_effect=OSError("読めません")):
                [item] = execute(folder, db, listing)["releases"]
            self.assertLessEqual({"id", "revision", "saved_at", "fields"}, set(item["intake"]))
            self.assertNotIn("answers", item["intake"])

    def test_test_rollout_is_scoped_to_the_store_target_and_test_build(self):
        with self.workspace() as (folder, db):
            ios = {"bundle": "org.example.app", "platform": "ios", "locales": ["ja"], "store_id": "42"}
            android = {"bundle": "org.example.app", "platform": "android", "locales": ["ja"]}
            profile = {"id": "fixture", "name": "Fixture", "repo": str(ROOT), "targets": {"ios": ios, "android": android}}
            release = {"id": "ios-one", "app": "fixture", "platform": "ios", "version": "1.0", "build": "1",
                       "track": "production"}
            next_build = {**release, "id": "ios-two", "build": "2"}
            production = {**release, "id": "android-production", "platform": "android"}
            save_config(db, "profiles", profile)
            for item in (release, next_build, production):
                save_config(db, "releases", item)
            link = "https://testflight.apple.com/join/Fixture1"
            execute(folder, db, argparse.Namespace(command="test-link", id=release["id"], url=link, clear=False))
            self.assertEqual(snapshot(db, profile, release)[0]["testing"]["invite"], link)
            self.assertIsNone(snapshot(db, profile, next_build)[0]["testing"]["invite"])
            self.assertNotIn("testing", snapshot(db, profile, production)[0])
            with self.assertRaisesRegex(ValueError, "テストトラック"):
                execute(folder, db, argparse.Namespace(command="test-link", id=production["id"], url=link, clear=False))
            ios["store_id"] = "43"
            self.assertIsNone(snapshot(db, profile, release)[0]["testing"]["invite"])

    def test_preflight_surfaces_initial_setup_without_using_live_stores(self):
        with self.workspace() as (folder, db):
            target = {"bundle": "org.example.app", "platform": "ios", "locales": ["ja"], "build_method": "xcode",
                      "store_id": "42", "provider": "fixture", "team_id": "TEAM123", "auth_env": "LAUNCHTOWER_TEST_JWT"}
            profile = {"id": "fixture", "name": "Fixture", "repo": str(ROOT), "targets": {"ios": target}}
            release = {"id": "fixture/ios/1.0/1/production", "app": "fixture", "platform": "ios",
                       "version": "1.0", "build": "1", "track": "production", "regions": []}
            save_config(db, "profiles", profile)
            save_config(db, "releases", release)
            args = argparse.Namespace(command="preflight", id=release["id"], store=False)
            with patch("preflight.Apple") as apple, patch.dict(os.environ, {"LAUNCHTOWER_TEST_JWT": "fixture-only"}):
                status = execute(folder, db, args)
                self.assertNotIn("fixture-only", json.dumps(status))
                rows = {item["name"]: item for item in status["preflight"]["checks"]}
                self.assertEqual(rows["build_inputs"]["state"], "blocked")
                self.assertEqual(rows["declaration_plan"]["state"], "pending")
                self.assertIn("TestFlight", rows["declaration_plan"]["message"])
                apple.assert_not_called()

                evidence = argparse.Namespace(command="attest", id=release["id"], check="declaration_plan",
                                              note="Drafted in advance", outcome="pass")
                self.assertEqual(next(row for row in execute(folder, db, evidence)["checks"]
                                      if row["name"] == "declarations")["state"], "pending")
                apple.return_value.status.return_value = {"state": "registration_required"}
                args.store = True
                status = execute(folder, db, args)
                apple.return_value.status.assert_called_once_with(release)
                rows = {item["name"]: item for item in status["preflight"]["checks"]}
                self.assertEqual(rows["declaration_plan"]["state"], "pass")
                self.assertIn("対象版", rows["store_probe"]["message"])
                apple.return_value.status.side_effect = StoreError("untrusted response", status=403)
                status = execute(folder, db, args)
                self.assertIn("読み取り権限", next(item["message"] for item in status["preflight"]["checks"]
                                               if item["name"] == "store_probe"))
                args.store = False
                self.assertEqual(next(item["state"] for item in execute(folder, db, args)["preflight"]["checks"]
                                      if item["name"] == "store_probe"), "blocked")

    def test_apple_preflight_finds_export_team_and_provisioning_mismatch(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "Fixture.xcodeproj"
            project.mkdir()
            options = root / "ExportOptions.plist"
            options.write_bytes(plistlib.dumps({"teamID": "ANOTHER", "signingStyle": "manual",
                                                "provisioningProfiles": {"org.example.other": "profile"}}))
            from preflight import build_inputs
            target = {"platform": "ios", "bundle": "org.example.app", "team_id": "TEAM123", "build_method": "xcode",
                      "project": str(project), "scheme": "Fixture", "archive": "Fixture.xcarchive",
                      "export_path": str(root), "export_options": str(options)}
            with patch("preflight.shutil.which", return_value="/usr/bin/xcodebuild"):
                result = build_inputs(target, {"artifact": "Fixture.ipa"}, root)
                self.assertEqual(result["state"], "blocked")
                self.assertIn("配布チームの一致", result["message"])
                self.assertIn("対象Bundle ID", result["message"])
                options.write_bytes(plistlib.dumps({"teamID": "TEAM123", "signingStyle": "manual",
                                                    "provisioningProfiles": {"org.example.app": "profile"}}))
                self.assertEqual(build_inputs(target, {"artifact": "Fixture.ipa"}, root)["state"], "pass")

    def test_jdk_falls_back_from_broken_environment_but_requires_explicit_override(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            wrong = root / "broken"
            native = root / "native"
            for home in (wrong, native):
                (home / "bin").mkdir(parents=True)
                for tool in ("java", "jarsigner", "keytool"):
                    executable = home / "bin" / tool
                    executable.touch()
                    executable.chmod(0o700)

            def probe(argv):
                if argv[0] == "/usr/libexec/java_home":
                    self.assertEqual(argv[-1], "arm64")
                    return Mock(returncode=0, stdout=os.fsencode(native) + b"\n")
                if Path(argv[0]).parent.parent == wrong.resolve():
                    raise OSError("wrong architecture")
                return Mock(returncode=0, stdout=b"", stderr=b"    java.version = 17.0.20\n    os.arch = aarch64\n")

            with patch.dict(os.environ, {"JAVA_HOME": str(wrong)}), patch("jdk.platform.system", return_value="Darwin"), \
                 patch("jdk.platform.machine", return_value="arm64"), patch("jdk.command", side_effect=probe):
                result = resolve_jdk({})
                self.assertEqual(result.home, native.resolve())
                self.assertEqual(result.architecture, "aarch64")
                self.assertIn("JAVA_HOME", result.fallback)
                self.assertEqual(result.environment()["JAVA_HOME"], str(native.resolve()))
                with self.assertRaisesRegex(ValueError, "java_home"):
                    resolve_jdk({"java_home": str(wrong)})

    def test_aab_uses_one_jdk_for_all_tools_and_reports_which_one_failed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            artifact = root / "build.aab"
            with zipfile.ZipFile(artifact, "w") as bundle:
                bundle.writestr("base/manifest/AndroidManifest.xml", b"fixture")
                bundle.writestr("base/dex/classes.dex", b"fixture")
            jdk = JDK(root / "jdk", "17", "aarch64", "java_home")
            target = {"platform": "android", "signer_sha256": "aa" * 32, "bundletool": str(root / "bundletool.jar")}
            manifest = (b'<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="org.example.app" '
                        b'android:versionName="1.2" android:versionCode="3">'
                        b'<uses-sdk android:targetSdkVersion="36"/><application/></manifest>')
            outputs = [b"jar verified.", b"SHA256: " + b"aa:" * 31 + b"aa", manifest]
            with patch("builds.resolve_jdk", return_value=jdk), patch("builds.checked", side_effect=outputs) as checked:
                inspected = file_identity(artifact, target)
                self.assertEqual(inspected.jdk, jdk.details())
                self.assertEqual([call.args[0][0] for call in checked.call_args_list],
                                 [jdk.tool("jarsigner"), jdk.tool("keytool"), jdk.tool("java")])
            with patch("builds.resolve_jdk", return_value=jdk), patch("builds.checked", side_effect=ValueError("exit 1")):
                with self.assertRaisesRegex(ValueError, r"Java 17、aarch64"):
                    file_identity(artifact, target)

    def test_approval_changes_and_unknown_reconcile_without_resending(self):
        with self.workspace() as (_, db):
            release = {"id": "fixture", "build": "1", "regions": ["JP"]}
            save_config(db, "releases", release)
            state = {key: "fixture" for key in ("app", "platform", "bundle", "store_id", "version", "build", "track", "console")}
            state.update(checks=[], images=[])
            adapter = MockStore()
            plan = dispatch_store(db, release, "submit", adapter, state, {"metadata": "v1"})
            self.assertEqual(adapter.calls, 0)
            with self.assertRaisesRegex(StoreError, "内容が変わりました"):
                dispatch_store(db, release, "submit", adapter, state, {"metadata": "v2"}, plan["confirmation"])
            self.assertEqual(adapter.calls, 0)
            adapter.error = StoreError("timeout", uncertain=True)
            with self.assertRaisesRegex(StoreError, "timeout"):
                dispatch_store(db, release, "submit", adapter, state, {"metadata": "v1"}, plan["confirmation"])
            with self.assertRaisesRegex(StoreError, "送信結果を確定できません"):
                dispatch_store(db, release, "submit", adapter, state, {"metadata": "v1"}, plan["confirmation"])
            self.assertEqual(adapter.calls, 1)
            adapter.remote["state"] = "in_review"
            dispatch_store(db, release, "store-status", adapter, state)
            self.assertEqual(db.execute("SELECT state FROM operations").fetchone()["state"], "received")
            self.assertEqual(adapter.calls, 1)

    def test_a_rejected_submission_is_closed_and_the_same_build_can_be_sent_again_with_a_new_approval(self):
        with self.workspace() as (_, db):
            release = {"id": "fixture", "build": "1", "regions": ["JP"]}
            save_config(db, "releases", release)
            state = {key: "fixture" for key in ("app", "platform", "bundle", "store_id", "version", "build", "track", "console")}
            state.update(checks=[], images=[])
            adapter = MockStore()
            plan = dispatch_store(db, release, "submit", adapter, state, {"source": "v1"})
            dispatch_store(db, release, "submit", adapter, state, {"source": "v1"}, plan["confirmation"])
            self.assertEqual(adapter.calls, 1)
            adapter.remote["state"] = "REJECTED"
            again = dispatch_store(db, release, "submit", adapter, state, {"source": "v1"})
            self.assertEqual(again["state"], "confirmation_required")
            self.assertNotEqual(again["confirmation"], plan["confirmation"])
            closed = db.execute("SELECT state, data FROM operations WHERE action='submit'").fetchall()
            self.assertEqual([row["state"] for row in closed], ["closed_by_rejection"])
            self.assertEqual(json.loads(closed[0]["data"])["closed_by"], "REJECTED")
            dispatch_store(db, release, "submit", adapter, state, {"source": "v1"}, again["confirmation"])
            self.assertEqual(adapter.calls, 2)
            # Another build in the rejected state does not close the request for this one.
            adapter.remote.update(state="REJECTED", build="2")
            other = dispatch_store(db, release, "submit", adapter, state, {"source": "v1"})
            self.assertEqual(other["state"], "reconciliation_required")
            self.assertEqual(adapter.calls, 2)

    def test_saved_authorization_only_applies_to_current_operation(self):
        with self.workspace() as (_, db):
            release = {"id": "fixture", "build": "111", "regions": ["JP"], "publication": "automatic"}
            save_config(db, "releases", release)
            state = {key: "fixture" for key in ("app", "platform", "bundle", "store_id", "version", "build", "track")}
            state.update(checks=[{"name": "qa", "state": "pending", "category": "additional_qa"}], images=[])
            adapter = MockStore()
            plan = dispatch_store(db, release, "submit", adapter, state, {})
            self.assertIn("sections", plan)  # The Mac app shows these on the approval screen.
            dispatch_store(db, release, "submit", adapter, state, {}, plan["confirmation"], save_approval=True)
            self.assertEqual(adapter.calls, 0)
            self.assertEqual(dispatch_store(db, release, "publish", adapter, state, {}, use_approval=True)["state"],
                             "confirmation_required")
            changed = dispatch_store(db, {**release, "regions": ["JP", "US"]}, "submit", adapter, state, {}, use_approval=True)
            self.assertEqual(changed["state"], "approval_changed")
            self.assertIn("regions", changed["changed_inputs"])
            self.assertEqual(adapter.calls, 0)
            self.assertEqual(dispatch_store(db, release, "submit", adapter, state, {}, use_approval=True)["state"], "requested")
            self.assertEqual(adapter.calls, 1)

    def test_saved_approval_survives_new_readings_and_audits_but_not_a_new_listing(self):
        with self.workspace() as (_, db):
            release = {"id": "fixture", "build": "1", "regions": ["JP"], "publication": "automatic"}
            save_config(db, "releases", release)
            state = {key: "fixture" for key in ("app", "platform", "bundle", "store_id", "version", "build", "track", "console")}
            state.update(checks=[], images=[])

            def packet(remote="PREPARE_FOR_SUBMISSION", declared="ads: no", device="1.0", suffix=""):
                return [section("evidence", "", [("広告", declared + suffix), ("インストール情報 · phone", device), ("照会日時", remote)]),
                        section("checks", "", [("qa", remote)]), section("store", "", [("ストアの記録", remote)])]

            def send(keys, sections, **options):
                with patch("launchtower.review_sections", return_value=sections):
                    return dispatch_store(db, release, "submit", adapter, state, {"metadata": "m", **keys}, options.pop("approval", None),
                                          {}, **options)
            adapter = MockStore()
            plan = send({"source": "v1"}, packet())
            send({"source": "v1"}, packet(), approval=plan["confirmation"], save_approval=True)
            for keys, sections in (({"metadata": "m2"}, packet()), ({"declarations": "d2"}, packet()), ({}, packet(declared="ads: yes"))):
                self.assertEqual(send(keys, sections, use_approval=True)["state"], "approval_changed")
            adapter.remote["state"] = "READY_FOR_REVIEW"
            later = packet("READY_FOR_REVIEW", device="1.1", suffix=" · 再取得不可（前回確認値）")
            self.assertEqual(send({"source": "v2", "build_preflight": "p2"}, later, use_approval=True)["state"], "received")
            self.assertEqual(adapter.calls, 1)
            # The approval ended with that submission: the same content needs another one after a rejection.
            adapter.remote["state"] = "REJECTED"
            self.assertEqual(send({"source": "v2"}, later, use_approval=True)["state"], "approval_changed")
            self.assertEqual(adapter.calls, 1)

    def test_saved_approval_is_void_after_the_review_pack_changes(self):
        with self.workspace() as (_, db), tempfile.TemporaryDirectory() as pack:
            notes = Path(pack) / "review_information" / "notes.txt"
            notes.parent.mkdir()
            notes.write_text("No sign-in is needed.")
            release = {"id": "fixture", "build": "111", "regions": ["JP"], "publication": "automatic", "metadata": pack}
            save_config(db, "releases", release)
            state = {key: "fixture" for key in ("app", "platform", "bundle", "store_id", "version", "build", "track")}
            state.update(checks=[{"name": "qa", "state": "pending", "category": "additional_qa"}], images=[])
            adapter = MockStore()
            plan = dispatch_store(db, release, "submit", adapter, state, {})
            self.assertEqual(set(plan["summary"]["review_pack"]), {"review_information/notes.txt"})
            dispatch_store(db, release, "submit", adapter, state, {}, plan["confirmation"], save_approval=True)
            notes.write_text("Rewritten after the approval.")
            changed = dispatch_store(db, release, "submit", adapter, state, {}, use_approval=True)
            self.assertEqual(changed["state"], "approval_changed")
            self.assertIn("review_pack", changed["changed_inputs"])
            self.assertEqual(adapter.calls, 0)
            notes.write_text("No sign-in is needed.")
            self.assertEqual(dispatch_store(db, release, "submit", adapter, state, {}, use_approval=True)["state"], "requested")
            self.assertEqual(adapter.calls, 1)

    def test_reading_the_store_does_not_need_a_transporter_provider(self):
        from preflight import local_checks
        target = {"store_id": "42", "bundle": "org.example.app", "platform": "ios", "auth_env": "FIXTURE_ASC",
                  "build_method": "ci", "locales": ["ja"]}
        release = {"id": "fixture/ios/1.0/1/production", "platform": "ios", "version": "1.0", "build": "1",
                   "track": "production"}
        with patch.dict(os.environ, {"FIXTURE_ASC": "runner.token.value"}, clear=True):
            apple = Apple(target)
            self.assertEqual(apple.app, "42")
            with self.assertRaisesRegex(StoreError, "配信プロバイダ"):
                apple.transporter(Path("release.ipa"))
            with self.assertRaisesRegex(StoreError, "アプリID"):
                Apple({key: value for key, value in target.items() if key != "store_id"})
        self.assertEqual(local_checks(target, release, ROOT)[0]["state"], "pending")
        self.assertEqual(local_checks({**target, "store_id": ""}, release, ROOT)[0]["state"], "blocked")
        android = {"platform": "android", "bundle": "org.example.app", "store_id": "org.example.app",
                   "build_method": "ci", "locales": ["ja"]}
        self.assertEqual(local_checks(android, {**release, "platform": "android"}, ROOT)[0]["state"], "blocked")

    def test_review_stages_cover_every_known_apple_state(self):
        expected = {"PREPARE_FOR_SUBMISSION": "draft", "READY_FOR_REVIEW": "draft", "WAITING_FOR_REVIEW": "waiting",
                    "PENDING_APPLE_RELEASE": "waiting", "IN_REVIEW": "in_review", "PENDING_DEVELOPER_RELEASE": "approved",
                    "READY_FOR_SALE": "published", "READY_FOR_DISTRIBUTION": "published", "REJECTED": "rejected",
                    "METADATA_REJECTED": "rejected", "INVALID_BINARY": "rejected", "SOMETHING_NEW": "unknown", None: "unknown"}
        for state, stage in expected.items():
            self.assertEqual(review_stage(state), stage, state)

    def test_review_watch_reports_only_what_changed(self):
        with self.workspace() as (_, db):
            release = {"id": "fixture", "version": "1.0.12", "build": "111"}
            save_config(db, "releases", release)
            adapter = Mock()

            def look(state, submission):
                adapter.status.return_value = {"state": state, "version_id": "v", "build": "111", "platform": "IOS"}
                adapter.review_submission_state.return_value = submission
                return review_watch(db, release, adapter)

            first = look("WAITING_FOR_REVIEW", "WAITING_FOR_REVIEW")
            self.assertEqual((first["state"], first["changed"], first["previous"]), ("waiting", True, None))
            self.assertEqual(look("WAITING_FOR_REVIEW", "WAITING_FOR_REVIEW")["changed"], False)
            moved = look("IN_REVIEW", "IN_REVIEW")
            self.assertEqual((moved["state"], moved["changed"]), ("in_review", True))
            self.assertEqual(moved["previous"]["version_state"], "WAITING_FOR_REVIEW")
            self.assertNotIn("rejection_notes", moved)
            rejected = look("REJECTED", "UNRESOLVED_ISSUES")
            self.assertEqual((rejected["state"], rejected["changed"], rejected["rejection_notes"]), ("rejected", True, []))
            self.assertIn("record-rejection", rejected["next"])
            recorded = record_rejection(db, release, "2.1", "Review notes were incomplete")
            self.assertIn("APPLE-2.1-REVIEW-NOTES-INCOMPLETE", [item["id"] for item in recorded["patterns"]])
            again = look("REJECTED", "UNRESOLVED_ISSUES")
            self.assertFalse(again["changed"])
            self.assertEqual(again["rejection_notes"][0]["guideline"], "2.1")
            self.assertIn("APPLE-2.1-REVIEW-NOTES-INCOMPLETE", again["rejection_notes"][0]["patterns"])
            adapter.status.return_value = {"state": "registration_required"}
            self.assertEqual(review_watch(db, release, adapter)["state"], "registration_required")

    def test_record_rejection_validates_input_and_lists_known_fixes(self):
        with self.workspace() as (_, db):
            release = {"id": "fixture"}
            save_config(db, "releases", release)
            for bad in ("", "abc", "2.1(", "2..1", "2.1; drop"):
                with self.assertRaises(ValueError):
                    record_rejection(db, release, bad)
            with self.assertRaisesRegex(ValueError, "2000"):
                record_rejection(db, release, "2.1", "x" * 2001)
            for note in ["連絡先 person＠example.com", "taro (at) example (dot) jp", "HTTPS://example.com/x", "090-1234-5678", "pw=abc"]:
                with self.subTest(note=note), self.assertRaises(ValueError) as caught:
                    record_rejection(db, release, "2.1", note)
                self.assertNotIn(note, str(caught.exception))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM operations WHERE action='rejection-note'").fetchone()[0], 0)
            broad = {item["id"] for item in record_rejection(db, release, " 5.1 ")["patterns"]}
            self.assertTrue(any(name.startswith("APPLE-5.1.1") for name in broad), broad)
            none = record_rejection(db, release, "9.9")
            self.assertEqual((none["patterns"], none["state"]), ([], "recorded"))
            self.assertTrue(none["message"])
            self.assertTrue(all({"id", "title", "severity", "fix"} <= item.keys()
                                for item in record_rejection(db, release, "2.1")["patterns"]))

    def test_apple_finds_the_review_submission_that_carries_the_version(self):
        apple = Apple.__new__(Apple)
        apple.app = "app"
        apple.client = Mock()
        remote = {"platform": "IOS", "version_id": "v"}

        def item(version):
            return {"relationships": {"appStoreVersion": {"data": {"type": "appStoreVersions", "id": version}}}}

        submissions = [{"id": "old", "attributes": {"platform": "IOS", "state": "COMPLETE"}},
                       {"id": "mac", "attributes": {"platform": "MAC_OS", "state": "COMPLETE"}},
                       {"id": "now", "attributes": {"platform": "IOS", "state": "WAITING_FOR_REVIEW"}}]
        apple.client.elements.side_effect = [iter(submissions), iter([item("other")]), iter([item("v")])]
        self.assertEqual(apple.review_submission_state(remote), "WAITING_FOR_REVIEW")
        paths = [call.args[0] for call in apple.client.elements.call_args_list]
        self.assertEqual(paths, ["/v1/reviewSubmissions", "/v1/reviewSubmissions/old/items", "/v1/reviewSubmissions/now/items"])
        apple.client.elements.side_effect = [iter(submissions[:1]), iter([item("other")])]
        self.assertIsNone(apple.review_submission_state(remote))

    def test_first_apple_production_listing_audit_requires_review_notes(self):
        with self.workspace() as (_, db):
            apple = {"platform": "ios"}
            base = {"id": "fixture", "metadata": "/listing", "track": "production"}
            cases = ((apple, {**base, "first": True}, True), (apple, {**base, "first": False}, False),
                     (apple, {**base, "first": True, "track": "test"}, False),
                     ({"platform": "android"}, {**base, "first": True}, False))
            for target, release, expected in cases:
                save_config(db, "releases", release)
                with patch("launchtower.run", return_value=Mock(returncode=0, stdout=b"ok")) as run:
                    audit_metadata(db, release, target, "key")
                self.assertEqual("--require-review-notes" in run.call_args.args[0], expected, (target, release))

    def test_pack_digest_and_pack_sync_follow_the_files_that_exist(self):
        with tempfile.TemporaryDirectory() as pack:
            release = {"metadata": pack, "build": "111"}
            self.assertIsNone(pack_digest(release))
            self.assertIsNone(pack_digest({}))
            adapter = Mock()
            self.assertEqual(["review_notes", "age_rating", "export_compliance"],
                             [item["item"] for item in sync_apple_pack(adapter, release)["skipped"]])
            no_listing = sync_apple_pack(adapter, {"build": "111"})["skipped"]
            self.assertEqual(3, len(no_listing))
            self.assertTrue(all("metadata" in item["reason"] for item in no_listing))
            Path(pack, "review_information").mkdir()
            Path(pack, "review_information", "notes.txt").write_text("\n")
            self.assertIn("review_notes", [item["item"] for item in sync_apple_pack(adapter, release)["skipped"]])
            adapter.assert_not_called()
            Path(pack, "review_information", "notes.txt").write_text("Use the sample catalog.")
            Path(pack, "apple_declarations.json").write_text(json.dumps(
                {"ageRating": {"gambling": False}, "usesNonExemptEncryption": False}))
            self.assertEqual(set(pack_digest(release)), {"review_information/notes.txt", "apple_declarations.json"})
            adapter.sync_review_notes.return_value = {"state": "review_notes_verified"}
            adapter.sync_age_rating.return_value = {"state": "age_rating_verified"}
            adapter.sync_build_encryption.return_value = {"state": "export_compliance_verified"}
            self.assertEqual(sync_apple_pack(adapter, release), {
                "review_notes": "review_notes_verified", "age_rating": "age_rating_verified",
                "export_compliance": "export_compliance_verified"})
            adapter.sync_review_notes.assert_called_once_with(release, "Use the sample catalog.")
            adapter.sync_age_rating.assert_called_once_with(release, {"gambling": False})
            adapter.sync_build_encryption.assert_called_once_with(release, False)

    def test_received_approval_cannot_be_replayed_after_store_readback_regresses(self):
        with self.workspace() as (_, db):
            release = {"id": "fixture", "build": "1", "publication": "manual"}
            save_config(db, "releases", release)
            state = {key: "fixture" for key in ("app", "platform", "bundle", "store_id", "version", "build", "track")}
            state.update(checks=[], images=[])
            adapter = MockStore()
            plan = dispatch_store(db, release, "publish", adapter, state, {})
            dispatch_store(db, release, "publish", adapter, state, {}, plan["confirmation"], save_approval=True)
            self.assertEqual(dispatch_store(db, release, "publish", adapter, state, {}, use_approval=True)["state"], "received")
            adapter.remote["state"] = "draft"
            result = dispatch_store(db, release, "publish", adapter, state, {}, use_approval=True)
            self.assertEqual(result["state"], "reconciliation_required")
            self.assertEqual(adapter.calls, 1)

    def test_apple_submit_effect_includes_matching_automatic_release(self):
        apple = Apple.__new__(Apple)
        apple.client = Mock()
        release = {"build": "111", "publication": "automatic"}
        remote = {"build": "111", "build_state": "VALID", "release_type": "AFTER_APPROVAL", "version_id": "one",
                  "state": "PREPARE_FOR_SUBMISSION"}
        apple.app = "123"
        with patch.object(apple, "localizations", return_value={}), patch.object(apple, "review_draft", return_value="one"), \
             patch.object(apple, "configured_territories", return_value=["JPN"]), \
             patch.object(apple, "price_schedule", return_value={"base_territory": "JPN", "prices": [{"territory": "JPN", "price": "0"}]}, create=True):
            operation = apple.describe("submit", release, remote)
            self.assertIn("自動公開", operation["effect"])
            self.assertEqual(operation["store_territories"], ["JPN"])
            self.assertEqual(operation["store_price_schedule"]["prices"][0]["price"], "0")
            with self.assertRaisesRegex(StoreError, "公開方式"):
                apple.describe("submit", release, {**remote, "release_type": "MANUAL"})
            with self.assertRaisesRegex(StoreError, "手動公開"):
                apple.describe("publish", release, remote)
        apple.client.assert_not_called()

    def test_apple_prices_read_all_pages_and_included_customer_prices(self):
        apple = Apple.__new__(Apple)
        apple.app = "123"
        apple.client = Mock()
        apple.client.request.return_value = {"data": {"type": "appPriceSchedules", "id": "123",
            "relationships": {"baseTerritory": {"data": {"type": "territories", "id": "JPN"}}}}}
        def pages(path, params):
            for territory, currency, amount in ([ ("JPN", "JPY", "0") ] if path.endswith("manualPrices") else
                                                [("USA", "USD", "0"), ("CAN", "CAD", "1.29")]):
                yield {"data": [{"type": "appPrices", "attributes": {"startDate": None, "endDate": None},
                                 "relationships": {"territory": {"data": {"type": "territories", "id": territory}},
                                                   "appPricePoint": {"data": {"type": "appPricePoints", "id": territory}}}}],
                       "included": [{"type": "territories", "id": territory, "attributes": {"currency": currency}},
                                    {"type": "appPricePoints", "id": territory, "attributes": {"customerPrice": amount}}]}
        apple.client.pages.side_effect = pages
        schedule = apple.price_schedule(["JPN", "USA", "CAN"])
        self.assertEqual(schedule["base_territory"], "JPN")
        self.assertEqual({entry["territory"]: entry["price"] for entry in schedule["prices"]}, {"JPN": "0", "USA": "0", "CAN": "1.29"})
        with self.assertRaises(StoreError):
            apple.price_schedule(["AUS"])

    def test_apple_reconciles_exact_review_submission_only(self):
        apple = Apple.__new__(Apple)
        apple.client = Mock()
        before = {"app": "123", "version_id": "version", "platform": "IOS", "build": "111"}
        remote = {**before, "state": "IN_REVIEW"}
        operation = {"submission_id": "expected"}
        apple.client.request.return_value = {"data": {"id": "different", "attributes": {"platform": "IOS", "state": "IN_REVIEW"}}}
        self.assertFalse(apple.reconciled("submit", before, remote, {"build": "111"}, operation))
        apple.client.request.return_value["data"]["id"] = "expected"
        apple.client.elements.return_value = [{"relationships": {"appStoreVersion": {"data": {"type": "appStoreVersions", "id": "version"}}}}]
        self.assertTrue(apple.reconciled("submit", before, remote, {"build": "111"}, operation))

    def test_explicit_flutter_android_scope_skips_native_apple_directories(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "pubspec.yaml").write_text("name: fixture")
            (root / "android/app/src/main").mkdir(parents=True)
            (root / "android/app/src/main/AndroidManifest.xml").write_text("<manifest><application/></manifest>")
            (root / "patches/fixture/macos").mkdir(parents=True)
            (root / "patches/fixture/macos/Fixture.swift").write_text('let optOut = "call us to cancel"')
            (root / "lib").mkdir()
            (root / "lib/config.dart").write_text('const policy = "https://fixture.invalid/privacy";')
            guard = ROOT / "agent-os/hooks/launchtower-guard.sh"
            output = subprocess.run(["bash", str(guard), str(root), "--platform", "android"],
                                    capture_output=True, text=True, timeout=60)
            _, findings = guard_result(output.stdout, output.returncode, "android")
            self.assertIn("ios=0 android=1", output.stdout)
            self.assertFalse(any(finding["id"] == "BOTH-SUBSCRIPTION-HARD-CANCEL" for finding in findings))

    def test_real_high_findings_block_but_regulatory_deadlines_do_not(self):
        coverage = "Coverage. complete ios=1 android=0 web=0"
        deadline = "[HIGH] in 20 days. A deadline notice."
        clean = "\n".join((deadline, "Summary. critical=0 high=0 medium=0", coverage))
        self.assertEqual(guard_result(clean, 0, "ios"), ("pass", []))
        self.assertEqual(guard_result(clean, 0, "android"), ("not_checked", []))
        report = "\n".join(("  [HIGH]     APPLE-EXAMPLE  App finding", deadline,
                            "Summary. critical=0 high=1 medium=0", coverage))
        state, findings = guard_result(report, 0, "ios")
        self.assertEqual(state, "blocked")
        self.assertEqual([item["id"] for item in findings], ["APPLE-EXAMPLE"])

    def test_ios_deep_link_finding_names_the_app_configuration(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "create_app.dart").write_text("const scheme = '<key>CFBundleURLSchemes</key>';")
            info = root / "Info.plist"
            guard = ROOT / "agent-os/hooks/launchtower-guard.sh"
            for config, expected in (({}, False), ({"CFBundleURLTypes": [{"CFBundleURLSchemes": ["acme"]}]}, True)):
                info.write_bytes(plistlib.dumps(config))
                report = subprocess.run(["bash", str(guard), str(root), "--platform", "ios"],
                                        capture_output=True, text=True, timeout=60).stdout
                self.assertEqual("BOTH-UNSAFE-DEEPLINK" in report, expected)
                if expected:
                    self.assertRegex(report, r"Info\.plist:\d+")
                    self.assertNotIn("create_app.dart", report)

    def test_android_deep_link_checks_inbound_filters_not_package_queries(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "android/app/src/main/AndroidManifest.xml"
            path.parent.mkdir(parents=True)
            query = """<queries><intent>
                <action android:name="android.intent.action.VIEW" />
                <data android:scheme="custom" />
                <data android:scheme="https" />
                </intent></queries>"""
            receiver = """<activity android:name=".Main" android:exported="true"><intent-filter>
                <action android:name="android.intent.action.VIEW" />
                <category android:name="android.intent.category.BROWSABLE" />
                <data android:scheme="custom" />
                </intent-filter></activity>"""
            template = """<manifest xmlns:android="http://schemas.android.com/apk/res/android">
                <application>{}</application>""" + query + "</manifest>"
            guard = ROOT / "agent-os/hooks/launchtower-guard.sh"
            for activity, expected in (("", False), (receiver, True)):
                path.write_text(template.format(activity))
                report = subprocess.run(["bash", str(guard), str(root), "--platform", "android"],
                                        capture_output=True, text=True, timeout=60).stdout
                self.assertEqual("BOTH-UNSAFE-DEEPLINK" in report, expected)

    def test_aab_effective_sdk_and_debuggability(self):
        manifest = """<manifest xmlns:android="http://schemas.android.com/apk/res/android"
            package="org.example.app" android:versionName="1.0.0" android:versionCode="3">
            <uses-sdk android:targetSdkVersion="{sdk}" />
            <application android:debuggable="{debug}" />
        </manifest>"""
        identity = android_identity(manifest.format(sdk="36", debug="false"))
        self.assertEqual(identity, ("org.example.app", "1.0.0", "3", "36"))
        with self.assertRaisesRegex(ValueError, "API 36"):
            android_identity(manifest.format(sdk="35", debug="false"))
        with self.assertRaisesRegex(ValueError, "デバッグ"):
            android_identity(manifest.format(sdk="36", debug="true"))
        with self.assertRaisesRegex(ValueError, "対象SDK"):
            android_identity(manifest.format(sdk="VanillaIceCream", debug="false"))

    def test_release_sdk_runs_versioned_rules_and_preserves_resolved_source_risks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            app = root / "app"
            manifest = app / "src/main/AndroidManifest.xml"
            manifest.parent.mkdir(parents=True)
            manifest.write_text('<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
                                '<uses-permission android:name="android.permission.READ_CONTACTS"/>'
                                '<application/></manifest>')
            gradle = app / "build.gradle.kts"
            gradle.write_text('plugins { id("com.android.application") }\n'
                              'android { defaultConfig { targetSdk = versions.phone } }\n')
            command = ["bash", str(ROOT / "agent-os/hooks/launchtower-guard.sh"), str(root), "--platform", "android"]
            def scan(*args, override=False):
                env = {**os.environ, "APP_STORE_GUARD_OK": "1" if override else "0"}
                return subprocess.run([*command, *args], capture_output=True, text=True, timeout=60, env=env)

            static = scan()
            self.assertIn("Coverage. incomplete", static.stdout)
            self.assertNotIn("GOOGLE-CONTACTS-PICKER-REQUIRED", static.stdout)

            artifact = scan("--android-artifact-sdk", "37")
            self.assertIn("Coverage. complete", artifact.stdout)
            self.assertIn("GOOGLE-TARGET-API-UNCHECKED", artifact.stdout)
            self.assertIn("GOOGLE-CONTACTS-PICKER-REQUIRED", artifact.stdout)

            gradle.write_text('plugins { id("com.android.application") }\n'
                              'android { defaultConfig { targetSdk = 35 } }\n')
            old_source = scan("--android-artifact-sdk", "37", override=True)
            self.assertEqual(old_source.returncode, 2, old_source.stdout)
            self.assertIn("GOOGLE-TARGET-API", old_source.stdout)
            self.assertIn("targetSdk is 35", old_source.stdout)
            self.assertEqual(scan("--android-artifact-sdk", "unresolved").returncode, 1)

            manifest.write_text("<manifest")
            broken = scan("--android-artifact-sdk", "37")
            self.assertIn("Coverage. incomplete", broken.stdout)
            self.assertIn("Android permission declarations could not be parsed", broken.stdout)

    def test_delivery_uses_only_identity_verified_android_sdk(self):
        with self.workspace() as (folder, db):
            profile = {"repo": str(folder), "targets": {"android": {
                "platform": "android", "bundle": "org.example.app", "locales": ["ja"],
            }}}
            release = {"id": "fixture", "platform": "android", "version": "1", "build": "2", "track": "internal"}
            save_config(db, "releases", release)
            verified = {"name": "artifact", "state": "pass", "format": ".aab", "sdk": "37", "sha256": "a" * 64}
            report = b"Summary. critical=0 high=0 medium=0\nCoverage. complete ios=0 android=1 web=0"
            for artifact, expected in ((verified, True), ({"name": "artifact", "state": "blocked"}, False)):
                with self.subTest(state=artifact["state"]):
                    fingerprints = contexts(profile, profile["targets"]["android"], release, "src", [], artifact)
                    with patch("launchtower.snapshot", return_value=({"checks": [artifact]}, fingerprints)), \
                         patch("launchtower.run", return_value=Mock(stdout=report, returncode=0)) as runner:
                        audit(db, profile, release)
                    command = runner.call_args.args[0]
                    self.assertEqual("--android-artifact-sdk" in command, expected)
                    if expected:
                        self.assertEqual(command[-2:], ["--android-artifact-sdk", "37"])
                    row = db.execute("SELECT data FROM evidence WHERE name='source' AND digest=?",
                                     (fingerprints["source"],)).fetchone()
                    proof = json.loads(row["data"]).get("android_target")
                    self.assertEqual(proof, {"sdk": "37", "artifact_sha256": "a" * 64} if expected else None)
            other = contexts(profile, profile["targets"]["android"], release, "src", [], {**verified, "sha256": "b" * 64})
            original = contexts(profile, profile["targets"]["android"], release, "src", [], verified)
            self.assertNotEqual(original["source"], other["source"])

    def test_source_audit_runs_the_guard_without_waivers_or_an_override(self):
        with self.workspace() as (folder, db):
            profile = {"repo": str(folder), "targets": {"android": {
                "platform": "android", "bundle": "org.example.app", "locales": ["ja"],
            }}}
            release = {"id": "fixture", "platform": "android", "version": "1", "build": "2", "track": "internal"}
            save_config(db, "releases", release)
            artifact = {"name": "artifact", "state": "blocked"}
            report = b"Summary. critical=0 high=0 medium=0\nCoverage. complete ios=0 android=1 web=0"
            fingerprints = contexts(profile, profile["targets"]["android"], release, "src", [], artifact)
            held = {"LAUNCHTOWER_WAIVERS": str(folder / "waivers.json"), "APP_STORE_GUARD_OK": "1"}
            with patch.dict(os.environ, held), \
                 patch("launchtower.snapshot", return_value=({"checks": [artifact]}, fingerprints)), \
                 patch("launchtower.run", return_value=Mock(stdout=report, returncode=0)) as runner:
                audit(db, profile, release)
            env = runner.call_args.kwargs["env"]
            self.assertNotIn("LAUNCHTOWER_WAIVERS", env)
            self.assertNotIn("APP_STORE_GUARD_OK", env)

    def test_packaged_privacy_checks_and_reconciles_only_exact_source_finding(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            app = root / "Payload/Fixture.app"
            resource = "plugin.bundle/PrivacyInfo.xcprivacy"
            packaged = app / resource
            packaged.parent.mkdir(parents=True)
            original = {"NSPrivacyAccessedAPITypes": [], "NSPrivacyTracking": False}
            packaged.write_bytes(plistlib.dumps(original))
            with self.assertRaisesRegex(ValueError, "APPLE-MANIFEST-API-TYPES-EMPTY"):
                packaged_privacy_manifests(app)
            packaged.write_bytes(plistlib.dumps({"NSPrivacyTracking": False}, fmt=plistlib.FMT_BINARY))

            source = root / "plugin/PrivacyInfo.xcprivacy"
            source.parent.mkdir()
            source.write_bytes(plistlib.dumps(original))
            target = {"platform": "ios", "bundle": "org.example.app", "locales": ["ja"],
                      "privacy_manifest_sources": {"plugin/PrivacyInfo.xcprivacy": resource}}
            artifact = {"state": "pass", "format": ".ipa", "sha256": "sha-one",
                        "privacy_manifests": packaged_privacy_manifests(app)}
            corrections = privacy_corrections(root, target, artifact)
            self.assertEqual(corrections[str(source)]["packaged_manifest"], resource)
            coverage = "Coverage. complete ios=1 android=0 web=0"
            finding = f"  [CRITICAL] APPLE-MANIFEST-API-TYPES-EMPTY  {source}: NSPrivacyAccessedAPITypes is an empty array."
            report = "\n".join((finding, "Summary. critical=1 high=0 medium=0", coverage))
            state, findings = guard_result(report, 2, "ios", corrections)
            self.assertEqual(state, "pass")
            self.assertEqual(findings[0]["resolution"]["artifact_sha256"], "sha-one")
            self.assertEqual(guard_result(report, 2, "ios")[0], "blocked")
            more_findings = "\n".join((finding, "  [HIGH] APPLE-EXAMPLE  Other issue",
                                       "Summary. critical=1 high=1 medium=0", coverage))
            self.assertEqual(guard_result(more_findings, 2, "ios", corrections)[0], "blocked")
            self.assertEqual(guard_result(report, 1, "ios", corrections)[0], "blocked")
            self.assertEqual(privacy_corrections(root, target, {**artifact, "format": ".xcarchive"}), {})
            self.assertEqual(privacy_corrections(root, target, {**artifact, "state": "blocked"}), {})
            self.assertEqual(privacy_corrections(root, target, {**artifact, "privacy_manifests": {}}), {})
            self.assertEqual(privacy_corrections(root, target, {**artifact, "privacy_manifests": {resource: "different"}}), {})

            release = {"version": "1.0.0", "build": "3", "track": "production"}
            before = contexts({"repo": str(root)}, target, release, "src", [], artifact)
            after = contexts({"repo": str(root)}, target, release, "src", [], {**artifact, "sha256": "sha-two"})
            self.assertNotEqual(before["source"], after["source"])

    def test_source_status_counts_unresolved_findings_from_current_saved_evidence(self):
        with self.workspace() as (folder, db):
            target = {"platform": "ios", "bundle": "org.example.app", "locales": ["ja"],
                      "privacy_manifest_sources": {"plugin/PrivacyInfo.xcprivacy": "plugin.bundle/PrivacyInfo.xcprivacy"}}
            profile = {"name": "Fixture", "repo": str(folder), "targets": {"ios": target}}
            release = {"id": "fixture", "platform": "ios", "version": "1", "build": "2", "track": "production"}
            save_config(db, "releases", release)
            artifact = {"name": "artifact", "state": "pass", "sha256": "a" * 64}
            keys = contexts(profile, target, release, "src", [], artifact)
            data = {
                "message": "Summary. critical=1 high=1 medium=1",
                "findings": [
                    {"severity": "critical", "resolution": {"artifact_sha256": artifact["sha256"]}},
                    {"severity": "high"},
                    {"severity": "medium"},
                ],
            }
            record(db, release, "source", keys["source"], "blocked", data)

            def source_check():
                state, _ = snapshot(db, profile, release)
                return next(item for item in state["checks"] if item["name"] == "source")

            with patch("launchtower.git_source", return_value="src"), \
                 patch("launchtower.declaration_source", return_value="src"), \
                 patch("launchtower.inspect_images", return_value=([], [])), \
                 patch("launchtower.artifact_status", return_value=artifact):
                check = source_check()
                self.assertEqual(check["state"], "blocked")
                self.assertEqual(check["finding_counts"], {
                    "unresolved": {"critical": 0, "high": 1, "medium": 1}, "resolved": 1,
                })
                self.assertEqual(check["message"], data["message"])
                self.assertEqual(check["findings"], data["findings"])

                record(db, release, "source", keys["source"], "not_checked", {**data, "findings": []})
                self.assertNotIn("finding_counts", source_check())

                artifact["sha256"] = "b" * 64
                check = source_check()
                self.assertEqual(check["state"], "stale")
                self.assertNotIn("finding_counts", check)

    def test_ci_report_must_be_for_the_signed_artifact(self):
        with self.workspace() as (folder, db):
            release = {"id": "fixture"}
            save_config(db, "releases", release)
            receipt = folder / "qa.json"
            receipt.write_text(json.dumps({"artifact_sha256": "wrong", "suite": "smoke", "run": "CI 123", "outcome": "pass"}))
            state = {"checks": [{"name": "artifact", "state": "pass", "sha256": "expected"}]}
            with patch("launchtower.snapshot", return_value=(state, {"qa": "qa-context"})):
                with self.assertRaisesRegex(ValueError, "一致しません"):
                    import_qa(db, {}, release, receipt)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM evidence").fetchone()[0], 0)
                receipt.write_text(receipt.read_text().replace("wrong", "expected"))
                import_qa(db, {}, release, receipt)
                result = db.execute("SELECT state,digest,data FROM evidence").fetchone()
                self.assertEqual((result["state"], result["digest"]), ("pass", "qa-context"))
                self.assertEqual(json.loads(result["data"])["kind"], "ci")

    def test_apple_refuses_draft_with_another_version(self):
        client = Mock()
        client.elements.side_effect = [
            [{"id": "draft", "attributes": {"state": "READY_FOR_REVIEW", "platform": "IOS"}}],
            [{"relationships": {"appStoreVersion": {"data": {"id": "wrong", "type": "appStoreVersions"}}}}],
        ]
        apple = Apple.__new__(Apple)
        apple.app, apple.client = "app", client
        with self.assertRaisesRegex(StoreError, "版が一致しません"):
            apple.review_draft({"platform": "IOS", "version_id": "correct"})
        client.request.assert_not_called()

    def test_apple_review_contact_updates_only_changed_contact_fields(self):
        contact = {
            "contactFirstName": "Test",
            "contactLastName": "Person",
            "contactPhone": "+15005550006",
            "contactEmail": "tester@example.invalid",
        }
        apple = Apple.__new__(Apple)
        apple.client = Mock()
        apple.status = Mock(return_value={
            "state": "PREPARE_FOR_SUBMISSION", "build": "108", "build_state": "VALID", "version_id": "version",
        })
        previous = {"id": "detail", "attributes": {**contact, "contactEmail": "old@example.invalid", "notes": "Keep"}}
        actual = {"id": "detail", "attributes": contact}
        apple.client.request.side_effect = [{"data": previous}, {}, {"data": actual}, {"data": actual}]
        release = {"version": "1.0.12", "build": "108"}
        verified = {"state": "review_contact_verified"}
        self.assertEqual(apple.sync_review_contact(release, contact), verified)
        self.assertEqual(apple.sync_review_contact(release, contact), verified)
        patch = apple.client.request.call_args_list[1]
        self.assertEqual(patch.args, (
            "/v1/appStoreReviewDetails/detail", "PATCH", {
                "data": {"type": "appStoreReviewDetails", "id": "detail",
                         "attributes": {"contactEmail": contact["contactEmail"]}},
            },
        ))
        self.assertEqual(apple.client.request.call_count, 4)

        apple.client.reset_mock()
        apple.status.return_value["build"] = "109"
        with self.assertRaisesRegex(StoreError, "対象版"):
            apple.sync_review_contact(release, contact)
        apple.client.request.assert_not_called()

    def test_apple_review_notes_are_written_once_and_read_back(self):
        apple = Apple.__new__(Apple)
        apple.client = Mock()
        apple.status = Mock(return_value={
            "state": "PREPARE_FOR_SUBMISSION", "build": "111", "build_state": "VALID", "version_id": "version",
        })
        release = {"version": "1.0.12", "build": "111"}
        notes = "Purpose: read local PDFs.\nNo sign-in is required."
        stale = {"id": "detail", "attributes": {"notes": "old"}}
        current = {"id": "detail", "attributes": {"notes": notes}}
        verified = {"state": "review_notes_verified"}
        apple.client.request.side_effect = [{"data": stale}, {}, {"data": current}, {"data": current}]
        self.assertEqual(apple.sync_review_notes(release, notes), verified)
        self.assertEqual(apple.sync_review_notes(release, notes), verified)
        sent = apple.client.request.call_args_list[1]
        self.assertEqual(sent.args, ("/v1/appStoreReviewDetails/detail", "PATCH", {
            "data": {"type": "appStoreReviewDetails", "id": "detail", "attributes": {"notes": notes}}}))
        self.assertEqual(apple.client.request.call_count, 4)

        apple.client.reset_mock()
        apple.client.request.side_effect = [{"data": None}, {}, {"data": {"id": "new", "attributes": {"notes": "other"}}}]
        with self.assertRaisesRegex(StoreError, "審査メモが一致しません"):
            apple.sync_review_notes(release, notes)
        created = apple.client.request.call_args_list[1]
        self.assertEqual(created.args[:2], ("/v1/appStoreReviewDetails", "POST"))
        self.assertEqual(created.args[2]["data"]["relationships"]["appStoreVersion"],
                         {"data": {"type": "appStoreVersions", "id": "version"}})

        apple.client.reset_mock()
        apple.status.return_value["state"] = "WAITING_FOR_REVIEW"
        with self.assertRaisesRegex(StoreError, "下書き"):
            apple.sync_review_notes(release, notes)
        apple.client.request.assert_not_called()

    def test_apple_age_rating_sends_only_changed_answers_and_reads_them_back(self):
        apple = Apple.__new__(Apple)
        apple.app = "app"
        apple.client = Mock()
        apple.status = Mock(return_value={"state": "PREPARE_FOR_SUBMISSION", "version_id": "version"})
        answers = {"gambling": False, "contests": "NONE", "unrestrictedWebAccess": True}
        before = {"id": "rating", "attributes": {"gambling": False, "contests": "FREQUENT", "unrestrictedWebAccess": True}}
        after = {"id": "rating", "attributes": answers}
        apple.client.elements.return_value = iter([
            {"id": "old", "attributes": {"state": "READY_FOR_DISTRIBUTION"}},
            {"id": "info", "attributes": {"state": "PREPARE_FOR_SUBMISSION"}}])
        apple.client.request.side_effect = [{"data": before}, {}, {"data": after}]
        result = apple.sync_age_rating({"version": "1.0.12"}, answers)
        self.assertEqual(result, {"state": "age_rating_verified", "changed": ["contests"]})
        calls = apple.client.request.call_args_list
        self.assertEqual(calls[0].args, ("/v1/appInfos/info/ageRatingDeclaration",))
        self.assertEqual(calls[1].args, ("/v1/ageRatingDeclarations/rating", "PATCH", {
            "data": {"type": "ageRatingDeclarations", "id": "rating", "attributes": {"contests": "NONE"}}}))

        apple.client.reset_mock()
        apple.client.elements.return_value = iter([{"id": "info", "attributes": {"state": "PREPARE_FOR_SUBMISSION"}}])
        apple.client.request.side_effect = [{"data": after}]
        self.assertEqual(apple.sync_age_rating({"version": "1.0.12"}, answers), {"state": "age_rating_verified"})
        self.assertEqual(apple.client.request.call_count, 1)

        apple.client.reset_mock()
        apple.client.elements.return_value = iter([{"id": "info", "attributes": {"state": "PREPARE_FOR_SUBMISSION"}}])
        apple.client.request.side_effect = [{"data": before}, {}, {"data": before}]
        with self.assertRaisesRegex(StoreError, "年齢制限の回答が一致しません"):
            apple.sync_age_rating({"version": "1.0.12"}, answers)

        apple.client.reset_mock()
        apple.status.return_value = {"state": "WAITING_FOR_REVIEW"}
        with self.assertRaisesRegex(StoreError, "下書き"):
            apple.sync_age_rating({"version": "1.0.12"}, answers)
        apple.client.request.assert_not_called()

    def apple_with_status(self, **status):
        apple = Apple.__new__(Apple)
        apple.app = "app"
        apple.client = Mock()
        apple.status = Mock(return_value=status)
        return apple

    def test_apple_creates_a_missing_version_with_the_release_method(self):
        apple = self.apple_with_status(state="registration_required", platform="IOS")
        release = {"version": "1.0.12", "publication": "automatic"}
        apple.status.side_effect = [{"state": "registration_required", "platform": "IOS"},
                                    {"state": "PREPARE_FOR_SUBMISSION", "release_type": "AFTER_APPROVAL"}]
        self.assertEqual(apple.create_version(release), {"state": "version_created"})
        sent = apple.client.request.call_args
        self.assertEqual(sent.args[:2], ("/v1/appStoreVersions", "POST"))
        data = sent.args[2]["data"]
        self.assertEqual(data["attributes"], {"platform": "IOS", "versionString": "1.0.12", "releaseType": "AFTER_APPROVAL"})
        self.assertEqual(data["relationships"]["app"], {"data": {"type": "apps", "id": "app"}})

        apple.client.reset_mock()
        apple.status.side_effect = None
        apple.status.return_value = {"state": "PREPARE_FOR_SUBMISSION", "version_id": "existing"}
        self.assertEqual(apple.create_version(release), {"state": "version_verified"})
        apple.client.request.assert_not_called()

        apple.status.return_value = {"state": "registration_required", "platform": "IOS"}
        with self.assertRaisesRegex(StoreError, "公開方式"):
            apple.create_version({"version": "1.0.12"})
        apple.client.request.assert_not_called()
        apple.status.side_effect = [{"state": "registration_required", "platform": "IOS"},
                                    {"state": "PREPARE_FOR_SUBMISSION", "release_type": "MANUAL"}]
        with self.assertRaisesRegex(StoreError, "読み戻した版"):
            apple.create_version(release)

    def test_apple_version_terms_patch_only_what_differs(self):
        apple = self.apple_with_status(state="PREPARE_FOR_SUBMISSION", version_id="version")
        release = {"publication": "manual"}
        wrong = {"data": {"attributes": {"releaseType": "AFTER_APPROVAL", "copyright": "old"}}}
        right = {"data": {"attributes": {"releaseType": "MANUAL", "copyright": "2026 Fixture"}}}
        apple.client.request.side_effect = [wrong, {}, right]
        self.assertEqual(apple.sync_version_terms(release, "2026 Fixture"),
                         {"state": "version_terms_verified", "changed": ["copyright", "releaseType"]})
        self.assertEqual(apple.client.request.call_args_list[1].args, ("/v1/appStoreVersions/version", "PATCH", {
            "data": {"type": "appStoreVersions", "id": "version",
                     "attributes": {"releaseType": "MANUAL", "copyright": "2026 Fixture"}}}))
        apple.client.reset_mock()
        apple.client.request.side_effect = [right]
        self.assertEqual(apple.sync_version_terms(release, "2026 Fixture"), {"state": "version_terms_verified"})
        self.assertEqual(apple.client.request.call_count, 1)
        apple.client.reset_mock()
        apple.client.request.side_effect = [wrong, {}, wrong]
        with self.assertRaisesRegex(StoreError, "一致しません"):
            apple.sync_version_terms(release)
        apple.status.return_value = {"state": "WAITING_FOR_REVIEW"}
        apple.client.reset_mock()
        with self.assertRaisesRegex(StoreError, "下書き"):
            apple.sync_version_terms(release)
        apple.client.request.assert_not_called()

    def test_apple_free_price_is_written_only_when_nothing_is_priced(self):
        def schedule(base="JPN"):
            return {"data": {"id": "schedule", "relationships": {"baseTerritory": {"data": {"type": "territories", "id": base}}}}}

        def page(amount):
            return iter([{"data": [{"relationships": {"appPricePoint": {"data": {"type": "appPricePoints", "id": "p"}}}}],
                          "included": [{"type": "appPricePoints", "id": "p", "attributes": {"customerPrice": amount}}]}])

        free = {"price": "free"}
        apple = self.apple_with_status(state="PREPARE_FOR_SUBMISSION")
        apple.client.request.side_effect = [schedule()]
        apple.client.pages.side_effect = lambda *args, **kwargs: page("0.0")
        self.assertEqual(apple.sync_free_price(free), {"state": "price_verified"})
        self.assertEqual(apple.client.request.call_count, 1)

        apple.client.reset_mock()
        apple.client.request.side_effect = [schedule()]
        apple.client.pages.side_effect = lambda *args, **kwargs: page("400")
        with self.assertRaisesRegex(StoreError, "無料ではありません"):
            apple.sync_free_price(free)
        self.assertEqual(apple.client.request.call_count, 1)

        apple.client.reset_mock()
        apple.client.request.side_effect = [StoreError("missing", status=404), {}, schedule("USA")]
        apple.client.pages.side_effect = lambda *args, **kwargs: page("0.0")
        apple.client.elements.return_value = iter([{"id": "paid", "attributes": {"customerPrice": "1.5"}},
                                                  {"id": "zero", "attributes": {"customerPrice": "0.0"}}])
        self.assertEqual(apple.sync_free_price(free, "USA"), {"state": "price_verified", "base_territory": "USA"})
        sent = apple.client.request.call_args_list[1]
        self.assertEqual(sent.args[:2], ("/v1/appPriceSchedules", "POST"))
        body = sent.args[2]
        self.assertEqual(body["data"]["relationships"]["baseTerritory"], {"data": {"type": "territories", "id": "USA"}})
        self.assertEqual(body["included"][0]["relationships"]["appPricePoint"], {"data": {"type": "appPricePoints", "id": "zero"}})
        self.assertEqual(body["data"]["relationships"]["manualPrices"]["data"][0]["id"], body["included"][0]["id"])

        apple.client.reset_mock()
        apple.client.request.side_effect = [StoreError("missing", status=404)]
        with self.assertRaisesRegex(StoreError, "baseTerritory"):
            apple.sync_free_price(free)
        apple.client.reset_mock()
        with self.assertRaisesRegex(StoreError, "無料以外"):
            apple.sync_free_price({"price": "JPY 400"})
        apple.client.request.assert_not_called()
        apple.client.reset_mock()
        apple.client.request.side_effect = [StoreError("missing", status=404), {}, schedule("USA")]
        apple.client.pages.side_effect = lambda *args, **kwargs: page("2.0")
        apple.client.elements.return_value = iter([{"id": "zero", "attributes": {"customerPrice": "0.0"}}])
        with self.assertRaisesRegex(StoreError, "無料になっていません"):
            apple.sync_free_price(free, "USA")
        apple.client.reset_mock()
        apple.client.request.side_effect = [StoreError("forbidden", status=403)]
        with self.assertRaisesRegex(StoreError, "forbidden"):
            apple.sync_free_price(free, "USA")

    def test_declarations_accept_an_optional_base_territory_and_copyright(self):
        with tempfile.TemporaryDirectory() as folder:
            release, path = {"metadata": folder}, Path(folder) / "apple_declarations.json"
            base = {"ageRating": {"gambling": False}, "usesNonExemptEncryption": False}
            path.write_text(json.dumps({**base, "baseTerritory": "JPN", "copyright": " 2026 Fixture "}))
            self.assertEqual(apple_declarations_from_pack(release),
                             {**base, "baseTerritory": "JPN", "copyright": "2026 Fixture"})
            for bad in ({"baseTerritory": "JP"}, {"baseTerritory": 1}, {"copyright": " "}, {"copyright": "x" * 201}):
                path.write_text(json.dumps({**base, **bad}))
                with self.assertRaises(StoreError):
                    apple_declarations_from_pack(release)

    def test_apple_terms_follow_the_release_decisions(self):
        with tempfile.TemporaryDirectory() as folder:
            adapter = Mock()
            adapter.sync_version_terms.return_value = {"state": "version_terms_verified"}
            adapter.sync_free_price.return_value = {"state": "price_verified"}
            self.assertEqual(["version_terms", "price"],
                             [item["item"] for item in sync_apple_terms(adapter, {"publication": "manual"})["skipped"]])
            release = {"metadata": folder, "publication": "manual", "price": "Free"}
            self.assertEqual(sync_apple_terms(adapter, release),
                             {"version_terms": "version_terms_verified", "price": "price_verified"})
            adapter.sync_version_terms.assert_called_with(release, None)
            # A free app without a chosen base territory is not stopped: there is no price to convert.
            adapter.sync_free_price.assert_called_with(release, "USA")
            Path(folder, "apple_declarations.json").write_text(json.dumps({
                "ageRating": {"gambling": False}, "usesNonExemptEncryption": False,
                "baseTerritory": "JPN", "copyright": "2026 Fixture"}))
            sync_apple_terms(adapter, release)
            adapter.sync_version_terms.assert_called_with(release, "2026 Fixture")
            adapter.sync_free_price.assert_called_with(release, "JPN")
            adapter.reset_mock()
            adapter.sync_paid_price.return_value = {"state": "price_verified"}
            paid = {"metadata": folder, "price": "JPY 400"}
            self.assertEqual("price_verified", sync_apple_terms(adapter, paid)["price"])
            adapter.sync_paid_price.assert_called_with(paid, "JPN")
            adapter.sync_paid_price.side_effect = StoreError("公式画面で確認してください。")
            left = sync_apple_terms(adapter, paid)
            self.assertEqual(["version_terms", "price"], [item["item"] for item in left["skipped"]])
            self.assertIn("公式画面", left["skipped"][1]["reason"])
            Path(folder, "apple_declarations.json").unlink()
            adapter.reset_mock()
            self.assertIn("基準の国", sync_apple_terms(adapter, paid)["skipped"][1]["reason"])
            adapter.sync_paid_price.assert_not_called()
            adapter.sync_free_price.assert_not_called()
            adapter.sync_version_terms.assert_not_called()

    def test_apple_export_compliance_automates_only_the_no_encryption_answer(self):
        apple = Apple.__new__(Apple)
        apple.client = Mock()
        apple.status = Mock(return_value={"build": "111", "build_state": "VALID", "build_id": "build"})
        release = {"build": "111"}
        with self.assertRaisesRegex(StoreError, "書類"):
            apple.sync_build_encryption(release, True)
        apple.client.request.assert_not_called()
        unanswered = {"data": {"attributes": {"usesNonExemptEncryption": None}}}
        answered = {"data": {"attributes": {"usesNonExemptEncryption": False}}}
        apple.client.request.side_effect = [unanswered, {}, answered]
        self.assertEqual(apple.sync_build_encryption(release, False), {"state": "export_compliance_verified"})
        self.assertEqual(apple.client.request.call_args_list[1].args, ("/v1/builds/build", "PATCH", {
            "data": {"type": "builds", "id": "build", "attributes": {"usesNonExemptEncryption": False}}}))
        apple.client.reset_mock()
        apple.client.request.side_effect = [answered]
        apple.sync_build_encryption(release, False)
        self.assertEqual(apple.client.request.call_count, 1)
        apple.client.reset_mock()
        apple.client.request.side_effect = [unanswered, {}, unanswered]
        with self.assertRaisesRegex(StoreError, "輸出コンプライアンス"):
            apple.sync_build_encryption(release, False)
        apple.status.return_value["build"] = "110"
        with self.assertRaisesRegex(StoreError, "ビルド"):
            apple.sync_build_encryption(release, False)

    def test_apple_declarations_are_validated_before_use(self):
        with tempfile.TemporaryDirectory() as folder:
            release, path = {"metadata": folder}, Path(folder) / "apple_declarations.json"
            with self.assertRaisesRegex(StoreError, "apple_declarations.json"):
                apple_declarations_from_pack(release)
            for bad in ("{", "[]", json.dumps({"ageRating": {}, "usesNonExemptEncryption": False}),
                        json.dumps({"ageRating": {"bad key": "NONE"}, "usesNonExemptEncryption": False}),
                        json.dumps({"ageRating": {"gambling": False}, "usesNonExemptEncryption": "no"})):
                path.write_text(bad)
                with self.assertRaises(StoreError):
                    apple_declarations_from_pack(release)
            good = {"ageRating": {"gambling": False, "contests": "NONE"}, "usesNonExemptEncryption": False}
            path.write_text(json.dumps(good))
            self.assertEqual(apple_declarations_from_pack(release), good)

    def test_review_notes_are_taken_from_the_listing_pack(self):
        with tempfile.TemporaryDirectory() as folder:
            release = {"metadata": folder}
            with self.assertRaisesRegex(StoreError, "review_information/notes.txt"):
                review_notes_from_pack(release)
            (Path(folder) / "review_information").mkdir()
            (Path(folder) / "review_information" / "notes.txt").write_text("  \n")
            with self.assertRaisesRegex(StoreError, "空"):
                review_notes_from_pack(release)
            (Path(folder) / "review_information" / "notes.txt").write_text("x" * 4001)
            with self.assertRaisesRegex(StoreError, "4000"):
                review_notes_from_pack(release)
            (Path(folder) / "review_information" / "notes.txt").write_text("\nUse the sample catalog.\n")
            self.assertEqual(review_notes_from_pack(release), "Use the sample catalog.")

    def test_review_contact_preflight_keeps_values_out_of_errors(self):
        with patch.dict(os.environ, {
            "LAUNCHTOWER_REVIEW_CONTACT_FIRST_NAME": "Test",
            "LAUNCHTOWER_REVIEW_CONTACT_LAST_NAME": "Person",
            "LAUNCHTOWER_REVIEW_CONTACT_PHONE": "private-invalid-phone",
            "LAUNCHTOWER_REVIEW_CONTACT_EMAIL": "tester@example.invalid",
        }, clear=True):
            with self.assertRaises(StoreError) as failure:
                review_contact_from_env()
            self.assertNotIn("private-invalid-phone", str(failure.exception))
            os.environ["LAUNCHTOWER_REVIEW_CONTACT_PHONE"] = "+15005550006"
            self.assertEqual(review_contact_from_env()["contactPhone"], "+15005550006")

    def test_review_signin_is_read_from_the_environment_and_never_echoed(self):
        names = ("LAUNCHTOWER_REVIEW_SIGNIN_NAME", "LAUNCHTOWER_REVIEW_SIGNIN_PASSWORD")
        for name, password in (("", "dummy-pass"), ("reviewer@example.com", ""), ("op://vault/item/name", "dummy-pass"),
                               ("reviewer@example.com", "dummy\npass")):
            with self.subTest(name=name), patch.dict(os.environ, dict(zip(names, (name, password))), clear=True):
                with self.assertRaises(StoreError) as failure:
                    review_signin_from_env()
                for value in (name, password):
                    if value:
                        self.assertNotIn(value, str(failure.exception))
        with patch.dict(os.environ, dict(zip(names, ("reviewer@example.com", "dummy-pass"))), clear=True):
            self.assertEqual(review_signin_from_env(),
                             {"demoAccountName": "reviewer@example.com", "demoAccountPassword": "dummy-pass"})

    def test_apple_review_signin_reads_back_the_name_and_never_requests_the_password(self):
        apple = Apple.__new__(Apple)
        apple.client = Mock()
        apple.status = Mock(return_value={
            "state": "PREPARE_FOR_SUBMISSION", "build": "108", "build_state": "VALID", "version_id": "version",
        })
        release = {"version": "1.0.12", "build": "108"}
        signin = {"demoAccountName": "reviewer@example.com", "demoAccountPassword": "dummy-pass"}
        saved = {"id": "detail", "attributes": {"demoAccountRequired": True, "demoAccountName": signin["demoAccountName"]}}
        apple.client.request.side_effect = [
            {"data": {"id": "detail", "attributes": {"demoAccountRequired": False, "demoAccountName": None}}}, {},
            {"data": saved}]
        result = apple.sync_review_signin(release, True, signin)
        self.assertEqual(result, {"state": "review_signin_saved", "password": "sent_not_read_back"})
        self.assertNotIn("dummy-pass", json.dumps(result))
        read, write, readback = apple.client.request.call_args_list
        for call in (read, readback):
            self.assertEqual(call.kwargs["params"], {"fields[appStoreReviewDetails]": "demoAccountRequired,demoAccountName"})
        self.assertEqual(write.args[2]["data"]["attributes"], {"demoAccountRequired": True, **signin})

        apple.client.request.reset_mock()
        apple.client.request.side_effect = [{"data": saved}, {}, {"data": {"id": "detail", "attributes": {
            "demoAccountRequired": False}}}]
        self.assertEqual(apple.sync_review_signin(release, False), {"state": "review_signin_not_required"})
        self.assertEqual(apple.client.request.call_args_list[1].args[2]["data"]["attributes"], {"demoAccountRequired": False})

        apple.client.request.reset_mock()
        apple.client.request.side_effect = [{"data": saved}, {}, {"data": {"id": "detail", "attributes": {
            "demoAccountRequired": True, "demoAccountName": "someone-else@example.com"}}}]
        with self.assertRaises(StoreError) as failure:
            apple.sync_review_signin(release, True, signin)
        self.assertNotIn("dummy-pass", str(failure.exception))

    def test_draft_saves_review_contact_and_signin_from_the_environment_or_names_what_is_missing(self):
        release, adapter = {"build": "108"}, Mock()
        adapter.sync_review_contact.return_value = {"state": "review_contact_verified"}
        adapter.sync_review_signin.side_effect = lambda release, required, signin=None: (
            {"state": "review_signin_saved", "password": "sent_not_read_back"} if required
            else {"state": "review_signin_not_required"})
        contact = {"LAUNCHTOWER_REVIEW_CONTACT_FIRST_NAME": "Test", "LAUNCHTOWER_REVIEW_CONTACT_LAST_NAME": "Person",
                   "LAUNCHTOWER_REVIEW_CONTACT_PHONE": "+15005550006", "LAUNCHTOWER_REVIEW_CONTACT_EMAIL": "tester@example.com"}
        signin = {"LAUNCHTOWER_REVIEW_SIGNIN_NAME": "reviewer@example.com", "LAUNCHTOWER_REVIEW_SIGNIN_PASSWORD": "dummy-pass"}
        with patch.dict(os.environ, {}, clear=True), patch("launchtower.review_access", return_value=True):
            left = sync_apple_review(adapter, release, {})
            self.assertEqual(["review_contact", "review_signin"], [item["item"] for item in left["skipped"]])
            self.assertIn("LAUNCHTOWER_REVIEW_CONTACT_EMAIL", left["skipped"][0]["reason"])
            self.assertIn("LAUNCHTOWER_REVIEW_SIGNIN_PASSWORD", left["skipped"][1]["reason"])
            adapter.assert_not_called()
        with patch.dict(os.environ, {}, clear=True), patch("launchtower.review_access", return_value=None):
            self.assertIn("未定", sync_apple_review(adapter, release, {})["skipped"][1]["reason"])
        with patch.dict(os.environ, {}, clear=True), patch("launchtower.review_access", return_value=False):
            result = sync_apple_review(adapter, release, {})
            self.assertEqual(result["review_signin"], "review_signin_not_required")
            adapter.sync_review_signin.assert_called_once_with(release, False)
        with patch.dict(os.environ, {**contact, **signin}, clear=True), patch("launchtower.review_access", return_value=True):
            result = sync_apple_review(adapter, release, {})
            self.assertEqual(result, {"review_contact": "review_contact_verified", "review_signin": "review_signin_saved",
                                      "review_signin_password": "sent_not_read_back"})
            for value in (*contact.values(), *signin.values()):
                self.assertNotIn(value, json.dumps(result))

    def apple_draft(self):
        apple = Apple.__new__(Apple)
        apple.app, apple.client = "123", Mock()
        apple.status = Mock(return_value={"state": "PREPARE_FOR_SUBMISSION", "build": "108", "build_state": "VALID",
                                          "version_id": "version", "platform": "IOS"})
        apple.editable_app_info = Mock(return_value={"id": "info"})
        return apple

    def test_apple_app_info_sends_only_changed_names_adds_a_new_language_and_reads_back(self):
        apple, release = self.apple_draft(), {"version": "1.0.12", "build": "108"}
        texts = {"ja": {"name": "かんたんタイマー", "subtitle": "すぐ計れる", "privacyPolicyUrl": "https://example.com/privacy"},
                 "en-US": {"name": "Simple Timer"}}
        before = [{"id": "loc-ja", "attributes": {"locale": "ja", "name": "かんたんタイマー", "subtitle": "古い",
                                                  "privacyPolicyUrl": "https://example.com/privacy"}}]
        after = [{"id": "loc-ja", "attributes": {"locale": "ja", **texts["ja"]}},
                 {"id": "loc-en", "attributes": {"locale": "en-US", "name": "Simple Timer"}}]
        apple.client.elements.side_effect = [iter(before), iter(after), iter(after)]
        self.assertEqual(apple.sync_app_info(release, texts), {"state": "app_info_verified", "changed": ["en-US", "ja"]})
        patch_call, post_call = apple.client.request.call_args_list
        self.assertEqual(patch_call.args, ("/v1/appInfoLocalizations/loc-ja", "PATCH", {"data": {
            "type": "appInfoLocalizations", "id": "loc-ja", "attributes": {"subtitle": "すぐ計れる"}}}))
        self.assertEqual(post_call.args[:2], ("/v1/appInfoLocalizations", "POST"))
        self.assertEqual(post_call.args[2]["data"]["attributes"], {"locale": "en-US", "name": "Simple Timer"})
        self.assertEqual(post_call.args[2]["data"]["relationships"], {"appInfo": {"data": {"type": "appInfos", "id": "info"}}})
        apple.client.request.reset_mock()
        self.assertEqual(apple.sync_app_info(release, texts), {"state": "app_info_verified"})
        apple.client.request.assert_not_called()
        apple.client.elements.side_effect = [iter(before)]
        with self.assertRaisesRegex(StoreError, "name.txt"):
            apple.sync_app_info(release, {"fr-FR": {"subtitle": "Rapide"}})
        apple.status.return_value["state"] = "WAITING_FOR_REVIEW"
        with self.assertRaisesRegex(StoreError, "下書き"):
            apple.sync_app_info(release, texts)

    def test_apple_categories_are_checked_against_the_stores_own_list_before_anything_is_sent(self):
        apple, release = self.apple_draft(), {"version": "1.0.12", "build": "108"}
        offered = [{"id": "PRODUCTIVITY"}, {"id": "UTILITIES"}]
        apple.client.elements.side_effect = lambda *args, **kwargs: iter(offered)
        with self.assertRaisesRegex(StoreError, "NOT_A_CATEGORY"):
            apple.sync_categories(release, "NOT_A_CATEGORY")
        with self.assertRaises(StoreError):
            apple.sync_categories(release, "UTILITIES", "UTILITIES")
        apple.client.request.assert_not_called()
        self.assertEqual(apple.client.elements.call_args.args[1]["filter[platforms]"], "IOS")
        apple.client.request.side_effect = [{"data": None}, {"data": {"id": "GAMES"}}, {},
                                            {"data": {"id": "PRODUCTIVITY"}}, {"data": {"id": "UTILITIES"}}]
        self.assertEqual(apple.sync_categories(release, "PRODUCTIVITY", "UTILITIES"),
                         {"state": "categories_verified", "changed": ["primaryCategory", "secondaryCategory"]})
        self.assertEqual(apple.client.request.call_args_list[2].args, ("/v1/appInfos/info", "PATCH", {"data": {
            "type": "appInfos", "id": "info", "relationships": {
                "primaryCategory": {"data": {"type": "appCategories", "id": "PRODUCTIVITY"}},
                "secondaryCategory": {"data": {"type": "appCategories", "id": "UTILITIES"}}}}}))
        apple.client.request.reset_mock()
        apple.client.request.side_effect = [{"data": {"id": "PRODUCTIVITY"}}]
        self.assertEqual(apple.sync_categories(release, "PRODUCTIVITY"), {"state": "categories_verified"})
        self.assertEqual(apple.client.request.call_count, 1)

    def test_apple_content_rights_answer_is_written_once_and_read_back(self):
        apple, release = self.apple_draft(), {"version": "1.0.12", "build": "108"}
        answer = lambda value: {"data": {"attributes": {"contentRightsDeclaration": value}}}
        apple.client.request.side_effect = [answer(None), {}, answer("DOES_NOT_USE_THIRD_PARTY_CONTENT")]
        self.assertEqual(apple.sync_content_rights(release, False),
                         {"state": "content_rights_verified", "changed": ["contentRightsDeclaration"]})
        self.assertEqual(apple.client.request.call_args_list[1].args, ("/v1/apps/123", "PATCH", {"data": {
            "type": "apps", "id": "123", "attributes": {"contentRightsDeclaration": "DOES_NOT_USE_THIRD_PARTY_CONTENT"}}}))
        apple.client.request.side_effect = [answer("USES_THIRD_PARTY_CONTENT")]
        self.assertEqual(apple.sync_content_rights(release, True), {"state": "content_rights_verified"})
        apple.client.request.side_effect = [answer(None), {}, answer(None)]
        with self.assertRaisesRegex(StoreError, "一致しません"):
            apple.sync_content_rights(release, True)

    def test_draft_saves_app_info_categories_rights_and_copyright_or_names_what_is_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            release, adapter = {"metadata": folder, "publication": "manual", "price": "free"}, Mock()
            for name in ("sync_app_info", "sync_categories", "sync_content_rights", "sync_version_terms", "sync_free_price"):
                getattr(adapter, name).return_value = {"state": name}
            target = {"locales": ["ja", "en-US"]}
            with patch("launchtower.checklist", return_value={"fields": [{"key": "rights", "value": "pending"}]}):
                left = sync_apple_info(adapter, release, target)
            self.assertEqual(["app_info", "categories", "content_rights"], [item["item"] for item in left["skipped"]])
            self.assertIn("ja/name.txt", left["skipped"][0]["reason"])
            adapter.assert_not_called()
            self.assertEqual(3, len(sync_apple_info(adapter, {}, target)["skipped"]))
            self.assertIn("copyright", [item["item"] for item in sync_apple_terms(adapter, release, target)["skipped"]])
            adapter.sync_version_terms.assert_called_with(release, None)

            Path(folder, "ja").mkdir()
            Path(folder, "ja", "name.txt").write_text("かんたんタイマー\n")
            Path(folder, "ja", "subtitle.txt").write_text("")
            Path(folder, "ja", "privacy_url.txt").write_text("https://example.com/privacy")
            target.update(categories=["PRODUCTIVITY", "UTILITIES"], copyright_holder="Example Inc.")
            with patch("launchtower.checklist", return_value={"fields": [{"key": "rights", "value": "licensed"}]}):
                result = sync_apple_info(adapter, release, target)
            self.assertEqual({key: result[key] for key in ("app_info", "categories", "content_rights")},
                             {"app_info": "sync_app_info", "categories": "sync_categories", "content_rights": "sync_content_rights"})
            adapter.sync_app_info.assert_called_once_with(release, {"ja": {
                "name": "かんたんタイマー", "privacyPolicyUrl": "https://example.com/privacy"}})
            adapter.sync_categories.assert_called_once_with(release, "PRODUCTIVITY", "UTILITIES")
            adapter.sync_content_rights.assert_called_once_with(release, True)
            self.assertIn("ja/subtitle.txt", result["skipped"][0]["reason"])
            self.assertNotIn("skipped", sync_apple_terms(adapter, release, target))
            self.assertRegex(adapter.sync_version_terms.call_args.args[1], r"^20[0-9]{2} Example Inc\.$")
            Path(folder, "apple_declarations.json").write_text(json.dumps({
                "ageRating": {"gambling": False}, "usesNonExemptEncryption": False, "copyright": "2024 Written By Hand"}))
            sync_apple_terms(adapter, release, target)
            self.assertEqual(adapter.sync_version_terms.call_args.args[1], "2024 Written By Hand")

    def test_google_status_is_scoped_to_track_and_build(self):
        google = Google.__new__(Google)
        google.app, google.client = "org.example.app", Mock()
        published = "RELEASE_LIFECYCLE_STATE_PUBLISHED"
        in_review = "RELEASE_LIFECYCLE_STATE_IN_REVIEW"
        google.client.request.return_value = {"releases": [
            {"track": "production", "activeArtifacts": [{"versionCode": 108}], "releaseLifecycleState": published},
            {"track": "qa", "activeArtifacts": [{"versionCode": 109}], "releaseLifecycleState": published},
            {"track": "qa", "activeArtifacts": [{"versionCode": 108}], "releaseLifecycleState": in_review},
        ]}
        internal = {"track": "internal", "build": "108"}
        result = google.status(internal)
        google.client.request.assert_called_once_with("/androidpublisher/v3/applications/org.example.app/tracks/qa/releases")
        self.assertEqual(result["state"], in_review)
        self.assertEqual(result["track"], "internal")
        self.assertEqual(result["active_builds"], ["108"])
        self.assertFalse(google.is_published(internal, result))
        production = {**internal, "track": "production"}
        self.assertTrue(google.is_published(production, google.status(production)))
        self.assertFalse(google.is_published(production, result))

    def test_apple_lookup_requires_identity_platform_and_requested_region(self):
        row = {"trackId": 123456, "bundleId": "org.example.app", "kind": "mac-software", "version": "1.2",
               "trackViewUrl": "https://apps.apple.com/jp/app/example/id123456?uo=4"}
        with patch("stores.build_opener") as factory:
            opener = factory.return_value
            response = opener.open.return_value.__enter__.return_value
            response.read.return_value = json.dumps({"results": [row]}).encode()
            observed = apple_storefront("123456", "org.example.app", "macos", "JP")
            self.assertEqual(observed, {"region": "JP", "state": "observed", "version": "1.2", "url": row["trackViewUrl"]})
            request = opener.open.call_args.args[0]
            self.assertEqual(parse_qs(urlparse(request.full_url).query),
                             {"id": ["123456"], "country": ["jp"], "entity": ["macSoftware"]})
            self.assertIsNone(request.get_header("Authorization"))
            self.assertEqual(apple_storefront("123456", "org.example.app", "ios", "JP")["state"], "not_observed")
            self.assertEqual(apple_storefront("123456", "org.example.other", "macos", "JP")["state"], "not_observed")
            with self.assertRaises(StoreError):
                apple_storefront("123456", "org.example.app", "macos", "US")

    def test_apple_publication_requires_serving_build_and_all_regions(self):
        with self.workspace() as (folder, db):
            target = {"platform": "ios", "bundle": "org.example.app", "store_id": "123456", "locales": ["ja"]}
            profile = {"id": "fixture", "name": "Fixture", "repo": str(ROOT), "targets": {"ios": target}}
            release = {"id": "fixture/ios/1.2/108/production", "app": "fixture", "platform": "ios",
                       "version": "1.2", "build": "108", "track": "production", "regions": ["JP", "US"]}
            save_config(db, "profiles", profile)
            save_config(db, "releases", release)
            command = argparse.Namespace(command="verify-publication", id=release["id"])
            remote = {"state": "READY_FOR_DISTRIBUTION", "build": "109"}
            jp = {"region": "JP", "state": "observed", "version": "1.2"}
            us = {"region": "US", "state": "observed", "version": "1.1"}
            with (patch.object(Apple, "__init__", return_value=None),
                  patch.object(Apple, "status", return_value=remote),
                  patch.object(Apple, "public_storefront") as storefront):
                self.assertEqual(execute(folder, db, command)["state"], "unconfirmed")
                storefront.assert_not_called()
                remote["build"] = "108"
                storefront.side_effect = [jp, us]
                result = execute(folder, db, command)
                self.assertEqual(result["state"], "unconfirmed")
                self.assertEqual([entry["matches"] for entry in result["storefronts"]], [True, False])
                storefront.side_effect = [jp, {**us, "version": "1.2"}]
                self.assertEqual(execute(folder, db, command)["state"], "verified")
            status = execute(folder, db, argparse.Namespace(command="status", id=release["id"]))
            evidence = next(item for item in status["checks"] if item["name"] == "publication")
            self.assertEqual(evidence["state"], "pass")
            self.assertEqual(evidence["remote"]["build"], "108")
            self.assertEqual(status["regions"], ["JP", "US"])

    def test_permission_rejection_does_not_claim_receipt(self):
        with self.workspace() as (_, db):
            release = {"id": "fixture", "build": "1"}
            state = {key: "fixture" for key in ("app", "platform", "bundle", "store_id", "version", "build", "track", "console")}
            state.update(checks=[], images=[])
            save_config(db, "releases", release)
            adapter = MockStore()
            adapter.error = StoreError("forbidden", status=403)
            plan = dispatch_store(db, release, "submit", adapter, state, {})
            with self.assertRaisesRegex(StoreError, "forbidden"):
                dispatch_store(db, release, "submit", adapter, state, {}, plan["confirmation"])
            self.assertEqual(db.execute("SELECT state FROM operations").fetchone()["state"], "rejected")


if __name__ == "__main__":
    unittest.main()
