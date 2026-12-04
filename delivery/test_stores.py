"""Store client transport rules and the writes that must never happen by accident."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch
from urllib.error import HTTPError, URLError

from builds import digest
from stores import Apple, Client, Google, StoreError

BASE = "https://api.appstoreconnect.apple.com"


def client():
    with patch.dict(os.environ, {"TEST_TOKEN": "secret-token"}):
        instance = Client(BASE, {"auth_env": "TEST_TOKEN"})
    instance.opener = MagicMock()
    return instance


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.client = client()
        self.open = self.client.opener.open

    def test_token_never_leaves_the_store_host(self):
        for url in ("https://example.com/v1/apps", "http://api.appstoreconnect.apple.com/v1/apps",
                    "https://user@api.appstoreconnect.apple.com/v1/apps", BASE + "/v1/apps#fragment",
                    "https://api.appstoreconnect.apple.com.example.com/v1/apps"):
            with self.subTest(url=url), self.assertRaisesRegex(StoreError, "接続先"):
                self.client.request(url)
        self.open.assert_not_called()

    def test_request_carries_token_query_and_body(self):
        self.open.return_value.__enter__.return_value.read.return_value = b'{"data": 1}'
        self.assertEqual(self.client.request("/v1/apps", "POST", {"a": 1}, {"limit": 2}), {"data": 1})
        request = self.open.call_args.args[0]
        self.assertEqual(request.full_url, BASE + "/v1/apps?limit=2")
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-token")
        self.assertEqual(json.loads(request.data), {"a": 1})

    def test_only_writes_can_end_uncertain(self):
        def http(code):
            return HTTPError(BASE, code, "secret-body", {}, io.BytesIO())

        for method, error, uncertain in (("GET", http(500), False), ("POST", http(500), True),
                                         ("POST", http(409), False), ("GET", URLError("down"), False),
                                         ("PATCH", URLError("down"), True)):
            with self.subTest(method=method, error=error):
                self.open.side_effect = error
                with self.assertRaises(StoreError) as caught:
                    self.client.request("/v1/apps", method)
                self.assertEqual(caught.exception.uncertain, uncertain)
                self.assertNotIn("secret", str(caught.exception))

    def test_pagination_follows_links_and_stops_on_a_loop(self):
        pages = {"/first": {"data": [1], "links": {"next": "/second"}}, "/second": {"data": [2]}}
        self.client.request = lambda path, params=None: pages[path]
        self.assertEqual(list(self.client.elements("/first")), [1, 2])
        pages["/second"]["links"] = {"next": "/first"}
        with self.assertRaisesRegex(StoreError, "ページ"):
            list(self.client.elements("/first"))

    def test_unresolved_secret_reference_is_not_a_token(self):
        with (patch.dict(os.environ, {"TEST_TOKEN": "op://vault/item"}, clear=True),
              patch("stores.appleauth.env_credentials", return_value=None),
              patch("stores.appleauth.find_key", return_value=None)):
            with self.assertRaisesRegex(StoreError, "ストア認証"):
                Client(BASE, {"auth_env": "TEST_TOKEN"})


def apple(responses=None):
    """An Apple adapter whose reads come from a path-keyed table; each list is consumed in order."""
    adapter = Apple.__new__(Apple)
    adapter.app = "12"
    adapter.target = {"platform": "ios", "bundle": "com.example.app", "locales": ["ja"], "store_id": "12"}
    adapter.client = Mock()
    adapter.writes = []
    responses = responses or {}

    def request(path, method="GET", data=None, params=None):
        if method != "GET":
            adapter.writes.append((method, path, data))
            return {"data": {"id": "created"}}
        rows = responses[path]
        return rows.pop(0) if len(rows) > 1 else rows[0]

    adapter.client.request.side_effect = request
    return adapter


DRAFT = {"state": "PREPARE_FOR_SUBMISSION", "version_id": "v1", "build": "7", "build_id": "b1",
         "build_state": "VALID", "platform": "IOS", "app": "12", "release_type": "MANUAL"}
RELEASE = {"version": "1.2", "build": "7", "publication": "manual", "price": "free"}


def attributes(**values):
    return {"data": {"id": "x", "attributes": values}}


class AppleWriteTests(unittest.TestCase):
    def test_nothing_is_written_outside_an_editable_draft(self):
        adapter = apple()
        adapter.status = Mock(return_value={**DRAFT, "state": "WAITING_FOR_REVIEW"})
        for call in (lambda: adapter.sync_version_terms(RELEASE),
                     lambda: adapter.sync_free_price(RELEASE),
                     lambda: adapter.sync_age_rating(RELEASE, {"gambling": False}),
                     lambda: adapter.sync_review_notes(RELEASE, "notes"),
                     lambda: adapter.sync_draft(RELEASE, [])):
            with self.assertRaises(StoreError):
                call()
        self.assertEqual(adapter.writes, [])

    def test_version_terms_patch_only_what_differs_and_read_back(self):
        path = "/v1/appStoreVersions/v1"
        adapter = apple({path: [attributes(releaseType="AFTER_APPROVAL", copyright="me"),
                                attributes(releaseType="MANUAL", copyright="me")]})
        adapter.status = Mock(return_value=DRAFT)
        self.assertEqual(adapter.sync_version_terms(RELEASE, "me")["changed"], ["releaseType"])
        self.assertEqual(adapter.writes[0][2]["data"]["attributes"], {"releaseType": "MANUAL"})

        adapter = apple({path: [attributes(releaseType="AFTER_APPROVAL")]})
        adapter.status = Mock(return_value=DRAFT)
        with self.assertRaisesRegex(StoreError, "一致しません"):
            adapter.sync_version_terms(RELEASE)

    def test_version_is_created_only_when_absent(self):
        adapter = apple()
        adapter.status = Mock(return_value=DRAFT)
        self.assertEqual(adapter.create_version(RELEASE)["state"], "version_verified")
        adapter.status = Mock(return_value={"state": "registration_required", "platform": "IOS"})
        with self.assertRaisesRegex(StoreError, "公開方式"):
            adapter.create_version({**RELEASE, "publication": None})
        self.assertEqual(adapter.writes, [])
        adapter.status.side_effect = [{"state": "registration_required", "platform": "IOS"}, DRAFT]
        self.assertEqual(adapter.create_version(RELEASE)["state"], "version_created")
        self.assertEqual(adapter.writes[0][:2], ("POST", "/v1/appStoreVersions"))

    def test_a_paid_app_is_never_made_free(self):
        adapter = apple()
        adapter.status = Mock(return_value=DRAFT)
        adapter.free_price_state = Mock(return_value=("JPN", False))
        with self.assertRaisesRegex(StoreError, "無料ではありません"):
            adapter.sync_free_price(RELEASE)
        with self.assertRaisesRegex(StoreError, "無料以外"):
            adapter.sync_free_price({**RELEASE, "price": "500"})
        adapter.free_price_state.return_value = ("JPN", True)
        self.assertEqual(adapter.sync_free_price(RELEASE), {"state": "price_verified"})
        self.assertEqual(adapter.writes, [])

    def test_free_price_uses_the_single_zero_price_point(self):
        adapter = apple()
        adapter.status = Mock(return_value=DRAFT)
        adapter.free_price_state = Mock(side_effect=[(None, None), ("JPN", True)])
        adapter.client.elements.return_value = [
            {"id": "paid", "attributes": {"customerPrice": "100"}},
            {"id": "zero", "attributes": {"customerPrice": "0.0"}}]
        self.assertEqual(adapter.sync_free_price(RELEASE, "JPN")["base_territory"], "JPN")
        included = adapter.writes[0][2]["included"][0]
        self.assertEqual(included["relationships"]["appPricePoint"]["data"]["id"], "zero")

        adapter.free_price_state = Mock(return_value=(None, None))
        with self.assertRaisesRegex(StoreError, "基準地域"):
            adapter.sync_free_price(RELEASE)

    def test_missing_price_schedule_is_unset_but_other_errors_surface(self):
        adapter = apple()
        adapter.client.request.side_effect = StoreError("none", status=404)
        self.assertEqual(adapter.free_price_state(), (None, None))
        adapter.client.request.side_effect = StoreError("forbidden", status=403)
        with self.assertRaises(StoreError):
            adapter.free_price_state()

    def test_encryption_answer_is_only_ever_no(self):
        adapter = apple({"/v1/builds/b1": [attributes(usesNonExemptEncryption=None),
                                           attributes(usesNonExemptEncryption=False)]})
        adapter.status = Mock(return_value=DRAFT)
        for answer in (True, None):
            with self.assertRaisesRegex(StoreError, "公式画面"):
                adapter.sync_build_encryption(RELEASE, answer)
        self.assertEqual(adapter.writes, [])
        adapter.sync_build_encryption(RELEASE, False)
        self.assertEqual(adapter.writes[0][2]["data"]["attributes"], {"usesNonExemptEncryption": False})
        adapter.sync_build_encryption(RELEASE, False)
        self.assertEqual(len(adapter.writes), 1)

    def test_build_must_match_before_encryption_is_answered(self):
        adapter = apple()
        adapter.status = Mock(return_value={**DRAFT, "build": "6"})
        with self.assertRaisesRegex(StoreError, "ビルド"):
            adapter.sync_build_encryption(RELEASE, False)
        self.assertEqual(adapter.writes, [])

    def test_apply_sends_exactly_one_request(self):
        adapter = apple()
        adapter.apply("submit", DRAFT, {"submission_id": "s1"})
        adapter.apply("publish", DRAFT, {})
        self.assertEqual([(method, path) for method, path, _ in adapter.writes],
                         [("PATCH", "/v1/reviewSubmissions/s1"), ("POST", "/v1/appStoreVersionReleaseRequests")])

    def test_publish_is_reconciled_only_after_it_left_the_waiting_states(self):
        adapter = apple()
        for state, expected in (("WAITING_FOR_REVIEW", False), ("PENDING_DEVELOPER_RELEASE", False),
                                ("PREPARE_FOR_SUBMISSION", False), ("READY_FOR_SALE", True)):
            with self.subTest(state=state):
                self.assertEqual(adapter.reconciled("publish", DRAFT, {**DRAFT, "state": state}, RELEASE, {}), expected)
        other = {**DRAFT, "state": "READY_FOR_SALE", "version_id": "v2"}
        self.assertFalse(adapter.reconciled("publish", DRAFT, other, RELEASE, {}))
        self.assertFalse(adapter.reconciled("submit", DRAFT, {**DRAFT, "state": "IN_REVIEW"}, RELEASE,
                                            {"submission_id": "../apps"}))


class AppleReadTests(unittest.TestCase):
    def test_app_must_match_bundle(self):
        adapter = apple({"/v1/apps/12": [{"data": {"id": "12", "attributes": {"bundleId": "com.example.other"}}}]})
        with self.assertRaisesRegex(StoreError, "Bundle ID"):
            adapter.check_app()

    def test_testflight_states(self):
        adapter = apple({"/v1/builds/b1/buildBetaDetail": [attributes(internalBuildState="IN_BETA_TESTING",
                                                                      externalBuildState="READY")]})
        adapter.check_app = Mock()
        adapter.available_build = Mock(return_value=None)
        self.assertEqual(adapter.test_status(RELEASE), {"state": "not_observed"})
        adapter.available_build.return_value = {"id": "b1", "attributes": {"processingState": "PROCESSING"}}
        self.assertEqual(adapter.test_status(RELEASE)["state"], "PROCESSING")
        adapter.available_build.return_value = {"id": "b1", "attributes": {"processingState": "VALID"}}
        self.assertEqual(adapter.test_status(RELEASE),
                         {"state": "IN_BETA_TESTING", "external_state": "READY", "build": "7"})

    def test_build_must_belong_to_the_same_version_and_platform(self):
        adapter = apple({"/v1/builds/old/preReleaseVersion": [attributes(version="1.1", platform="IOS")],
                         "/v1/builds/mac/preReleaseVersion": [attributes(version="1.2", platform="MAC_OS")],
                         "/v1/builds/ok/preReleaseVersion": [attributes(version="1.2", platform="IOS")]})
        rows = [{"id": name, "attributes": {"version": "7"}} for name in ("old", "mac", "ok")]
        adapter.client.elements.return_value = rows
        self.assertEqual(adapter.available_build(RELEASE, "IOS")["id"], "ok")
        adapter.client.elements.return_value = rows[:2]
        self.assertIsNone(adapter.available_build(RELEASE, "IOS"))


class FakePlay:
    def __init__(self, sha):
        self.sha = sha
        self.listings = {}
        self.images = []
        self.tracks = {"track": "qa", "releases": []}
        self.writes = []

    def request(self, path, method="GET", data=None, params=None, media=None):
        if method != "GET":
            self.writes.append((method, path))
        if path.endswith("/bundles"):
            bundle = {"versionCode": 7, "sha256": self.sha}
            return bundle if method == "POST" else {"bundles": []}
        if path.endswith("phoneScreenshots"):
            if method == "POST":
                self.images.append({"sha256": digest(media[0])})
            return {"images": list(self.images)}
        if "/listings/" in path:
            if method == "PUT":
                self.listings[path] = data
            return self.listings[path]
        if path.endswith("/tracks/qa"):
            if method == "PUT":
                self.tracks = data
            return self.tracks
        return {}


class GoogleStageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root / "ja").mkdir()
        for name in ("name", "short_description", "full_description"):
            (root / "ja" / (name + ".txt")).write_text(name + "\n")
        artifact = root / "app.aab"
        artifact.write_bytes(b"aab")
        shot = root / "shot.png"
        shot.write_bytes(b"png")
        self.sha = digest(artifact)
        self.images = [{"locale": "ja", "slot": "phone", "path": str(shot), "sha256": digest(shot)}]
        self.release = {"artifact": str(artifact), "build": "7", "version": "1.2",
                        "track": "internal", "metadata": str(root)}
        self.adapter = Google.__new__(Google)
        self.adapter.app = "com.example.app"
        self.adapter.client = self.play = FakePlay(self.sha)

    def stage(self):
        return self.adapter.stage_edit("e1", self.release, self.images, ["ja"], self.sha)

    def test_staging_validates_but_never_commits(self):
        self.assertEqual(self.stage()["state"], "uncommitted_edit_verified")
        self.assertTrue(self.play.writes[-1][1].endswith("/edits/e1:validate"))
        self.assertFalse(any(path.endswith(":commit") for _, path in self.play.writes))
        self.assertEqual(self.play.tracks["releases"],
                         [{"versionCodes": ["7"], "name": "1.2", "status": "draft"}])

    def test_changed_bundle_is_refused_before_any_request(self):
        Path(self.release["artifact"]).write_bytes(b"other")
        with self.assertRaisesRegex(StoreError, "変更されました"):
            self.stage()
        self.assertEqual(self.play.writes, [])

    def test_play_hash_must_match(self):
        self.play.sha = "0" * 64
        with self.assertRaisesRegex(StoreError, "ハッシュ"):
            self.stage()

    def test_foreign_screenshot_is_not_overwritten(self):
        self.play.images = [{"sha256": "f" * 64}]
        with self.assertRaisesRegex(StoreError, "異なる画像"):
            self.stage()
        self.assertEqual(self.play.images, [{"sha256": "f" * 64}])

    def test_existing_release_on_the_track_is_not_replaced(self):
        existing = {"track": "qa", "releases": [{"versionCodes": ["6"], "name": "1.1", "status": "completed"}]}
        self.play.tracks = existing
        with self.assertRaisesRegex(StoreError, "別の配信"):
            self.stage()
        self.assertEqual(self.play.tracks, existing)
        self.assertFalse(any(path.endswith("/tracks/qa") for _, path in self.play.writes))


class GoogleReadTests(unittest.TestCase):
    def setUp(self):
        self.adapter = Google.__new__(Google)
        self.adapter.app = "com.example.app"
        self.adapter.client = Mock()

    def status(self, *releases):
        self.adapter.client.request.return_value = {"releases": list(releases)}
        return self.adapter.status({"build": "7", "track": "production"})

    def test_only_the_requested_track_and_build_count(self):
        item = {"track": "production", "activeArtifacts": [{"versionCode": 7}],
                "releaseLifecycleState": "RELEASE_LIFECYCLE_STATE_PUBLISHED"}
        remote = self.status(item)
        self.assertTrue(self.adapter.is_published({"build": "7", "track": "production"}, remote))
        self.assertFalse(self.adapter.is_published({"build": "7", "track": "internal"}, remote))
        self.assertEqual(self.status({**item, "track": "beta"})["state"], "not_observed")
        self.assertEqual(self.status({**item, "activeArtifacts": [{"versionCode": 6}]})["other_builds"], ["6"])
        with self.assertRaisesRegex(StoreError, "複数"):
            self.status(item, item)

    def test_submission_is_always_left_to_the_console(self):
        for action, release in (("submit", {"first": True}), ("publish", {})):
            with self.assertRaisesRegex(StoreError, "Play Console"):
                self.adapter.describe(action, release, {})
        self.adapter.client.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
