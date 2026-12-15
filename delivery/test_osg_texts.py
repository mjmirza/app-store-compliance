import json
import tempfile
import unittest
from pathlib import Path

import osg_texts
from assets import MANIFEST

SLOT = "02_images/screenshots/apple/iphone"


def entry(locale, order, texts, language=None, base="en"):
    return {"file": f"{SLOT}/{locale}/{locale}_{order:02d}_board.png", "width": 1320, "height": 2868, "bytes": 1,
            "sha256": "0" * 64, "locale": locale, "order": order,
            "osg": {"board": order, "baseLocale": base, "language": language or locale, "texts": texts}}


def write(pack, images):
    path = Path(pack) / MANIFEST
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"images": images}, ensure_ascii=False), encoding="utf-8")


class ReportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.pack = Path(temporary.name)

    def report(self, images, platform="ios"):
        write(self.pack, images)
        return osg_texts.osg_report(self.pack, platform)

    def rules(self, report, key):
        return [row["rule"] for row in report[key]]

    def test_nothing_without_osg(self):
        self.assertEqual({}, osg_texts.osg_report(None, "ios"))
        self.assertEqual({}, osg_texts.osg_report(self.pack, "ios"))
        self.assertEqual({}, self.report([{"file": f"{SLOT}/en/a.png", "locale": "en", "order": 1}]))
        self.assertEqual(([], []), osg_texts.osg_lines({}))

    def test_clean_text_passes(self):
        report = self.report([
            entry("en", 1, [{"id": "t1", "text": "Start a timer in one tap", "fontFamily": "Inter"}]),
            entry("ja", 1, [{"id": "t1", "text": "ワンタップでタイマー開始", "fontFamily": "Noto Sans JP", "inherited": False}]),
        ])
        self.assertEqual({"checked": 2, "stops": [], "warnings": []}, report)
        stops, notes = osg_texts.osg_lines(report)
        self.assertEqual([], stops)
        self.assertIn("2 枚", notes[0])

    def test_price_and_ranking_stop(self):
        report = self.report([entry("en", 1, [{"id": "t1", "text": "Only $4.99", "fontFamily": "Inter"}]),
                              entry("en", 2, [{"id": "t2", "text": "The #1 timer app", "fontFamily": "Inter"}])])
        self.assertIn("BOTH-SCREENSHOT-PRICE", self.rules(report, "stops"))
        self.assertIn("BOTH-METADATA-DECORATION", self.rules(report, "stops"))
        self.assertTrue(all(row["file"].startswith(SLOT) and row["element"] for row in report["stops"]))
        stops, _ = osg_texts.osg_lines(report)
        self.assertIn("en_01_board.png（en、要素 t1）", "\n".join(stops))

    def test_untranslated_text_is_a_warning(self):
        report = self.report([
            entry("en", 1, [{"id": "t1", "text": "Start a timer", "fontFamily": "Inter"},
                            {"id": "t2", "text": "2.0", "fontFamily": "Inter"}]),
            entry("ja", 1, [{"id": "t1", "text": "Start a timer", "fontFamily": "Inter", "inherited": True},
                            {"id": "t2", "text": "2.0", "fontFamily": "Inter", "inherited": True}]),
        ])
        self.assertEqual([], report["stops"])
        rows = [row for row in report["warnings"] if row["rule"] == "OSG-TEXTS-UNTRANSLATED"]
        # A version number has no letter and needs no translation.
        self.assertEqual([("ja", "t1")], [(row["locale"], row["element"]) for row in rows])

    def test_empty_and_hidden_text_against_the_base_language(self):
        report = self.report([
            entry("en", 1, [{"id": "t1", "text": "Start a timer", "fontFamily": "Inter"},
                            {"id": "t2", "text": "Stop any time", "fontFamily": "Inter"}]),
            entry("ja", 1, [{"id": "t1", "text": " ", "fontFamily": "Inter", "inherited": False}]),
            entry("de", 2, [{"id": "t3", "text": "Ohne Basis", "fontFamily": "Inter", "inherited": False}]),
        ])
        self.assertEqual(["OSG-TEXTS-EMPTY", "OSG-TEXTS-HIDDEN"], self.rules(report, "warnings"))
        self.assertIn("t2", report["warnings"][1]["message"])

    def test_counts_are_noted(self):
        report = self.report([entry("en", 1, [{"id": "t1", "text": "Choose from 120 templates", "fontFamily": "Inter"}])])
        self.assertIn("OSG-TEXTS-COUNT", self.rules(report, "warnings"))

    def test_unreadable_entries_are_counted_not_guessed(self):
        broken = entry("en", 1, [{"id": "t1", "text": 3}])
        report = self.report([broken, {**entry("en", 2, []), "osg": "x"}])
        self.assertEqual({"checked": 0, "stops": [], "warnings": [report["warnings"][0]]}, report)
        self.assertIn("2 件", report["warnings"][0]["message"])

    def test_long_lists_are_cut_in_the_lines_only(self):
        report = self.report([entry("en", n, [{"id": "t", "text": "Only $1", "fontFamily": "Inter"}]) for n in range(1, 13)])
        self.assertEqual(12, len(report["stops"]))
        stops, _ = osg_texts.osg_lines(report)
        self.assertEqual(1 + osg_texts.SHOWN + 1, len(stops))
        self.assertIn("ほか 2 件", stops[-1])


if __name__ == "__main__":
    unittest.main()
