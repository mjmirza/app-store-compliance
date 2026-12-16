"""Asset Library upload and placement, against an in-memory App Store Connect."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

import apple_assets
from stores import StoreError

HOST = "https://store.blobstore.apple.com/part"


class FakeLibrary:
    def __init__(self, size, state="AWAITING_UPLOAD"):
        self.state = state
        self.processed = "PREPARE_FOR_SUBMISSION"
        self.operations = [self.part(0, size)]
        self.dimensions = {"width": 10, "height": 20}
        self.existing = []
        self.placed = []
        self.calls = []
        self.opener = MagicMock()
        self.ignore_ordering = False
        self.catalog = {
            "placementProfileGroups": [{"groupId": "PHONE"}],
            "placementTypes": [{"placementType": "APP_SCREENSHOT",
                                "specMappings": [{"placementGroup": "PHONE", "specs": ["spec"]}]}],
            "imageSpecs": [{"specId": "spec", "fileExtensions": [".png"], "maxFileSize": 1000,
                            "dimensions": {"minWidth": 10, "minHeight": 20}}],
        }

    @staticmethod
    def part(offset, length, url=HOST, method="PUT"):
        return {"offset": offset, "length": length, "url": url, "method": method,
                "requestHeaders": [{"name": "X-Part", "value": str(offset)}]}

    def attributes(self):
        return {"state": self.state, "uploadOperations": self.operations,
                "imageAsset": self.dimensions, "specId": "spec"}

    def elements(self, path, params=None):
        if path.endswith("/images"):
            # 既存の予約は reference（名前の先頭部分）を持ち、省くと新しい名前の予約として扱う。
            name = (params or {}).get("filter[referenceName]", "")
            return iter([item for item in self.existing
                         if name.startswith(item.get("reference", apple_assets.REFERENCE_PREFIX))])
        if path.endswith("RefData"):
            return iter([{"attributes": self.catalog}])
        return iter([{"id": "p-" + image, "relationships": {"image": {"data": {"id": image}}}}
                     for image in self.placed])

    def request(self, path, method="GET", data=None, params=None):
        self.calls.append((method, path, data))
        if path.endswith("/assetLibrary"):
            return {"data": {"id": "library"}}
        if path == "/v1/appAssetLibraryPlacements":
            image = data["data"]["relationships"]["image"]["data"]["id"]
            self.placed.append(image)
            return {"data": {"id": "p-" + image}}
        if path == "/v1/appAssetLibraryPlacementOrderingRequests":
            if not self.ignore_ordering:
                rows = data["data"]["relationships"]["orderedPlacements"]["data"]
                self.placed = [row["id"][2:] for row in rows]
            return {}
        if method == "PATCH":
            self.state = self.processed
            return {}
        return {"data": {"id": "image", "attributes": self.attributes()}}

    def writes(self):
        return [(method, path) for method, path, _ in self.calls if method != "GET"]


class AssetTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "shot.png"
        data = b"0123456789"
        path.write_bytes(data)
        self.image = {"path": str(path), "sha256": hashlib.sha256(data).hexdigest(),
                      "width": 10, "height": 20, "locale": "ja", "slot": "phone"}
        self.client = FakeLibrary(len(data))


class UploadTests(AssetTestCase):
    def upload(self):
        return apple_assets.upload(self.client, "library", self.image)

    def test_parts_are_sent_in_offset_order_with_their_bytes_and_headers(self):
        self.client.operations = [FakeLibrary.part(4, 6), FakeLibrary.part(0, 4)]
        self.assertEqual(self.upload(), ("image", "spec"))
        requests = [call.args[0] for call in self.client.opener.open.call_args_list]
        self.assertEqual([request.data for request in requests], [b"0123", b"456789"])
        self.assertEqual([request.get_header("X-part") for request in requests], ["0", "4"])
        self.assertIsNone(requests[0].get_header("Authorization"))
        self.assertEqual(self.client.writes()[-1], ("PATCH", "/v1/appAssetLibraryImages/image"))

    def test_untrusted_or_inconsistent_instructions_send_nothing(self):
        bad = {
            "foreign host": {"url": "https://example.com/part"},
            "lookalike host": {"url": "https://evilblobstore.apple.com/part"},
            "plain http": {"url": "http://store.blobstore.apple.com/part"},
            "credentials in url": {"url": "https://user:pass@store.blobstore.apple.com/part"},
            "other port": {"url": "https://store.blobstore.apple.com:8443/part"},
            "other method": {"method": "POST"},
            "gap": {"offset": 1, "length": 9},
            "past the end": {"length": 11},
            "empty": {"length": 0},
        }
        for name, change in bad.items():
            with self.subTest(name):
                self.client = FakeLibrary(10)
                self.client.operations = [{**FakeLibrary.part(0, 10), **change}]
                with self.assertRaisesRegex(StoreError, "転送指示"):
                    self.upload()
                self.client.opener.open.assert_not_called()
                self.assertNotIn("PATCH", [method for method, _ in self.client.writes()])

    def test_short_instructions_are_not_marked_uploaded(self):
        self.client.operations = [FakeLibrary.part(0, 4)]
        with self.assertRaisesRegex(StoreError, "サイズが一致しません"):
            self.upload()
        self.assertNotIn("PATCH", [method for method, _ in self.client.writes()])

    def test_transfer_failure_is_uncertain(self):
        self.client.opener.open.side_effect = OSError("reset")
        with self.assertRaises(StoreError) as caught:
            self.upload()
        self.assertTrue(caught.exception.uncertain)

    def test_image_changed_after_review_is_refused_before_any_request(self):
        Path(self.image["path"]).write_bytes(b"changed")
        with self.assertRaisesRegex(StoreError, "変更されました"):
            self.upload()
        self.assertEqual(self.client.calls, [])

    def test_finished_reservation_is_reused(self):
        self.client.state = "APPROVED"
        self.client.existing = [{"id": "image", "attributes": {"state": "APPROVED"}}]
        self.assertEqual(self.upload(), ("image", "spec"))
        self.assertEqual(self.client.writes(), [])
        self.client.opener.open.assert_not_called()

    def test_duplicate_reservations_stop(self):
        self.client.existing = [{"id": "a"}, {"id": "b"}]
        with self.assertRaisesRegex(StoreError, "複数"):
            self.upload()

    def test_new_reservation_uses_the_launch_tower_name(self):
        self.upload()
        created = [data for method, path, data in self.client.calls
                   if method == "POST" and path == "/v1/appAssetLibraryImages"]
        self.assertEqual(len(created), 1)
        name = created[0]["data"]["attributes"]["referenceName"]
        self.assertEqual(name, "LaunchTower " + self.image["sha256"])

    def test_reservation_made_under_the_old_name_is_reused(self):
        self.client.state = "APPROVED"
        self.client.existing = [{"id": "image", "reference": apple_assets.LEGACY_REFERENCE_PREFIX,
                                 "attributes": {"state": "APPROVED"}}]
        self.assertEqual(self.upload(), ("image", "spec"))
        self.assertEqual(self.client.writes(), [])
        self.client.opener.open.assert_not_called()

    def test_same_image_under_old_and_new_names_stops(self):
        self.client.existing = [{"id": "a"}, {"id": "b", "reference": apple_assets.LEGACY_REFERENCE_PREFIX}]
        with self.assertRaisesRegex(StoreError, "複数"):
            self.upload()
        self.assertEqual(self.client.writes(), [])

    def test_processing_state_and_size_are_read_back(self):
        self.client.processed = "PROCESSING"
        with self.assertRaisesRegex(StoreError, "PROCESSING"):
            self.upload()
        self.client = FakeLibrary(10)
        self.client.dimensions = {"width": 20, "height": 10}
        with self.assertRaisesRegex(StoreError, "サイズが一致しません"):
            self.upload()


class SyncTests(AssetTestCase):
    def sync(self, images=None, groups=None):
        images = [self.image] if images is None else images
        target = {"placement_groups": {"phone": "PHONE"} if groups is None else groups}
        apple_assets.sync(self.client, "app", {"ja": "loc"}, target, images)

    def placement_writes(self):
        return [path for _, path in self.client.writes() if "Placement" in path]

    def test_new_image_is_uploaded_and_placed_once(self):
        self.sync()
        self.assertEqual(self.client.placed, ["image"])
        self.assertEqual(self.placement_writes(), ["/v1/appAssetLibraryPlacements"])

    def test_the_group_is_read_from_the_picture_size_when_none_is_set(self):
        self.sync(groups={})
        self.assertEqual(self.client.placed, ["image"])

    def test_an_unclear_group_is_never_guessed(self):
        mappings = self.client.catalog["placementTypes"][0]["specMappings"]
        mappings.append({"placementGroup": "OTHER", "specs": ["spec"]})
        self.client.catalog["placementProfileGroups"].append({"groupId": "OTHER"})
        with self.assertRaisesRegex(StoreError, "複数あります"):
            self.sync(groups={})
        self.client.catalog["imageSpecs"][0]["dimensions"]["minWidth"] = 11
        with self.assertRaisesRegex(StoreError, "画像のサイズ"):
            self.sync(groups={})
        self.assertEqual([], self.client.writes())

    def test_second_run_places_nothing_again(self):
        self.client.state = "APPROVED"
        self.client.placed = ["image"]
        self.sync()
        self.assertEqual(self.placement_writes(), [])

    def test_unknown_image_in_the_slot_is_never_replaced(self):
        self.client.placed = ["someone-else"]
        with self.assertRaisesRegex(StoreError, "別の画像"):
            self.sync()
        self.assertEqual(self.client.placed, ["someone-else"])
        self.assertEqual(self.placement_writes(), [])

    def test_slot_mapping_must_match_the_images(self):
        for images, groups in (([], {}), ([self.image], {"tablet": "PHONE"}),
                               ([self.image, {**self.image, "slot": "tablet"}], {"phone": "PHONE", "tablet": "PHONE"})):
            with self.subTest(groups=groups), self.assertRaisesRegex(StoreError, "配置グループ"):
                self.sync(images, groups)
        self.assertEqual(self.client.calls, [])

    def test_retired_group_stops_before_upload(self):
        with self.assertRaisesRegex(StoreError, "現行仕様"):
            self.sync(groups={"phone": "RETIRED"})
        self.assertEqual(self.client.writes(), [])

    def test_image_outside_the_spec_stops_before_upload(self):
        for change in ({"width": 11}, {"height": 21}):
            with self.subTest(change=change), self.assertRaisesRegex(StoreError, "画像仕様"):
                self.sync([{**self.image, **change}])
        self.client.catalog["imageSpecs"][0]["maxFileSize"] = 9
        with self.assertRaisesRegex(StoreError, "画像仕様"):
            self.sync()
        self.assertEqual(self.client.writes(), [])

    def test_order_that_does_not_read_back_is_an_error(self):
        second = Path(self.image["path"]).with_name("second.png")
        second.write_bytes(b"abcdefghij")
        self.client.state = "APPROVED"
        self.client.placed = ["second", "first"]
        self.client.ignore_ordering = True
        identifiers = iter([("first", "spec"), ("second", "spec")])
        original = apple_assets.upload
        apple_assets.upload = lambda *args: next(identifiers)
        self.addCleanup(setattr, apple_assets, "upload", original)
        with self.assertRaisesRegex(StoreError, "掲載順"):
            self.sync([self.image, {**self.image, "path": str(second)}])
        self.assertEqual(self.placement_writes(), ["/v1/appAssetLibraryPlacementOrderingRequests"])


if __name__ == "__main__":
    unittest.main()
