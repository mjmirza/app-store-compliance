"""Apple's build processing and App Review results, read only, against fake App Store Connect responses."""
import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import apple_results
from readback import store_readback
from launchtower import (APPLE_WAIT_LIMIT, ROOT, database, execute, read_apple_results, save_config, save_operation)
from stores import Apple, StoreError
from flight import flight
from journey import journey
from workflow import NON_GATING

TARGET = {"platform": "ios", "bundle": "org.example.fixture", "store_id": "42", "locales": ["ja"], "build_method": "ci"}
VERSION, BUILD = "1.0.12", "108"


class FakeClient:
    """Answers GET requests from a table of paths. A path mapped to an exception raises it. Nothing is ever written."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def answer(self, path):
        value = self.routes.get(path)
        if isinstance(value, Exception):
            raise value
        if callable(value):
            return value()
        return value

    def request(self, path, method="GET", data=None, params=None):
        if method != "GET":
            raise AssertionError("the results read must not write: " + method + " " + path)
        self.calls.append((path, params))
        return self.answer(path)

    def elements(self, path, params=None):
        self.calls.append((path, params))
        return iter(self.answer(path) or [])


def upload(state, errors=(), warnings=(), uploaded="2026-12-10T01:00:00Z", version=VERSION, build=BUILD, identifier="u1"):
    return {"type": "buildUploads", "id": identifier, "attributes": {
        "cfBundleShortVersionString": version, "cfBundleVersion": build, "platform": "IOS",
        "uploadedDate": uploaded, "createdDate": uploaded,
        "state": {"state": state, "errors": list(errors), "warnings": list(warnings), "infos": []}}}


def routes(processing="VALID", uploads=None, version_state="PREPARE_FOR_SUBMISSION", attached=True,
           submissions=None, beta="IN_BETA_TESTING"):
    """App Store Connect as the fixture app with one version and, unless processing is None, one build."""
    build = {"id": "b108", "type": "builds", "attributes": {"version": BUILD, "processingState": processing}}
    table = {
        "/v1/apps/42": {"data": {"id": "42", "attributes": {"bundleId": TARGET["bundle"]}}},
        "/v1/apps/42/appStoreVersions": [{"id": "v1", "attributes": {
            "platform": "IOS", "versionString": VERSION, "appVersionState": version_state, "releaseType": "MANUAL"}}],
        "/v1/appStoreVersions/v1/build": {"data": build if attached and processing else None},
        "/v1/builds": [build] if processing else [],
        "/v1/builds/b108/preReleaseVersion": {"data": {"attributes": {"version": VERSION, "platform": "IOS"}}},
        "/v1/builds/b108/buildBetaDetail": {"data": {"attributes": {"internalBuildState": beta}}},
        "/v1/apps/42/buildUploads": uploads if uploads is not None else [],
        "/v1/reviewSubmissions": [],
    }
    for identifier, state, item_state, submitted in submissions or []:
        table["/v1/reviewSubmissions"].append({"id": identifier, "attributes": {
            "platform": "IOS", "state": state, "submittedDate": submitted}})
        table[f"/v1/reviewSubmissions/{identifier}/items"] = [{
            "attributes": {"state": item_state},
            "relationships": {"appStoreVersion": {"data": {"type": "appStoreVersions", "id": "v1"}}}}]
    return table


def adapter(table):
    apple = Apple.__new__(Apple)
    apple.target, apple.app = TARGET, "42"
    apple.client = FakeClient(table)
    return apple


RELEASE = {"id": f"fixture/ios/{VERSION}/{BUILD}/production", "app": "fixture", "platform": "ios", "version": VERSION,
           "build": BUILD, "track": "production", "regions": ["JP"]}


class ReadTests(unittest.TestCase):
    def read(self, phase="production", **options):
        apple = adapter(routes(**options))
        remote = apple.status(RELEASE) if phase == "production" else apple.test_status(RELEASE)
        return apple_results.read(apple, RELEASE, phase, remote), apple

    def test_processing_states_come_from_the_build_and_its_upload(self):
        cases = {
            "processing": ({"processing": "PROCESSING", "uploads": [upload("PROCESSING")]}, "processing"),
            "valid": ({"processing": "VALID", "uploads": [upload("COMPLETE")]}, "valid"),
            "failed build": ({"processing": "FAILED", "uploads": []}, "failed"),
            "invalid build": ({"processing": "INVALID", "uploads": []}, "failed"),
            "failed upload before the build exists": ({"processing": None, "uploads": [upload("FAILED")]}, "failed"),
            "upload not finished": ({"processing": None, "uploads": [upload("AWAITING_UPLOAD")]}, "upload_incomplete"),
            "nothing yet": ({"processing": None, "uploads": []}, "not_found"),
            "state the pages do not list": ({"processing": "SOMETHING_NEW", "uploads": []}, "unknown"),
        }
        for name, (options, stage) in cases.items():
            with self.subTest(name):
                result, _ = self.read("test", **options)
                self.assertEqual(result["processing"]["stage"], stage)
                self.assertNotIn("review", result)

    def test_failure_reasons_are_read_from_the_newest_upload(self):
        older = upload("FAILED", errors=[{"code": "OLD", "description": "Earlier attempt"}], uploaded="2026-12-09T01:00:00Z",
                       identifier="u0")
        newer = upload("FAILED", uploaded="2026-12-10T05:00:00Z", identifier="u2", errors=[
            {"code": "ITMS-90713", "description": "Missing Info.plist value\u0007 CFBundleIconName " + "x" * 900, "extra": "dropped"}],
            warnings=[{"code": "ITMS-90078", "description": "Missing push notification entitlement"}])
        other = upload("FAILED", errors=[{"code": "WRONG"}], build="107", identifier="u9")
        result, apple = self.read("test", processing=None, uploads=[older, other, newer])
        processing = result["processing"]
        self.assertEqual((processing["stage"], processing["reasons_available"]), ("failed", True))
        self.assertEqual([row["code"] for row in processing["reasons"]], ["ITMS-90713"])
        self.assertNotIn("\u0007", processing["reasons"][0]["description"])
        self.assertLessEqual(len(processing["reasons"][0]["description"]), apple_results.TEXT_LIMIT)
        self.assertNotIn("extra", processing["reasons"][0])
        self.assertEqual(processing["upload"]["warnings"][0]["code"], "ITMS-90078")
        self.assertEqual(processing["upload"]["uploads_seen"], 2)
        self.assertNotIn("browser", processing)
        self.assertIn("ITMS-90713", result["summary"])
        query = next(params for path, params in apple.client.calls if path == "/v1/apps/42/buildUploads")
        self.assertEqual((query["filter[cfBundleShortVersionString]"], query["filter[cfBundleVersion]"],
                          query["filter[platform]"]), (VERSION, BUILD, "IOS"))

    def test_a_failure_without_reasons_points_to_the_screen(self):
        for name, uploads in (("no upload listed", []), ("upload unreadable", StoreError("denied", status=403))):
            with self.subTest(name):
                result, _ = self.read("test", processing="INVALID", uploads=uploads)
                processing = result["processing"]
                self.assertEqual((processing["stage"], processing["reasons_available"]), ("failed", False))
                self.assertEqual(processing["reasons"], [])
                self.assertIn("理由の項目がありません", processing["reason_gap"])
                self.assertEqual(processing["browser"]["source_url"], apple_results.BUILD_UPLOADS_HELP)
        self.assertEqual(result["processing"]["upload"], {"lookup": "unconfirmed", "http_status": 403})

    def test_review_states(self):
        cases = {
            "not submitted": ({}, "not_submitted"),
            "waiting": ({"version_state": "WAITING_FOR_REVIEW",
                         "submissions": [("s1", "WAITING_FOR_REVIEW", "READY_FOR_REVIEW", "2026-12-09T00:00:00Z")]}, "waiting"),
            "in review": ({"version_state": "IN_REVIEW",
                           "submissions": [("s1", "IN_REVIEW", "READY_FOR_REVIEW", "2026-12-09T00:00:00Z")]}, "in_review"),
            "approved": ({"version_state": "PENDING_DEVELOPER_RELEASE",
                          "submissions": [("s1", "COMPLETE", "APPROVED", "2026-12-09T00:00:00Z")]}, "approved"),
            "rejected": ({"version_state": "REJECTED",
                          "submissions": [("s1", "UNRESOLVED_ISSUES", "REJECTED", "2026-12-09T00:00:00Z")]}, "rejected"),
            "metadata rejected": ({"version_state": "METADATA_REJECTED"}, "rejected"),
            "accepted while another item was rejected": (
                {"version_state": "ACCEPTED", "submissions": [("s1", "UNRESOLVED_ISSUES", "ACCEPTED", "2026-12-09T00:00:00Z")]},
                "rejected"),
            "withdrawn": ({"version_state": "DEVELOPER_REJECTED"}, "withdrawn"),
            "live": ({"version_state": "READY_FOR_DISTRIBUTION"}, "published"),
        }
        for name, (options, stage) in cases.items():
            with self.subTest(name):
                result, _ = self.read(**options)
                self.assertEqual(result["review"]["stage"], stage)
                self.assertEqual("reason" in result["review"], stage == "rejected")

    def test_rejection_reason_is_never_claimed_from_the_api(self):
        result, apple = self.read(version_state="REJECTED", submissions=[
            ("old", "COMPLETE", "APPROVED", "2026-11-01T00:00:00Z"),
            ("new", "UNRESOLVED_ISSUES", "REJECTED", "2026-12-09T00:00:00Z")])
        found = result["review"]
        self.assertEqual(found["submission"], {"id": "new", "state": "UNRESOLVED_ISSUES", "submitted_at": "2026-12-09T00:00:00Z",
                                               "item_state": "REJECTED"})
        self.assertFalse(found["reason"]["available"])
        self.assertEqual(found["reason"]["source_url"], apple_results.API_INDEX)
        self.assertEqual(found["browser"]["source_url"], apple_results.REVIEW_MESSAGES_HELP)
        self.assertEqual(result["state"], "rejected")
        self.assertFalse(any("resolution" in path.lower() for path, _ in apple.client.calls))

    def test_unregistered_version_reads_no_submissions(self):
        apple = adapter(routes())
        result = apple_results.read(apple, RELEASE, "production", {"state": "registration_required", "platform": "IOS"})
        self.assertEqual(result["review"]["stage"], "registration_required")
        self.assertFalse(any(path == "/v1/reviewSubmissions" for path, _ in apple.client.calls))


class StoreReadbackTests(unittest.TestCase):
    def test_results_ride_on_the_same_reading(self):
        apple = adapter(routes(processing="PROCESSING", uploads=[upload("PROCESSING")], attached=False))
        with patch("readback.Apple", return_value=apple):
            answer = store_readback(TARGET, RELEASE, "production")
        self.assertEqual((answer["outcome"], answer["state"]), ("observed", "PREPARE_FOR_SUBMISSION"))
        self.assertEqual(answer["apple_results"]["processing"]["stage"], "processing")
        self.assertEqual(answer["apple_results"]["review"]["stage"], "not_submitted")

    def test_a_results_failure_keeps_the_status_reading(self):
        table = routes()
        table["/v1/reviewSubmissions"] = StoreError("ストアAPIのHTTP 403。", status=403)
        with patch("readback.Apple", return_value=adapter(table)):
            answer = store_readback(TARGET, RELEASE, "production")
        self.assertEqual(answer["outcome"], "observed")
        self.assertEqual(answer["apple_results"], {"outcome": "unconfirmed", "http_status": 403, "message": "ストアAPIのHTTP 403。"})

    def test_missing_credentials_are_unconfirmed_without_network(self):
        with patch("stores.appleauth.env_credentials", return_value=None), \
             patch("stores.appleauth.find_key", return_value=None), \
             patch("stores.build_opener") as opener:
            answer = store_readback(TARGET, RELEASE, "production")
        opener.return_value.open.assert_not_called()
        self.assertEqual(answer["outcome"], "unconfirmed")
        self.assertIn("認証", answer["message"])
        self.assertNotIn("apple_results", answer)


class CommandAndResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.db_context = database(self.folder)
        self.db = self.db_context.__enter__()
        self.addCleanup(self.db_context.__exit__, None, None, None)
        self.profile = {"id": "fixture", "name": "Fixture", "repo": str(ROOT), "targets": {
            "ios": dict(TARGET), "android": {"platform": "android", "bundle": TARGET["bundle"], "locales": ["ja"],
                                             "build_method": "ci"}}}
        save_config(self.db, "profiles", self.profile)

    def release(self, track="production", platform="ios"):
        release = {**RELEASE, "id": f"fixture/{platform}/{VERSION}/{BUILD}/{track}", "track": track, "platform": platform}
        save_config(self.db, "releases", release)
        return release

    def call(self, command, release, **kwargs):
        return execute(self.folder, self.db, argparse.Namespace(command=command, id=release["id"], **kwargs))

    def resume(self, release, table, **kwargs):
        data = {"phase": None, "prepare": False, "store": True, "device": None, "device_id": None, **kwargs}
        with patch("readback.Apple", return_value=adapter(table)):
            return self.call("resume", release, **data)["resume"]

    def results(self, release, table, **kwargs):
        with patch("readback.Apple", return_value=adapter(table)):
            return self.call("apple-results", release, phase=None, wait=0, **kwargs)["apple_results"]

    def evidence(self, release):
        return self.db.execute("SELECT state, data FROM evidence WHERE release=? AND name='apple_results'",
                               (release["id"],)).fetchall()

    def test_testflight_processing_is_a_store_wait_with_a_restart_condition(self):
        release = self.release("internal")
        plan = self.resume(release, routes(processing="PROCESSING", uploads=[upload("PROCESSING")]))
        first = plan["steps"][0]
        self.assertEqual((first["code"], first["owner"], first["state"], first["category"]),
                         ("apple_processing", "store", "waiting", "store_wait"))
        self.assertEqual(first["title"], "Appleの処理待ち")
        self.assertIn("Build Uploads", first["resume_when"])
        self.assertEqual(first["command"], ["resume", release["id"], "--phase", "test", "--store"])
        self.assertIn(("apple_results", "processing"), [(row["check"], row["outcome"]) for row in plan["progress"]])
        self.assertEqual(plan["apple_results"]["processing"]["stage"], "processing")
        # 段階は Apple の工程だけで見る（認証情報や接続端末の工程は実行環境で変わるため）。
        self.assertEqual(journey("test", [first], NON_GATING)["current"], "build")
        self.assertEqual([row["state"] for row in self.evidence(release)], ["processing"])

    def test_processing_failure_needs_someone_with_apples_reason(self):
        release = self.release("internal")
        failed = upload("FAILED", errors=[{"code": "ITMS-90062", "description": "Version must be higher"}])
        plan = self.resume(release, routes(processing=None, uploads=[failed]))
        first = plan["steps"][0]
        self.assertEqual((first["code"], first["owner"], first["state"]), ("apple_processing_failed", "operator", "blocked"))
        self.assertIn("ITMS-90062：Version must be higher", first["reason"])
        self.assertIn("同じビルド番号を再び使えます", first["resume_when"])
        self.assertIn("登録し直す", first["resume_when"])
        panel = journey("test", [first], NON_GATING)
        self.assertEqual((panel["current"], panel["next"]["code"]), ("build", "apple_processing_failed"))
        self.assertEqual(flight("test", [first], [], NON_GATING, focus=panel["next"])["state"], "hold")
        self.assertEqual(flight("production", [first], [], NON_GATING)["state"], "hold")

    def test_processing_failure_without_reason_gives_the_screen_steps(self):
        release = self.release("internal")
        plan = self.resume(release, routes(processing="INVALID", uploads=[]))
        first = plan["steps"][0]
        self.assertEqual(first["code"], "apple_processing_failed")
        self.assertIn("理由の項目がありません", first["reason"])
        self.assertEqual(first["browser"]["source_url"], apple_results.BUILD_UPLOADS_HELP)
        self.assertIn("Build Uploads", first["resume_when"])
        # アップロードの失敗を観測していないときは、番号の再利用を言わない。
        self.assertNotIn("同じビルド番号", first["resume_when"])

    def test_valid_build_falls_back_to_the_testflight_steps(self):
        release = self.release("internal")
        plan = self.resume(release, routes(processing="VALID", uploads=[upload("COMPLETE")]))
        self.assertNotIn(plan["steps"][0]["code"], ("apple_processing", "apple_processing_failed"))

    def test_production_rejection_names_the_screen_and_record_rejection(self):
        release = self.release()
        table = routes(version_state="REJECTED", submissions=[("s1", "UNRESOLVED_ISSUES", "REJECTED", "2026-12-09T00:00:00Z")])
        plan = self.resume(release, table, phase="production")
        feedback = next(item for item in plan["steps"] if item["code"] == "review_feedback")
        self.assertEqual((feedback["owner"], feedback["state"], feedback["title"]), ("operator", "blocked", "審査の却下理由を確認"))
        self.assertIn("REJECTED・UNRESOLVED_ISSUES・REJECTED", feedback["reason"])
        self.assertIn("APIでは読めません", feedback["resume_when"])
        self.assertIn(f"record-rejection {release['id']}", feedback["resume_when"])
        self.assertEqual(feedback["browser"]["source_url"], apple_results.REVIEW_MESSAGES_HELP)
        self.assertEqual(plan["workflow"]["flight"]["production"]["state"], "hold")

    def test_unresolved_items_surface_even_when_the_version_reads_accepted(self):
        release = self.release()
        table = routes(version_state="ACCEPTED", submissions=[("s1", "UNRESOLVED_ISSUES", "ACCEPTED", "2026-12-09T00:00:00Z")])
        plan = self.resume(release, table, phase="production")
        self.assertEqual(plan["steps"][0]["code"], "review_feedback")

    def test_review_in_progress_keeps_the_store_wait(self):
        release = self.release()
        table = routes(version_state="IN_REVIEW", submissions=[("s1", "IN_REVIEW", "READY_FOR_REVIEW", "2026-12-09T00:00:00Z")])
        plan = self.resume(release, table, phase="production")
        self.assertEqual(plan["steps"][0]["code"], "review")
        self.assertFalse(any(item["code"] in ("review_feedback", "apple_processing") for item in plan["steps"]))

    def test_production_processing_shows_before_the_build_is_attached(self):
        release = self.release()
        plan = self.resume(release, routes(processing="PROCESSING", uploads=[upload("PROCESSING")], attached=False),
                           phase="production")
        self.assertEqual(plan["steps"][0]["code"], "apple_processing")
        self.assertEqual(plan["steps"][0]["command"], ["resume", release["id"], "--phase", "production", "--store"])
        attached = self.resume(release, routes(processing="VALID", uploads=[upload("COMPLETE")]), phase="production")
        self.assertFalse(any(item["code"].startswith("apple_processing") for item in attached["steps"]))

    def test_command_reads_once_and_records_evidence(self):
        release = self.release()
        result = self.results(release, routes(version_state="REJECTED", submissions=[
            ("s1", "UNRESOLVED_ISSUES", "REJECTED", "2026-12-09T00:00:00Z")]))
        self.assertEqual((result["state"], result["phase"], result["readings"]), ("rejected", "production", 1))
        self.assertEqual([item["code"] for item in result["steps"]], ["review_feedback"])
        self.assertIn("observed_at", result)
        rows = self.evidence(release)
        self.assertEqual(len(rows), 1)
        saved = json.loads(rows[0]["data"])
        self.assertEqual(saved["review"]["stage"], "rejected")
        self.assertIn("却下", saved["message"])
        store = self.db.execute("SELECT kind, data FROM readbacks WHERE release=?", (release["id"],)).fetchall()
        self.assertEqual([row["kind"] for row in store], ["production_store"])
        self.assertNotIn("apple_results", json.loads(store[0]["data"]))

    def test_command_without_credentials_records_nothing_and_keeps_the_last_result(self):
        release = self.release()
        self.results(release, routes(processing="PROCESSING", uploads=[upload("PROCESSING")], attached=False))
        with patch("stores.appleauth.env_credentials", return_value=None), \
             patch("stores.appleauth.find_key", return_value=None):
            result = self.call("apple-results", release, phase=None, wait=0)["apple_results"]
        self.assertEqual(result["state"], "unconfirmed")
        self.assertIn("認証", result["message"])
        self.assertEqual(result["previous"]["state"], "processing")
        self.assertEqual([row["state"] for row in self.evidence(release)], ["processing"])
        self.assertEqual(result["browser"][0]["source_url"], apple_results.BUILD_UPLOADS_HELP)

    def test_wait_reads_again_only_while_processing_and_stops_at_the_limit(self):
        release = self.release()
        answers = iter([routes(processing="PROCESSING", uploads=[upload("PROCESSING")], attached=False),
                        routes(processing="PROCESSING", uploads=[upload("PROCESSING")], attached=False),
                        routes(processing="VALID", uploads=[upload("COMPLETE")], attached=False)])
        clock, naps = [0.0], []

        def sleep(seconds):
            naps.append(seconds)
            clock[0] += seconds
        with patch("readback.Apple", side_effect=lambda target: adapter(next(answers))):
            done = read_apple_results(self.db, self.profile, release, None, 600, sleep=sleep, clock=lambda: clock[0])
        self.assertEqual((done["readings"], done["processing"]["stage"], naps), (3, "valid", [60, 60]))
        with patch("readback.Apple", side_effect=lambda target: adapter(
                routes(processing="PROCESSING", uploads=[upload("PROCESSING")], attached=False))):
            clock[0], naps[:] = 0.0, []
            held = read_apple_results(self.db, self.profile, release, None, 150, sleep=sleep, clock=lambda: clock[0])
        self.assertEqual((held["readings"], held["state"], naps), (4, "processing", [60, 60, 30]))
        self.assertEqual(held["steps"][0]["code"], "apple_processing")

    def test_wait_covers_a_build_not_listed_yet_only_after_transporter_accepted_it(self):
        release = self.release()
        clock = [0.0]

        def sleep(seconds):
            clock[0] += seconds
        missing = routes(processing=None, uploads=[], attached=False)
        with patch("readback.Apple", side_effect=lambda target: adapter(missing)):
            once = read_apple_results(self.db, self.profile, release, None, 300, sleep=sleep, clock=lambda: clock[0])
            self.assertEqual(once["readings"], 1)
            save_operation(self.db, release, "upload-build", "a" * 64, "requested", {})
            clock[0] = 0.0
            waited = read_apple_results(self.db, self.profile, release, None, 120, sleep=sleep, clock=lambda: clock[0])
        self.assertEqual((waited["readings"], waited["processing"]["stage"]), (3, "not_found"))

    def test_command_refuses_what_it_cannot_read(self):
        release = self.release()
        for wait in (-1, APPLE_WAIT_LIMIT + 1, "60"):
            with self.subTest(wait=wait), self.assertRaisesRegex(ValueError, "秒"):
                read_apple_results(self.db, self.profile, release, None, wait)
        with self.assertRaisesRegex(ValueError, "照会種別"):
            read_apple_results(self.db, self.profile, self.release("internal"), "production", 0)
        android = self.release(platform="android")
        with self.assertRaisesRegex(ValueError, "Apple"):
            read_apple_results(self.db, self.profile, android, None, 0)

    def test_other_builds_do_not_inherit_the_result(self):
        release = self.release()
        self.results(release, routes(processing="PROCESSING", uploads=[upload("PROCESSING")], attached=False))
        self.assertEqual(self.call("status", release)["apple_results"]["state"], "processing")
        moved = {**release, "build": "109"}
        save_config(self.db, "releases", moved)
        self.assertNotIn("apple_results", self.call("status", moved))


class SourceTests(unittest.TestCase):
    def test_every_page_the_module_cites_is_a_verified_fact(self):
        facts = json.loads((ROOT / "data/store-submission-facts.json").read_text())["facts"]
        verified = {row["source_url"]: row for row in facts if row["status"] == "verified"}
        for url in (apple_results.BUILD_UPLOADS_HELP, apple_results.REVIEW_MESSAGES_HELP, apple_results.API_INDEX,
                    "https://developer.apple.com/documentation/appstoreconnectapi/build/attributes-data.dictionary"):
            with self.subTest(url):
                self.assertIn(url, verified)
                self.assertEqual(verified[url]["verified_on"] if url != apple_results.API_INDEX
                                 else apple_results.VERIFIED_ON, apple_results.VERIFIED_ON)
        self.assertTrue(any(row["id"] == "APPLE-REJECTION-MESSAGE-API" and row["verified_on"] == apple_results.VERIFIED_ON
                            for row in facts))
        self.assertTrue(any(row["id"] == "APPLE-BUILD-UPLOAD-SCOPE" and row["status"] == "unverified" for row in facts))
        for screen in (apple_results.BUILD_SCREEN, apple_results.REVIEW_SCREEN):
            self.assertEqual(screen["verified_on"], apple_results.VERIFIED_ON)


if __name__ == "__main__":
    unittest.main()
