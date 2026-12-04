"""配信全体の段階と現在地の導出。残っている工程を並べ直すだけで、完了の判定は増やさない。"""

STAGES = (
    ("setup", "登録・範囲"),
    ("preflight", "事前確認"),
    ("prepare", "監査・素材準備"),
    ("build", "ビルド投入"),
    ("test", "テスト配信"),
    ("review", "審査"),
    ("publish", "公開確認"),
)
SKIPPED = {"test": {"review", "publish"}, "production": {"test"}}
CODES = {
    # 表にない工程コードは「監査・素材準備」に置く。
    "preflight": ("registration", "account", "account_setup", "store_connection"),
    "build": ("artifact", "upload_build", "store_build", "device", "qa", "test_regressions"),
    "test": ("distribution", "test_approval", "test_audience", "participation", "availability", "installation",
             "device_mismatch", "device_identity", "running_app_mismatch", "test_plan", "test_complete"),
    "review": ("production_access", "storefront", "review_draft", "review", "review_feedback", "store_readback",
               "store_state", "approval"),
    "publish": ("publication", "complete"),
}
STAGE_OF = {code: stage for stage, codes in CODES.items() for code in codes}
# ストアが対象版を持っている間は、手元で残った確認があっても現在地を戻さない。
IN_STORE = {"review", "publication"}
OTHERS = {"store", "tester"}


def stage_of(phase, item):
    code = item["code"]
    # テスト phase の qa はテスターの操作確認、本番の qa は提出するビルドの確認。
    if phase == "test" and code == "qa":
        return "test"
    if code == "approval" and item.get("command", [""])[-1] == "publish":
        return "publish"
    return STAGE_OF.get(code, "prepare")


def priority(item):
    if item["state"] in ("blocked", "ready"):
        return 0 if item["state"] == "blocked" else 1
    return 3 if item["owner"] in OTHERS else 2


def journey(phase, steps, non_gating):
    skipped = SKIPPED[phase]
    order = [key for key, _ in STAGES if key not in skipped]
    finished = steps[0]["code"] in ("complete", "test_complete")
    remaining = {}
    if not finished:
        for item in steps:
            if item["state"] != "complete" and item.get("check_category") not in non_gating:
                remaining.setdefault(stage_of(phase, item), []).append(item)
    current, chosen = order[-1], None
    if remaining:
        held = stage_of(phase, steps[0]) if steps[0]["code"] in IN_STORE else None
        current = held or next(key for key in order if key in remaining)
        chosen = min(remaining[current], key=priority)
    owner = chosen["owner"] if chosen else "none"
    position = ("done" if not chosen else "attention" if chosen["state"] == "blocked"
                else "waiting" if owner in OTHERS else "current")
    stages = []
    for key, title in STAGES:
        if key in skipped:
            state = "skipped"
        elif key == current:
            state = position
        else:
            state = "done" if not chosen or order.index(key) < order.index(current) else "upcoming"
        stages.append({"key": key, "title": title, "state": state, "owner": owner if key == current else "none"})
    return {"stages": stages, "current": current, "turn": owner,
            "next": {"code": chosen["code"], "title": chosen["title"]} if chosen else None}
