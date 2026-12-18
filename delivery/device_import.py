"""Put the pictures `device-capture shot` took into a registered release's store pack, once the person has looked at them.

Called without `reviewed`, this reads the capture folder and the pack and writes nothing. It says which picture would
become which file (listing folder, language, order), which picture is refused and why, and a value made from that plan.
Only the same call with `reviewed=<that value>` writes. The value is the hash of every source picture, of the file each
would be written as, and of the pack and release, so a picture, a pack or an answer that changed after the plan was
shown gives a different value and nothing is written.

What is written is a copy:
  - the capture folder is never changed, and a file already in the pack is never replaced (files are created exclusively);
  - the manifest is replaced as a whole, after its old content was kept beside it, and everything is undone when a step
    or the pack's own check (assets.inspect_images) does not accept what was written;
  - a size Apple's page (data/store-screenshot-sizes.json) does not list is refused, never rounded or resized;
  - the language folder of a capture is mapped to a store locale through data/store-locales.json, and a language that
    maps to none of the target's locales is refused unless the person names the locale (`locale_map`).

A Google Play release (platform android) takes the pictures of `device-capture shot --platform android` the same way, into
02_images/screenshots/google-play/<slot>/<locale>/. Google Play states ranges, not sizes
(data/store-play-screenshot-rules.json), and a pixel size cannot say which device type a picture is for, so the folder
(phone, tablet-7, tablet-10) is never taken from the size: the person names it (`slot`), and without it every picture is
refused with the folders whose range holds its size. The language goes to the Google Play code of the same table.

A folder written by `screenshot-compose render` (it holds compose-sheet.json) is taken only as its sheet says: every
picture must be listed, unchanged, with its record beside it, and each goes to the language it was drawn for and to the
pack folder named at drawing time (or the one `slot` names). The confirmation value then also covers the sheet, so one
value takes the whole sheet the person looked at (contact-sheet.html), and the manifest keeps each picture's record
(`composed`), from which `resume` says when the capture, the caption or the template changed afterwards.

With `replace_stale`, such a folder replaces those stale pictures instead of adding to them. A new picture replaces the
one in the pack drawn for the same language, folder, capture number and size, only when that one's record says an input
changed after the import (compose.input_changes); a picture whose inputs are unchanged, or can no longer be read, is not
touched, and a new picture with no stale counterpart is left out (`skipped`), not added. The old file is kept beside
itself as `<name>.<12 hex digits of its hash>.bak`, the way the manifest is kept, and never deleted; the new one takes
its name, its order and its place in the manifest. The value then also covers each old picture, and a failed step puts
the old files back as the import puts everything back.

The pictures themselves are not judged. Whether a picture shows the right screen, and nothing private, is for the person
to see: this module only reports the paths to look at.

A simulator picture, and an emulator's screencap, is RGBA with every pixel opaque, and the pack's check (like Apple's and
Google Play's pages) refuses any alpha channel. Such a picture is copied without its alpha channel, only when every pixel
is fully opaque; the colours are not recomputed (the filtered bytes of the colour channels are kept as they are, which is
valid because each PNG filter works within one channel). A picture with any transparent or translucent pixel is refused:
no background is made up."""
import hashlib
import json
import os
import re
import stat
import struct
import zlib
from pathlib import Path

import device_capture
import play_sizes
import png_pixels
import screenshot_sizes
import store_locales
from assets import MANIFEST, PNG, SLOTS, inspect_images, inspect_png

SHOT = re.compile(r"(\d{2})(?:-(?!no-alpha\.)[A-Za-z0-9_-]+)?\.png")  # the names device_capture writes, or the same with a description
NUMBER = re.compile(r"\d{1,2}")
FOLDER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")  # a language code is a folder name in the pack: nothing else is taken
SOURCE_LIMIT = device_capture.FILE_LIMIT
OUTPUT_LIMIT = 8 * 1024 * 1024  # what assets.inspect_images accepts for a screenshot
PER_SLOT = 10  # what assets.inspect_images accepts as the order of a screenshot


def slot_limit(platform, slot):
    """How many pictures one slot takes: Google Play's own counts (assets.PLAY_COUNTS) for Android, PER_SLOT otherwise."""
    if platform == "android":
        from assets import PLAY_COUNTS
        return PLAY_COUNTS.get(slot, (0, PER_SLOT))[1]
    return PER_SLOT
SCREENSHOTS = "02_images/screenshots/apple"
APPLE_SLOTS = sorted(set(SLOTS["ios"].values()))
# Launch Tower's own convention for the two iPhone folders (not a value from Apple): `iphone` holds the Dynamic Island large
# display sizes and `iphone-medium` the medium ones, as in templates/delivery-profile.example.json. A size that no
# Dynamic Island entry lists is not placed by guessing: the person names the folder with `slot`.
SLOT_OF_CLASS = {"APPLE-SHOT-IPHONE-DYNAMIC-ISLAND-LARGE": "iphone",
                 "APPLE-SHOT-IPHONE-DYNAMIC-ISLAND-MEDIUM": "iphone-medium"}
PLAY_SCREENSHOTS = "02_images/screenshots/google-play"
# The pack's Google Play screenshot folders (assets.SLOTS["android"]; the feature graphic and the icon are not screenshots),
# each with the range of data/store-play-screenshot-rules.json it is held to. The two tablet folders share one range.
PLAY_RANGE = {"phone": "phone", "tablet-7": "tablet", "tablet-10": "tablet"}
PLAY_SLOTS = list(PLAY_RANGE)
FOLDERS = {"ios": SCREENSHOTS, "android": PLAY_SCREENSHOTS}
SLOT_CHOICES = {"ios": APPLE_SLOTS, "android": PLAY_SLOTS}
# The pack's feature graphic folder, taken only from a `screenshot-compose feature` sheet: one picture per language.
FEATURE_SLOT = "feature"
FEATURE_SIZE = (1024, 500)
ALPHA_NOTE = {
    "ios": "シミュレータの画像は、全画素が不透明なアルファチャンネルを持っています。Appleは画像にアルファチャンネルや透明を"
           "含められないとしているため、色はそのままでアルファだけを外した複製をパックに置きます（元の撮影画像は変えません）。",
    "android": "Android端末の画面（screencap）の画像は、アルファチャンネル付き（RGBA）で、そのままではGoogle Playに出せません"
               "（Google Playは24ビットPNG（アルファなし）かJPEGを求めます）。全画素が不透明なので、色はそのままでアルファだけを外した"
               "複製をパックに置きます（元の撮影画像は変えません）。",
}
STALE_NOTE = {
    "ios": "寸法の資料の確認から日数がたっています。公式ページ（Screenshot specifications）で、この寸法が今も載っているか確かめてください。",
    "android": "Google Playの画像サイズの資料の確認から日数がたっています。公式ページ（Play Console ヘルプの Add preview assets to "
               "showcase your app）で、範囲が今も同じか確かめてください。",
}
KEEP_CHUNKS = (b"iCCP", b"sRGB", b"gAMA", b"cHRM")  # how the colours are meant to look; kept when the alpha is dropped
IGNORED_SHOWN = 10
LOOK = ("各画像を自分で開いて、撮りたい画面か・起動画面や空白でないか・個人情報や仮のデータが写っていないかを確かめてください。"
        "この機能は画像の中身を判定していません。確かめたら、同じコマンドに --reviewed <値> を付けて取り込みます。")
