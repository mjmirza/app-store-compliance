"""Import what was done on a store's own screens (read back by a person or a browser tool) into the ledger, item by item.

The ledger cannot see Play Console or App Store Connect. Without this, work finished on those screens stays "not done"
in `resume`. Each item names one thing read back from a screen, with the console URL it was read from. It is evidence
of a reading, never an approval. Secrets and contact addresses are refused here and never stored."""
import json

import privacy_text

# 画面で読み戻せる申告・設定の状態。
STATUS = ("complete", "draft", "pending", "not_applicable", "unknown")
# 掲載文だけが取れる状態。保存して審査へ送り、結果を待っている（まだ公開ページには出ていない）。
IN_REVIEW = "in_review"
REVIEWED_ITEMS = ("listing_text",)

# 既存の「ストアの申告」（record-store-conditions の declarations）へ渡す項目。
DECLARATION_ITEMS = {
    "data_safety": "データセーフティ", "target_audience": "ターゲット層とコンテンツ", "child_law_attestation": "児童関連法令の準拠保証",
    "age_rating": "コンテンツのレーティング（年齢制限）", "app_privacy": "Appのプライバシー", "encryption": "輸出コンプライアンス（暗号化）",
    "advertising": "広告の有無", "app_access": "アプリのアクセス（審査用ログイン）", "content_rights": "コンテンツの権利",
    "trader_status": "トレーダーの申告", "foreground_service": "フォアグラウンドサービス",
}
# このモジュールの表に保存する項目（版またはアプリに結びつく）。
OWN_ITEMS = {
    "listing_text": ("ストア掲載文", "release"),
    "tester_list": ("テスターの割り当て（件数はメモへ。アドレスは書かない）", "release"),
    "health_apps": ("健康アプリの申告", "app"),
    "financial_features": ("金融機能の申告", "app"),
    "government_apps": ("政府系アプリの申告", "app"),
    "news_app": ("ニュースアプリの申告", "app"),
    "app_category": ("アプリのカテゴリ・連絡先の設定", "app"),
    "pricing": ("価格と配信国の設定", "release"),
    "managed_publishing": ("公開の管理（承認後に手動で公開）", "release"),
}
# 画面での呼び名・書き方の揺れ。
ALIASES = {
    "content_rating": "age_rating", "rating": "age_rating", "ads": "advertising", "data-safety": "data_safety",
    "datasafety": "data_safety", "health": "health_apps", "health_app": "health_apps", "listing": "listing_text",
    "release_state": "release", "testers": "tester_list", "tester": "tester_list",
}
RELEASE = "release"
RELEASE_STATES = {
    "android": {"draft": "RELEASE_LIFECYCLE_STATE_NOT_SENT_FOR_REVIEW", "in_review": "RELEASE_LIFECYCLE_STATE_IN_REVIEW",
                "approved": "RELEASE_LIFECYCLE_STATE_APPROVED_NOT_PUBLISHED", "published": "RELEASE_LIFECYCLE_STATE_PUBLISHED",
                "rejected": "RELEASE_LIFECYCLE_STATE_NOT_APPROVED"},
    "ios": {"draft": "PREPARE_FOR_SUBMISSION", "in_review": "WAITING_FOR_REVIEW", "approved": "PENDING_DEVELOPER_RELEASE",
            "published": "READY_FOR_SALE", "rejected": "REJECTED"},
}
RELEASE_STATES["macos"] = RELEASE_STATES["ios"]


def canonical(item):
    item = (item or "").strip().lower().replace(" ", "_")
    return ALIASES.get(item, item)


def known():
    return sorted({*DECLARATION_ITEMS, *OWN_ITEMS, RELEASE})


def check_note(note):
    note = (note or "").strip()
    if len(note) > 500 or privacy_text.kinds(note):
        raise ValueError("メモは500文字以内で、連絡先・URL・認証情報を含めないでください。")
    return note


def release_state(platform, value):
    mapped = RELEASE_STATES.get(platform, {}).get((value or "").strip().lower())
    return mapped or value


def check_value(item, value):
    if item == RELEASE:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("画面で見た版の状態を指定してください（draft / in_review / approved / published / rejected、またはストアの状態名）。")
        return value.strip()
    if item == "managed_publishing":
        if value not in ("on", "off"):
            raise ValueError("公開の管理は on か off を指定してください。")
        return value
    allowed = (*STATUS, IN_REVIEW) if item in REVIEWED_ITEMS else STATUS
    if value not in allowed:
        raise ValueError("状態は " + " / ".join(allowed) + " のいずれかを指定してください。"
                         + ("" if item in REVIEWED_ITEMS or value != IN_REVIEW else
                            "（in_review は掲載文 listing_text だけに使えます。版の審査中は release に記録します。）"))
    return value


def title(item):
    return DECLARATION_ITEMS.get(item) or OWN_ITEMS.get(item, (item,))[0]


def save(db, release, scope, item, value, source, note, local, time):
    """One reading of one item. `local` is the digest of the local inputs the screen was compared with: if they change
    afterwards, the reading no longer describes them."""
    with db:
        db.execute("INSERT INTO store_states(release,scope,item,value,source,note,local,time) VALUES (?,?,?,?,?,?,?,?)",
                   (release["id"], scope, item, json.dumps(value), source, note, local, time))


def latest(db, release, app_scope, release_scope):
    rows = db.execute("""SELECT * FROM store_states WHERE id IN (
        SELECT MAX(id) FROM store_states WHERE (scope=? OR (scope=? AND release=?)) GROUP BY item) ORDER BY item""",
                      (app_scope, release_scope, release["id"]))
    return {row["item"]: row for row in rows}


def report(db, release, app_scope, release_scope, local_digests):
    """Every saved reading, newest per item. A reading is `stale` when the local inputs it was compared with changed."""
    rows = []
    for item, row in latest(db, release, app_scope, release_scope).items():
        value = json.loads(row["value"])
        stale = bool(row["local"]) and row["local"] != local_digests.get(item, row["local"])
        rows.append({"item": item, "title": title(item), "value": value, "state": "stale" if stale else "recorded",
                     "source": row["source"], "observed_at": row["time"], **({"note": row["note"]} if row["note"] else {}),
                     "evidence": "store_console_readback"})
    return rows


def complete(rows, item):
    """True when the item was read back as done and nothing local changed since."""
    return any(row["item"] == item and row["state"] == "recorded" and row["value"] in ("complete", "not_applicable")
               for row in rows)


def in_store(rows, item):
    """True when the item is on the store's side (done, or saved and sent for review) and nothing local changed since."""
    return complete(rows, item) or any(row["item"] == item and row["state"] == "recorded" and row["value"] == IN_REVIEW
                                       for row in rows)
