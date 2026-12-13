import random
import struct
import time
import unittest
import zlib
from unittest.mock import patch

import png_pixels
from png_pixels import scanlines

PNG = b"\x89PNG\r\n\x1a\n"


def read(data, at_least=0):
    """`dominant_color` reading the whole picture, so that a share is always there to compare."""
    return png_pixels.dominant_color(data, at_least)


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def reference_paeth(a, b, c):
    """The predictor as the specification words it, written out on its own so the module is not checked against itself."""
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def forward(kind, row, above, step):
    """One scanline filtered the way an encoder does it: each byte minus its prediction, modulo 256."""
    out = bytearray([kind])
    for i, x in enumerate(row):
        a = row[i - step] if i >= step else 0
        b = above[i]
        c = above[i - step] if i >= step else 0
        prediction = (0, a, b, (a + b) // 2, reference_paeth(a, b, c))[kind]
        out.append((x - prediction) & 255)
    return bytes(out)


def encode(rows, step, kinds=None, pieces=1, **header):
    """A PNG of `rows` (each the bytes of one row of pixels), each row with the filter in `kinds` (0 when not given)."""
    width, height = len(rows[0]) // step, len(rows)
    kinds = kinds or [0] * height
    raw, above = b"", bytes(len(rows[0]))
    for kind, row in zip(kinds, rows):
        raw += forward(kind, row, above, step)
        above = row
    fields = {"depth": 8, "color": 2 if step == 3 else 6, "compression": 0, "filtering": 0, "interlace": 0, **header}
    ihdr = struct.pack(">IIBBBBB", header.get("width", width), header.get("height", height), fields["depth"], fields["color"],
                       fields["compression"], fields["filtering"], fields["interlace"])
    stream = zlib.compress(raw)
    size = max(1, -(-len(stream) // pieces))
    idats = b"".join(chunk(b"IDAT", stream[i:i + size]) for i in range(0, len(stream), size))
    return PNG + chunk(b"IHDR", ihdr) + idats + chunk(b"IEND", b"")


def noise(width, height, step, seed):
    generator = random.Random(seed)
    return [bytes(generator.randrange(256) for _ in range(width * step)) for _ in range(height)]


def flat(width, height, step, color, others=()):
    """Rows of one colour, with `others` ((x, y, color), ...) in another."""
    rows = [bytearray(bytes(color) * width) for _ in range(height)]
    for x, y, other in others:
        rows[y][x * step:(x + 1) * step] = bytes(other)
    return [bytes(row) for row in rows]


class FilterTests(unittest.TestCase):
    def test_every_filter_gives_back_the_pixels_that_went_in_for_rgb_and_rgba(self):
        for step in (3, 4):
            rows = noise(9, 7, step, seed=step)
            for kind in range(5):
                with self.subTest(step=step, filter=kind):
                    width, height, _, lines = scanlines(encode(rows, step, [kind] * 7))
                    self.assertEqual((9, 7), (width, height))
                    self.assertEqual(rows, lines)

    def test_filters_mixed_from_row_to_row_give_back_the_pixels(self):
        for step in (3, 4):
            rows = noise(11, 25, step, seed=7)
            for offset in range(5):
                kinds = [(offset + row) % 5 for row in range(25)]
                with self.subTest(step=step, offset=offset):
                    self.assertEqual(rows, scanlines(encode(rows, step, kinds))[3])

    def test_the_first_row_and_the_first_pixel_count_the_missing_neighbours_as_zero(self):
        for step in (3, 4):
            rows = [bytes([200 + i for i in range(step * 2)]), bytes([250 - i for i in range(step * 2)])]
            for first in range(5):
                for second in range(5):
                    with self.subTest(step=step, first=first, second=second):
                        self.assertEqual(rows, scanlines(encode(rows, step, [first, second]))[3])

    def test_the_average_rounds_down_when_the_sum_is_odd(self):
        for step in (3, 4):
            rows = [bytes([1] * (step * 3)), bytes([2, 4, 6] + [8] * (step * 3 - 3))]
            self.assertEqual(rows, scanlines(encode(rows, step, [3, 3]))[3])

    def test_the_paeth_choice_follows_the_specification_for_every_tie(self):
        values = list(range(0, 256, 5)) + [1, 2, 3, 254, 255]
        for a in values:
            for b in values:
                for c in values:
                    self.assertEqual(reference_paeth(a, b, c), png_pixels._paeth(a, b, c), (a, b, c))

    def test_the_sums_wrap_around_at_256(self):
        rows = [bytes([255] * 12), bytes([255, 0, 1] * 4), bytes([0, 255, 128] * 4)]
        for kind in range(5):
            self.assertEqual(rows, scanlines(encode(rows, 3, [kind] * 3))[3], kind)

    def test_a_stream_split_into_many_idat_chunks_is_one_stream(self):
        rows = noise(6, 5, 4, seed=3)
        for pieces in (1, 2, 5, 40):
            self.assertEqual(rows, scanlines(encode(rows, 4, [4, 3, 2, 1, 0], pieces=pieces))[3], pieces)

    def test_the_adder_is_a_byte_by_byte_sum_modulo_256(self):
        generator = random.Random(1)
        for size in (1, 3, 12, 31):
            add = png_pixels._adder(size)
            for _ in range(50):
                first = bytes(generator.randrange(256) for _ in range(size))
                second = bytes(generator.randrange(256) for _ in range(size))
                self.assertEqual(bytes((x + y) & 255 for x, y in zip(first, second)), add(first, second))
            self.assertEqual(bytes(size), add(bytes([255] * size), bytes([1] * size)))


class ShareTests(unittest.TestCase):
    def test_the_share_of_one_colour_is_exact_for_rgb(self):
        picture = encode(flat(50, 40, 3, (255, 255, 255), [(x, 0, (0, 0, 0)) for x in range(10)]), 3)
        found = read(picture)
        self.assertEqual("ok", found["state"])
        self.assertEqual("#ffffff", found["color"])
        self.assertEqual((50, 40, 2000), (found["width"], found["height"], found["pixels"]))
        self.assertEqual((1990, 1990 / 2000), (found["count"], found["share"]))

    def test_the_share_is_exact_for_rgba_and_every_filter(self):
        rows = flat(30, 30, 4, (10, 20, 30, 255), [(x, y, (1, 2, 3, 255)) for x in range(3) for y in range(30)])
        for kind in range(5):
            found = read(encode(rows, 4, [kind] * 30))
            self.assertEqual("#0a141e", found["color"], kind)
            self.assertEqual(810 / 900, found["share"], kind)

    def test_a_colour_that_is_not_fully_opaque_is_named_with_its_alpha_and_counts_apart_from_the_opaque_one(self):
        found = read(encode(flat(10, 10, 4, (1, 2, 3, 128), [(0, 0, (1, 2, 3, 255))]), 4))
        self.assertEqual("#010203" "80", found["color"])
        self.assertEqual(99 / 100, found["share"])
        self.assertEqual("#010203", read(encode(flat(10, 10, 4, (1, 2, 3, 255)), 4))["color"])

    def test_a_picture_of_two_colours_names_the_larger(self):
        rows = flat(10, 10, 3, (0, 0, 255), [(x, y, (255, 0, 0)) for x in range(10) for y in range(4)])
        found = read(encode(rows, 3))
        self.assertEqual(("#0000ff", 0.6), (found["color"], found["share"]))
        rows = flat(10, 10, 3, (0, 0, 255), [(x, y, (255, 0, 0)) for x in range(10) for y in range(6)])
        found = read(encode(rows, 3))
        self.assertEqual(("#ff0000", 0.6), (found["color"], found["share"]))

    def test_a_big_picture_is_counted_in_full(self):
        rows = flat(600, 500, 3, (255, 255, 255), [(x, 3, (0, 0, 0)) for x in range(300)])
        found = read(encode(rows, 3))
        self.assertEqual(("#ffffff", 300000 - 300, (300000 - 300) / 300000), (found["color"], found["count"], found["share"]))

    def test_a_small_picture_is_counted_pixel_by_pixel(self):
        rows = flat(17, 13, 3, (9, 9, 9), [(16, 12, (0, 0, 0))])
        self.assertEqual(220 / 221, read(encode(rows, 3))["share"])

    def test_the_share_is_about_the_whole_picture_and_not_its_first_rows(self):
        rows = flat(20, 20, 3, (255, 255, 255))[:10] + flat(20, 20, 3, (0, 0, 0))[:10]
        found = read(encode(rows, 3))
        self.assertEqual(0.5, found["share"])


class UncheckedTests(unittest.TestCase):
    def reason(self, data):
        found = read(data)
        self.assertEqual("unchecked", found["state"])
        self.assertEqual({"state", "reason"}, set(found))
        return found["reason"]

    def good(self):
        return encode(flat(8, 8, 3, (1, 2, 3)), 3)

    def test_what_is_not_a_png_is_named_as_such(self):
        for data in (b"", b"hello", PNG[:4], b"GIF89a" + b"\0" * 40, None, "text", 5, [1, 2]):
            self.assertEqual("not_png", self.reason(data), repr(data))
        self.assertEqual("not_png", self.reason(PNG + chunk(b"IDAT", b"x") + chunk(b"IEND", b"")))

    def test_a_picture_cut_off_before_its_end_is_truncated(self):
        data = self.good()
        for length in (len(data) - 1, len(data) - 12, len(data) - 20, 40):
            self.assertEqual("truncated", self.reason(data[:length]), length)

    def test_a_format_that_is_not_8_bit_rgb_or_rgba_is_not_guessed(self):
        rows = flat(8, 8, 3, (1, 2, 3))
        for fields in ({"depth": 16}, {"depth": 1}, {"color": 0}, {"color": 3}, {"color": 4}, {"compression": 1},
                       {"filtering": 1}):
            self.assertEqual("unsupported_format", self.reason(encode(rows, 3, **fields)), fields)
        self.assertEqual("unsupported_format", self.reason(encode(rows, 3, width=0)))
        self.assertEqual("unsupported_format", self.reason(encode(rows, 3, height=0)))

    def test_an_interlaced_picture_is_not_read(self):
        self.assertEqual("interlaced", self.reason(encode(flat(8, 8, 3, (1, 2, 3)), 3, interlace=1)))

    def test_a_picture_with_too_many_pixels_is_refused_before_anything_is_unpacked(self):
        data = encode(flat(8, 8, 3, (1, 2, 3)), 3, width=5000, height=4000)
        with patch("png_pixels.zlib.decompressobj", side_effect=AssertionError("unpacked")):
            self.assertEqual("too_large", self.reason(data))
        self.assertEqual(16_000_000, png_pixels.PIXEL_LIMIT)

    def test_a_picture_with_too_many_rows_is_refused_before_anything_is_unpacked(self):
        # Within the pixel limit, but each row costs a Python step: one pixel wide and 20,000 rows tall is refused.
        data = encode(flat(8, 8, 3, (1, 2, 3)), 3, width=1, height=20_000)
        with patch("png_pixels.zlib.decompressobj", side_effect=AssertionError("unpacked")):
            self.assertEqual("too_large", self.reason(data))
        self.assertEqual("ok", read(encode(flat(1, 16_384, 3, (1, 2, 3)), 3))["state"])

    def test_the_pixel_limit_is_exact(self):
        rows = flat(10, 10, 3, (1, 2, 3))
        with patch.object(png_pixels, "PIXEL_LIMIT", 100):
            self.assertEqual("ok", read(encode(rows, 3))["state"])
        with patch.object(png_pixels, "PIXEL_LIMIT", 99):
            self.assertEqual("too_large", self.reason(encode(rows, 3)))

    def test_a_stream_that_unpacks_to_more_than_the_header_says_is_refused_without_unpacking_it_all(self):
        data = PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", 100, 100, 8, 2, 0, 0, 0)) \
            + chunk(b"IDAT", zlib.compress(b"\0" * 200_000_000)) + chunk(b"IEND", b"")
        started = time.monotonic()
        self.assertEqual("unreadable", self.reason(data))
        self.assertLess(time.monotonic() - started, 5)

    def test_a_stream_that_unpacks_to_less_or_is_broken_is_refused(self):
        header = chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
        short = PNG + header + chunk(b"IDAT", zlib.compress(b"\0" * 20)) + chunk(b"IEND", b"")
        self.assertEqual("unreadable", self.reason(short))
        for body in (b"not a zlib stream", b"", zlib.compress(b"\0" * 52)[:-6], zlib.compress(b"\0" * 52)[:10]):
            self.assertEqual("unreadable", self.reason(PNG + header + chunk(b"IDAT", body) + chunk(b"IEND", b"")), body)
        exact = PNG + header + chunk(b"IDAT", zlib.compress(b"\0" * 52)) + chunk(b"IEND", b"")
        self.assertEqual("ok", read(exact)["state"])

    def test_an_unknown_filter_byte_is_refused(self):
        header = chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
        for kind in (5, 9, 255):
            raw = bytes([0]) + bytes(6) + bytes([kind]) + bytes(6)
            self.assertEqual("unreadable", self.reason(PNG + header + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")))

    def test_only_the_bytes_that_go_through_the_slow_filters_are_counted_against_the_limit(self):
        rows = noise(10, 12, 3, seed=5)  # a row is 30 bytes
        with patch.object(png_pixels, "SLOW_LIMIT", 300):
            for fast in (0, 1, 2):  # twelve rows of 30 bytes are over the limit, but only the Average and Paeth rows count
                self.assertEqual("ok", read(encode(rows, 3, [fast] * 12))["state"], fast)
            self.assertEqual("ok", read(encode(rows, 3, [3] * 5 + [4] * 5 + [0, 1]))["state"])
            self.assertEqual("too_slow", self.reason(encode(rows, 3, [3] * 6 + [4] * 5 + [0])))

    def test_the_slow_limit_is_exact(self):
        rows = noise(10, 4, 3, seed=2)
        data = encode(rows, 3, [3, 4, 0, 1])
        with patch.object(png_pixels, "SLOW_LIMIT", 60):
            self.assertEqual("ok", read(data)["state"])
        with patch.object(png_pixels, "SLOW_LIMIT", 59):
            self.assertEqual("too_slow", self.reason(data))

    def test_a_build_without_a_four_byte_array_item_does_not_guess(self):
        with patch("png_pixels._code", return_value=None):
            self.assertEqual("no_array", self.reason(self.good()))

    def test_running_out_of_memory_is_a_refusal_and_not_a_crash(self):
        with patch("png_pixels._dominant", side_effect=MemoryError):
            self.assertEqual("too_large", self.reason(self.good()))


class NeverRaisesTests(unittest.TestCase):
    def test_a_valid_picture_with_any_byte_changed_still_answers(self):
        data = bytearray(encode(noise(8, 8, 3, seed=9), 3, [0, 1, 2, 3, 4, 0, 1, 2]))
        generator = random.Random(11)
        for _ in range(300):
            copy = bytearray(data)
            for _ in range(generator.randrange(1, 4)):
                copy[generator.randrange(len(copy))] = generator.randrange(256)
            found = read(bytes(copy))
            self.assertIn(found["state"], ("ok", "unchecked"))

    def test_a_valid_picture_cut_anywhere_still_answers(self):
        data = encode(noise(8, 8, 4, seed=4), 4, [4, 3, 2, 1, 0, 4, 3, 2])
        for length in range(len(data)):
            self.assertIn(read(data[:length])["state"], ("ok", "unchecked"))


class EarlyStopTests(unittest.TestCase):
    """The reading stops once the picture cannot be nearly one colour, and never before."""
    def unfiltered_rows(self, data, at_least):
        calls = []
        real = png_pixels._unfilter
        with patch("png_pixels._unfilter", side_effect=lambda *args: calls.append(1) or real(*args)):
            found = png_pixels.dominant_color(data, at_least)
        return found, len(calls)

    def test_a_busy_picture_stops_within_its_first_rows_and_has_no_colour_and_no_share(self):
        data = encode(noise(30, 40, 3, seed=1), 3)
        found, rows = self.unfiltered_rows(data, 0.99)
        self.assertEqual({"state": "ok", "complete": False, "width": 30, "height": 40, "pixels": 1200}, found)
        self.assertLess(rows, 3)  # 1200 pixels may have 14 that are not the most common; one row of noise has about 29
        found, rows = self.unfiltered_rows(data, 0)
        self.assertEqual((True, 40), (found["complete"], rows))

    def test_the_picture_is_read_to_the_end_when_the_share_asked_for_is_reached(self):
        found, rows = self.unfiltered_rows(encode(flat(10, 10, 3, (255, 255, 255), [(0, 0, (0, 0, 0))]), 3), 0.99)
        self.assertEqual((True, 10, 0.99, "#ffffff"), (found["complete"], rows, found["share"], found["color"]))
        found, rows = self.unfiltered_rows(encode(flat(10, 10, 3, (255, 255, 255), [(0, 0, (0, 0, 0)), (1, 0, (0, 0, 0))]), 3), 0.99)
        self.assertEqual((True, 10, 0.98), (found["complete"], rows, found["share"]))  # a few pixels under are still counted, not stopped

    def test_a_picture_that_reaches_the_share_is_never_stopped_and_one_that_is_stopped_never_reached_it(self):
        generator = random.Random(5)
        for case in range(60):
            width, height = generator.randrange(3, 40), generator.randrange(3, 40)
            colors = [(generator.randrange(256), generator.randrange(256), generator.randrange(256)) for _ in range(3)]
            lead = generator.choice(colors)
            odd = [(x, y, generator.choice(colors)) for x in range(width) for y in range(height)
                   if generator.random() < generator.choice((0, 0.005, 0.02, 0.1, 0.6))]
            data = encode(flat(width, height, 3, lead, odd), 3, [generator.randrange(5) for _ in range(height)])
            exact = read(data, 0)
            for at_least in (0, 0.3, 0.5, 0.9, 0.95, 0.99, 1):
                found = read(data, at_least)
                with self.subTest(case=case, at_least=at_least):
                    if found["complete"]:
                        self.assertEqual((exact["color"], exact["count"]), (found["color"], found["count"]))
                    else:
                        self.assertLess(exact["share"], at_least)
                    if exact["share"] >= at_least:
                        self.assertTrue(found["complete"])

    def test_a_picture_with_one_odd_row_on_top_is_still_found_when_the_rest_is_one_colour(self):
        rows = flat(100, 100, 3, (255, 255, 255))
        rows[0] = bytes([0, 0, 0] * 100)  # 1% of the picture in a different colour, and it comes first
        found = read(encode(rows, 3), 0.98)
        self.assertEqual((True, "#ffffff", 0.99), (found["complete"], found["color"], found["share"]))

    def test_the_bytes_of_the_slow_filters_are_spent_only_on_the_rows_that_were_read(self):
        data = encode(noise(10, 12, 3, seed=2), 3, [4] * 12)
        with patch.object(png_pixels, "SLOW_LIMIT", 60):
            self.assertEqual("ok", read(data, 0.99)["state"])      # stopped after the first row, 30 bytes
            self.assertEqual("too_slow", read(data, 0)["reason"])  # read to the end, 360 bytes

    def test_the_reading_stops_at_the_exact_number_of_odd_pixels_the_share_allows_plus_two(self):
        # 200 pixels at 0.99: one pixel more than 99% may differ, which is 2, and two more for rounding, so 4 may and 5 may not
        def first_row(odd):
            rows = flat(10, 20, 3, (255, 255, 255), [(x, 0, (0, 0, 0)) for x in range(odd)])
            return self.unfiltered_rows(encode(rows, 3), 0.99)
        found, rows = first_row(4)
        self.assertEqual((True, 20, 0.98), (found["complete"], rows, found["share"]))
        found, rows = first_row(5)
        self.assertEqual((False, 1), (found["complete"], rows))

    def test_scanlines_gives_up_on_too_much_slow_work_as_a_refusal(self):
        data = encode(noise(10, 12, 3, seed=2), 3, [4] * 12)
        self.assertEqual(12, len(scanlines(data)[3]))
        with patch.object(png_pixels, "SLOW_LIMIT", 60):
            self.assertEqual({"state": "unchecked", "reason": "too_slow"}, scanlines(data))

    def test_the_share_asked_for_is_a_number_from_0_to_1(self):
        data = encode(flat(4, 4, 3, (1, 2, 3)), 3)
        for bad in (-0.1, 1.1, 2, "0.5", None, True, [0.5]):
            with self.assertRaises(ValueError, msg=repr(bad)):
                png_pixels.dominant_color(data, bad)
        for good in (0, 1, 0.5, 0.99):
            self.assertEqual("ok", png_pixels.dominant_color(data, good)["state"], good)

    def test_the_most_common_colour_is_counted_over_rows_of_one_colour_and_rows_of_many(self):
        rows = [bytes([9, 9, 9] * 8)] * 6 + [bytes([1, 2, 3, 9, 9, 9, 9, 9, 9, 1, 2, 3, 9, 9, 9, 9, 9, 9, 9, 9, 9, 9, 9, 9])] * 2
        found = read(encode(rows, 3), 0.5)
        self.assertEqual(("#090909", 48 + 12), (found["color"], found["count"]))


class StreamTests(unittest.TestCase):
    def stream(self, size, pixels=4):
        header = chunk(b"IHDR", struct.pack(">IIBBBBB", pixels, pixels, 8, 2, 0, 0, 0))
        return PNG + header + chunk(b"IDAT", zlib.compress(b"\0" * size)) + chunk(b"IEND", b"")

    def test_a_stream_one_byte_longer_than_the_header_says_is_refused_though_it_ends(self):
        self.assertEqual("ok", read(self.stream(52))["state"])
        self.assertEqual("unreadable", read(self.stream(53))["reason"])
        self.assertEqual("unreadable", read(self.stream(51))["reason"])

    def test_the_unpacking_is_asked_for_one_byte_more_than_the_header_implies_and_no_more(self):
        asked = []
        real = zlib.decompressobj

        class Spy:
            def __init__(self):
                self.inner = real()

            def decompress(self, data, limit):
                asked.append(limit)
                return self.inner.decompress(data, limit)

            @property
            def eof(self):
                return self.inner.eof
        with patch("png_pixels.zlib.decompressobj", Spy):
            self.assertEqual("ok", read(self.stream(52))["state"])
        self.assertEqual([53], asked)


if __name__ == "__main__":
    unittest.main()
