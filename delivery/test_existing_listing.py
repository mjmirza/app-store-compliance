"""What `go` takes from an app folder by itself: Xcode 27's project file, the texts and the pictures that are already there."""
from pathlib import Path
import tempfile
import unittest

import autopilot
import build_settings
import device_import
import existing_listing
import launchtower
import repo_hints
import start
import xcproj

PROJECT = """{
  // Xcode 27
  "configurations": ["Debug", "Release"],
  "targets": [
    {"name": "Sample (iOS)", "product-type": "application", "build-settings": {
      "SDKROOT": "iphoneos", "PRODUCT_BUNDLE_IDENTIFIER": "com.example.sample", "CODE_SIGN_STYLE": "Automatic",
      "MARKETING_VERSION": "1.0", "MARKETING_VERSION[config=Release]": "1.2", "CURRENT_PROJECT_VERSION": "3",
      "INFOPLIST_KEY_CFBundleDisplayName": "Sample", "TARGETED_DEVICE_FAMILY": "1,2",
      "INFOPLIST_KEY_ITSAppUsesNonExemptEncryption": "NO",
      "INFOPLIST_KEY_LSApplicationCategoryType": "public.app-category.photography",
      "OTHER_LDFLAGS": ["-framework", "SafariServices",],
    },},
    {"name": "Sample Extension", "product-type": "app-extension", "build-settings": {
      "SDKROOT": "iphoneos", "PRODUCT_BUNDLE_IDENTIFIER": "com.example.sample.Extension",
      "INFOPLIST_KEY_CFBundleDisplayName": "Sample Extension",
    },},
  ],
}
"""


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name).resolve() / "app"
        self.repo.mkdir()

    def write(self, name, text=""):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path


class XcodeJsonTests(Case):
    def test_the_json_project_file_answers_what_the_older_one_does(self):
        self.write("Sample.xcodeproj/project.xcproj", PROJECT)
        found = {key: row["value"] for key, row in repo_hints.find(self.repo).items()}
        self.assertEqual({"platforms": "ios", "name": "Sample", "bundle": "com.example.sample", "framework": "xcode", "build": "3",
                          "apple_category": "PHOTO_AND_VIDEO", "encryption": "exempt"},
                         {key: found.get(key) for key in ("platforms", "name", "bundle", "framework", "build", "apple_category", "encryption")})
        target = {"platform": "ios", "bundle": "com.example.sample", "build_method": "xcode", "team_id": "ABCDE12345"}
        derived = build_settings.derive(self.repo, target, self.repo / "out")
        self.assertEqual(("Sample (iOS)", []), (derived["values"]["scheme"], derived["open"]))

    def test_a_condition_goes_to_its_own_configuration(self):
        rows = build_settings.objects(xcproj.as_pbxproj(PROJECT))
        self.assertEqual("1.2", build_settings.release_settings(rows, rows["T0"])["MARKETING_VERSION"])
        self.assertEqual(["-framework", "SafariServices"], build_settings.release_settings(rows, rows["T0"])["OTHER_LDFLAGS"])

    def test_encryption_is_not_answered_by_a_missing_or_different_key(self):
        for old, new in (('"INFOPLIST_KEY_ITSAppUsesNonExemptEncryption": "NO",', ""), ('Encryption": "NO"', 'Encryption": "YES"')):
            self.write("Sample.xcodeproj/project.xcproj", PROJECT.replace(old, new))
            self.assertNotIn("encryption", repo_hints.find(self.repo))

    def test_a_broken_file_answers_nothing(self):
        for text in ("", "{", "[]", '{"targets": 1}'):
            self.assertEqual("", xcproj.as_pbxproj(text))


