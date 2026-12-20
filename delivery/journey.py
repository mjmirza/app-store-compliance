"""配信全体の段階と現在地の導出。残っている工程を並べ直すだけで、完了の判定は増やさない。"""

STAGES = (
    ("setup", "打ち上げ計画（アプリと出すストア）"),
    ("preflight", "発射前点検（アカウントと環境）"),
    ("prepare", "積み込み（点検と素材）"),
    ("build", "機体の組み立て（ビルド）"),
    ("test", "試験飛行（テスト配信）"),
    ("review", "発射判定（ストアの審査）"),
    ("publish", "打ち上げ（公開の確認）"),
)
SKIPPED = {"test": {"review", "publish"}, "production": {"test"}}
CODES = {
    # 表にない工程コードは「監査・素材準備」に置く。
    "preflight": ("registration", "account", "account_setup", "store_connection"),
    "build": ("artifact", "upload_build", "store_build", "apple_processing", "apple_processing_failed", "device", "qa",
              "test_regressions"),
    "test": ("distribution", "test_approval", "test_audience", "participation", "availability", "installation",
             "device_mismatch", "device_identity", "running_app_mismatch", "test_plan", "test_complete"),
    "review": ("production_access", "storefront", "review_draft", "review", "review_feedback", "store_readback",
               "store_state", "managed_publishing", "approval"),
    "publish": ("publication", "complete"),
}
STAGE_OF = {code: stage for stage, codes in CODES.items() for code in codes}
# ストアが対象版を持っている間（審査中・審査結果への対応・公開の本人確認・公開の確認）は、ストアの工程が先頭に立つ。
# 手元で残った確認や未回答の質問があっても、現在地をそれより前へ戻さない。発射台（flight.py）も同じ先頭の工程で判定する。
IN_STORE = {"review", "review_feedback", "approval", "publication"}
OTHERS = {"store", "tester"}
# 開始時の確認リストが未回答の間は、何より先にそれを答える。画面の「次にすること」と同じ一手。
INTAKE = {"code": "intake", "title": "最初の質問に答える", "owner": "owner", "state": "ready",
          "reason": "開始時の確認リストがまだ保存されていません。", "resume_when": "最初の質問に答えて保存する。"}
# 画面が「次にすること」をこの一手だけで描けるよう、工程の中身も渡す。
NEXT_FIELDS = ("code", "title", "owner", "state", "reason", "resume_when", "device", "category", "command")
# 画面に直す手段がなく、AIアシスタントに貼る文面を次の一手に添える工程（autopilot.request）。どれも、go がやり直す監査で
# 片づく。公開の記録や本人の回答で片づく工程（ポリシーのページ、差し戻しへの対応）は入れない。
ASKED = ("source", "build_preflight", "metadata", "screenshots")
# 本人が選ぶだけで片づく工程。次の一手に質問を添え、シンプル表示がその場でボタンとして出す（autopilot.question）。
DECIDED = ("public_pages", "listing_copy", "contacts", "testers")
# 本人がストアの画面でする工程。次の一手がこの中にあれば、同じ段階に残っている分を `at_store` にまとめて返し、
# ストアを開くのを1回で済ませる。済んだことの記録（読み戻して記録する、ストアを読み取る）は、工程ごとのまま変えない。
AT_STORE = ("registration", "account", "account_setup", "store_connection", "declarations", "store_declarations",
            "child_law_attestation", "store_regions", "distribution", "test_approval", "production_access", "storefront",
            "store_build", "store_state", "managed_publishing", "play_review_save", "play_edit_reconcile")
PERSON = {"owner", "operator"}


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


def journey(phase, steps, non_gating, intake_pending=False):
    skipped = SKIPPED[phase]
    order = [key for key, _ in STAGES if key not in skipped]
    finished = steps[0]["code"] in ("complete", "test_complete")
    remaining = {}
    if not finished:
        for item in steps:
            if item["state"] != "complete" and item.get("check_category") not in non_gating:
                remaining.setdefault(stage_of(phase, item), []).append(item)
    current, chosen = order[-1], None
    lead = steps[0]
    in_store = lead["code"] in IN_STORE and lead["state"] != "complete"
    if intake_pending and not finished and not in_store:
        current, chosen = "setup", INTAKE
    elif remaining:
        earliest = next(key for key in order if key in remaining)
        if lead["code"] == "review_feedback":
            # 却下は、手前の段階に止まっている工程（指摘に関係しうる観測済みの問題）があればそこへ戻し、なければ審査に置く。
            current = next((key for key in order if any(item["state"] == "blocked" for item in remaining.get(key, []))),
                           stage_of(phase, lead))
        else:
            current = stage_of(phase, lead) if in_store else earliest
        if current not in remaining:
            current = earliest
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
        # 現在地より後の段階に要対応が残っていれば、件数だけ添える（現在地は動かさない）。
        later = state == "upcoming" and sum(item["state"] == "blocked" for item in remaining.get(key, []))
        stages.append({"key": key, "title": title, "state": state, "owner": owner if key == current else "none",
                       "attention": later or 0})
    following = {field: chosen[field] for field in NEXT_FIELDS if field in chosen} if chosen else None
    if phase == "production" and chosen and chosen["code"] == "approval":
        command = chosen.get("command") or []
        if len(command) == 4 and command[0] == "approval-packet" and command[2:] == ["--action", "submit"]:
            following["review_summary"] = True
    if chosen and at_store(chosen):
        together = [chosen, *(item for item in remaining.get(current, []) if item is not chosen and at_store(item))]
        following["at_store"] = [{"code": item["code"], "title": item["title"]} for item in together]
    return {"stages": stages, "current": current, "turn": owner, "next": following}


def at_store(item):
    return item["code"] in AT_STORE and item["owner"] in PERSON
