"""The store texts an app folder already holds, for the listing files that are still empty. Read-only, no network.

Nothing is written or translated here: a text is taken as it stands, from a place that says which store and language it
is for. Two places that disagree give nothing. The person still reads the whole listing before it is sent.
  - fastlane/metadata/<locale>/*.txt (App Store) and fastlane/metadata/android/<locale>/*.txt (Google Play)
  - <name>.<locale>.md whose title names the App Store or Google Play, with one heading per field
  - the section of a Markdown file headed "App Review Information" (the review notes)
  - a line of a Markdown file that names the privacy policy or support URL, with the URL on the same line"""
import os
from pathlib import Path
import re

import suggest

LIMIT = 256 * 1024
DEPTH = 6
MARKDOWN = re.compile(r"[^.]+\.([A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8}){0,2})\.md\Z")
TITLE = re.compile(r"(?m)^#\s+(.+)$")
SECTION = re.compile(r"(?m)^#{2,4}\s+(.+?)\s*#*\s*$")
REVIEW = re.compile(r"(?i)App Review Information")
STORES = (("apple", re.compile(r"(?i)\bApp Store\b|App Store")), ("android", re.compile(r"(?i)Google Play|Play Store")))
HEADINGS = {
    "apple": {"name": ("name", "app name", "名称", "アプリ名", "名前"), "subtitle": ("subtitle", "サブタイトル"),
              "promotional_text": ("promotional text", "プロモーション文", "プロモーション用テキスト"),
              "description": ("description", "説明", "説明文", "概要"), "keywords": ("keywords", "キーワード")},
    "android": {"name": ("name", "app name", "title", "名称", "アプリ名", "名前"),
                "short_description": ("short description", "短い説明", "簡単な説明"),
                "full_description": ("full description", "description", "詳しい説明", "詳細な説明", "説明", "説明文")},
}
FASTLANE = {"apple": {name: name for name in ("name", "subtitle", "description", "keywords", "promotional_text", "support_url",
                                              "privacy_url", "marketing_url")},
            "android": {"title": "name", "short_description": "short_description", "full_description": "full_description"}}
BEFORE = r"[\s:：`<(（\[*|]{0,8}"  # nothing but marks between the label and its URL
URLS = {"privacy_url": re.compile(r"(?i)(?:プライバシー(?:・)?ポリシー|privacy policy)\s*(?:の)?\s*URL" + BEFORE + r"(https://[^\s`<>\"')\]]+)"),
        "support_url": re.compile(r"(?i)(?:サポート(?:ページ)?|support(?: page)?)\s*(?:の)?\s*URL" + BEFORE + r"(https://[^\s`<>\"')\]]+)")}


def read(path):
    try:
        if path.is_symlink() or path.stat().st_size > LIMIT:
            return ""
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def walk(repo):
    for folder, folders, names in os.walk(repo):
        here = Path(folder)
        folders[:] = sorted(name for name in folders if not suggest.skipped(name)) if len(here.relative_to(repo).parts) < DEPTH else []
        yield here, sorted(names)


def sections(text):
    """[(heading, body)] of every section below the title."""
    marks = list(SECTION.finditer(text))
    return [(mark[1].strip(), text[mark.end():marks[number + 1].start() if number + 1 < len(marks) else len(text)].strip())
            for number, mark in enumerate(marks)]


def store_of(title):
    found = [store for store, pattern in STORES if pattern.search(title)]
    return found[0] if len(found) == 1 else None


def locale_for(code, locales):
    """The listing language a folder or file name stands for: the same code, or the only one of that language."""
    wanted = code.replace("_", "-").lower()
    exact = [item for item in locales if item.lower() == wanted]
    alike = [item for item in locales if item.lower().split("-")[0] == wanted] if "-" not in wanted else []
    return exact[0] if exact else alike[0] if len(alike) == 1 else None