LOOK_REPLACED = "差し替えで外す古い画像（replaces）も開いて、入れ替えてよいかを確かめてください。"
SKIP_CURRENT = "素材パックの同じ言語・枠・番号・寸法の画像は、元（撮影画像・キャプション・テンプレートなど）が変わっていないため、差し替えません。"
SKIP_UNKNOWN = "素材パックの同じ言語・枠・番号・寸法の画像は、元が見つからず変わったかを確かめられないため、差し替えません。"
SKIP_NONE = ("差し替える古い画像が、素材パックの同じ言語・枠・番号・寸法にありません。新しく足すときは、--replace-stale を付けずに"
             "取り込んでください。")
REPLACE_NOTE = ("差し替えでは、古い画像を同じフォルダに「<名前>.<ハッシュ12桁>.bak」として残し（削除しません）、新しい画像を同じ名前・"
                "同じ順番で置き、画像マニフェストの項目も同じ位置で入れ替えます。元が変わっていない画像には触れません。")


def png_chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def chunks(data):
    """(kind, body) of every chunk of a PNG that assets.inspect_png already accepted."""
    offset = 8
    while offset + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, offset)
        yield kind, data[offset + 8:offset + 8 + length]
        offset += 12 + length


def unfilter_line(kind, line, prior):
    """One scanline of a one-byte-per-pixel channel, unfiltered with the PNG filter `kind` (0 to 4)."""
    count = len(line)
    if kind == 0:
        return bytes(line)
    out = bytearray(count)
    if kind == 1:
        left = 0
        for index in range(count):
            left = (line[index] + left) & 255
            out[index] = left
    elif kind == 2:
        for index in range(count):
            out[index] = (line[index] + prior[index]) & 255
    elif kind == 3:
        left = 0
        for index in range(count):
            left = (line[index] + ((left + prior[index]) >> 1)) & 255
            out[index] = left
    elif kind == 4:
        left = corner = 0
        for index in range(count):
            above = prior[index]
            guess = left + above - corner
            to_left, to_above, to_corner = abs(guess - left), abs(guess - above), abs(guess - corner)
            predicted = left if to_left <= to_above and to_left <= to_corner else above if to_above <= to_corner else corner
            left = (line[index] + predicted) & 255
            out[index] = left
            corner = above
    else:
        raise ValueError("PNGのフィルタの種類が不正です")
    return bytes(out)


def check_opaque(raw, width, height):
    """Raise unless the alpha byte of every pixel is 255. The alpha channel is unfiltered on its own: a PNG filter reads
    only the same channel of the neighbouring pixels."""
    stride = 1 + 4 * width
    opaque = b"\xff" * width
    prior = bytes(width)
    for y in range(height):
        row = raw[y * stride:(y + 1) * stride]
        line = unfilter_line(row[0], row[4::4], prior)
        if line != opaque:
            raise ValueError("透明または半透明の画素があります。アルファチャンネルは外せません（背景は作りません）。透過のない画像で撮り直してください。")
        prior = line


def strip_alpha(data):
    """(PNG bytes, whether the alpha channel was dropped). An RGB picture comes back as it is. An RGBA picture whose every
    pixel is opaque comes back as an RGB picture with the same pixels. Anything else raises ValueError with the reason."""
    try:
        width, height, color, alpha = inspect_png(data)
        header = next(body for kind, body in chunks(data) if kind == b"IHDR")
    except (ValueError, StopIteration):
        raise ValueError("PNGとして読めません。") from None
    depth, method, filtering, interlace = struct.unpack(">8xBxBBB", header)
    if depth != 8 or method or filtering or interlace:
        raise ValueError("8ビットで、インターレースのないPNGだけ取り込めます。")
    if color == 2 and not alpha:
        return data, False
    if color == 2:
        raise ValueError("透明色の指定（tRNS）があります。透過のない画像にしてください。")
    if color != 6:
        raise ValueError("RGB（アルファなし）またはRGBAのPNGだけ取り込めます。")
    # The header's size is checked before inflating: a small file can name a size whose pixels would take gigabytes.
    if png_pixels.too_many_pixels(width, height):
        raise ValueError(f"画素が多すぎるため（{width}x{height}）、アルファを外せません。"
                         f"{png_pixels.PIXEL_LIMIT:,}画素まで、1辺{png_pixels.ROW_LIMIT:,}画素までの画像だけ扱います。")
    expected = height * (1 + 4 * width)
    inflater = zlib.decompressobj()
    try:
        raw = inflater.decompress(b"".join(body for kind, body in chunks(data) if kind == b"IDAT"), expected + 1)
    except zlib.error:
        raise ValueError("PNGの画素のデータを展開できません。") from None
    if len(raw) != expected or not inflater.eof or inflater.unused_data or inflater.unconsumed_tail:
        raise ValueError("PNGの画素のデータの大きさが、ヘッダーの寸法と合いません。")
    check_opaque(raw, width, height)
    stride, row_length = 1 + 4 * width, 1 + 3 * width
    body = bytearray(height * row_length)
    for y in range(height):
        row = raw[y * stride:(y + 1) * stride]
        start = y * row_length
        body[start] = row[0]
        end = start + row_length
        body[start + 1:end:3] = row[1::4]
        body[start + 2:end:3] = row[2::4]
        body[start + 3:end:3] = row[3::4]
    packed = zlib.compress(bytes(body), 9)
    kept, seen = [], set()
    for kind, content in chunks(data):
        if kind == b"IDAT":
            break
        if kind in KEEP_CHUNKS and kind not in seen:
            seen.add(kind)
            kept.append(png_chunk(kind, content))
    result = (PNG + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + b"".join(kept)
              + png_chunk(b"IDAT", packed) + png_chunk(b"IEND", b""))
    if inspect_png(result) != (width, height, 2, False) or zlib.decompress(packed) != bytes(body):
        raise ValueError("アルファを外した画像を検算できませんでした。")
    return result, True


