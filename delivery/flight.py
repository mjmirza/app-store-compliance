"""打ち上げ状態の導出。確認結果を言い換えるだけで、完了の判定は増やさない。"""

SYSTEMS = (
    ("airframe", "機体（ビルド）", ("source", "build_preflight", "artifact")),
    ("payload", "搭載物（掲載と申告）", ("metadata", "screenshots", "declarations", "store_declarations", "child_law_attestation")),
    ("control", "管制（アカウントと条件）", ("account", "account_setup", "conditions", "intake_production", "storefront",
                                     "store_regions", "production_access", "checklist")),
    ("trial", "試験（実機）", ("device", "qa", "test_regressions")),
)
# 公開確認は打ち上げそのものなので、系統には数えない。
OUTSIDE = {"publication"}


def systems(checks, non_gating, test_steps=None):
    known = {name for _, _, names in SYSTEMS for name in names}
    result = []
    for identifier, title, names in SYSTEMS:
        rows = [item for item in checks
                if item.get("category") not in non_gating and item["name"] not in OUTSIDE
                and (item["name"] in names or identifier == "control" and item["name"] not in known)]
        states = [item["state"] for item in rows]
        if identifier == "trial" and test_steps:
            states.append("pass" if test_steps[0]["code"] == "test_complete"
                          else "blocked" if any(item["state"] == "blocked" for item in test_steps) else "pending")
        passed = states.count("pass")
        status = ("none" if not states else "blocked" if "blocked" in states else
                  "complete" if passed == len(states) else "partial" if passed else "pending")
        result.append({"id": identifier, "title": title, "status": status, "passed": passed, "total": len(states)})
    return result


def flight(phase, steps, checks, non_gating):
    parts = systems(checks, non_gating, steps if phase == "test" else None)
    counted = [item for item in parts if item["status"] != "none"]
    ready = sum(item["status"] == "complete" for item in counted)
    first = steps[0]
    code = first["code"]
    failed = {item["name"] for item in checks if item["state"] == "blocked" and item.get("category") not in non_gating}
    if code == "complete":
        state, label, headline = "launched", "打ち上げ成功", "打ち上げ成功。予定地域で公開を確認しました"
    elif code == "test_complete":
        state, label, headline = "hopped", "試験飛行を記録", "試験飛行の確認を記録しました"
    elif code == "review":
        state, label, headline = "countdown", "点火待ち", "点火待ち。ストアの審査・処理を待っています"
    elif code == "approval":
        state, label, headline = "go", "GO判定", "GO判定。本人の確認を待っています"
    elif code == "publication":
        state, label, headline = "confirming", "公開を確認中", "打ち上げを追跡中。予定地域での公開を確認します"
    elif code == "review_feedback" or first["state"] == "blocked" and (phase == "test" or code in failed):
        state, label, headline = "hold", "ホールド", f"ホールド：{first['title']}"
    else:
        state, label = "preparing", "準備中"
        headline = f"打ち上げ準備中　{len(counted)}系統中{ready}系統が確認済み"
    return {"state": state, "label": label, "headline": headline, "reason": first["reason"], "systems": parts}
