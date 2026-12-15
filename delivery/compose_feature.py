"""`screenshot-compose feature`: the Google Play feature graphic, drawn from the app name in the listing, the
catchphrase the person wrote and, when given, the app icon.

The size and the format come from data/store-screenshot-composition.json (PLAY-FEATURE-GRAPHIC, read from Play Console
Help), and the words to avoid from PLAY-FEATURE-AVOID-TERMS. The text goes through the same checks as a screenshot
caption: the listing audit's wording rules, the price pattern, contrast, a size floor, fitting without cutting, and
fonts. Two choices are Launch Tower's own and say so: the margin kept around the text (the page names cutoff zones but
gives no figures), and the size floor and contrast, set for a graphic that a phone shows much smaller than 1024 px.

Like `render`, it writes into a new or empty folder only, with a record beside the picture and a sheet for the folder,
so `device-capture import` takes it into the pack's feature graphic folder as the sheet says."""
import hashlib
import json
import shutil
import tempfile
from pathlib import Path

import builds
import compose
import compose_helper
import compose_layout as layout
import device_import
from assets import inspect_png

NUMBER = "01"
SLOT = "feature"
RULE = "PLAY-FEATURE-GRAPHIC"
DESIGN_RULE = "PLAY-FEATURE-DESIGN"
NAME_FILE = "name.txt"
# Shares of the graphic's height (500 px). Launch Tower's own: a phone shows the graphic about a third of its width, so text
# under about 30 px would be under 10 px there, and Google's page asks to avoid fine details phones will not show.
FLOOR = {"name": 0.08, "catchphrase": 0.06}
# Every line is held to WCAG 2.1's 4.5:1 for normal text: at the size a phone shows it, no line of the graphic is
# "large text". Launch Tower's own reading, not a store rule.
CONTRAST_NEEDED = compose.CONTRAST_NORMAL
# A background colour this close to white, to black or to a dark grey is warned about (Google's page names the colours
# but no figures; the thresholds are Launch Tower's reading).
NEAR_WHITE = 240
NEAR_DARK = 72
GREY_SPREAD = 16

DEFAULTS = {
    "version": 1,
    "kind": "feature",
    "background": {"type": "gradient", "colors": ["#1E40AF", "#2563EB"], "angle": 135},
    "color": "#FFFFFF",
    "align": "center",
    "margin": 0.12,
    "line_spacing": 1.15,
    "gap": 0.035,
    "icon": {"size": 0.44, "radius": 0.22, "gap": 0.07},
    "name": {"weight": "bold", "size": 0.15, "min_size": 0.09, "max_lines": 2},
    "catchphrase": {"weight": "regular", "size": 0.085, "min_size": 0.06, "max_lines": 2},
}
NEXT = ("contact-sheet.html（または画像）を自分で開き、文字の折り返し・読みやすさ・アイコンの見え方を確かめてください。"
        "素材パックにはまだ入れていません。入れるときは device-capture import <ID> --from <この出力フォルダ> で計画を出し、"
        "確かめてから --reviewed <値> を付けます。")