def read_source(path):
    """The bytes of a regular file, never through a link and never more than the size limit."""
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise ValueError("ファイルを開けません（リンクや権限を確認してください）。") from None
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("通常のファイルではありません。")
        if info.st_size > SOURCE_LIMIT:
            raise ValueError("ファイルが大きすぎます。")
        with os.fdopen(descriptor, "rb") as handle:
            descriptor = None
            return handle.read(SOURCE_LIMIT + 1)
    finally:
        if descriptor is not None:
            os.close(descriptor)


def parse_map(entries):
    """`fr=fr-FR` -> {"fr": "fr-FR"}: the language folder name (as device-capture writes it) and the locale it is for."""
    result = {}
    for entry in entries or []:
        name, sign, code = str(entry).partition("=")
        language = device_capture.canonical_language(name.strip())
        if not sign or language is None or not code.strip():
            raise ValueError("--locale-map は「言語フォルダ名=言語コード」（例 fr=fr-FR）の形で指定してください。")
        if language in result:
            raise ValueError(f"--locale-map に「{language}」が重複しています。")
        result[language] = code.strip()
    return result


def parse_pick(values):
    if values is None:
        return None
    numbers = []
    for value in values:
        if not NUMBER.fullmatch(str(value)) or not 1 <= int(value) <= device_capture.MAX_SHOTS:
            raise ValueError("--pick は、撮影した画像の番号（01・2 など）で指定してください。")
        number = f"{int(value):02d}"
        if number not in numbers:
            numbers.append(number)
    return numbers


def store_code(text, locales, table, platform="ios"):
    """The store's code (App Store, or Google Play for android) a typed language stands for, when the target has it as a
    listing language."""
    if text in locales:
        return text if FOLDER_NAME.fullmatch(text) else None
    kept = store_locales.canonical(text, table)
    code = store_locales.code_for(kept, platform, table) if kept else None
    return code if code in locales and FOLDER_NAME.fullmatch(code) else None


def capture_folder(source):
    path = Path(source).expanduser()
    if path.is_symlink():
        raise ValueError("--from にリンクは指定できません。")
    root = path.resolve()
    if not root.is_dir():
        raise ValueError("--from は、撮影した画像のフォルダ（device-capture shot の --out）にしてください。")
    return root


def discover(root):
    """({language folder name or None: {number: path}}, ignored). A capture folder holds either the pictures themselves
    or one folder per language, never both."""
    def scan(folder):
        pictures, ignored = {}, []
        with os.scandir(folder) as entries:
            for entry in sorted(entries, key=lambda item: item.name):
                match = SHOT.fullmatch(entry.name)
                if match and entry.is_file(follow_symlinks=False):
                    if match[1] in pictures:
                        raise ValueError(f"撮影フォルダに、番号 {match[1]} の画像が2つあります（{pictures[match[1]].name}、{entry.name}）。"
                                         "どちらを使うか決めて、1つにしてください。")
                    pictures[match[1]] = Path(entry.path)
                else:
                    ignored.append(entry.name)
        return pictures, ignored

    flat, others = scan(root)
    groups, ignored = {}, []
    for name in others:
        inner = root / name
        if device_capture.canonical_language(name) == name and inner.is_dir() and not inner.is_symlink():
            pictures, inside = scan(inner)
            if pictures:
                groups[name] = pictures
            else:
                ignored.append(f"{name}/")
            ignored.extend(f"{name}/{item}" for item in inside)
        else:
            ignored.append(name)
    if flat and groups:
        raise ValueError("撮影フォルダに、画像（NN.png）と言語フォルダの両方があります。どちらか一方にしてください。")
    if flat:
        groups = {None: flat}
    if not groups:
        raise ValueError("撮影フォルダに、取り込める画像（01.png のような名前のPNG）がありません。")
    return groups, ignored


def assign_locales(groups, locale, locale_map, locales, table, platform="ios"):
    """{group: store locale}. Nothing is guessed: a language that no table entry ties to one of the target's locales is
    refused and the person names the locale."""
    shown = "、".join(locales)
    if list(groups) == [None]:
        if locale_map:
            raise ValueError("撮影フォルダに言語フォルダがないため、--locale-map は使えません。--locale を指定してください。")
        if locale is None:
            raise ValueError(f"撮影フォルダに言語フォルダがないため、どの言語の画像かを --locale で指定してください（対象の言語: {shown}）。")
        code = store_code(locale, locales, table, platform)
        if code is None:
            raise ValueError(f"--locale「{locale}」は、この対象版の言語ではありません（対象の言語: {shown}）。")
        return {None: code}
    if locale is not None:
        raise ValueError("撮影フォルダが言語フォルダに分かれているため、--locale は使えません。--locale-map で言語ごとに指定してください。")
    unknown = sorted(set(locale_map) - set(groups))
    if unknown:
        raise ValueError(f"--locale-map の「{'」「'.join(unknown)}」は、撮影フォルダにある言語フォルダではありません。")
    result = {}
    for name in sorted(groups):
        code = store_code(locale_map.get(name, name), locales, table, platform)
        if code is None:
            raise ValueError(
                f"言語フォルダ「{name}」を、この対象版のどの言語にするかを決められません（対象の言語: {shown}）。"
                f"推測しません。--locale-map {name}=<言語コード> で指定してください。")
        result[name] = code
    shared = {}
    for name, code in result.items():
        shared.setdefault(code, []).append(name)
    for code, names in sorted(shared.items()):
        if len(names) > 1:
            raise ValueError(f"言語フォルダ「{'」「'.join(names)}」が、どれも「{code}」になります。どちらか一方だけを取り込んでください。")
    return result


