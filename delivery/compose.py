"""`screenshot-compose render`: store screenshots with a background, a device frame and a caption, drawn from the pictures
`device-capture shot` wrote. Standard library only; the drawing is done by a small Swift helper (compose_helper.py).

What it reads: the capture folder (`NN.png`, or one folder per language), a template (JSON, docs/SCREENSHOT-COMPOSE.md),
the caption copy in the listing folder (`listing/<platform>/<locale>/screenshot_captions.json`) and, when given, a font
file and a frame picture of the person's own. What it writes: new PNG files in a new or empty `--out` folder, outside the
StoreGate workspace, the repository and any store pack, as `<out>/<width>x<height>/<locale>/NN.png`. The capture pictures
are never changed, nothing goes into a pack, and nothing is sent anywhere.

What stops a run before anything is written:
  - a language whose caption copy is missing, or a picture with no headline (nothing is filled in or translated);
  - a caption the wording rules of scripts/metadata-audit.py mark high (rankings, prices, other platforms, placeholders,
    profanity), or a price (StoreGate's reading of Apple 2.3.7 and Google Play's Metadata policy);
  - a caption that does not fit at the smallest size the template allows (it is never cut short and gets no ellipsis);
  - a character the font cannot draw;
  - text whose contrast with the background is below WCAG 2.1's 4.5:1 (3:1 for large text), or text smaller than
    StoreGate's floor (both are StoreGate's own readability criteria, not store rules);
  - on Google Play, captions that cover more than the share of the picture Google's page allows;
  - an output size the store does not list (Apple) or that falls outside its ranges (Google Play), a source of another
    kind of device than the output (Apple), or a PNG over the 8 MiB the pack check accepts.
Everything else (emoji, ALL CAPS, words Google asks to avoid, a frame on Google Play pictures, a source drawn larger than
it was taken, counts to check) comes back as a warning or a note."""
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
from datetime import date
from pathlib import Path

import compose_helper
import compose_layout as layout
import device_capture
import device_import
import play_sizes
import screenshot_sizes
import store_locales
from assets import PNG, inspect_png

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

# StoreGate's own readability criteria, not store rules. Sizes are shares of the picture's shorter side: on a phone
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
FRAME_KEYS = {"generated": {"type", "color", "bezel", "radius", "screen_radius", "shadow"},
              "image": {"type", "path", "screen", "screen_radius"},
              "none": {"type", "radius", "shadow"}}
NEXT = ("出力した画像を自分で開き、文字の折り返し・読みやすさ・アプリの画面が見えているかを確かめてください。"
        "この段階ではストアの素材パックには入れていません。")
APPLE_FRAME_NOTE = ("生成した枠は、角の丸い板と画面だけを描きます（ノッチ・ボタンなど特定の機種の細部は描きません）。"
                    "Appleのマーケティングのガイドラインは、Apple製品を模した画像を認めず、汎用の端末にはApple固有の細部を入れないよう求めています。"
                    "App Storeのスクリーンショットに当てはまるかはそのページに書かれていないため、本人が判断してください。")
IMAGE_FRAME_NOTE = ("枠の画像は本人が用意したものです。その画像を使う権利（端末メーカーの製品画像の利用条件を含む）の確認は、本人の責任です。"
                    "StoreGateは端末メーカーの画像を同梱も取得もしません。")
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
    background = only(given.get("background", base["background"]), {"type", "color", "colors", "angle"}, "background")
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
    result = {"version": FORMAT_VERSION, "background": background,
              "margin": share(template["margin"], "margin", 0, 0.25),
              "spacing": share(template["spacing"], "spacing", 0, 0.25),
              "frame": load_frame(template["frame"], path.parent), "caption": None}
    if template.get("caption") is not None:
        result["caption"] = load_caption_style(template["caption"])
    return result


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
            raise ValueError(f"テンプレートの caption.{kind}.min_size（{floor}）が、StoreGateの読みやすさの下限 {FLOOR[kind]}"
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
    if kind == "generated":
        return {"type": kind, "color": parse_color(frame["color"], "frame.color"),
                "bezel": share(frame["bezel"], "frame.bezel", 0, 0.1), "radius": share(frame["radius"], "frame.radius", 0, 0.3),
                "screen_radius": share(frame["screen_radius"], "frame.screen_radius", 0, 0.3), "shadow": shadow}
    if kind == "none":
        return {"type": kind, "radius": share(frame["radius"], "frame.radius", 0, 0.3), "shadow": shadow}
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
            "sha256": hashlib.sha256(data).hexdigest(), "name": picture.name}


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
    data = read_json(path, f"言語「{locale}」のキャプションの原稿")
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
    return captions, path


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


