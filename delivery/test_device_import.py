import argparse
import hashlib
import json
import os
import random
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

import device_import
from assets import PNG, inspect_images, inspect_png
from launchtower import database, execute, fetch, snapshot

RELEASE = "demo/ios/1.0.0/1/production"
LOCALES = ["ja", "en-US"]
LARGE = (1290, 2796)   # iPhone with Dynamic Island (large display), as Apple's page lists it
MEDIUM = (1206, 2622)  # iPhone with Dynamic Island (medium display)
IPAD = (2064, 2752)    # iPad 13"
FACE_ID = (1125, 2436)  # iPhone with Face ID (medium display): no Dynamic Island entry lists it
LISTED = {"large": (12, 24), "medium": (10, 22), "face": (8, 20), "ipad": (16, 12), "mac": (30, 20)}


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if pa <= pb and pa <= pc else b if pb <= pc else c


def filter_row(kind, row, prior, bpp):
    """The encoder side of a PNG filter, written from the specification and not shared with the module under test."""
    out = bytearray([kind])
    for index, value in enumerate(row):
        a = row[index - bpp] if index >= bpp else 0
        b = prior[index]
        c = prior[index - bpp] if index >= bpp else 0
        predicted = (0, a, b, (a + b) // 2, paeth(a, b, c))[kind]
        out.append((value - predicted) & 255)
    return bytes(out)


def encode(width, height, rows, color=6, filters=None, before=(), trns=None, interlace=0, depth=8):
    """A PNG of `rows` (raw bytes per row), each row filtered with the type in `filters` (all 0 when not given)."""
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
    prior = bytes(len(rows[0]))
    body = bytearray()
    for index, row in enumerate(rows):
        body += filter_row((filters or [0] * height)[index], row, prior, bpp)
        prior = row
    data = PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, color, 0, 0, interlace))
    data += b"".join(chunk(kind, content) for kind, content in before)
    if trns is not None:
        data += chunk(b"tRNS", trns)
    return data + chunk(b"IDAT", zlib.compress(bytes(body))) + chunk(b"IEND", b"")


def random_rows(width, height, channels, seed, alpha=255):
    random_source = random.Random(seed)
    rows = []
    for _ in range(height):
        row = bytearray(random_source.randrange(256) for _ in range(width * channels))
        if channels == 4 and alpha is not None:
            row[3::4] = bytes([alpha]) * width
        rows.append(bytes(row))
    return rows


def solid(width, height, color=6, rgb=(10, 20, 30), alpha=255):
    pixel = bytes(rgb) + (bytes([alpha]) if color == 6 else b"")
    return PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0)) \
        + chunk(b"IDAT", zlib.compress((b"\0" + pixel * width) * height)) + chunk(b"IEND", b"")


