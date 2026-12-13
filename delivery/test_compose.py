"""screenshot-compose without a Mac: the drawing helper is replaced by a fake that measures every character as a fixed
share of the size and paints one colour, so line breaking, fitting, the checks, the PNG and the output folder are tested
on any machine. What only a real Mac can answer is listed in docs/SCREENSHOT-COMPOSE.md."""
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

import compose
import compose_helper
import compose_layout as layout
from assets import PNG, inspect_png
from storegate import database, execute, fetch

ROOT = Path(__file__).resolve().parent.parent
PHONE = (300, 600)     # a small stand-in for an iPhone size of Apple's page
OTHER_PHONE = (270, 540)
TABLET = (450, 600)    # a small stand-in for an iPad size
PLAY_PHONE = (400, 800)


def classes():
    def entry(identifier, kind, *sizes):
        return {"id": identifier, "kind": kind, "title": identifier, "sizes": list(sizes), "source_url": "https://example.com",
                "verified_on": "2026-12-09", "stale": False, "required": True, "same_size": False}
    return [entry("APPLE-SHOT-IPHONE-DYNAMIC-ISLAND-LARGE", "iphone", PHONE, OTHER_PHONE),
            entry("APPLE-SHOT-IPAD-13", "ipad", TABLET)]


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def picture(width, height, rgb=(30, 60, 90), alpha=False):
    pixel = bytes(rgb) + (b"\xff" if alpha else b"")
    color = 6 if alpha else 2
    return (PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + pixel * width) * height)) + chunk(b"IEND", b""))


def advance(char, size):
    if char == " ":
        return 0.3 * size
    return size if layout.set_one_by_one(char) else 0.55 * size


class FakeHelper:
    """Measures each character as a fixed share of the size and paints the background colour only."""
    version = "fake"

    def __init__(self, missing=(), fallback=(), fail_on=None):
        self.missing, self.fallback, self.fail_on = set(missing), set(fallback), fail_on
        self.measured, self.scenes = [], []

    def measure(self, items):
        self.measured.append(items)
        answers = []
        for item in items:
            size = item["size"]
            answers.append({"widths": [sum(advance(char, size) for char in text) for text in item["texts"]],
                            "ascent": 0.8 * size, "descent": 0.2 * size, "fonts": ["FakeSans"],
                            "missing": [[f"U+{ord(c):04X}" for c in text if c in self.missing] for text in item["texts"]],
                            "fallback": [[f"U+{ord(c):04X}" for c in text if c in self.fallback] for text in item["texts"]]})
        return answers

    def render(self, scene):
        self.scenes.append(scene)
        if self.fail_on is not None and len(self.scenes) == self.fail_on:
            raise ValueError("描画の補助プログラムが止まりました（render）: テスト")
        color = scene["background"].get("color") or scene["background"]["colors"][0]
        return bytes(round(value * 255) for value in color) * (scene["width"] * scene["height"])


def template(**changes):
    base = json.loads((ROOT / "templates/screenshot-compose.example.json").read_text())
    for key, value in changes.items():
        base[key] = value
    return base


