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
from stores import (Apple, Client, Google, StoreError, PLAY_CONTACT_ENV, PLAY_SAFETY_HEADER,
                    play_contact_from_env, play_safety_labels)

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

    def paid_adapter(self, states, currency="JPY"):
        adapter = apple()
        adapter.status = Mock(return_value={"state": "PREPARE_FOR_SUBMISSION"})
        adapter.price_state = Mock(side_effect=states)
        adapter.client.pages = Mock(return_value=[{
            "data": [{"id": "p500", "attributes": {"customerPrice": "500"}},
                     {"id": "p600", "attributes": {"customerPrice": "600"}}],
            "included": [{"type": "territories", "id": "JPN", "attributes": {"currency": currency}}]}])
        adapter.client.request = Mock(return_value={})
        return adapter

    def test_a_first_paid_price_is_set_from_the_matching_price_point(self):
        adapter = self.paid_adapter([(None, None), ("JPN", [500.0])])
        self.assertEqual("price_verified", adapter.sync_paid_price({**RELEASE, "price": "JPY 500"}, "JPN")["state"])
        body = adapter.client.request.call_args.args[2]
        self.assertEqual("p500", body["included"][0]["relationships"]["appPricePoint"]["data"]["id"])

    def test_an_existing_price_or_an_unknown_amount_is_never_written(self):
        for states, price, currency in (([("JPN", [0.0])], "JPY 500", "JPY"), ([("USA", [500.0])], "JPY 500", "JPY"),
                                        ([(None, None)], "JPY 550", "JPY"), ([(None, None)], "USD 500", "JPY"),
                                        ([(None, None)], "free", "JPY")):
            adapter = self.paid_adapter(states, currency)
            with self.assertRaises(StoreError):
                adapter.sync_paid_price({**RELEASE, "price": price}, "JPN")
            adapter.client.request.assert_not_called()
        adapter = self.paid_adapter([("JPN", [500.0])])
        self.assertEqual("price_verified", adapter.sync_paid_price({**RELEASE, "price": "JPY 500"}, "JPN")["state"])
        adapter.client.request.assert_not_called()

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
        self.tablets = []
        self.details = {"defaultLanguage": "ja-JP"}
        self.bodies = []
        self.tracks = {"track": "qa", "releases": []}
        self.writes = []

    def request(self, path, method="GET", data=None, params=None, media=None):
        if method != "GET":
            self.writes.append((method, path))
        if path.endswith("/bundles"):
            bundle = {"versionCode": 7, "sha256": self.sha}
            return bundle if method == "POST" else {"bundles": []}
        if path.endswith("phoneScreenshots"):
            if method == "DELETE":
                self.images.clear()
            if method == "POST":
                self.images.append({"sha256": digest(media[0])})
            return {"images": list(self.images)}
        if path.endswith("tenInchScreenshots"):
            if method == "POST":
                self.tablets.append({"sha256": digest(media[0])})
            return {"images": list(self.tablets)}
        if path.endswith("/details"):
            if method == "PATCH":
                self.details.update(data)
            return dict(self.details)
        if path.endswith("/dataSafety"):
            self.bodies.append(data)
            return {}
        if "/listings/" in path:
            if method == "PUT":
                self.listings[path] = data
            if path not in self.listings:
                raise StoreError("なし", status=404)
            return self.listings[path]
        if path.endswith("/tracks"):
            return {"tracks": [{"track": "production"}, {"track": "beta testers"}]}
        if path.endswith("/tracks/" + self.tracks["track"]):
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

    def test_the_live_release_stays_beside_a_draft_and_other_work_is_left_alone(self):
        live = {"versionCodes": ["6"], "name": "1.1", "status": "completed"}
        self.play.tracks = {"track": "qa", "releases": [live]}
        self.stage()
        self.assertEqual(self.play.tracks["releases"], [{"versionCodes": ["7"], "name": "1.2", "status": "draft"}, live])
        self.stage()
        for other in ({**live, "status": "inProgress"}, {**live, "status": "draft"}, {**live, "versionCodes": ["7"]}):
            with self.subTest(other=other):
                self.play.tracks = existing = {"track": "qa", "releases": [other]}
                self.play.writes.clear()
                with self.assertRaisesRegex(StoreError, "別の配信"):
                    self.stage()
                self.assertEqual(self.play.tracks, existing)
                self.assertFalse(any(path.endswith("/tracks/qa") for _, path in self.play.writes))

    def test_a_closed_track_is_found_by_its_own_name(self):
        self.release["track"] = "closed"
        with self.assertRaisesRegex(StoreError, "alpha がありません.*beta testers"):
            with patch.object(self.play, "request", self.missing("/tracks/alpha")):
                self.stage()
        self.release["play_track"] = "beta testers"
        self.play.tracks = {"track": "beta testers", "releases": []}
        self.assertEqual(self.stage()["state"], "uncommitted_edit_verified")

    def missing(self, ending):
        request = self.play.request

        def answer(path, *args, **kwargs):
            if path.endswith(ending):
                raise StoreError("なし", status=404)
            return request(path, *args, **kwargs)
        return answer

    def test_the_promo_video_survives_a_new_listing(self):
        path = "/androidpublisher/v3/applications/com.example.app/edits/e1/listings/ja"
        self.play.listings[path] = {"title": "old", "video": "https://www.youtube.com/watch?v=x"}
        self.stage()
        self.assertEqual(("name", "https://www.youtube.com/watch?v=x"), (self.play.listings[path]["title"], self.play.listings[path]["video"]))


    def test_release_notes_ride_on_the_draft_release_and_are_read_back(self):
        notes = Path(self.release["metadata"]) / "ja" / "release_notes.txt"
        notes.write_text("最初の版です。\n")
        result = self.stage()
        self.assertEqual(result["release_notes"], ["ja"])
        self.assertEqual(self.play.tracks["releases"][0]["releaseNotes"], [{"language": "ja", "text": "最初の版です。"}])
        notes.write_text("文言を直しました。")
        self.stage()
        self.assertEqual(self.play.tracks["releases"][0]["releaseNotes"][0]["text"], "文言を直しました。")
        notes.write_text("あ" * 501)
        writes = len(self.play.writes)
        with self.assertRaisesRegex(StoreError, "500 文字以内"):
            self.stage()
        self.assertEqual(len(self.play.writes), writes)

    def test_without_release_notes_the_draft_is_sent_as_before(self):
        self.assertEqual(self.stage()["release_notes"], [])
        self.assertNotIn("releaseNotes", self.play.tracks["releases"][0])

    def test_contact_details_are_patched_read_back_and_only_named(self):
        contact = {"contactEmail": "support@example.com", "contactWebsite": "https://example.com/help"}
        result = self.adapter.stage_edit("e1", self.release, self.images, ["ja"], self.sha, contact)
        self.assertEqual(result["contact"], ["contactEmail", "contactWebsite"])
        self.assertEqual(self.play.details, {"defaultLanguage": "ja-JP", **contact})
        self.assertNotIn("example.com", json.dumps(result))
        self.assertTrue(self.play.writes[-1][1].endswith(":validate"))
        with patch.object(self.play, "details", {"contactEmail": "other@example.com"}), \
             patch.dict(self.play.__dict__, {"request": lambda path, method="GET", data=None, **_:
                                             {"contactEmail": "other@example.com"} if path.endswith("/details")
                                             else FakePlay.request(self.play, path, method, data)}):
            with self.assertRaises(StoreError) as failure:
                self.adapter.sync_contact("e1", contact)
        self.assertNotIn("example.com", str(failure.exception))

    def test_contact_values_come_only_from_the_environment_and_never_reach_an_error(self):
        names = list(PLAY_CONTACT_ENV.values())
        with patch.dict(os.environ, {}, clear=False):
            for name in names:
                os.environ.pop(name, None)
            self.assertEqual(play_contact_from_env(), {})
            os.environ[names[0]] = "support@example.com"
            self.assertEqual(play_contact_from_env(), {"contactEmail": "support@example.com"})
            for name, bad in ((names[0], "op://vault/item/email"), (names[0], "not-an-address"),
                              (names[1], "call-me"), (names[2], "http://example.com")):
                with self.subTest(bad=bad), patch.dict(os.environ, {name: bad}):
                    with self.assertRaises(StoreError) as failure:
                        play_contact_from_env()
                    self.assertIn(name, str(failure.exception))
                    self.assertNotIn(bad, str(failure.exception))

    def test_tablet_screenshots_go_to_their_own_image_type(self):
        shot = Path(self.release["metadata"]) / "tablet.png"
        shot.write_bytes(b"tablet")
        self.images.append({"locale": "ja", "slot": "tablet-10", "path": str(shot), "sha256": digest(shot)})
        self.stage()
        self.assertEqual(self.play.tablets, [{"sha256": digest(shot)}])
        self.assertTrue(any(path.endswith("/listings/ja/tenInchScreenshots") for _, path in self.play.writes))

    def test_data_safety_csv_is_checked_for_shape_and_sent_whole(self):
        root = Path(self.release["metadata"])
        with self.assertRaisesRegex(StoreError, "data_safety.csv"):
            play_safety_labels(root)
        header = ",".join(PLAY_SAFETY_HEADER)
        good = (header + "\nPSL_DATA_COLLECTION_COLLECTS_PERSONAL_DATA,,FALSE,REQUIRED,Does your app collect?\n"
                "PSL_DATA_TYPES_PERSONAL,PSL_NAME,,MULTIPLE_CHOICE,\"Personal info\nName\"\n")
        for bad, message in ((good.replace(header, "Question,Response"), "見出し"),
                             (good.replace(",FALSE,REQUIRED", ",,REQUIRED"), "必須"),
                             (good.replace(",FALSE,", ",yes,"), "回答"),
                             (good + "PSL_X,A,TRUE,SINGLE_CHOICE,x\nPSL_X,B,TRUE,SINGLE_CHOICE,x\n", "複数"),
                             (header + "\nPSL_Y,,,OPTIONAL,x\n", "回答がありません")):
            with self.subTest(message=message):
                (root / "data_safety.csv").write_text(bad)
                with self.assertRaisesRegex(StoreError, message):
                    play_safety_labels(root)
        (root / "data_safety.csv").write_text(good)
        labels, counts = play_safety_labels(root)
        self.assertEqual(counts, {"rows": 2, "answered": 1})
        self.assertEqual(self.adapter.send_safety_labels(labels), {"state": "sent_not_read_back"})
        self.assertEqual(self.play.bodies, [{"safetyLabels": good}])
        self.assertEqual(self.play.writes[-1], ("POST", "/androidpublisher/v3/applications/com.example.app/dataSafety"))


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