def decode(data):
    """Every pixel row of an 8-bit PNG, fully unfiltered (written from the specification, not shared with the module)."""
    chunks = []
    offset = 8
    while offset < len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        chunks.append((kind, data[offset + 8:offset + 8 + length]))
        offset += 12 + length
    width, height, _, color = struct.unpack(">IIBB", dict(chunks)[b"IHDR"][:10])
    bpp = {2: 3, 6: 4}[color]
    raw = zlib.decompress(b"".join(body for kind, body in chunks if kind == b"IDAT"))
    stride = 1 + width * bpp
    rows, prior = [], bytes(width * bpp)
    for y in range(height):
        line, kind = raw[y * stride + 1:(y + 1) * stride], raw[y * stride]
        row = bytearray(width * bpp)
        for index, value in enumerate(line):
            a = row[index - bpp] if index >= bpp else 0
            b = prior[index]
            c = prior[index - bpp] if index >= bpp else 0
            row[index] = (value + (0, a, b, (a + b) // 2, paeth(a, b, c))[kind]) & 255
        rows.append(bytes(row))
        prior = bytes(row)
    return rows, color


def rgb_of(data):
    rows, color = decode(data)
    if color == 2:
        return rows
    return [bytes(value for index, value in enumerate(row) if index % 4 != 3) for row in rows]


def kinds(data):
    result, offset = [], 8
    while offset < len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        result.append(kind)
        offset += 12 + length
    return result


def classes():
    """Small device sizes under the same ids Apple's page entries have, so the tests do not build full-size pictures."""
    def entry(identifier, kind, title, *sizes, required=False):
        return {"id": identifier, "kind": kind, "title": title, "sizes": list(sizes), "source_url": "https://example.com",
                "verified_on": "2026-12-09", "stale": False, "required": required, "same_size": False}
    return [entry("APPLE-SHOT-IPHONE-DYNAMIC-ISLAND-LARGE", "iphone", "iPhone large", LISTED["large"]),
            entry("APPLE-SHOT-IPHONE-DYNAMIC-ISLAND-MEDIUM", "iphone", "iPhone medium", LISTED["medium"], required=True),
            entry("APPLE-SHOT-IPHONE-FACE-ID-LARGE", "iphone", "iPhone Face ID", LISTED["face"]),
            entry("APPLE-SHOT-IPAD-13", "ipad", "iPad 13", LISTED["ipad"], required=True),
            entry("APPLE-SHOT-MAC", "mac", "Mac", LISTED["mac"], required=True)]


def tree(folder):
    """Every file and folder under `folder` with the hash of each file, links not followed."""
    found = {}
    for current, names, files in os.walk(folder):
        for name in names + files:
            path = Path(current) / name
            relative = str(path.relative_to(folder))
            if path.is_symlink():
                found[relative] = "link"
            elif path.is_dir():
                found[relative] = "dir"
            else:
                found[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found


class Folders(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.capture = self.root / "capture"
        self.pack = self.root / "pack"
        self.capture.mkdir()
        self.pack.mkdir()

    def put(self, name, data, folder=None):
        path = (folder or self.capture) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def add_existing(self, slot, locale, order, data=None, manifest=True):
        data = data or solid(6, 8, color=2, rgb=(order, 1, 2))
        relative = f"02_images/screenshots/apple/{slot}/{locale}/shot-{order:02d}.png"
        self.put(relative, data, self.pack)
        if manifest:
            path = self.pack / device_import.MANIFEST
            current = json.loads(path.read_text()) if path.exists() else {"images": []}
            width, height, _, _ = inspect_png(data)
            current["images"].append({"file": relative, "width": width, "height": height, "bytes": len(data),
                                      "sha256": hashlib.sha256(data).hexdigest(), "locale": locale, "order": order})
            self.put(device_import.MANIFEST, json.dumps(current).encode(), self.pack)
        return relative

    def plan(self, **kwargs):
        slots = kwargs.pop("slots", {})
        locales = kwargs.pop("locales", LOCALES)
        source = kwargs.pop("source", self.capture)
        return device_import.run(RELEASE, kwargs.pop("pack", self.pack), kwargs.pop("platform", "ios"), locales, slots, source, **kwargs)

    def do(self, **kwargs):
        shown = self.plan(**kwargs)
        self.assertEqual("plan", shown["state"])
        return self.plan(reviewed=shown["review"]["value"], **kwargs)


class Small(Folders):
    """Tests that use the small device sizes of `classes()`."""
    def setUp(self):
        super().setUp()
        patcher = patch("screenshot_sizes.size_classes", return_value=(classes(), None))
        patcher.start()
        self.addCleanup(patcher.stop)

    def shot(self, name="01.png", size="large", seed=1, **kwargs):
        width, height = LISTED[size]
        return self.put(name, encode(width, height, random_rows(width, height, 4, seed), **kwargs))


class StripAlphaTests(unittest.TestCase):
    def test_the_colours_survive_with_every_filter_type_and_the_alpha_is_gone(self):
        for pattern in ([0, 1, 2, 3, 4, 4, 3, 2, 1, 0], [4] * 10, [3] * 10, [1] * 10, [2] * 10):
            with self.subTest(pattern):
                data = encode(7, 10, random_rows(7, 10, 4, seed=sum(pattern)), filters=pattern)
                result, removed = device_import.strip_alpha(data)
                self.assertTrue(removed)
                self.assertEqual((7, 10, 2, False), inspect_png(result))
                self.assertEqual(rgb_of(data), rgb_of(result))
                self.assertEqual(2, decode(result)[1])

    def test_each_filter_is_undone_exactly_for_any_channel_data(self):
        source = random.Random(7)
        for name, alphabet in (("all values", range(256)), ("few values, so ties", (0, 1, 2)), ("small spread, so the three predictors tie", range(6)), ("near the top", (253, 254, 255)),
                               ("two values", (0, 255))):
            for kind in range(5):
                with self.subTest(name, filter=kind):
                    prior = bytes(source.choice(alphabet) for _ in range(400))
                    raw = bytes(source.choice(alphabet) for _ in range(400))
                    line = filter_row(kind, raw, prior, 1)[1:]
                    self.assertEqual(raw, device_import.unfilter_line(kind, line, prior))
        with self.assertRaisesRegex(ValueError, "フィルタ"):
            device_import.unfilter_line(5, b"\0", b"\0")

    def test_one_translucent_pixel_is_refused_whatever_the_filter_of_its_row(self):
        for kind in range(5):
            for where in ((0, 0), (3, 6), (5, 2), (5, 0), (0, 6)):
                with self.subTest(filter=kind, where=where):
                    rows = random_rows(7, 6, 4, seed=kind)
                    row, x = where
                    changed = bytearray(rows[row])
                    changed[x * 4 + 3] = 254
                    rows[row] = bytes(changed)
                    with self.assertRaisesRegex(ValueError, "透明または半透明"):
                        device_import.strip_alpha(encode(7, 6, rows, filters=[kind] * 6))

    def test_a_picture_with_every_pixel_opaque_is_accepted_with_each_filter_on_every_row(self):
        for kind in range(5):
            with self.subTest(filter=kind):
                data = encode(9, 8, random_rows(9, 8, 4, seed=40 + kind), filters=[kind] * 8)
                self.assertEqual(rgb_of(data), rgb_of(device_import.strip_alpha(data)[0]))

    def test_a_picture_without_alpha_is_copied_byte_for_byte(self):
        data = encode(5, 4, random_rows(5, 4, 3, seed=2, alpha=None), color=2, filters=[0, 1, 2, 4])
        self.assertEqual((data, False), device_import.strip_alpha(data))

    def test_only_8_bit_rgb_and_rgba_without_transparency_are_taken(self):
        rgb = random_rows(4, 4, 3, seed=3, alpha=None)
        cases = {
            "tRNS on RGB": (encode(4, 4, rgb, color=2, trns=b"\0\0\0\0\0\0"), "tRNS"),
            "grey": (encode(4, 4, [bytes(4)] * 4, color=0), "RGB"),
            "grey with alpha": (encode(4, 4, [bytes(8)] * 4, color=4), "RGB"),
            "interlaced": (encode(4, 4, rgb, color=2, interlace=1), "インターレース"),
            "16 bit": (encode(4, 4, [bytes(24)] * 4, color=2, depth=16), "PNG"),
            "not a PNG": (b"GIF89a" + bytes(40), "PNG"),
            "cut short": (solid(8, 8)[:-20], "PNG"),
        }
        for name, (data, text) in cases.items():
            with self.subTest(name), self.assertRaisesRegex(ValueError, text):
                device_import.strip_alpha(data)

    def test_a_header_with_too_many_pixels_is_refused_before_anything_is_inflated(self):
        # A small file can name a size whose pixels would take gigabytes: the size is read from the header first.
        body = zlib.compress(b"\0" + bytes(4))
        for width, height in ((5000, 4000), (1, 20_000), (65535, 65535)):
            data = (PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) + chunk(b"IDAT", body)
                    + chunk(b"IEND", b""))
            with self.subTest((width, height)), patch("device_import.zlib.decompressobj", side_effect=AssertionError("inflated")), \
                    self.assertRaisesRegex(ValueError, "画素が多すぎる"):
                device_import.strip_alpha(data)

    def test_pixel_data_that_does_not_match_the_header_is_refused(self):
        body = zlib.compress((b"\0" + bytes(4 * 5)) * 4)  # five pixels wide, four rows
        for width, height in ((6, 3), (5, 5)):
            data = (PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
                    + chunk(b"IDAT", body) + chunk(b"IEND", b""))
            with self.subTest((width, height)), self.assertRaisesRegex(ValueError, "大きさ"):
                device_import.strip_alpha(data)

    def test_the_colour_description_is_kept_and_the_rest_dropped(self):
        before = [(b"sRGB", b"\0"), (b"gAMA", struct.pack(">I", 45455)), (b"eXIf", b"Exif\0\0"), (b"tEXt", b"a\0b"),
                  (b"pHYs", struct.pack(">IIB", 1, 1, 1))]
        data = encode(4, 4, random_rows(4, 4, 4, seed=5), before=before)
        result = device_import.strip_alpha(data)[0]
        self.assertEqual([b"IHDR", b"sRGB", b"gAMA", b"IDAT", b"IEND"], kinds(result))
        self.assertEqual(rgb_of(data), rgb_of(result))

    def test_a_picture_that_is_not_regular_data_is_refused_when_read(self):
        with tempfile.TemporaryDirectory() as folder:
            real = Path(folder) / "real.png"
            real.write_bytes(solid(4, 4))
            link = Path(folder) / "link.png"
            link.symlink_to(real)
            self.assertEqual(real.read_bytes(), device_import.read_source(real))
            with self.assertRaisesRegex(ValueError, "開けません"):
                device_import.read_source(link)
            with self.assertRaisesRegex(ValueError, "通常のファイル"):
                device_import.read_source(Path(folder))
            with patch("device_import.SOURCE_LIMIT", 10), self.assertRaisesRegex(ValueError, "大きすぎ"):
                device_import.read_source(real)


class PlanTests(Small):
    def test_a_plan_writes_nothing_and_names_what_would_be_written(self):
        self.shot("01.png", seed=1)
        self.shot("02.png", seed=2)
        before = (tree(self.capture), tree(self.pack))
        shown = self.plan(locale="ja")
        self.assertEqual(before, (tree(self.capture), tree(self.pack)))
        self.assertEqual("plan", shown["state"])
        self.assertEqual([], shown["refused"])
        self.assertEqual(["iphone", "iphone"], [item["slot"] for item in shown["items"]])
        self.assertEqual([1, 2], [item["order"] for item in shown["items"]])
        self.assertEqual(["02_images/screenshots/apple/iphone/ja/shot-01.png", "02_images/screenshots/apple/iphone/ja/shot-02.png"],
                         [item["file"] for item in shown["items"]])
        self.assertEqual([str(self.capture / "01.png"), str(self.capture / "02.png")], shown["review"]["paths"])
        self.assertIn("判定していません", shown["review"]["message"])
        self.assertIn(shown["review"]["value"], shown["review"]["then"])
        self.assertEqual("removed", shown["items"][0]["alpha"])
        self.assertTrue(any("シミュレータの画像は" in note and "アルファ" in note for note in shown["notes"]))
        self.assertFalse(any("Google Play" in note for note in shown["notes"]))

    def test_the_value_changes_with_the_picture_the_pack_the_release_and_the_choices(self):
        self.shot("01.png", seed=1)
        first = self.plan(locale="ja")["review"]["value"]
        self.assertEqual(first, self.plan(locale="ja")["review"]["value"])
        self.assertNotEqual(first, self.plan(locale="en-US")["review"]["value"])
        self.assertNotEqual(first, device_import.run("other/ios/1/1/production", self.pack, "ios", LOCALES, {}, self.capture,
                                                     locale="ja")["review"]["value"])
        self.shot("01.png", seed=2)
        self.assertNotEqual(first, self.plan(locale="ja")["review"]["value"])
        other = self.root / "other-pack"
        other.mkdir()
        self.assertNotEqual(self.plan(locale="ja")["review"]["value"], self.plan(pack=other, locale="ja")["review"]["value"])
        self.add_existing("iphone", "ja", 1)
        self.assertNotEqual(self.plan(pack=other, locale="ja")["review"]["value"], self.plan(locale="ja")["review"]["value"])

    def test_the_slot_follows_the_pixel_size(self):
        for name, size, slot in (("01.png", "large", "iphone"), ("02.png", "medium", "iphone-medium"), ("03.png", "ipad", "ipad")):
            self.shot(name, size)
        shown = self.plan(locale="ja")
        self.assertEqual(["iphone", "iphone-medium", "ipad"], [item["slot"] for item in shown["items"]])
        self.assertEqual([1, 1, 1], [item["order"] for item in shown["items"]])

    def test_a_size_no_dynamic_island_entry_lists_needs_the_slot_to_be_named(self):
        self.shot("01.png", "face")
        shown = self.plan(locale="ja")
        self.assertEqual([], shown["items"])
        self.assertIn("--slot", shown["refused"][0]["reason"])
        self.assertNotIn("value", shown["review"])
        self.assertEqual("iphone-medium", self.plan(locale="ja", slot="iphone-medium")["items"][0]["slot"])
        self.assertEqual("iphone", self.plan(locale="ja", slot="iphone")["items"][0]["slot"])

    def test_a_named_slot_must_be_for_the_kind_of_device_the_size_belongs_to(self):
        self.shot("01.png", "large")
        shown = self.plan(locale="ja", slot="ipad")
        self.assertEqual([], shown["items"])
        self.assertIn("iPhone large", shown["refused"][0]["reason"])
        self.assertIn("iPadの寸法ではありません", shown["refused"][0]["reason"])
        self.assertNotIn("value", shown["review"])
        self.shot("01.png", "ipad")
        shown = self.plan(locale="ja", slot="iphone")
        self.assertEqual([], shown["items"])
        self.assertIn("iPhoneの寸法ではありません", shown["refused"][0]["reason"])
        self.assertEqual("ipad", self.plan(locale="ja", slot="ipad")["items"][0]["slot"])

    def test_a_size_apples_page_does_not_list_is_refused_with_the_nearest_sizes(self):
        self.put("01.png", encode(11, 23, random_rows(11, 23, 4, seed=1)))
        shown = self.plan(locale="ja")
        self.assertEqual([], shown["items"])
        reason = shown["refused"][0]["reason"]
        self.assertIn("11×23", reason)
        self.assertIn("近い公式サイズ", reason)
        self.assertIn("推測", reason)

    def test_a_size_that_belongs_to_another_kind_of_device_is_named_as_such(self):
        self.shot("01.png", "mac")
        reason = self.plan(locale="ja")["refused"][0]["reason"]
        self.assertIn("Mac", reason)
        self.assertIn("iPhone・iPad", reason)

    def test_a_translucent_or_unreadable_picture_is_refused_and_no_value_is_given(self):
        rows = random_rows(*LISTED["large"], 4, seed=1)
        rows[0] = bytes(rows[0][:3]) + bytes([0]) + rows[0][4:]
        self.put("01.png", encode(*LISTED["large"], rows))
        self.put("02.png", b"not a png")
        shown = self.plan(locale="ja")
        self.assertEqual(2, len(shown["refused"]))
        self.assertIn("透明", shown["refused"][0]["reason"])
        self.assertIn("PNG", shown["refused"][1]["reason"])
        self.assertNotIn("value", shown["review"])
        self.assertIn("確認値は出していません", shown["review"]["then"])

    def test_pick_chooses_the_pictures_and_a_missing_number_is_refused(self):
        for number in (1, 2, 3):
            self.shot(f"{number:02d}.png", seed=number)
        self.put("02.png", b"broken")
        shown = self.plan(locale="ja", pick=["1", "03"])
        self.assertEqual(["01", "03"], [item["number"] for item in shown["items"]])
        self.assertEqual([], shown["refused"])
        self.assertIn("value", shown["review"])
        missing = self.plan(locale="ja", pick=["01", "07"])
        self.assertEqual("この番号の画像がありません。", missing["refused"][0]["reason"])
        self.assertNotIn("value", missing["review"])
        for bad in (["x"], ["100"], ["0"], ["1.5"]):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, "--pick"):
                self.plan(locale="ja", pick=bad)

    def test_a_stale_size_list_is_said_so(self):
        self.shot("01.png")
        stale = [{**item, "stale": True} for item in classes()]
        with patch("screenshot_sizes.size_classes", return_value=(stale, None)):
            notes = self.plan(locale="ja")["notes"]
        self.assertTrue(any("日数がたっています" in note and "Screenshot specifications" in note for note in notes))
        self.assertFalse(any("Google Play" in note for note in notes))

    def test_nothing_is_taken_when_the_size_list_cannot_be_read(self):
        self.shot("01.png")
        with patch("screenshot_sizes.size_classes", return_value=([], "Appleの画像サイズの資料を読み込めません。")), \
                self.assertRaisesRegex(ValueError, "取り込みません"):
            self.plan(locale="ja")

    def test_a_slot_the_target_has_no_count_for_is_said_so(self):
        self.shot("01.png")
        self.assertTrue(any("slots" in note for note in self.plan(locale="ja")["notes"]))
        self.assertFalse(any("slots" in note for note in self.plan(locale="ja", slots={"iphone": 5})["notes"]))

    def test_other_files_in_the_capture_folder_are_listed_and_not_read(self):
        self.shot("01.png")
        self.put("notes.txt", b"x")
        self.put("docs/05.png", solid(4, 4))
        (self.capture / "link.png").symlink_to(self.capture / "01.png")
        shown = self.plan(locale="ja")
        self.assertEqual(["01"], [item["number"] for item in shown["items"]])
        text = " ".join(shown["notes"])
        for name in ("notes.txt", "docs", "link.png"):
            self.assertIn(name, text)

    def test_the_platform_the_pack_and_the_capture_folder_are_checked(self):
        self.shot("01.png")
        with self.assertRaisesRegex(ValueError, "iOSとAndroid"):
            self.plan(locale="ja", platform="macos")
        with self.assertRaisesRegex(ValueError, "素材パックが登録されていません"):
            self.plan(locale="ja", pack=None)
        with self.assertRaisesRegex(ValueError, "見つかりません"):
            self.plan(locale="ja", pack=self.root / "none")
        with self.assertRaisesRegex(ValueError, "--slot"):
            self.plan(locale="ja", slot="phone")
        with self.assertRaisesRegex(ValueError, "--from"):
            self.plan(locale="ja", source=self.root / "none")
        empty = self.root / "empty"
        empty.mkdir()
        with self.assertRaisesRegex(ValueError, "取り込める画像"):
            self.plan(locale="ja", source=empty)

    def test_the_capture_folder_and_the_pack_must_be_apart(self):
        inside = self.pack / "captured"
        inside.mkdir()
        self.put("01.png", encode(*LISTED["large"], random_rows(*LISTED["large"], 4, seed=1)), inside)
        with self.assertRaisesRegex(ValueError, "別のフォルダ"):
            self.plan(locale="ja", source=inside)
        with self.assertRaisesRegex(ValueError, "別のフォルダ"):
            self.plan(locale="ja", source=self.root, pack=self.pack)
        with self.assertRaisesRegex(ValueError, "別のフォルダ"):
            self.plan(locale="ja", source=self.pack)

    def test_a_linked_capture_folder_is_refused(self):
        self.shot("01.png")
        link = self.root / "link"
        link.symlink_to(self.capture)
        with self.assertRaisesRegex(ValueError, "リンク"):
            self.plan(locale="ja", source=link)


class LocaleTests(Small):
    def folders(self, **names):
        for name, seed in names.items():
            self.shot(f"{name}/01.png", seed=seed)

    def test_a_flat_folder_needs_the_locale_and_it_must_be_one_of_the_targets(self):
        self.shot("01.png")
        with self.assertRaisesRegex(ValueError, "--locale"):
            self.plan()
        for text, expected in (("ja", "ja"), ("ja-JP", "ja"), ("en-US", "en-US"), ("en", "en-US"), ("EN-us", "en-US")):
            with self.subTest(text):
                self.assertEqual(expected, self.plan(locale=text)["items"][0]["locale"])
        for text in ("fr", "fr-FR", "de-DE", "xx"):
            with self.subTest(text), self.assertRaisesRegex(ValueError, "この対象版の言語ではありません"):
                self.plan(locale=text)
        with self.assertRaisesRegex(ValueError, "--locale-map は使えません"):
            self.plan(locale="ja", locale_map=["ja=ja"])

    def test_a_locale_that_is_not_a_plain_folder_name_is_never_taken(self):
        self.shot("01.png")
        for bad in ("../outside", "a/b", ".hidden", "ja ", "ja\n"):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, "言語ではありません"):
                self.plan(locale=bad, locales=["ja", bad])
        (self.capture / "01.png").unlink()
        self.folders(**{"fr": 1})
        with self.assertRaisesRegex(ValueError, "「fr」"):
            self.plan(locale_map=["fr=../outside"], locales=["ja", "../outside"])
        self.assertEqual([], os.listdir(self.pack))

    def test_language_folders_are_mapped_through_the_store_table(self):
        self.folders(**{"ja-JP": 1, "en-US": 2})
        shown = self.plan()
        self.assertEqual([("ja-JP", "ja"), ("en-US", "en-US")], [(item["language"], item["locale"]) for item in shown["items"]])
        self.assertEqual(["02_images/screenshots/apple/iphone/ja/shot-01.png", "02_images/screenshots/apple/iphone/en-US/shot-01.png"],
                         [item["file"] for item in shown["items"]])

    def test_a_language_the_table_does_not_tie_to_a_target_locale_is_refused_until_named(self):
        self.folders(**{"ja-JP": 1, "fr": 2})
        with self.assertRaisesRegex(ValueError, "「fr」.*--locale-map fr="):
            self.plan()
        with self.assertRaisesRegex(ValueError, "「fr」"):
            self.plan(locale_map=["fr=de-DE"])
        shown = self.plan(locales=["ja", "en-US", "fr-FR"], locale_map=["fr=fr-FR"])
        self.assertEqual(["ja", "fr-FR"], [item["locale"] for item in shown["items"]])
        self.assertEqual(["fr-FR", "ja"], sorted(item["locale"] for item in shown["items"]))

    def test_a_folder_that_maps_to_a_locale_the_target_lacks_is_refused(self):
        self.folders(**{"ja-JP": 1, "zh-Hans": 2})
        with self.assertRaisesRegex(ValueError, "「zh-Hans」"):
            self.plan()
        self.assertEqual("zh-Hans", self.plan(locales=["ja", "zh-Hans"])["items"][1]["locale"])

    def test_two_folders_for_one_locale_are_refused(self):
        self.folders(**{"ja-JP": 1, "ja": 2})
        with self.assertRaisesRegex(ValueError, "どれも「ja」になります"):
            self.plan()
        with self.assertRaisesRegex(ValueError, "どれも「en-US」になります"):
            self.plan(locale_map=["ja=en-US", "ja-JP=en-US"])

    def test_the_locale_and_the_map_are_checked_against_the_folders(self):
        self.folders(**{"ja-JP": 1})
        with self.assertRaisesRegex(ValueError, "--locale は使えません"):
            self.plan(locale="ja")
        with self.assertRaisesRegex(ValueError, "言語フォルダではありません"):
            self.plan(locale_map=["en-US=en-US"])
        for bad in (["ja-JP"], ["=ja"], ["ja-JP="], ["not a tag=ja"]):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, "--locale-map は"):
                self.plan(locale_map=bad)
        with self.assertRaisesRegex(ValueError, "重複"):
            self.plan(locale_map=["ja-JP=ja", "ja-jp=en-US"])
        self.assertEqual("en-US", self.plan(locale_map=["ja-JP=en-US"])["items"][0]["locale"])

    def test_pictures_and_language_folders_together_are_refused(self):
        self.folders(**{"ja-JP": 1})
        self.shot("01.png")
        with self.assertRaisesRegex(ValueError, "両方"):
            self.plan(locale="ja")

    def test_a_folder_that_is_not_a_language_is_listed_and_not_read(self):
        self.folders(**{"ja-JP": 1})
        self.shot("docs/01.png")
        self.shot("JA-jp/01.png")
        shown = self.plan()
        self.assertEqual(["ja"], [item["locale"] for item in shown["items"]])
        self.assertIn("docs", " ".join(shown["notes"]))

    def test_a_linked_language_folder_is_not_followed(self):
        self.folders(**{"ja-JP": 1})
        elsewhere = self.root / "elsewhere"
        self.put("01.png", encode(*LISTED["large"], random_rows(*LISTED["large"], 4, seed=9)), elsewhere)
        (self.capture / "en-US").symlink_to(elsewhere)
        shown = self.plan()
        self.assertEqual(["ja"], [item["locale"] for item in shown["items"]])
        self.assertIn("en-US", " ".join(shown["notes"]))

    def test_every_language_is_picked_by_the_same_numbers(self):
        self.folders(**{"ja-JP": 1, "en-US": 2})
        self.shot("ja-JP/02.png", seed=3)
        shown = self.plan(pick=["2"])
        self.assertEqual(1, len(shown["items"]))
        self.assertEqual("ja", shown["items"][0]["locale"])
        self.assertEqual("en-US", Path(shown["refused"][0]["source"]).parent.name)


