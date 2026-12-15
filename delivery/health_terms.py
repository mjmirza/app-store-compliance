"""Candidate Play Health apps declaration categories found in an app's source, assets and strings.

A hit is a candidate, never a decision: the words are Launch Tower's own selection from Google's category definitions
(data/health-declaration-terms.json), and finding nothing proves nothing. Each hit names the file and line; the line's text
is not returned."""
import json
import os
from pathlib import Path
import re

DATA = Path(__file__).resolve().parent.parent / "data" / "health-declaration-terms.json"
SKIP = {".git", ".claude", ".dart_tool", ".gradle", ".build", "build", "node_modules", "Pods", "DerivedData", "vendor",
        ".idea", "coverage"}
# Folders skipped by their path from the app folder, not by their name alone.
SKIP_PATHS = {"ios/Flutter", "macos/Flutter"}
EXTENSIONS = {".dart", ".kt", ".kts", ".java", ".swift", ".m", ".mm", ".xml", ".json", ".arb", ".strings", ".stringsdict",
              ".xcstrings", ".yaml", ".yml", ".properties", ".txt", ".md", ".html", ".csv", ".ts", ".tsx", ".js", ".jsx",
              ".vue", ".svelte", ".plist", ".po"}
IGNORED = ("package-lock.json", "pubspec.lock", "yarn.lock", ".g.dart", ".min.js", ".freezed.dart")
LIMIT = 1024 * 1024
FILES = 4000
PER_CATEGORY = 5
NOTE = ("候補であり判定ではありません。語はLaunch TowerがGoogleの区分の定義から選んだもので、Googleの一覧ではありません。"
        "見つからなかったことは「健康機能がない」の根拠になりません。ヘルスアプリ申告は、画面の選択肢を読んで本人が決めます。")


def catalog():
    with open(DATA, encoding="utf-8") as handle:
        return json.load(handle)


def pattern(terms):
    """ASCII words match on ASCII word boundaries (a neighbouring Japanese character does not count), case-insensitively; other words match as they are."""
    parts = [r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])" if term.isascii() else re.escape(term) for term in terms]
    return re.compile("|".join(parts), re.IGNORECASE)


def files(repo, state=None):
    """The files read, at most FILES of them. `state["truncated"]` is set when more were left unread."""
    count = 0
    base = Path(repo)
    for folder, folders, names in os.walk(repo):
        here = Path(folder)
        folders[:] = sorted(name for name in folders
                            if name not in SKIP and (here / name).relative_to(base).as_posix() not in SKIP_PATHS)
        for name in sorted(names):
            path = here / name
            if path.suffix.lower() in EXTENSIONS and not name.endswith(IGNORED) and not path.is_symlink():
                count += 1
                if count > FILES:
                    if state is not None:
                        state["truncated"] = True
                    return
                yield path


def candidates(repo, state=None):
    """Categories with at least one hit: {id, group, org_only, title, definition, hits: [{file, line, term}]}.
    `state["truncated"]` is set when the file limit stopped the search."""
    repo = Path(repo)
    if not repo.is_dir():
        return []
    data = catalog()
    rules = [(item, pattern(item["terms"])) for item in data["categories"]]
    found = {item["id"]: [] for item in data["categories"]}
    for path in files(repo, state):
        try:
            if path.stat().st_size > LIMIT:
                continue
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        name = path.relative_to(repo).as_posix()
        for number, text in enumerate(lines, 1):
            for item, regex in rules:
                hits = found[item["id"]]
                if len(hits) < PER_CATEGORY and (match := regex.search(text)):
                    hits.append({"file": name, "line": number, "term": match.group(0)})
    return [{"id": item["id"], "group": item["group"], "org_only": item["org_only"], "title": item["title"],
             "definition": item["definition"], "hits": found[item["id"]]}
            for item in data["categories"] if found[item["id"]]]


def report(repo):
    data = catalog()
    state = {"truncated": False}
    found = candidates(repo, state)
    result = {"note": NOTE, "source_url": data["source_url"], "verified_on": data["verified_on"], "candidates": found}
    if state["truncated"]:
        result["truncated"] = True
        result["truncated_note"] = (f"ファイルが多いため、最初の{FILES}件だけを読みました。残りのファイルは見ていないので、"
                                    "候補がないことの根拠にはなりません。")
    return result
