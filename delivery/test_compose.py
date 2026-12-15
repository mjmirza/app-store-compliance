"""screenshot-compose without a Mac: the drawing helper is replaced by a fake that measures every character as a fixed
share of the size and paints one colour, so line breaking, fitting, the checks, the PNG and the output folder are tested
on any machine. What only a real Mac can answer is listed in docs/SCREENSHOT-COMPOSE.md."""
import argparse
import hashlib
import json
import math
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
import compose_feature
import compose_helper
import device_import
import png_pixels
import compose_layout as layout
from assets import PNG, inspect_png
from assets import MANIFEST
from launchtower import build_parser, database, execute, fetch, snapshot

ROOT = Path(__file__).resolve().parent.parent
PHONE = (300, 600)     # a small stand-in for an iPhone size of Apple's page
OTHER_PHONE = (270, 540)
MEDIUM_PHONE = (280, 560)
TABLET = (450, 600)    # a small stand-in for an iPad size
PLAY_PHONE = (400, 800)


def classes():
    def entry(identifier, kind, *sizes):
        return {"id": identifier, "kind": kind, "title": identifier, "sizes": list(sizes), "source_url": "https://example.com",
                "verified_on": "2026-12-09", "stale": False, "required": True, "same_size": False}
    return [entry("APPLE-SHOT-IPHONE-DYNAMIC-ISLAND-LARGE", "iphone", PHONE, OTHER_PHONE),
            entry("APPLE-SHOT-IPHONE-DYNAMIC-ISLAND-MEDIUM", "iphone", MEDIUM_PHONE),
            entry("APPLE-SHOT-IPAD-13", "ipad", TABLET)]


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def picture(width, height, rgb=(30, 60, 90), alpha=False, varied=False):
    """One colour, or with `varied` rows of a second colour every fourth row (an app screen, not a blank one)."""
    pixel = bytes(rgb) + (b"\xff" if alpha else b"")
    other = bytes((255 - value for value in rgb)) + (b"\xff" if alpha else b"")
    color = 6 if alpha else 2
    rows = b"".join(b"\0" + (other if varied and y % 4 == 0 else pixel) * width for y in range(height))
    return (PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def marked(width, height, rgb=(242, 242, 247), boxes=(), arcs=(), alpha=False, clear=()):
    """One colour with dark marks: `boxes` [(x, y, w, h)] and `arcs` [(cx, cy, radius, half width)], each arc a quarter
    ring to the lower right of its centre. With `alpha`, the picture is opaque except the `clear` boxes, and the marks
    are drawn opaque over them (a frame picture whose screen is transparent)."""
    step = 4 if alpha else 3
    data = bytearray((bytes(rgb) + (b"\xff" if alpha else b"")) * (width * height))
    mark = bytes((20, 20, 20)) + (b"\xff" if alpha else b"")
    for x, y, w, h in clear:
        for row in range(y, y + h):
            data[(row * width + x) * 4 + 3:(row * width + x + w) * 4:4] = bytes(w)
    for x, y, w, h in boxes:
        for row in range(y, y + h):
            data[(row * width + x) * step:(row * width + x + w) * step] = mark * w
    for cx, cy, radius, half in arcs:
        for row in range(int(cy), min(height, int(cy + radius + half) + 1)):
            for column in range(int(cx), min(width, int(cx + radius + half) + 1)):
                if abs(math.hypot(column + 0.5 - cx, row + 0.5 - cy) - radius) <= half:
                    data[(row * width + column) * step:(row * width + column + 1) * step] = mark
    size = width * step
    rows = b"".join(b"\0" + bytes(data[row * size:(row + 1) * size]) for row in range(height))
    return (PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6 if alpha else 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 1)) + chunk(b"IEND", b""))


def advance(char, size):
    if char == " ":
        return 0.3 * size
    return size if layout.set_one_by_one(char) else 0.55 * size