class ImportTests(Small):
    def test_the_import_copies_what_was_planned_and_the_pack_check_accepts_it(self):
        self.shot("01.png", seed=1)
        self.shot("02.png", "medium", seed=2)
        sources = tree(self.capture)
        result = self.do(locale="ja", locales=["ja"], slots={"iphone": 1, "iphone-medium": 1})
        self.assertEqual("imported", result["state"])
        self.assertEqual(sources, tree(self.capture))
        images = result["images"]
        self.assertEqual([("ja", "iphone", 1), ("ja", "iphone-medium", 1)],
                         [(image["locale"], image["slot"], image["order"]) for image in images])
        self.assertEqual([], result["pack_check"]["problems"])
        self.assertEqual((0, 2), (result["pack_images_before"], result["pack_images_after"]))
        for item in result["items"]:
            written = (self.pack / item["file"]).read_bytes()
            self.assertEqual(item["sha256"], hashlib.sha256(written).hexdigest())
            self.assertEqual(item["bytes"], len(written))
            self.assertEqual((item["width"], item["height"], 2, False), inspect_png(written))
            source = Path(item["source"]).read_bytes()
            self.assertEqual(rgb_of(source), rgb_of(written))
            self.assertEqual(item["source_sha256"], hashlib.sha256(source).hexdigest())
        manifest = json.loads((self.pack / device_import.MANIFEST).read_text())
        self.assertEqual(["file", "width", "height", "bytes", "sha256", "locale", "order"], list(manifest["images"][0]))
        self.assertNotIn("count", manifest)
        self.assertIsNone(result["manifest"]["backup"])
        self.assertTrue(any("何も送っていません" in note for note in result["notes"]))
        images_again, problems = inspect_images(self.pack, "ios", ["ja"], "ja", {"iphone": 1, "iphone-medium": 1})
        self.assertEqual(([], 2), (problems, len(images_again)))

    def test_a_wrong_value_writes_nothing(self):
        self.shot("01.png")
        before = (tree(self.capture), tree(self.pack))
        for value in ("", "0" * 16, "x"):
            with self.subTest(value), self.assertRaisesRegex(ValueError, "計画と合いません"):
                self.plan(locale="ja", reviewed=value)
        self.assertEqual(before, (tree(self.capture), tree(self.pack)))

    def test_a_picture_that_changed_after_the_plan_is_refused(self):
        self.shot("01.png", seed=1)
        value = self.plan(locale="ja")["review"]["value"]
        self.shot("01.png", seed=2)
        with self.assertRaisesRegex(ValueError, "計画と合いません"):
            self.plan(locale="ja", reviewed=value)
        self.assertEqual({}, tree(self.pack))

    def test_a_pack_that_changed_after_the_plan_is_refused(self):
        self.shot("01.png", seed=1)
        value = self.plan(locale="ja")["review"]["value"]
        self.add_existing("iphone", "ja", 1)
        with self.assertRaisesRegex(ValueError, "計画と合いません"):
            self.plan(locale="ja", reviewed=value)

    def test_the_value_covers_the_bytes_of_the_picture_that_was_looked_at(self):
        width, height = LISTED["large"]
        rows = random_rows(width, height, 4, 1)
        self.put("01.png", encode(width, height, rows))
        value = self.plan(locale="ja")["review"]["value"]
        # the same pixels with a different metadata chunk give the same copy, but not the picture that was looked at
        self.put("01.png", encode(width, height, rows, before=[(b"eXIf", b"changed after the plan")]), folder=None)
        with self.assertRaisesRegex(ValueError, "計画と合いません"):
            self.plan(locale="ja", reviewed=value)

    def test_a_plan_with_a_refused_picture_cannot_be_imported(self):
        self.shot("01.png")
        self.put("02.png", b"broken")
        value = self.plan(locale="ja", pick=["01"])["review"]["value"]
        before = tree(self.pack)
        with self.assertRaisesRegex(ValueError, "取り込めない画像"):
            self.plan(locale="ja", reviewed=value)
        self.assertEqual(before, tree(self.pack))

    def test_nothing_is_imported_when_nothing_is_planned(self):
        self.put("01.png", b"broken")
        with self.assertRaisesRegex(ValueError, "取り込めない画像"):
            self.plan(locale="ja", reviewed="0" * 16)

    def test_existing_images_are_kept_and_new_ones_go_after_them(self):
        old = self.add_existing("iphone", "ja", 1)
        self.add_existing("iphone", "ja", 2)
        self.add_existing("iphone", "en-US", 1)
        kept = tree(self.pack)
        self.shot("01.png", seed=7)
        result = self.do(locale="ja")
        self.assertEqual("02_images/screenshots/apple/iphone/ja/shot-03.png", result["items"][0]["file"])
        self.assertEqual(3, result["items"][0]["order"])
        after = tree(self.pack)
        for path, digest in kept.items():
            if path != device_import.MANIFEST:
                self.assertEqual(digest, after[path], path)
        self.assertIn(old, [entry["file"] for entry in json.loads((self.pack / device_import.MANIFEST).read_text())["images"]])
        self.assertEqual(4, result["pack_images_after"])

    def test_a_file_that_is_in_the_pack_but_not_in_the_manifest_is_never_replaced(self):
        data = b"someone else's file"
        self.put("02_images/screenshots/apple/iphone/ja/shot-01.png", data, self.pack)
        self.shot("01.png")
        result = self.do(locale="ja")
        self.assertEqual("02_images/screenshots/apple/iphone/ja/shot-02.png", result["items"][0]["file"])
        self.assertEqual(data, (self.pack / "02_images/screenshots/apple/iphone/ja/shot-01.png").read_bytes())

    def test_a_name_the_manifest_lists_but_the_disk_lacks_is_not_reused(self):
        self.put(device_import.MANIFEST, json.dumps({"images": [{"file": "02_images/screenshots/apple/iphone/ja/shot-01.png"}]}).encode(), self.pack)
        self.shot("01.png")
        self.assertEqual(2, self.do(locale="ja")["items"][0]["order"])

    def test_creating_a_file_never_replaces_one(self):
        target = self.root / "keep.png"
        target.write_bytes(b"original")
        with self.assertRaises(FileExistsError):
            device_import.create_file(target, b"other", [])
        self.assertEqual(b"original", target.read_bytes())

    def test_the_same_picture_is_not_imported_twice(self):
        self.shot("01.png", seed=1)
        self.do(locale="ja")
        again = self.plan(locale="ja")
        self.assertEqual([], again["items"])
        self.assertIn("すでに素材パックの ja / iphone の1枚目にあります", again["refused"][0]["reason"])
        self.assertNotIn("value", again["review"])
        self.shot("02.png", seed=1)
        twice = self.plan(locale="en-US", pick=["01", "02"])
        self.assertEqual(1, len(twice["items"]))
        self.assertEqual("02.png", Path(twice["refused"][0]["source"]).name)
        self.assertIn("この取り込みの en-US / iphone の1枚目", twice["refused"][0]["reason"])

    def test_the_same_picture_in_another_language_or_slot_is_not_a_duplicate(self):
        self.shot("01.png", seed=1)
        self.do(locale="ja")
        self.assertEqual(1, len(self.plan(locale="en-US")["items"]))

    def test_ten_images_a_slot_is_the_limit(self):
        for order in range(1, 10):
            self.add_existing("iphone", "ja", order)
        self.shot("01.png", seed=1)
        self.shot("02.png", seed=2)
        shown = self.plan(locale="ja")
        self.assertEqual([10], [item["order"] for item in shown["items"]])
        self.assertIn("すでに10枚", shown["refused"][0]["reason"])
        self.assertNotIn("value", shown["review"])

    def test_the_old_manifest_is_kept_beside_it_and_its_other_keys_stay(self):
        self.add_existing("iphone", "ja", 1)
        path = self.pack / device_import.MANIFEST
        manifest = json.loads(path.read_text())
        manifest.update(count=1, tool="tiger_screen_shot", version=3)
        path.write_text(json.dumps(manifest))
        old = path.read_bytes()
        self.shot("01.png", seed=4)
        result = self.do(locale="ja")
        new = json.loads(path.read_text())
        self.assertEqual((2, "tiger_screen_shot", 3), (new["count"], new["tool"], new["version"]))
        backup = Path(result["manifest"]["backup"])
        self.assertEqual(old, backup.read_bytes())
        self.assertEqual(f"image-manifest.json.{hashlib.sha256(old).hexdigest()[:12]}.bak", backup.name)
        self.assertEqual([], [name for name in os.listdir(path.parent) if ".tmp-" in name])
        self.assertEqual(2, result["pack_images_after"])

    def test_a_manifest_that_cannot_be_read_is_not_overwritten(self):
        self.shot("01.png")
        for text in (b"{broken", b"[]", b'{"images": "x"}'):
            with self.subTest(text):
                self.put(device_import.MANIFEST, text, self.pack)
                with self.assertRaisesRegex(ValueError, "画像マニフェストを読み込めません"):
                    self.plan(locale="ja")
                self.assertEqual(text, (self.pack / device_import.MANIFEST).read_bytes())

    def test_a_pack_without_a_manifest_gets_one(self):
        self.shot("01.png")
        self.assertFalse((self.pack / "07_submission").exists())
        self.do(locale="ja")
        self.assertTrue((self.pack / device_import.MANIFEST).is_file())

    def test_links_inside_the_pack_are_never_followed(self):
        self.shot("01.png")
        outside = self.root / "outside"
        outside.mkdir()
        for link, text in (("02_images", "02_images"), ("02_images/screenshots/apple/iphone", "iphone")):
            with self.subTest(link):
                self.pack.joinpath(link).parent.mkdir(parents=True, exist_ok=True)
                self.pack.joinpath(link).symlink_to(outside)
                with self.assertRaisesRegex(ValueError, f"「{text}」がリンク"):
                    self.plan(locale="ja")
                self.assertEqual([], os.listdir(outside))
                self.pack.joinpath(link).unlink()
        (self.pack / "07_submission").symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "リンク"):
            self.plan(locale="ja")
        self.assertEqual([], os.listdir(outside))

    def test_a_linked_manifest_is_refused(self):
        self.shot("01.png")
        target = self.root / "m.json"
        target.write_text('{"images": []}')
        (self.pack / "07_submission").mkdir()
        (self.pack / device_import.MANIFEST).symlink_to(target)
        with self.assertRaisesRegex(ValueError, "リンク"):
            self.plan(locale="ja")
        self.assertEqual('{"images": []}', target.read_text())

    def test_a_file_where_a_folder_belongs_is_refused(self):
        self.shot("01.png")
        self.put("02_images/screenshots", b"x", self.pack)
        with self.assertRaisesRegex(ValueError, "フォルダではありません"):
            self.plan(locale="ja")


