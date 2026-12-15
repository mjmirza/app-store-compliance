import argparse
import json
import struct
import tempfile
import unittest
import zlib
from datetime import date
from pathlib import Path

import creative_assets
from creative_assets import check, check_file, jpeg_size, specs
from launchtower import database, execute

PNG = b"\x89PNG\r\n\x1a\n"
HEADER = (3840, 1646)
SEARCH = (3840, 2560)
UNIVERSAL = (5244, 2950)


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(width, height, color=2, trns=False):
    """A PNG with a valid header and checksums. The pixel data is one empty zlib stream: the checks read the header."""
    data = PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0))
    if trns:
        data += chunk(b"tRNS", b"\0")
    return data + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b"")


def jpeg(width, height):
    app = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\0" + bytes(9)
    frame = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + bytes([1, 0x11, 0])
    return b"\xff\xd8" + app + frame + b"\xff\xda" + bytes(8) + b"\xff\xd9"


class Pack(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def place(self, placement, name, data):
        folder = self.root / "02_images" / "creative" / placement
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
        return folder / name

    def check(self):
        return check(self.root)

    def names(self, report, placement=None):
        return {(item["placement"], file["file"], file["state"])
                for item in report["placements"] if placement in (None, item["placement"]) for file in item["files"]}


class DataTests(unittest.TestCase):
    def raw(self):
        return json.loads(creative_assets.DATA.read_text(encoding="utf-8"))["creative_assets"]

    def test_every_entry_names_apples_page_and_the_day_it_was_read(self):
        self.assertEqual({"header", "search", "universal"}, {item["placement"] for item in self.raw()})
        for entry in self.raw():
            self.assertTrue(entry["source_url"].startswith("https://developer.apple.com/"), entry["id"])
            self.assertEqual("verified", entry["status"], entry["id"])
            self.assertTrue(entry["verified_on"] and entry["source_note"], entry["id"])

    def test_the_real_data_loads_whole_with_the_values_of_the_page(self):
        table, stale, problem = specs(date(2026, 12, 9))
        self.assertIsNone(problem)
        self.assertFalse(stale)
        self.assertEqual((3840, 1646), table["header"]["exact"])
        self.assertEqual([".png"], table["header"]["extensions"])
        self.assertEqual(((1920, 1280), (3840, 2560)), (table["search"]["min"], table["search"]["max"]))
        self.assertEqual([".jpeg", ".jpg", ".png"], table["search"]["extensions"])
        self.assertEqual((5244, 2950), table["universal"]["exact"])
        self.assertEqual([".png"], table["universal"]["extensions"])

    def test_no_entry_states_what_a_device_crops(self):
        for entry in self.raw():
            self.assertFalse([key for key in entry if "crop" in key.lower() or "iphone" in key.lower()], entry["id"])

    def test_an_unreadable_file_or_an_unverified_entry_states_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "specs.json"
            path.write_text("{", encoding="utf-8")
            self.assertEqual(({}, False, creative_assets.UNREADABLE), specs(path=path))
            raw = {"creative_assets": [{**entry, "status": "unverified"} for entry in self.raw()]}
            path.write_text(json.dumps(raw), encoding="utf-8")
            self.assertEqual(({}, False, creative_assets.UNREADABLE), specs(path=path))

    def test_an_old_read_is_reported_as_stale(self):
        self.assertTrue(specs(date(2027, 12, 9))[1])


class HeaderTests(Pack):
    def test_the_exact_size_is_accepted(self):
        self.place("header", "header.png", png(*HEADER))
        report = self.check()
        self.assertEqual("accepted", report["state"])
        self.assertEqual({("header", "header.png", "accepted")}, self.names(report))

    def test_one_pixel_off_in_any_direction_is_rejected(self):
        for width, height in ((3841, 1646), (3839, 1646), (3840, 1647), (3840, 1645)):
            with self.subTest(size=(width, height)):
                self.place("header", "header.png", png(width, height))
                report = self.check()
                self.assertEqual("rejected", report["state"])
                self.assertIn(f"{width}×{height}", report["placements"][0]["files"][0]["checks"][1]["message"])

    def test_a_jpeg_header_is_rejected_because_the_page_lists_png_only(self):
        self.place("header", "header.jpg", jpeg(*HEADER))
        report = self.check()
        self.assertEqual("rejected", report["state"])
        checks = {item["name"]: item["state"] for item in report["placements"][0]["files"][0]["checks"]}
        self.assertEqual({"extension": "rejected", "size": "accepted"}, checks)

    def test_an_alpha_channel_or_a_transparency_chunk_is_rejected(self):
        for name, data in (("rgba.png", png(*HEADER, color=6)), ("grey-alpha.png", png(*HEADER, color=4)),
                           ("trns.png", png(*HEADER, color=3, trns=True))):
            with self.subTest(name):
                self.place("header", name, data)
                self.assertIn("alpha", {item["name"] for item in self.check()["placements"][0]["files"][0]["checks"]
                                         if item["state"] == "rejected"})
                (self.root / "02_images" / "creative" / "header" / name).unlink()

    def test_a_header_alone_is_fine_and_nothing_is_reported_missing(self):
        self.place("header", "header.png", png(*HEADER))
        report = self.check()
        self.assertEqual(["header"], [item["placement"] for item in report["placements"]])
        self.assertFalse([note for note in report["notes"] if "ありません" in note and "置かれて" in note])


class SearchTests(Pack):
    def test_the_whole_range_at_3_by_2_is_accepted_in_png_and_jpeg(self):
        for size in ((1920, 1280), (3840, 2560), (2400, 1600)):
            for name, data in (("art.png", png(*size)), ("art.jpg", jpeg(*size)), ("art.jpeg", jpeg(*size))):
                with self.subTest(size=size, name=name):
                    path = self.place("search", name, data)
                    self.assertEqual("accepted", self.check()["state"])
                    path.unlink()

    def test_outside_the_range_or_off_3_by_2_is_rejected(self):
        for size in ((1919, 1280), (1920, 1279), (3841, 2560), (3840, 2561), (2400, 1601), (1920, 1281), (3000, 3000)):
            with self.subTest(size=size):
                path = self.place("search", "art.png", png(*size))
                self.assertEqual("rejected", self.check()["state"])
                path.unlink()

    def test_a_jpeg_has_no_alpha_check_and_a_png_with_alpha_is_rejected(self):
        self.place("search", "a.jpg", jpeg(1920, 1280))
        names = {item["name"] for item in self.check()["placements"][0]["files"][0]["checks"]}
        self.assertEqual({"extension", "size"}, names)
        self.place("search", "b.png", png(1920, 1280, color=6))
        self.assertEqual("rejected", self.check()["state"])

    def test_the_safe_area_of_a_search_image_is_given_as_the_maximum_size_only(self):
        self.place("search", "art.png", png(*SEARCH))
        note = [note for note in self.check()["notes"] if "x 836" in note][0]
        self.assertIn("Search results art", note)
        self.assertIn("小さい画像での値はAppleのページに書かれていません", note)


class UniversalTests(Pack):
    def test_the_universal_image_alone_is_accepted(self):
        self.place("universal", "universal.png", png(*UNIVERSAL))
        report = self.check()
        self.assertEqual("accepted", report["state"])
        self.assertEqual(["universal"], [item["placement"] for item in report["placements"]])

    def test_one_pixel_off_or_jpeg_is_rejected(self):
        self.place("universal", "u.png", png(5244, 2951))
        self.assertEqual("rejected", self.check()["state"])
        self.place("universal", "u.png", png(*UNIVERSAL))
        self.place("universal", "u.jpg", jpeg(*UNIVERSAL))
        self.assertEqual("rejected", self.check()["state"])

    def test_all_three_placements_are_checked_independently(self):
        self.place("header", "h.png", png(*HEADER))
        self.place("search", "s.jpg", jpeg(*SEARCH))
        self.place("universal", "u.png", png(5244, 2000))
        report = self.check()
        self.assertEqual({"header": "accepted", "search": "accepted", "universal": "rejected"},
                         {item["placement"]: item["state"] for item in report["placements"]})
        self.assertEqual("rejected", report["state"])


class NothingPlacedTests(Pack):
    def test_an_empty_pack_or_empty_folders_report_none_and_no_problem(self):
        self.assertEqual("none", self.check()["state"])
        (self.root / "02_images" / "creative" / "header").mkdir(parents=True)
        (self.root / "02_images" / "creative" / "header" / ".DS_Store").write_bytes(b"x")
        report = self.check()
        self.assertEqual(("none", []), (report["state"], report["placements"]))
        self.assertTrue(any("任意" in note for note in report["notes"]))

    def test_screenshots_elsewhere_in_the_pack_are_not_looked_at(self):
        folder = self.root / "02_images" / "screenshots" / "apple" / "iphone"
        folder.mkdir(parents=True)
        (folder / "shot-1.png").write_bytes(png(1290, 2796))
        self.assertEqual("none", self.check()["state"])

    def test_a_pack_that_is_not_a_folder_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "素材パックのフォルダ"):
            check(self.root / "missing")

    def test_a_folder_that_is_not_one_of_the_three_is_named_and_not_checked(self):
        self.place("banner", "x.png", png(10, 10))
        report = self.check()
        self.assertEqual("none", report["state"])
        self.assertTrue(any("banner" in note for note in report["notes"]))


