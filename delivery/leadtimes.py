"""Store waiting periods that start before a first release can go public, each tied to an official page."""
import json
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "store-lead-times.json"
STALE_DAYS = 180
CLEARED = {"granted", "not_required"}


def row(entry, state, message):
    return {"id": entry.get("id", "unknown"), "title": entry.get("title", ""), "state": state, "message": message,
            "applies_to": entry.get("applies_to", "any"), "source_url": entry.get("source_url", ""),
            "verified_on": entry.get("verified_on")}


def lead_times(platform, saved=None, today=None, path=DATA):
    """Rows saying which waits may apply to this store, verified or not.
    An observed production_access of granted or not_required hides the production gate; nothing is inferred otherwise."""
    today = today or datetime.now(timezone.utc).date()
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))["lead_times"]
        if not isinstance(entries, list):
            raise ValueError()
    except (OSError, ValueError, KeyError, TypeError):
        return [{"id": "unavailable", "title": "待機要因", "state": "unverified", "applies_to": "any", "source_url": "",
                 "verified_on": None, "message": "待機要因の資料を読み込めません。各ストアの公式ヘルプで確認してください。"}]
    access = (saved or {}).get("production_access", {}).get("value")
    rows = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("platform") != platform:
            continue
        if entry.get("gate") == "production_access" and access in CLEARED:
            continue
        who = {"personal": "個人アカウントの場合", "organization": "組織アカウントの場合"}.get(entry.get("applies_to"), "")
        prefix = who + "：" if who else ""
        seen = None
        if entry.get("status") == "verified":
            try:
                seen = datetime.strptime(entry["verified_on"], "%Y-%m-%d").date()
            except (KeyError, TypeError, ValueError):
                seen = None
        if seen is None or seen > today:
            rows.append(row(entry, "unverified", f"{prefix}未確認。日数は断定しません。公式ページで確認してください。"))
        elif (today - seen).days > STALE_DAYS:
            rows.append(row(entry, "stale", f"{prefix}{entry.get('requirement', '')}（{seen} 確認。古いため公式ページで再確認してください）"))
        else:
            rows.append(row(entry, "verified", f"{prefix}{entry.get('requirement', '')}（公式ヘルプで {seen} に確認）"))
    return rows