# A price or a price promotion in the picture. StoreGate's own pattern for Apple 2.3.7 ("Screenshots should not include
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
                     "検証できない主張に当たりうる語（Apple 2.3.14。語はStoreGateがGoogle Playの挙げる語から選んだ目安）")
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


def apple_kinds(width, height, classes):
    return {item["kind"] for item in screenshot_sizes.classify(width, height, None, classes) if item["kind"] in ("iphone", "ipad")}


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


# ---- placing one picture ---------------------------------------------------------------------------------------------

def measure_items(captions, style, canvas, font_path, language):
    """The measuring request for every candidate size of every caption of one language at one canvas size."""
    short = min(canvas)
    items, index = [], {}
    for kind in ("headline", "subtitle"):
        texts = []
        for caption in captions:
            for piece in layout.piece_texts(caption[kind]) if caption[kind] else ():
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


def fit_caption(caption, style, canvas, metrics, label):
    """(chosen sizes and lines, height) at the largest sizes that fit, or ValueError saying why nothing fits. The headline
    and the subtitle shrink together, each never below its own smallest size."""
    width, height = canvas
    short = min(canvas)
    margin = style["margin"] * short
    limit = (width - 2 * margin) * FIT_SAFETY
    kinds = [kind for kind in ("headline", "subtitle") if caption[kind]]
    sizes = {kind: layout.candidate_sizes(round(style[kind]["size"] * short), math.ceil(style[kind]["min_size"] * short))
             for kind in kinds}
    blocks = {kind: layout.paragraphs(caption[kind]) for kind in kinds}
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
            if total <= style["max_height"] * height:
                return chosen, total
            reason = f"文字の高さ（{round(total)}px）が、テンプレートの上限（画像の高さの{style['max_height']}）を超えます"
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
    device, scale = device_layers(source, template, canvas, top, bottom, margin)
    layers = device + texts
    report["scale"] = round(scale, 4)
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
                         "（StoreGate独自の読みやすさの基準で、ストアの規則ではありません）。文字色か背景色を変えてください。")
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
        return layers, screen[2] / src_w
    bezel = frame["bezel"] * short if frame["type"] == "generated" else 0.0
    scale = min((area_w - 2 * bezel) / src_w, (area_h - 2 * bezel) / src_h)
    if scale <= 0:
        raise ValueError("アプリの画面を置く場所がありません。テンプレートの余白や枠の太さを見直してください。")
    outer_w, outer_h = src_w * scale + 2 * bezel, src_h * scale + 2 * bezel
    ox = (width - outer_w) / 2
    oy = top if anchor_top else bottom - outer_h
    outer = [ox, oy, outer_w, outer_h]
    screen = [ox + bezel, oy + bezel, src_w * scale, src_h * scale]
    if frame["type"] == "generated":
        layers.append({"type": "rect", "rect": rounded_rect(outer), "radius": round(frame["radius"] * short, 3),
                       "color": unit(frame["color"]), **({"shadow": shadow} if shadow else {})})
        radius = frame["screen_radius"] * short
    else:
        radius = frame["radius"] * short
        if shadow:
            layers.append({"type": "rect", "rect": rounded_rect(screen), "radius": round(radius, 3), "color": [0, 0, 0],
                           "shadow": shadow})
    layers.append({"type": "image", "path": source["path"], "rect": rounded_rect(screen), "radius": round(radius, 3)})
    return layers, scale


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


def gather(source, platform, locales, locale, locale_map, pick):
    """[(store locale, number, path, relative name)] of the pictures to compose, and the names that were not taken."""
    root = device_import.capture_folder(source)
    groups, ignored = device_import.discover(root)
    table = store_locales.table()
    assigned = device_import.assign_locales(groups, locale, device_import.parse_map(locale_map), locales, table, platform)
    numbers = device_import.parse_pick(pick)
    found = []
    for group, pictures in sorted(groups.items(), key=lambda item: item[0] or ""):
        chosen = [number for number in (numbers or sorted(pictures)) if number in pictures]
        if numbers:
            absent = [number for number in numbers if number not in pictures]
            if absent:
                raise ValueError(f"--pick の {'・'.join(absent)} が、撮影フォルダ{'の「' + group + '」' if group else ''}にありません。")
        for number in chosen:
            found.append((assigned[group], number, pictures[number], f"{group + '/' if group else ''}{number}.png"))
    if not found:
        raise ValueError("加工する画像がありません。")
    return root, found, ignored