class LayoutTests(unittest.TestCase):
    def widths(self, text, size=10):
        return {piece: sum(advance(c, size) for c in piece) for paragraph in layout.paragraphs(text) for piece, _ in paragraph}

    def test_japanese_breaks_between_characters_but_keeps_the_prohibited_ones_attached(self):
        text = "写真を「すばやく」整理。ワンタップで共有、すぐに完了ー"
        blocks = layout.paragraphs(text)
        widths = self.widths(text)
        for limit in range(20, 160, 7):
            lines = layout.wrap(blocks, widths, 3.0, limit)
            if lines is None:
                continue
            self.assertEqual(text, "".join(lines))
            for line in lines:
                self.assertNotIn(line[0], layout.NO_START, lines)
                self.assertNotIn(line[-1], layout.NO_END, lines)

    def test_small_kana_and_long_vowel_marks_never_start_a_line(self):
        pieces = [piece for piece, _ in layout.paragraphs("チェックしよう")[0]]
        self.assertTrue(all(piece[0] not in "ェッょー" for piece in pieces), pieces)
        self.assertIn("チェ", pieces[0])

    def test_a_word_is_never_split_and_a_space_is_dropped_at_a_break(self):
        blocks = layout.paragraphs("Organize photos instantly")
        widths = self.widths("Organize photos instantly")
        lines = layout.wrap(blocks, widths, 3.0, 50)
        self.assertEqual(["Organize", "photos", "instantly"], lines)

    def test_a_word_wider_than_the_line_is_refused_not_cut(self):
        blocks = layout.paragraphs("Supercalifragilistic")
        widths = self.widths("Supercalifragilistic")
        self.assertIsNone(layout.wrap(blocks, widths, 3.0, 40))
        self.assertEqual(["Supercalifragilistic"], layout.unbreakable(blocks, widths, 40))

    def test_a_written_line_break_is_kept(self):
        blocks = layout.paragraphs("一行目\n二行目")
        self.assertEqual(["一行目", "二行目"], layout.wrap(blocks, self.widths("一行目\n二行目"), 3.0, 1000))

    def test_balanced_lines_are_closer_in_length_with_the_same_count(self):
        text = "あいうえおかきくけこさしすせそたち"
        blocks, widths = layout.paragraphs(text), self.widths(text)
        greedy = layout.wrap(blocks, widths, 3.0, 150)
        even = layout.balanced(blocks, widths, 3.0, 150)
        self.assertEqual(len(greedy), len(even))
        self.assertEqual(text, "".join(even))
        self.assertLess(max(map(len, even)) - min(map(len, even)), max(map(len, greedy)) - min(map(len, greedy)))

    def test_ellipses_and_dashes_stay_together(self):
        pieces = [piece for piece, _ in layout.paragraphs("待って……そして——終わり")[0]]
        self.assertTrue(any("……" in piece for piece in pieces), pieces)
        self.assertTrue(any("——" in piece for piece in pieces), pieces)

    def test_right_to_left_languages(self):
        for code in ("ar", "ar-SA", "he", "fa-IR", "ur"):
            self.assertTrue(layout.is_rtl(code), code)
        for code in ("ja", "en-US", "zh-Hans"):
            self.assertFalse(layout.is_rtl(code), code)
        self.assertEqual(100 - 10 - 40, layout.line_x(100, 40, 10, "start", True))
        self.assertEqual(10, layout.line_x(100, 40, 10, "start", False))
        self.assertEqual(30, layout.line_x(100, 40, 10, "center", True))

    def test_sizes_go_down_to_the_floor(self):
        self.assertEqual([20, 18, 16, 15], layout.candidate_sizes(20, 15))
        self.assertEqual([15], layout.candidate_sizes(15, 15))

    def test_gradient_line_follows_the_css_angle(self):
        start, end = layout.gradient_line(100, 200, 180)
        self.assertAlmostEqual(0, start[1])
        self.assertAlmostEqual(200, end[1])
        self.assertAlmostEqual(50, start[0])
        low, high = layout.gradient_range(start, end, (0, 0, 100, 20))
        self.assertAlmostEqual(0, low)
        self.assertAlmostEqual(0.1, high)


class ColorTests(unittest.TestCase):
    def test_wcag_contrast(self):
        self.assertAlmostEqual(21.0, compose.contrast([255, 255, 255], [0, 0, 0]), places=3)
        self.assertAlmostEqual(1.0, compose.contrast([90, 90, 90], [90, 90, 90]))
        self.assertLess(compose.contrast([0x77, 0x77, 0x77], [255, 255, 255]), 4.5)
        self.assertGreater(compose.contrast([0x76, 0x76, 0x76], [255, 255, 255]), 4.5)

    def test_gradient_samples_cover_the_part_behind_the_text(self):
        background = {"type": "gradient", "colors": [[0, 0, 0], [255, 255, 255]], "angle": 180}
        samples = compose.background_colors(background, 100, 100, (0, 0, 100, 50))
        self.assertEqual([0, 0, 0], samples[0])
        self.assertEqual([128, 128, 128], samples[-1])