class UndoTests(Small):
    def setUp(self):
        super().setUp()
        self.shot("01.png", seed=1)
        self.shot("02.png", seed=2)

    def second_check(self, outcome):
        """The pack's own check, real for the plan's look at the pack and `outcome` for the check after the writing."""
        real, calls = inspect_images, []

        def fake(*args, **kwargs):
            calls.append(args)
            if len(calls) == 1:
                return real(*args, **kwargs)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

        return patch("device_import.inspect_images", fake)

    def fails(self, outcome, error, text=None):
        before = tree(self.pack)
        shown = self.plan(locale="ja")
        with self.second_check(outcome), self.assertRaisesRegex(error, text or ""):
            self.plan(locale="ja", reviewed=shown["review"]["value"])
        self.assertEqual(before, tree(self.pack))

    def test_a_failed_pack_check_puts_everything_back_when_there_was_no_manifest(self):
        self.fails(([], ["画像の形式・寸法・順序・ハッシュを確認できません。shot-01.png"]), ValueError, "検査を通りませんでした.*shot-01.png")
        self.assertFalse((self.pack / "07_submission").exists())
        self.assertFalse((self.pack / "02_images").exists())

    def test_a_failed_pack_check_restores_an_existing_manifest_exactly(self):
        self.add_existing("iphone", "ja", 1)
        self.fails(([], []), ValueError, "検査を通りませんでした")

    def test_an_image_the_pack_check_returns_with_another_hash_is_a_failure(self):
        shown = self.plan(locale="ja")
        wrong = [{"path": str(self.pack / item["file"]), "slot": item["slot"], "locale": item["locale"], "order": item["order"],
                  "sha256": "0" * 64} for item in shown["items"]]
        self.fails((wrong, []), ValueError, "検査を通りませんでした")

    def test_a_write_that_fails_part_way_removes_what_it_made(self):
        before = tree(self.pack)
        shown = self.plan(locale="ja")
        real, calls = device_import.create_file, []

        def second_fails(path, data, made):
            calls.append(path)
            if len(calls) == 2:
                raise OSError("disk full")
            return real(path, data, made)

        with patch("device_import.create_file", second_fails), self.assertRaises(OSError):
            self.plan(locale="ja", reviewed=shown["review"]["value"])
        self.assertEqual(2, len(calls))
        self.assertEqual(before, tree(self.pack))

    def test_an_interrupt_after_the_manifest_was_replaced_puts_the_old_one_back(self):
        self.add_existing("iphone", "ja", 1)
        self.fails(KeyboardInterrupt(), KeyboardInterrupt)

    def test_a_manifest_that_could_not_be_made_leaves_nothing_behind(self):
        before = tree(self.pack)
        shown = self.plan(locale="ja")
        with patch("device_import.os.replace", side_effect=OSError("denied")), self.assertRaises(OSError):
            self.plan(locale="ja", reviewed=shown["review"]["value"])
        self.assertEqual(before, tree(self.pack))

    def test_what_cannot_be_put_back_is_named(self):
        shown = self.plan(locale="ja")
        with self.second_check(([], [])), patch("device_import.os.unlink", side_effect=OSError("busy")):
            with self.assertRaisesRegex(ValueError, "戻せないものが残りました.*shot-0"):
                self.plan(locale="ja", reviewed=shown["review"]["value"])