class ListingTests(Case):
    def setUp(self):
        super().setUp()
        self.listing = self.repo.parent / "listing"
        for locale in ("ja", "en-US"):
            for name in ("name", "subtitle", "description", "privacy_url"):
                path = self.listing / locale / f"{name}.txt"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("")
        (self.listing / "review_information").mkdir()
        (self.listing / "review_information/notes.txt").write_text("")

    def fill(self):
        return {row["file"]: row["from"] for row in existing_listing.fill(self.repo, "ios", ["ja", "en-US"], self.listing)}

    def text(self, name):
        return (self.listing / name).read_text().strip()

    def test_only_an_app_store_text_fills_an_empty_file(self):
        self.write("store/listing.ja.md", "# ストア掲載文\n\n## 名称\n\nほかのストア\n")
        self.write("store/safari/listing.ja.md", "# App Store掲載文\n\n## 名称\n\nサンプル\n\n## 説明\n\n一行目\n\n- 二行目\n\n## キーワード\n\na,b\n")
        self.write("store/safari/listing.en.md", "# App Store listing\n\n## Name\n\nSample\n\n## Subtitle\n\nShort\n")
        self.write("store/review.md", "# 下書き\n\n## App Review Information のメモ\n\nOpen the app.\n\n## メモ\n\nほか\n")
        self.write("docs/release.md", "- プライバシーポリシーURL: `https://example.com/privacy`\n"
                                      "- プライバシーポリシーURL: `docs/a.md`。[申告](https://example.com/other)\n"
                                      "- プライバシーポリシーURL（`docs/a.md`）とサポートURL（`https://example.com/help`）\n")
        (self.listing / "en-US/subtitle.txt").write_text("Mine")
        filled = self.fill()
        self.assertEqual(("サンプル", "一行目\n\n- 二行目", "Sample", "Mine", "Open the app.", "https://example.com/privacy"),
                         tuple(map(self.text, ("ja/name.txt", "ja/description.txt", "en-US/name.txt", "en-US/subtitle.txt",
                                               "review_information/notes.txt", "ja/privacy_url.txt"))))
        self.assertEqual("store/safari/listing.ja.md", filled["ja/name.txt"])
        self.assertNotIn("ja/keywords.txt", filled)  # no such file in this listing
        self.assertEqual({}, self.fill())

    def test_two_places_that_disagree_fill_nothing(self):
        self.write("fastlane/metadata/ja/name.txt", "A")
        self.assertEqual("A", existing_listing.find(self.repo, "ios", ["ja"])["ja/name.txt"][0])
        self.write("docs/listing.ja.md", "# App Store\n\n## 名称\n\nB\n")
        self.assertNotIn("ja/name.txt", self.fill())

    def test_google_play_texts_come_from_their_own_folder(self):
        self.write("fastlane/metadata/android/ja-JP/title.txt", "サンプル")
        self.assertEqual({"ja-JP/name.txt"}, set(existing_listing.find(self.repo, "android", ["ja-JP"])))
        self.assertEqual({}, existing_listing.find(self.repo, "ios", ["ja"]))

    def test_a_policy_with_an_address_is_named_without_the_address(self):
        self.write("docs/PRIVACY_POLICY.md", "お問い合わせ")
        self.assertIsNone(existing_listing.policy_with_contact(self.repo))
        self.write("docs/PRIVACY_POLICY.md", "連絡先: support@example.com")
        self.assertEqual("docs/PRIVACY_POLICY.md", existing_listing.policy_with_contact(self.repo))

    def test_pictures_are_found_by_store_and_language(self):
        self.write("store/safari/screenshots/ja/iphone-6.9/01-choose.png")
        self.write("store/screenshots/en/01-choose.png")
        self.assertEqual([(self.repo / "store/safari/screenshots/ja/iphone-6.9", "ja")],
                         existing_listing.screenshot_folders(self.repo, ["ja", "en-US"]))
        self.assertEqual([], existing_listing.screenshot_folders(self.repo, ["ja", "en-US"], "macos"))

    def test_a_documented_policy_url_is_recommended_as_the_existing_page(self):
        self.write("Sample.xcodeproj/project.xcproj", PROJECT)
        self.assertNotIn("pages_place", repo_hints.find(self.repo))
        self.write("docs/release.md", "Privacy Policy URL: https://example.com/privacy")
        self.assertEqual("existing", repo_hints.find(self.repo)["pages_place"]["value"])
        rows = {row["key"]: row["value"] for row in start.proposal({"answers": {"repo": str(self.repo)}})}
        self.assertEqual("existing", rows["pages_place"])

    def test_a_described_picture_is_taken_and_a_repeated_number_is_refused(self):
        folder = self.write("shots/01-choose.png").parent
        self.write("shots/02-no-alpha.png")
        self.assertEqual(["01"], list(device_import.discover(folder)[0][None]))
        self.write("shots/01.png")
        with self.assertRaisesRegex(ValueError, "番号 01"):
            device_import.discover(folder)


class SigningTests(unittest.TestCase):
    def test_what_store_signing_lacks_is_named(self):
        output = (b"Your session has expired. Please log in.\n"
                  b'error: exportArchive No signing certificate "Mac Installer Distribution" found\n'
                  + b"error: exportArchive No profiles for 'com.example.app' were found\n" * 2)
        cause, step = launchtower.signing_gaps(output)
        for word in ("（com.example.app）", "Mac Installer Distribution", "サインインが切れています"):
            self.assertIn(word, cause)
        self.assertTrue(step.startswith("XcodeのSettings → Apple Accountsでサインインし直す"))
        self.assertIsNone(launchtower.signing_gaps(b"error: other\nYour session has expired. Please log in."))

    def test_a_build_that_stopped_at_signing_is_the_persons_work(self):
        step = {"code": "artifact", "owner": "operator", "reason": "まだありません"}
        self.assertEqual("agent", autopilot.who(step, {}))
        cause = launchtower.signing_gaps(b"No profiles for 'com.example.app' were found")[0]
        self.assertEqual("person", autopilot.who({**step, "reason": f"前回のビルドは失敗しました。{cause}"}, {}))


if __name__ == "__main__":
    unittest.main()