def run(release_id, platform, locales, metadata, source, template_path, out, workspace, *, locale=None, locale_map=None,
        pick=None, size=None, font=None, helper=None, today=None):
    """Compose, check and write. Nothing is written unless every picture passed every check."""
    if platform not in ("ios", "android"):
        raise ValueError("加工できるのは、iOSとAndroid（Google Play）の対象版のスクリーンショットだけです。")
    template = load_template(template_path)
    font_path = check_font(font)
    canvas_size = parse_size(size)
    out_path = check_out(out, workspace, ROOT)
    rules = load_rules()
    classes, problem = screenshot_sizes.size_classes(today)
    if platform == "ios" and problem:
        raise ValueError(problem)
    play_rules, play_problem = play_sizes.load_rules(today)
    if platform == "android" and play_problem:
        raise ValueError(play_problem)
    root, pictures, ignored = gather(source, platform, locales, locale, locale_map, pick)

    captions, caption_files = {}, {}
    if template["caption"]:
        for store_locale in sorted({item[0] for item in pictures}):
            captions[store_locale], caption_files[store_locale] = load_captions(metadata, store_locale)
        for store_locale, number, _, name in pictures:
            if not captions[store_locale].get(number, {}).get("headline"):
                raise ValueError(f"言語「{store_locale}」のキャプションの原稿に、画像 {number}（{name}）の見出し（headline）がありません: "
                                 f"{caption_files[store_locale]}\n本人が文面を書いてください。空のままにはせず、他の画像や言語の文面も流用しません。")
        fields = {f"{loc}/{number}.{kind}": captions[loc][number][kind]
                  for loc, number, _, _ in pictures for kind in ("headline", "subtitle") if captions[loc][number][kind]}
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
        sources = []
        for index, (store_locale, number, path, name) in enumerate(pictures):
            data = device_import.read_source(path)
            try:
                src_w, src_h, _, _ = inspect_png(data)
            except ValueError:
                raise ValueError(f"{name} をPNGとして読めません。") from None
            copy = scratch / f"source-{index:03d}.png"
            copy.write_bytes(data)
            canvas = canvas_size or (src_w, src_h)
            check_canvas(platform, (src_w, src_h), canvas, classes, play_rules)
            sources.append({"locale": store_locale, "number": number, "name": name, "path": str(copy), "width": src_w,
                            "height": src_h, "sha256": hashlib.sha256(data).hexdigest(), "canvas": canvas})
        helper = helper or compose_helper.Helper(workspace)
        planned = plan_all(sources, template, captions, font_path, platform, rules, helper)
        written = []
        rendered = []
        for item, (layers, report) in planned:
            scene = {"width": item["canvas"][0], "height": item["canvas"][1],
                     "background": scene_background(template["background"], item["canvas"]), "layers": layers}
            pixels = helper.render(scene)
            png = encode_png(item["canvas"][0], item["canvas"][1], pixels)
            if len(png) > OUTPUT_LIMIT:
                raise ValueError(f"{item['name']} を加工した画像が8 MiBを超えます（素材パックの検査の上限）。")
            relative = f"{item['canvas'][0]}x{item['canvas'][1]}/{item['locale']}/{item['number']}.png"
            rendered.append((relative, png))
            written.append({"file": relative, "source": item["name"], "locale": item["locale"], "number": item["number"],
                            "width": item["canvas"][0], "height": item["canvas"][1], "bytes": len(png),
                            "sha256": hashlib.sha256(png).hexdigest(), "source_sha256": item["sha256"], **report})
        write_all(out_path, rendered)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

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
    fallback = sorted({code for _, (_, report) in planned for code in report.get("fallback", [])})
    if fallback:
        picture_warnings.append("指定したフォントにない文字を、別のフォントで描きました（見た目が混ざります）: " + "、".join(fallback))
    for item in written:
        item.pop("fallback", None)
    result = {"release": release_id, "out": str(out_path), "source": str(root), "template": str(Path(template_path).expanduser().resolve()),
              "helper": compose_helper.version(), "written": written, "warnings": picture_warnings + [
                  f"[{item['severity']}] {item['rule']} {item['field']}: {item['message']}" for item in warnings],
              "claims": claims, "notes": notes, "next": NEXT}
    if caption_files:
        result["captions"] = {loc: str(path) for loc, path in caption_files.items()}
    if ignored:
        result["ignored"] = ignored[:device_import.IGNORED_SHOWN]
    return result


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
    groups = {}
    for item in sources:
        groups.setdefault((item["locale"], item["canvas"]), []).append(item)
    for (store_locale, canvas), items in sorted(groups.items()):
        metrics, line_widths, fonts = {}, {}, []
        chosen_captions = {}
        if style:
            chosen_captions = {item["number"]: captions[store_locale][item["number"]] for item in items}
            requests, index = measure_items(list(chosen_captions.values()), style, canvas, font_path, store_locale)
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
                                                     canvas, metrics, label)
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