class PngTests(unittest.TestCase):
    def test_up_filter_matches_the_specification(self):
        source = random.Random(4)
        for size in (1, 3, 7, 300):
            row = bytes(source.randrange(256) for _ in range(size))
            prior = bytes(source.randrange(256) for _ in range(size))
            self.assertEqual(bytes((a - b) & 255 for a, b in zip(row, prior)), compose.up_filter(row, prior))

    def test_the_png_is_rgb_without_alpha_time_or_text_and_decodes_to_the_pixels(self):
        source = random.Random(5)
        width, height = 13, 7
        pixels = bytes(source.randrange(256) for _ in range(width * height * 3))
        data = compose.encode_png(width, height, pixels)
        self.assertEqual((width, height, 2, False), inspect_png(data))
        self.assertEqual(data, compose.encode_png(width, height, pixels))
        kinds, offset, idat = [], 8, b""
        while offset < len(data):
            length, kind = struct.unpack_from(">I4s", data, offset)
            kinds.append(kind)
            if kind == b"IDAT":
                idat += data[offset + 8:offset + 8 + length]
            offset += 12 + length
        self.assertEqual([b"IHDR", b"sRGB", b"IDAT", b"IEND"], kinds)
        raw = zlib.decompress(idat)
        rows, prior = [], bytes(width * 3)
        for y in range(height):
            line = raw[y * (1 + width * 3):(y + 1) * (1 + width * 3)]
            body = bytes((value + (prior[i] if line[0] == 2 else 0)) & 255 for i, value in enumerate(line[1:]))
            rows.append(body)
            prior = body
        self.assertEqual(pixels, b"".join(rows))


class Workspace(unittest.TestCase):
    """A capture folder, a listing folder and an output place, with Apple's sizes replaced by small ones."""
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.capture = self.root / "capture"
        self.capture.mkdir()
        self.listing = self.root / "listing" / "ios"
        self.workspace = self.root / "workspace"
        self.out = self.root / "out"
        self.template_path = self.root / "template.json"
        self.write_template(template())
        for name in ("screenshot_sizes.size_classes",):
            patcher = patch(name, return_value=(classes(), None))
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_template(self, value):
        self.template_path.write_text(json.dumps(value), encoding="utf-8")

    def shot(self, name, size=PHONE, **kwargs):
        path = self.capture / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(picture(*size, **kwargs))
        return path

    def captions(self, locale, entries, listing=None):
        folder = (listing or self.listing) / locale
        folder.mkdir(parents=True, exist_ok=True)
        (folder / compose.CAPTIONS_FILE).write_text(json.dumps({"version": 1, "captions": entries}, ensure_ascii=False),
                                                    encoding="utf-8")

    def run_compose(self, helper=None, platform="ios", locales=("ja", "en-US"), listing=None, **kwargs):
        self.helper = helper or FakeHelper()
        values = {"locale": "ja", **kwargs}
        return compose.run("demo/ios/1.0.0/1/production", platform, list(locales), str(listing or self.listing), str(self.capture),
                           str(self.template_path), str(kwargs.pop("out", self.out)), self.workspace, helper=self.helper,
                           **{key: value for key, value in values.items() if key != "out"})


