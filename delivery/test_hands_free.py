"""Steps that let a newly registered release move on without a person."""
import unittest

from workflow import draft_steps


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