def load_template(path):
    """The feature graphic template with its defaults, every value checked. Unknown keys are refused."""
    path = Path(path).expanduser()
    given = compose.read_json(path, "テンプレート")
    compose.only(given, DEFAULTS, "全体")
    if given.get("version") != compose.FORMAT_VERSION or given.get("kind") != "feature":
        raise ValueError("フィーチャーグラフィックのテンプレートは \"version\": 1 と \"kind\": \"feature\" にしてください"
                         "（例 templates/feature-graphic.example.json）。")
    template = compose.merged(DEFAULTS, {key: value for key, value in given.items() if key != "background"})
    result = {"background": compose.parse_background(given.get("background", DEFAULTS["background"])),
              "color": compose.parse_color(template["color"], "color"),
              "margin": compose.share(template["margin"], "margin", 0.06, 0.25),
              "line_spacing": compose.share(template["line_spacing"], "line_spacing", 1.0, 2.0),
              "gap": compose.share(template["gap"], "gap", 0, 0.2),
              "file": {"path": str(path.resolve()), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}}
    if template["align"] not in ("center", "start"):
        raise ValueError("テンプレートの align は center か start にしてください（start は右から左の言語で右寄せ）。")
    result["align"] = template["align"]
    icon = compose.only(template["icon"], DEFAULTS["icon"], "icon")
    result["icon"] = {"size": compose.share(icon["size"], "icon.size", 0.2, 0.7),
                      "radius": compose.share(icon["radius"], "icon.radius", 0, 0.5),
                      "gap": compose.share(icon["gap"], "icon.gap", 0, 0.3)}
    for kind in ("name", "catchphrase"):
        part = compose.only(template[kind], DEFAULTS[kind], kind)
        if part.get("weight") not in ("bold", "regular"):
            raise ValueError(f"テンプレートの {kind}.weight は bold か regular にしてください。")
        size = compose.share(part["size"], f"{kind}.size", 0.02, 0.4)
        floor = compose.share(part["min_size"], f"{kind}.min_size", 0.02, 0.4)
        if floor < FLOOR[kind]:
            raise ValueError(f"テンプレートの {kind}.min_size（{floor}）が、Launch Towerの読みやすさの下限 {FLOOR[kind]}（画像の高さに対する"
                             "割合）を下回ります。フィーチャーグラフィックはスマートフォンでは小さく表示されるため、下限以上にしてください。")
        if size < floor:
            raise ValueError(f"テンプレートの {kind}.size が min_size より小さくなっています。")
        result[kind] = {"weight": part["weight"], "size": size, "min_size": floor,
                        "max_lines": compose.whole(part["max_lines"], f"{kind}.max_lines", 1, 4)}
    return result


def spec(rules):
    """(width, height) of the feature graphic, from the data file. The graphic is not drawn without it."""
    entry = rules.get(RULE)
    if not entry or entry.get("status") != "verified" or not isinstance(entry.get("size"), list):
        raise ValueError(f"フィーチャーグラフィックの寸法の資料（{RULE}）を読めません。寸法を確かめられないため、描きません。")
    return tuple(entry["size"]), entry


def read_texts(metadata, store_locale):
    """(name, catchphrase or None, name file, caption file) for one language, or ValueError naming what is missing."""
    if not metadata:
        raise ValueError("この対象版には掲載原稿のフォルダ（metadata）が登録されていません。アプリ名とキャッチコピーを読めません。")
    folder = Path(metadata) / store_locale
    name_path = folder / NAME_FILE
    if name_path.is_symlink() or not name_path.is_file():
        raise ValueError(f"言語「{store_locale}」のアプリ名の原稿がありません: {name_path}")
    try:
        name = compose.clean(name_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        raise ValueError(f"言語「{store_locale}」のアプリ名の原稿を読めません: {name_path}") from None
    if not name:
        raise ValueError(f"言語「{store_locale}」のアプリ名（{name_path}）が空です。掲載するアプリ名を本人が書いてください。")
    if "\n" in name:
        raise ValueError(f"言語「{store_locale}」のアプリ名（{name_path}）は1行にしてください。")
    captions = compose.captions_path(metadata, store_locale)
    if not captions.exists() and not captions.is_symlink():
        raise ValueError(f"言語「{store_locale}」のキャプションの原稿がありません: {captions}\n"
                         "\"feature\": {\"catchphrase\": \"…\"} を本人が書いて置いてください（入れない場合は null）。")
    return name, compose.read_feature_entry(captions), name_path, captions


def read_icon(value):
    """(bytes, width) of a square PNG icon, or ValueError."""
    path = Path(value).expanduser()
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"アイコンの画像が見つかりません（リンクは使えません）: {path}")
    data = device_import.read_source(path)
    try:
        width, height, _, _ = inspect_png(data)
    except ValueError:
        raise ValueError("アイコンをPNGとして読めません。") from None
    if width != height:
        raise ValueError(f"アイコンは正方形にしてください（{width}×{height}）。引き伸ばしや切り抜きはしません。")
    return path.resolve(), data, width


