"""`screenshot-compose render`: store screenshots with a background, a device frame and a caption, drawn from the pictures
`device-capture shot` wrote. Standard library only; the drawing is done by a small Swift helper (compose_helper.py).

What it reads: the capture folder (`NN.png`, or one folder per language), a template (JSON, docs/SCREENSHOT-COMPOSE.md),
the caption copy in the listing folder (`listing/<platform>/<locale>/screenshot_captions.json`) and, when given, a font
file and a frame picture of the person's own. What it writes: new PNG files in a new or empty `--out` folder, outside the
Launch Tower workspace, the repository and any store pack, as `<out>/<width>x<height>/<locale>/NN.png`. The capture pictures
are never changed, nothing goes into a pack, and nothing is sent anywhere.

What stops a run before anything is written:
  - a language whose caption copy is missing, or a picture with no headline (nothing is filled in or translated);
  - a caption the wording rules of scripts/metadata-audit.py mark high (rankings, prices, other platforms, placeholders,
    profanity), or a price (Launch Tower's reading of Apple 2.3.7 and Google Play's Metadata policy);
  - a caption that does not fit at the smallest size the template allows (it is never cut short and gets no ellipsis);
  - a character the font cannot draw;
  - text whose contrast with the background is below WCAG 2.1's 4.5:1 (3:1 for large text), or text smaller than
    Launch Tower's floor (both are Launch Tower's own readability criteria, not store rules);
  - on Google Play, captions that cover more than the share of the picture Google's page allows;
  - an output size the store does not list (Apple) or that falls outside its ranges (Google Play), a source of another
    kind of device than the output (Apple), or a PNG over the 8 MiB the pack check accepts.
Everything else (emoji, ALL CAPS, words Google asks to avoid, a frame on Google Play pictures, a source drawn larger than
it was taken, an app screen that covers little of the picture, a capture that is nearly one colour, counts to check)
comes back as a warning or a note.

Several capture folders (`--from`, each optionally with the pack folder it is for, `iphone=<folder>`) and several sizes
(`--size`) are drawn in one run: every size goes to the captures of its kind of device. Beside each picture is its record
(`NN.compose.json`: what it was drawn from, with hashes), and the folder gets one sheet (`compose-sheet.json`) and one page
to look at everything (`contact-sheet.html`). `device-capture import` takes such a folder only as the sheet says, and the
manifest of the pack keeps each picture's record, so `resume` can say when the capture, the caption or the template
changed after the import (composed_report)."""
import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import stat
import struct
import tempfile
import unicodedata
import zlib
from collections import Counter
from datetime import date
from pathlib import Path

import builds
import compose_helper
import compose_layout as layout
import device_capture
import device_import
import play_sizes
import screenshot_sizes
import store_locales
from assets import MANIFEST, PNG, inspect_png

ROOT = Path(__file__).resolve().parent.parent
RULES_DATA = ROOT / "data" / "store-screenshot-composition.json"
AUDIT_SCRIPT = ROOT / "scripts" / "metadata-audit.py"
CAPTIONS_FILE = "screenshot_captions.json"
FORMAT_VERSION = 1
JSON_LIMIT = 256 * 1024
OUTPUT_LIMIT = device_import.OUTPUT_LIMIT
FONT_SUFFIXES = (".ttf", ".otf", ".ttc", ".otc")
NUMBER = re.compile(r"\d{2}")
COLOR = re.compile(r"#([0-9A-Fa-f]{6})([0-9A-Fa-f]{2})?")
SIZE = re.compile(r"([1-9]\d{1,4})x([1-9]\d{1,4})")
HEADLINE_LIMIT = 200
SUBTITLE_LIMIT = 300
SHEET_FILE = "compose-sheet.json"
CONTACT_SHEET = "contact-sheet.html"
SIDECAR_SUFFIX = ".compose.json"
SHEET_FORMAT = "storegate-screenshot-compose"
SHEET_LIMIT = 8 * 1024 * 1024
OUTPUT_NAME = re.compile(r"([1-9]\d{1,4})x([1-9]\d{1,4})/([A-Za-z0-9][A-Za-z0-9_-]*)/(\d{2})\.png")
# Launch Tower's own guide for Apple 2.3.3 (screenshots show the app in use): below this share of the picture the app's screen
# is small next to the background and the caption. A warning only; neither store states a number.
APP_IN_USE_SHARE = 0.35
# Pack folders a sheet may name that `device-capture import --slot` does not offer for a capture: the feature graphic is
# made only by `screenshot-compose feature`.
SHEET_ONLY_SLOTS = {"ios": [], "android": ["feature"]}
# What the helper's `scan` looks for in each capture before it is framed. The patterns are Launch Tower's own: Apple asks for
# placeholder text to be scrubbed before submission (2.1) and for fictional account information instead of a real person's
# data in screenshots (2.3.9), and neither page lists words or patterns (data/store-screenshot-composition.json). Only the
# kind and the box of a match come back from the helper; the text it read is never returned, written, shown or logged.
# A phone number is a run of digit groups or NSDataDetector's phone number with at least 9 digits, so dates and times
# (2026-12-14, 9:41) and prices do not count.
SCAN_RULES = {
    "patterns": {
        "email": r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}",
        "phone": r"(?<![0-9])(?:\+[0-9]{1,3}[ \-]?)?(?:\([0-9]{1,4}\)[ \-]?)?[0-9]{2,4}[ \-][0-9]{2,4}[ \-][0-9]{3,4}(?![0-9])"
                 r"|(?<![0-9])0[0-9]{9,10}(?![0-9])",
        "placeholder": r"(?i)(?<![A-Za-z])(?:lorem ipsum|dolor sit amet|placeholder|dummy|test(?:ing|er|s)?|debug(?:ging)?|todo|fixme)"
                       r"(?![A-Za-z])|テスト|デバッグ|ダミー",
    },
    "phone": True,
    "digits": {"phone": 9},
}
SCAN_LABEL = {"email": "メールアドレスらしい文字列", "phone": "電話番号らしい文字列",
              "placeholder": "仮・テスト用らしい文言（test・debug・lorem ipsum など）"}
SCAN_SHOWN = 10
# What the frame hides of a capture: the pixels outside the screen's rounded corners, and those under the opaque part of
# a frame picture. Such a pixel counts as cut when its centre lies more than HIDDEN_MARGIN output pixels outside the
# corner's arc (past the arc's anti-aliased edge), or when the frame picture's pixel over it is at least HIDDEN_ALPHA
# opaque. The hidden pixels are grouped by where they are in the capture (a 3 x 3 grid), and in each group a pixel holds
# something when one of its channels differs from the group's most common colour by more than HIDDEN_TOLERANCE; a group
# with fewer than HIDDEN_MIN_PIXELS such pixels is not reported. All of this is Launch Tower's own: no store states it.
HIDDEN_MARGIN = 0.5
HIDDEN_ALPHA = 128
HIDDEN_TOLERANCE = 48
HIDDEN_MIN_PIXELS = 4
PLACES = (("top_left", "top", "top_right"), ("left", "center", "right"), ("bottom_left", "bottom", "bottom_right"))
PLACE_LABEL = {"top_left": "左上の角", "top": "上の辺", "top_right": "右上の角", "left": "左の辺", "center": "中央",
               "right": "右の辺", "bottom_left": "左下の角", "bottom": "下の辺", "bottom_right": "右下の角"}
HIDDEN_ADVICE = {
    "generated": "テンプレートの frame.screen_radius（タブレットの画像は frame.tablet.screen_radius）を小さくして、加工し直してください。",
    "none": "テンプレートの frame.radius（タブレットの画像は frame.tablet.radius）を小さくして、加工し直してください。",
    "image": "枠の画像の画面の部分が透明か、frame.screen の位置と frame.screen_radius が画面に合っているかを見直してください。",
}
INPUT_LABEL = {"source": "撮影画像", "captions": "キャプション", "template": "テンプレート", "frame": "枠の画像", "font": "フォント",
               "icon": "アイコン", "name": "アプリ名", "catchphrase": "キャッチコピー"}

# Launch Tower's own readability criteria, not store rules. Sizes are shares of the picture's shorter side: on a phone
# picture the shorter side is the screen's width, so 0.042 of it is about 18 pt on a 430 pt wide screen, WCAG 2.1's "large
# text" size, and 0.033 about 14 pt, its size for large bold text.
FLOOR = {"headline": 0.045, "subtitle": 0.032}
LARGE_TEXT = 0.042
LARGE_BOLD_TEXT = 0.033
CONTRAST_NORMAL = 4.5
CONTRAST_LARGE = 3.0
FIT_SAFETY = 0.98   # lines are filled to 98% of the width, since a joined line may kern a little wider than its pieces
GRADIENT_SAMPLES = 33
ASPECT_TOLERANCE = 0.01

TEMPLATE_DEFAULTS = {
    "version": 1,
    "background": {"type": "solid", "color": "#F2F2F7"},
    "margin": 0.06,
    "spacing": 0.045,
    "caption": {
        "position": "top", "align": "center", "color": "#1C1C1E", "line_spacing": 1.15, "gap": 0.02,
        "max_height": 0.3,
        "headline": {"weight": "bold", "size": 0.075, "min_size": 0.05, "max_lines": 3},
        "subtitle": {"weight": "regular", "size": 0.045, "min_size": 0.034, "max_lines": 3},
    },
    "frame": {"type": "generated", "color": "#1C1C1E", "bezel": 0.022, "radius": 0.085, "screen_radius": 0.065,
              "shadow": {"color": "#00000040", "blur": 0.04, "offset": 0.012}},
}
FRAME_KEYS = {"generated": {"type", "color", "bezel", "radius", "screen_radius", "shadow", "tablet"},
              "image": {"type", "path", "screen", "screen_radius"},
              "none": {"type", "radius", "shadow", "tablet"}}
# The values a tablet picture (an iPad capture, or a Google Play capture named `tablet-7=` or `tablet-10=`) is drawn with
# instead of the frame's own. An iPad's screen corners are far smaller next to its width than an iPhone's, so the phone's
# screen corner cuts the status bar on an iPad. Without `frame.tablet` in the template these defaults apply; a key left
# out of a `frame.tablet` that is written takes the frame's own value, so `"tablet": {}` draws tablets like phones.
# The numbers are Launch Tower's own, chosen so that the example template's iPad screen corner comes out near an iPad's
# (about 40 pixels of a 2064 pixel wide capture) and the device corner stays round around it; no store states them.
TABLET_KEYS = {"generated": ("bezel", "radius", "screen_radius"), "none": ("radius",)}
TABLET_DEFAULTS = {"generated": {"radius": 0.035, "screen_radius": 0.013}, "none": {"radius": 0.013}}
TABLET_SLOTS = {"ios": {"ipad"}, "android": {slot for slot, kind in device_import.PLAY_RANGE.items() if kind == "tablet"}}
SHARE_RANGE = {"bezel": (0, 0.1), "radius": (0, 0.3), "screen_radius": (0, 0.3)}
NEXT = ("一覧 contact-sheet.html（または各画像）を自分で開き、文字の折り返し・読みやすさ・アプリの画面が見えているか・個人情報や仮のデータが"
        "写っていないかを確かめてください。素材パックにはまだ入れていません。入れるときは device-capture import <ID> --from <この出力フォルダ> "
        "で計画を出し、確かめてから --reviewed <値> を付けます。")
