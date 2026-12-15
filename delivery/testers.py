"""Tester plan helpers. Tester addresses are personal data: they are counted here and never returned, stored or logged.

`start` keeps only the plan (A: own account only, B: others too), a head count and whether the list is ready.
`check` reads addresses the person pipes in on stdin for one run and returns counts and positions only."""
import re

from leadtimes import DATA, lead_times
import json

PLAN_SELF, PLAN_OTHERS = "self", "others"
ADDRESS = re.compile(r"[^@\s,;<>]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+\Z")
SPLIT = re.compile(r"[\s,;、]+")
PERSONAL_ID = "GOOGLE-PLAY-PERSONAL-CLOSED-TEST"


def play_minimum(path=DATA):
    """(testers, days) of the verified personal-account closed test, or None when the page is not verified."""
    try:
        for entry in json.loads(path.read_text(encoding="utf-8"))["lead_times"]:
            if entry.get("id") == PERSONAL_ID and entry.get("status") == "verified":
                return int(entry["min_testers"]), int(entry["min_days"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def list_name(app):
    """Name for the Play Console tester list: the app id plus -testers, so it is found again and shared between tracks.
    Play's length limit for a list name is not confirmed, so keep it short."""
    return f"{app[:40].strip('-')}-testers"


def check(text, minimum=None):
    """Counts for the addresses in `text`. The result has numbers and 1-based positions of rejected entries, no address."""
    entries = [part for part in SPLIT.split(text or "") if part]
    seen, valid, invalid_at, duplicates = set(), 0, [], 0
    for number, entry in enumerate(entries, 1):
        if not ADDRESS.match(entry):
            invalid_at.append(number)
        elif entry.lower() in seen:
            duplicates += 1
        else:
            seen.add(entry.lower())
            valid += 1
    minimum = play_minimum() if minimum is None else minimum
    result = {"count": valid, "invalid": len(invalid_at), "invalid_positions": invalid_at[:20], "duplicates": duplicates}
    if minimum:
        result["play_personal_minimum"] = {"testers": minimum[0], "days": minimum[1], "met": valid >= minimum[0],
                                           "note": "個人アカウントの製品版アクセスの条件。人数にはあなた自身も数えます（公式の表現に合わせて確認してください）。"}
    return result


def notes(values, waits):
    """Messages for the chosen plan, drawn from the same lead-time rows `start` shows."""
    plan = values.get("tester_plan")
    chosen = values.get("platforms", "").split(",")
    result = []
    if "android" in chosen and plan == PLAN_SELF:
        personal = [row for row in waits if row["id"] == PERSONAL_ID]
        if values.get("play_account") in ("personal", None, "pending") and personal:
            result.append("Aは内部テストには足ります。ただし個人のPlay開発者アカウントは、製品版の前に12人以上が14日以上続けてオプトインした"
                          "クローズドテストが必要です（" + personal[0]["source_url"] + "）。製品版まで出すなら、Bで人数を集めてください。")
    minimum = play_minimum()
    count = values.get("tester_count")
    if ("android" in chosen and plan == PLAN_OTHERS and minimum and count not in (None, "pending") and count.isdigit()
            and int(count) < minimum[0] and values.get("play_account") in ("personal", None, "pending")):
        result.append(f"予定人数が{count}人で、個人アカウントのクローズドテストの最低{minimum[0]}人に届きません。")
    if {"ios", "macos"} & set(chosen) and plan:
        result.append("Apple（TestFlight）のテスト人数の最低条件は、Launch Towerの資料では未確認です。テスターの追加はApp Store Connectの画面で行います。")
    if plan == PLAN_SELF and "android" in chosen and values.get("play_account") == "organization":
        result.append("組織アカウントの待機条件は未確認です。公式ページで確認してください。")
    return result
