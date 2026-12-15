"""The copy without the alpha channel (stage A6): `no_alpha` on its own, and `device-capture shot --platform android --drop-alpha`."""
import argparse
import hashlib
import io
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

import android_capture
import device_capture
import device_import
import no_alpha
from assets import inspect_png
from launchtower import database, execute
from test_android_capture import ADB, APP, BASE, EMULATOR, OUT, ROOMY, TOOL, FakeAdb, Folders, running_server

PNG = b"\x89PNG\r\n\x1a\n"
ROOT = Path(__file__).resolve().parent.parent


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def predict(kind, left, above, corner):
    if kind == 1:
        return left
    if kind == 2:
        return above
    if kind == 3:
        return (left + above) // 2
    if kind == 4:
        p = left + above - corner
        pa, pb, pc = abs(p - left), abs(p - above), abs(p - corner)
        return left if pa <= pb and pa <= pc else above if pb <= pc else corner
    return 0


def encode(rows, step, kinds=None, before=(), after=(), interlace=0, color=None):
    """A PNG of `rows` (the bytes of each row of pixels, `step` bytes a pixel), each row filtered with its kind in `kinds`,
    written out here on its own so that neither module under test is checked against itself."""
    width, height = len(rows[0]) // step, len(rows)
    kinds = kinds or [0] * height
    raw, above = bytearray(), bytes(len(rows[0]))
    for kind, row in zip(kinds, rows):
        raw.append(kind)
        for i, value in enumerate(row):
            left = row[i - step] if i >= step else 0
            corner = above[i - step] if i >= step else 0
            raw.append((value - predict(kind, left, above[i], corner)) & 255)
        above = row
    header = struct.pack(">IIBBBBB", width, height, 8, color if color is not None else (2 if step == 3 else 6), 0, 0, interlace)
    return (PNG + chunk(b"IHDR", header) + b"".join(chunk(kind, body) for kind, body in before)
            + chunk(b"IDAT", zlib.compress(bytes(raw))) + b"".join(chunk(kind, body) for kind, body in after) + chunk(b"IEND", b""))


def decode(data):
    """(width, height, colour type, [row, ...]) of an 8-bit RGB or RGBA PNG, every filter undone, as the specification says."""
    width, height, depth, color = struct.unpack_from(">IIBB", data, 16)
    step = {2: 3, 6: 4}[color]
    offset, stream = 8, b""
    while offset < len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        if kind == b"IDAT":
            stream += data[offset + 8:offset + 8 + length]
        offset += 12 + length
    raw, size, rows, above = zlib.decompress(stream), width * step, [], bytes(width * step)
    for y in range(height):
        kind, line, row = raw[y * (size + 1)], raw[y * (size + 1) + 1:(y + 1) * (size + 1)], bytearray(size)
        for i in range(size):
            left = row[i - step] if i >= step else 0
            corner = above[i - step] if i >= step else 0
            row[i] = (line[i] + predict(kind, left, above[i], corner)) & 255
        rows.append(bytes(row))
        above = bytes(row)
    return width, height, color, rows


def opaque_noise(width, height, seed, alpha=255):
    generator = random.Random(seed)
    return [b"".join(bytes([generator.randrange(256), generator.randrange(256), generator.randrange(256), alpha]) for _ in range(width))
            for _ in range(height)]


def rgb_of(rows):
    return [b"".join(row[i:i + 3] for i in range(0, len(row), 4)) for row in rows]


def listing(folder):
    return sorted(path.name for path in Path(folder).iterdir())


