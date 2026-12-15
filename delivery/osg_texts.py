"""The text tiger_screen_shot declares on each rendered picture, read from the image manifest for the screenshots check of
`resume`.

tiger_screen_shot's `taiga/render_to_pack.py` writes, beside each picture's manifest entry, an `osg` object: the board
number, the base language, the editor's language code and `texts`, the text elements on that board in that language as
the project declares them ([{id, text, fontFamily}], plus `inherited` for a language other than the base one: true when
the language has no text of its own for the element and shows the base language's text). This module reads only that.
It does not look at the pixels: whether the text was drawn whole, in a font that has its characters, stays a check of the
person's eyes (or of `screenshot-compose`, for pictures Launch Tower draws itself).

What it reports:
  - stops: wording the listing rules mark critical or high (rankings, prices, other platforms, placeholders, profanity),
    through the very function screenshot captions go through (compose.text_checks), so the rules live in one place;
  - warnings: the rest of those rules (emoji, ALL CAPS, words Google asks to avoid), counts to check against the app,
    text a language shows untranslated from the base language, text a language left empty while the base language has
    some, and an element the base language shows that a language hides.
Nothing is changed, saved or sent."""
import json
import re
import unicodedata
from pathlib import Path

from assets import MANIFEST

SHOWN = 10
# A letter of any script: text with none (a number, a symbol, a version string) needs no translation.
LETTER = re.compile(r"[^\W\d_]")


def read_entries(pack):
    """[(manifest entry, osg)] of the entries that carry a readable `osg`, and the number that carry an unreadable one."""
    try:
        manifest = json.loads((Path(pack).resolve() / MANIFEST).read_text(encoding="utf-8"))
        images = manifest["images"]
        if not isinstance(images, list):
            return [], 0
    except (OSError, ValueError, KeyError, TypeError):
        return [], 0
    entries, broken = [], 0
    for entry in images:
        if not isinstance(entry, dict) or "osg" not in entry:
            continue
        osg = entry["osg"]
        texts = osg.get("texts") if isinstance(osg, dict) else None
        if (not isinstance(entry.get("file"), str) or not isinstance(entry.get("locale"), str)
                or type(entry.get("order")) is not int or not isinstance(texts, list)
                or not all(isinstance(item, dict) and isinstance(item.get("id"), str) and isinstance(item.get("text"), str)
                           for item in texts)):
            broken += 1
            continue
        entries.append((entry, osg))
    return entries, broken


def board_key(entry):
    """The same picture across languages: its folder above the language folder and its order."""
    return Path(entry["file"]).parent.parent.as_posix(), entry["order"]


def label(entry, item):
    return f"{Path(entry['file']).name}（{entry['locale']}、要素 {item['id']}）"