class RealSizeTests(Folders):
    """The real data/store-screenshot-sizes.json, with full-size pictures that are cheap to make (one colour)."""
    def test_apples_listed_sizes_pick_their_folders(self):
        self.put("01.png", solid(*LARGE))
        self.put("02.png", solid(*MEDIUM))
        self.put("03.png", solid(*IPAD))
        shown = self.plan(locale="ja")
        self.assertEqual([], shown["refused"])
        self.assertEqual([("iphone", LARGE), ("iphone-medium", MEDIUM), ("ipad", IPAD)],
                         [(item["slot"], (item["width"], item["height"])) for item in shown["items"]])
        self.assertIn("Dynamic Island (large display)", shown["items"][0]["title"])
        result = self.plan(locale="ja", reviewed=shown["review"]["value"])
        self.assertEqual([], result["pack_check"]["problems"])
        self.assertEqual(3, len(result["images"]))

    def test_a_listed_size_that_has_no_dynamic_island_entry_asks_for_the_slot(self):
        self.put("01.png", solid(*FACE_ID))
        self.assertIn("--slot", self.plan(locale="ja")["refused"][0]["reason"])
        self.assertEqual("iphone-medium", self.plan(locale="ja", slot="iphone-medium")["items"][0]["slot"])

    def test_a_size_that_is_not_listed_is_refused(self):
        self.put("01.png", solid(1290, 2790))
        self.put("02.png", solid(*LARGE[::-1]))
        shown = self.plan(locale="ja", pick=["1"])
        self.assertIn("1290×2790", shown["refused"][0]["reason"])
        self.assertIn("1290×2796", shown["refused"][0]["reason"])
        self.assertEqual("iphone", self.plan(locale="ja", pick=["2"])["items"][0]["slot"])

    def test_an_rgb_picture_is_copied_as_it_is(self):
        data = solid(*LARGE, color=2)
        self.put("01.png", data)
        result = self.do(locale="ja")
        self.assertEqual("none", result["items"][0]["alpha"])
        self.assertEqual(data, (self.pack / result["items"][0]["file"]).read_bytes())
        self.assertEqual(result["items"][0]["source_sha256"], result["items"][0]["sha256"])


