import argparse
import json
from pathlib import Path
import tempfile
import unittest

from launchtower import ROOT, database, execute, fetch, save_config
import locale_check


class LocaleEditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        context = database(self.folder)
        self.db = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        save_config(self.db, "profiles", {"id": "fixture", "name": "Fixture", "repo": str(ROOT), "targets": {
            "android": {"platform": "android", "bundle": "org.example.fixture", "locales": ["ja-JP"], "build_method": "ci"},
            "ios": {"platform": "ios", "bundle": "org.example.fixture", "locales": ["ja"], "build_method": "ci"}}})

    def call(self, platform=None, add=(), remove=()):
        return execute(self.folder, self.db, argparse.Namespace(
            command="locales", app="fixture", platform=platform, add=list(add), remove=list(remove)))["locales"]

    def saved(self):
        return {name: target["locales"] for name, target in fetch(self.db, "profiles", "fixture")["targets"].items()}

    def test_without_options_it_only_shows_the_languages(self):
        shown = self.call()
        self.assertEqual(({"android": ["ja-JP"], "ios": ["ja"]}, []), (shown["targets"], shown["changes"]))

    def test_a_language_is_added_to_each_store_in_that_stores_code(self):
        shown = self.call(add=["en-US", "ja-JP"])  # 登録済みの言語は足さない。
        self.assertEqual(["android: +en-US", "ios: +en-US"], shown["changes"])
        self.assertEqual({"android": ["ja-JP", "en-US"], "ios": ["ja", "en-US"]}, self.saved())
        with tempfile.TemporaryDirectory() as listing:
            for name in ("ja-JP", "en-US"):
                (Path(listing) / name).mkdir()
            self.assertEqual([], locale_check.check(listing, self.saved()["android"], "android"))

    def test_one_platform_can_be_changed_alone_and_a_language_removed(self):
        self.call(platform="android", add=["en"])
        self.assertEqual({"android": ["ja-JP", "en-US"], "ios": ["ja"]}, self.saved())
        self.assertEqual(["android: -en-US"], self.call(platform="android", remove=["en-US"])["changes"])
        self.assertEqual({"android": ["ja-JP"], "ios": ["ja"]}, self.saved())

    def test_what_cannot_be_taken_changes_nothing(self):
        before = json.dumps(self.saved())
        for options in ({"add": ["xx-YY"]}, {"remove": ["ja"]}, {"remove": ["en-US"]}, {"add": ["en-US"], "remove": ["fr-FR"]},
                        {"platform": "macos", "add": ["en-US"]}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.call(**options)
            self.assertEqual(before, json.dumps(self.saved()))


if __name__ == "__main__":
    unittest.main()
