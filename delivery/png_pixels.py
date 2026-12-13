"""Read the pixels of a PNG far enough to say how much of the picture is one colour. Standard library only.

This is the measuring half of the blank-picture check in `device_capture`: a launch screen or a white screen that was shot
before the app had drawn gives a picture that is almost all one colour, and a real screen does not. Nothing is judged here;
`dominant_color` counts colours and `device_capture` decides what share is too much.

What is read: 8-bit, not interlaced, RGB (colour type 2) or RGBA (colour type 6), the two a simulator's screenshot has. The
rest is not guessed: it comes back as `unchecked` with a reason. The filters 0 to 4 are undone as the PNG specification says
(W3C, PNG Specification Third Edition, Recommendation of 24 June 2025, sections on filtering: Sub, Up, Average and Paeth with
arithmetic modulo 256, and the pixel before the first one and the row above the first one counted as zero).

The rows are unpacked one at a time and counted as they come, and the reading stops as soon as the picture cannot reach the
share asked for: when the pixels read so far that are not the most common colour already outnumber what the whole picture may
have of them, no later pixel can make up the difference. A busy screen therefore stops within its first rows, and only a
picture that really is nearly one colour is read to the end, which is the picture whose rows are cheap (the Average and Paeth
filters, which run in Python one byte at a time, are what a busy screen needs).

The work is bounded, since the picture may be anything the system wrote: the picture size, the size the stream may unpack to
(it must be exactly the size the header implies, so a stream that is smaller or larger is refused instead of unpacked), and
the number of bytes that go through the byte-by-byte filters. A picture over a bound is `unchecked`, never slow and never an
error. `dominant_color` does not raise for any picture."""
import struct
import zlib
from array import array
from collections import Counter
from itertools import accumulate, repeat
from operator import and_

PNG = b"\x89PNG\r\n\x1a\n"
# 16 million pixels is four times an iPad Pro's screen; the raw size is then at most 64 MB.
PIXEL_LIMIT = 16_000_000
# Rows are undone one at a time in Python, so a picture one pixel wide and millions of rows tall would cost seconds within
# PIXEL_LIMIT. No store screenshot has a side longer than 7680 pixels (Google Play's tablet range), so twice that is kept.
ROW_LIMIT = 16_384
# Bytes that may go through the Average and Paeth filters, which run in Python one byte at a time (about a third of a
# microsecond each, measured on 2026-12-09). The largest simulator screen, an iPad Pro 13-inch at 2064x2752 with alpha, is
# 22.7 million bytes, so a picture that is Paeth all the way down still fits.
SLOW_LIMIT = 24_000_000
CHANNELS = {2: 3, 6: 4}


def too_many_pixels(width, height):
    """Whether a picture of this size is too big to be undone here: read from the header, before anything is inflated."""
    return width * height > PIXEL_LIMIT or max(width, height) > ROW_LIMIT


class _TooSlow(Exception):
    pass


def _code():
    """The type code of an array item that is exactly four bytes, or None when this build has none."""
    for code in ("I", "L"):
        if array(code).itemsize == 4:
            return code
    return None


def _unchecked(reason):
    return {"state": "unchecked", "reason": reason}


def _read(data):
    """(width, height, colour type, raw scanlines) or the reason this picture is not read."""
    if not isinstance(data, (bytes, bytearray)) or data[:8] != PNG:
        return _unchecked("not_png")
    offset, header, idat, ended = 8, None, [], False
    while offset + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        end = offset + 12 + length
        if end > len(data):
            return _unchecked("truncated")
        if offset == 8:
            if kind != b"IHDR" or length != 13:
                return _unchecked("not_png")
            header = struct.unpack_from(">IIBBBBB", data, offset + 8)
        elif kind == b"IDAT":
            idat.append(bytes(data[offset + 8:end - 4]))
        elif kind == b"IEND":
            ended = True
            break
        offset = end
    if header is None or not ended:
        return _unchecked("truncated")
    width, height, depth, color, compression, filtering, interlace = header
    if not width or not height or depth != 8 or color not in CHANNELS or compression or filtering:
        return _unchecked("unsupported_format")
    if interlace:
        return _unchecked("interlaced")
    if too_many_pixels(width, height):
        return _unchecked("too_large")
    expected = height * (width * CHANNELS[color] + 1)
    stream = zlib.decompressobj()
    try:
        raw = stream.decompress(b"".join(idat), expected + 1)
    except zlib.error:
        return _unchecked("unreadable")
    if len(raw) != expected or not stream.eof:
        return _unchecked("unreadable")
    return width, height, color, raw


def _adder(size):
    """A function adding two byte strings of `size` bytes byte by byte, modulo 256, with big-integer arithmetic: the low seven
    bits of every byte are added (no carry can leave a byte), and the top bits are added by exclusive or."""
    high = int.from_bytes(b"\x80" * size, "little")
    low = high ^ int.from_bytes(b"\xff" * size, "little")

    def add(first, second):
        x, y = int.from_bytes(first, "little"), int.from_bytes(second, "little")
        return (((x & low) + (y & low)) ^ ((x ^ y) & high)).to_bytes(size, "little")
    return add


def _paeth(left, above, upper_left):
    """The Paeth predictor, the spec's p = a + b - c with the nearest of a, b, c chosen in that order on a tie."""
    p = left + above - upper_left
    near_left, near_above, near_upper = abs(p - left), abs(p - above), abs(p - upper_left)
    if near_left <= near_above and near_left <= near_upper:
        return left
    return above if near_above <= near_upper else upper_left


