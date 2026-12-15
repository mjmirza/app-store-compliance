"""打ち上げ状態の導出。確認結果を言い換えるだけで、完了の判定は増やさない。"""

SYSTEMS = (
    ("airframe", "機体（ビルド）", ("source", "build_preflight", "artifact")),
    ("payload", "積み荷（ストアの説明と申告）", ("metadata", "screenshots", "declarations", "store_declarations", "child_law_attestation")),
    ("control", "管制（アカウントと配信条件）", ("account", "account_setup", "conditions", "intake_production", "storefront",
                                     "store_regions", "production_access", "checklist")),
    ("trial", "試験（実機での動作）", ("device", "qa", "test_regressions")),
)
# 公開確認は打ち上げそのものなので、系統には数えない。
OUTSIDE = {"publication"}


def systems(checks, non_gating, test_steps=None, flown=False, progress=None):
    """progress はテスト記録の段階ごとの結果（端末×参加・入手・インストール・操作確認）。合格した段階だけ進んで見せる。"""
    known = {name for _, _, names in SYSTEMS for name in names}
    result = []
    for identifier, title, names in SYSTEMS:
        rows = [item for item in checks
                if item.get("category") not in non_gating and item["name"] not in OUTSIDE
                and (item["name"] in names or identifier == "control" and item["name"] not in known)]
        states = [item["state"] for item in rows]
        if identifier == "trial" and test_steps:
            # 完了の判定は従来どおり（全工程の記録と搭載の確認）。途中の合格は一部確認として見せるだけで、完了を早めない。
            if test_steps[0]["code"] == "test_complete" and flown:
                record = ["pass"] * max(len(progress or ()), 1)
            else:
                record = list(progress or ())
                if any(item["state"] == "blocked" for item in test_steps):
                    if "blocked" not in record:
                        record.append("blocked")
                elif all(state == "pass" for state in record):
                    record.append("pending")
            states.extend(record)
        passed = states.count("pass")
        status = ("none" if not states else "blocked" if "blocked" in states else
                  "complete" if passed == len(states) else "partial" if passed else "pending")
        result.append({"id": identifier, "title": title, "status": status, "passed": passed, "total": len(states)})
    return result


def flight(phase, steps, checks, non_gating, flown=False, published=False, focus=None, progress=None):
    """flown はテスト版を端末に入れて保留なく確かめた事実、published は過去に公開を確認した記録。
    focus は現在地パネル（journey.next）が示す一手。テスト phase のホールドはこれで判定し、パネルの要対応と揃える。"""
    parts = systems(checks, non_gating, steps if phase == "test" else None, flown, progress if phase == "test" else None)
    counted = [item for item in parts if item["status"] != "none"]
    ready = sum(item["status"] == "complete" for item in counted)
    first = steps[0]
    code = first["code"]
    failed = {item["name"] for item in checks if item["state"] == "blocked" and item.get("category") not in non_gating}
    counts = f"{len(counted)}系統のうち{ready}系統を点検済み"
    if any(item["status"] == "blocked" for item in counted):
        counts, attention = counts + "・要対応あり", "・要対応"
    else:
        attention = ""
    reason = first["reason"]
    # テスト phase の工程には前提条件（アカウント・成果物など）が現れないので、パネルが選んだ一手で止まっているかを見る。
    held = (focus or first) if phase == "test" else first
    if code == "complete" or phase == "production" and published:
        # 公開は起きた事実として残し、後から古くなった確認とは分けて伝える。
        state, label, headline = "launched", "打ち上げ成功", "打ち上げ成功：公開を確認しました"
        reason = "乗組員（アプリが届ける価値）は、ユーザーのもとへ出発しました。公開を確認した記録があります。" + ("" if ready == len(counted) else "現在の確認項目には、確認済みでないものがあります。")
    elif code == "test_complete" and flown and not attention:
        state, label, headline = "hopped", "試験飛行を記録", "試験飛行を記録：テスト配信の確認を記録しました"
    elif code == "test_complete":
        state, label, headline = "recorded", "要対応" if attention else "保留を記録", first["title"] + ("・要対応あり" if attention else "")
    elif code == "review" and counted and ready == len(counted):
        # カウントダウンは全系統が点検済みのときだけ。確認結果が1つもない段階では審査待ちにとどめる。
        state, label, headline = "countdown", "カウントダウン", "カウントダウン：ストアの審査中です"
    elif code == "review":
        state, label, headline = "reviewing", "審査待ち" + attention, f"ストアの審査中　{counts}"
    elif code == "approval":
        state, label, headline = "go", "発射許可待ち" + attention, "発射許可待ち：あなたの承認を待っています" + ("・要対応あり" if attention else "")
    elif code == "publication":
        state, label = "confirming", "追跡中" + attention
        headline = "追跡中：予定地域での公開を確認しています" + ("・要対応あり" if attention else "")
    elif code == "review_feedback" or held["state"] == "blocked" and (
            phase == "test" or code in failed or code in ("store_build", "store_connection", "apple_processing_failed")):
        # 作業名は言わない。次にする作業は journey.next だけが示し、止まっている事実だけをここで伝える。
        state, label, headline = ("hold", "NO-GO", "NO-GO：ストアの審査結果に対応が必要です") if code == "review_feedback" \
            else ("hold", "ホールド", "ホールド：対応が必要です")
    else:
        state, label, headline = "preparing", "打ち上げ準備中" + attention, f"打ち上げ準備中　{counts}"
    return {"state": state, "label": label, "headline": headline, "reason": reason, "systems": parts}
