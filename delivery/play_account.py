"""Play developer account kind (personal or organization) against the declarations only an organization may make.

The kind is kept on the profile target as `play_account`. Which declarations are organization-only comes from
data/play-account-restrictions.json, each entry tied to Google's own page and the day it was read. A declaration marked
`check` is only a prompt to look: it never blocks. An unknown or not-yet-created account is a warning, never a block,
because the person may still create an organization account."""
import json
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "play-account-restrictions.json"
KINDS = (("personal", "個人"), ("organization", "組織"), ("none", "未作成"))
KIND_KEYS = {key for key, _ in KINDS}
REQUIRES_ORG = "required"
PAGE = "https://support.google.com/googleplay/android-developer/answer/13634885"


def facts():
    with open(DATA, encoding="utf-8") as handle:
        return json.load(handle)


def restrictions():
    return {item["code"]: item for item in facts()["restrictions"]}


def assess(account, regulated):
    """The account kind against a saved `regulated` answer. state: ok, warn (look at it) or blocked (the store rejects it).

    Only a verified entry states a requirement; an unverified one is listed as unconfirmed and never blocks."""
    chosen = [code for code in (regulated or "").split(",") if code]
    table = restrictions()
    rows = []
    for code in chosen:
        item = table.get(code)
        if not item:
            continue
        verified = item["status"] == "verified"
        rows.append({"code": code, "title": item["title"], "level": item["level"] if verified else "unconfirmed",
                     "screen": item["declaration_screen"], "fact": item["fact"] if verified else "",
                     "scope_note": item.get("scope_note", ""), "source_url": item["source_url"],
                     "verified_on": item.get("verified_on", "")})
    if not rows:
        return {"state": "ok", "account": account or "unknown", "restricted": [], "message": ""}
    needs = [row for row in rows if row["level"] == REQUIRES_ORG]
    for row in rows:
        row["state"] = ("ok" if account == "organization" else "blocked" if account == "personal" and row["level"] == REQUIRES_ORG
                        else "warn")
    titles = "、".join(row["title"] for row in rows)
    if account == "organization":
        return {"state": "ok", "account": account, "restricted": rows, "message": ""}
    if account == "personal" and needs:
        message = ("個人アカウントでは公開できない申告です（Googleは組織アカウントを必須としています）: "
                   + "、".join(row["title"] for row in needs)
                   + "。このまま審査に提出すると、Play Console 要件違反として否認されます。"
                   "送る前に、組織アカウントへ移す（公式の所有権移転、D-U-N-S番号が必要）か、申告が実態と合っているか見直してください。")
        return {"state": "blocked", "account": account, "restricted": rows, "message": message, "source_url": PAGE}
    if needs:
        return {"state": "warn", "account": account or "unknown", "restricted": rows, "source_url": PAGE,
                "message": ("Playの開発者アカウントの種類が未確認です。次の申告は組織アカウントでなければ否認されます: "
                            + "、".join(row["title"] for row in needs)
                            + "。`play-account <アプリID> --set personal|organization|none` で種類を登録してください。")}
    return {"state": "warn", "account": account or "unknown", "restricted": rows, "source_url": PAGE,
            "message": f"申告「{titles}」: 健康・フィットネスの機能だけなら個人アカウントでも出せますが、"
                       "ヘルスアプリ申告で医療の区分・医療機器・人を対象とする研究を選ぶなら組織アカウントが必要です。"}


def screen_notes(assessment):
    """Per declaration screen of play-script: the restriction that applies to it."""
    notes = {}
    for row in assessment["restricted"]:
        if row["state"] != "ok" and (row["screen"] not in notes or row["level"] == REQUIRES_ORG):
            notes[row["screen"]] = {"level": row["level"], "state": row["state"], "message": assessment["message"]}
    return notes