class FakeHelper:
    """Measures each character as a fixed share of the size and paints the background colour only."""
    version = "fake"

    def __init__(self, missing=(), fallback=(), fail_on=None, words=None, found=None, scan_fails=False, pixels_fail=False):
        self.missing, self.fallback, self.fail_on = set(missing), set(fallback), fail_on
        self.measured, self.scenes, self.segmented, self.scanned, self.read = [], [], [], [], []
        self.words = dict(words or {})
        self.found, self.scan_fails, self.pixels_fail = dict(found or {}), scan_fails, pixels_fail

    def pixels(self, items):
        """The RGBA bytes of each rectangle, read from the PNG itself (the real helper draws it with Core Graphics)."""
        self.read.append(items)
        if self.pixels_fail:
            raise ValueError("描画の補助プログラムが止まりました（pixels）: テスト")
        answers = []
        for item in items:
            width, height, color, rows = png_pixels.scanlines(Path(item["path"]).read_bytes())
            step = 4 if color == 6 else 3
            parts = []
            for x, y, w, h in item["rects"]:
                if not (0 <= x and 0 <= y and x + w <= width and y + h <= height):
                    raise ValueError("読む範囲が画像の外にはみ出しています")
                data = bytearray()
                for row in rows[y:y + h]:
                    line = row[x * step:(x + w) * step]
                    if step == 3:
                        rgba = bytearray(b"\xff" * (w * 4))
                        for channel in range(3):
                            rgba[channel::4] = line[channel::3]
                        line = rgba
                    data += line
                parts.append(bytes(data))
            answers.append(parts)
        return answers

    def scan(self, items, rules):
        """The findings given for the n-th capture asked about (kind and box only, as the real helper returns), else none."""
        self.scanned.append((items, rules))
        if self.scan_fails:
            raise ValueError("描画の補助プログラムが止まりました（scan）: テスト")
        return [{"width": 1, "height": 1, "lines": 0, "findings": self.found.get(index, [])} for index in range(len(items))]

    def segment(self, items):
        """The word boundaries given for a text, or one piece per character (as a tokenizer that knows no words)."""
        self.segmented.append(items)
        return [[self.words.get(text, list(text)) for text in item["texts"]] for item in items]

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
        pixels = bytes(round(value * 255) for value in color) * (scene["width"] * scene["height"])
        # The first pixels carry a hash of what was drawn (paths left out: they name a temporary folder), so two pictures
        # with different captions or sources differ as real ones would.
        drawn = hashlib.sha256(json.dumps([{key: value for key, value in layer.items() if key != "path"}
                                           for layer in scene["layers"]], sort_keys=True).encode()).digest()
        return drawn[:30] + pixels[30:]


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

    # What CFStringTokenizer gave for these on macOS 27.2 (word boundary unit, locale ja-JP), kept here as fixed input.
    TOKENS = {
        "小さなタイマーで集中できる": ["小さな", "タイマー", "で", "集中", "できる"],
        "表示されます": ["表示", "さ", "れ", "ます"],
        "設定を変更できません": ["設定", "を", "変更", "でき", "ませ", "ん"],
        "読み込んでいます……": ["読み込ん", "で", "い", "ます", "…", "…"],
        "3分で終わる": ["3", "分", "で", "終わる"],
        "通知でお知らせします": ["通知", "で", "お", "知ら", "せ", "し", "ます"],
        "写真を「すばやく」整理。ワンタップで共有できる": ["写真", "を", "「", "すばやく", "」", "整理", "。", "ワン", "タップ", "で",
                                            "共有", "できる"],
        "家でできる運動": ["家", "で", "できる", "運動"],
        "使いやすいデザイン": ["使い", "やすい", "デザイン"],
        "Wi-Fiなしでも使える": ["Wi", "-", "Fi", "なし", "で", "も", "使える"],
    }

    def test_japanese_words_are_joined_into_phrases(self):
        expected = {
            "小さなタイマーで集中できる": ["小さな", "タイマーで", "集中できる"],
            "表示されます": ["表示されます"],
            "設定を変更できません": ["設定を", "変更できません"],
            "読み込んでいます……": ["読み込んでいます……"],
            "3分で終わる": ["3分で", "終わる"],
            "通知でお知らせします": ["通知で", "お知らせします"],
            "写真を「すばやく」整理。ワンタップで共有できる": ["写真を", "「すばやく」", "整理。", "ワンタップで", "共有できる"],
            "家でできる運動": ["家で", "できる", "運動"],
            "使いやすいデザイン": ["使いやすい", "デザイン"],
            "Wi-Fiなしでも使える": ["Wi-Fi", "なしでも", "使える"],
        }
        for text, phrases in expected.items():
            pieces = [piece for piece, _ in layout.paragraphs(text, self.TOKENS, "ja-JP")[0]]
            self.assertEqual(phrases, pieces, text)

    def test_a_line_breaks_between_phrases_never_inside_one(self):
        text = "小さなタイマーで集中できる"
        words = {"小さなタイマーで集中できる": self.TOKENS[text]}
        with_words, without = layout.paragraphs(text, words, "ja"), layout.paragraphs(text)
        widths = {**self.widths(text), **{piece: sum(advance(c, 10) for c in piece) for piece in layout.piece_texts(text, words, "ja")}}
        # 70 px holds 7 characters: without words the first line runs on into the next word, with words it does not.
        self.assertEqual("小さなタイマー", layout.wrap(without, widths, 3.0, 70)[0])
        self.assertEqual("小さな", layout.wrap(with_words, widths, 3.0, 60)[0])
        lines = layout.wrap(with_words, widths, 3.0, 70)
        self.assertEqual(["小さな", "タイマーで", "集中できる"], lines)
        balanced = layout.balanced(with_words, widths, 3.0, 100)
        self.assertEqual(text, "".join(balanced))
        for line in balanced:
            self.assertNotIn(line[-1], "小さタ", balanced)  # never 小 / さな or 小さな / タイ…

    def test_a_phrase_wider_than_a_line_falls_back_to_characters(self):
        text = "表示されます"
        words = {text: self.TOKENS[text]}
        blocks = layout.paragraphs(text, words, "ja")
        self.assertEqual(["表示されます"], [piece for piece, _ in blocks[0]])
        widths = {piece: sum(advance(c, 10) for c in piece) for piece in layout.piece_texts(text, words, "ja")}
        self.assertIn("表", widths)  # the characters are measured too, for the fallback
        lines = layout.wrap(blocks, widths, 3.0, 40)
        self.assertEqual(["表示され", "ます"], lines)
        self.assertEqual(40.0, layout.widest_piece(blocks, widths, 40) * 4)
        # A phrase that fits stays whole even when the lines are balanced to a narrower width.
        two = "設定を変更できません"
        words = {two: self.TOKENS[two]}
        blocks = layout.paragraphs(two, words, "ja")
        widths = {piece: sum(advance(c, 10) for c in piece) for piece in layout.piece_texts(two, words, "ja")}
        self.assertEqual(["設定を", "変更できません"], layout.balanced(blocks, widths, 3.0, 90))

    def test_the_line_breaking_rules_hold_inside_a_broken_phrase(self):
        text = "ちょっとした「工夫」で"
        words = {text: [text]}
        blocks = layout.paragraphs(text, words, "ja")
        widths = {piece: sum(advance(c, 10) for c in piece) for piece in layout.piece_texts(text, words, "ja")}
        for limit in range(20, 110, 10):
            lines = layout.wrap(blocks, widths, 3.0, limit)
            if lines is None:
                continue
            self.assertEqual(text, "".join(lines))
            for line in lines:
                self.assertNotIn(line[0], layout.NO_START, lines)
                self.assertNotIn(line[-1], layout.NO_END, lines)

    def test_a_written_line_break_is_kept_with_words(self):
        text = "小さな\nタイマー"
        words = {"小さな": ["小さな"], "タイマー": ["タイマー"]}
        self.assertEqual(["小さな", "タイマー"], layout.wrap(layout.paragraphs(text, words, "ja"),
                                                             {"小さな": 30, "タイマー": 40}, 3.0, 1000))

    def test_word_boundaries_that_do_not_make_up_the_text_are_refused(self):
        with self.assertRaisesRegex(ValueError, "区切り"):
            layout.paragraphs("小さな", {"小さな": ["小", "な"]}, "ja")

    def test_latin_words_are_not_split_at_a_word_boundary_without_a_space(self):
        text = "Don't miss Wi-Fi"
        words = {text: ["Don't", " ", "miss", " ", "Wi", "-", "Fi"]}
        self.assertEqual(["Don't", "miss", "Wi-Fi"], [piece for piece, _ in layout.paragraphs(text, words, "en-US")[0]])
        self.assertEqual(1, len(layout.parts("Wi-Fi")))

    def test_thai_breaks_between_words_and_a_long_word_between_characters_with_their_marks(self):
        text = "จัดระเบียบรูปภาพของคุณอย่างรวดเร็ว"
        tokens = ["จัดระเบียบ", "รูปภาพ", "ของ", "คุณ", "อย่างรวดเร็ว"]
        words = {text: tokens}
        blocks = layout.paragraphs(text, words, "th")
        self.assertEqual(tokens, [piece for piece, _ in blocks[0]])
        widths = {piece: 10.0 * len(piece) for piece in layout.piece_texts(text, words, "th")}
        lines = layout.wrap(blocks, widths, 3.0, 130)
        self.assertEqual(["จัดระเบียบ", "รูปภาพของคุณ", "อย่างรวดเร็ว"], lines)
        # Without words the run is one piece, so it can only be broken into characters when it is wider than a line.
        self.assertEqual([text], [piece for piece, _ in layout.paragraphs(text)[0]])
        for part, _ in layout.parts(text):
            self.assertFalse(layout.mark(part[0]), part)          # a mark never starts a part
            self.assertNotIn(part[-1], layout.JOIN_NEXT, part)    # a leading vowel never ends one
        self.assertIn("จั", [part for part, _ in layout.parts(text)])
        self.assertIn("เร็", [part for part, _ in layout.parts("เร็ว")])

    def test_khmer_and_burmese_keep_a_stacked_consonant_with_its_sign(self):
        for text in ("ស្រី", "မင်္ဂလာ"):
            for part, _ in layout.parts(text):
                self.assertNotIn(part[-1], layout.JOIN_NEXT, (text, part))
                self.assertFalse(layout.mark(part[0]), (text, part))
            self.assertEqual(text, "".join(part for part, _ in layout.parts(text)))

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

    def test_text_in_a_capture_is_warned_by_kind_and_place_and_never_quoted(self):
        self.shot("ja/01.png")
        self.shot("ja/02.png")
        self.shot("en-US/01.png")
        self.captions("ja", {"01": {"headline": "整理"}, "02": {"headline": "共有"}})
        self.captions("en-US", {"01": {"headline": "Sort"}})
        found = [{"kind": "email", "box": [10, 20, 30, 8]}, {"kind": "placeholder", "box": [5, 50, 12, 6]}]
        helper = FakeHelper(found={1: found})
        result = self.run_compose(helper=helper, locale=None)
        self.assertEqual(1, len(helper.scanned))  # one call, each capture once whatever the number of sizes
        items, rules = helper.scanned[0]
        self.assertEqual(compose.SCAN_RULES, rules)
        self.assertEqual([["en-US"], ["ja"], ["ja"]], sorted(item["languages"] for item in items))
        self.assertEqual({"state": "checked", "captures": 3, "findings": 2}, result["text_scan"])
        warned = [line for line in result["warnings"] if "らしい" in line]
        self.assertEqual(1, len(warned), result["warnings"])
        self.assertIn("メールアドレスらしい文字列（x=10, y=20, 幅30, 高さ8 px）", warned[0])
        self.assertIn("仮・テスト用らしい文言（test・debug・lorem ipsum など）（x=5, y=50, 幅12, 高さ6 px）", warned[0])
        self.assertIn("2.3.9", warned[0])
        self.assertIn("2.1", warned[0])
        self.assertIn("文字列そのものは表示しません", warned[0])
        sheet = json.loads((self.out / compose.SHEET_FILE).read_text(encoding="utf-8"))
        self.assertIn(warned[0], sheet["warnings"])
        self.assertIn("x=10, y=20", (self.out / compose.CONTACT_SHEET).read_text(encoding="utf-8"))
        flagged = [item for item in result["written"] if item.get("text_in_capture")]
        self.assertTrue(flagged)
        self.assertTrue(all(item["text_in_capture"] == found for item in flagged))
        record = json.loads((self.out / flagged[0]["sidecar"]).read_text(encoding="utf-8"))
        self.assertEqual(found, record["checks"]["text_in_capture"])

    def test_a_capture_whose_text_cannot_be_read_is_noted_and_the_run_goes_on(self):
        self.shot("01.png")
        self.captions("ja", {"01": {"headline": "整理"}})
        result = self.run_compose(helper=FakeHelper(scan_fails=True))
        self.assertEqual("unchecked", result["text_scan"]["state"])
        self.assertTrue(any("文字を読み取れませんでした" in note for note in result["notes"]), result["notes"])
        self.assertEqual(1, len(result["written"]))

    def test_lines_break_where_the_helper_finds_words_once_per_language(self):
        self.shot("ja/01.png")
        self.shot("ja/02.png")
        self.shot("en-US/01.png")
        self.captions("ja", {"01": {"headline": "小さなタイマーで集中できる"}, "02": {"headline": "整理", "subtitle": "一行目\n二行目"}})
        self.captions("en-US", {"01": {"headline": "Focus with a small timer"}})
        helper = FakeHelper(words={"小さなタイマーで集中できる": ["小さな", "タイマー", "で", "集中", "できる"]})
        self.run_compose(helper=helper, locale=None)
        self.assertEqual(2, len(helper.segmented))  # one call per language, for every paragraph of its captions
        asked = {item["language"]: item["texts"] for items in helper.segmented for item in items}
        self.assertEqual({"ja": ["小さなタイマーで集中できる", "整理", "一行目", "二行目"], "en-US": ["Focus with a small timer"]}, asked)
        lines = [layer["text"] for scene in helper.scenes for layer in scene["layers"]
                 if layer["type"] == "text" and "タイマー" in "".join(l.get("text", "") for l in scene["layers"])]
        self.assertEqual(["小さなタイマーで", "集中できる"], lines)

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

    def test_what_the_screen_corner_hides_is_warned_by_place_and_never_described(self):
        self.shot("01.png")
        (self.capture / "02.png").write_bytes(marked(*PHONE, rgb=(30, 60, 90), boxes=[(0, 0, 8, 8), (292, 596, 8, 4)]))
        self.captions("ja", {"01": {"headline": "整理"}, "02": {"headline": "共有"}})
        result = self.run_compose()
        found = {item["file"]: item["hidden_content"] for item in result["written"]}
        self.assertEqual([], found["300x600/ja/01.png"])
        places = found["300x600/ja/02.png"]
        self.assertEqual(["top_left", "bottom_right"], [entry["place"] for entry in places])
        self.assertEqual([0, 0], places[0]["box"][:2])
        self.assertEqual(299, places[1]["box"][0] + places[1]["box"][2] - 1)
        self.assertEqual({"state": "checked", "pictures": 2, "findings": 2}, result["hidden_check"])
        warned = [line for line in result["warnings"] if "隠しています" in line]
        self.assertEqual(1, len(warned), result["warnings"])
        self.assertIn("300x600/ja/02.png（元の画像 02.png）で、画面の角丸が", warned[0])
        self.assertIn(f"左上の角（x=0, y=0, 幅{places[0]['box'][2]}, 高さ{places[0]['box'][3]} px、背景と違う画素{places[0]['pixels']}個）",
                      warned[0])
        self.assertIn("右下の角", warned[0])
        self.assertIn("frame.tablet.screen_radius", warned[0])
        self.assertNotRegex(warned[0], "#[0-9A-Fa-f]{6}|rgb|\\(20, 20, 20\\)")
        record = json.loads((self.out / "300x600/ja/02.compose.json").read_text(encoding="utf-8"))
        self.assertEqual(places, record["checks"]["hidden_content"])
        sheet = json.loads((self.out / compose.SHEET_FILE).read_text(encoding="utf-8"))
        self.assertIn(warned[0], sheet["warnings"])
        self.assertIn("左上の角（x=0, y=0", (self.out / compose.CONTACT_SHEET).read_text(encoding="utf-8"))
        # Only the corners are read, not the whole capture.
        read = [rect for call in self.helper.read for item in call for rect in item["rects"]]
        self.assertTrue(read)
        self.assertLess(sum(w * h for _, _, w, h in read), PHONE[0] * PHONE[1] // 10)
        # Square corners hide nothing.
        self.write_template(template(frame={**template()["frame"], "screen_radius": 0}))
        result = self.run_compose(out=self.root / "square")
        self.assertEqual({"state": "checked", "pictures": 2, "findings": 0}, result["hidden_check"])
        self.assertFalse(any("隠しています" in line for line in result["warnings"]))

    def test_what_a_frame_picture_covers_is_warned_where_it_covers(self):
        (self.capture / "01.png").write_bytes(marked(*PHONE, rgb=(30, 60, 90), boxes=[(130, 4, 40, 12)]))
        (self.capture / "02.png").write_bytes(marked(*PHONE, rgb=(30, 60, 90), boxes=[(130, 40, 40, 12)]))
        self.captions("ja", {"01": {"headline": "整理"}, "02": {"headline": "共有"}})
        # A frame whose screen is transparent but for a notch at the top centre: frame pixels 65 to 105 by 10 to 22,
        # which is the capture's 110 to 190 by 0 to 24.
        (self.root / "frame.png").write_bytes(marked(170, 320, alpha=True, clear=[(10, 10, 150, 300)], boxes=[(65, 10, 40, 12)]))
        self.write_template(template(frame={"type": "image", "path": "frame.png", "screen": [10, 10, 150, 300]}))
        result = self.run_compose()
        found = {item["source"]: item["hidden_content"] for item in result["written"]}
        self.assertEqual([], found["02.png"])
        self.assertEqual([{"place": "top", "box": [130, 4, 40, 12], "pixels": 480}], found["01.png"])
        warned = [line for line in result["warnings"] if "隠しています" in line]
        self.assertEqual(1, len(warned), result["warnings"])
        self.assertIn("枠の画像や画面の角丸が", warned[0])
        self.assertIn("上の辺（x=130, y=4, 幅40, 高さ12 px、背景と違う画素480個）", warned[0])
        self.assertIn("frame.screen", warned[0])
        self.assertEqual([[10, 10, 150, 300]], self.helper.read[0][0]["rects"])  # the frame's screen, read once

    def test_a_capture_whose_hidden_pixels_cannot_be_read_is_noted_and_the_run_goes_on(self):
        self.shot("01.png")
        self.captions("ja", {"01": {"headline": "整理"}})
        result = self.run_compose(helper=FakeHelper(pixels_fail=True))
        self.assertEqual("unchecked", result["hidden_check"]["state"])
        self.assertTrue(any("隠れる部分を読めませんでした" in note for note in result["notes"]), result["notes"])
        self.assertEqual(1, len(result["written"]))
        self.assertNotIn("hidden_content", result["written"][0])

    def test_captions_with_control_characters_or_a_wrong_shape_are_refused(self):
        self.shot("01.png")
        self.captions("ja", {"01": {"headline": "見えない​の文字"}})
        with self.assertRaisesRegex(ValueError, "制御文字"):
            self.run_compose()
        self.captions("ja", {"1": {"headline": "番号"}})
        with self.assertRaisesRegex(ValueError, "2桁の画像番号"):
            self.run_compose()


RELEASE = "demo/ios/1.0.0/1/production"


class SheetWorkspace(Workspace):
    def folder(self, name, size, numbers=("01",), varied=True):
        folder = self.root / name
        for number in numbers:
            (folder / f"{number}.png").parent.mkdir(parents=True, exist_ok=True)
            (folder / f"{number}.png").write_bytes(picture(*size, varied=varied))
        return folder

    def run_many(self, sources, sizes=None, platform="ios", locales=("ja", "en-US"), listing=None, out=None, **kwargs):
        self.helper = FakeHelper()
        return compose.run(RELEASE, platform, list(locales), str(listing or self.listing), [str(item) for item in sources],
                           str(self.template_path), str(out or self.out), self.workspace, size=sizes, helper=self.helper,
                           **{"locale": "ja", **kwargs})


class SheetTests(SheetWorkspace):
    """Stage 2: the record of each picture, the sheet, the contact sheet, several folders and sizes, and the checks of
    the app screen."""
    def test_each_picture_has_its_record_and_the_folder_one_sheet_and_one_page(self):
        self.shot("ja/01.png", varied=True)
        self.shot("en-US/01.png", varied=True)
        self.captions("ja", {"01": {"headline": "写真を整理", "subtitle": "A&B <b>"}})
        self.captions("en-US", {"01": {"headline": "Sort photos"}})
        result = self.run_compose(locale=None)
        sheet = json.loads((self.out / compose.SHEET_FILE).read_text(encoding="utf-8"))
        self.assertEqual(["300x600/en-US/01.png", "300x600/ja/01.png"], sorted(item["file"] for item in sheet["items"]))
        template_hash = hashlib.sha256(self.template_path.read_bytes()).hexdigest()
        for item in result["written"]:
            record = json.loads((self.out / item["sidecar"]).read_text(encoding="utf-8"))
            self.assertEqual(item["file"][:-4] + ".compose.json", item["sidecar"])
            self.assertEqual(item["sha256"], record["sha256"])
            source = self.capture / item["locale"] / "01.png"
            self.assertEqual({"path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()},
                             record["inputs"]["source"])
            self.assertEqual(template_hash, record["inputs"]["template"]["sha256"])
            entry = compose.read_captions_file(self.listing / item["locale"] / compose.CAPTIONS_FILE)["01"]
            self.assertEqual(compose.caption_digest(entry), record["inputs"]["captions"]["sha256"])
            self.assertIn("screen_share", record["checks"])
        page = (self.out / compose.CONTACT_SHEET).read_text(encoding="utf-8")
        self.assertIn('src="300x600/ja/01.png"', page)
        self.assertIn("A&amp;B &lt;b&gt;", page)
        self.assertNotIn("http", page)
        self.assertEqual(str(self.out / compose.CONTACT_SHEET), result["contact_sheet"])
        again = self.run_compose(locale=None, out=self.root / "again")
        for name in (compose.SHEET_FILE, compose.CONTACT_SHEET, "300x600/ja/01.compose.json"):
            self.assertEqual((self.out / name).read_bytes(), (self.root / "again" / name).read_bytes(), name)

    def test_each_size_goes_to_the_captures_of_its_kind_of_device(self):
        phones, tablets = self.folder("phones", PHONE), self.folder("tablets", TABLET)
        self.captions("ja", {"01": {"headline": "整理"}})
        result = self.run_many([phones, tablets], sizes=["300x600", "270x540", "450x600"])
        made = {item["file"]: item["source"] for item in result["written"]}
        self.assertEqual({"270x540/ja/01.png": "phones/01.png", "300x600/ja/01.png": "phones/01.png",
                          "450x600/ja/01.png": "tablets/01.png"}, made)
        self.assertEqual([str(phones), str(tablets)], result["sources"])

    def test_a_size_no_capture_takes_or_a_capture_no_size_fits_stops(self):
        phones, tablets = self.folder("phones", PHONE), self.folder("tablets", TABLET)
        self.captions("ja", {"01": {"headline": "整理"}})
        with self.assertRaisesRegex(ValueError, "--size の 450x600 に合う撮影画像がありません"):
            self.run_many([phones], sizes=["300x600", "450x600"])
        with self.assertRaisesRegex(ValueError, "tablets/01.png.*に合う --size がありません"):
            self.run_many([phones, tablets], sizes=["300x600", "270x540"])
        self.assertFalse(self.out.exists())

    def test_a_folder_of_language_folders_and_a_plain_folder_together(self):
        self.shot("ja/01.png", varied=True)
        self.shot("en-US/01.png", varied=True)
        tablets = self.folder("tablets", TABLET)
        self.captions("ja", {"01": {"headline": "整理"}})
        self.captions("en-US", {"01": {"headline": "Sort"}})
        result = self.run_many([f"iphone={self.capture}", f"ipad={tablets}"])
        self.assertEqual({"capture/en-US/01.png": "en-US", "capture/ja/01.png": "ja", "tablets/01.png": "ja"},
                         {item["source"]: item["locale"] for item in result["written"]})
        with self.assertRaisesRegex(ValueError, "どの撮影フォルダの言語フォルダでもありません"):
            self.run_many([self.capture, tablets], locale_map=["fr=fr-FR"], out=self.root / "other")
        more = self.root / "more" / "ja"
        more.mkdir(parents=True)
        (more / "02.png").write_bytes(picture(*PHONE, varied=True))
        with self.assertRaisesRegex(ValueError, "どのフォルダも言語フォルダに分かれています"):
            self.run_many([self.capture, more.parent], out=self.root / "third")

    def test_two_captures_on_the_same_output_stop(self):
        first, second = self.folder("first", PHONE), self.folder("second", PHONE)
        self.captions("ja", {"01": {"headline": "整理"}})
        with self.assertRaisesRegex(ValueError, "first/01.png と second/01.png が、同じ出力 300x600/ja/01.png"):
            self.run_many([first, second])
        with self.assertRaisesRegex(ValueError, "同じ撮影フォルダが2回"):
            self.run_many([first, first])

    def test_a_pack_folder_named_with_from(self):
        phones = self.folder("phones", PHONE)
        self.captions("ja", {"01": {"headline": "整理"}})
        with self.assertRaisesRegex(ValueError, "枠「ipad」の種類の端末の寸法ではありません"):
            self.run_many([f"ipad={phones}"])
        with self.assertRaisesRegex(ValueError, "「tablet=」は掲載枠の名前ではありません"):
            self.run_many([f"tablet={phones}"])
        self.run_many([f"iphone={phones}"], sizes=["300x600", "280x560"])
        sheet = json.loads((self.out / compose.SHEET_FILE).read_text(encoding="utf-8"))
        # Each size goes to the folder its size class takes: the medium iPhone size to iphone-medium.
        self.assertEqual({"280x560/ja/01.png": "iphone-medium", "300x600/ja/01.png": "iphone"},
                         {item["file"]: item["slot"] for item in sheet["items"]})

    def test_a_small_app_screen_and_a_one_colour_capture_are_warned(self):
        self.shot("01.png")
        self.captions("ja", {"01": {"headline": "整理"}})
        result = self.run_compose()
        self.assertTrue(any("ほぼ1色" in line and "01.png" in line for line in result["warnings"]), result["warnings"])
        self.assertFalse(any("35%未満" in line for line in result["warnings"]))
        (self.capture / "01.png").write_bytes(picture(*PHONE, varied=True))
        self.write_template(dict(template(), caption=None, margin=0.25, frame={"type": "none", "radius": 0}))
        result = self.run_compose(out=self.root / "small")
        self.assertFalse(any("ほぼ1色" in line for line in result["warnings"]), result["warnings"])
        self.assertTrue(any("35%未満" in line and "25%" in line and "2.3.3" in line for line in result["warnings"]),
                        result["warnings"])
        self.assertEqual(0.25, result["written"][0]["screen_share"])


class TabletFrameTests(SheetWorkspace):
    """`frame.tablet`: the values an iPad or a Google Play tablet picture is drawn with."""
    def radii(self, sources, sizes=None, **kwargs):
        result = self.run_many(sources, sizes=sizes, out=self.root / f"out-{len(list(self.root.iterdir()))}", **kwargs)
        found = {}
        for item, scene in zip(sorted(result["written"], key=lambda entry: (entry["width"], entry["height"])),
                               sorted(self.helper.scenes, key=lambda entry: (entry["width"], entry["height"]))):
            layers = {layer["type"]: layer for layer in scene["layers"] if layer["type"] in ("rect", "image")}
            found[item["device"]] = {kind: layer["radius"] for kind, layer in layers.items()}
            if "rect" in layers:
                image, outer = layers["image"]["rect"], layers["rect"]["rect"]
                found[item["device"]]["bezel"] = round(image[0] - outer[0], 3)
        return found

    def test_tablet_pictures_take_the_tablet_values_and_phones_keep_theirs(self):
        phones, tablets = self.folder("phones", PHONE), self.folder("tablets", TABLET)
        self.captions("ja", {"01": {"headline": "整理"}})
        found = self.radii([phones, tablets], sizes=["300x600", "450x600"])
        self.assertEqual({"rect": round(0.085 * 300, 3), "image": round(0.065 * 300, 3), "bezel": round(0.022 * 300, 3)},
                         found["phone"])
        self.assertEqual({"rect": round(0.035 * 450, 3), "image": round(0.013 * 450, 3), "bezel": round(0.022 * 450, 3)},
                         found["tablet"])
        # Without frame.tablet the defaults apply; with an empty one, tablets are drawn like phones; a key left out of
        # a frame.tablet that is written takes the frame's own value.
        frame = {key: value for key, value in template()["frame"].items() if key != "tablet"}
        self.write_template(template(frame=frame))
        self.assertEqual(round(0.013 * 450, 3), self.radii([tablets])["tablet"]["image"])
        self.write_template(template(frame={**frame, "tablet": {}}))
        self.assertEqual({"rect": round(0.085 * 450, 3), "image": round(0.065 * 450, 3), "bezel": round(0.022 * 450, 3)},
                         self.radii([tablets])["tablet"])
        self.write_template(template(frame={**frame, "tablet": {"screen_radius": 0.02, "bezel": 0.03}}))
        self.assertEqual({"rect": round(0.085 * 450, 3), "image": round(0.02 * 450, 3), "bezel": round(0.03 * 450, 3)},
                         self.radii([tablets])["tablet"])
        self.write_template(template(frame={"type": "none"}))
        self.assertEqual({"image": round(0.013 * 450, 3)}, {key: value for key, value in self.radii([tablets])["tablet"].items()
                                                            if key == "image"})
        self.assertEqual(round(0.03 * 300, 3), self.radii([phones])["phone"]["image"])

    def test_tablet_values_are_checked_like_the_others(self):
        frame = template()["frame"]
        for tablet, message in (({"screen_radius": 0.5}, "frame.tablet.screen_radius は 0 から 0.3"),
                                ({"color": "#000000"}, "frame.tablet に知らない項目があります: color"),
                                ([0.01], "frame.tablet はJSONのオブジェクト")):
            with self.subTest(tablet):
                self.write_template(template(frame={**frame, "tablet": tablet}))
                with self.assertRaisesRegex(ValueError, message):
                    compose.load_template(self.template_path)
        self.write_template(template(frame={"type": "none", "tablet": {"screen_radius": 0.01}}))
        with self.assertRaisesRegex(ValueError, "frame.tablet に知らない項目があります: screen_radius"):
            compose.load_template(self.template_path)
        (self.root / "frame.png").write_bytes(picture(170, 320, alpha=True))
        self.write_template(template(frame={"type": "image", "path": "frame.png", "screen": [10, 10, 150, 300], "tablet": {}}))
        with self.assertRaisesRegex(ValueError, "frame に知らない項目があります: tablet"):
            compose.load_template(self.template_path)

    def test_a_play_picture_is_a_tablet_picture_only_in_a_folder_named_for_a_tablet(self):
        listing = self.root / "listing" / "android"
        self.captions("ja-JP", {"01": {"headline": "整理"}}, listing=listing)
        tablets = self.folder("play-tablets", (1080, 1440))
        found = self.radii([f"tablet-7={tablets}"], platform="android", locales=("ja-JP",), listing=listing, locale="ja-JP")
        self.assertEqual(round(0.013 * 1080, 3), found["tablet"]["image"])
        found = self.radii([tablets], platform="android", locales=("ja-JP",), listing=listing, locale="ja-JP")
        self.assertEqual(round(0.065 * 1080, 3), found["phone"]["image"])


# Where the status bar and the corner handle are on real captures (iPadOS 27.2 on an iPad Pro 13-inch (M5) simulator,
# iOS 27.2 on an iPhone 16 Plus simulator, the Settings app, read on 2026-12-14): the boxes of the time and of the
# battery, and the window handle in an iPad's lower right corner, a quarter ring about 39 pixels round and 7 thick.
IPAD_13, IPHONE_LARGE = (2064, 2752), (1290, 2796)
IPAD_MARKS = {"boxes": [(51, 20, 314, 27), (1874, 20, 138, 24)], "arcs": [(2011.5, 2699.5, 39, 3.5)]}
IPHONE_MARKS = {"boxes": [(190, 68, 101, 40), (915, 64, 262, 45)]}


class StoreSizeCornerTests(SheetWorkspace):
    """The example template at Apple's sizes, on captures marked where a real status bar is."""
    def setUp(self):
        super().setUp()

        def entry(identifier, kind, size):
            return {"id": identifier, "kind": kind, "title": identifier, "sizes": [tuple(size)], "source_url": "https://example.com",
                    "verified_on": "2026-12-14", "stale": False, "required": True, "same_size": False}
        patcher = patch("screenshot_sizes.size_classes", return_value=([
            entry("APPLE-SHOT-IPHONE-DYNAMIC-ISLAND-LARGE", "iphone", IPHONE_LARGE), entry("APPLE-SHOT-IPAD-13", "ipad", IPAD_13)], None))
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, size, marks in (("ipad", IPAD_13, IPAD_MARKS), ("iphone", IPHONE_LARGE, IPHONE_MARKS)):
            (self.root / name).mkdir()
            (self.root / name / "01.png").write_bytes(marked(*size, **marks))
        self.captions("ja", {"01": {"headline": "小さなタイマーで集中できる", "subtitle": "毎日の作業をひとつにまとめます"}})

    def compose_both(self, out):
        return self.run_many([f"ipad={self.root / 'ipad'}", f"iphone={self.root / 'iphone'}"], out=self.root / out)

    def test_the_example_template_cuts_nothing_of_the_status_bar_on_an_ipad_or_an_iphone(self):
        result = self.compose_both("fixed")
        self.assertEqual({"2064x2752/ja/01.png": [], "1290x2796/ja/01.png": []},
                         {item["file"]: item["hidden_content"] for item in result["written"]})
        self.assertFalse(any("隠しています" in line for line in result["warnings"]), result["warnings"])
        self.assertEqual({"2064x2752/ja/01.png": "tablet", "1290x2796/ja/01.png": "phone"},
                         {item["file"]: item["device"] for item in result["written"]})
        # Drawn like a phone, as the example template did before frame.tablet, the iPad's corners cut the time, the
        # battery and the handle; the iPhone's do not.
        frame = template()["frame"]
        self.write_template(template(frame={**frame, "tablet": {}}))
        result = self.compose_both("phone-corners")
        found = {item["file"]: [entry["place"] for entry in item["hidden_content"]] for item in result["written"]}
        self.assertEqual({"2064x2752/ja/01.png": ["top_left", "top_right", "bottom_right"], "1290x2796/ja/01.png": []}, found)

    def test_the_same_input_gives_the_same_bytes_and_the_same_findings(self):
        first = self.compose_both("first")
        second = self.compose_both("second")
        self.assertEqual([(item["file"], item["sha256"], item["hidden_content"]) for item in first["written"]],
                         [(item["file"], item["sha256"], item["hidden_content"]) for item in second["written"]])
        for item in first["written"]:
            self.assertEqual((self.root / "first" / item["sidecar"]).read_bytes(), (self.root / "second" / item["sidecar"]).read_bytes())
            self.assertEqual((item["width"], item["height"], 2, False),
                             inspect_png((self.root / "first" / item["file"]).read_bytes()))


class ComposedImportTests(SheetWorkspace):
    """`device-capture import` of a `render` folder, and what `resume` reads from the record afterwards."""
    def setUp(self):
        super().setUp()
        self.pack = self.root / "pack"
        self.pack.mkdir()

    def import_sheet(self, reviewed=None, platform="ios", locales=("ja", "en-US"), source=None, **kwargs):
        return device_import.run(RELEASE, str(self.pack), platform, list(locales), {}, str(source or self.out),
                                 reviewed=reviewed, **kwargs)

    def compose_two(self):
        self.shot("ja/01.png", varied=True)
        self.shot("ja/02.png", varied=True)
        self.shot("en-US/01.png", varied=True)
        self.shot("en-US/02.png", varied=True)
        self.captions("ja", {"01": {"headline": "一枚目"}, "02": {"headline": "二枚目"}})
        self.captions("en-US", {"01": {"headline": "First"}, "02": {"headline": "Second"}})
        self.helper = FakeHelper()
        return compose.run(RELEASE, "ios", ["ja", "en-US"], str(self.listing), [str(self.capture)], str(self.template_path),
                           str(self.out), self.workspace, size=["300x600", "270x540"], helper=self.helper)

    def test_one_value_takes_the_whole_sheet_and_the_manifest_keeps_the_record(self):
        self.compose_two()
        plan = self.import_sheet()
        self.assertEqual("plan", plan["state"])
        self.assertEqual(8, len(plan["items"]))
        self.assertTrue(all(item["composed"] for item in plan["items"]))
        self.assertEqual(str(self.out / compose.CONTACT_SHEET), plan["review"]["contact_sheet"])
        self.assertIn(compose.CONTACT_SHEET, plan["review"]["message"])
        done = self.import_sheet(reviewed=plan["review"]["value"])
        self.assertEqual("imported", done["state"])
        manifest = json.loads((self.pack / MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(8, len(manifest["images"]))
        record = manifest["images"][0]["composed"]
        self.assertEqual({"sheet_sha256", "source", "template", "captions", "helper"}, set(record))
        self.assertEqual({"current": 8, "stale": [], "unknown": []}, compose.composed_report(self.pack))

    def test_the_record_turns_stale_when_a_capture_a_caption_or_the_template_changes(self):
        self.compose_two()
        self.import_sheet(reviewed=self.import_sheet()["review"]["value"])
        self.captions("ja", {"01": {"headline": "一枚目"}, "02": {"headline": "二枚目を直した"}})
        report = compose.composed_report(self.pack)
        self.assertEqual(2, len(report["stale"]))
        self.assertTrue(all(item["changed"] == ["captions"] and "/ja/" in item["file"] for item in report["stale"]))
        self.assertEqual(6, report["current"])
        lines = compose.composed_lines(report)
        self.assertIn("キャプション", lines[0])
        (self.capture / "en-US" / "01.png").unlink()
        report = compose.composed_report(self.pack)
        self.assertEqual(2, len(report["unknown"]))
        self.assertTrue(all(item["missing"] == ["source"] for item in report["unknown"]))
        (self.capture / "ja" / "01.png").write_bytes(picture(*PHONE, rgb=(1, 2, 3), varied=True))
        self.write_template(dict(template(), margin=0.07))
        report = compose.composed_report(self.pack)
        self.assertEqual(8, len(report["stale"]))
        self.assertTrue(all("template" in item["changed"] for item in report["stale"]))
        recaptured = [item for item in report["stale"] if "source" in item["changed"]]
        self.assertEqual(2, len(recaptured))  # ja/01 at both sizes
        self.assertTrue(all("/ja/" in item["file"] for item in recaptured))

    def import_all_then_change_one_caption(self):
        self.compose_two()
        self.import_sheet(reviewed=self.import_sheet()["review"]["value"])
        self.captions("ja", {"01": {"headline": "一枚目"}, "02": {"headline": "二枚目を直した"}})
        again = self.root / "again"
        compose.run(RELEASE, "ios", ["ja", "en-US"], str(self.listing), [str(self.capture)], str(self.template_path),
                    str(again), self.workspace, size=["300x600", "270x540"], helper=FakeHelper())
        return again

    def pack_files(self):
        return {path.relative_to(self.pack).as_posix(): path.read_bytes() for path in sorted(self.pack.rglob("*"))
                if path.is_file()}

    def test_replace_stale_puts_the_new_picture_in_the_old_ones_place_and_keeps_the_old_one(self):
        again = self.import_all_then_change_one_caption()
        before, manifest_before = self.pack_files(), json.loads((self.pack / MANIFEST).read_text(encoding="utf-8"))
        stale = {item["file"] for item in compose.composed_report(self.pack)["stale"]}
        self.assertEqual(2, len(stale))
        # Without the option the new run would be added behind the old pictures: the plan says how to replace them.
        added = self.import_sheet(source=again, pick=["02"])
        self.assertTrue(any("--replace-stale" in note for note in added["notes"]), added["notes"])
        plan = self.import_sheet(source=again, replace_stale=True)
        self.assertEqual("replace_stale", plan["mode"])
        self.assertEqual(stale, {item["file"] for item in plan["items"]})
        self.assertEqual(stale, {item["replaces"]["file"] for item in plan["items"]})
        self.assertTrue(all(item["replaces"]["changed"] == ["captions"] for item in plan["items"]))
        self.assertTrue(all(item["replaces"]["kept_as"].startswith("shot-") and item["replaces"]["kept_as"].endswith(".bak")
                            for item in plan["items"]))
        self.assertEqual(6, len(plan["skipped"]))
        self.assertTrue(all(entry["reason"] == device_import.SKIP_CURRENT for entry in plan["skipped"]))
        self.assertEqual([], plan["refused"])
        self.assertIn(device_import.LOOK_REPLACED, plan["review"]["message"])
        self.assertEqual(sorted(str(self.pack / file) for file in stale), sorted(plan["review"]["replaces"]))
        self.assertEqual(before, self.pack_files())  # the plan writes nothing
        with self.assertRaisesRegex(ValueError, "--reviewed の値が"):
            self.import_sheet(source=again, replace_stale=True, reviewed=added["review"].get("value", "0" * 16))
        done = self.import_sheet(source=again, replace_stale=True, reviewed=plan["review"]["value"])
        self.assertEqual("imported", done["state"])
        self.assertEqual((0, 2), (done["manifest"]["added"], done["manifest"]["replaced"]))
        after = self.pack_files()
        manifest = json.loads((self.pack / MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(8, len(manifest["images"]))
        for index, (old, new) in enumerate(zip(manifest_before["images"], manifest["images"])):
            self.assertEqual((old["file"], old["order"], old["locale"]), (new["file"], new["order"], new["locale"]))
            if old["file"] in stale:
                self.assertNotEqual(old["sha256"], new["sha256"])
                kept = f"{old['file']}.{old['sha256'][:12]}.bak"
                self.assertEqual(before[old["file"]], after[kept])  # the old picture is kept, not deleted
                self.assertEqual(new["sha256"], hashlib.sha256(after[old["file"]]).hexdigest())
                self.assertIn(str(self.pack / kept), done["manifest"]["kept"])
            else:
                self.assertEqual(old, new)  # a current picture is not touched
                self.assertEqual(before[old["file"]], after[old["file"]])
        self.assertEqual({"current": 8, "stale": [], "unknown": []}, compose.composed_report(self.pack))
        self.assertTrue(any(name.startswith("07_submission/image-manifest.json.") for name in after))
        self.assertEqual([], [problem for problem in done["pack_check"]["problems"] if "ハッシュ" in problem])
        nothing = self.import_sheet(source=again, replace_stale=True)
        self.assertEqual([], nothing["items"])
        self.assertNotIn("value", nothing["review"])

    def test_replace_stale_takes_only_a_composed_folder_and_never_a_stale_one_of_unclear_origin(self):
        again = self.import_all_then_change_one_caption()
        with self.assertRaisesRegex(ValueError, "--replace-stale は、screenshot-compose で加工したフォルダ"):
            self.import_sheet(source=self.capture, replace_stale=True)
        # A picture whose inputs can no longer be read is left alone.
        (self.capture / "en-US" / "02.png").unlink()
        plan = self.import_sheet(source=again, replace_stale=True)
        self.assertEqual({device_import.SKIP_CURRENT: 4, device_import.SKIP_UNKNOWN: 2},
                         {reason: sum(1 for entry in plan["skipped"] if entry["reason"] == reason)
                          for reason in {entry["reason"] for entry in plan["skipped"]}})
        # An old picture that no longer matches its manifest entry is refused, not set aside.
        target = next(self.pack / item["file"] for item in plan["items"])
        target.write_bytes(target.read_bytes() + b"\0")
        refused = self.import_sheet(source=again, replace_stale=True)
        self.assertTrue(any("マニフェストの記録と合いません" in entry["reason"] for entry in refused["refused"]))
        self.assertNotIn("value", refused["review"])

    def test_replace_stale_keeps_a_copy_already_there_and_refuses_a_different_one(self):
        again = self.import_all_then_change_one_caption()
        plan = self.import_sheet(source=again, replace_stale=True)
        first = plan["items"][0]
        kept = (self.pack / first["file"]).with_name(first["replaces"]["kept_as"])
        kept.write_bytes(b"other")
        refused = self.import_sheet(source=again, replace_stale=True)
        self.assertTrue(any("別の内容のファイルかリンク" in entry["reason"] for entry in refused["refused"]))
        kept.write_bytes((self.pack / first["file"]).read_bytes())
        plan = self.import_sheet(source=again, replace_stale=True)
        with patch("device_import.os.replace", side_effect=OSError("denied")), self.assertRaises(OSError):
            self.import_sheet(source=again, replace_stale=True, reviewed=plan["review"]["value"])
        self.assertTrue(kept.exists())  # a copy that was there before is not removed by the undo
        done = self.import_sheet(source=again, replace_stale=True, reviewed=plan["review"]["value"])
        self.assertEqual(2, done["manifest"]["replaced"])

    def test_a_replacement_that_fails_puts_every_old_picture_back(self):
        again = self.import_all_then_change_one_caption()
        before = self.pack_files()
        plan = self.import_sheet(source=again, replace_stale=True)
        with patch("device_import.os.replace", side_effect=OSError("denied")), self.assertRaises(OSError):
            self.import_sheet(source=again, replace_stale=True, reviewed=plan["review"]["value"])
        self.assertEqual(before, self.pack_files())
        real = os.unlink
        calls = []

        def second_fails(path, *args, **kwargs):
            calls.append(path)
            if len(calls) == 2:
                raise OSError("denied")
            return real(path, *args, **kwargs)

        with patch("device_import.os.unlink", side_effect=second_fails), self.assertRaises(OSError):
            self.import_sheet(source=again, replace_stale=True, reviewed=plan["review"]["value"])
        self.assertEqual(before, self.pack_files())
        with patch("device_import.inspect_images", side_effect=[device_import.inspect_images(
                self.pack, "ios", ["ja", "en-US"], "ja", {}), ([], ["検査に通りません"])]), \
                self.assertRaisesRegex(ValueError, "素材パックの検査を通りませんでした"):
            self.import_sheet(source=again, replace_stale=True, reviewed=plan["review"]["value"])
        self.assertEqual(before, self.pack_files())

    def test_only_what_the_sheet_records_is_taken(self):
        self.compose_two()
        extra = self.out / "300x600" / "ja" / "09.png"
        extra.write_bytes(picture(*PHONE))
        with self.assertRaisesRegex(ValueError, "記録にない画像があります: 300x600/ja/09.png"):
            self.import_sheet()
        extra.unlink()
        target = self.out / "300x600" / "ja" / "01.png"
        original = target.read_bytes()
        target.write_bytes(original + b"\0")
        with self.assertRaisesRegex(ValueError, "加工した後に変わっています"):
            self.import_sheet()
        target.write_bytes(original)
        with self.assertRaisesRegex(ValueError, "別の対象版には取り込みません"):
            device_import.run("demo/ios/1.0.1/1/production", str(self.pack), "ios", ["ja", "en-US"], {}, str(self.out))
        with self.assertRaisesRegex(ValueError, "--locale と --locale-map は付けないでください"):
            self.import_sheet(locale="ja")
        self.assertFalse((self.pack / MANIFEST).exists())
        picked = self.import_sheet(pick=["02"])
        self.assertEqual({"02"}, {item["number"] for item in picked["items"]})

    def test_a_play_sheet_takes_the_folder_named_when_drawing(self):
        listing = self.root / "listing" / "android"
        self.captions("ja-JP", {"01": {"headline": "整理"}}, listing=listing)
        phones = self.folder("phones", PLAY_PHONE)
        self.write_template(dict(template(), frame={"type": "none", "radius": 0}))
        self.helper = FakeHelper()
        compose.run(RELEASE, "android", ["ja-JP"], str(listing), [str(phones)], str(self.template_path), str(self.out),
                    self.workspace, locale="ja-JP", helper=self.helper)
        plan = self.import_sheet(platform="android", locales=("ja-JP",))
        self.assertEqual([["phone"]], [entry["candidates"] for entry in plan["refused"]])
        self.assertEqual(["phone"], [item["slot"] for item in self.import_sheet(platform="android", locales=("ja-JP",),
                                                                                  slot="phone")["items"]])
        named = self.root / "named"
        compose.run(RELEASE, "android", ["ja-JP"], str(listing), [f"phone={phones}"], str(self.template_path), str(named),
                    self.workspace, locale="ja-JP", helper=FakeHelper())
        plan = self.import_sheet(platform="android", locales=("ja-JP",), source=named)
        self.assertEqual(["phone"], [item["slot"] for item in plan["items"]])
        refused = self.import_sheet(platform="android", locales=("ja-JP",), source=named, slot="tablet-7")
        self.assertIn("加工したときの枠「phone」", refused["refused"][0]["reason"])


FEATURE_RELEASE = "demo/android/1.0.0/1/production"


class FeatureTests(SheetWorkspace):
    """Stage 3: the Google Play feature graphic."""
    def setUp(self):
        super().setUp()
        self.play = self.root / "listing" / "android"
        self.feature_template = self.root / "feature.json"
        self.write_feature_template()
        self.icon = self.root / "icon.png"
        self.icon.write_bytes(picture(512, 512, rgb=(200, 40, 40), alpha=True, varied=True))
        self.texts("ja-JP", "写真整理", "アルバムをすっきり片づける")

    def write_feature_template(self, **changes):
        base = json.loads((ROOT / "templates/feature-graphic.example.json").read_text())
        base.update(changes)
        self.feature_template.write_text(json.dumps(base), encoding="utf-8")

    def texts(self, locale, name, catchphrase, captions=None):
        folder = self.play / locale
        folder.mkdir(parents=True, exist_ok=True)
        if name is None:
            (folder / "name.txt").unlink(missing_ok=True)
        else:
            (folder / "name.txt").write_text(name + "\n", encoding="utf-8")
        body = {"version": 1, "captions": captions or {}}
        if catchphrase is not ...:
            body["feature"] = {"catchphrase": catchphrase}
        (folder / compose.CAPTIONS_FILE).write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")

    def feature(self, locales=("ja-JP",), out=None, icon=True, **kwargs):
        self.helper = FakeHelper()
        return compose_feature.run(FEATURE_RELEASE, "android", list(locales), str(self.play), str(self.feature_template),
                                   str(out or self.out), self.workspace, icon=str(self.icon) if icon is True else icon,
                                   helper=self.helper, **kwargs)

    def test_the_graphic_is_1024_by_500_without_alpha_and_records_what_it_was_drawn_from(self):
        result = self.feature()
        picture_path = self.out / "1024x500" / "ja-JP" / "01.png"
        self.assertEqual((1024, 500, 2, False), inspect_png(picture_path.read_bytes()))
        layers = self.helper.scenes[0]["layers"]
        self.assertEqual("image", layers[0]["type"])
        texts = [layer["text"] for layer in layers if layer["type"] == "text"]
        self.assertEqual("写真整理", texts[0])
        self.assertEqual("アルバムをすっきり片づける", "".join(texts[1:]))
        icon_x = layers[0]["rect"][0]
        self.assertTrue(all(layer["x"] > icon_x + layers[0]["rect"][2] for layer in layers[1:]))
        self.assertEqual(4.5, result["written"][0]["contrast"]["required"])
        record = json.loads((self.out / "1024x500" / "ja-JP" / "01.compose.json").read_text(encoding="utf-8"))
        self.assertEqual("feature", record["slot"])
        self.assertEqual({"template", "helper", "name", "catchphrase", "icon"}, set(record["inputs"]))
        self.assertEqual(hashlib.sha256(self.icon.read_bytes()).hexdigest(), record["inputs"]["icon"]["sha256"])
        self.assertTrue(any("アイコンに似た" in line for line in result["warnings"]), result["warnings"])
        self.assertIn("1024×500", result["notes"][0])
        page = (self.out / compose.CONTACT_SHEET).read_text(encoding="utf-8")
        self.assertIn("アルバムをすっきり片づける", page)
        again = self.root / "again"
        self.feature(out=again)
        self.assertEqual(picture_path.read_bytes(), (again / "1024x500" / "ja-JP" / "01.png").read_bytes())

    def test_without_an_icon_or_a_catchphrase_the_name_is_centred(self):
        self.texts("ja-JP", "写真整理", None)
        result = self.feature(icon=None)
        layers = self.helper.scenes[0]["layers"]
        self.assertEqual(["text"], [layer["type"] for layer in layers])
        width = advance("写", layers[0]["size"]) * 4
        self.assertAlmostEqual((1024 - width) / 2, layers[0]["x"], places=2)
        self.assertEqual({"template", "helper", "name", "catchphrase"}, set(json.loads(
            (self.out / "1024x500" / "ja-JP" / "01.compose.json").read_text(encoding="utf-8"))["inputs"]))
        self.assertFalse(any("アイコンに似た" in line for line in result["warnings"]))

    def test_a_right_to_left_language_puts_the_icon_on_the_right(self):
        self.texts("ar", "منظم الصور", "ألبومات مرتبة")
        self.feature(locales=("ja-JP", "ar"), locale=["ar"])
        layers = self.helper.scenes[0]["layers"]
        icon_x = layers[0]["rect"][0]
        self.assertGreater(icon_x, 512)
        self.assertTrue(all(layer["x"] + 1 < icon_x for layer in layers[1:]))
        self.assertTrue(all(layer["rtl"] for layer in layers[1:]))

    def test_what_is_missing_or_wrong_stops_and_nothing_is_written(self):
        cases = [
            (lambda: self.texts("ja-JP", None, "x"), "アプリ名の原稿がありません"),
            (lambda: self.texts("ja-JP", "", "x"), "アプリ名.*が空です"),
            (lambda: self.texts("ja-JP", "写真整理", ...), "キャッチコピーがありません"),
            (lambda: self.texts("ja-JP", "写真整理", "  "), "catchphrase が空です"),
            (lambda: self.texts("ja-JP", "写真整理", "今なら無料"), "価格または価格の宣伝"),
            (lambda: self.texts("ja-JP", "写真整理", "アルバムを" * 40), "収まりません"),
            (lambda: self.icon.write_bytes(picture(512, 300)), "正方形"),
            (lambda: self.write_feature_template(color="#FFFFFF", background={"type": "solid", "color": "#3B82F6"}),
             "コントラストが 3.68:1"),
            (lambda: self.write_feature_template(catchphrase={"weight": "regular", "size": 0.05, "min_size": 0.04, "max_lines": 2}),
             "下限 0.06"),
            (lambda: self.write_feature_template(kind="screenshot"), "kind"),
        ]
        for change, message in cases:
            with self.subTest(message):
                self.texts("ja-JP", "写真整理", "アルバムをすっきり片づける")
                self.icon.write_bytes(picture(512, 512, varied=True))
                self.write_feature_template()
                change()
                with self.assertRaisesRegex(ValueError, message):
                    self.feature()
                self.assertFalse(self.out.exists())
        self.write_feature_template()
        with self.assertRaisesRegex(ValueError, "Google Play（Android）の対象版だけ"):
            compose_feature.run(RELEASE, "ios", ["ja"], str(self.listing), str(self.feature_template), str(self.out),
                                self.workspace, helper=FakeHelper())
        with self.assertRaisesRegex(ValueError, "この対象版の言語ではありません"):
            self.feature(locale=["en-US"])

    def test_words_and_colours_google_asks_to_avoid_are_warned(self):
        self.texts("ja-JP", "写真整理", "Best photo sorter")
        self.write_feature_template(background={"type": "solid", "color": "#FAFAFA"}, color="#1C1C1E")
        result = self.feature()
        self.assertTrue(any("PLAY-FEATURE-AVOID-TERMS" in line and "Best" in line for line in result["warnings"]), result["warnings"])
        self.assertTrue(any("#FAFAFA（白に近い）" in line for line in result["warnings"]), result["warnings"])

    def test_the_import_takes_one_graphic_per_language_and_resume_follows_its_texts(self):
        self.feature()
        pack = self.root / "pack"
        pack.mkdir()
        plan = device_import.run(FEATURE_RELEASE, str(pack), "android", ["ja-JP"], {}, str(self.out))
        self.assertEqual(["02_images/screenshots/google-play/feature/ja-JP/shot-01.png"], [item["file"] for item in plan["items"]])
        done = device_import.run(FEATURE_RELEASE, str(pack), "android", ["ja-JP"], {}, str(self.out),
                                 reviewed=plan["review"]["value"])
        self.assertEqual("imported", done["state"])
        manifest = json.loads((pack / MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual({"sheet_sha256", "template", "helper", "name", "catchphrase", "icon"},
                         set(manifest["images"][0]["composed"]))
        self.assertEqual({"current": 1, "stale": [], "unknown": []}, compose.composed_report(pack))
        (self.play / "ja-JP" / "name.txt").write_text("写真整理\n\n", encoding="utf-8")
        self.assertEqual(1, compose.composed_report(pack)["current"])
        self.texts("ja-JP", "写真せいり", "アルバムをすっきり片づける")
        self.assertEqual([["name"]], [item["changed"] for item in compose.composed_report(pack)["stale"]])
        self.texts("ja-JP", "写真整理", "アルバムを片づける")
        self.assertEqual([["catchphrase"]], [item["changed"] for item in compose.composed_report(pack)["stale"]])
        self.icon.write_bytes(picture(512, 512, rgb=(1, 1, 1), varied=True))
        self.assertEqual([["catchphrase", "icon"]], [sorted(item["changed"]) for item in compose.composed_report(pack)["stale"]])
        self.assertIn("アイコン", compose.composed_lines(compose.composed_report(pack))[0])
        second = self.root / "second"
        self.feature(out=second)
        refused = device_import.run(FEATURE_RELEASE, str(pack), "android", ["ja-JP"], {}, str(second))
        self.assertIn("言語ごとに1枚", refused["refused"][0]["reason"])
        self.assertIn("--replace-stale", refused["refused"][0]["reason"])
        old = (pack / "02_images/screenshots/google-play/feature/ja-JP/shot-01.png").read_bytes()
        plan = device_import.run(FEATURE_RELEASE, str(pack), "android", ["ja-JP"], {}, str(second), replace_stale=True)
        self.assertEqual(["02_images/screenshots/google-play/feature/ja-JP/shot-01.png"],
                         [item["replaces"]["file"] for item in plan["items"]])
        self.assertEqual(["catchphrase", "icon"], sorted(plan["items"][0]["replaces"]["changed"]))
        done = device_import.run(FEATURE_RELEASE, str(pack), "android", ["ja-JP"], {}, str(second), replace_stale=True,
                                 reviewed=plan["review"]["value"])
        self.assertEqual(1, done["manifest"]["replaced"])
        self.assertEqual({"current": 1, "stale": [], "unknown": []}, compose.composed_report(pack))
        kept = pack / "02_images/screenshots/google-play/feature/ja-JP" / f"shot-01.png.{hashlib.sha256(old).hexdigest()[:12]}.bak"
        self.assertEqual(old, kept.read_bytes())

    def test_a_feature_sheet_is_not_taken_for_another_kind_of_folder(self):
        self.feature()
        pack = self.root / "pack"
        pack.mkdir()
        refused = device_import.run(FEATURE_RELEASE, str(pack), "android", ["ja-JP"], {}, str(self.out), slot="phone")
        self.assertIn("加工したときの枠「feature」", refused["refused"][0]["reason"])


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

    def test_a_scan_answer_that_carries_anything_but_a_kind_and_a_box_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            target = compose_helper.binary_path(folder)
            target.parent.mkdir(parents=True)
            target.write_text("#!/bin/sh\n")
            target.chmod(0o755)
            helper = compose_helper.Helper(folder)
            answers = {
                "ok": [{"width": 10, "height": 10, "lines": 1, "findings": [{"kind": "email", "box": [1, 2, 3, 4]}]}],
                "text": [{"width": 10, "height": 10, "lines": 1,
                          "findings": [{"kind": "email", "box": [1, 2, 3, 4], "text": "someone@example.com"}]}],
                "kind": [{"width": 10, "height": 10, "lines": 1, "findings": [{"kind": "name", "box": [1, 2, 3, 4]}]}],
                "box": [{"width": 10, "height": 10, "lines": 1, "findings": [{"kind": "phone", "box": [1.5, 2, 3, 4]}]}],
                "extra": [{"width": 10, "height": 10, "lines": 1, "findings": [], "lines_text": ["x"]}],
                "count": [],
            }
            for name, items in answers.items():
                class Done:
                    returncode, stdout, stderr = 0, json.dumps({"items": items}).encode(), b""
                with self.subTest(name), patch("compose_helper._feed", lambda path, mode, request: Done()):
                    asked = [{"path": "a.png", "languages": ["ja"]}]
                    if name == "ok":
                        self.assertEqual(items, helper.scan(asked, compose.SCAN_RULES))
                    else:
                        with self.assertRaisesRegex(ValueError, "読み取りの結果"):
                            helper.scan(asked, compose.SCAN_RULES)

    def test_a_pixels_answer_is_split_by_rectangle_and_one_of_the_wrong_size_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            target = compose_helper.binary_path(folder)
            target.parent.mkdir(parents=True)
            target.write_text("#!/bin/sh\n")
            target.chmod(0o755)
            helper = compose_helper.Helper(folder)
            asked = [{"path": "a.png", "rects": [[0, 0, 2, 1], [5, 5, 1, 2]]}, {"path": "b.png", "rects": [[1, 1, 1, 1]]}]
            for name, body in (("ok", bytes(range(20))), ("short", bytes(19)), ("long", bytes(21))):
                class Done:
                    returncode, stdout, stderr = 0, body, b""
                with self.subTest(name), patch("compose_helper._feed", lambda path, mode, request: Done()):
                    if name == "ok":
                        self.assertEqual([[bytes(range(8)), bytes(range(8, 16))], [bytes(range(16, 20))]], helper.pixels(asked))
                    else:
                        with self.assertRaisesRegex(ValueError, "画素の量が依頼と合いません"):
                            helper.pixels(asked)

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
        for name, value in (("launchtower.device_inventory", None), ("screenshot_sizes.size_classes", (classes(), None))):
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
        args = argparse.Namespace(command="screenshot-compose", compose_action="render", id=self.release, source=[str(self.capture)],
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

    def test_resume_reports_the_text_of_tiger_pictures(self):
        """The text tiger_screen_shot declares on its pictures (osg.texts) goes through the listing wording rules."""
        (self.repo / "README.md").write_text("timer\n")
        for argv in (["init", "-q"], ["add", "."],
                     ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                      "-c", "core.hooksPath=/dev/null", "commit", "-qm", "first"]):
            subprocess.run(["git", *argv], cwd=self.repo, check=True, capture_output=True)

        def screenshots():
            with database(self.folder) as db:
                release = fetch(db, "releases", self.release)
                state, _ = snapshot(db, fetch(db, "profiles", release["app"]), release)
            return release, next(check for check in state["checks"] if check["name"] == "screenshots")

        release, before = screenshots()
        self.assertNotIn("osg_texts", before)
        manifest = Path(release["pack"]) / MANIFEST
        manifest.parent.mkdir(parents=True, exist_ok=True)

        def picture_entry(locale, language, texts):
            return {"file": f"02_images/screenshots/apple/iphone/{locale}/{locale}_01_board.png", "width": 1320,
                    "height": 2868, "bytes": 1, "sha256": "0" * 64, "locale": locale, "order": 1,
                    "osg": {"board": 1, "baseLocale": "ja", "language": language, "texts": texts}}

        manifest.write_text(json.dumps({"images": [
            picture_entry("ja", "ja", [{"id": "t1", "text": "今だけ半額", "fontFamily": "Noto Sans JP"}]),
            picture_entry("en-US", "en", [{"id": "t1", "text": "今だけ半額", "fontFamily": "Noto Sans JP", "inherited": True}]),
        ]}, ensure_ascii=False), encoding="utf-8")
        _, check = screenshots()
        self.assertEqual("blocked", check["state"])
        self.assertEqual(2, check["osg_texts"]["checked"])
        self.assertIn("提出を止める表現", check["message"])
        self.assertIn("OSG-TEXTS-UNTRANSLATED", [row["rule"] for row in check["osg_texts"]["warnings"]])

    def test_resume_names_an_imported_picture_whose_caption_changed(self):
        (self.repo / "README.md").write_text("timer\n")
        for argv in (["init", "-q"], ["add", "."],
                     ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                      "-c", "core.hooksPath=/dev/null", "commit", "-qm", "first"]):
            subprocess.run(["git", *argv], cwd=self.repo, check=True, capture_output=True)
        (self.capture / "01.png").write_bytes(picture(*PHONE, varied=True))
        with database(self.folder) as db:
            metadata = Path(fetch(db, "releases", self.release)["metadata"])
        captions = metadata / "ja" / compose.CAPTIONS_FILE
        captions.parent.mkdir(parents=True, exist_ok=True)
        captions.write_text(json.dumps({"version": 1, "captions": {"01": {"headline": "タイマーをすぐ開始"}}}, ensure_ascii=False),
                            encoding="utf-8")
        out = self.root / "composed"
        render = argparse.Namespace(command="screenshot-compose", compose_action="render", id=self.release, source=[str(self.capture)],
                                    template=str(ROOT / "templates/screenshot-compose.example.json"), out=str(out), locale="ja",
                                    locale_map=None, pick=None, size=None, font=None)
        put = argparse.Namespace(command="device-capture", device_action="import", id=self.release, source=str(out), locale=None,
                                 locale_map=None, slot=None, pick=None, reviewed=None, replace_stale=False)
        with patch("compose_helper.Helper", return_value=FakeHelper()), database(self.folder) as db:
            execute(self.folder, db, render)
            plan = execute(self.folder, db, put)["device_capture"]
            done = execute(self.folder, db, argparse.Namespace(**{**vars(put), "reviewed": plan["review"]["value"]}))
        self.assertEqual("imported", done["device_capture"]["state"])

        def screenshots():
            with database(self.folder) as db:
                release = fetch(db, "releases", self.release)
                state, _ = snapshot(db, fetch(db, "profiles", release["app"]), release)
            return next(check for check in state["checks"] if check["name"] == "screenshots")

        self.assertEqual({"current": 1, "stale": [], "unknown": []}, screenshots()["composed"])
        captions.write_text(json.dumps({"version": 1, "captions": {"01": {"headline": "タイマーをすぐ止める"}}}, ensure_ascii=False),
                            encoding="utf-8")
        check = screenshots()
        self.assertEqual([["captions"]], [item["changed"] for item in check["composed"]["stale"]])
        self.assertIn("元が取り込んだ後に変わったもの", check["message"])
        self.assertIn(check["state"], ("stale", "blocked"))
        self.assertIn("--replace-stale", check["message"])
        again = self.root / "again"
        with patch("compose_helper.Helper", return_value=FakeHelper()), database(self.folder) as db:
            execute(self.folder, db, argparse.Namespace(**{**vars(render), "out": str(again)}))
            replace = build_parser().parse_args(["device-capture", "import", self.release, "--from", str(again), "--replace-stale"])
            plan = execute(self.folder, db, replace)["device_capture"]
            self.assertEqual(["captions"], plan["items"][0]["replaces"]["changed"])
            done = execute(self.folder, db, argparse.Namespace(**{**vars(replace), "reviewed": plan["review"]["value"]}))
        self.assertEqual(1, done["device_capture"]["manifest"]["replaced"])
        self.assertEqual({"current": 1, "stale": [], "unknown": []}, screenshots()["composed"])

    def test_the_parser_takes_the_feature_options(self):
        args = build_parser().parse_args(["screenshot-compose", "feature", "demo/android/1.0.0/1/production", "--template", "t.json",
                                          "--out", "o", "--icon", "i.png", "--locale", "ja-JP", "--locale", "en-US"])
        self.assertEqual(("feature", "i.png", ["ja-JP", "en-US"]), (args.compose_action, args.icon, args.locale))

    def test_the_parser_takes_the_options(self):
        done = subprocess.run([sys.executable, str(ROOT / "delivery/launchtower.py"), "screenshot-compose", "render", "--help"],
                              capture_output=True, encoding="utf-8", timeout=60,
                              env={**os.environ, "LAUNCHTOWER_WORKSPACE_DIR": str(self.root / "ws")})
        self.assertEqual(0, done.returncode, done.stderr)
        for option in ("--from", "--template", "--out", "--locale", "--locale-map", "--pick", "--size", "--font"):
            self.assertIn(option, done.stdout)


if __name__ == "__main__":
    unittest.main()