def find(repo, platform, locales):
    """{file name relative to the listing folder: (text, place it was read from)} for one target."""
    repo, store = Path(repo), "android" if platform == "android" else "apple"
    rows = {}

    def add(name, value, path):
        if value.strip():
            rows.setdefault(name, []).append((value.strip(), path.relative_to(repo).as_posix()))

    for folder, names in walk(repo):
        parts = folder.relative_to(repo).parts
        tail = ("fastlane", "metadata", "android") if store == "android" else ("fastlane", "metadata")
        if parts[:-1][-len(tail):] == tail and (locale := locale_for(parts[-1], locales)):
            for name in names:
                stem, suffix = os.path.splitext(name)
                if suffix == ".txt" and stem in FASTLANE[store]:
                    add(f"{locale}/{FASTLANE[store][stem]}.txt", read(folder / name), folder / name)
        for name in names:
            if not name.endswith(".md"):
                continue
            path = folder / name
            text = read(path)
            if store == "apple":
                for heading, body in sections(text):
                    if REVIEW.search(heading):
                        add("review_information/notes.txt", body, path)
            for key, pattern in URLS.items():
                for match in pattern.finditer(text):
                    if key != "support_url" or store == "apple":
                        for locale in locales:
                            add(f"{locale}/{key}.txt", match[1].rstrip(".,。、"), path)
            match, title = MARKDOWN.fullmatch(name), TITLE.search(text)
            locale = locale_for(match[1], locales) if match else None
            if not locale or not title or store_of(title[1]) != store:
                continue
            for heading, body in sections(text):
                field = next((key for key, words in HEADINGS[store].items() if heading.lower() in words), None)
                if field:
                    add(f"{locale}/{field}.txt", body, path)
    return {name: found[0] for name, found in rows.items() if len({value for value, _ in found}) == 1}


def fill(repo, platform, locales, folder):
    """Write what `find` returns into the listing files that exist and are empty. [{"file", "from"}]"""
    folder, done = Path(folder), []
    if not Path(repo).is_dir() or not folder.is_dir():
        return done
    for name, (text, place) in sorted(find(repo, platform, locales).items()):
        path = folder / name
        if path.is_file() and not path.is_symlink() and not path.read_text(encoding="utf-8", errors="ignore").strip():
            path.write_text(text + "\n", encoding="utf-8")
            done.append({"file": name, "from": place})
    return done


ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z0-9.-]+")
POLICY = re.compile(r"(?i)privacy[-_ ]?policy|プライバシー")
SHOTS = re.compile(r"\d{2}(?:-(?!no-alpha\.)[A-Za-z0-9_-]+)?\.png\Z")  # device_import.SHOT


def policy_with_contact(repo):
    """The policy document that already names an address, or None. The address itself is not returned."""
    repo = Path(repo)
    for folder, names in walk(repo):
        for name in names:
            if name.endswith((".md", ".html")) and POLICY.search(name) and ADDRESS.search(read(folder / name)):
                return (folder / name).relative_to(repo).as_posix()
    return None


def policy_url(repo):
    """(the privacy policy URL the documents name, the document), or None when they name none or more than one."""
    return find(repo, "ios", ["ja"]).get("ja/privacy_url.txt")


def screenshot_folders(repo, locales, platform="ios"):
    """[(folder, locale)] holding numbered pictures under a folder that names an App Store and a listing language.
    A folder that names a device of the other platform is left out."""
    repo, found = Path(repo), []
    other = re.compile(r"(?i)^(?:iphone|ipad|ios)(?:\b|[-_])" if platform == "macos" else r"(?i)^(?:mac|macos|macbook)(?:\b|[-_])")
    for folder, names in walk(repo):
        parts = folder.relative_to(repo).parts
        if any(other.search(part) for part in parts):
            continue
        if not any(SHOTS.fullmatch(name) for name in names) or "screenshots" not in [part.lower() for part in parts]:
            continue
        locale = next((code for part in reversed(parts) if (code := locale_for(part, locales))), None)
        if locale and any(re.search(r"(?i)^(?:ios|iphone|ipad|macos|mac|apple|app-?store|safari)(?:\b|[-_])", part) for part in parts):
            found.append((folder, locale))
    return found
