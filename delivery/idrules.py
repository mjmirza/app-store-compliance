"""Rules for the IDs a person types while creating an app in a store, and the check of a chosen Bundle ID against them.

The character rules are the ones read from each operator's own page (data/store-id-rules.json). The two-segment rule is
a Launch Tower house rule: both stores show IDs in reverse-DNS form."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import privacy_text

DATA = Path(__file__).resolve().parent.parent / "data" / "store-id-rules.json"
STALE_DAYS = 180
FAMILY = {"ios": "apple", "macos": "apple", "android": "android"}
APPLE_CHARACTER = re.compile(r"[A-Za-z0-9.-]")
ANDROID_SEGMENT = re.compile(r"[A-Za-z][A-Za-z0-9_]*\Z")
COMMON_SEGMENT = re.compile(r"[A-Za-z][A-Za-z0-9]*\Z")
STORE_NAME = {"apple": "Apple（App Store）", "android": "Google Play / Android"}


def families_of(platforms):
    """The store families for these platforms. With none chosen yet, both: the strictest reading is the safe one."""
    chosen = {FAMILY[p] for p in platforms or () if p in FAMILY}
    return sorted(chosen) or ["android", "apple"]


def requirement(entry):
    """The rule in Japanese when the data has it (shown on screen), otherwise as it was read."""
    return entry.get("requirement_ja") or entry.get("requirement", "")


def row(entry, state, message):
    return {"id": entry.get("id", "unknown"), "family": entry.get("family", ""), "field": entry.get("field", ""),
            "title": entry.get("title_ja") or entry.get("title", ""), "state": state, "message": message,
            "irreversible": bool(entry.get("irreversible")), "source_url": entry.get("source_url", ""),
            "verified_on": entry.get("verified_on")}


def id_rules(platforms=None, today=None, path=DATA):
    """Rows saying which ID and name rules apply to the chosen stores, verified or not."""
    today = today or datetime.now(timezone.utc).date()
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))["id_rules"]
        if not isinstance(entries, list):
            raise ValueError()
    except (OSError, ValueError, KeyError, TypeError):
        return [{"id": "unavailable", "family": "", "field": "", "title": "IDのルール", "state": "unverified",
                 "message": "IDのルールの資料を読み込めません。各ストアの公式ヘルプで確認してください。",
                 "irreversible": False, "source_url": "", "verified_on": None}]
    wanted = set(families_of(platforms))
    rows = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("family") not in wanted:
            continue
        seen = None
        if entry.get("status") == "verified":
            try:
                seen = datetime.strptime(entry["verified_on"], "%Y-%m-%d").date()
            except (KeyError, TypeError, ValueError):
                seen = None
        if seen is None or seen > today:
            rows.append(row(entry, "unverified", "未確認。形式や日数は断定しません。公式ページで確認してください。"))
        elif (today - seen).days > STALE_DAYS:
            rows.append(row(entry, "stale", f"{requirement(entry)}（{seen} 確認。古いため公式ページで再確認してください）"))
        else:
            rows.append(row(entry, "verified", f"{requirement(entry)}（公式ページで {seen} に確認）"))
    return rows


def suggestion(value):
    """A corrected ID when removing the refused characters leaves every segment valid, otherwise nothing."""
    segments = [re.sub(r"[^A-Za-z0-9]", "", part) for part in value.split(".")]
    if len(segments) < 2 or not all(COMMON_SEGMENT.fullmatch(part) for part in segments):
        return ""
    return ".".join(segments)


def bundle_problem(value, platforms=None):
    """None when the ID is acceptable to every chosen store, otherwise a sentence saying which store refuses what."""
    families = families_of(platforms)
    if privacy_text.kinds(value):
        # The refusal lists neither the offending part nor a corrected example: both would repeat the value.
        return "Bundle ID / パッケージ名に、メールアドレス・電話番号・URLのような値は使えません。com.example.app の形で入力してください。"
    segments = value.split(".")
    if len(segments) < 2 or any(not part for part in segments):
        return "Bundle ID / パッケージ名は com.example.app のように、空でない部分をドットで2つ以上つなげてください。"
    reasons = []
    if "apple" in families:
        bad = sorted({c for c in value if not APPLE_CHARACTER.fullmatch(c)})
        if bad:
            reasons.append(f"{STORE_NAME['apple']}では {' '.join(bad)} は使えません（使えるのは英数字・ハイフン・ピリオド）。")
    if "android" in families:
        bad = [part for part in segments if not ANDROID_SEGMENT.fullmatch(part)]
        if bad:
            reasons.append(f"{STORE_NAME['android']}では、各部分を英字で始め、英数字とアンダースコアだけにします"
                           f"（ハイフンと、数字で始まる部分は使えません）。該当：{' '.join(bad)}")
    if not reasons:
        return None
    text = " ".join(reasons)
    if len(families) == 2:
        text += " 両方のストアで使うなら、各部分を英字で始め、英数字だけにしてください。"
    fixed = suggestion(value)
    if fixed and fixed != value and not bundle_problem(fixed, platforms):
        text += f" 例　{fixed}"
    return text