def design_warnings(background, rules):
    """Google's design notes that the colours of the background meet, as warnings."""
    colors = [background["color"]] if background["type"] == "solid" else background["colors"]
    found = []
    for rgb in colors:
        low, high = min(rgb[:3]), max(rgb[:3])
        if low >= NEAR_WHITE:
            found.append(f"#{''.join(f'{v:02X}' for v in rgb[:3])}（白に近い）")
        elif high <= NEAR_DARK and high - low <= GREY_SPREAD:
            found.append(f"#{''.join(f'{v:02X}' for v in rgb[:3])}（黒・濃い灰色に近い）")
    if not found:
        return []
    rule = rules.get(DESIGN_RULE)
    cited = f"（{rule['source_url']}、{rule['verified_on']}確認）" if rule else ""
    return [f"背景の色 {'、'.join(found)} は、Google Playの背景に溶け込むため避けるよう、Googleのページが勧めています{cited}。"
            "近いかどうかの判定はLaunch Tower独自の目安です。"]


def layout_texts(canvas, template, fitted, line_widths, language, icon, label):
    """The text and icon layers, the boxes the text takes, and what was decided."""
    width, height = canvas
    margin = template["margin"] * height
    chosen, block = fitted
    rtl = layout.is_rtl(language)
    widest = max(line_widths[(kind, chosen[kind]["size"], line)] for kind in chosen for line in chosen[kind]["lines"])
    layers, boxes = [], []
    side = template["icon"]["size"] * height if icon else 0.0
    gap = template["icon"]["gap"] * height if icon else 0.0
    group = side + gap + widest
    start = (width - group) / 2 if template["align"] == "center" or not icon else margin
    if icon:
        x = width - start - side if rtl else start
        layers.append({"type": "image", "path": icon["path"], "rect": compose.rounded_rect([x, (height - side) / 2, side, side]),
                       "radius": round(template["icon"]["radius"] * side, 3)})
    y = (height - block) / 2
    for kind in ("headline", "subtitle"):
        if kind not in chosen:
            continue
        part = chosen[kind]
        if kind == "subtitle":
            y += template["gap"] * height
        found = part["metrics"]
        lead = (part["box"] - (found["ascent"] + found["descent"])) / 2
        for line in part["lines"]:
            line_width = line_widths[(kind, part["size"], line)]
            if icon:
                x = width - start - side - gap - line_width if rtl else start + side + gap
            else:
                x = layout.line_x(width, line_width, margin, template["align"], rtl)
            layers.append({"type": "text", "text": line, "font": None, "kind": kind, "size": part["size"],
                           "color": compose.unit(template["color"]), "x": round(x, 3),
                           "baseline": round(y + lead + found["ascent"], 3), "rtl": rtl, "language": language})
            boxes.append((x, y, line_width, part["box"], kind))
            y += part["box"]
    worst = None
    for x, top, w, h, kind in boxes:
        for color in compose.background_colors(template["background"], width, height, (x, top, w, h)):
            ratio = compose.contrast(template["color"], color)
            if worst is None or ratio < worst[0]:
                worst = (ratio, kind)
    if worst[0] < CONTRAST_NEEDED:
        raise ValueError(f"{label}の{'アプリ名' if worst[1] == 'headline' else 'キャッチコピー'}の文字色と背景のコントラストが "
                         f"{worst[0]:.2f}:1 です。WCAG 2.1 の {CONTRAST_NEEDED:g}:1 に届きません（スマートフォンでは小さく表示されるため、"
                         "すべての文字を通常の文字として扱うLaunch Tower独自の基準で、ストアの規則ではありません）。文字色か背景色を変えてください。")
    report = {"sizes": {("name" if kind == "headline" else "catchphrase"): chosen[kind]["size"] for kind in chosen},
              "lines": {("name" if kind == "headline" else "catchphrase"): len(chosen[kind]["lines"]) for kind in chosen},
              "contrast": {"ratio": round(worst[0], 2), "required": CONTRAST_NEEDED},
              "text_share": round(sum(w * h for _, _, w, h, _ in boxes) / (width * height), 4)}
    if icon:
        report["icon_size"] = round(side, 3)
    return layers, report