class Files(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def picture(self, data, name="01.png"):
        path = self.folder / name
        path.write_bytes(data)
        return path


class CopyTests(Files):
    def test_an_opaque_rgba_picture_gets_a_new_rgb_file_with_every_pixel_the_same_for_every_filter(self):
        rows = opaque_noise(23, 10, 7)
        for kinds in ([0] * 10, [1] * 10, [2] * 10, [3] * 10, [4] * 10, [0, 1, 2, 3, 4, 4, 3, 2, 1, 0]):
            with self.subTest(kinds):
                for path in self.folder.iterdir():
                    path.unlink()
                original = encode(rows, 4, kinds)
                path = self.picture(original)
                result = no_alpha.copy_without_alpha(path, hashlib.sha256(original).hexdigest())
                self.assertEqual("made", result["state"], result)
                copy = (self.folder / "01-no-alpha.png").read_bytes()
                self.assertEqual({"state": "made", "name": "01-no-alpha.png", "path": str(self.folder / "01-no-alpha.png"), "bytes": len(copy),
                                  "sha256": hashlib.sha256(copy).hexdigest(), "width": 23, "height": 10, "color_type": 2, "alpha": False,
                                  "pixels_checked": 230}, result)
                self.assertEqual((23, 10, 2, False), inspect_png(copy))
                self.assertEqual((23, 10, 2, rgb_of(rows)), decode(copy))
                self.assertEqual(original, path.read_bytes())
                self.assertEqual(["01-no-alpha.png", "01.png"], listing(self.folder))

    def test_the_filters_of_the_colour_bytes_are_kept_and_the_colour_chunks_too(self):
        rows = opaque_noise(9, 5, 3)
        original = encode(rows, 4, [4, 3, 1, 2, 0], before=((b"sRGB", b"\x00"), (b"gAMA", struct.pack(">I", 45455))),
                          after=((b"tEXt", b"Comment\x00screen"),))
        result = no_alpha.copy_without_alpha(self.picture(original))
        copy = (self.folder / "01-no-alpha.png").read_bytes()
        self.assertEqual("made", result["state"])
        raw = zlib.decompress(b"".join(body for kind, body in device_import.chunks(copy) if kind == b"IDAT"))
        self.assertEqual([4, 3, 1, 2, 0], [raw[y * 28] for y in range(5)])
        self.assertEqual([b"IHDR", b"sRGB", b"gAMA", b"IDAT", b"IEND"], [kind for kind, _ in device_import.chunks(copy)])

    def test_a_picture_with_one_translucent_or_transparent_pixel_gets_no_copy_and_no_background_is_chosen(self):
        for alpha in (254, 128, 0):
            with self.subTest(alpha):
                for path in self.folder.iterdir():
                    path.unlink()
                rows = [bytearray(row) for row in opaque_noise(6, 4, 1)]
                rows[3][4 * 5 + 3] = alpha
                original = encode([bytes(row) for row in rows], 4, [4, 1, 3, 2])
                path = self.picture(original)
                result = no_alpha.copy_without_alpha(path)
                self.assertEqual("not_made", result["state"])
                self.assertIn("透明または半透明", result["reason"])
                self.assertEqual(["01.png"], listing(self.folder))
                self.assertEqual(original, path.read_bytes())

    def test_a_24_bit_picture_needs_no_copy(self):
        original = encode([bytes(range(30))] * 3, 3)
        result = no_alpha.copy_without_alpha(self.picture(original))
        self.assertEqual("not_needed", result["state"])
        self.assertIn("アルファチャンネルがありません", result["reason"])
        self.assertEqual(["01.png"], listing(self.folder))

    def test_pictures_of_other_forms_get_no_copy_and_are_left_as_they_are(self):
        rgba = opaque_noise(4, 4, 2)
        cases = {"trns": encode([bytes(range(12))] * 4, 3, before=((b"tRNS", b"\x00\x01\x00\x02\x00\x03"),)),
                 "interlaced": encode(rgba, 4, interlace=1),
                 "grey": encode([bytes(4)] * 4, 1, color=0),
                 "grey with alpha": encode([bytes(8)] * 4, 2, color=4),
                 "not a png": b"GIF89a" + bytes(40),
                 "truncated": encode(rgba, 4)[:-20],
                 "empty": b""}
        for label, data in cases.items():
            with self.subTest(label):
                for path in self.folder.iterdir():
                    path.unlink()
                path = self.picture(data)
                result = no_alpha.copy_without_alpha(path)
                self.assertEqual("not_made", result["state"], result)
                self.assertTrue(result["reason"])
                if label in ("interlaced", "grey", "grey with alpha"):
                    self.assertIn("8ビットのRGBA（インターレースなし）のPNGだけ", result["reason"])
                self.assertEqual(["01.png"], listing(self.folder))
                self.assertEqual(data, path.read_bytes())

    def test_a_file_or_a_link_already_at_the_copys_name_is_never_replaced_or_followed(self):
        original = encode(opaque_noise(5, 5, 4), 4)
        path = self.picture(original)
        (self.folder / "01-no-alpha.png").write_bytes(b"mine")
        result = no_alpha.copy_without_alpha(path)
        self.assertEqual("not_made", result["state"])
        self.assertIn("上書きせず", result["reason"])
        self.assertEqual(b"mine", (self.folder / "01-no-alpha.png").read_bytes())
        (self.folder / "01-no-alpha.png").unlink()
        elsewhere = self.folder / "elsewhere.png"
        elsewhere.write_bytes(b"someone else's")
        (self.folder / "01-no-alpha.png").symlink_to(elsewhere)
        result = no_alpha.copy_without_alpha(path)
        self.assertEqual("not_made", result["state"])
        self.assertEqual(b"someone else's", elsewhere.read_bytes())
        self.assertTrue((self.folder / "01-no-alpha.png").is_symlink())
        (self.folder / "01-no-alpha.png").unlink()
        (self.folder / "01-no-alpha.png").symlink_to(self.folder / "nowhere.png")
        self.assertEqual("not_made", no_alpha.copy_without_alpha(path)["state"])
        self.assertFalse((self.folder / "nowhere.png").exists())

    def test_the_original_is_not_read_through_a_link_and_must_still_have_the_hash_of_the_shot(self):
        original = encode(opaque_noise(5, 5, 4), 4)
        real = self.picture(original, "real.png")
        (self.folder / "01.png").symlink_to(real)
        self.assertEqual("not_made", no_alpha.copy_without_alpha(self.folder / "01.png")["state"])
        self.assertEqual(["01.png", "real.png"], listing(self.folder))
        result = no_alpha.copy_without_alpha(real, hashlib.sha256(b"something else").hexdigest())
        self.assertEqual("not_made", result["state"])
        self.assertIn("撮った後に変わって", result["reason"])
        self.assertEqual("made", no_alpha.copy_without_alpha(real, hashlib.sha256(original).hexdigest())["state"])
        self.assertEqual("not_made", no_alpha.copy_without_alpha(self.folder / "missing.png")["state"])

    def test_the_name_of_the_copy_is_never_one_the_next_shot_counts(self):
        self.assertEqual("01-no-alpha.png", no_alpha.copy_name("01.png"))
        self.assertEqual("99-no-alpha.png", no_alpha.copy_name("99.png"))
        no_alpha.copy_without_alpha(self.picture(encode(opaque_noise(3, 3, 5), 4)))
        self.assertEqual(["01-no-alpha.png", "01.png"], listing(self.folder))
        self.assertEqual("02.png", device_capture.next_name(self.folder))
        self.assertNotRegex("01-no-alpha.png", device_import.SHOT.pattern + "$")

    def test_the_limit_is_google_plays_and_the_packs(self):
        rule = next(entry for entry in json.loads((ROOT / "data" / "store-play-screenshot-rules.json").read_text(encoding="utf-8"))["screenshot_rules"]
                    if entry.get("kind") == "format")
        self.assertEqual(rule["max_bytes"], no_alpha.LIMIT)
        self.assertEqual(8 * 1024 * 1024, no_alpha.LIMIT)


class ReadBackTests(Files):
    """What happens when the copy that was written is not the original without its alpha: it is removed and the reason said."""
    def setUp(self):
        super().setUp()
        self.rows = opaque_noise(7, 6, 9)
        self.original = encode(self.rows, 4, [0, 1, 2, 3, 4, 1])
        self.path = self.picture(self.original)

    def check_removed(self, result, words):
        self.assertEqual("not_made", result["state"], result)
        self.assertIn(words, result["reason"])
        self.assertIn("消しました", result["reason"])
        self.assertEqual(["01.png"], listing(self.folder))
        self.assertEqual(self.original, self.path.read_bytes())

    def test_a_copy_whose_colours_differ_from_the_original_is_removed(self):
        wrong = [bytearray(row) for row in rgb_of(self.rows)]
        wrong[5][20] ^= 1
        with patch("no_alpha.device_import.strip_alpha", return_value=(encode([bytes(row) for row in wrong], 3), True)):
            self.check_removed(no_alpha.copy_without_alpha(self.path), "一致しませんでした")

    def test_a_copy_of_another_size_or_form_is_removed(self):
        for label, data in (("narrower", encode([row[:18] for row in rgb_of(self.rows)], 3)),
                            ("shorter", encode(rgb_of(self.rows)[:5], 3)),
                            ("still rgba", self.original),
                            ("rgb with a transparent colour", encode(rgb_of(self.rows), 3, before=((b"tRNS", b"\x00\x01\x00\x02\x00\x03"),))),
                            ("not a png", b"nothing")):
            with self.subTest(label), patch("no_alpha.device_import.strip_alpha", return_value=(data, True)):
                result = no_alpha.copy_without_alpha(self.path)
                self.check_removed(result, "合いませんでした" if label != "not a png" else "PNGとして読めません")

    def test_a_copy_over_the_limit_is_removed(self):
        with patch("no_alpha.LIMIT", 40):
            self.check_removed(no_alpha.copy_without_alpha(self.path), "上限（40バイト）")

    def test_a_copy_that_cannot_be_read_back_pixel_by_pixel_is_removed(self):
        with patch("no_alpha.scanlines", return_value={"state": "unchecked", "reason": "too_slow"}):
            self.check_removed(no_alpha.copy_without_alpha(self.path), "時間がかかる")

    def test_an_original_with_an_alpha_that_is_not_opaque_is_caught_by_the_second_reader_too(self):
        translucent = [bytearray(row) for row in self.rows]
        translucent[0][3] = 7
        other = encode([bytes(row) for row in translucent], 4)
        with patch("no_alpha.device_import.strip_alpha", return_value=(encode(rgb_of(self.rows), 3), True)):
            path = self.picture(other, "02.png")
            result = no_alpha.copy_without_alpha(path)
        self.assertEqual("not_made", result["state"])
        self.assertIn("不透明でない", result["reason"])
        self.assertEqual(["01.png", "02.png"], listing(self.folder))

    def test_a_write_that_fails_leaves_nothing_behind(self):
        with patch("no_alpha.device_import.read_source", side_effect=[self.original, ValueError("no")]):
            self.check_removed(no_alpha.copy_without_alpha(self.path), "読み戻せません")

    def test_an_interrupt_while_the_copy_is_checked_is_passed_on_and_leaves_nothing_behind(self):
        with patch("no_alpha.compare", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            no_alpha.copy_without_alpha(self.path)
        self.assertEqual(["01.png"], listing(self.folder))
        self.assertEqual(self.original, self.path.read_bytes())

    def test_a_copy_that_cannot_be_removed_is_named_for_the_person(self):
        with patch("no_alpha.LIMIT", 40), patch("no_alpha.remove", return_value=False):
            result = no_alpha.copy_without_alpha(self.path)
        self.assertEqual("not_made", result["state"])
        self.assertIn("消せませんでした", result["reason"])
        self.assertIn(str(self.folder / "01-no-alpha.png"), result["reason"])

    def test_a_removal_that_the_disk_refuses_is_not_reported_as_done(self):
        with patch("no_alpha.LIMIT", 40), patch("no_alpha.Path.unlink", side_effect=OSError("busy")):
            result = no_alpha.copy_without_alpha(self.path)
        self.assertEqual("not_made", result["state"])
        self.assertIn(f"作った別ファイル（{self.folder / '01-no-alpha.png'}）を消せませんでした", result["reason"])
        self.assertNotIn("消しました", result["reason"])
        self.assertEqual(["01-no-alpha.png", "01.png"], listing(self.folder))

    def test_an_original_that_is_not_rgba_is_said_to_be_of_another_form_by_the_comparison_itself(self):
        copy = encode(rgb_of(self.rows), 3)
        self.assertIsNone(no_alpha.compare(self.original, copy, 7, 6))
        self.assertIn("寸法か色の形式が合いませんでした", no_alpha.compare(copy, copy, 7, 6))


def roomy(alpha_at=None, color=6, shade=255):
    """A 1080x2400 picture, white above and black below, RGBA (every pixel opaque) or RGB. `alpha_at` gives one pixel
    another alpha."""
    step = 4 if color == 6 else 3
    def row(value, special=False):
        pixel = bytes([value] * 3) + (b"\xff" if step == 4 else b"")
        line = bytearray(b"\x00" + pixel * ROOMY[0])
        if special:
            line[1 + 3] = alpha_at
        return bytes(line)
    half = ROOMY[1] // 2
    body = row(shade, alpha_at is not None) + row(shade) * (half - 1) + row(0) * (ROOMY[1] - half)
    return PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", ROOMY[0], ROOMY[1], 8, color, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(body)) + chunk(b"IEND", b"")


class ShotTests(Folders):
    """`shot --platform android --drop-alpha`, with a stand-in for adb."""
    def test_a_copy_is_written_beside_the_picture_the_original_is_kept_and_adb_is_asked_nothing_more(self):
        plain, asked = FakeAdb(picture=roomy()), FakeAdb(picture=roomy())
        self.run_shot(plain, app=APP)
        before = listing(self.out)
        for path in self.out.iterdir():
            path.unlink()
        result = self.run_shot(asked, app=APP, drop_alpha=True)
        self.assertEqual(plain.args(), asked.args())
        self.assertEqual(["01.png"], before)
        self.assertEqual(["01-no-alpha.png", "01.png"], listing(self.out))
        self.assertEqual(roomy(), (self.out / "01.png").read_bytes())
        copy = (self.out / "01-no-alpha.png").read_bytes()
        made = result["file"]["no_alpha"]
        self.assertEqual(("made", "01-no-alpha.png", str(self.out.resolve() / "01-no-alpha.png"), len(copy), hashlib.sha256(copy).hexdigest()),
                         (made["state"], made["name"], made["path"], made["bytes"], made["sha256"]))
        self.assertEqual((1080, 2400, 2, False), inspect_png(copy))
        self.assertEqual({"state": "listed", "ok": True, "problems": [], "max_bytes": 8 * 1024 * 1024}, made["form"])
        self.assertFalse(result["size"]["form"]["ok"])
        self.assertTrue(result["file"]["alpha"])
        notes = " ".join(result["notes"])
        self.assertIn("アルファチャンネルを外した別ファイルを作りました: " + made["path"], notes)
        self.assertIn("元の画像は、そのまま残してあります", notes)
        self.assertNotIn("--drop-alpha を付けると", notes)

    def test_the_copy_is_made_only_from_a_picture_that_still_has_the_hash_the_shot_reported(self):
        with patch("android_capture.no_alpha.copy_without_alpha", wraps=no_alpha.copy_without_alpha) as copy:
            result = self.run_shot(FakeAdb(picture=roomy()), drop_alpha=True)
        copy.assert_called_once_with(result["file"]["path"], result["file"]["sha256"])
        self.assertEqual("made", result["file"]["no_alpha"]["state"])

    def test_without_the_flag_nothing_more_is_written_and_a_picture_with_alpha_says_how_to_ask(self):
        result = self.run_shot(FakeAdb(picture=roomy()))
        self.assertEqual(["01.png"], listing(self.out))
        self.assertNotIn("no_alpha", result["file"])
        self.assertTrue(any("--drop-alpha を付けると" in note for note in result["notes"]))
        for path in self.out.iterdir():
            path.unlink()
        result = self.run_shot(FakeAdb(picture=roomy(color=2)))
        self.assertFalse(any("--drop-alpha" in note for note in result["notes"]))

    def test_a_24_bit_picture_gets_no_copy(self):
        result = self.run_shot(FakeAdb(picture=roomy(color=2)), drop_alpha=True)
        self.assertEqual(["01.png"], listing(self.out))
        self.assertEqual("not_needed", result["file"]["no_alpha"]["state"])
        self.assertTrue(result["size"]["form"]["ok"])
        self.assertTrue(any("アルファチャンネルがありません" in note for note in result["notes"]))

    def test_a_picture_with_a_translucent_pixel_gets_no_copy_and_the_notes_say_why(self):
        result = self.run_shot(FakeAdb(picture=roomy(alpha_at=200)), drop_alpha=True)
        self.assertEqual(["01.png"], listing(self.out))
        self.assertEqual("not_made", result["file"]["no_alpha"]["state"])
        notes = " ".join(result["notes"])
        self.assertIn("別ファイルは作りませんでした", notes)
        self.assertIn("透明または半透明", notes)
        self.assertEqual(roomy(alpha_at=200), (self.out / "01.png").read_bytes())

    def test_the_next_shot_takes_the_next_number_and_a_stale_copy_of_that_number_is_left_as_it_is(self):
        self.run_shot(FakeAdb(picture=roomy()), drop_alpha=True)
        (self.out / "02-no-alpha.png").write_bytes(b"left from before")
        result = self.run_shot(FakeAdb(picture=roomy()), drop_alpha=True)
        self.assertEqual("02.png", result["file"]["name"])
        self.assertEqual("not_made", result["file"]["no_alpha"]["state"])
        self.assertIn("上書きせず", result["file"]["no_alpha"]["reason"])
        self.assertEqual(b"left from before", (self.out / "02-no-alpha.png").read_bytes())
        result = self.run_shot(FakeAdb(picture=roomy()), drop_alpha=True)
        self.assertEqual(("03.png", "made"), (result["file"]["name"], result["file"]["no_alpha"]["state"]))
        self.assertEqual(["01-no-alpha.png", "01.png", "02-no-alpha.png", "02.png", "03-no-alpha.png", "03.png"], listing(self.out))


class LanguagesShotTests(Folders):
    def run_languages(self, fake, languages, **kwargs):
        with patch("android_capture.time.sleep"), patch("sys.stderr", io.StringIO()):
            return self.run_shot(fake, app=APP, language=languages, recreate=True, wait=1, **kwargs)

    def test_each_language_folder_gets_its_copy_once_the_language_is_put_back(self):
        fake = FakeAdb(picture_for=lambda tags: roomy(shade=200 if tags == ["ja"] else 100))
        seen = []
        real = no_alpha.copy_without_alpha

        def watched(path, sha256=None):
            seen.append((Path(path).parent.name, list(fake.sets)))
            return real(path, sha256)
        with patch("android_capture.no_alpha.copy_without_alpha", watched):
            result = self.run_languages(fake, ["ja", "de"], drop_alpha=True)
        everything = [(APP, ["ja"]), (APP, ["de"]), (APP, [])]
        self.assertEqual([("ja", everything), ("de", everything)], seen)
        for language, shade in (("ja", 200), ("de", 100)):
            self.assertEqual(["01-no-alpha.png", "01.png"], listing(self.out / language))
            self.assertEqual(roomy(shade=shade), (self.out / language / "01.png").read_bytes())
        self.assertEqual(["made", "made"], [file["no_alpha"]["state"] for file in result["files"]])
        self.assertTrue(result["languages"]["restored"])
        notes = " ".join(result["notes"])
        self.assertIn("「ja」" + str(self.out.resolve() / "ja" / "01-no-alpha.png"), notes)
        self.assertIn("「de」" + str(self.out.resolve() / "de" / "01-no-alpha.png"), notes)

    def test_the_app_languages_are_read_and_each_language_still_gets_its_copy(self):
        # Stage A5 reads the app's languages from its APK files before anything changes; stage A6 still writes its copies.
        fake = FakeAdb(apks={BASE: "'--_--' 'ja'"}, picture_for=lambda tags: roomy(shade=200 if tags == ["ja"] else 100))
        result = self.run_languages(fake, ["ja", "de"], drop_alpha=True, aapt2=TOOL)
        calls = [args for args in fake.args() if args[3:5] in (["pm", "path"], ["cmd", "locale"])]
        self.assertEqual(["-s", EMULATOR, "shell", "pm", "path", APP], calls[0])
        for language in ("ja", "de"):
            self.assertEqual(["01-no-alpha.png", "01.png"], listing(self.out / language))
        self.assertEqual(["made", "made"], [file["no_alpha"]["state"] for file in result["files"]])
        self.assertEqual([("ja", "listed"), ("de", "not_listed")],
                         [(item["requested"], item["app_language"]) for item in result["languages"]["items"]])
        self.assertEqual(["ja"], result["languages"]["app_languages"])

    def test_with_a_clean_status_bar_the_three_stages_work_together_and_the_copies_come_last(self):
        # Stages A4, A5 and A6 together: the app's languages are read before anything changes, the status bar is fixed once around
        # all the languages, and each copy is written once both the language and the status bar are put back.
        fake = FakeAdb(apks={BASE: "'--_--' 'ja'"}, picture_for=lambda tags: roomy(shade=200 if tags == ["ja"] else 100))
        seen = []
        real = no_alpha.copy_without_alpha

        def watched(path, sha256=None):
            seen.append((Path(path).parent.name, list(fake.sets), fake.in_demo, fake.demo_setting))
            return real(path, sha256)
        with patch("android_capture.no_alpha.copy_without_alpha", watched):
            result = self.run_languages(fake, ["ja", "de"], drop_alpha=True, aapt2=TOOL, clean_status_bar=True)
        everything = [(APP, ["ja"]), (APP, ["de"]), (APP, [])]
        self.assertEqual([("ja", everything, False, None), ("de", everything, False, None)], seen)
        calls = fake.args()
        def first(match):
            return next(number for number, args in enumerate(calls) if match(args))
        def last(match):
            return max(number for number, args in enumerate(calls) if match(args))
        demo = ["shell", "am", "broadcast", "-a", "com.android.systemui.demo", "-e", "command"]
        read = first(lambda args: args[2:5] == ["shell", "pm", "path"])
        allow = first(lambda args: args[2:] == ["shell", "settings", "put", "global", "sysui_demo_allowed", "1"])
        enter = first(lambda args: args[2:] == [*demo, "enter"])
        set_first = first(lambda args: args[2:6] == ["shell", "cmd", "locale", "set-app-locales"])
        set_last = last(lambda args: args[2:6] == ["shell", "cmd", "locale", "set-app-locales"])
        leave = first(lambda args: args[2:] == [*demo, "exit"])
        put_back = first(lambda args: args[2:] == ["shell", "settings", "delete", "global", "sysui_demo_allowed"])
        self.assertLess(read, allow)
        self.assertLess(allow, enter)
        self.assertLess(enter, set_first)
        self.assertLess(set_last, leave)
        self.assertLess(leave, put_back)
        self.assertEqual([True, True], fake.demo_at_shot)
        for language in ("ja", "de"):
            self.assertEqual(["01-no-alpha.png", "01.png"], listing(self.out / language))
        self.assertEqual(["made", "made"], [file["no_alpha"]["state"] for file in result["files"]])
        self.assertEqual(["ja"], result["languages"]["app_languages"])
        self.assertTrue(result["languages"]["restored"])
        self.assertTrue(result["status_bar"]["restored"])
        self.assertNotIn("写ったまま", " ".join(result["notes"]))
        self.assertTrue(result["languages"]["restored"])
        self.assertEqual([], listing(self.root / "tmp"))
        notes = " ".join(result["notes"])
        self.assertIn("「de」 は、アプリが持つ言語の一覧", notes)
        self.assertIn("「ja」" + str(self.out.resolve() / "ja" / "01-no-alpha.png"), notes)

    def test_a_language_whose_picture_is_not_opaque_is_named_and_the_others_get_their_copy(self):
        fake = FakeAdb(picture_for=lambda tags: roomy(alpha_at=0) if tags == ["de"] else roomy(shade=180))
        result = self.run_languages(fake, ["ja", "de"], drop_alpha=True)
        self.assertEqual(["made", "not_made"], [file["no_alpha"]["state"] for file in result["files"]])
        self.assertEqual(["01.png"], listing(self.out / "de"))
        self.assertTrue(any(note.startswith("「de」の画像: アルファチャンネルを外した別ファイルは作りませんでした") for note in result["notes"]))

    def test_a_run_that_stops_part_way_writes_no_copy(self):
        fake = FakeAdb(picture_for=lambda tags: None if tags == ["de"] else roomy())
        with patch("android_capture.no_alpha.copy_without_alpha") as copy, self.assertRaises(ValueError):
            self.run_languages(fake, ["ja", "de"], drop_alpha=True)
        copy.assert_not_called()
        self.assertEqual(["01.png"], listing(self.out / "ja"))
        self.assertEqual([], fake.locales[APP])


class CommandTests(Folders):
    def call(self, **kwargs):
        options = {"command": "device-capture", "platform": "android", "clean_status_bar": False, "language": None, "relaunch": False,
                   "recreate": False, "locale": None, "wait": None, "allow_physical": False, **kwargs}
        with database(self.workspace) as db:
            return execute(self.workspace, db, argparse.Namespace(**options))

    def test_the_flag_reaches_the_android_shot_and_a_namespace_without_it_writes_no_copy(self):
        with patch("android_capture.find_adb", return_value=Path(ADB)), patch("android_capture.subprocess.run", FakeAdb(picture=roomy())), running_server():
            taken = self.call(device_action="shot", device=EMULATOR, out=str(self.out), app=APP, drop_alpha=True)["device_capture"]
            self.assertEqual("made", taken["file"]["no_alpha"]["state"])
            taken = self.call(device_action="shot", device=EMULATOR, out=str(self.out), app=APP)["device_capture"]
            self.assertNotIn("no_alpha", taken["file"])
        self.assertEqual(["01-no-alpha.png", "01.png", "02.png"], listing(self.out))

    def test_the_flag_is_refused_for_ios_before_anything_is_called(self):
        with patch("device_capture.simctl") as simctl, self.assertRaisesRegex(ValueError, "--platform android のときだけ"):
            self.call(device_action="shot", platform="ios", device="0A1B2C3D-4E5F-6789-ABCD-EF0123456789", out=str(self.out), app=None, drop_alpha=True)
        simctl.assert_not_called()
        self.assertFalse(self.out.exists())


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        with tempfile.TemporaryDirectory() as directory:
            env = {**os.environ, "LAUNCHTOWER_WORKSPACE_DIR": str(Path(directory) / "ws"), "ANDROID_HOME": str(Path(directory) / "none"),
                   "ANDROID_SDK_ROOT": "", "HOME": directory}
            args = [str(Path(directory) / "out") if arg == OUT else arg for arg in args]
            done = subprocess.run([sys.executable, str(Path(android_capture.__file__).with_name("launchtower.py")), "device-capture", *args],
                                  capture_output=True, encoding="utf-8", env=env, timeout=60, stdin=subprocess.DEVNULL)
        return done.returncode, done.stdout + done.stderr

    def test_the_real_command_has_the_flag_for_android_and_refuses_it_for_ios(self):
        code, text = self.run_cli("shot", "--platform", "android", "--device", EMULATOR, "--out", OUT, "--drop-alpha")
        self.assertNotEqual(0, code)
        self.assertNotIn("unrecognized", text)
        self.assertIn("adbが見つかりません", text)
        code, text = self.run_cli("shot", "--device", "0A1B2C3D-4E5F-6789-ABCD-EF0123456789", "--out", OUT, "--drop-alpha")
        self.assertNotEqual(0, code)
        self.assertIn("--platform android のときだけ", text)
        self.assertIn("device-capture import", text)


if __name__ == "__main__":
    unittest.main()
