"""Declarations that follow from what the app depends on. Read-only: nothing is saved as an answer.

The rules live in data/dependency-declarations.json, each tied to the operator pages it was read from. A hit is
evidence that a declaration may be needed; finding nothing proves nothing."""
import json
import os
from pathlib import Path
import re

import suggest

DATA = Path(__file__).resolve().parent.parent / "data" / "dependency-declarations.json"
SKIP = suggest.SKIP
LIMIT = 1024 * 1024


def load(path=DATA):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def files(repo, wanted):
    for folder, folders, names in os.walk(repo):
        folders[:] = [name for name in folders if not suggest.skipped(name)]
        for name in names:
            path = Path(folder) / name
            if name in wanted and not path.is_symlink():
                yield path


def scan(repo, platform="android", data=None):
    """One row per rule that matched: the answers it points to, what the owner must still do, the files and words
    behind it, and the pages the rule was read from."""
    repo = Path(repo)
    if not repo.is_dir():
        return []
    data = data or load()
    rules = [rule for rule in data["rules"] if rule["store"] in ("any", platform)]
    wanted = {name for rule in rules for name in rule["files"]}
    found = {}
    for path in files(repo, wanted):
        try:
            if path.stat().st_size > LIMIT:
                continue
            text = re.sub(r"<!--.*?-->", "", path.read_text(encoding="utf-8", errors="ignore"), flags=re.S)
        except OSError:
            continue
        for rule in rules:
            if path.name not in rule["files"]:
                continue
            for match in re.finditer(rule["pattern"], text):
                row = found.setdefault(rule["id"], {
                    "id": rule["id"], "label": rule["label"], "answers": rule["answers"], "needs": rule["needs"],
                    "data_disclosure": rule["data_disclosure"], "play_screens": rule["play_screens"],
                    "sources": [{"url": item["url"], "verified_on": item["verified_on"]} for item in rule["sources"]],
                    "evidence": [], "matches": []})
                evidence = f"{path.relative_to(repo).as_posix()}: {match.group(0)}"
                if evidence not in row["evidence"]:
                    row["evidence"].append(evidence)
                if match.group(0) not in row["matches"]:
                    row["matches"].append(match.group(0))
    return list(found.values())


def foreground_service_types(findings, data=None):
    """The foreground service types the manifest permissions point to, as the Play Console declaration names them."""
    types = (data or load())["foreground_service_types"]
    names = []
    for row in findings:
        if row["id"] == "FOREGROUND-SERVICE":
            for match in row["matches"]:
                permission = match.rsplit(".", 1)[-1]
                names.append(types.get(permission, permission))
    return list(dict.fromkeys(names))


def summary(findings):
    """For `resume`: what the dependencies say, and which declaration answers they point to. Never gates."""
    answers = {}
    for row in findings:
        for key, value in row["answers"].items():
            codes = answers.setdefault(key, [])
            codes.extend(code for code in value.split(",") if code not in codes)
    return {"state": "found" if findings else "none", "libraries": [row["label"] for row in findings],
            "answers": {key: ",".join(codes) for key, codes in answers.items()},
            "rule": "依存は根拠であって回答ではない。本人と確認してから `intake` で保存する。見つからないことは「なし」の根拠にしない。"}