def run(release_id, platform, locales, metadata, template_path, out, workspace, *, locale=None, icon=None, font=None,
        helper=None):
    """Compose, check and write the feature graphic for each language. Nothing is written unless every language passed."""
    if platform != "android":
        raise ValueError("フィーチャーグラフィックは、Google Play（Android）の対象版だけで作れます。")
    template = load_template(template_path)
    font_path = compose.check_font(font)
    out_path = compose.check_out(out, workspace, compose.ROOT)
    rules = compose.load_rules()
    canvas, entry = spec(rules)
    chosen = list(dict.fromkeys(locale)) if locale else list(locales)
    for code in chosen:
        if code not in locales:
            raise ValueError(f"言語「{code}」は、この対象版の言語ではありません（{'・'.join(locales)}）。")
    icon_record = None
    if icon:
        icon_path, icon_data, icon_width = read_icon(icon)
        icon_record = {"path": str(icon_path), "sha256": hashlib.sha256(icon_data).hexdigest()}
    texts, fields = {}, {}
    for code in chosen:
        name, catchphrase, name_path, caption_path = read_texts(metadata, code)
        texts[code] = {"headline": name, "subtitle": catchphrase or "", "name_path": name_path, "caption_path": caption_path,
                       "catchphrase": catchphrase}
        fields[f"{code}/feature.name"] = name
        if catchphrase:
            fields[f"{code}/feature.catchphrase"] = catchphrase
    stops, warnings, claims = compose.text_checks(fields, platform, rules, applies_to="feature_graphic")
    if stops:
        lines = [f"[{item['severity']}] {item['rule']} {item['field']}: {item['message']}" for item in stops]
        raise ValueError("アプリ名またはキャッチコピーに、ストアで止められうる表現があります。直してから実行してください。\n" + "\n".join(lines))

    style = {"headline": template["name"], "subtitle": template["catchphrase"], "line_spacing": template["line_spacing"],
             "gap": template["gap"], "margin": template["margin"]}
    width, height = canvas
    margin = template["margin"] * height
    side = template["icon"]["size"] * height if icon_record else 0.0
    room = (width - 2 * margin - (side + template["icon"]["gap"] * height if icon_record else 0.0), height - 2 * margin)
    if room[0] <= 0:
        raise ValueError("アイコンと余白で幅を使い切り、文字を置く場所がありません。テンプレートの icon.size・icon.gap・margin を見直してください。")
    scratch = Path(tempfile.mkdtemp(prefix="storegate-feature-"))
    try:
        icon_layer = None
        if icon_record:
            copy = scratch / "icon.png"
            copy.write_bytes(icon_data)
            icon_layer = {"path": str(copy)}
        helper = helper or compose_helper.Helper(workspace)
        font_record = {"path": str(font_path), "sha256": builds.digest(font_path, cached=False)} if font_path else None
        rendered, entries, written, fallback_all = [], [], [], set()
        for code in chosen:
            label = f"「{code}」のフィーチャーグラフィック"
            caption = {"headline": texts[code]["headline"], "subtitle": texts[code]["subtitle"]}
            words = compose.word_boundaries(helper, [caption], code)
            requests, index = compose.measure_items([caption], style, canvas, font_path, code, words)
            answers = helper.measure(requests)
            metrics = {key: compose.metrics_of(requests[position], answers[position]) for key, position in index.items()}
            missing = sorted({char for found in metrics.values() for char in found["missing"]})
            if missing:
                raise ValueError(f"言語「{code}」のアプリ名かキャッチコピーに、フォントで描けない文字があります（{'、'.join(missing)}）。"
                                 "文字を変えるか、その文字を含むフォントを --font で指定してください。")
            fitted = compose.fit_caption(caption, style, canvas, metrics, label, room=room, words=words, language=code)
            keys = sorted((kind, part["size"]) for kind, part in fitted[0].items())
            line_requests = [{"font": compose.font_spec(font_path, style[kind]["weight"]), "size": size, "language": code,
                              "texts": fitted[0][kind]["lines"]} for kind, size in keys]
            line_widths = {}
            for (kind, size), request, answer in zip(keys, line_requests, helper.measure(line_requests)):
                for text, measured in zip(request["texts"], answer["widths"]):
                    line_widths[(kind, size, text)] = measured
            layers, report = layout_texts(canvas, template, fitted, line_widths, code, icon_layer, label)
            for layer in layers:
                if layer["type"] == "text":
                    layer["font"] = compose.font_spec(font_path, style[layer.pop("kind")]["weight"])
            report["fonts"] = sorted({name for found in metrics.values() for name in found["fonts"]})
            fallback_all.update(code_point for found in metrics.values() for code_point in found["fallback"])
            scene = {"width": width, "height": height, "background": compose.scene_background(template["background"], canvas),
                     "layers": layers}
            png = compose.encode_png(width, height, helper.render(scene))
            if len(png) > compose.OUTPUT_LIMIT:
                raise ValueError(f"{label}が8 MiBを超えます（素材パックの検査の上限）。")
            relative = f"{width}x{height}/{code}/{NUMBER}.png"
            record = {"file": relative, "sha256": hashlib.sha256(png).hexdigest(), "bytes": len(png), "width": width,
                      "height": height, "locale": code, "number": NUMBER, "slot": SLOT}
            inputs = {"template": template["file"], "helper": compose_helper.version(),
                      "name": {"path": str(texts[code]["name_path"].resolve()), "sha256": compose.text_digest(texts[code]["headline"])},
                      "catchphrase": {"path": str(texts[code]["caption_path"].resolve()),
                                      "sha256": compose.text_digest(texts[code]["catchphrase"])}}
            if icon_record:
                inputs["icon"] = icon_record
            if font_record:
                inputs["font"] = font_record
            sidecar = relative[:-len(".png")] + compose.SIDECAR_SUFFIX
            body = (json.dumps({"format": compose.SHEET_FORMAT, "kind": "picture", "version": compose.FORMAT_VERSION,
                                "release": release_id, "platform": platform, **record, "inputs": inputs, "checks": report},
                               ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
            rendered += [(relative, png), (sidecar, body)]
            source = Path(icon_record["path"]).name if icon_record else "（アイコンなし）"
            entries.append({**record, "source": source, "sidecar": sidecar, "sidecar_sha256": hashlib.sha256(body).hexdigest(),
                            "inputs": inputs})
            written.append({**record, "sidecar": sidecar, **report})

        picture_warnings = design_warnings(template["background"], rules)
        if icon_record:
            rule = rules.get(DESIGN_RULE)
            cited = f"（{rule['source_url']}、{rule['verified_on']}確認）" if rule else ""
            picture_warnings.append("Googleのページは、アプリのアイコンはフィーチャーグラフィックの横に表示されるため、アイコンに似た目立つ"
                                    f"ブランド表示を避けるよう勧めています{cited}。アイコンを入れる必要があるかを確かめてください。")
            if template["icon"]["size"] * height > icon_width:
                picture_warnings.append(f"アイコン（{icon_width}×{icon_width}）を、元の大きさより拡大して描いています（ぼやけて見えることがあります）。")
        if fallback_all:
            picture_warnings.append("指定したフォントにない文字を、別のフォントで描きました（見た目が混ざります）: " + "、".join(sorted(fallback_all)))
        all_warnings = picture_warnings + [f"[{item['severity']}] {item['rule']} {item['field']}: {item['message']}" for item in warnings]
        notes = [f"寸法 {width}×{height}・アルファなしは、Play Console ヘルプの記載です（{entry['source_url']}、{entry['verified_on']}確認）。"
                 f"文字の周りの余白（高さの{template['margin']:g}）は、ページが切れる位置を数値で示していないため、Launch Tower独自の値です。"]
        sheet = {"format": compose.SHEET_FORMAT, "kind": "sheet", "version": compose.FORMAT_VERSION, "release": release_id,
                 "platform": platform, "helper": compose_helper.version(), "template": template["file"], "items": entries,
                 "warnings": all_warnings, "notes": notes}
        sheet_bytes = (json.dumps(sheet, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
        rendered.append((compose.SHEET_FILE, sheet_bytes))
        shown = {code: {NUMBER: {"headline": texts[code]["headline"], "subtitle": texts[code]["subtitle"]}} for code in chosen}
        rendered.append((compose.CONTACT_SHEET, compose.contact_sheet(sheet, shown).encode()))
        compose.write_all(out_path, rendered)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return {"release": release_id, "out": str(out_path), "template": template["file"]["path"], "helper": compose_helper.version(),
            "icon": icon_record["path"] if icon_record else None, "written": written,
            "sheet": str(out_path / compose.SHEET_FILE), "contact_sheet": str(out_path / compose.CONTACT_SHEET),
            "warnings": all_warnings, "claims": claims, "notes": notes, "next": NEXT}