def unlisted(width, height, classes, kinds):
    others = [item for item in screenshot_sizes.classify(width, height, None, classes) if item["kind"] not in kinds]
    near = [entry for kind in kinds for entry in screenshot_sizes.nearest(width, height, kind, classes, limit=1)]
    label = "・".join(screenshot_sizes.DEVICE_LABEL[kind] for kind in kinds)
    why = (f"この寸法は「{others[0]['title']}」のもので、{label}の寸法ではありません。" if others
           else "Appleの公式ページに、この寸法はありません。")
    hint = ("近い公式サイズ: " + "、".join(f"{w}×{h}（{title}）" for w, h, title in near) + "。") if near else ""
    return (f"{width}×{height} は、Appleの{label}の画面サイズとして取り込めません。{why}{hint}"
            "推測で当てはめず、別の機種のシミュレータで撮り直してください。")


def decide_slot(width, height, forced, classes):
    """(slot, the device sizes that list this size for it). Raises ValueError when no folder can be named."""
    if forced is not None:
        kind = screenshot_sizes.SLOT_KIND[forced]
        matches = screenshot_sizes.classify(width, height, kind, classes)
        if not matches:
            raise ValueError(unlisted(width, height, classes, (kind,)))
        return forced, matches
    matches = [item for item in screenshot_sizes.classify(width, height, None, classes) if item["kind"] in ("iphone", "ipad")]
    if not matches:
        raise ValueError(unlisted(width, height, classes, ("iphone", "ipad")))
    slots = {"ipad" if item["kind"] == "ipad" else SLOT_OF_CLASS.get(item["id"]) for item in matches}
    if len(slots) == 1 and None not in slots:
        return slots.pop(), matches
    raise ValueError(f"{width}×{height} は「{matches[0]['title']}」の寸法ですが、どの枠（{' / '.join(APPLE_SLOTS)}）に入れるかを寸法から決められません。"
                     "--slot で枠を指定してください。")


class SlotChoice(ValueError):
    """A picture whose folder the person has to name. `candidates` are the folders whose range holds its pixel size."""
    def __init__(self, message, candidates):
        super().__init__(message)
        self.candidates = candidates


def decide_play_slot(width, height, forced, rules):
    """(slot, the Google Play range that holds this size for it). The folder is never taken from the pixel size, which
    cannot say whether a picture is of a phone or a tablet: without `forced` a size inside a range is refused with the
    folders that range is for (SlotChoice), and a size inside none is refused with what keeps it out."""
    if forced is not None:
        rule = rules.get(PLAY_RANGE[forced])
        if rule is None:
            raise ValueError(f"Google Playの「{forced}」の寸法の資料が未確認です。寸法を確かめられないため、取り込みません。")
        missing = play_sizes.shortfalls(width, height, rule)
        if missing:
            raise ValueError(f"{width}×{height} は、Google Playの「{rule['title']}」の範囲に入りません（{'、'.join(missing)}）。"
                             "推測で当てはめず、拡大・切り抜きもしません。その種類の端末（画面）で撮り直してください。")
        return forced, rule
    ranges = [rules[kind] for kind in play_sizes.RANGE_KINDS if kind in rules]
    inside = [rule for rule in ranges if not play_sizes.shortfalls(width, height, rule)]
    if not inside:
        reasons = "；".join(f"{rule['title']}の範囲には、{'、'.join(play_sizes.shortfalls(width, height, rule))}"
                           for rule in ranges)
        raise ValueError(f"{width}×{height} は、Google Playの画面サイズの範囲に入っていません。{reasons}。"
                         "推測で当てはめず、拡大・切り抜きもしません。別の端末（画面）で撮り直してください。")
    kinds = {rule["kind"] for rule in inside}
    candidates = [slot for slot in PLAY_SLOTS if PLAY_RANGE[slot] in kinds]
    names = "と".join(f"「{rule['title']}」" for rule in inside)
    raise SlotChoice(f"{width}×{height} は、Google Playの{names}の範囲に入ります。どの種類の端末の画像かは画素数からは決められないため、"
                     f"枠を推測しません。画像を見て、--slot {' / '.join(candidates)} のどれかを指定してください。", candidates)


def build_item(path, forced, sizes, platform="ios"):
    """What would be written for one capture, or ValueError(reason). Reading and checking only. `sizes` is Apple's size
    list for ios and Google Play's ranges for android."""
    data = read_source(path)
    try:
        width, height, _, _ = inspect_png(data)
    except ValueError:
        raise ValueError("PNGとして読めません。") from None
    if platform == "android" and forced == FEATURE_SLOT:
        # Only a `screenshot-compose feature` sheet names this folder; the size is the pack check's own (assets.py).
        if (width, height) != FEATURE_SIZE:
            raise ValueError(f"フィーチャーグラフィックは {FEATURE_SIZE[0]}×{FEATURE_SIZE[1]} にしてください（{width}×{height}）。")
        slot, title, stale = FEATURE_SLOT, "フィーチャーグラフィック", False
    elif platform == "android":
        slot, rule = decide_play_slot(width, height, forced, sizes)
        title, stale = rule["title"], rule["stale"]
    else:
        slot, matches = decide_slot(width, height, forced, sizes)
        title, stale = matches[0]["title"], matches[0]["stale"]
    output, removed = strip_alpha(data)
    if len(output) > OUTPUT_LIMIT:
        raise ValueError("画像が8 MiBを超えます（素材パックの検査の上限）。")
    return {"slot": slot, "width": width, "height": height, "title": title, "stale": stale,
            "alpha": "removed" if removed else "none", "source_sha256": hashlib.sha256(data).hexdigest(),
            "sha256": hashlib.sha256(output).hexdigest(), "bytes": len(output), "data": output}


def read_manifest(root):
    """(manifest object, its bytes or None). A manifest that cannot be read is refused: it is never overwritten."""
    folder, path = root / "07_submission", root / MANIFEST
    if folder.is_symlink() or path.is_symlink():
        raise ValueError("素材パックの 07_submission または画像マニフェストがリンクです。リンクの先には書き込みません。")
    if not path.exists():
        return {"images": []}, None
    try:
        raw = path.read_bytes()
        manifest = json.loads(raw)
        if not isinstance(manifest, dict) or not isinstance(manifest.get("images"), list):
            raise ValueError()
    except (OSError, ValueError):
        raise ValueError("画像マニフェストを読み込めません。上書きしないので、先に直してください。") from None
    return manifest, raw