class UnreadableTests(Pack):
    def test_a_broken_empty_or_mislabelled_file_is_unreadable_never_accepted(self):
        for name, data in (("a.png", png(*HEADER)[:-5]), ("b.png", b""), ("c.png", jpeg(*HEADER)),
                           ("d.png", PNG + bytes(40))):
            with self.subTest(name):
                path = self.place("header", name, data)
                report = self.check()
                self.assertEqual("unreadable", report["state"])
                path.unlink()

    def test_a_truncated_or_wrong_jpeg_is_unreadable(self):
        for data in (jpeg(1920, 1280)[:12], b"\xff\xd8\xff", png(1920, 1280), jpeg(0, 0)):
            with self.subTest(length=len(data)):
                path = self.place("search", "a.jpg", data)
                self.assertEqual("unreadable", self.check()["state"])
                path.unlink()

    def test_a_file_with_another_extension_is_rejected_without_being_read(self):
        self.place("search", "art.gif", b"GIF89a")
        report = self.check()
        self.assertEqual("rejected", report["state"])
        self.assertEqual(["extension"], [item["name"] for item in report["placements"][0]["files"][0]["checks"]])

    def test_a_file_over_the_read_guard_is_unreadable_and_not_read(self):
        path = self.place("header", "h.png", png(*HEADER))
        with open(path, "ab") as stream:
            stream.truncate(creative_assets.READ_LIMIT + 1)
        self.assertEqual("unreadable", self.check()["state"])

    def test_jpeg_size_reads_the_frame_header_after_other_segments(self):
        self.assertEqual((1920, 1280), jpeg_size(jpeg(1920, 1280)))
        with self.assertRaises(ValueError):
            jpeg_size(b"\xff\xd8")