APPLE_FRAME_NOTE = ("生成した枠は、角の丸い板と画面だけを描きます（ノッチ・ボタンなど特定の機種の細部は描きません）。"
                    "Appleのマーケティングのガイドラインは、Apple製品を模した画像を認めず、汎用の端末にはApple固有の細部を入れないよう求めています。"
                    "App Storeのスクリーンショットに当てはまるかはそのページに書かれていないため、本人が判断してください。")
IMAGE_FRAME_NOTE = ("枠の画像は本人が用意したものです。その画像を使う権利（端末メーカーの製品画像の利用条件を含む）の確認は、本人の責任です。"
                    "Launch Towerは端末メーカーの画像を同梱も取得もしません。")
PLAY_FRAME_NOTE = ("Google Playのページは、スクリーンショットで避ける要素に端末の画像を挙げています（Wear OSでは端末の枠を付けないよう求めています）。"
                   "枠なし（frame の type を none）も選べます。")


# ---- reading the inputs ----------------------------------------------------------------------------------------------

def read_json(path, what):
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"{what}にリンクは指定できません: {path}")
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError()
        if info.st_size > JSON_LIMIT:
            raise ValueError(f"{what}が大きすぎます（{JSON_LIMIT // 1024} KiB まで）: {path}")
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"{what}が見つかりません: {path}") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError(f"{what}をJSONとして読めません: {path}") from None


def parse_color(value, where, alpha=False):
    match = COLOR.fullmatch(value) if isinstance(value, str) else None
    if match is None or (match[2] and not alpha):
        shape = "#RRGGBB または #RRGGBBAA" if alpha else "#RRGGBB"
        raise ValueError(f"テンプレートの {where} は {shape} の形の色にしてください。")
    rgb = [int(match[1][i:i + 2], 16) for i in (0, 2, 4)]
    return rgb + ([int(match[2], 16)] if match[2] else [255] if alpha else [])