def osg_report(pack, platform):
    """{"checked", "stops", "warnings"} for the pictures of the pack that carry `osg`; {} when none does. Each stop and
    warning is {"file", "locale", "element", "rule", "message"} (and "fix" where the rule gives one)."""
    if not pack:
        return {}
    entries, broken = read_entries(pack)
    if not entries and not broken:
        return {}
    stops, warnings = [], []
    if broken:
        warnings.append({"rule": "OSG-TEXTS-UNREADABLE", "file": None, "locale": None, "element": None,
                         "message": f"画像マニフェストの osg の項目を {broken} 件読めませんでした。その画像の文字は検査していません。"})
    fields, where = {}, {}
    for entry, osg in entries:
        for item in osg["texts"]:
            if item["text"].strip():
                key = f"{entry['file']}#{item['id']}"
                fields[key] = unicodedata.normalize("NFC", item["text"])
                where[key] = (entry, item)
    if fields:
        import compose  # only when there is text to check: it loads the drawing modules too
        audit = compose.audit_module()
        try:
            rules = compose.load_rules()
            found_stops, found_warnings, claims = compose.text_checks(
                fields, "android" if platform == "android" else "ios", rules)
        except (ValueError, audit.VocabularyError) as exc:
            stops.append({"rule": "OSG-TEXTS-RULES-UNREADABLE", "file": None, "locale": None, "element": None,
                          "message": f"文言の規則を読めないため、画像の文字を検査できませんでした（{exc}）。"})
            found_stops, found_warnings, claims = [], [], []
        for found, into in ((found_stops, stops), (found_warnings, warnings)):
            for finding in found:
                entry, item = where[finding["field"]]
                row = {"rule": finding["rule"], "file": entry["file"], "locale": entry["locale"], "element": item["id"],
                       "message": f"{label(entry, item)}: {finding['message']}"}
                if finding.get("fix"):
                    row["fix"] = finding["fix"]
                into.append(row)
        for claim in claims:
            entry, item = where[claim["field"]]
            warnings.append({"rule": "OSG-TEXTS-COUNT", "file": entry["file"], "locale": entry["locale"],
                             "element": item["id"], "message": f"{label(entry, item)}: {claim['message']}"})
    boards = {}
    for entry, osg in entries:
        boards.setdefault(board_key(entry), []).append((entry, osg))
    for pictures in boards.values():
        base = next(((entry, osg) for entry, osg in pictures
                     if osg.get("baseLocale") is not None and osg.get("language") == osg.get("baseLocale")), None)
        base_texts = {item["id"]: item["text"] for item in base[1]["texts"]} if base else {}
        for entry, osg in pictures:
            if base and entry is base[0]:
                continue
            own = {item["id"] for item in osg["texts"]}
            for item in osg["texts"]:
                if item.get("inherited") is True and LETTER.search(item["text"]):
                    warnings.append({"rule": "OSG-TEXTS-UNTRANSLATED", "file": entry["file"], "locale": entry["locale"],
                                     "element": item["id"],
                                     "message": f"{label(entry, item)}: この言語の文字が無く、基準の言語（{osg.get('baseLocale')}）"
                                                "の文字をそのまま表示しています。",
                                     "fix": "tiger_screen_shot でこの言語の文字を入れるか、訳さない語（アプリ名など）なら"
                                            "そのままでよいかを確かめてください。"})
                elif item.get("inherited") is False and not item["text"].strip() and base_texts.get(item["id"], "").strip():
                    warnings.append({"rule": "OSG-TEXTS-EMPTY", "file": entry["file"], "locale": entry["locale"],
                                     "element": item["id"],
                                     "message": f"{label(entry, item)}: 基準の言語には文字があるのに、この言語では空です。"})
            missing = [key for key, text in base_texts.items() if key not in own and text.strip()]
            if missing:
                warnings.append({"rule": "OSG-TEXTS-HIDDEN", "file": entry["file"], "locale": entry["locale"],
                                 "element": None,
                                 "message": f"{Path(entry['file']).name}（{entry['locale']}）: 基準の言語が表示している文字を、"
                                            f"この言語では表示していません（要素 {'、'.join(missing)}）。意図したものかを確かめてください。"})
    return {"checked": len(entries), "stops": stops, "warnings": warnings}


def osg_lines(report):
    """(lines that stop the screenshots check, lines added as notes) for `osg_report`."""
    if not report:
        return [], []

    def shown(rows):
        lines = [row["message"] for row in rows[:SHOWN]]
        if len(rows) > SHOWN:
            lines.append(f"ほか {len(rows) - SHOWN} 件（結果の osg_texts に全件あります）。")
        return lines

    stops = (["tiger_screen_shot の画像の文字に、提出を止める表現があります。"] + shown(report["stops"])
             if report["stops"] else [])
    notes = [f"tiger_screen_shot の画像 {report['checked']} 枚の文字（osg.texts）を検査しました。画素は見ていないため、"
             "文字が欠けず正しいフォントで描かれているかは画像を開いて確かめてください。"]
    if report["warnings"]:
        notes.append("確かめてほしい点:")
        notes += shown(report["warnings"])
    return stops, notes