def _unfilter(kind, line, above, step, add):
    """One scanline with its filter undone. `above` is the finished line before it (zeros for the first one)."""
    if kind == 0:
        return line
    if kind == 2:
        return add(line, above)
    size = len(line)
    out = bytearray(line)
    if kind == 1:
        for channel in range(step):
            out[channel::step] = bytes(map(and_, accumulate(line[channel::step]), repeat(255)))
        return bytes(out)
    if kind == 3:
        for i in range(min(step, size)):
            out[i] = (line[i] + (above[i] >> 1)) & 255
        for i in range(step, size):
            out[i] = (line[i] + ((out[i - step] + above[i]) >> 1)) & 255
        return bytes(out)
    for i in range(min(step, size)):
        out[i] = (line[i] + above[i]) & 255
    for i in range(step, size):
        left, up, upper_left = out[i - step], above[i], above[i - step]
        out[i] = (line[i] + _paeth(left, up, upper_left)) & 255
    return bytes(out)


def _cells(line, step, width, code):
    """One scanline as an array of four-byte pixels. A three-byte pixel gets a fourth byte of zero, the same for all."""
    if step == 4:
        return array(code, line)
    padded = bytearray(4 * width)
    for channel in range(3):
        padded[channel::4] = line[channel::3]
    return array(code, padded)


def _name(pixel, step, code):
    """`#rrggbb`, or `#rrggbbaa` when the picture has an alpha that is not fully opaque."""
    r, g, b = array(code, [pixel]).tobytes()[:3]
    text = f"#{r:02x}{g:02x}{b:02x}"
    if step == 4:
        alpha = array(code, [pixel]).tobytes()[3]
        if alpha != 255:
            text += f"{alpha:02x}"
    return text


def _open(data):
    """`(width, height, colour type, rows)` where `rows` yields the scanlines one at a time with their filters undone, or the
    unchecked answer when the picture is not read. Spending the bytes of the slow filters is done as the rows come."""
    read = _read(data)
    if isinstance(read, dict):
        return read
    width, height, color, raw = read
    step = CHANNELS[color]
    size = width * step
    stride = size + 1
    kinds = [raw[row * stride] for row in range(height)]
    if any(kind > 4 for kind in kinds):
        return _unchecked("unreadable")

    def rows():
        add, above, slow = _adder(size), bytes(size), 0
        for row in range(height):
            if kinds[row] in (3, 4):
                slow += size
                if slow > SLOW_LIMIT:
                    raise _TooSlow()
            above = _unfilter(kinds[row], raw[row * stride + 1:(row + 1) * stride], above, step, add)
            yield above
    return width, height, color, rows()


def scanlines(data):
    """`(width, height, colour type, [scanline, ...])` with every filter undone, each scanline the bytes of one row of pixels
    (three or four per pixel). The unchecked answer of `dominant_color` instead, when the picture is not read."""
    try:
        opened = _open(data)
        if isinstance(opened, dict):
            return opened
        width, height, color, rows = opened
        return width, height, color, list(rows)
    except _TooSlow:
        return _unchecked("too_slow")
    except MemoryError:
        return _unchecked("too_large")


def dominant_color(data, at_least):
    """The most common colour of a PNG and the share of the picture it covers, read as far as `at_least` (0 to 1) needs.

    `{"state": "ok", "complete": True, "width", "height", "pixels", "color", "count", "share"}` when the whole picture was
    read: `count` pixels have the colour named and `share` is `count / pixels`, exact. A picture whose share is `at_least`
    or more is always read to the end. `{"state": "ok", "complete": False, "width", "height", "pixels"}` when the reading
    stopped because the picture cannot reach `at_least`; it has no colour and no share. With `at_least` of 0 the whole
    picture is always read, which is also the slowest way. `{"state": "unchecked", "reason": ...}` when it was not read, with
    one of: not_png, truncated, unsupported_format, interlaced, too_large, unreadable, too_slow, no_array. This does not
    raise for any picture; it raises ValueError for an `at_least` outside 0 to 1."""
    if isinstance(at_least, bool) or not isinstance(at_least, (int, float)) or not 0 <= at_least <= 1:
        raise ValueError("at_least must be a number from 0 to 1")
    try:
        return _dominant(data, at_least)
    except _TooSlow:
        return _unchecked("too_slow")
    except MemoryError:
        return _unchecked("too_large")


def _dominant(data, at_least):
    code = _code()
    if code is None:
        return _unchecked("no_array")
    opened = _open(data)
    if isinstance(opened, dict):
        return opened
    width, height, color, rows = opened
    step, total = CHANNELS[color], width * height
    # What the pixels that are not the most common colour may add up to if the picture is to reach `at_least`, and two more,
    # so that rounding can never stop a picture that does reach it.
    allowed = int((1 - at_least) * total) + 2
    counts, seen = Counter(), 0
    for line in rows:
        cells = _cells(line, step, width, code)
        first = cells[0]
        if cells.count(first) == width:
            counts[first] += width
        else:
            counts.update(cells)
        seen += width
        if seen - max(counts.values()) > allowed:
            return {"state": "ok", "complete": False, "width": width, "height": height, "pixels": total}
    best, best_count = counts.most_common(1)[0]
    return {"state": "ok", "complete": True, "width": width, "height": height, "pixels": total,
            "color": _name(best, step, code), "count": best_count, "share": best_count / total}