class RunTests(Workspace):
    def test_a_picture_is_written_at_the_store_size_with_its_caption_and_the_source_is_unchanged(self):
        source = self.shot("01.png")
        before = source.read_bytes()
        self.captions("ja", {"01": {"headline": "写真をすばやく整理", "subtitle": "ワンタップで共有できます"}})
        result = self.run_compose()
        self.assertEqual(before, source.read_bytes())
        item = result["written"][0]
        self.assertEqual("300x600/ja/01.png", item["file"])
        data = (self.out / item["file"]).read_bytes()
        self.assertEqual((300, 600, 2, False), inspect_png(data))
        self.assertEqual(hashlib.sha256(data).hexdigest(), item["sha256"])
        self.assertEqual(hashlib.sha256(before).hexdigest(), item["source_sha256"])
        self.assertEqual({"headline", "subtitle"}, set(item["sizes"]))
        self.assertGreaterEqual(item["sizes"]["headline"], round(compose.FLOOR["headline"] * 300))
        texts = [layer for layer in self.helper.scenes[0]["layers"] if layer["type"] == "text"]
        self.assertEqual("写真をすばやく整理", "".join(layer["text"] for layer in texts if layer["size"] == item["sizes"]["headline"]))
        self.assertTrue(all(layer["font"] == {"kind": "system", "weight": layer["font"]["weight"]} for layer in texts))
        self.assertIn(compose.APPLE_FRAME_NOTE, result["notes"])
        self.assertTrue(result["helper"].startswith("compose-render/"))
        self.assertGreaterEqual(item["contrast"]["ratio"], item["contrast"]["required"])

    def test_the_same_input_gives_the_same_bytes(self):
        self.shot("01.png")
        self.captions("ja", {"01": {"headline": "同じ入力"}})
        first = self.run_compose()["written"][0]["sha256"]
        second = self.run_compose(out=self.root / "again")["written"][0]["sha256"]
        self.assertEqual(first, second)

    def test_a_missing_language_is_named_and_nothing_is_filled_in(self):
        self.shot("ja/01.png")
        self.shot("en-US/01.png")
        self.captions("ja", {"01": {"headline": "整理"}})
        with self.assertRaisesRegex(ValueError, "言語「en-US」のキャプションの原稿がありません") as caught:
            self.run_compose(locale=None)
        self.assertIn("機械翻訳", str(caught.exception))
        self.assertFalse(self.out.exists())

    def test_a_picture_without_a_headline_stops(self):
        self.shot("01.png")
        self.shot("02.png")
        self.captions("ja", {"01": {"headline": "整理"}, "02": {"headline": "", "subtitle": "補足だけ"}})
        with self.assertRaisesRegex(ValueError, "画像 02.*見出し"):
            self.run_compose()
        self.assertFalse(self.out.exists())

    def test_picked_numbers_only(self):
        self.shot("01.png")
        self.shot("02.png")
        self.captions("ja", {"02": {"headline": "二枚目"}})
        result = self.run_compose(pick=["2"])
        self.assertEqual(["300x600/ja/02.png"], [item["file"] for item in result["written"]])

    def test_a_ranking_or_a_price_stops_and_emoji_only_warns(self):
        self.shot("01.png")
        for text, pattern in (("No.1 photo app", "BOTH-METADATA-DECORATION"), ("今だけ¥500", "BOTH-SCREENSHOT-PRICE"),
                              ("ずっと無料で使える", "BOTH-SCREENSHOT-PRICE"), ("Works on Android too", "APPLE-2.3-CROSS-PLATFORM-REFERENCE"),
                              ("lorem ipsum", "BOTH-PLACEHOLDER")):
            self.captions("ja", {"01": {"headline": text}})
            with self.assertRaisesRegex(ValueError, pattern):
                self.run_compose()
            self.assertFalse(self.out.exists())
        self.captions("ja", {"01": {"headline": "写真を整理 📷"}})
        result = self.run_compose(helper=FakeHelper())
        self.assertTrue(any("emoji" in warning for warning in result["warnings"]), result["warnings"])

    def test_counts_are_listed_to_check(self):
        self.shot("01.png")
        self.captions("ja", {"01": {"headline": "102種類のテンプレート"}})
        result = self.run_compose()
        self.assertEqual(["102種類"], result["claims"][0]["claims"])

    def test_play_words_to_avoid_warn_and_a_frame_on_play_is_noted(self):
        listing = self.root / "listing" / "android"
        self.shot("01.png", size=PLAY_PHONE)
        self.captions("ja-JP", {"01": {"headline": "新登場の整理アプリ"}}, listing=listing)
        result = self.run_compose(platform="android", locales=("ja-JP",), listing=listing, locale="ja-JP")
        self.assertTrue(any("新登場" in warning for warning in result["warnings"]), result["warnings"])
        self.assertTrue(any("端末の画像" in warning for warning in result["warnings"]), result["warnings"])
        self.assertEqual("400x800/ja-JP/01.png", result["written"][0]["file"])

    def test_play_captions_over_the_share_google_allows_stop(self):
        listing = self.root / "listing" / "android"
        self.shot("01.png", size=PLAY_PHONE)
        self.captions("ja-JP", {"01": {"headline": "あ" * 20, "subtitle": "い" * 24}}, listing=listing)
        big = template(caption={**template()["caption"], "max_height": 0.6,
                                "headline": {"weight": "bold", "size": 0.12, "min_size": 0.12, "max_lines": 6},
                                "subtitle": {"weight": "regular", "size": 0.1, "min_size": 0.1, "max_lines": 6}})
        self.write_template(big)
        with self.assertRaisesRegex(ValueError, "20%以下"):
            self.run_compose(platform="android", locales=("ja-JP",), listing=listing, locale="ja-JP")

    def test_text_that_does_not_fit_stops_and_is_never_cut(self):
        self.shot("01.png")
        self.captions("ja", {"01": {"headline": "Supercalifragilisticexpialidocious"}})
        with self.assertRaisesRegex(ValueError, "折り返せない部分.*省略や切り捨てはしません"):
            self.run_compose()
        self.captions("ja", {"01": {"headline": "あ" * 80}})
        with self.assertRaisesRegex(ValueError, "行に収まりません"):
            self.run_compose()
        self.assertFalse(self.out.exists())

    def test_text_shrinks_before_it_stops(self):
        self.shot("01.png")
        self.captions("ja", {"01": {"headline": "あ" * 36}})
        result = self.run_compose()
        size = result["written"][0]["sizes"]["headline"]
        self.assertLess(size, round(0.075 * 300))
        self.assertGreaterEqual(size, round(0.05 * 300))
        texts = [layer["text"] for layer in self.helper.scenes[0]["layers"] if layer["type"] == "text"]
        self.assertEqual("あ" * 36, "".join(texts))

    def test_low_contrast_stops(self):
        self.shot("01.png")
        self.captions("ja", {"01": {"headline": "読みにくい"}})
        pale = template(caption={**template()["caption"], "color": "#C9D8FF"})
        self.write_template(pale)
        with self.assertRaisesRegex(ValueError, "コントラスト.*WCAG 2.1"):
            self.run_compose()

    def test_a_template_below_the_size_floor_is_refused(self):
        tiny = template(caption={**template()["caption"],
                                 "subtitle": {"weight": "regular", "size": 0.04, "min_size": 0.02, "max_lines": 2}})
        self.write_template(tiny)
        with self.assertRaisesRegex(ValueError, "読みやすさの下限"):
            compose.load_template(self.template_path)

    def test_template_typos_and_bad_values_are_refused(self):
        for broken, pattern in ((dict(template(), colour="#000000"), "知らない項目"),
                                (template(background={"type": "solid", "color": "red"}), "#RRGGBB"),
                                (template(version=2), "version"),
                                (template(frame={"type": "phone"}), "generated・image・none"),
                                (template(caption={**template()["caption"], "position": "middle"}), "top か bottom")):
            self.write_template(broken)
            with self.assertRaisesRegex(ValueError, pattern):
                compose.load_template(self.template_path)

    def test_a_template_without_captions_needs_no_copy(self):
        self.shot("01.png")
        self.write_template(dict(template(), caption=None, frame={"type": "none", "radius": 0.03}))
        result = self.run_compose()
        self.assertNotIn("captions", result)
        self.assertEqual(["image"], [layer["type"] for layer in self.helper.scenes[0]["layers"] if layer["type"] != "rect"])

    def test_a_character_no_font_draws_stops_with_its_code_point(self):
        self.shot("01.png")
        self.captions("ja", {"01": {"headline": "記号͸です"}})
        with self.assertRaisesRegex(ValueError, "U\\+0378"):
            self.run_compose(helper=FakeHelper(missing={"͸"}))

    def test_characters_from_another_font_only_warn(self):
        self.shot("01.png")
        self.captions("ja", {"01": {"headline": "日本語"}})
        font = self.root / "Mine.ttf"
        font.write_bytes(b"not read by the fake helper")
        result = self.run_compose(helper=FakeHelper(fallback={"日"}), font=str(font))
        self.assertTrue(any("U+65E5" in warning for warning in result["warnings"]), result["warnings"])
        texts = [layer for layer in self.helper.scenes[0]["layers"] if layer["type"] == "text"]
        self.assertEqual({"kind": "file", "path": str(font.resolve())}, texts[0]["font"])

    def test_right_to_left_captions_align_to_the_right(self):
        self.shot("01.png")
        self.captions("ar-SA", {"01": {"headline": "نظم صورك"}})
        start = template(caption={**template()["caption"], "align": "start"})
        self.write_template(start)
        self.run_compose(locales=("ar-SA",), locale="ar-SA")
        text = [layer for layer in self.helper.scenes[0]["layers"] if layer["type"] == "text"][0]
        self.assertTrue(text["rtl"])
        width = sum(advance(c, text["size"]) for c in text["text"])
        self.assertAlmostEqual(300 - 0.06 * 300, text["x"] + width, places=2)

    def test_apple_sizes_are_kept_to_the_store_list_and_to_the_same_kind_of_device(self):
        self.shot("01.png")
        self.captions("ja", {"01": {"headline": "整理"}})
        with self.assertRaisesRegex(ValueError, "Appleの公式ページにある"):
            self.run_compose(size="301x600")
        with self.assertRaisesRegex(ValueError, "端末の種類が違います"):
            self.run_compose(size="450x600")
        result = self.run_compose(size="270x540")
        self.assertEqual("270x540/ja/01.png", result["written"][0]["file"])

    def test_play_sizes_are_kept_to_the_range(self):
        listing = self.root / "listing" / "android"
        self.shot("01.png", size=PLAY_PHONE)
        self.captions("ja-JP", {"01": {"headline": "整理"}}, listing=listing)
        with self.assertRaisesRegex(ValueError, "Google Playの画面サイズの範囲に入りません"):
            self.run_compose(platform="android", locales=("ja-JP",), listing=listing, locale="ja-JP", size="300x900")

    def test_a_small_source_drawn_larger_is_warned(self):
        self.shot("01.png", size=OTHER_PHONE)
        self.captions("ja", {"01": {"headline": "整理"}})
        self.write_template(dict(template(), caption=None, margin=0, frame={"type": "none", "radius": 0}))
        result = self.run_compose(size="300x600")
        self.assertTrue(any("拡大" in warning for warning in result["warnings"]), result["warnings"])

    def test_the_output_folder_must_be_new_or_empty_and_outside_guarded_places(self):
        self.shot("01.png")
        self.captions("ja", {"01": {"headline": "整理"}})
        self.out.mkdir()
        (self.out / "keep.txt").write_text("x")
        with self.assertRaisesRegex(ValueError, "空ではありません"):
            self.run_compose()
        self.assertEqual(["keep.txt"], os.listdir(self.out))
        with self.assertRaisesRegex(ValueError, "作業領域とリポジトリの外"):
            self.run_compose(out=self.workspace / "composed")
        with self.assertRaisesRegex(ValueError, "作業領域とリポジトリの外"):
            self.run_compose(out=ROOT / "composed-test")
        with self.assertRaisesRegex(ValueError, "素材パック"):
            self.run_compose(out=self.root / "pack" / "02_images" / "x")

    def test_a_failure_while_drawing_leaves_nothing_behind(self):
        self.shot("01.png")
        self.shot("02.png")
        self.captions("ja", {"01": {"headline": "一枚目"}, "02": {"headline": "二枚目"}})
        with self.assertRaisesRegex(ValueError, "補助プログラムが止まりました"):
            self.run_compose(helper=FakeHelper(fail_on=2))
        self.assertFalse(self.out.exists())

    def test_a_write_failure_removes_what_this_run_made(self):
        self.shot("01.png")
        self.shot("02.png")
        self.captions("ja", {"01": {"headline": "一枚目"}, "02": {"headline": "二枚目"}})
        self.out.mkdir()
        real = open
        calls = []

        def failing(path, mode="r", *args, **kwargs):
            if mode == "xb":
                calls.append(path)
                if len(calls) == 2:
                    raise OSError("disk full")
            return real(path, mode, *args, **kwargs)

        with patch("builtins.open", failing), self.assertRaises(OSError):
            self.run_compose()
        self.assertEqual([], os.listdir(self.out))

    def test_an_image_frame_needs_transparency_and_a_matching_screen(self):
        self.shot("01.png")
        self.captions("ja", {"01": {"headline": "整理"}})
        frame = self.root / "frame.png"
        frame.write_bytes(picture(340, 680))
        self.write_template(template(frame={"type": "image", "path": "frame.png", "screen": [20, 40, 300, 600]}))
        with self.assertRaisesRegex(ValueError, "透明な部分がありません"):
            compose.load_template(self.template_path)
        frame.write_bytes(picture(340, 680, alpha=True))
        self.write_template(template(frame={"type": "image", "path": "frame.png", "screen": [20, 40, 300, 700]}))
        with self.assertRaisesRegex(ValueError, "はみ出しています"):
            compose.load_template(self.template_path)
        self.write_template(template(frame={"type": "image", "path": "frame.png", "screen": [20, 40, 300, 500]}))
        with self.assertRaisesRegex(ValueError, "縦横比が合いません"):
            self.run_compose()
        self.write_template(template(frame={"type": "image", "path": "frame.png", "screen": [20, 40, 150, 300]}))
        result = self.run_compose()
        self.assertIn(compose.IMAGE_FRAME_NOTE, result["notes"])
        kinds = [layer["type"] for layer in self.helper.scenes[0]["layers"]]
        self.assertEqual(["image", "overlay"], kinds[:2])

    def test_captions_with_control_characters_or_a_wrong_shape_are_refused(self):
        self.shot("01.png")
        self.captions("ja", {"01": {"headline": "見えない​の文字"}})
        with self.assertRaisesRegex(ValueError, "制御文字"):
            self.run_compose()
        self.captions("ja", {"1": {"headline": "番号"}})
        with self.assertRaisesRegex(ValueError, "2桁の画像番号"):
            self.run_compose()


