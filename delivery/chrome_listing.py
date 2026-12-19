"""Prepare offline Chrome Web Store fields from the bilingual store/ template."""
import argparse
import json
import re
from pathlib import Path

from assets import inspect_png


def required(pattern, text):
    matches = re.findall(pattern, text, re.M)
    if len(matches) != 1 or not matches[0].strip():
        raise ValueError(f"原稿の項目が不足または重複しています: {pattern}")
    return matches[0].strip()


def sections(text, depth):
    parts = re.split("^" + "#" * depth + r" +(.+)$", text, flags=re.M)
    result = {}
    for title, body in zip(parts[1::2], parts[2::2]):
        key = re.split("[（(]", title)[0].strip()
        if not key or key in result or not body.strip():
            raise ValueError("見出しの重複または空の原稿があります。")
        result[key] = body.strip()
    return result


def image(path, sizes):
    if inspect_png(path.read_bytes())[:2] not in sizes:
        raise ValueError(f"画像サイズを確認してください: {path.name}")
    return str(path.resolve())


def listing(repo, manifest, locale):
    store = repo / "store"
    fields = sections((store / f"listing.{locale}.md").read_text(encoding="utf-8"), 2)
    messages = json.loads((repo / f"extension/_locales/{locale}/messages.json").read_text(encoding="utf-8"))
    labels = ("名前", "短い説明", "詳しい説明") if locale == "ja" else ("Name", "Short description", "Detailed description")
    name, summary, detail = [fields[key] for key in labels]
    for key, value in (("name", name), ("description", summary)):
        match = re.fullmatch(r"__MSG_(\w+)__", manifest[key])
        expected = messages[match[1]]["message"] if match else manifest[key]
        if value != expected:
            raise ValueError(f"{locale} の {key} とパッケージが一致しません。")
    if len(summary) > 132:
        raise ValueError(f"{locale} の短い説明が長すぎます。")
    folder = store / "screenshots"
    if locale != manifest["default_locale"]:
        folder /= locale
    shots = [image(p, {(1280, 800), (640, 400)}) for p in sorted(folder.glob("*.png"))]
    if not 1 <= len(shots) <= 5:
        raise ValueError(f"{locale} のスクリーンショットを1〜5枚指定してください。")
    return dict(name=name, summary=summary, description=detail, screenshots=shots)


def privacy(text, manifest):
    draft = sections(text, 2)
    reasons = sections(draft["権限の理由"], 3)
    permissions = set(manifest.get("permissions", [])) | set(manifest.get("optional_permissions", []))
    for group in ("host_permissions", "optional_host_permissions"):
        if manifest.get(group):
            permissions.add(group)
            if not all(host in draft["権限の理由"] for host in manifest[group]):
                raise ValueError("ホストの対象範囲を権限理由と照合してください。")
    if permissions != reasons.keys():
        raise ValueError("権限と理由の項目が一致しません。")
    data = draft["データの利用"]
    yes, rest = data.split("チェックしない:")
    no, explanations = rest.split("チェックしない理由")
    certs = re.findall(r"^- (I do not .+)$", explanations, re.M)
    selected, excluded = [re.findall(r"^- ([^（\n]+)", block, re.M) for block in (yes, no)]
    categories = {"Personally identifiable information", "Health information", "Financial and payment information",
                  "Authentication information", "Personal communications", "Location", "User activity",
                  "Website content", "Web history"}
    if (set(selected + excluded) != categories or len(selected + excluded) != len(categories)
            or len(certs) != 3 or len(set(certs)) != 3):
        raise ValueError("データの利用と確認事項を照合してください。")
    return {"policy": required(r"^(https://[^\s@?#]+)$", text),
            "purpose": required(r"^日本語.*:\s*([^\n]+)", draft["単一の目的"]),
            "justifications": reasons, "remote_code": required(r"^選択: (.+)$", draft["リモートコード"]),
            "remote_reason": required(r"^理由.*:\s*([^\n]+)", draft["リモートコード"]),
            "selected": selected, "excluded": excluded, "certifications_for_review": certs}


def prepare(repo, visibility, regions, price):
    for folder in (repo / "extension/_locales", repo / "store"):
        if folder.is_symlink() or any(p.is_symlink() for p in folder.rglob("*")):
            raise ValueError("リンクを含む原稿は対象外です。")
    source = repo / "extension"
    store = repo / "store"
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    locales = {p.parent.name for p in (source / "_locales").glob("*/messages.json")}
    if source.is_symlink() or locales != {"ja", "en"} or manifest["default_locale"] not in locales:
        raise ValueError("日本語・英語の2言語テンプレートが対象です。")
    text = (store / "dashboard.md").read_text(encoding="utf-8")
    category = required(r"^カテゴリの候補: (.+)$", text)
    proposal = "Art & Design" if category in ("写真", "Photos") else category
    result = {"mode": "offline", "version": manifest["version"], "store_verified": False,
              "steps": ["New item", "Store listing", "Privacy practices", "Distribution",
                        "Test instructions (optional)", "STOP before Submit for review"],
              "category_source": category, "category_proposal": proposal,
              "icon": image(store / "icon-128.png", {(128, 128)}),
              "listing": {lang: listing(repo, manifest, lang) for lang in sorted(locales)},
              "privacy": privacy(text, manifest),
              "distribution": dict(visibility=visibility, regions=regions, price=price)}
    promo = store / "promo-small-440x280.png"
    if promo.exists():
        result["promo"] = image(promo, {(440, 280)})
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Chrome 初回登録用の原稿をローカルで照合します。送信なし。")
    parser.add_argument("repo", type=Path)
    parser.add_argument("--visibility", required=True, choices=["public", "private", "unlisted"])
    parser.add_argument("--regions", required=True, choices=["all"])
    parser.add_argument("--price", required=True, choices=["free"])
    args = parser.parse_args()
    try:
        packet = prepare(args.repo, args.visibility, args.regions, args.price)
        output = json.dumps(packet, ensure_ascii=False, indent=2)
        if "@" in output:
            raise ValueError("アドレスを含む原稿は出力できません。")
        print(output)
    except (KeyError, OSError, ValueError, TypeError) as error:
        parser.error(f"掲載原稿・画像を確認してください。{error}")