class SpecStateTests(Pack):
    def test_with_unverified_data_nothing_is_called_accepted(self):
        self.place("header", "header.png", png(*HEADER))
        broken = self.root / "specs.json"
        broken.write_text("{", encoding="utf-8")
        report = check(self.root, path=broken)
        self.assertEqual("unverified", report["state"])
        self.assertEqual("unverified", report["placements"][0]["files"][0]["state"])

    def test_a_stale_read_is_said_in_the_notes(self):
        self.place("header", "header.png", png(*HEADER))
        report = check(self.root, today=date(2027, 12, 9))
        self.assertTrue(any("180日" in note for note in report["notes"]))

    def test_check_file_needs_a_spec_that_exists(self):
        table = specs()[0]
        self.place("header", "header.png", png(*HEADER))
        result = check_file(self.root / "02_images" / "creative" / "header" / "header.png", table["header"])
        self.assertEqual("accepted", result["state"])


class CommandTests(Pack):
    def test_the_command_returns_the_report_and_saves_nothing(self):
        self.place("header", "header.png", png(*HEADER))
        folder = self.root / "workspace"
        folder.mkdir()
        with database(folder) as db:
            before = {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                      for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
            result = execute(folder, db, argparse.Namespace(command="creative-check", pack=str(self.root)))
            after = {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in before}
        self.assertEqual("accepted", result["creative_check"]["state"])
        self.assertEqual(before, after)

    def test_the_report_holds_no_path_of_the_pack(self):
        self.place("header", "header.png", png(*HEADER))
        self.assertNotIn(str(self.root), json.dumps(self.check(), ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
