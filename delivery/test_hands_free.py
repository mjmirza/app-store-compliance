"""Steps that let a newly registered release move on without a person."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from stores import Apple, StoreError
from workflow import draft_steps


class DraftClient:
    """App Store Connect's version languages, in memory. Apple returns null for an empty optional field."""
    def __init__(self):
        self.rows, self.writes = {}, []

    def elements(self, path, params=None):
        return iter([{"id": locale, "attributes": {"locale": locale, **fields}} for locale, fields in self.rows.items()])

    def request(self, path, method="GET", data=None, params=None):
        self.writes.append((method, path))
        fields = dict(data["data"]["attributes"])
        locale = fields.pop("locale", None) or path.rsplit("/", 1)[-1]
        self.rows.setdefault(locale, {}).update({key: value or None for key, value in fields.items()})
        return {"data": {"id": locale}}


class FirstDraftTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.adapter = Apple.__new__(Apple)
        self.adapter.target, self.adapter.app, self.adapter.client = {"locales": ["ja", "en-US"]}, "12", DraftClient()
        for locale in ("ja", "en-US"):
            self.write(locale, description="text", keywords="word", support_url="https://example.com/", promotional_text="")

    def write(self, locale, **fields):
        (self.folder / locale).mkdir(exist_ok=True)
        for name, value in fields.items():
            (self.folder / locale / f"{name}.txt").write_text(value)

    def draft(self):
        with patch.object(self.adapter, "status", return_value={"state": "PREPARE_FOR_SUBMISSION", "version_id": "v"}), \
             patch("apple_assets.sync"):
            return self.adapter.sync_draft({"metadata": str(self.folder)}, [])

    def test_missing_languages_are_added_once_and_an_empty_optional_field_is_not_a_difference(self):
        self.assertEqual(["en-US", "ja"], self.draft()["localizations"])
        self.assertEqual(2, len(self.adapter.client.writes))
        self.draft()
        self.assertEqual(2, len(self.adapter.client.writes))

    def test_emptying_a_field_clears_it_in_the_store(self):
        self.write("ja", promotional_text="sale")
        self.draft()
        self.write("ja", promotional_text="")
        self.draft()
        self.assertIsNone(self.adapter.client.rows["ja"]["promotionalText"])

    def test_no_language_is_added_while_any_copy_is_incomplete(self):
        self.write("en-US", description="")
        with self.assertRaisesRegex(StoreError, "en-US"):
            self.draft()
        self.assertEqual([], self.adapter.client.writes)


class ReviewDraftTests(unittest.TestCase):
    def test_a_version_is_not_added_to_review_before_its_listing_was_saved(self):
        for saved in (False, True):
            state = {"intake": {"saved_at": None}, "checks": [{"name": "metadata", "state": "pass"}, {"name": "screenshots", "state": "pass"}],
                     "draft_settings": {"api_ready": True, "upload_ready": True, "listing_verified": saved}}
            release = {"id": "app/ios/1.0.0/1/production", "platform": "ios", "track": "production", "version": "1.0.0", "build": "1"}
            codes = {step["code"] for step in draft_steps(release, state, {"state": "PREPARE_FOR_SUBMISSION", "build": "1"}, "production")}
            self.assertEqual(saved, "review_draft" in codes)
            self.assertEqual(not saved, "apple_draft" in codes)


class FirstAppleVersionTests(unittest.TestCase):
    def codes(self, store_state):
        state = {"intake": {"saved_at": None}, "checks": [{"name": "artifact", "state": "pass"}], "draft_settings": {
            "api_ready": True, "upload_ready": True, "listing_verified": False, "play_staging": False}}
        release = {"id": "app/ios/1.0.0/1/production", "platform": "ios", "track": "production", "version": "1.0.0", "build": "1"}
        return {step["code"] for step in draft_steps(release, state, {"state": store_state, "outcome": "observed"}, "production")}

    def test_the_upload_is_offered_before_the_store_has_the_version(self):
        self.assertIn("upload_build", self.codes("registration_required"))
        self.assertIn("upload_build", self.codes("PREPARE_FOR_SUBMISSION"))

    def test_nothing_is_uploaded_to_a_version_under_review_or_before_the_store_was_read(self):
        self.assertNotIn("upload_build", self.codes("WAITING_FOR_REVIEW"))
        self.assertNotIn("upload_build", self.codes(None))


if __name__ == "__main__":
    unittest.main()