class CommandTests(unittest.TestCase):
    """The command line's own handler, with a release registered through `start` like a real one."""
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.folder = self.root / "workspace"
        self.repo = self.root / "app"
        self.repo.mkdir()
        self.capture = self.root / "capture"
        self.capture.mkdir()
        self.release = "simple-timer/ios/1.0.0/1/production"
        patcher = patch("launchtower.device_inventory", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch("screenshot_sizes.size_classes", return_value=(classes(), None))
        patcher.start()
        self.addCleanup(patcher.stop)
        values = {"platforms": "android,ios", "app_source": "new", "name": "Simple Timer", "framework": "flutter",
                  "repo": str(self.repo), "bundle": "dev.storegatetest.simpletimer", "bundle_confirm": "yes",
                  "version": "1.0.0", "build": "1", "default_language": "ja", "locales": "ja,en-US", "sku": "simple-timer",
                  "package_name": "same", "app_type": "app", "price_type": "free", "purchases": "no", "distribution": "easy",
                  "apple_account": "have", "play_account": "personal", "mac": "no", "pages_place": "github_pages",
                  "pages_connect": "later", "pages_status": "planned", "tester_plan": "self", "tester_emails": "later",
                  "contact_public": "pending", "listing_copy": "later", "data": "local", "ads": "no", "age": "general",
                  "sensitive_content": "none", "ugc": "no", "ai": "no", "account_creation": "no", "app_access": "na",
                  "rights": "owned", "encryption": "exempt", "regulated": "none", "apple_category": "PRODUCTIVITY",
                  "copyright_holder": "Example Inc."}
        self.start(answers=values)
        self.start(finish=True)
        self.start(register=True)

    def start(self, answers=None, **flags):
        args = argparse.Namespace(command="start", answers_json=None if answers is None else json.dumps(answers),
                                  **{"finish": False, "register": False, **flags})
        with database(self.folder) as db:
            return execute(self.folder, db, args)["start"]

    def run_import(self, **kwargs):
        values = {"id": self.release, "source": str(self.capture), "locale": "ja", "locale_map": None, "slot": None, "pick": None,
                  "reviewed": None, "replace_stale": False, **kwargs}
        with database(self.folder) as db:
            return execute(self.folder, db, argparse.Namespace(command="device-capture", device_action="import", **values))["device_capture"]

    def shot(self, name, size="large", seed=1):
        width, height = LISTED[size]
        path = self.capture / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(encode(width, height, random_rows(width, height, 4, seed)))

    def test_the_registered_pack_and_languages_are_used_and_the_pack_reports_follow(self):
        self.shot("01.png")
        shown = self.run_import()
        self.assertEqual("plan", shown["state"])
        pack = Path(shown["pack"])
        self.assertEqual("pack", pack.name)
        self.assertEqual([], os.listdir(pack))
        result = self.run_import(reviewed=shown["review"]["value"])
        self.assertEqual("imported", result["state"])
        self.assertNotIn("images", result)
        self.assertEqual([("ja", "iphone", 1)], [(row["locale"], row["slot"], row["count"]) for row in result["size_classes"]])
        self.assertEqual("accepted", result["size_classes"][0]["state"])
        self.assertIn("required_sizes", result)
        self.assertEqual(1, result["manifest"]["added"])
        self.assertEqual(1, result["pack_images_after"])
        with database(self.folder) as db:
            release = fetch(db, "releases", self.release)
            profile = fetch(db, "profiles", release["app"])
            from unittest.mock import patch as inner
            with inner("launchtower.git_source", return_value="src"), inner("launchtower.declaration_source", return_value="src"):
                check = {item["name"]: item for item in snapshot(db, profile, release)[0]["checks"]}["screenshots"]
        self.assertNotIn("shot-01.png", check["message"])
        self.assertEqual(1, len(check["size_classes"]))

    def test_language_folders_go_to_each_listing_language(self):
        self.shot("ja-JP/01.png", seed=1)
        self.shot("en-US/01.png", seed=2)
        shown = self.run_import(locale=None)
        self.assertEqual(["ja", "en-US"], [item["locale"] for item in shown["items"]])
        result = self.run_import(locale=None, reviewed=shown["review"]["value"])
        self.assertEqual(2, result["pack_images_after"])

    def test_the_handler_passes_each_option_on(self):
        self.shot("01.png", seed=1)
        self.shot("02.png", seed=2)
        self.shot("03.png", size="face", seed=3)
        shown = self.run_import(pick=["02"])
        self.assertEqual(["02"], [item["number"] for item in shown["items"]])
        self.assertEqual("iphone", shown["items"][0]["slot"])
        forced = self.run_import(pick=["03"], slot="iphone-medium")
        self.assertEqual([("03", "iphone-medium")], [(item["number"], item["slot"]) for item in forced["items"]])
        mapped = self.run_import(locale="en-US", pick=["01"])
        self.assertEqual(["en-US"], [item["locale"] for item in mapped["items"]])

    def test_an_unregistered_release_is_refused(self):
        self.shot("01.png")
        with self.assertRaisesRegex(ValueError, "登録を確認してください"):
            self.run_import(id="nothing/ios/1/1/production")

    def test_the_parser_takes_the_options(self):
        script = str(Path(device_import.__file__).with_name("launchtower.py"))
        env = {**os.environ, "LAUNCHTOWER_WORKSPACE_DIR": str(self.root / "ws")}

        def call(*args):
            done = subprocess.run([sys.executable, script, "device-capture", "import", *args], capture_output=True, encoding="utf-8",
                                  env=env, timeout=60, stdin=subprocess.DEVNULL)
            return done.returncode, done.stdout + done.stderr

        code, text = call("some/id")
        self.assertEqual(2, code)
        self.assertIn("--from", text)
        for wrong in ("tablet", "feature", "icon", "mac"):
            code, text = call("some/id", "--from", str(self.capture), "--slot", wrong)
            self.assertEqual(2, code, wrong)
            self.assertIn("--slot", text)
        for slot in ("phone", "tablet-7", "tablet-10", "iphone"):
            code, text = call("some/id", "--from", str(self.capture), "--slot", slot)
            self.assertNotIn("invalid choice", text, slot)
            self.assertIn("登録を確認してください", text, slot)
        code, text = call("some/id", "--from", str(self.capture), "--pick", "01", "03", "--locale-map", "fr=fr-FR", "--locale-map", "de=de-DE",
                          "--locale", "ja", "--slot", "iphone", "--reviewed", "abc")
        self.assertNotIn("unrecognized", text)
        self.assertNotIn("usage:", text)
        self.assertIn("登録を確認してください", text)



ANDROID_RELEASE = "demo/android/1.0.0/1/production"
PLAY_LOCALES = ["ja-JP", "en-US"]
PIXEL_8 = (1080, 2400)     # inside the phone range and the Chromebook and tablet range of Google Play's page
SMALL_PHONE = (720, 1280)  # inside the phone range only: the short side is under the tablet minimum of 1,080
NARROW = (320, 704)        # the smallest phone side, cheap enough for pictures with every filter type
BIG_TABLET = (1670, 3841)  # inside the tablet range only: the long side is over the phone maximum of 3,840


def varied(width, height, seed, alpha=255):
    """An RGBA picture with every filter type and varied pixels, cheap at a real size: a few random rows repeated."""
    rows = random_rows(width, 5, 4, seed, alpha)
    return encode(width, height, [rows[y % 5] for y in range(height)], filters=[y % 5 for y in range(height)])


def play_rules(**changes):
    """The real Google Play ranges, with `changes` ({kind: None to drop it, or {key: value}}) applied."""
    import play_sizes
    rules, problem = play_sizes.load_rules()
    assert problem is None, problem
    for kind, change in changes.items():
        if change is None:
            rules.pop(kind)
        else:
            rules[kind] = {**rules[kind], **change}
    return rules


class AndroidTests(Folders):
    """A Google Play release: the real data/store-play-screenshot-rules.json, with pictures of real sizes."""
    def plan(self, **kwargs):
        kwargs.setdefault("platform", "android")
        kwargs.setdefault("locales", PLAY_LOCALES)
        slots = kwargs.pop("slots", {})
        locales = kwargs.pop("locales")
        source = kwargs.pop("source", self.capture)
        return device_import.run(ANDROID_RELEASE, kwargs.pop("pack", self.pack), kwargs.pop("platform"), locales, slots, source,
                                 **kwargs)

    def picture(self, name="01.png", size=PIXEL_8, rgb=(10, 20, 30), **kwargs):
        return self.put(name, solid(*size, rgb=rgb, **kwargs))

    def test_a_play_slot_takes_no_more_than_google_plays_count(self):
        for number in range(1, 11):
            self.picture(f"{number:02d}.png", PIXEL_8, rgb=(number, 20, 30))
        shown = self.plan(locale="ja-JP", slot="phone")
        self.assertEqual(8, len(shown["items"]))
        self.assertEqual(2, len(shown["refused"]))
        for entry in shown["refused"]:
            self.assertIn("8枚", entry["reason"])
            self.assertIn("Google Play", entry["reason"])

    def test_without_a_slot_nothing_is_taken_and_the_folders_the_size_fits_are_named(self):
        self.picture("01.png", PIXEL_8)
        self.picture("02.png", SMALL_PHONE)
        self.picture("03.png", BIG_TABLET)
        before = (tree(self.capture), tree(self.pack))
        shown = self.plan(locale="ja-JP")
        self.assertEqual(before, (tree(self.capture), tree(self.pack)))
        self.assertEqual([], shown["items"])
        self.assertEqual([["phone", "tablet-7", "tablet-10"], ["phone"], ["tablet-7", "tablet-10"]],
                         [entry["candidates"] for entry in shown["refused"]])
        for entry in shown["refused"]:
            self.assertIn("--slot", entry["reason"])
            self.assertIn("推測しません", entry["reason"])
        self.assertIn("--slot phone / tablet-7 / tablet-10", shown["refused"][0]["reason"])
        self.assertIn("「phone」と「Chromebook and tablet (7-inch and 10-inch)」", shown["refused"][0]["reason"])
        self.assertNotIn("value", shown["review"])
        self.assertTrue(any("寸法からは決めません" in note for note in shown["notes"]))
        self.assertFalse(any("--pick" in note for note in shown["notes"]))
        self.picture("04.png", (300, 600))
        self.assertTrue(any("--pick" in note for note in self.plan(locale="ja-JP")["notes"]))
        (self.capture / "04.png").unlink()
        with self.assertRaisesRegex(ValueError, "取り込めない画像"):
            self.plan(locale="ja-JP", reviewed="0" * 16)
        self.assertEqual(before, (tree(self.capture), tree(self.pack)))

    def test_a_named_slot_puts_the_picture_into_the_google_play_folder(self):
        self.picture("01.png", PIXEL_8)
        before = tree(self.pack)
        shown = self.plan(locale="ja-JP", slot="phone")
        self.assertEqual(before, tree(self.pack))
        self.assertEqual([], shown["refused"])
        item = shown["items"][0]
        self.assertEqual(("phone", "ja-JP", 1, "02_images/screenshots/google-play/phone/ja-JP/shot-01.png", "phone", "removed"),
                         (item["slot"], item["locale"], item["order"], item["file"], item["title"], item["alpha"]))
        self.assertTrue(any("そのままではGoogle Playに出せません" in note for note in shown["notes"]))
        self.assertFalse(any("Apple" in note for note in shown["notes"]))
        self.assertFalse(any("寸法からは決めません" in note for note in shown["notes"]))
        tablet = self.plan(locale="ja-JP", slot="tablet-10")["items"][0]
        self.assertEqual(("tablet-10", "02_images/screenshots/google-play/tablet-10/ja-JP/shot-01.png",
                          "Chromebook and tablet (7-inch and 10-inch)"), (tablet["slot"], tablet["file"], tablet["title"]))
        self.assertNotEqual(shown["review"]["value"], self.plan(locale="ja-JP", slot="tablet-7")["review"]["value"])

    def test_a_named_slot_must_hold_the_size_and_nothing_is_rounded(self):
        cases = ((SMALL_PHONE, "tablet-7", "短い辺（720）が1080に届かない"),
                 (BIG_TABLET, "phone", "長い辺（3841）が3840を超える"),
                 ((1080, 2485), "phone", "長い辺が短い辺の2.3倍を超える"),
                 ((1080, 2485), "tablet-10", "長い辺が短い辺の2.3倍を超える"),
                 ((319, 640), "phone", "短い辺（319）が320に届かない"))
        for size, slot, text in cases:
            with self.subTest(size=size, slot=slot):
                self.picture("01.png", size)
                shown = self.plan(locale="ja-JP", slot=slot)
                self.assertEqual([], shown["items"])
                self.assertIn(text, shown["refused"][0]["reason"])
                self.assertIn("推測で当てはめず", shown["refused"][0]["reason"])
                self.assertNotIn("candidates", shown["refused"][0])
        for size, slot in (((1080, 2484), "phone"), ((1080, 2484), "tablet-7"), ((320, 736), "phone"), ((1080, 1080), "tablet-10"),
                           (BIG_TABLET, "tablet-7")):
            with self.subTest(size=size, slot=slot):
                self.picture("01.png", size)
                self.assertEqual(slot, self.plan(locale="ja-JP", slot=slot)["items"][0]["slot"])

    def test_a_size_inside_no_range_is_refused_without_candidates(self):
        self.picture("01.png", (300, 600))
        self.picture("02.png", (1080, 2500))
        shown = self.plan(locale="ja-JP")
        self.assertEqual([], shown["items"])
        for entry in shown["refused"]:
            self.assertNotIn("candidates", entry)
            self.assertIn("範囲に入っていません", entry["reason"])
            self.assertIn("撮り直してください", entry["reason"])
        self.assertIn("短い辺（300）が320に届かない", shown["refused"][0]["reason"])
        self.assertFalse(any("寸法からは決めません" in note for note in shown["notes"]))

    def test_the_slot_must_be_a_google_play_screenshot_folder(self):
        self.picture("01.png")
        for wrong in ("iphone", "ipad", "feature", "icon", "tablet"):
            with self.subTest(wrong), self.assertRaisesRegex(ValueError, "--slot は phone / tablet-7 / tablet-10 のどれか"):
                self.plan(locale="ja-JP", slot=wrong)
        with self.assertRaisesRegex(ValueError, "--slot は ipad / iphone / iphone-medium のどれか"):
            self.plan(locale="ja", locales=LOCALES, platform="ios", slot="phone")
        self.assertEqual(sorted(set(device_import.SLOTS["android"].values()) - {"feature", "icon"}),
                         sorted(device_import.PLAY_SLOTS))

    def test_the_import_writes_what_the_pack_check_accepts_for_google_play(self):
        first = self.put("01.png", varied(*NARROW, seed=1))
        self.put("02.png", varied(*NARROW, seed=2))
        sources = tree(self.capture)
        result = self.do(locale="ja-JP", slot="phone", slots={"phone": 2})
        self.assertEqual("imported", result["state"])
        self.assertEqual(sources, tree(self.capture))
        self.assertEqual([("ja-JP", "phone", 1), ("ja-JP", "phone", 2)],
                         [(image["locale"], image["slot"], image["order"]) for image in result["images"]])
        for item in result["items"]:
            written = (self.pack / item["file"]).read_bytes()
            self.assertEqual((item["width"], item["height"], 2, False), inspect_png(written))
            self.assertEqual(rgb_of(Path(item["source"]).read_bytes()), rgb_of(written))
            self.assertEqual(item["sha256"], hashlib.sha256(written).hexdigest())
        self.assertEqual(rgb_of(first.read_bytes())[7], rgb_of((self.pack / result["items"][0]["file"]).read_bytes())[7])
        manifest = json.loads((self.pack / device_import.MANIFEST).read_text())
        self.assertEqual([("02_images/screenshots/google-play/phone/ja-JP/shot-01.png", "ja-JP", 1),
                          ("02_images/screenshots/google-play/phone/ja-JP/shot-02.png", "ja-JP", 2)],
                         [(entry["file"], entry["locale"], entry["order"]) for entry in manifest["images"]])
        images, problems = inspect_images(self.pack, "android", PLAY_LOCALES, "ja-JP", {"phone": 2})
        self.assertEqual(2, len(images))
        self.assertFalse(any("ja-JP / phone" in problem or "shot-0" in problem for problem in problems))
        self.assertEqual(problems, result["pack_check"]["problems"])
        self.assertTrue(any("en-US / phone" in problem for problem in problems))
        again = self.plan(locale="ja-JP", slot="phone")
        self.assertIn("すでに素材パックの ja-JP / phone の1枚目にあります", again["refused"][0]["reason"])

    def test_an_rgb_picture_is_copied_byte_for_byte_and_a_translucent_one_is_refused(self):
        data = solid(*PIXEL_8, color=2)
        self.put("01.png", data)
        result = self.do(locale="ja-JP", slot="phone")
        self.assertEqual("none", result["items"][0]["alpha"])
        self.assertEqual(data, (self.pack / result["items"][0]["file"]).read_bytes())
        self.assertFalse(any("アルファ" in note for note in result["notes"]))
        self.put("01.png", varied(*NARROW, seed=3, alpha=254))
        shown = self.plan(locale="ja-JP", slot="phone")
        self.assertEqual([], shown["items"])
        self.assertIn("透明", shown["refused"][0]["reason"])

    def test_language_folders_go_to_the_google_play_codes(self):
        for name, rgb in (("ja", (1, 1, 1)), ("en-GB", (2, 2, 2)), ("zh-Hans", (3, 3, 3))):
            self.picture(f"{name}/01.png", rgb=rgb)
        shown = self.plan(slot="phone", locales=["ja-JP", "en-GB", "zh-CN"])
        self.assertEqual([("ja", "ja-JP"), ("en-GB", "en-GB"), ("zh-Hans", "zh-CN")],
                         [(item["language"], item["locale"]) for item in shown["items"]])
        self.assertEqual("02_images/screenshots/google-play/phone/zh-CN/shot-01.png", shown["items"][2]["file"])
        with self.assertRaisesRegex(ValueError, "「en-GB」.*対象の言語: ja-JP、en-US.*--locale-map en-GB="):
            self.plan(slot="phone")
        mapped = self.plan(slot="phone", locales=["ja-JP", "en-US", "zh-CN"], locale_map=["en-GB=en-US"])
        self.assertEqual(["ja-JP", "en-US", "zh-CN"], [item["locale"] for item in mapped["items"]])

    def test_a_language_with_no_google_play_code_of_the_target_is_refused_until_named(self):
        self.picture("ja/01.png", rgb=(1, 1, 1))
        self.picture("fr/01.png", rgb=(2, 2, 2))
        with self.assertRaisesRegex(ValueError, "「fr」.*推測しません。--locale-map fr="):
            self.plan(slot="phone", locales=["ja-JP", "fr-FR"])
        shown = self.plan(slot="phone", locales=["ja-JP", "fr-FR"], locale_map=["fr=fr-FR"])
        self.assertEqual(["ja-JP", "fr-FR"], [item["locale"] for item in shown["items"]])
        with self.assertRaisesRegex(ValueError, "「fr」"):
            self.plan(slot="phone", locales=["ja-JP", "fr-FR"], locale_map=["fr=fr"])
        (self.capture / "fr" / "01.png").unlink()
        (self.capture / "fr").rmdir()
        self.picture("es-MX/01.png", rgb=(3, 3, 3))  # Apple lists es-MX; Google Play does not
        with self.assertRaisesRegex(ValueError, "「es-MX」"):
            self.plan(slot="phone", locales=["ja-JP", "es-419"])

    def test_a_flat_folder_takes_the_locale_in_either_stores_code(self):
        self.picture("01.png")
        for text, expected in (("ja-JP", "ja-JP"), ("ja", "ja-JP"), ("en-US", "en-US"), ("en", "en-US"), ("JA-jp", "ja-JP")):
            with self.subTest(text):
                self.assertEqual(expected, self.plan(locale=text, slot="phone")["items"][0]["locale"])
        for text in ("fr", "fr-FR", "zh-Hans", "xx"):
            with self.subTest(text), self.assertRaisesRegex(ValueError, "この対象版の言語ではありません（対象の言語: ja-JP、en-US）"):
                self.plan(locale=text, slot="phone")
        with self.assertRaisesRegex(ValueError, "--locale"):
            self.plan(slot="phone")

    def test_a_tablet_folder_without_a_count_is_said_so(self):
        self.picture("01.png")
        note = "予定0枚として数える"
        self.assertTrue(any(note in text for text in self.plan(locale="ja-JP", slot="tablet-7")["notes"]))
        self.assertFalse(any(note in text for text in self.plan(locale="ja-JP", slot="tablet-7", slots={"tablet-7": 1})["notes"]))
        self.assertFalse(any("slots" in text for text in self.plan(locale="ja-JP", slot="phone")["notes"]))
        result = self.do(locale="ja-JP", slot="tablet-10")
        self.assertIn("ja-JP / tablet-10 の掲載順または枚数を確認してください（予定 0 枚）。", result["pack_check"]["problems"])
        self.assertEqual([("tablet-10", 1)], [(image["slot"], image["order"]) for image in result["images"]])

    def test_the_google_play_ranges_are_needed_and_their_age_is_said(self):
        import play_sizes
        self.picture("01.png")
        with patch("play_sizes.load_rules", return_value=({}, play_sizes.UNREADABLE)), \
                self.assertRaisesRegex(ValueError, "Google Playの画像サイズの資料を読み込めません。.*取り込みません"):
            self.plan(locale="ja-JP", slot="phone")
        with patch("play_sizes.load_rules", return_value=(play_rules(phone={"stale": True}), None)):
            notes = self.plan(locale="ja-JP", slot="phone")["notes"]
        self.assertTrue(any("Google Playの画像サイズの資料の確認から日数" in note for note in notes))
        self.assertFalse(any("Screenshot specifications" in note for note in notes))
        with patch("play_sizes.load_rules", return_value=(play_rules(tablet=None), None)):
            shown = self.plan(locale="ja-JP", slot="tablet-7")
            self.assertIn("未確認", shown["refused"][0]["reason"])
            self.assertEqual(["phone"], self.plan(locale="ja-JP")["refused"][0]["candidates"])
        self.assertFalse(any("日数" in note for note in self.plan(locale="ja-JP", slot="phone")["notes"]))

    def test_links_on_the_google_play_path_are_never_followed(self):
        self.picture("01.png")
        outside = self.root / "outside"
        outside.mkdir()
        for link, text in (("02_images/screenshots/google-play", "google-play"), ("02_images/screenshots/google-play/phone", "phone"),
                           ("02_images/screenshots/google-play/phone/ja-JP", "ja-JP")):
            with self.subTest(link):
                self.pack.joinpath(link).parent.mkdir(parents=True, exist_ok=True)
                self.pack.joinpath(link).symlink_to(outside)
                with self.assertRaisesRegex(ValueError, f"「{text}」がリンク"):
                    self.plan(locale="ja-JP", slot="phone")
                self.assertEqual([], os.listdir(outside))
                self.pack.joinpath(link).unlink()

    def test_ios_and_google_play_pictures_share_one_manifest(self):
        self.picture("01.png")
        self.do(locale="ja-JP", slot="phone")
        self.add_existing("iphone", "ja", 1)
        ios_images, _ = inspect_images(self.pack, "ios", LOCALES, "ja", {})
        play_images, _ = inspect_images(self.pack, "android", PLAY_LOCALES, "ja-JP", {})
        self.assertEqual([("iphone", "ja")], [(image["slot"], image["locale"]) for image in ios_images])
        self.assertEqual([("phone", "ja-JP")], [(image["slot"], image["locale"]) for image in play_images])
        self.picture("01.png", rgb=(9, 9, 9))
        self.assertEqual(2, self.plan(locale="ja-JP", slot="phone")["items"][0]["order"])


class AndroidCommandTests(unittest.TestCase):
    """The command line with the Google Play release that `start` registered beside the iOS one."""
    start = CommandTests.start
    run_import = CommandTests.run_import

    def setUp(self):
        CommandTests.setUp(self)
        self.release = "simple-timer/android/1.0.0/1/production"

    def picture(self, name, size=PIXEL_8, rgb=(10, 20, 30)):
        path = self.capture / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(solid(*size, rgb=rgb))

    def test_the_google_play_release_asks_for_the_slot_and_then_imports(self):
        self.picture("ja/01.png", rgb=(1, 2, 3))
        self.picture("en-US/01.png", rgb=(4, 5, 6))
        shown = self.run_import(locale=None)
        self.assertEqual([["phone", "tablet-7", "tablet-10"]] * 2, [entry["candidates"] for entry in shown["refused"]])
        shown = self.run_import(locale=None, slot="phone")
        self.assertEqual([("ja-JP", "02_images/screenshots/google-play/phone/ja-JP/shot-01.png"),
                          ("en-US", "02_images/screenshots/google-play/phone/en-US/shot-01.png")],
                         [(item["locale"], item["file"]) for item in shown["items"]])
        result = self.run_import(locale=None, slot="phone", reviewed=shown["review"]["value"])
        self.assertEqual("imported", result["state"])
        self.assertEqual(2, result["pack_images_after"])
        self.assertNotIn("images", result)
        self.assertNotIn("size_classes", result)
        self.assertNotIn("required_sizes", result)
        with database(self.folder) as db:
            release = fetch(db, "releases", self.release)
            profile = fetch(db, "profiles", release["app"])
            with patch("launchtower.git_source", return_value="src"), patch("launchtower.declaration_source", return_value="src"):
                check = {item["name"]: item for item in snapshot(db, profile, release)[0]["checks"]}["screenshots"]
        self.assertIn("phone の掲載順または枚数", check["message"])
        self.assertNotIn("shot-01.png", check["message"])

    def test_the_handler_passes_each_option_on(self):
        self.picture("01.png", rgb=(1, 1, 1))
        self.picture("02.png", size=SMALL_PHONE, rgb=(2, 2, 2))
        shown = self.run_import(locale="ja", pick=["02"], slot="phone")
        self.assertEqual([("02", "phone", "ja-JP")], [(item["number"], item["slot"], item["locale"]) for item in shown["items"]])
        mapped = self.run_import(locale="en-US", pick=["01"], slot="tablet-7")
        self.assertEqual([("01", "tablet-7", "en-US")], [(item["number"], item["slot"], item["locale"]) for item in mapped["items"]])
        with self.assertRaisesRegex(ValueError, "--slot は phone"):
            self.run_import(slot="iphone")

if __name__ == "__main__":
    unittest.main()