class GoogleAuthTests(unittest.TestCase):
    """A service account key becomes Play API tokens in this process; nothing of the key is ever shown."""

    @classmethod
    def setUpClass(cls):
        import subprocess
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        subprocess.run(["openssl", "genrsa", "-out", str(cls.folder / "key.pem"), "2048"],
                       check=True, capture_output=True)
        subprocess.run(["openssl", "rsa", "-in", str(cls.folder / "key.pem"), "-pubout", "-out", str(cls.folder / "pub.pem")],
                       check=True, capture_output=True)
        cls.pem = (cls.folder / "key.pem").read_text()
        cls.account = {"type": "service_account", "client_email": "uploader@example-project.iam.gserviceaccount.com",
                       "private_key_id": "kid-1", "private_key": cls.pem, "token_uri": "https://oauth2.googleapis.com/token"}

    def token_response(self, value="ya29.first", expires=3599):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(
            {"access_token": value, "expires_in": expires, "token_type": "Bearer"}).encode()
        return response

    def google_client(self, supplied):
        with patch.dict(os.environ, {"PLAY_KEY": supplied}):
            instance = Client("https://androidpublisher.googleapis.com", {"auth_env": "PLAY_KEY"})
        instance.opener = MagicMock()
        if instance.minter:
            instance.minter.opener = instance.opener
        return instance

    def test_the_json_itself_or_its_path_is_accepted_and_a_plain_token_still_works(self):
        from stores import GoogleMinter
        self.assertIsInstance(self.google_client(json.dumps(self.account)).minter, GoogleMinter)
        path = self.folder / "account.json"
        path.write_text(json.dumps(self.account))
        self.assertIsInstance(self.google_client(str(path)).minter, GoogleMinter)
        with patch.dict(os.environ, {"PLAY_KEY": "ya29.minted-by-a-runner"}):
            plain = Client("https://androidpublisher.googleapis.com", {"auth_env": "PLAY_KEY"})
        self.assertIsNone(plain.minter)
        self.assertEqual("ya29.minted-by-a-runner", plain.token)

    def test_a_key_path_that_names_no_file_is_refused_and_never_sent_as_a_token(self):
        from stores import play_credential_kind
        missing = self.folder / "moved" / "play-account.json"
        for supplied in (str(missing), "~/no-such-folder/key.json", "./keys/play.JSON", "keys/play.json"):
            with self.subTest(supplied=supplied):
                with self.assertRaises(StoreError) as caught:
                    self.google_client(supplied)
                for part in ("moved", "no-such-folder", "keys", ".json", ".JSON"):
                    self.assertNotIn(part, str(caught.exception))
                kind, problem = play_credential_kind(supplied)
                self.assertEqual("invalid", kind)
                self.assertNotIn(supplied, problem)
        self.assertEqual(("token", ""), play_credential_kind("ya29.minted-by-a-runner"))

    def test_a_wrong_json_is_refused_without_showing_any_of_it(self):
        for broken in ({**self.account, "type": "authorized_user"}, {**self.account, "private_key": "not a key"},
                       {**self.account, "client_email": ""}, {**self.account, "token_uri": "https://evil.example.com/token"}):
            with self.subTest(broken=sorted(set(broken.items()) ^ set(self.account.items()))):
                with self.assertRaises(StoreError) as caught:
                    self.google_client(json.dumps(broken))
                self.assertNotIn("BEGIN", str(caught.exception))
                self.assertNotIn("example", str(caught.exception))
        with self.assertRaises(StoreError) as caught:
            self.google_client('{"type": "service_account", "private_key": "-----BEGIN PRIVATE KEY-----')
        self.assertNotIn("BEGIN", str(caught.exception))

    def test_the_signed_assertion_goes_only_to_googles_token_endpoint_and_verifies(self):
        import base64
        import subprocess
        client = self.google_client(json.dumps(self.account))
        client.opener.open.return_value = self.token_response()
        self.assertEqual("ya29.first", client.token)
        request = client.opener.open.call_args.args[0]
        self.assertEqual("https://oauth2.googleapis.com/token", request.full_url)
        self.assertIsNone(request.get_header("Authorization"))
        form = dict(pair.split("=", 1) for pair in request.data.decode().split("&"))
        self.assertEqual("urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer", form["grant_type"])
        header, claims, signature = form["assertion"].split(".")

        def decode(part):
            return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))

        self.assertEqual({"alg": "RS256", "typ": "JWT", "kid": "kid-1"}, json.loads(decode(header)))
        body = json.loads(decode(claims))
        self.assertEqual(("https://www.googleapis.com/auth/androidpublisher", "https://oauth2.googleapis.com/token", 3600),
                         (body["scope"], body["aud"], body["exp"] - body["iat"]))
        (self.folder / "sig").write_bytes(decode(signature))
        verified = subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(self.folder / "pub.pem"),
                                   "-signature", str(self.folder / "sig")], input=f"{header}.{claims}".encode(),
                                  capture_output=True)
        self.assertEqual(0, verified.returncode)

    def test_the_token_is_kept_until_shortly_before_it_expires(self):
        client = self.google_client(json.dumps(self.account))
        clock = [1000.0]
        client.minter.clock = lambda: clock[0]
        client.opener.open.side_effect = [self.token_response("ya29.first", 3599), self.token_response("ya29.second")]
        self.assertEqual("ya29.first", client.token)
        clock[0] += 3000
        self.assertEqual("ya29.first", client.token)
        clock[0] += 500
        self.assertEqual("ya29.second", client.token)
        self.assertEqual(2, client.opener.open.call_count)

    def test_a_refused_token_is_made_again_once_and_the_call_repeated(self):
        client = self.google_client(json.dumps(self.account))
        answer = MagicMock()
        answer.__enter__.return_value.read.return_value = b'{"releases": []}'
        refused = HTTPError("https://androidpublisher.googleapis.com/x", 401, "secret-body", {}, io.BytesIO())
        client.opener.open.side_effect = [self.token_response("ya29.first"), refused,
                                          self.token_response("ya29.second"), answer]
        self.assertEqual({"releases": []}, client.request("/androidpublisher/v3/applications/a/tracks/production/releases"))
        self.assertEqual("Bearer ya29.second", client.opener.open.call_args.args[0].get_header("Authorization"))
        client.opener.open.side_effect = [refused, self.token_response("ya29.third"), refused]
        with self.assertRaises(StoreError) as caught:
            client.request("/androidpublisher/v3/applications/a/edits", "POST", {})
        self.assertEqual(401, caught.exception.status)
        self.assertFalse(caught.exception.uncertain)

    def test_a_token_endpoint_refusal_names_no_part_of_the_key(self):
        client = self.google_client(json.dumps(self.account))
        client.opener.open.side_effect = HTTPError("https://oauth2.googleapis.com/token", 400, "invalid_grant", {}, io.BytesIO())
        with self.assertRaises(StoreError) as caught:
            client.token
        self.assertIn("HTTP 400", str(caught.exception))
        for part in ("BEGIN", "uploader", "kid-1"):
            self.assertNotIn(part, str(caught.exception))

    def test_a_large_bundle_gets_time_in_proportion_to_its_size(self):
        client = self.google_client("ya29.minted-by-a-runner")
        client.opener.open.return_value.__enter__.return_value.read.return_value = b"{}"
        small, large = self.folder / "small.aab", self.folder / "large.aab"
        small.write_bytes(b"x")
        large.write_bytes(b"x" * (64 * 1024 * 1024))
        timeouts = []
        for artifact in (small, large):
            client.request("/upload/androidpublisher/v3/applications/a/edits/1/bundles", "POST",
                           media=(artifact, "application/octet-stream"))
            timeouts.append(client.opener.open.call_args.kwargs["timeout"])
        self.assertEqual(120, timeouts[0])
        self.assertGreater(timeouts[1], 300)