def check_destination(root, base, slot, locale):
    current = root
    for part in (*base.split("/"), slot, locale):
        current = current / part
        if current.is_symlink():
            raise ValueError(f"素材パックの中の「{part}」がリンクです。リンクの先には書き込みません。")
        if current.exists() and not current.is_dir():
            raise ValueError(f"素材パックの中の「{part}」がフォルダではありません。")


def composed_number(record, slot):
    """The capture number a composed picture of the pack was drawn from: the caption's number, else the capture's file
    name. A feature graphic has one number of its own. None when the record says neither."""
    if slot == FEATURE_SLOT:
        from compose_feature import NUMBER
        return NUMBER
    captions = record.get("captions")
    if isinstance(captions, dict) and isinstance(captions.get("number"), str) and SHOT.fullmatch(captions["number"] + ".png"):
        return captions["number"]
    source = record.get("source")
    match = SHOT.fullmatch(Path(str(source.get("path", ""))).name) if isinstance(source, dict) else None
    return match[1] if match else None


def composed_in_pack(manifest, platform):
    """{(locale, slot, number, width, height): [{index, state, changed}]} for the pictures of the manifest that
    `screenshot-compose` drew, with state `stale` (an input changed after the import), `unknown` (an input can no longer be
    read) or `current`. The size is part of the key: one folder can hold the same capture at several sizes."""
    import compose
    base = FOLDERS[platform] + "/"
    found = {}
    for index, entry in enumerate(manifest["images"]):
        if not isinstance(entry, dict) or not isinstance(entry.get("composed"), dict) or not isinstance(entry.get("file"), str):
            continue
        parts = entry["file"][len(base):].split("/") if entry["file"].startswith(base) else []
        if len(parts) != 3:
            continue
        slot, locale = parts[0], entry.get("locale", parts[1])
        number = composed_number(entry["composed"], slot)
        if number is None:
            continue
        changed, missing = compose.input_changes(entry["composed"])
        state = "stale" if changed else "unknown" if missing else "current"
        key = (locale, slot, number, entry.get("width"), entry.get("height"))
        found.setdefault(key, []).append({"index": index, "state": state, "changed": changed})
    return found


def backup_name(path, data):
    """The name an old file is kept under beside itself, as the manifest is: `<name>.<12 hex digits of its hash>.bak`."""
    return f"{path.name}.{hashlib.sha256(data).hexdigest()[:12]}.bak"


def old_picture(root, entry, found, existing):
    """What replacing one stale picture of the pack takes: its bytes (as the manifest records them and the pack's check
    accepts them), its order and the name it is kept under. Raises ValueError(reason) when it cannot be set aside."""
    relative = entry["file"]
    path = root / relative
    accepted = {image["path"]: image for image in existing}.get(str(path.resolve()))
    if accepted is None or accepted["sha256"] != entry.get("sha256"):
        raise ValueError(f"差し替える古い画像 {relative} が、画像マニフェストの記録と合いません（ないか、変わっています）。"
                         "手で確かめてください。")
    data = read_source(path)
    if hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise ValueError(f"差し替える古い画像 {relative} が、画像マニフェストの記録と合いません。")
    backup = path.with_name(backup_name(path, data))
    if os.path.lexists(backup) and (backup.is_symlink() or not backup.is_file() or backup.read_bytes() != data):
        raise ValueError(f"退避先の {backup.name} に、別の内容のファイルかリンクがあります。上書きしないので、先に確かめてください。")
    return {"index": found["index"], "file": relative, "sha256": entry["sha256"], "order": accepted["order"],
            "changed": found["changed"], "backup": backup.name, "data": data}