def share(value, where, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ValueError(f"テンプレートの {where} は {low} から {high} までの数にしてください。")
    return float(value)


def whole(value, where, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"テンプレートの {where} は {low} から {high} までの整数にしてください。")
    return value


def only(mapping, allowed, where):
    if not isinstance(mapping, dict):
        raise ValueError(f"テンプレートの {where} はJSONのオブジェクトにしてください。")
    unknown = sorted(set(mapping) - set(allowed))
    if unknown:
        raise ValueError(f"テンプレートの {where} に知らない項目があります: {'、'.join(unknown)}（綴りを確認してください）")
    return mapping


def merged(base, given):
    result = dict(base)
    for key, value in given.items():
        result[key] = merged(base[key], value) if isinstance(base.get(key), dict) and isinstance(value, dict) else value
    return result


def load_template(path):
    """The template with its defaults filled in and every value checked. Unknown keys are refused, so a typo is never
    silently ignored."""
    path = Path(path).expanduser()
    given = read_json(path, "テンプレート")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    only(given, TEMPLATE_DEFAULTS, "全体")
    if given.get("version") != FORMAT_VERSION:
        raise ValueError(f"テンプレートの version は {FORMAT_VERSION} にしてください。")
    frame_given = given.get("frame", {})
    frame_type = frame_given.get("type", "generated") if isinstance(frame_given, dict) else None
    if frame_type not in FRAME_KEYS:
        raise ValueError("テンプレートの frame の type は generated・image・none のどれかにしてください。")
    base = dict(TEMPLATE_DEFAULTS)
    if frame_type == "image":
        base["frame"] = {"type": "image", "screen_radius": 0}
    elif frame_type == "none":
        base["frame"] = {"type": "none", "radius": 0.03, "shadow": TEMPLATE_DEFAULTS["frame"]["shadow"]}
    caption_given = given.get("caption", {})
    if caption_given is None:
        base["caption"] = None
    template = merged(base, {key: value for key, value in given.items()
                             if key != "background" and not (key == "caption" and value is None)})
    # A background is taken whole: a gradient given over the solid default must not keep the default's colour.
    background = parse_background(given.get("background", base["background"]))
    result = {"version": FORMAT_VERSION, "background": background,
              "margin": share(template["margin"], "margin", 0, 0.25),
              "spacing": share(template["spacing"], "spacing", 0, 0.25),
              "frame": load_frame(template["frame"], path.parent), "caption": None,
              "file": {"path": str(path.resolve()), "sha256": digest}}
    if template.get("caption") is not None:
        result["caption"] = load_caption_style(template["caption"])
    return result


def parse_background(background):
    """A template's background, checked: one colour, or two colours and an angle."""
    background = only(background, {"type", "color", "colors", "angle"}, "background")
    if background.get("type") == "solid":
        only(background, {"type", "color"}, "background")
        background = {"type": "solid", "color": parse_color(background.get("color"), "background.color")}
    elif background.get("type") == "gradient":
        only(background, {"type", "colors", "angle"}, "background")
        colors = background.get("colors")
        if not isinstance(colors, list) or len(colors) != 2:
            raise ValueError("テンプレートの background.colors は色を2つ並べてください（2色のグラデーション）。")
        background = {"type": "gradient", "colors": [parse_color(color, "background.colors") for color in colors],
                      "angle": share(background.get("angle", 180), "background.angle", 0, 360)}
    else:
        raise ValueError("テンプレートの background の type は solid か gradient にしてください。")
    return background


def load_caption_style(caption):
    only(caption, TEMPLATE_DEFAULTS["caption"], "caption")
    if caption.get("position") not in ("top", "bottom"):
        raise ValueError("テンプレートの caption.position は top か bottom にしてください。")
    if caption.get("align") not in ("center", "start"):
        raise ValueError("テンプレートの caption.align は center か start にしてください（start は右から左の言語で右寄せ）。")
    style = {"position": caption["position"], "align": caption["align"],
             "color": parse_color(caption["color"], "caption.color"),
             "line_spacing": share(caption["line_spacing"], "caption.line_spacing", 1.0, 2.0),
             "gap": share(caption["gap"], "caption.gap", 0, 0.2),
             "max_height": share(caption["max_height"], "caption.max_height", 0.05, 0.6)}
    for kind in ("headline", "subtitle"):
        part = only(caption[kind], TEMPLATE_DEFAULTS["caption"][kind], f"caption.{kind}")
        if part.get("weight") not in ("bold", "regular"):
            raise ValueError(f"テンプレートの caption.{kind}.weight は bold か regular にしてください。")
        size = share(part["size"], f"caption.{kind}.size", 0.01, 0.3)
        floor = share(part["min_size"], f"caption.{kind}.min_size", 0.01, 0.3)
        if floor < FLOOR[kind]:
            raise ValueError(f"テンプレートの caption.{kind}.min_size（{floor}）が、Launch Towerの読みやすさの下限 {FLOOR[kind]}"
                             "（画像の短い辺に対する割合）を下回ります。下限以上にしてください。")
        if size < floor:
            raise ValueError(f"テンプレートの caption.{kind}.size が min_size より小さくなっています。")
        style[kind] = {"weight": part["weight"], "size": size, "min_size": floor,
                       "max_lines": whole(part["max_lines"], f"caption.{kind}.max_lines", 1, 6)}
    return style


def load_frame(frame, base):
    kind = frame.get("type")
    only(frame, FRAME_KEYS[kind], "frame")
    shadow = None
    if frame.get("shadow") is not None:
        given = only(frame["shadow"], {"color", "blur", "offset"}, "frame.shadow")
        shadow = {"color": parse_color(given.get("color"), "frame.shadow.color", alpha=True),
                  "blur": share(given.get("blur", 0.04), "frame.shadow.blur", 0, 0.2),
                  "offset": share(given.get("offset", 0.012), "frame.shadow.offset", -0.1, 0.1)}
    if kind in TABLET_KEYS:
        values = {key: share(frame[key], f"frame.{key}", *SHARE_RANGE[key]) for key in TABLET_KEYS[kind]}
        given = only(frame.get("tablet", TABLET_DEFAULTS[kind]), TABLET_KEYS[kind], "frame.tablet")
        tablet = {key: share(given[key], f"frame.tablet.{key}", *SHARE_RANGE[key]) if key in given else values[key]
                  for key in TABLET_KEYS[kind]}
        loaded = {"type": kind, **values, "shadow": shadow, "tablet": tablet}
        if kind == "generated":
            loaded["color"] = parse_color(frame["color"], "frame.color")
        return loaded
    path = frame.get("path")
    if not isinstance(path, str) or not path:
        raise ValueError("テンプレートの frame.path に、枠の画像（PNG）の場所を書いてください（テンプレートからの相対パスも可）。")
    picture = (base / Path(path).expanduser()) if not Path(path).expanduser().is_absolute() else Path(path).expanduser()
    if picture.is_symlink() or not picture.is_file():
        raise ValueError(f"枠の画像が見つかりません（リンクは使えません）: {picture}")
    data = device_import.read_source(picture)
    try:
        width, height, _, alpha = inspect_png(data)
    except ValueError:
        raise ValueError(f"枠の画像をPNGとして読めません: {picture}") from None
    if not alpha:
        raise ValueError("枠の画像に透明な部分がありません。画面の部分を透明にしたPNG（アルファ付き）を用意してください。")
    screen = frame.get("screen")
    if not isinstance(screen, list) or len(screen) != 4 or any(type(n) is not int for n in screen):
        raise ValueError("テンプレートの frame.screen は、枠の画像の中の画面の位置 [x, y, 幅, 高さ]（画素の整数）にしてください。")
    x, y, w, h = screen
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > width or y + h > height:
        raise ValueError(f"テンプレートの frame.screen が、枠の画像（{width}×{height}）の外にはみ出しています。")
    return {"type": kind, "data": data, "width": width, "height": height, "screen": screen,
            "screen_radius": share(frame.get("screen_radius", 0), "frame.screen_radius", 0, 0.3),
            "sha256": hashlib.sha256(data).hexdigest(), "name": picture.name, "source": str(picture.resolve())}


def captions_path(metadata, locale):
    return Path(metadata) / locale / CAPTIONS_FILE


def load_captions(metadata, locale):
    """{number: {"headline", "subtitle"}} for one language. A missing file stops the run and names the language: a caption
    is never filled in, copied from another language or machine-translated."""
    if not metadata:
        raise ValueError("この対象版には掲載原稿のフォルダ（metadata）が登録されていません。キャプションの原稿を読めません。")
    path = captions_path(metadata, locale)
    if not path.exists() and not path.is_symlink():
        raise ValueError(f"言語「{locale}」のキャプションの原稿がありません: {path}\n"
                         "その言語の文面を本人が書いて置いてください。他の言語から補ったり、機械翻訳で埋めたりはしません。")
    return read_captions_file(path, f"言語「{locale}」のキャプションの原稿"), path


def read_captions_file(path, what="キャプションの原稿"):
    """{number: {"headline", "subtitle"}} of one caption file, checked as `load_captions` checks it."""
    data = read_json(path, what)
    if not isinstance(data, dict) or data.get("version") != FORMAT_VERSION or not isinstance(data.get("captions"), dict):
        raise ValueError(f"キャプションの原稿は {{\"version\": 1, \"captions\": {{\"01\": {{\"headline\": \"…\"}}}}}} の形にしてください: {path}")
    captions = {}
    for number, entry in data["captions"].items():
        if not NUMBER.fullmatch(str(number)) or not isinstance(entry, dict) or set(entry) - {"headline", "subtitle"}:
            raise ValueError(f"キャプションの原稿の「{number}」は、2桁の画像番号と headline・subtitle だけにしてください: {path}")
        headline, subtitle = entry.get("headline", ""), entry.get("subtitle", "")
        if not isinstance(headline, str) or not isinstance(subtitle, str):
            raise ValueError(f"キャプションの原稿の「{number}」の headline と subtitle は文字列にしてください: {path}")
        headline, subtitle = clean(headline), clean(subtitle)
        if len(headline) > HEADLINE_LIMIT or len(subtitle) > SUBTITLE_LIMIT:
            raise ValueError(f"キャプションの原稿の「{number}」が長すぎます（見出し{HEADLINE_LIMIT}文字・補足{SUBTITLE_LIMIT}文字まで）: {path}")
        captions[number] = {"headline": headline, "subtitle": subtitle}
    return captions


def read_feature_entry(path):
    """The catchphrase of the feature graphic in one caption file: a string, None when the person wrote `null` (no
    catchphrase), or ValueError when the `feature` entry or its `catchphrase` is missing or empty."""
    data = read_json(path, "キャプションの原稿")
    entry = data.get("feature") if isinstance(data, dict) else None
    if not isinstance(entry, dict) or "catchphrase" not in entry:
        raise ValueError(f"キャプションの原稿に、フィーチャーグラフィックのキャッチコピーがありません: {path}\n"
                         "\"feature\": {\"catchphrase\": \"…\"} を本人が書いてください（入れない場合は null）。他の言語の文面を流用したり、機械翻訳で埋めたりはしません。")
    if set(entry) - {"catchphrase"}:
        raise ValueError(f"キャプションの原稿の feature には catchphrase だけを書いてください: {path}")
    value = entry["catchphrase"]
    if value is None:
        return None
    if not isinstance(value, str) or not clean(value):
        raise ValueError(f"キャプションの原稿の feature.catchphrase が空です: {path}\n本人が文面を書くか、入れない場合は null にしてください。")
    value = clean(value)
    if len(value) > SUBTITLE_LIMIT:
        raise ValueError(f"キャプションの原稿の feature.catchphrase が長すぎます（{SUBTITLE_LIMIT}文字まで）: {path}")
    return value


def text_digest(text):
    return hashlib.sha256(json.dumps(text, ensure_ascii=False).encode()).hexdigest()


def caption_digest(entry):
    """The hash of one picture's caption, so a change to another picture's caption leaves this one current."""
    body = {"headline": entry.get("headline", ""), "subtitle": entry.get("subtitle", "")}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def clean(text):
    """Line ends as \\n, no surrounding blanks and no control characters other than the line break."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if any(unicodedata.category(char) in ("Cc", "Cf") and char != "\n" for char in text):
        raise ValueError("キャプションに制御文字（見えない文字）が入っています。取り除いてください。")
    return "\n".join(line.strip() for line in text.split("\n"))


def font_spec(font_path, weight):
    if font_path is None:
        return {"kind": "system", "weight": weight}
    return {"kind": "file", "path": str(font_path)}


def check_font(value):
    if value is None:
        return None
    path = Path(value).expanduser()
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"--font のフォントファイルが見つかりません（リンクは使えません）: {path}")
    if path.suffix.lower() not in FONT_SUFFIXES:
        raise ValueError("--font には .ttf・.otf・.ttc・.otc のフォントファイルを指定してください。")
    return path.resolve()


# ---- store rules -----------------------------------------------------------------------------------------------------

def load_rules(path=RULES_DATA):
    """{id: entry} of the verified entries. An entry that is not verified states nothing and is left out."""
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))["composition_rules"]
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError("ストア画像の規格の資料（data/store-screenshot-composition.json）を読めません。") from None
    return {entry["id"]: entry for entry in entries if isinstance(entry, dict) and entry.get("status") == "verified"}


def source_of(rules, rule_id):
    entry = rules.get(rule_id)
    return {"rule": rule_id, "source_url": entry["source_url"], "verified_on": entry["verified_on"]} if entry else {"rule": rule_id}


_AUDIT = None


def audit_module():
    """scripts/metadata-audit.py, loaded once, so captions go through the very rules the listing does."""
    global _AUDIT
    if _AUDIT is None:
        spec = importlib.util.spec_from_file_location("storegate_metadata_audit", AUDIT_SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _AUDIT = module
    return _AUDIT


# A price or a price promotion in the picture. Launch Tower's own pattern for Apple 2.3.7 ("Screenshots should not include
# prices") and Google Play's Metadata policy (no price promotion); it reads the text after NFKC normalization.
PRICE = re.compile(
    r"[¥$€£₩]\s?\d|\d[\d,.]*\s?(?:円|ドル|ユーロ|ウォン|yen\b|dollars?\b|euros?\b|usd\b|eur\b|jpy\b)"
    r"|\d{1,3}\s?%\s?(?:off\b|オフ|引き)|無料|タダで|半額|値引|割引|セール|\bsale\b|\bdiscount", re.IGNORECASE)


def avoid_terms(rules, applies_to):
    for entry in rules.values():
        if entry.get("kind") == "avoid_terms" and entry.get("applies_to") == applies_to:
            return entry
    return None


def term_hits(text, terms):
    normal = unicodedata.normalize("NFKC", text)
    found = []
    for term in terms:
        if term.isascii():
            pattern = r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])"
            hit = re.search(pattern, normal, re.IGNORECASE)
        else:
            hit = unicodedata.normalize("NFKC", term) in normal
        if hit and term not in found:
            found.append(term)
    return found


def text_checks(fields, platform, rules, applies_to="screenshot"):
    """(stops, warnings, claims) for caption fields {label: text}. The wording rules are scripts/metadata-audit.py's own
    (text_findings, numeric_claims); the price pattern and the words to avoid come from the data file."""
    audit = audit_module()
    apple = platform == "ios"
    found = audit.text_findings([], fields, apple, decorated=tuple(fields))
    stops = [finding for finding in found if finding["severity"] in ("critical", "high")]
    warnings = [finding for finding in found if finding["severity"] not in ("critical", "high")]
    avoid = avoid_terms(rules, applies_to)
    words = (avoid.get("terms", []) + avoid.get("cta_terms", []) + avoid.get("terms_ja", [])) if avoid else []
    claims = []
    for label, text in fields.items():
        normal = unicodedata.normalize("NFKC", text)
        price = PRICE.search(normal)
        if price:
            stops.append({"severity": "high", "rule": "BOTH-SCREENSHOT-PRICE", "field": label,
                          "message": f"価格または価格の宣伝に当たる表現があります（{price.group(0).strip()}）。",
                          "fix": "画像の文面から価格・割引・無料の表現を外してください。",
                          "sources": [source_of(rules, "APPLE-2.3.7-NO-PRICES" if apple else "PLAY-METADATA-POLICY")]})
        hits = term_hits(text, words)
        if hits:
            where = ("Google Playのページが避けるよう挙げている語" if not apple else
                     "検証できない主張に当たりうる語（Apple 2.3.14。語はLaunch TowerがGoogle Playの挙げる語から選んだ目安）")
            warnings.append({"severity": "medium", "rule": avoid["id"] if not apple else "APPLE-2.3.14-CREATIVE-ASSETS",
                             "field": label, "message": f"{where}があります: {'、'.join(hits)}",
                             "fix": "順位・新しさ・割引・行動の呼びかけの語を外し、アプリでできることを書いてください。",
                             "sources": [source_of(rules, avoid["id"])] + ([source_of(rules, "APPLE-2.3.14-CREATIVE-ASSETS")] if apple else [])})
        counted = audit.numeric_claims(text)
        if counted:
            claims.append({"field": label, "claims": counted,
                           "message": "数を述べています。アプリやデータの実際の数と合っているかを確かめてください: " + "、".join(counted)})
    return stops, warnings, claims


# ---- colour ----------------------------------------------------------------------------------------------------------

def luminance(rgb):
    """WCAG 2.1 relative luminance of an 8-bit sRGB colour."""
    def channel(value):
        c = value / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(v) for v in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(first, second):
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def background_colors(background, width, height, rect):
    """The background colours behind a rectangle: the colour itself, or samples of the gradient over the part of its
    line the rectangle covers (Core Graphics blends the two colours' sRGB values along the line)."""
    if background["type"] == "solid":
        return [background["color"]]
    start, end = layout.gradient_line(width, height, background["angle"])
    low, high = layout.gradient_range(start, end, rect)
    first, second = background["colors"]
    samples = []
    for index in range(GRADIENT_SAMPLES):
        t = low + (high - low) * index / (GRADIENT_SAMPLES - 1)
        samples.append([round(a + (b - a) * t) for a, b in zip(first, second)])
    return samples


def unit(rgb):
    return [round(value / 255, 6) for value in rgb]


# ---- sizes -----------------------------------------------------------------------------------------------------------

def parse_size(value):
    if value is None:
        return None
    match = SIZE.fullmatch(str(value))
    if match is None:
        raise ValueError("--size は 幅x高さ（例 1290x2796）の形で指定してください。")
    return int(match[1]), int(match[2])


def parse_sizes(values):
    """The output sizes, in the order given, each once. None or [] keeps every picture at its own size."""
    if values is None:
        return []
    found = []
    for value in ([values] if isinstance(values, str) else values):
        size = parse_size(value)
        if size not in found:
            found.append(size)
    return found


def parse_from(values, platform):
    """[(pack folder or None, capture folder)] from `--from`. A folder may be named with the pack folder its pictures are
    for (`iphone=<folder>`, `tablet-7=<folder>`): the sizes then go only to that kind of device, and the import puts the
    pictures there without asking again."""
    if isinstance(values, (str, os.PathLike)):
        values = [values]
    if not values:
        raise ValueError("--from に撮影フォルダを指定してください。")
    choices = device_import.SLOT_CHOICES[platform]
    parsed = []
    for value in values:
        text = str(value)
        head, mark, tail = text.partition("=")
        if mark and head in choices:
            if not tail:
                raise ValueError(f"--from の「{head}=」の後に撮影フォルダを書いてください。")
            parsed.append((head, tail))
        elif mark and re.fullmatch(r"[a-z][a-z0-9-]*", head) and not Path(text).expanduser().exists():
            raise ValueError(f"--from の「{head}=」は掲載枠の名前ではありません。{' / '.join(choices)} のどれかを付けるか、"
                             "付けずに撮影フォルダだけを指定してください。")
        else:
            parsed.append((None, text))
    return parsed


def apple_kinds(width, height, classes):
    return {item["kind"] for item in screenshot_sizes.classify(width, height, None, classes) if item["kind"] in ("iphone", "ipad")}


def device_of(platform, slot, source, classes):
    """`tablet` for an iPad capture or a Google Play capture named for a tablet folder, otherwise `phone`: which values of
    the template's frame the picture is drawn with. For Google Play a pixel size cannot say which captures are tablet
    captures, so only the folder named with `--from` does."""
    if platform == "ios":
        return "tablet" if apple_kinds(*source, classes) == {"ipad"} else "phone"
    return "tablet" if slot in TABLET_SLOTS["android"] else "phone"


def check_canvas(platform, source, canvas, classes, play_rules):
    """Notes about the output size, or ValueError when the store would not take it."""
    width, height = canvas
    if platform == "ios":
        out_kinds = apple_kinds(width, height, classes)
        if not out_kinds:
            raise ValueError(f"出力の寸法 {width}×{height} は、Appleの公式ページにあるiPhone・iPadの画面サイズではありません。"
                             "data/store-screenshot-sizes.json にある寸法を --size で指定してください。")
        source_kinds = apple_kinds(*source, classes)
        if not source_kinds:
            raise ValueError(f"元の画像の寸法 {source[0]}×{source[1]} は、AppleのiPhone・iPadの画面サイズではありません。"
                             "シミュレータで撮った画像を使ってください。")
        if not out_kinds & source_kinds:
            raise ValueError(f"元の画像（{'・'.join(sorted(source_kinds))}）と出力の寸法（{'・'.join(sorted(out_kinds))}）の端末の種類が違います。"
                             "別の種類の端末の画像として見せることになるため、加工しません。同じ種類の端末で撮った画像を使ってください。")
        return []
    ranges = [play_rules[kind] for kind in play_sizes.RANGE_KINDS if kind in play_rules]
    if not ranges:
        raise ValueError(play_sizes.UNREADABLE)
    if not any(not play_sizes.shortfalls(width, height, rule) for rule in ranges):
        reasons = "；".join(f"{rule['title']}: {'、'.join(play_sizes.shortfalls(width, height, rule))}" for rule in ranges)
        raise ValueError(f"出力の寸法 {width}×{height} は、Google Playの画面サイズの範囲に入りません（{reasons}）。")
    return []


def fits_canvas(platform, slot, source, canvas, classes, play_rules):
    """Whether a capture of size `source` (for pack folder `slot`, or None) is drawn onto `canvas`."""
    if platform == "ios":
        out_kinds = apple_kinds(*canvas, classes)
        if not out_kinds & apple_kinds(*source, classes):
            return False
        return slot is None or screenshot_sizes.SLOT_KIND[slot] in out_kinds
    if slot is not None:
        rule = play_rules.get(device_import.PLAY_RANGE[slot])
        return rule is not None and not play_sizes.shortfalls(*canvas, rule)
    return any(not play_sizes.shortfalls(*canvas, play_rules[kind]) for kind in play_sizes.RANGE_KINDS if kind in play_rules)


def output_slot(platform, slot, canvas, classes):
    """The pack folder an output goes to. For the App Store a folder named `iphone` or `iphone-medium` with --from stands
    for the iPhone captures, and each output size goes to the folder Launch Tower's convention gives that size
    (device_import.SLOT_OF_CLASS); a size the convention does not place keeps the folder that was named."""
    if platform != "ios" or slot not in ("iphone", "iphone-medium"):
        return slot
    folders = {device_import.SLOT_OF_CLASS.get(item["id"]) for item in screenshot_sizes.classify(*canvas, "iphone", classes)}
    folders.discard(None)
    return folders.pop() if len(folders) == 1 else slot


def canvases_for(platform, slot, source, sizes, classes, play_rules, name):
    """The output sizes of one capture: its own size without `--size`, otherwise every given size of its kind of device.
    Raises ValueError when there is none, or when the capture is not of the device kind of its pack folder."""
    if platform == "ios" and slot is not None and screenshot_sizes.SLOT_KIND[slot] not in apple_kinds(*source, classes):
        raise ValueError(f"{name}（{source[0]}×{source[1]}）は、--from で指定した枠「{slot}」の種類の端末の寸法ではありません。")
    if not sizes:
        if slot is not None and not fits_canvas(platform, slot, source, source, classes, play_rules):
            raise ValueError(f"{name}（{source[0]}×{source[1]}）は、枠「{slot}」の寸法の範囲に入りません。--size で範囲内の寸法を指定してください。")
        check_canvas(platform, source, source, classes, play_rules)
        return [source]
    fits = [canvas for canvas in sizes if fits_canvas(platform, slot, source, canvas, classes, play_rules)]
    if not fits:
        if len(sizes) == 1:
            check_canvas(platform, source, sizes[0], classes, play_rules)
        given = "、".join(f"{w}x{h}" for w, h in sizes)
        raise ValueError(f"{name}（{source[0]}×{source[1]}{'、枠 ' + slot if slot else ''}）に合う --size がありません（指定: {given}）。"
                         "その種類の端末の寸法を --size に加えるか、この画像を外してください（--pick）。")
    for canvas in fits:
        check_canvas(platform, source, canvas, classes, play_rules)
    return fits


# ---- placing one picture ---------------------------------------------------------------------------------------------

def word_boundaries(helper, captions, language):
    """{paragraph: [words]} for every paragraph of the captions of one language: where a line may break in Japanese,
    Chinese, Thai, Lao, Khmer and Burmese (the helper asks the system tokenizer). One call for the language."""
    texts = []
    for caption in captions:
        for kind in ("headline", "subtitle"):
            for part in layout.split_paragraphs(caption[kind]) if caption.get(kind) else ():
                if part and part not in texts:
                    texts.append(part)
    if not texts:
        return {}
    found = helper.segment([{"language": language, "texts": texts}])[0]
    words = {}
    for text, segments in zip(texts, found):
        if not isinstance(segments, list) or "".join(segments) != text:
            raise ValueError("描画の補助プログラムの文字の区切りが、キャプションの文と合いません。")
        words[text] = segments
    return words


def measure_items(captions, style, canvas, font_path, language, words=None):
    """The measuring request for every candidate size of every caption of one language at one canvas size."""
    short = min(canvas)
    items, index = [], {}
    for kind in ("headline", "subtitle"):
        texts = []
        for caption in captions:
            for piece in layout.piece_texts(caption[kind], words, language) if caption[kind] else ():
                if piece not in texts:
                    texts.append(piece)
        if not texts:
            continue
        part = style[kind]
        sizes = layout.candidate_sizes(round(part["size"] * short), math.ceil(part["min_size"] * short))
        for size in sizes:
            index[(kind, size)] = len(items)
            items.append({"font": font_spec(font_path, part["weight"]), "size": size, "language": language,
                          "texts": texts + ["x x", "xx"]})
    return items, index


def metrics_of(item, answer):
    texts = item["texts"]
    widths = dict(zip(texts, answer["widths"]))
    space = max(0.0, widths["x x"] - widths["xx"])
    missing = sorted({code for text, codes in zip(texts, answer["missing"]) if text not in ("x x", "xx") for code in codes})
    fallback = sorted({code for text, codes in zip(texts, answer["fallback"]) if text not in ("x x", "xx") for code in codes})
    return {"widths": widths, "space": space, "ascent": answer["ascent"], "descent": answer["descent"],
            "fonts": answer["fonts"], "missing": missing, "fallback": fallback}


def fit_caption(caption, style, canvas, metrics, label, room=None, words=None, language=None):
    """(chosen sizes and lines, height) at the largest sizes that fit, or ValueError saying why nothing fits. The headline
    and the subtitle shrink together, each never below its own smallest size. `room` is the (width, height) in pixels
    the text may take, for a layout other than a screenshot's. `words` and `language` say where a line may break
    (word_boundaries)."""
    width, height = canvas
    short = min(canvas)
    margin = style["margin"] * short
    limit = (room[0] if room else width - 2 * margin) * FIT_SAFETY
    tallest = room[1] if room else style["max_height"] * height
    kinds = [kind for kind in ("headline", "subtitle") if caption[kind]]
    sizes = {kind: layout.candidate_sizes(round(style[kind]["size"] * short), math.ceil(style[kind]["min_size"] * short))
             for kind in kinds}
    blocks = {kind: layout.paragraphs(caption[kind], words, language) for kind in kinds}
    steps = max(len(values) for values in sizes.values())
    reason = None
    for step in range(steps):
        chosen, total = {}, 0.0
        for kind in kinds:
            size = sizes[kind][min(step, len(sizes[kind]) - 1)]
            found = metrics[(kind, size)]
            lines = layout.balanced(blocks[kind], found["widths"], found["space"], limit)
            if lines is None:
                wide = layout.unbreakable(blocks[kind], found["widths"], limit)
                reason = f"折り返せない部分（{'」「'.join(wide)}）が、いちばん小さい文字でも1行に収まりません"
                break
            if len(lines) > style[kind]["max_lines"]:
                reason = f"{'見出し' if kind == 'headline' else '補足'}が{style[kind]['max_lines']}行に収まりません（{len(lines)}行になります）"
                break
            box = size * style["line_spacing"]
            total += box * len(lines) + (style["gap"] * short if kind == "subtitle" else 0)
            chosen[kind] = {"size": size, "lines": lines, "box": box, "metrics": found}
        else:
            if total <= tallest:
                return chosen, total
            reason = (f"文字の高さ（{round(total)}px）が、余白の内側の高さ（{round(tallest)}px）を超えます" if room else
                      f"文字の高さ（{round(total)}px）が、テンプレートの上限（画像の高さの{style['max_height']}）を超えます")
    raise ValueError(f"{label}のキャプションが、テンプレートのいちばん小さい文字でも収まりません。{reason}。"
                     "文面を短くするか、改行（\\n）の位置を変えるか、テンプレートの大きさを見直してください。省略や切り捨てはしません。")


def place(source, canvas, template, fitted, line_widths, language, platform, label, rules):
    """The scene for the helper and what was decided for one picture. `fitted` is fit_caption's answer, or None for a
    picture without a caption. Raises ValueError for a stop."""
    width, height = canvas
    short = min(canvas)
    margin = template["margin"] * short
    style = template["caption"]
    layers, texts, report = [], [], {}
    top, bottom = margin, height - margin
    if style and fitted:
        chosen, block = fitted
        rtl = layout.is_rtl(language)
        y = margin if style["position"] == "top" else height - margin - block
        area = 0.0
        boxes = []
        for kind in ("headline", "subtitle"):
            if kind not in chosen:
                continue
            part = chosen[kind]
            if kind == "subtitle":
                y += style["gap"] * short
            found = part["metrics"]
            lead = (part["box"] - (found["ascent"] + found["descent"])) / 2
            for line in part["lines"]:
                line_width = line_widths[(kind, part["size"], line)]
                x = layout.line_x(width, line_width, margin, style["align"], rtl)
                texts.append({"type": "text", "text": line, "font": None, "kind": kind, "size": part["size"],
                              "color": unit(style["color"]), "x": round(x, 3), "baseline": round(y + lead + found["ascent"], 3),
                              "rtl": rtl, "language": language})
                boxes.append((x, y, line_width, part["box"], kind, part["size"]))
                area += line_width * (found["ascent"] + found["descent"])
                y += part["box"]
        report.update(sizes={kind: chosen[kind]["size"] for kind in chosen},
                      lines={kind: len(chosen[kind]["lines"]) for kind in chosen},
                      text_share=round(area / (width * height), 4))
        if style["position"] == "top":
            top = margin + block + template["spacing"] * short
        else:
            bottom = height - margin - block - template["spacing"] * short
        report["contrast"] = contrast_report(boxes, template, style, canvas, label)
        tagline = rules.get("PLAY-SHOT-TAGLINE-SHARE")
        if platform == "android" and tagline and area / (width * height) > tagline["max_share"]:
            raise ValueError(f"{label}のキャプションが画像の{round(100 * area / (width * height), 1)}%を占めます。"
                             f"Google Playのページは、文字を画像の{round(100 * tagline['max_share'])}%以下にするよう求めています"
                             f"（{tagline['source_url']}、{tagline['verified_on']}確認）。文面を短くしてください。")
    device, scale, screen = device_layers(source, template, canvas, top, bottom, margin)
    layers = device + texts
    report["scale"] = round(scale, 4)
    report["device"] = source.get("device", "phone")
    report["screen_share"] = round(screen[2] * screen[3] / (width * height), 4)
    return layers, report


def contrast_report(boxes, template, style, canvas, label):
    worst = None
    for x, y, w, h, kind, size in boxes:
        large = size >= LARGE_TEXT * min(canvas) or (style[kind]["weight"] == "bold" and size >= LARGE_BOLD_TEXT * min(canvas))
        need = CONTRAST_LARGE if large else CONTRAST_NORMAL
        for color in background_colors(template["background"], canvas[0], canvas[1], (x, y, w, h)):
            ratio = contrast(style["color"], color)
            if worst is None or ratio / need < worst[0] / worst[1]:
                worst = (ratio, need, kind, color)
    ratio, need, kind, color = worst
    if ratio < need:
        raise ValueError(f"{label}の{'見出し' if kind == 'headline' else '補足'}の文字色と背景のコントラストが {ratio:.2f}:1 です。"
                         f"WCAG 2.1 の {need:g}:1（{'大きい文字' if need == CONTRAST_LARGE else '通常の文字'}）に届きません"
                         "（Launch Tower独自の読みやすさの基準で、ストアの規則ではありません）。文字色か背景色を変えてください。")
    return {"ratio": round(ratio, 2), "required": need}


def device_layers(source, template, canvas, top, bottom, margin):
    """The layers that draw the device (or the bare picture) inside the space between `top` and `bottom`, and the scale
    the picture is drawn at."""
    width, height = canvas
    short = min(canvas)
    frame = template["frame"]
    src_w, src_h = source["width"], source["height"]
    area_w, area_h = width - 2 * margin, bottom - top
    anchor_top = template["caption"] is None or template["caption"]["position"] == "top"
    if area_h <= 0 or area_w <= 0:
        raise ValueError("キャプションと余白で画像の高さを使い切り、アプリの画面を置く場所がありません。テンプレートを見直してください。")
    layers = []
    shadow = None
    values = frame["tablet"] if source.get("device") == "tablet" and frame.get("tablet") else frame
    if frame.get("shadow"):
        given = frame["shadow"]
        shadow = {"color": [round(v / 255, 6) for v in given["color"]], "blur": round(given["blur"] * short, 3),
                  "offset": [0, round(given["offset"] * short, 3)]}
    if frame["type"] == "image":
        fw, fh = frame["width"], frame["height"]
        sx, sy, sw, sh = frame["screen"]
        if abs((sw / sh) - (src_w / src_h)) > ASPECT_TOLERANCE * (src_w / src_h):
            raise ValueError(f"枠の画像の画面（{sw}×{sh}）と元の画像（{src_w}×{src_h}）の縦横比が合いません。"
                             "引き伸ばしや切り抜きはしないため、同じ縦横比の枠を使ってください。")
        g = min(area_w / fw, area_h / fh)
        fx = (width - fw * g) / 2
        fy = top if anchor_top else bottom - fh * g
        screen = [fx + sx * g, fy + sy * g, sw * g, sh * g]
        layers.append({"type": "image", "path": source["path"], "rect": rounded_rect(screen),
                       "radius": round(frame["screen_radius"] * short, 3)})
        layers.append({"type": "overlay", "path": frame["path"], "rect": rounded_rect([fx, fy, fw * g, fh * g])})
        return layers, screen[2] / src_w, screen
    bezel = values["bezel"] * short if frame["type"] == "generated" else 0.0
    scale = min((area_w - 2 * bezel) / src_w, (area_h - 2 * bezel) / src_h)
    if scale <= 0:
        raise ValueError("アプリの画面を置く場所がありません。テンプレートの余白や枠の太さを見直してください。")
    outer_w, outer_h = src_w * scale + 2 * bezel, src_h * scale + 2 * bezel
    ox = (width - outer_w) / 2
    oy = top if anchor_top else bottom - outer_h
    outer = [ox, oy, outer_w, outer_h]
    screen = [ox + bezel, oy + bezel, src_w * scale, src_h * scale]
    if frame["type"] == "generated":
        layers.append({"type": "rect", "rect": rounded_rect(outer), "radius": round(values["radius"] * short, 3),
                       "color": unit(frame["color"]), **({"shadow": shadow} if shadow else {})})
        radius = values["screen_radius"] * short
    else:
        radius = values["radius"] * short
        if shadow:
            layers.append({"type": "rect", "rect": rounded_rect(screen), "radius": round(radius, 3), "color": [0, 0, 0],
                           "shadow": shadow})
    layers.append({"type": "image", "path": source["path"], "rect": rounded_rect(screen), "radius": round(radius, 3)})
    return layers, scale, screen


def rounded_rect(rect):
    return [round(value, 3) for value in rect]


# ---- the PNG ---------------------------------------------------------------------------------------------------------

def up_filter(row, prior):
    """PNG filter 2 (Up) of one scanline: each byte minus the byte above, modulo 256, computed eight bits a lane at a time
    on whole integers so a 4,000 byte row costs a few integer operations."""
    size = len(row)
    if not prior:
        return row
    high = int.from_bytes(b"\x80" * size, "big")
    low = int.from_bytes(b"\x7f" * size, "big")
    full = (1 << (8 * size)) - 1
    a, b = int.from_bytes(row, "big"), int.from_bytes(prior, "big")
    result = ((a | high) - (b & low)) ^ ((a ^ (b ^ full)) & high)
    return result.to_bytes(size, "big")


def encode_png(width, height, rgb):
    """An 8-bit RGB PNG (colour type 2, no alpha) with an sRGB chunk and nothing that changes from run to run: no time, no
    text. The same pixels always give the same bytes with the same zlib."""
    stride = width * 3
    if len(rgb) != stride * height:
        raise ValueError("描画の結果の大きさが寸法と合いません。")
    body = bytearray()
    prior = b""
    for y in range(height):
        row = bytes(rgb[y * stride:(y + 1) * stride])
        body += b"\x02" + up_filter(row, prior) if prior else b"\x00" + row
        prior = row
    chunk = device_import.png_chunk
    data = PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    data += chunk(b"sRGB", b"\x00")
    data += chunk(b"IDAT", zlib.compress(bytes(body), 9))
    data += chunk(b"IEND", b"")
    if inspect_png(data) != (width, height, 2, False):
        raise ValueError("書き出したPNGを検算できませんでした。")
    return data


# ---- the run ---------------------------------------------------------------------------------------------------------

def check_out(out, workspace, root):
    """The output folder: new, or an existing empty folder, outside the workspace, the repository and any store pack."""
    path = Path(out).expanduser()
    if path.is_symlink():
        raise ValueError("出力先にリンクは指定できません。")
    resolved = path.resolve()
    device_capture.keep_out_of_guarded(resolved, workspace, root)
    if resolved.exists():
        if not resolved.is_dir():
            raise ValueError("出力先はフォルダにしてください。")
        if any(resolved.iterdir()):
            raise ValueError("出力先のフォルダが空ではありません。1回の加工の結果を1つのフォルダにまとめるため、新しいフォルダか空のフォルダを指定してください"
                             "（既存のファイルは上書きしません）。")
    elif not resolved.parent.is_dir():
        raise ValueError("出力先の親フォルダが見つかりません。")
    return resolved


def gather(folders, platform, locales, locale, locale_map, pick):
    """(capture roots, pictures to compose, names that were not taken). Each picture is a dict with its store locale,
    number, path, the name shown in messages and the pack folder named with `--from` (or None)."""
    table = store_locales.table()
    numbers = device_import.parse_pick(pick)
    mapping = device_import.parse_map(locale_map)
    roots, found, ignored = [], [], []
    many = len(folders) > 1
    used_map, used_locale = set(), False
    for slot, folder in folders:
        root = device_import.capture_folder(folder)
        if root in roots:
            raise ValueError(f"--from に同じ撮影フォルダが2回あります: {root}")
        roots.append(root)
        prefix = f"{root.name}/" if many else ""
        groups, skipped = device_import.discover(root)
        ignored.extend(prefix + name for name in skipped)
        given_locale, given_map = locale, mapping
        if many:
            # With several folders, --locale is for the folders without language folders and --locale-map for those with.
            flat = list(groups) == [None]
            given_locale = locale if flat else None
            given_map = {} if flat else {name: code for name, code in mapping.items() if name in groups}
            used_locale |= flat
            used_map |= set(given_map)
        assigned = device_import.assign_locales(groups, given_locale, given_map, locales, table, platform)
        for group, pictures in sorted(groups.items(), key=lambda item: item[0] or ""):
            if numbers:
                absent = [number for number in numbers if number not in pictures]
                if absent:
                    raise ValueError(f"--pick の {'・'.join(absent)} が、撮影フォルダ{prefix and '「' + root.name + '」'}"
                                     f"{'の「' + group + '」' if group else ''}にありません。")
            for number in (numbers or sorted(pictures)):
                found.append({"locale": assigned[group], "number": number, "path": pictures[number], "slot": slot,
                              "name": f"{prefix}{group + '/' if group else ''}{number}.png"})
    if many and locale is not None and not used_locale:
        raise ValueError("--locale は言語フォルダのない撮影フォルダの言語ですが、--from のどのフォルダも言語フォルダに分かれています。"
                         "--locale-map で言語ごとに指定してください。")
    unknown = sorted(set(mapping) - used_map) if many else []
    if unknown:
        raise ValueError(f"--locale-map の「{'」「'.join(unknown)}」は、--from のどの撮影フォルダの言語フォルダでもありません。")
    if not found:
        raise ValueError("加工する画像がありません。")
    return roots, found, ignored


def run(release_id, platform, locales, metadata, source, template_path, out, workspace, *, locale=None, locale_map=None,
        pick=None, size=None, font=None, helper=None, today=None):
    """Compose, check and write. Nothing is written unless every picture passed every check. `source` is one capture
    folder or a list of them (each may start with `<pack folder>=`), `size` one size or a list."""
    if platform not in ("ios", "android"):
        raise ValueError("加工できるのは、iOSとAndroid（Google Play）の対象版のスクリーンショットだけです。")
    template = load_template(template_path)
    font_path = check_font(font)
    sizes = parse_sizes(size)
    folders = parse_from(source, platform)
    out_path = check_out(out, workspace, ROOT)
    rules = load_rules()
    classes, problem = screenshot_sizes.size_classes(today)
    if platform == "ios" and problem:
        raise ValueError(problem)
    play_rules, play_problem = play_sizes.load_rules(today)
    if platform == "android" and play_problem:
        raise ValueError(play_problem)
    roots, pictures, ignored = gather(folders, platform, locales, locale, locale_map, pick)

    captions, caption_files = {}, {}
    if template["caption"]:
        for store_locale in sorted({item["locale"] for item in pictures}):
            captions[store_locale], caption_files[store_locale] = load_captions(metadata, store_locale)
        for item in pictures:
            if not captions[item["locale"]].get(item["number"], {}).get("headline"):
                raise ValueError(f"言語「{item['locale']}」のキャプションの原稿に、画像 {item['number']}（{item['name']}）の見出し（headline）がありません: "
                                 f"{caption_files[item['locale']]}\n本人が文面を書いてください。空のままにはせず、他の画像や言語の文面も流用しません。")
        fields = {f"{loc}/{number}.{kind}": captions[loc][number][kind]
                  for loc, number in sorted({(item["locale"], item["number"]) for item in pictures})
                  for kind in ("headline", "subtitle") if captions[loc][number][kind]}
        stops, warnings, claims = text_checks(fields, platform, rules)
        if stops:
            lines = [f"[{item['severity']}] {item['rule']} {item['field']}: {item['message']}" for item in stops]
            raise ValueError("キャプションの文面に、ストアで止められうる表現があります。直してから実行してください。\n" + "\n".join(lines))
    else:
        warnings, claims = [], []

    scratch = Path(tempfile.mkdtemp(prefix="storegate-compose-"))
    try:
        frame = template["frame"]
        if frame["type"] == "image":
            frame["path"] = str(scratch / "frame.png")
            Path(frame["path"]).write_bytes(frame["data"])
        sources, targets, used, blank, unchecked, scan_items = [], {}, set(), [], [], []
        for index, picture in enumerate(pictures):
            data = device_import.read_source(picture["path"])
            try:
                src_w, src_h, _, _ = inspect_png(data)
            except ValueError:
                raise ValueError(f"{picture['name']} をPNGとして読めません。") from None
            copy = scratch / f"source-{index:03d}.png"
            copy.write_bytes(data)
            fits = canvases_for(platform, picture["slot"], (src_w, src_h), sizes, classes, play_rules, picture["name"])
            used.update(fits)
            scan_items.append({"name": picture["name"], "path": str(copy), "languages": [picture["locale"]]})
            content = device_capture.check_content(copy)
            if content["state"] == "nearly_one_color":
                blank.append(f"{picture['name']}（{content['dominant_color']}が{content['dominant_share'] * 100:.2f}%）")
            elif content["state"] == "unchecked":
                unchecked.append(f"{picture['name']}（{content['message']}）")
            for canvas in fits:
                key = (canvas, picture["locale"], picture["number"])
                if key in targets:
                    raise ValueError(f"{targets[key]} と {picture['name']} が、同じ出力 {canvas[0]}x{canvas[1]}/{picture['locale']}/"
                                     f"{picture['number']}.png になります。枠ごと・寸法ごとに分けて実行してください。")
                targets[key] = picture["name"]
                sources.append({"locale": picture["locale"], "number": picture["number"], "name": picture["name"],
                                "path": str(copy), "origin": str(Path(picture["path"]).resolve()),
                                "slot": output_slot(platform, picture["slot"], canvas, classes),
                                "width": src_w, "height": src_h, "sha256": hashlib.sha256(data).hexdigest(), "canvas": canvas,
                                "device": device_of(platform, picture["slot"], (src_w, src_h), classes)})
        unused = [f"{w}x{h}" for w, h in sizes if (w, h) not in used]
        if unused:
            raise ValueError(f"--size の {'、'.join(unused)} に合う撮影画像がありません。その種類の端末の撮影フォルダを --from に加えるか、"
                             "--size から外してください。")
        helper = helper or compose_helper.Helper(workspace)
        scanned, scan_problem = scan_captures(helper, scan_items)
        planned = plan_all(sorted(sources, key=lambda item: (item["canvas"], item["locale"], item["number"])),
                           template, captions, font_path, platform, rules, helper)
        hidden, hidden_problem = check_hidden(planned, frame, helper)
        font_record = {"path": str(font_path), "sha256": builds.digest(font_path, cached=False)} if font_path else None
        written, rendered, entries = [], [], []
        for (item, (layers, report)), found in zip(planned, hidden):
            if found is not None:
                report["hidden_content"] = found
            scene = {"width": item["canvas"][0], "height": item["canvas"][1],
                     "background": scene_background(template["background"], item["canvas"]), "layers": layers}
            pixels = helper.render(scene)
            png = encode_png(item["canvas"][0], item["canvas"][1], pixels)
            if len(png) > OUTPUT_LIMIT:
                raise ValueError(f"{item['name']} を加工した画像が8 MiBを超えます（素材パックの検査の上限）。")
            relative = f"{item['canvas'][0]}x{item['canvas'][1]}/{item['locale']}/{item['number']}.png"
            fallback = report.pop("fallback", [])
            if item["name"] in scanned:
                report["text_in_capture"] = scanned[item["name"]]
            record = {"file": relative, "sha256": hashlib.sha256(png).hexdigest(), "bytes": len(png),
                      "width": item["canvas"][0], "height": item["canvas"][1], "locale": item["locale"],
                      "number": item["number"], "slot": item["slot"]}
            inputs = {"source": {"path": item["origin"], "sha256": item["sha256"]}, "template": template["file"],
                      "helper": compose_helper.version()}
            if template["caption"]:
                inputs["captions"] = {"path": str(caption_files[item["locale"]].resolve()), "number": item["number"],
                                      "sha256": caption_digest(captions[item["locale"]][item["number"]])}
            if frame["type"] == "image":
                inputs["frame"] = {"path": frame["source"], "sha256": frame["sha256"]}
            if font_record:
                inputs["font"] = font_record
            sidecar = relative[:-len(".png")] + SIDECAR_SUFFIX
            body = (json.dumps({"format": SHEET_FORMAT, "kind": "picture", "version": FORMAT_VERSION, "release": release_id,
                                "platform": platform, **record, "inputs": inputs, "checks": report},
                               ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
            rendered += [(relative, png), (sidecar, body)]
            entries.append({**record, "source": item["name"], "sidecar": sidecar,
                            "sidecar_sha256": hashlib.sha256(body).hexdigest(), "inputs": inputs})
            written.append({**record, "source": item["name"], "sidecar": sidecar, "source_sha256": item["sha256"], **report,
                            **({"fallback": fallback} if fallback else {})})

        notes = []
        if frame["type"] == "generated" and platform == "ios":
            notes.append(APPLE_FRAME_NOTE)
        if frame["type"] == "image":
            notes.append(IMAGE_FRAME_NOTE)
        picture_warnings = []
        if frame["type"] != "none" and platform == "android":
            rule = rules.get("PLAY-SHOT-DEVICE-IMAGERY")
            picture_warnings.append(PLAY_FRAME_NOTE + (f"（{rule['source_url']}、{rule['verified_on']}確認）" if rule else ""))
        enlarged = [item["file"] for item in written if item["scale"] > 1.0]
        if enlarged:
            picture_warnings.append("元の画像を撮った大きさより拡大して描いています（ぼやけて見えることがあります）: " + "、".join(enlarged))
        small = [f"{item['file']}（{item['screen_share'] * 100:.0f}%）" for item in written if item["screen_share"] < APP_IN_USE_SHARE]
        if small:
            rule = rules.get("APPLE-2.3.3-APP-IN-USE")
            cited = (f"Appleは、スクリーンショットでアプリを使っている様子を見せるよう求めています（2.3.3、{rule['source_url']}、"
                     f"{rule['verified_on']}確認）。" if platform == "ios" and rule else "")
            picture_warnings.append(f"アプリの画面が画像の{APP_IN_USE_SHARE * 100:.0f}%未満です: {'、'.join(small)}。{cited}"
                                    "この割合はLaunch Tower独自の目安で、ストアの数値ではありません。背景や文字に比べて画面が小さすぎないか確かめてください。")
        if blank:
            picture_warnings.append(f"元の画像が、ほぼ1色（同じ1色が全体の{device_capture.NEARLY_ONE_COLOR * 100:g}%以上）でした: {'、'.join(blank)}。"
                                    "起動画面や、描画の前に撮った画面かもしれません。アプリを使っている画面か確かめてください。")
        if unchecked:
            notes.append("ほぼ1色かどうかを確かめられなかった元の画像: " + "、".join(unchecked))
        picture_warnings += scan_warnings(scanned, platform, rules)
        if scan_problem:
            notes.append(scan_problem)
        picture_warnings += hidden_warnings(written, frame)
        if hidden_problem:
            notes.append(hidden_problem)
        fallback = sorted({code for item in written for code in item.pop("fallback", [])})
        if fallback:
            picture_warnings.append("指定したフォントにない文字を、別のフォントで描きました（見た目が混ざります）: " + "、".join(fallback))
        all_warnings = picture_warnings + [f"[{item['severity']}] {item['rule']} {item['field']}: {item['message']}" for item in warnings]
        sheet = {"format": SHEET_FORMAT, "kind": "sheet", "version": FORMAT_VERSION, "release": release_id, "platform": platform,
                 "helper": compose_helper.version(), "template": template["file"], "items": entries, "warnings": all_warnings,
                 "notes": notes}
        sheet_bytes = (json.dumps(sheet, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
        rendered.append((SHEET_FILE, sheet_bytes))
        rendered.append((CONTACT_SHEET, contact_sheet(sheet, captions).encode()))
        write_all(out_path, rendered)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    result = {"release": release_id, "out": str(out_path), "sources": [str(root) for root in roots],
              "template": template["file"]["path"], "helper": compose_helper.version(), "written": written,
              "sheet": str(out_path / SHEET_FILE), "contact_sheet": str(out_path / CONTACT_SHEET),
              "warnings": all_warnings, "claims": claims, "notes": notes, "next": NEXT,
              "text_scan": {"state": "unchecked" if scan_problem else "checked", "captures": len(scan_items),
                            "findings": sum(len(found) for found in scanned.values())},
              "hidden_check": {"state": "unchecked" if hidden_problem else "checked", "pictures": len(written),
                               "findings": sum(len(item.get("hidden_content") or []) for item in written)}}
    if caption_files:
        result["captions"] = {loc: str(path) for loc, path in caption_files.items()}
    if ignored:
        result["ignored"] = ignored[:device_import.IGNORED_SHOWN]
    return result


def scan_captures(helper, items):
    """({capture name: [{kind, box}]}, problem or None). The text in each capture is read once, before it is framed; a
    failure to read it is reported and does not stop the run, because these are warnings only."""
    if not items:
        return {}, None
    try:
        answers = helper.scan([{"path": item["path"], "languages": item["languages"]} for item in items], SCAN_RULES)
    except ValueError:
        return {}, ("元の画像の文字を読み取れませんでした（Vision）。メールアドレス・電話番号・仮の文言が写っていないかを、"
                    "contact-sheet.html で自分で確かめてください。")
    return {item["name"]: answer["findings"] for item, answer in zip(items, answers)}, None


def scan_warnings(scanned, platform, rules):
    """One warning per capture in which the helper found something, with each place as pixels of the capture. The text
    itself is never shown: only what kind of text it looks like and where it is."""
    lines = []
    for name, findings in sorted(scanned.items()):
        if not findings:
            continue
        places = "、".join(f"{SCAN_LABEL[item['kind']]}（x={item['box'][0]}, y={item['box'][1]}, 幅{item['box'][2]}, "
                          f"高さ{item['box'][3]} px）" for item in findings[:SCAN_SHOWN])
        more = f" ほか{len(findings) - SCAN_SHOWN}か所" if len(findings) > SCAN_SHOWN else ""
        cited = []
        if platform == "ios":
            kinds = {item["kind"] for item in findings}
            for rule_id, wanted, label in (("APPLE-2.3.9-FICTIONAL-ACCOUNT", {"email", "phone"}, "実在の人のデータではなく架空のアカウント情報を写すよう求めています（2.3.9"),
                                           ("APPLE-2.1-NO-PLACEHOLDER", {"placeholder"}, "仮の文言を提出前に消すよう求めています（2.1")):
                rule = rules.get(rule_id)
                if rule and kinds & wanted:
                    cited.append(f"Appleは、{label}、{rule['source_url']}、{rule['verified_on']}確認）。")
        lines.append(f"元の画像 {name} に、{places}{more}が写っています（位置は元の画像の画素。文字列そのものは表示しません）。"
                     + "".join(cited) + "文字の種類と位置はLaunch Tower独自の読み取りの目安で、誤検出もあります。開いて確かめ、実在の人のデータや"
                     "仮の文言なら、架空のデータで撮り直してください。")
    return lines


def hidden_runs(layers, width, height, frame_alpha=None):
    """{row: [(start, end), ...]}: the pixels of a `width` x `height` capture the scene hides, row by row. The capture's
    layer (`image`) gives its place on the canvas and its corner radius, as the helper draws it (the radius at most half
    the shorter side); `frame_alpha`, for a frame picture, is (the alpha of the frame picture's screen area as rows of
    bytes, the screen's width and height in the frame picture's pixels)."""
    image = next(layer for layer in layers if layer["type"] == "image")
    _, _, w, h = image["rect"]
    kx, ky = w / width, h / height
    radius = min(image.get("radius") or 0.0, w / 2, h / 2)
    rows = {}

    def add(row, start, end):
        if end > start:
            rows.setdefault(row, []).append((start, end))

    if radius > 0:
        for row in range(height):
            v = (row + 0.5) * ky
            dv = max(radius - v, radius - (h - v))
            if dv <= 0:
                continue
            # A centre at u (output pixels from the near edge) is cut when hypot(radius - u, dv) > radius + margin.
            reach = radius - math.sqrt((radius + HIDDEN_MARGIN) ** 2 - dv * dv)
            count = math.ceil(reach / kx - 0.5) if reach > 0 else 0
            count = max(0, min(count, width))
            add(row, 0, count)
            add(row, width - count, width)
    if frame_alpha is not None:
        alpha, screen_w, screen_h = frame_alpha
        opaque = {}
        pattern = re.compile(rb"[\x%02x-\xff]+" % HIDDEN_ALPHA)
        for row in range(height):
            line = min(screen_h - 1, int((row + 0.5) * screen_h / height))
            if line not in opaque:
                opaque[line] = [(found.start(), found.end()) for found in pattern.finditer(alpha[line])]
            for a, b in opaque[line]:
                add(row, max(0, math.ceil(a * width / screen_w - 0.5)), min(width, math.ceil(b * width / screen_w - 0.5)))
    merged_rows = {}
    for row, spans in rows.items():
        spans.sort()
        joined = [list(spans[0])]
        for start, end in spans[1:]:
            if start <= joined[-1][1]:
                joined[-1][1] = max(joined[-1][1], end)
            else:
                joined.append([start, end])
        merged_rows[row] = [(start, end) for start, end in joined if end > start]
    return {row: spans for row, spans in merged_rows.items() if spans}


def hidden_places(runs, width, height):
    """{place: {"runs": [(row, start, end)], "rect": [x, y, width, height]}}: the hidden pixels grouped by where they are
    in the capture, the corners and the edges of a 3 x 3 grid, each with the rectangle that holds them."""
    cuts_x, cuts_y = (width // 3, width - width // 3), (height // 3, height - height // 3)
    places = {}
    for row, spans in sorted(runs.items()):
        band = 0 if row < cuts_y[0] else 2 if row >= cuts_y[1] else 1
        for start, end in spans:
            for column, (low, high) in enumerate(((0, cuts_x[0]), (cuts_x[0], cuts_x[1]), (cuts_x[1], width))):
                a, b = max(start, low), min(end, high)
                if b > a:
                    places.setdefault(PLACES[band][column], []).append((row, a, b))
    found = {}
    for place, pieces in places.items():
        x0, x1 = min(a for _, a, _ in pieces), max(b for _, _, b in pieces)
        y0, y1 = pieces[0][0], pieces[-1][0] + 1
        found[place] = {"runs": pieces, "rect": [x0, y0, x1 - x0, y1 - y0]}
    return found


def hidden_findings(places, pixels):
    """[{place, box, pixels}]: in each place, the hidden pixels that differ from that place's most common colour, with
    the box that holds them in the capture's pixels. `pixels` are the RGBA bytes of each place's rectangle, in the order
    of `places`. Only where and how many: what the pixels show is never described."""
    findings = []
    for (place, entry), data in zip(places.items(), pixels):
        x0, y0, w, _ = entry["rect"]
        colors = []
        for row, start, end in entry["runs"]:
            offset = ((row - y0) * w + (start - x0)) * 4
            line = data[offset:offset + (end - start) * 4]
            colors += [(start + index, row, line[index * 4:index * 4 + 3]) for index in range(end - start)]
        common = Counter(color for _, _, color in colors).most_common(1)[0][0]
        differ = [(x, y) for x, y, color in colors if max(abs(a - b) for a, b in zip(color, common)) > HIDDEN_TOLERANCE]
        if len(differ) >= HIDDEN_MIN_PIXELS:
            xs, ys = [x for x, _ in differ], [y for _, y in differ]
            findings.append({"place": place, "box": [min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1],
                             "pixels": len(differ)})
    order = [place for band in PLACES for place in band]
    return sorted(findings, key=lambda item: order.index(item["place"]))


def check_hidden(planned, frame, helper):
    """([findings of each planned picture], problem or None). What the frame hides of each capture is worked out from the
    picture's layers; the helper only reads the pixels there. A failure to read them is reported and does not stop the
    run, because this is a warning only."""
    try:
        frame_alpha = None
        if frame["type"] == "image":
            sx, sy, sw, sh = frame["screen"]
            data = helper.pixels([{"path": frame["path"], "rects": [[sx, sy, sw, sh]]}])[0][0]
            alpha = data[3::4]
            frame_alpha = ([alpha[row * sw:(row + 1) * sw] for row in range(sh)], sw, sh)
        places = [hidden_places(hidden_runs(layers, item["width"], item["height"], frame_alpha), item["width"], item["height"])
                  for item, (layers, _) in planned]
        asked = [{"path": item["path"], "rects": [entry["rect"] for entry in found.values()]}
                 for (item, _), found in zip(planned, places) if found]
        answers = iter(helper.pixels(asked)) if asked else iter(())
        return [hidden_findings(found, next(answers)) if found else [] for found in places], None
    except ValueError:
        return [None] * len(planned), ("元の画像のうち枠や角丸で隠れる部分を読めませんでした。各画像の四隅と枠の縁で、時刻や電池などの表示が"
                                       "欠けていないかを contact-sheet.html で自分で確かめてください。")


def hidden_warnings(written, frame):
    """One warning per picture in which the frame hides something of the capture, with each place as pixels of the
    capture. What the hidden pixels show is never said: only where they are and how many differ from the background."""
    cause = "枠の画像や画面の角丸" if frame["type"] == "image" else "画面の角丸"
    lines = []
    for item in written:
        found = item.get("hidden_content")
        if not found:
            continue
        places = "、".join(f"{PLACE_LABEL[entry['place']]}（x={entry['box'][0]}, y={entry['box'][1]}, 幅{entry['box'][2]}, "
                          f"高さ{entry['box'][3]} px、背景と違う画素{entry['pixels']}個）" for entry in found)
        lines.append(f"{item['file']}（元の画像 {item['source']}）で、{cause}が元の画像の中身を隠しています: {places}。"
                     "位置は元の画像の画素で、隠れた部分のうち、その場所で最も多い色と違う画素の範囲です。時刻や電池などの表示が欠けていないか、"
                     "開いて確かめてください。" + HIDDEN_ADVICE[frame["type"]] + "写真や模様が角まで広がる画面なら、隠れても差し支えないことがあります。"
                     "この判定はLaunch Tower独自の目安で、ストアの規則ではありません。")
    return lines


def contact_sheet(sheet, captions):
    """One static page with every picture of the run, by language and size, its caption as text and what was measured.
    Nothing is loaded from elsewhere: the pictures are the files beside it."""
    from html import escape
    rows = []
    by_locale = {}
    for item in sheet["items"]:
        by_locale.setdefault(item["locale"], []).append(item)
    for locale, items in sorted(by_locale.items()):
        cards = []
        for item in sorted(items, key=lambda entry: (entry["number"], entry["width"], entry["height"])):
            caption = captions.get(locale, {}).get(item["number"], {})
            text = "".join(f"<p class=\"{kind}\">{escape(caption[kind]).replace(chr(10), '<br>')}</p>"
                           for kind in ("headline", "subtitle") if caption.get(kind))
            checks = [f"{item['width']}×{item['height']}"]
            if item.get("slot"):
                checks.append(f"枠 {escape(item['slot'])}")
            cards.append(f"<figure><a href=\"{escape(item['file'])}\"><img src=\"{escape(item['file'])}\" alt=\"{escape(item['file'])}\" "
                         f"loading=\"lazy\"></a><figcaption><code>{escape(item['file'])}</code> {escape(' ・ '.join(checks))}"
                         f"<br>元: <code>{escape(item['source'])}</code>{text}</figcaption></figure>")
        rows.append(f"<section><h2>{escape(locale)}</h2><div class=\"grid\">{''.join(cards)}</div></section>")
    warnings = "".join(f"<li>{escape(line)}</li>" for line in sheet["warnings"]) or "<li>なし</li>"
    notes = "".join(f"<li>{escape(line)}</li>" for line in sheet["notes"])
    return ("<!DOCTYPE html>\n<html lang=\"ja\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>{escape(sheet['release'])} のスクリーンショット</title><style>"
            "body{font-family:-apple-system,'Hiragino Sans',sans-serif;margin:24px;color:#1c1c1e;background:#fff}"
            ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:20px}"
            "figure{margin:0}img{width:100%;height:auto;border:1px solid #d1d1d6;border-radius:8px}"
            "figcaption{font-size:13px;line-height:1.5;margin-top:6px}code{font-size:12px}"
            ".headline{font-weight:600;margin:4px 0 0}.subtitle{margin:2px 0 0;color:#3a3a3c}"
            "</style></head><body>"
            f"<h1>{escape(sheet['release'])} のスクリーンショット（{len(sheet['items'])}枚）</h1>"
            "<p>この一覧の画像を1枚ずつ見て、文字の折り返し・読みやすさ・アプリの画面が見えているか・個人情報や仮のデータが写っていないかを"
            "確かめてください。取り込むときは <code>device-capture import &lt;ID&gt; --from &lt;このフォルダ&gt;</code> で計画を出し、"
            "表示された確認値を <code>--reviewed</code> に付けます。1つの値で、この一覧の全部を取り込みます。</p>"
            f"<h2>警告</h2><ul>{warnings}</ul>" + (f"<h2>注記</h2><ul>{notes}</ul>" if notes else "") +
            "".join(rows) + "</body></html>\n")


def scene_background(background, canvas):
    if background["type"] == "solid":
        return {"type": "solid", "color": unit(background["color"])}
    start, end = layout.gradient_line(canvas[0], canvas[1], background["angle"])
    return {"type": "gradient", "colors": [unit(color) for color in background["colors"]],
            "start": [round(v, 3) for v in start], "end": [round(v, 3) for v in end]}


def plan_all(sources, template, captions, font_path, platform, rules, helper):
    """[(source, (layers, report))] for every picture: one measuring call per language and canvas size for the candidate
    sizes, one for the chosen lines. Raises ValueError for the first stop."""
    style = template["caption"]
    planned = []
    groups, words = {}, {}
    for item in sources:
        groups.setdefault((item["locale"], item["canvas"]), []).append(item)
    for (store_locale, canvas), items in sorted(groups.items()):
        metrics, line_widths, fonts = {}, {}, []
        chosen_captions = {}
        if style:
            chosen_captions = {item["number"]: captions[store_locale][item["number"]] for item in items}
            if store_locale not in words:
                numbers = sorted({source["number"] for source in sources if source["locale"] == store_locale})
                words[store_locale] = word_boundaries(helper, [captions[store_locale][number] for number in numbers],
                                                      store_locale)
            requests, index = measure_items(list(chosen_captions.values()), style, canvas, font_path, store_locale,
                                            words[store_locale])
            answers = helper.measure(requests)
            for key, position in index.items():
                metrics[key] = metrics_of(requests[position], answers[position])
            missing = sorted({code for found in metrics.values() for code in found["missing"]})
            if missing:
                raise ValueError(f"言語「{store_locale}」のキャプションに、フォントで描けない文字があります（{'、'.join(missing)}）。"
                                 "文字を変えるか、その文字を含むフォントを --font で指定してください。")
            fitted = {}
            for item in items:
                label = f"「{store_locale}」の画像 {item['number']}"
                fitted[item["number"]] = fit_caption(chosen_captions[item["number"]], {**style, "margin": template["margin"]},
                                                     canvas, metrics, label, words=words[store_locale], language=store_locale)
            wanted = {}
            for chosen, _ in fitted.values():
                for kind, part in chosen.items():
                    wanted.setdefault((kind, part["size"]), [])
                    for line in part["lines"]:
                        if line not in wanted[(kind, part["size"])]:
                            wanted[(kind, part["size"])].append(line)
            keys = sorted(wanted)
            requests = [{"font": font_spec(font_path, style[kind]["weight"]), "size": size, "language": store_locale,
                         "texts": wanted[(kind, size)]} for kind, size in keys]
            for (kind, size), request, answer in zip(keys, requests, helper.measure(requests)):
                for text, measured in zip(request["texts"], answer["widths"]):
                    line_widths[(kind, size, text)] = measured
            fonts = sorted({name for found in metrics.values() for name in found["fonts"]})
        for item in items:
            label = f"「{store_locale}」の画像 {item['number']}"
            layers, report = place(item, canvas, template, fitted.get(item["number"]) if style else None, line_widths,
                                   store_locale, platform, label, rules)
            for layer in layers:
                if layer["type"] == "text":
                    layer["font"] = font_spec(font_path, style[layer.pop("kind")]["weight"])
            if style:
                report["fonts"] = fonts
                report["fallback"] = sorted({code for found in metrics.values() for code in found["fallback"]})
            planned.append((item, (layers, report)))
    return planned


def write_all(out, rendered):
    """Write every file, never over an existing one. On any failure, what this run made is removed again."""
    made_files, made_folders = [], []
    try:
        if not out.exists():
            out.mkdir()
            made_folders.append(out)
        for relative, data in rendered:
            target = out / relative
            folder = out
            for part in Path(relative).parent.parts:
                folder = folder / part
                if folder.is_symlink():
                    raise ValueError(f"出力先の中の「{part}」がリンクです。リンクの先には書き込みません。")
                if not folder.exists():
                    folder.mkdir()
                    made_folders.append(folder)
            with open(target, "xb") as handle:
                made_files.append(target)
                handle.write(data)
            if target.read_bytes() != data:
                raise ValueError(f"書き込んだ画像を読み戻せませんでした: {relative}")
    except BaseException:
        for path in reversed(made_files):
            path.unlink(missing_ok=True)
        for path in reversed(made_folders):
            try:
                path.rmdir()
            except OSError:
                pass
        raise


# ---- the record, read back -------------------------------------------------------------------------------------------

def read_sheet(folder, release_id, platform):
    """The pictures of a `render` folder, for `device-capture import`. Everything is checked against the sheet and each
    picture's record before anything is planned: a picture the sheet does not list, a listed one that is missing or
    changed, or a record that does not match stops it, so only pictures whose origin is written down are taken."""
    folder = Path(folder)
    path = folder / SHEET_FILE
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"加工の記録 {SHEET_FILE} がありません（リンクは使えません）。")
    raw = path.read_bytes()
    if len(raw) > SHEET_LIMIT:
        raise ValueError(f"加工の記録 {SHEET_FILE} が大きすぎます。")
    try:
        sheet = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError(f"加工の記録 {SHEET_FILE} をJSONとして読めません。") from None
    if (not isinstance(sheet, dict) or sheet.get("format") != SHEET_FORMAT or sheet.get("kind") != "sheet"
            or sheet.get("version") != FORMAT_VERSION or not isinstance(sheet.get("items"), list)):
        raise ValueError(f"{SHEET_FILE} は、screenshot-compose render が書いた記録の形ではありません。")
    if sheet.get("release") != release_id:
        raise ValueError(f"この加工フォルダは、対象版「{sheet.get('release')}」のために作られました。キャプションの原稿が対象版ごとに"
                         "違うため、別の対象版には取り込みません。この対象版で screenshot-compose render をやり直してください。")
    if sheet.get("platform") != platform:
        raise ValueError("この加工フォルダは、別のストアの対象版のために作られました。")
    listed, items = {}, []
    for entry in sheet["items"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("file"), str) or not isinstance(entry.get("inputs"), dict):
            raise ValueError(f"{SHEET_FILE} に不正な項目があります。")
        match = OUTPUT_NAME.fullmatch(entry["file"])
        sidecar = entry["file"][:-len(".png")] + SIDECAR_SUFFIX
        if (match is None or entry.get("sidecar") != sidecar or (int(match[1]), int(match[2])) != (entry.get("width"), entry.get("height"))
                or match[3] != entry.get("locale") or match[4] != entry.get("number") or entry["file"] in listed):
            raise ValueError(f"{SHEET_FILE} の項目 {entry['file']} が、出力の名前の決まりと合いません。")
        if entry.get("slot") is not None and entry["slot"] not in [*device_import.SLOT_CHOICES[platform], *SHEET_ONLY_SLOTS[platform]]:
            raise ValueError(f"{SHEET_FILE} の項目 {entry['file']} の枠が不正です。")
        listed[entry["file"]] = entry
        listed[sidecar] = None
    ignored = []
    for directory, folders, files in os.walk(folder):
        for name in sorted(folders + files):
            full = Path(directory) / name
            relative = full.relative_to(folder).as_posix()
            if full.is_symlink():
                raise ValueError(f"加工フォルダの中にリンクがあります: {relative}。リンクの先は読みません。")
            if full.is_dir() or relative in (SHEET_FILE, CONTACT_SHEET) or relative in listed:
                continue
            if name.lower().endswith(".png"):
                raise ValueError(f"加工の記録にない画像があります: {relative}。記録のない画像は、由来をたどれないため取り込みません。"
                                 "加工フォルダに画像を足さず、screenshot-compose render をやり直してください。")
            ignored.append(relative)
    for entry in listed.values():
        if entry is None:
            continue
        picture, sidecar = folder / entry["file"], folder / entry["sidecar"]
        if not picture.is_file() or not sidecar.is_file():
            raise ValueError(f"加工の記録にある {entry['file']} か、その記録 {entry['sidecar']} がありません。")
        if builds.digest(picture, cached=False) != entry.get("sha256"):
            raise ValueError(f"{entry['file']} が、加工した後に変わっています。変えた画像は由来をたどれないため取り込みません。"
                             "screenshot-compose render をやり直してください。")
        body = sidecar.read_bytes()
        if hashlib.sha256(body).hexdigest() != entry.get("sidecar_sha256"):
            raise ValueError(f"{entry['sidecar']} が、加工した後に変わっています。")
        record = json.loads(body)
        if record.get("inputs") != entry["inputs"] or record.get("sha256") != entry["sha256"]:
            raise ValueError(f"{entry['sidecar']} と {SHEET_FILE} の記録が合いません。")
        items.append({"path": picture, "file": entry["file"], "locale": entry["locale"], "number": entry["number"],
                      "slot": entry.get("slot"), "width": entry["width"], "height": entry["height"],
                      "composed": {"sheet_sha256": hashlib.sha256(raw).hexdigest(), **entry["inputs"]}})
    if not items:
        raise ValueError(f"{SHEET_FILE} に画像がありません。")
    contact = folder / CONTACT_SHEET
    return {"sha256": hashlib.sha256(raw).hexdigest(), "items": items, "ignored": ignored,
            "contact_sheet": str(contact) if contact.is_file() else None}


def input_changes(inputs):
    """(changed, missing): the inputs of one composed picture that differ from its record, and those that cannot be read.
    The capture, the template, the frame picture and the font are compared by hash; the caption by the hash of that
    picture's own entry, so editing another picture's caption leaves this one current."""
    changed, missing = [], []
    for key in ("source", "template", "frame", "font", "icon"):
        given = inputs.get(key)
        if not isinstance(given, dict):
            continue
        path = Path(str(given.get("path", "")))
        if not path.is_file():
            missing.append(key)
        elif builds.digest(path) != given.get("sha256"):
            changed.append(key)
    given = inputs.get("captions")
    if isinstance(given, dict):
        path = Path(str(given.get("path", "")))
        if not path.is_file():
            missing.append("captions")
        else:
            try:
                entry = read_captions_file(path).get(given.get("number"))
            except ValueError:
                entry = None
            if entry is None or caption_digest(entry) != given.get("sha256"):
                changed.append("captions")
    for key, read in (("name", lambda path: clean(path.read_text(encoding="utf-8"))), ("catchphrase", read_feature_entry)):
        given = inputs.get(key)
        if not isinstance(given, dict):
            continue
        path = Path(str(given.get("path", "")))
        if not path.is_file():
            missing.append(key)
            continue
        try:
            value = read(path)
        except (OSError, UnicodeDecodeError, ValueError):
            value = object()
        if not isinstance(value, (str, type(None))) or text_digest(value) != given.get("sha256"):
            changed.append(key)
    return changed, missing


def composed_report(pack):
    """For the screenshots check of `resume`: the pictures in the pack that `render` made, and which of them were drawn
    from a capture, a caption or a template that changed after the import. {} when the pack holds none."""
    if not pack:
        return {}
    try:
        manifest = json.loads((Path(pack).resolve() / MANIFEST).read_text(encoding="utf-8"))
        images = manifest["images"]
        if not isinstance(images, list):
            return {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    current, stale, unknown = 0, [], []
    for entry in images:
        if not isinstance(entry, dict) or not isinstance(entry.get("composed"), dict) or not isinstance(entry.get("file"), str):
            continue
        changed, missing = input_changes(entry["composed"])
        if changed:
            stale.append({"file": entry["file"], "changed": changed})
        elif missing:
            unknown.append({"file": entry["file"], "missing": missing})
        else:
            current += 1
    if not (current or stale or unknown):
        return {}
    return {"current": current, "stale": stale, "unknown": unknown}


def composed_lines(report):
    """The lines the screenshots check of `resume` adds for `composed_report`."""
    lines = []
    if report.get("stale"):
        shown = "、".join(f"{Path(item['file']).name}（{'・'.join(INPUT_LABEL[key] for key in item['changed'])}）"
                         for item in report["stale"][:10])
        more = f" ほか{len(report['stale']) - 10}枚" if len(report["stale"]) > 10 else ""
        lines.append(f"加工した画像のうち、元が取り込んだ後に変わったもの: {shown}{more}。screenshot-compose render（フィーチャー"
                     "グラフィックは feature）で作り直し、device-capture import --from <作り直したフォルダ> --replace-stale で計画を見て"
                     "から、--reviewed <値> を付けて差し替えてください（古い画像は .bak として残します）。")
    if report.get("unknown"):
        shown = "、".join(f"{Path(item['file']).name}（{'・'.join(INPUT_LABEL[key] for key in item['missing'])}）"
                         for item in report["unknown"][:10])
        lines.append(f"加工した画像の元が見つからず、変わったかを確かめられないもの: {shown}。")
    return lines