class ScaffoldTests(unittest.TestCase):
    def test_start_writes_an_empty_caption_file_compose_reads(self):
        import start
        self.assertEqual(compose.CAPTIONS_FILE, start.CAPTIONS_FILE)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ja" / compose.CAPTIONS_FILE
            path.parent.mkdir()
            path.write_text(start.CAPTIONS_SCAFFOLD, encoding="utf-8")
            self.assertEqual({}, compose.load_captions(folder, "ja")[0])


class AuditScriptTests(unittest.TestCase):
    def test_the_listing_audit_keeps_its_rules_in_one_place(self):
        audit = compose.audit_module()
        found = audit.text_findings([], {"name": "Best App 📷", "description": "coming soon to Android"}, True)
        self.assertEqual(["BOTH-METADATA-DECORATION", "BOTH-METADATA-DECORATION", "APPLE-2.3-CROSS-PLATFORM-REFERENCE",
                          "APPLE-2.3-FUTURE-FUNCTIONALITY"], [item["rule"] for item in found])

    def test_claims_from_reads_a_caption_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / compose.CAPTIONS_FILE
            path.write_text(json.dumps({"version": 1, "captions": {"01": {"headline": "102種類のテンプレート"}}},
                                       ensure_ascii=True), encoding="utf-8")
            # The two URLs keep the listing free of high findings, which exit 2 since metadata-audit's exit code change.
            done = subprocess.run([sys.executable, str(ROOT / "scripts/metadata-audit.py"), "--name", "Timer",
                                   "--privacy_url", "https://timer.host.invalid/privacy",
                                   "--support_url", "https://timer.host.invalid/support",
                                   "--claims-from", str(path)], capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        self.assertIn("102種類", done.stdout)


class HelperTests(unittest.TestCase):
    def test_the_version_names_the_protocol_and_the_source(self):
        digest = hashlib.sha256(compose_helper.SOURCE.read_bytes()).hexdigest()[:16]
        self.assertEqual(f"compose-render/{compose_helper.PROTOCOL}/{digest}", compose_helper.version())
        self.assertEqual(f"compose-render-{digest}", compose_helper.binary_path("/tmp/ws").name)

    def test_drawing_needs_macos(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(compose_helper.sys, "platform", "linux"):
            with self.assertRaisesRegex(ValueError, "macOS でだけ"):
                compose_helper.build(folder)

    def test_a_busy_mac_does_not_build(self):
        stopped = compose_helper.builds.BuildStopped("build_running", "別の実行中のビルドがあります（xcodebuild）。", "待つ")
        with tempfile.TemporaryDirectory() as folder, patch.object(compose_helper.sys, "platform", "darwin"), \
                patch("compose_helper._xcrun_finds_swiftc", return_value=True), \
                patch("compose_helper.Path.exists", return_value=True), \
                patch("builds.memory_problem", return_value=None), patch("builds.running_build_problem", return_value=stopped), \
                patch("builds.run") as run:
            with self.assertRaisesRegex(ValueError, "別の実行中のビルド"):
                compose_helper.build(folder)
        run.assert_not_called()

    def test_a_built_helper_is_reused_and_called_with_an_argument_list(self):
        with tempfile.TemporaryDirectory() as folder:
            target = compose_helper.binary_path(folder)
            target.parent.mkdir(parents=True)
            target.write_text("#!/bin/sh\n")
            target.chmod(0o755)
            with patch("builds.run") as run:
                self.assertEqual(target, compose_helper.build(folder))
            run.assert_not_called()
            calls = []

            class Done:
                returncode, stdout, stderr = 0, json.dumps({"items": [{"widths": [1.0]}]}).encode(), b""

            def fake_feed(path, mode, request):
                calls.append((path, mode, request))
                return Done()

            helper = compose_helper.Helper(folder)
            with patch("compose_helper._feed", fake_feed):
                self.assertEqual([{"widths": [1.0]}], helper.measure([{"texts": ["a"]}]))
            self.assertEqual("measure", calls[0][1])

    def test_feed_uses_no_shell(self):
        seen = {}

        class Process:
            returncode = 0

            def __init__(self, argv, **kwargs):
                seen["argv"], seen["kwargs"] = argv, kwargs

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def communicate(self, payload, timeout):
                seen["payload"], seen["timeout"] = payload, timeout
                return b"{}", b""

        with patch("compose_helper.subprocess.Popen", Process):
            compose_helper._feed(Path("/x/compose-render"), "render", {"width": 1})
        self.assertEqual(["/x/compose-render", "render"], seen["argv"])
        self.assertNotIn("shell", seen["kwargs"])
        self.assertEqual(compose_helper.CALL_TIMEOUT, seen["timeout"])
        self.assertEqual({"width": 1}, json.loads(seen["payload"]))

    def test_a_helper_error_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            target = compose_helper.binary_path(folder)
            target.parent.mkdir(parents=True)
            target.write_text("#!/bin/sh\n")
            target.chmod(0o755)
            helper = compose_helper.Helper(folder)

            class Failed:
                returncode, stdout, stderr = 2, b"", "画像を読めません: x".encode()

            with patch("compose_helper._feed", return_value=Failed()):
                with self.assertRaisesRegex(ValueError, "画像を読めません"):
                    helper.render({"width": 1, "height": 1})


class CommandTests(unittest.TestCase):
    """The command line's handler with a release registered through `start`."""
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
        for name, value in (("storegate.device_inventory", None), ("screenshot_sizes.size_classes", (classes(), None))):
            patcher = patch(name, return_value=value)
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
        for flags in ({"answers_json": json.dumps(values)}, {"finish": True}, {"register": True}):
            args = argparse.Namespace(command="start", **{"answers_json": None, "finish": False, "register": False, **flags})
            with database(self.folder) as db:
                execute(self.folder, db, args)

    def test_the_registered_languages_and_listing_folder_are_used(self):
        (self.capture / "01.png").write_bytes(picture(*PHONE))
        with database(self.folder) as db:
            metadata = Path(fetch(db, "releases", self.release)["metadata"])
        (metadata / "ja").mkdir(parents=True, exist_ok=True)
        (metadata / "ja" / compose.CAPTIONS_FILE).write_text(
            json.dumps({"version": 1, "captions": {"01": {"headline": "タイマーをすぐ開始"}}}, ensure_ascii=False), encoding="utf-8")
        out = self.root / "composed"
        args = argparse.Namespace(command="screenshot-compose", compose_action="render", id=self.release, source=str(self.capture),
                                  template=str(ROOT / "templates/screenshot-compose.example.json"), out=str(out), locale="ja",
                                  locale_map=None, pick=None, size=None, font=None)
        fake = FakeHelper()
        with patch("compose_helper.Helper", return_value=fake), database(self.folder) as db:
            result = execute(self.folder, db, args)["screenshot_compose"]
        self.assertEqual(["300x600/ja/01.png"], [item["file"] for item in result["written"]])
        self.assertEqual(str(metadata / "ja" / compose.CAPTIONS_FILE), result["captions"]["ja"])
        with self.assertRaisesRegex(ValueError, "言語「en-US」でもない|対象版の言語ではありません"):
            with patch("compose_helper.Helper", return_value=FakeHelper()), database(self.folder) as db:
                execute(self.folder, db, argparse.Namespace(**{**vars(args), "out": str(self.root / "other"), "locale": "fr"}))

    def test_the_parser_takes_the_options(self):
        done = subprocess.run([sys.executable, str(ROOT / "delivery/storegate.py"), "screenshot-compose", "render", "--help"],
                              capture_output=True, encoding="utf-8", timeout=60,
                              env={**os.environ, "STOREGATE_WORKSPACE_DIR": str(self.root / "ws")})
        self.assertEqual(0, done.returncode, done.stderr)
        for option in ("--from", "--template", "--out", "--locale", "--locale-map", "--pick", "--size", "--font"):
            self.assertIn(option, done.stdout)


if __name__ == "__main__":
    unittest.main()