def confirmation(release_id, root, items, sheet=None):
    body = {"release": release_id, "pack": str(root),
            "items": [[item["source_sha256"], item["slot"], item["locale"], item["order"], item["file"], item["sha256"],
                       *([item["replaces"]["sha256"]] if item.get("replaces") else [])]
                      for item in items]}
    if sheet is not None:
        body["sheet"] = sheet
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def prepare(release_id, pack, platform, locales, slots, source, locale, locale_map, slot, pick, replace_stale=False):
    """The whole plan, with the bytes each file would have. Nothing is written."""
    if platform not in FOLDERS:
        raise ValueError("取り込めるのは、iOSとAndroid（Google Play）の対象版だけです（iOSシミュレータとAndroid端末で撮った画像のため）。")
    if not pack:
        raise ValueError("この対象版には素材パックが登録されていません。先に素材パックを登録してください。")
    choices = SLOT_CHOICES[platform]
    if slot is not None and slot not in choices:
        raise ValueError(f"--slot は {' / '.join(choices)} のどれかにしてください。")
    root = Path(pack).resolve()
    if not root.is_dir():
        raise ValueError("素材パックのフォルダが見つかりません。")
    table = store_locales.table()
    if table is None:
        raise ValueError("言語の資料（data/store-locales.json）を読み込めません。画像を言語に割り当てられないため、取り込みません。")
    sizes, problem = play_sizes.load_rules() if platform == "android" else screenshot_sizes.size_classes()
    if problem:
        raise ValueError(problem + "寸法を確かめられないため、取り込みません。")
    base = FOLDERS[platform]
    capture = capture_folder(source)
    if root == capture or root in capture.parents or capture in root.parents:
        raise ValueError("撮影フォルダと素材パックは、別のフォルダにしてください（一方が他方の中にあります）。")
    wanted = parse_pick(pick)
    sheet = None
    if (capture / "compose-sheet.json").exists() or (capture / "compose-sheet.json").is_symlink():
        import compose
        if locale is not None or locale_map:
            raise ValueError("加工した画像のフォルダでは、言語は加工したときの記録で決まります。--locale と --locale-map は付けないでください。")
        sheet = compose.read_sheet(capture, release_id, platform)
        ignored = sheet["ignored"]
        candidates = []
        for entry in sorted(sheet["items"], key=lambda entry: (locales.index(entry["locale"]) if entry["locale"] in locales
                                                               else len(locales), entry["locale"], entry["slot"] or "",
                                                               entry["width"], entry["height"], entry["number"])):
            if wanted is not None and entry["number"] not in wanted:
                continue
            reason = None
            if entry["locale"] not in locales:
                reason = f"言語「{entry['locale']}」は、この対象版の言語ではありません。"
            elif entry["slot"] is not None and slot is not None and entry["slot"] != slot:
                reason = f"加工したときの枠「{entry['slot']}」と --slot {slot} が違います。"
            candidates.append((entry["path"], entry["number"], entry["file"], entry["locale"],
                               entry["slot"] if entry["slot"] is not None else slot, entry["composed"], reason))
        if wanted is not None:
            numbers = {entry["number"] for entry in sheet["items"]}
            for number in wanted:
                if number not in numbers:
                    candidates.append((None, number, None, None, slot, None, "この番号の画像が加工の記録にありません。"))
    else:
        if replace_stale:
            raise ValueError("--replace-stale は、screenshot-compose で加工したフォルダ（compose-sheet.json のあるもの）にだけ使えます。"
                             "差し替えは、加工の記録で古い画像と新しい画像を結び付けて行うためです。")
        groups, ignored = discover(capture)
        mapping = assign_locales(groups, locale, parse_map(locale_map), locales, table, platform)
        candidates = []
        for name in sorted(groups, key=lambda group: (locales.index(mapping[group]), group or "")):
            pictures = groups[name]
            for number in wanted if wanted is not None else sorted(pictures):
                path = pictures.get(number)
                candidates.append((path, number, name, mapping[name], slot, None,
                                   None if path is not None else "この番号の画像がありません。"))
    manifest, previous = read_manifest(root)
    existing, _ = inspect_images(root, platform, locales, locales[0], slots)
    taken = {(image["locale"], image["slot"], image["order"]) for image in existing}
    present = {(image["locale"], image["slot"], image["sha256"]): (image["order"], "素材パックの") for image in existing}
    listed = {entry.get("file") for entry in manifest["images"] if isinstance(entry, dict)}
    in_pack = composed_in_pack(manifest, platform) if sheet is not None else {}
    refused, items, notes, skipped, replaced, hinted = [], [], [], [], set(), False
    for path, number, name, code, forced, composed, reason in candidates:
        if reason is not None:
            where = path if path is not None else (capture / name if name else capture) / f"{number}.png"
            refused.append({"source": str(where), "reason": reason})
            continue
        try:
            item = build_item(path, forced, sizes, platform)
        except ValueError as exc:
            refused.append({"source": str(path), "reason": str(exc),
                            **({"candidates": exc.candidates} if isinstance(exc, SlotChoice) else {})})
            continue
        found = in_pack.get((code, item["slot"], number, item["width"], item["height"]), [])
        old = None
        if replace_stale:
            if len(found) > 1:
                refused.append({"source": str(path), "reason": f"素材パックに、{code} / {item['slot']} の {number} 番から加工した"
                                                               f"{item['width']}×{item['height']}の画像が{len(found)}枚あり、どれを"
                                                               "差し替えるか決められません。手で確かめてください。"})
                continue
            if not found or found[0]["state"] != "stale":
                skipped.append({"source": str(path), "number": number, "locale": code, "slot": item["slot"],
                                "reason": SKIP_NONE if not found else SKIP_CURRENT if found[0]["state"] == "current" else SKIP_UNKNOWN})
                continue
            try:
                old = old_picture(root, manifest["images"][found[0]["index"]], found[0], existing)
            except ValueError as exc:
                refused.append({"source": str(path), "reason": str(exc)})
                continue
        elif any(entry["state"] == "stale" for entry in found):
            hinted = True
        if (code, item["slot"], item["sha256"]) in present and not (
                old is not None and present[(code, item["slot"], item["sha256"])] == (old["order"], "素材パックの")):
            number_before, where = present[(code, item["slot"], item["sha256"])]
            refused.append({"source": str(path), "reason": f"同じ画像が、すでに{where} {code} / {item['slot']} の"
                                                           f"{number_before}枚目にあります。"})
            continue
        if old is not None:
            replaced.add(old["index"])
            present[(code, item["slot"], item["sha256"])] = (old["order"], "この取り込みの")
            items.append({**item, "source": str(path), "number": number, "language": code, "locale": code,
                          "order": old["order"], "file": old["file"], "composed": composed, "replaces": old})
            continue
        # Google Play's own counts (assets.PLAY_COUNTS) give the feature graphic folder one picture per language.
        limit = slot_limit(platform, item["slot"])
        for order in range(1, limit + 1):
            relative = f"{base}/{item['slot']}/{code}/shot-{order:02d}.png"
            if (code, item["slot"], order) not in taken and relative not in listed and not os.path.lexists(root / relative):
                break
        else:
            refused.append({"source": str(path), "reason": f"{code} / {item['slot']} の掲載画像が、すでに{limit}枚あります"
                                                           + ("（Google Playの上限）。" if platform == "android" else "。")
                                                           + ("フィーチャーグラフィックは言語ごとに1枚です。名前・キャッチコピー・アイコン・"
                                                              "テンプレートを変えて作り直したときは、--replace-stale を付けて差し替えてください。"
                                                              if item["slot"] == FEATURE_SLOT else "")})
            continue
        taken.add((code, item["slot"], order))
        present[(code, item["slot"], item["sha256"])] = (order, "この取り込みの")
        items.append({**item, "source": str(path), "number": number, "language": name if composed is None else code,
                      "locale": code, "order": order, "file": relative, **({"composed": composed} if composed else {})})
    for item in items:
        check_destination(root, base, item["slot"], item["locale"])
    if any("candidates" in entry for entry in refused):
        notes.append("Google Playの枠（phone・tablet-7・tablet-10）は、寸法からは決めません（画素数では、スマートフォンとタブレットの"
                     "どちらの画像かが分からないため）。画像を見て --slot で指定してください。1回の取り込みでは、全部の画像が同じ枠に入ります。")
    if any(item["alpha"] == "removed" for item in items):
        notes.append(ALPHA_NOTE[platform])
    if any(item["stale"] for item in items):
        notes.append(STALE_NOTE[platform])
    if platform == "android":
        # assets.inspect_images expects at least 2 phone pictures when the target names no count, and 0 tablet pictures.
        outside = sorted({item["slot"] for item in items if item["slot"] not in ("phone", FEATURE_SLOT)} - set(slots))
        if outside:
            notes.append(f"{' / '.join(outside)} は、この対象版の slots（枚数の予定）にありません。取り込みは出来ますが、素材パックの検査は"
                         "予定0枚として数えるため、枚数の問題として報告します。出すときは、対象版の slots に枚数を登録してください。")
    else:
        outside = sorted({item["slot"] for item in items} - set(slots))
        if outside:
            notes.append(f"{' / '.join(outside)} は、この対象版の slots（枚数の予定）にありません。取り込みは出来ますが、枚数の検査の対象になりません。")
    if ignored:
        shown = "、".join(ignored[:IGNORED_SHOWN]) + (f" ほか{len(ignored) - IGNORED_SHOWN}件" if len(ignored) > IGNORED_SHOWN else "")
        notes.append(f"取り込み対象ではないため、読まなかったもの: {shown}")
    if wanted is None and any("candidates" not in entry for entry in refused):
        notes.append("取り込めない画像があります。--pick で取り込む画像の番号を選ぶか、撮り直してください。")
    if sheet is not None:
        notes.append("加工した画像は、加工の記録（compose-sheet.json と各画像の .compose.json）のとおりに取り込みます。"
                     "画像マニフェストには、各画像を何から作ったか（撮影画像・キャプション・テンプレートのハッシュ）を残します。")
    if hinted:
        notes.append("素材パックに、同じ言語・枠・番号・寸法で加工した画像で、元が取り込んだ後に変わったもの（stale）があります。"
                     "このまま取り込むと、古い画像の後ろに足されます。古い画像と入れ替えるときは、--replace-stale を付けてください。")
    if replace_stale:
        notes.append(REPLACE_NOTE)
        left = sorted((manifest["images"][entry["index"]]["file"], entry["changed"]) for entries in in_pack.values()
                      for entry in entries if entry["state"] == "stale" and entry["index"] not in replaced)
        if left:
            import compose
            shown = "、".join(f"{Path(file).name}（{'・'.join(compose.INPUT_LABEL[key] for key in changed)}）"
                             for file, changed in left[:IGNORED_SHOWN])
            more = f" ほか{len(left) - IGNORED_SHOWN}枚" if len(left) > IGNORED_SHOWN else ""
            notes.append(f"差し替えないまま残る古い画像（元が変わったもの）: {shown}{more}。この加工フォルダに、同じ言語・枠・番号・寸法の画像が"
                         "ないか、選ばれていません。")
        notes.append("加工フォルダの画像は変えません。素材パックの画像は上書きしません（差し替える古い画像は退避します）。")
    else:
        notes.append("撮影フォルダの画像は変えません。素材パックの既存の画像も、上書きしません。")
    return {"root": root, "base": base, "items": items, "refused": refused, "ignored": ignored, "notes": notes,
            "skipped": skipped, "replace_stale": replace_stale,
            "manifest": manifest, "previous": previous, "existing": existing, "release": release_id, "sheet": sheet,
            "confirm": confirmation(release_id, root, items, sheet["sha256"] if sheet else None) if items and not refused else None}