class ReviewSigninTests(unittest.TestCase):
    def test_a_reference_with_spaces_around_it_is_still_a_reference(self):
        from stores import review_signin_from_env
        with patch.dict(os.environ, {"LAUNCHTOWER_REVIEW_SIGNIN_NAME": "  op://vault/item/name",
                                     "LAUNCHTOWER_REVIEW_SIGNIN_PASSWORD": "example-password"}):
            with self.assertRaisesRegex(StoreError, "認証ランナー"):
                review_signin_from_env()


class PlayCredentialPreflightTests(unittest.TestCase):
    """doctor and preflight read only the shape of the key, offline, and never show any of it."""

    def test_the_shape_is_checked_offline_and_nothing_of_it_is_shown(self):
        from preflight import auth_checks
        release = {"platform": "android", "track": "production"}
        target = {"auth_env": "PLAY_KEY", "bundle": "com.example.app"}
        account = {"type": "service_account", "client_email": "uploader@example-project.iam.gserviceaccount.com",
                   "private_key": "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n"}
        with patch.dict(os.environ, {"PLAY_KEY": json.dumps(account)}), patch("stores.build_opener") as network:
            good = auth_checks(target, release)[0]
        network.assert_not_called()
        self.assertEqual(("pending", "credential_present"), (good["state"], good["outcome"]))
        self.assertIn("形を確かめました", good["message"])
        with patch.dict(os.environ, {"PLAY_KEY": json.dumps({**account, "type": "authorized_user"})}):
            bad = auth_checks(target, release)[0]
        self.assertEqual(("blocked", "unreadable"), (bad["state"], bad["outcome"]))
        for row in (good, bad):
            for part in ("BEGIN", "uploader", "AAAA"):
                self.assertNotIn(part, row["message"])
        with patch.dict(os.environ, {}, clear=True):
            missing = auth_checks({}, release)[0]
        self.assertIn("op run", missing["message"])