def public(item):
    keys = ("source", "number", "language", "locale", "slot", "order", "width", "height", "title", "alpha", "source_sha256",
            "sha256", "bytes", "file")
    old = item.get("replaces")
    return {**{key: item[key] for key in keys}, **({"composed": True} if item.get("composed") else {}),
            **({"replaces": {"file": old["file"], "sha256": old["sha256"], "changed": old["changed"],
                             "kept_as": old["backup"]}} if old else {})}


def create_file(path, data, made):
    with open(path, "xb") as handle:
        made.append(path)
        handle.write(data)


def set_aside(path, old, aside):
    """Keep a stale picture beside itself (`old["backup"]`, created exclusively, or one already there with the same
    bytes), then take it off its name so the new picture can be created there. Nothing is deleted: `aside` records each
    step, so `undo` can put the picture back and remove only the copy it made."""
    if read_source(path) != old["data"]:
        raise ValueError(f"{old['file']} が、計画を見た後に変わりました。")
    backup = path.with_name(old["backup"])
    record = {"path": path, "data": old["data"], "backup": backup, "made": False, "removed": False}
    aside.append(record)
    if os.path.lexists(backup):
        if backup.is_symlink() or not backup.is_file() or backup.read_bytes() != old["data"]:
            raise ValueError(f"退避先の {backup.name} に、別の内容のファイルかリンクがあります。")
    else:
        with open(backup, "xb") as handle:
            record["made"] = True
            handle.write(old["data"])
    if read_source(backup) != old["data"]:
        raise ValueError(f"{backup.name} に退避した内容を確かめられませんでした。")
    os.unlink(path)
    record["removed"] = True


def put_back(aside, left):
    """Undo set_aside, last first: the old picture back on its name, then the copy this run made removed. A copy whose
    picture could not be put back stays, and both are reported."""
    for record in reversed(aside):
        if record["removed"]:
            try:
                with open(record["path"], "xb") as handle:
                    handle.write(record["data"])
            except FileExistsError:
                try:
                    same = read_source(record["path"]) == record["data"]
                except ValueError:
                    same = False
                if not same:
                    left.append(f"{record['path']}（元の画像は {record['backup'].name} に残っています）")
                    continue
            except OSError:
                left.append(f"{record['path']}（元の画像は {record['backup'].name} に残っています）")
                continue
        if record["made"]:
            try:
                os.unlink(record["backup"])
            except FileNotFoundError:
                pass
            except OSError:
                left.append(str(record["backup"]))


def undo(made_files, made_folders, manifest, previous, replaced, aside=()):
    """Put the pack back as it was. Returns what could not be put back."""
    left = []
    for path in reversed(made_files):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError:
            left.append(str(path))
    put_back(aside, left)
    if replaced:
        try:
            if previous is None:
                manifest.unlink(missing_ok=True)
            else:
                manifest.write_bytes(previous)
        except OSError:
            left.append(str(manifest))
    for folder in reversed(made_folders):
        try:
            folder.rmdir()
        except OSError:
            left.append(str(folder))
    return left


def make_folder(path, made_folders):
    if not path.exists():
        path.mkdir()
        made_folders.append(path)


def write(plan, platform, locales, slots):
    """Write the planned files and the manifest, check them with the pack's own check, and put everything back when a
    step fails or the check does not accept what was written."""
    root, items, previous = plan["root"], plan["items"], plan["previous"]
    made_files, made_folders, aside, backup, replaced = [], [], [], None, False
    manifest_path = root / MANIFEST
    try:
        for item in items:
            current = root
            for part in (*plan["base"].split("/"), item["slot"], item["locale"]):
                current = current / part
                make_folder(current, made_folders)
            if item.get("replaces"):
                set_aside(root / item["file"], item["replaces"], aside)
            create_file(root / item["file"], item["data"], made_files)
        images, added = list(plan["manifest"]["images"]), []
        for item in items:
            entry = {"file": item["file"], "width": item["width"], "height": item["height"], "bytes": item["bytes"],
                     "sha256": item["sha256"], "locale": item["locale"], "order": item["order"],
                     **({"composed": item["composed"]} if item.get("composed") else {})}
            if item.get("replaces"):
                images[item["replaces"]["index"]] = entry
            else:
                added.append(entry)
        manifest = {**plan["manifest"], "images": [*images, *added]}
        if "count" in manifest:
            manifest["count"] = len(manifest["images"])
        make_folder(manifest_path.parent, made_folders)
        if previous is not None:
            backup = manifest_path.with_name(f"{manifest_path.name}.{hashlib.sha256(previous).hexdigest()[:12]}.bak")
            if not backup.exists():
                create_file(backup, previous, made_files)
        temporary = manifest_path.with_name(f"{manifest_path.name}.tmp-{os.getpid()}")
        create_file(temporary, (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode(), made_files)
        os.replace(temporary, manifest_path)
        made_files.remove(temporary)
        replaced = True
        images, problems = inspect_images(root, platform, locales, locales[0], slots)
        by_path = {image["path"]: image for image in images}
        bad = []
        for item in items:
            got = by_path.get(str(root / item["file"]))
            if got is None or got["sha256"] != item["sha256"] or (got["slot"], got["locale"], got["order"]) != (item["slot"], item["locale"], item["order"]):
                bad.append(Path(item["file"]).name)
        if bad:
            related = [problem for problem in problems if any(name in problem for name in bad)]
            raise ValueError("取り込んだ画像が、素材パックの検査を通りませんでした。" + "".join(related))
    except BaseException as exc:
        left = undo(made_files, made_folders, manifest_path, previous, replaced, aside)
        if left:
            raise ValueError("取り込みを元に戻す途中で、戻せないものが残りました。手で確認してください: " + "、".join(left)) from exc
        raise
    return images, problems, backup, [record["backup"] for record in aside]


def run(release_id, pack, platform, locales, slots, source, *, locale=None, locale_map=None, slot=None, pick=None, reviewed=None,
        replace_stale=False):
    """The plan, or (with `reviewed` equal to the plan's value) the import. Raises ValueError for anything refused."""
    plan = prepare(release_id, pack, platform, locales, slots, source, locale, locale_map, slot, pick, replace_stale)
    shown = {"release": release_id, "pack": str(plan["root"]), "source": str(Path(source).expanduser().resolve()),
             "items": [public(item) for item in plan["items"]], "refused": plan["refused"], "notes": plan["notes"],
             "pack_images_before": len(plan["existing"])}
    if replace_stale:
        shown["mode"] = "replace_stale"
        shown["skipped"] = plan["skipped"]
    if plan["sheet"] is not None:
        shown["composed"] = {"sheet_sha256": plan["sheet"]["sha256"], "contact_sheet": plan["sheet"]["contact_sheet"]}
    if reviewed is None:
        shown["state"] = "plan"
        shown["review"] = {"message": LOOK, "paths": [item["source"] for item in plan["items"]]}
        if plan["sheet"] is not None and plan["sheet"]["contact_sheet"]:
            shown["review"]["message"] = (f"一覧 {plan['sheet']['contact_sheet']} を開くと、取り込む画像を全部まとめて見られます。" + LOOK)
            shown["review"]["contact_sheet"] = plan["sheet"]["contact_sheet"]
        if replace_stale:
            shown["review"]["message"] += LOOK_REPLACED
            shown["review"]["replaces"] = [str(plan["root"] / item["file"]) for item in plan["items"]]
        if plan["confirm"]:
            shown["review"]["value"] = plan["confirm"]
            shown["review"]["then"] = "確かめたら、同じ引数に --reviewed " + plan["confirm"] + " を付けて、もう一度実行してください。"
        else:
            shown["review"]["then"] = ("取り込めない画像があるため、確認値は出していません。" if plan["refused"]
                                       else "取り込む画像がありません。")
        return shown
    if plan["refused"] or not plan["items"]:
        raise ValueError("取り込めない画像、または取り込む画像がないため、取り込みません。--reviewed を付けない実行で、計画を確認してください。")
    if reviewed != plan["confirm"]:
        raise ValueError("--reviewed の値が、今の計画と合いません。撮影画像・素材パック・登録が、計画を見た後に変わった可能性があります。"
                         "--reviewed を付けずにもう一度実行して、計画を見直してください。何も書き込んでいません。")
    images, problems, backup, kept = write(plan, platform, locales, slots)
    notes = [*plan["notes"], "ストアへは何も送っていません。画像の中身は判定していません。"]
    if backup is not None:
        notes.append(f"取り込み前の画像マニフェストを、{backup.name} として同じフォルダに残しました。")
    if kept:
        notes.append("差し替えた古い画像を、同じフォルダに残しました（削除していません）: " + "、".join(path.name for path in kept))
    count = sum(1 for item in plan["items"] if item.get("replaces"))
    return {**shown, "state": "imported", "notes": notes, "pack_images_after": len(images),
            "manifest": {"path": str(plan["root"] / MANIFEST), "added": len(plan["items"]) - count,
                         **({"replaced": count, "kept": [str(path) for path in kept]} if replace_stale else {}),
                         "backup": str(backup) if backup is not None else None},
            "pack_check": {"problems": problems,
                           "message": "素材パックの既存の検査（assets.inspect_images）の結果です。取り込みの合否には使っていません。"},
            "images": images}
