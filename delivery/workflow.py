"""Derive handoffs from saved facts without turning an observation into approval."""
from pathlib import Path

from flight import flight
from intake import DISTRIBUTION, unresolved
from journey import journey
from storestate import in_store as store_state_in_store

TEST_LABELS = {
    "distribution": "テスト配信",
    "participation": "テスター参加",
    "availability": "端末での入手可否",
    "installation": "端末へのインストール",
    "qa": "実機での操作確認",
}
CHECK_LABELS = {
    "conditions": "配信条件", "screenshots": "掲載画像", "artifact": "署名済み成果物",
    "build_preflight": "アプリの配布設定", "source": "ソース監査", "metadata": "掲載原稿",
    "account": "アカウントと契約", "device": "提出版の実機確認", "declarations": "確定した申告",
    "checklist": "提出前チェックリスト", "storefront": "ストア保存内容との照合",
    "production_access": "Google Playの製品版アクセス", "account_setup": "ストアの認証・契約", "store_regions": "ストアの配信地域との差分",
    "store_declarations": "ストアの未確定申告", "child_law_attestation": "児童関連法令の準拠保証", "test_regressions": "実機QAで観測した重大な問題",
    "qa": "登録済みQA", "publication": "公開確認", "intake_production": "開始時の確認リスト",
    "update_readiness": "公開中アプリの更新の点検", "public_pages": "ポリシーとサポートページの置き場所", "testers": "テスターの人数方針とアドレス", "contacts": "ストアの連絡先メール", "play_account": "Playの開発者アカウントの種類と申告", "listing_copy": "ストア掲載文の書き手と下書きの確認",
}

APPLE_BETA_ACTIVE = {"IN_BETA_TESTING", "IN_EXTERNAL_TESTING"}
PLAY_TRACK_PUBLISHED = "RELEASE_LIFECYCLE_STATE_PUBLISHED"
REVIEW_WAIT = {"WAITING_FOR_REVIEW", "IN_REVIEW", "PENDING_APPLE_RELEASE", "PROCESSING_FOR_DISTRIBUTION",
               "RELEASE_LIFECYCLE_STATE_IN_REVIEW"}
REVIEW_APPROVED = {"PENDING_DEVELOPER_RELEASE", "RELEASE_LIFECYCLE_STATE_APPROVED_NOT_PUBLISHED"}
REVIEW_REJECTED = {"REJECTED", "METADATA_REJECTED", "DEVELOPER_REJECTED", "INVALID_BINARY",
                   "RELEASE_LIFECYCLE_STATE_NOT_APPROVED"}
SUBMISSION_READY = {"PREPARE_FOR_SUBMISSION", "READY_FOR_REVIEW", "RELEASE_LIFECYCLE_STATE_NOT_SENT_FOR_REVIEW"}
PUBLISHED = {"READY_FOR_DISTRIBUTION", "READY_FOR_SALE", PLAY_TRACK_PUBLISHED}
TEST_PREREQUISITES = ("account", "account_setup", "source", "build_preflight", "artifact")
NON_GATING = {"additional_qa", "unverified_risk", "decision"}


APPLE_PROCESSING_RESUME = ("Appleから処理結果のメールが届くか、App Store Connectの「TestFlight」>「Build Uploads」で状態が変わったら"
                           "対象版を再照会する。apple-results に --wait 秒数を付けると、その時間内だけ待って読み直す。"
                           "24時間を超えて処理中のままなら、Feedback AssistantかAppleに問い合わせる。")
REJECTION_RESUME = ("却下理由の本文はApp Store Connect APIでは読めません。App Store Connectの「アプリ」で対象アプリを開き、"
                    "未解決の問題のリンク（View App Review Issues & Messages）から「In Progress」の提出の「Resolve」を開いて、"
                    "App Reviewからのメッセージと指摘番号を読む。")


def current_results(results, receipt):
    """The last Apple processing and review read, unless a later store reading (a manual one, for example) replaced it."""
    if not results or results.get("state") in ("pending", "stale"):
        return None
    if receipt.get("observed_at") and str(results.get("observed_at") or "") < str(receipt["observed_at"]):
        return None
    return results


def apple_build_step(release, results, phase):
    """Apple's processing of the uploaded build: waiting while it runs, needing someone when it failed."""
    build = (results or {}).get("processing") or {}
    stage = build.get("stage")
    upload = build.get("upload") or {}
    state = build.get("processing_state") or upload.get("state")
    label = f"（{state}）" if state else ""
    again = ["resume", release["id"], "--phase", phase, "--store"]
    if stage == "processing":
        task = step("apple_processing", "Appleの処理待ち", "store", "waiting",
                    f"ビルド {release['build']} はAppleで処理中です{label}。", APPLE_PROCESSING_RESUME, args=again)
    elif stage == "upload_incomplete":
        task = step("apple_processing", "ビルドのアップロード完了を確認", "operator", "waiting",
                    f"Appleはビルド {release['build']} のアップロードの完了を待っています{label}。",
                    "投入に使ったツールの結果を確認し、アップロードを終えてから対象版を再照会する。", args=again)
    elif stage == "failed":
        reasons = build.get("reasons") or []
        lines = ["- " + "：".join(value for value in (row.get("code"), row.get("description")) if value) for row in reasons]
        reason = (f"Appleがビルド {release['build']} の処理を失敗として終えました{label}。"
                  + ("\nAppleが示した理由:\n" + "\n".join(lines) if lines else "\n" + (build.get("reason_gap") or "")))
        task = step("apple_processing_failed", "Appleのビルド処理の失敗に対応", "operator", "blocked", reason,
                    ("示された理由を直す。" if lines else "App Store Connectの「TestFlight」>「Build Uploads」で対象ビルドの状態を選び、"
                     "エラー・警告・情報を読んで直す。")
                    + "直した成果物を投入して再照会する。"
                    # Appleのヘルプ（Build Uploads、2026-12-10確認）は、失敗したアップロードのビルド番号を再び使えるとしている。
                    + ("アップロードが失敗した場合、同じビルド番号を再び使えます。" if upload.get("state") == "FAILED" else "")
                    + "ビルド番号を変えた場合は、その番号で対象版を登録し直す。", args=again)
    else:
        return None
    if build.get("browser"):
        task["browser"] = build["browser"]
    task["observed_at"] = results.get("observed_at")
    return task


def rejection_step(identifier, remote_state, results):
    """App Review rejected the version or an item of its submission. The reason itself is read on the store's screen."""
    found = (results or {}).get("review") or {}
    if found.get("stage") != "rejected":
        return step("review_feedback", "審査結果を確認", "operator", "blocked",
                    f"最新のストア状態は {remote_state} です。", "公式画面（Resolution Center）で指摘と対象版を確認して対応する。"
                    f"指摘番号は record-rejection {identifier} --guideline 2.1 のように記録すると、該当する修正案を表示します。"
                "直したら同じコマンドの --fixed で内容を記録すると、再提出の準備へ進めます。")
    submission = found.get("submission") or {}
    states = "・".join(value for value in (found.get("version_state"), submission.get("state"), submission.get("item_state")) if value)
    task = step("review_feedback", "審査の却下理由を確認", "operator", "blocked",
                f"App Reviewが対象版を受け付けませんでした（{states}）。" + found.get("reason", {}).get("why", ""),
                REJECTION_RESUME + f"指摘番号は record-rejection {identifier} --guideline 2.1 のように記録すると、該当する修正案を表示します。"
                "直したら同じコマンドの --fixed で内容を記録すると、再提出の準備へ進めます。")
    if found.get("browser"):
        task["browser"] = found["browser"]
    task["observed_at"] = results.get("observed_at")
    return task


def step(code, title, owner, state, reason, resume_when, *, args=None, device=None, retry_only=False):
    info = {"code": code, "title": title, "owner": owner, "state": state, "reason": reason, "resume_when": resume_when}
    if args:
        info["command"] = args
    if device:
        info["device"] = device
    if retry_only:
        info["retry_only"] = retry_only
    return info


def distribution_step(release, testing, receipt):
    rows = testing["stages"]["distribution"]
    if rows and rows[0]["outcome"] == "blocked":
        return step("distribution", "テスト配信の確認", "operator", "blocked", rows[0]["note"],
                    "公式画面で対象ビルドの配信を確認して記録する。")
    if receipt.get("outcome") == "observed":
        build = receipt.get("build", receipt.get("versionCode"))
        if build and build != release["build"]:
            return step("distribution", "ストアの対象ビルドを照合", "operator", "blocked",
                        f"ストアはビルド {build}、対象は {release['build']} です。",
                        "対象トラックで配布ビルドを確認し、対象版の状態を読み直す。")
        state = receipt.get("state")
        if state == "not_observed" and receipt.get("other_builds"):
            seen = "、".join(receipt["other_builds"])
            return step("distribution", "ストアの対象ビルドを照合", "operator", "blocked",
                        f"ストアで確認したビルドは {seen}、対象は {release['build']} です。",
                        "Play Consoleで対象トラックのビルドを照合してから再照会する。")
        if state in APPLE_BETA_ACTIVE or receipt.get("external_state") in APPLE_BETA_ACTIVE or state == PLAY_TRACK_PUBLISHED:
            return None
        if state in ("PROCESSING", "IN_EXPORT_COMPLIANCE_REVIEW", "RELEASE_LIFECYCLE_STATE_IN_REVIEW"):
            return step("distribution", "ストア側の処理を確認", "store", "waiting", f"最新のストア状態は {state} です。",
                        "ストアの処理が進んだあとに対象ビルドを再照会する。", args=["resume", release["id"], "--phase", "test", "--store"])
        if state == "MISSING_EXPORT_COMPLIANCE":
            return step("distribution", "TestFlightの輸出申告", "operator", "waiting",
                        "対象ビルドで輸出コンプライアンスの確認が必要です。",
                        "本人が回答を確認し、App Store Connectで対象ビルドを再照会する。")
        if rows and rows[0]["outcome"] == "pass" and rows[0]["time"] > receipt["observed_at"]:
            return None
        if state == "RELEASE_LIFECYCLE_STATE_NOT_SENT_FOR_REVIEW" and build == release["build"]:
            return step("test_approval", "テスト配信開始の本人確認", "owner", "waiting",
                        "Playで対象ビルドの審査未送信を照合しました。",
                        "公式画面で対象トラック・テスター範囲・同時に送られる変更を確認し、この版で配信を始める個別承認を得る。")
        return step("distribution", "テスト配信を公式画面で確認", "operator", "waiting",
                    f"最新のストア照会で対象ビルドの配信を確認できません（{state}）。",
                    "公式画面で対象トラックまたはテストグループの配信を確認して記録する。")
    if rows and rows[0]["outcome"] == "pass":
        return None
    return step("distribution", "テスト配信を公式画面で確認", "operator", "waiting",
                "対象ビルドのテスト配信が未確認です。",
                "公式画面で対象トラックまたはテストグループの配信を確認して記録する。")


def tester_step(release, device, stages, operations, receipt, running):
    for name, resume_when in (
        ("participation", "招待または参加リンクをテスト端末で開き、対象アカウントで参加結果を記録する。"),
        ("availability", "参加したアカウントで配布ページを開き直し、入手できるか記録する。"),
        ("installation", "配布ページから対象版をインストールし、版と確認元を記録する。"),
    ):
        recorded = next((row for row in stages[name] if row["device"] == device), None)
        if name == "availability" and recorded and recorded["outcome"] == "waiting":
            return step("availability", "端末への反映待ち", "store", "waiting", recorded["note"],
                        "反映後、参加済みアカウントで配布リンクを開き直して結果を記録する。", device=device)
        if not recorded or recorded["outcome"] != "pass":
            return step(name, TEST_LABELS[name], "tester", "blocked" if recorded else "waiting",
                        recorded["note"] if recorded else f"{TEST_LABELS[name]}の結果が未記録です。",
                        resume_when, device=device)
        if name == "installation" and receipt.get("outcome") in ("mismatch", "not_installed"):
            return step("device_mismatch", "端末の対象版を照合", "tester", "blocked", receipt["message"],
                        "端末の配布画面で対象ビルドを選択して更新し、端末と起動後のアプリ内表示を照合する。", device=device)
        if name == "installation":
            recorded_identity = (recorded.get("version"), recorded.get("build"))
            device_identity_confirmed = (receipt.get("outcome") == "matches"
                                         and receipt["observed_at"] >= recorded["time"])
            if recorded_identity != (release["version"], release["build"]) and not device_identity_confirmed:
                return step("device_identity", "端末の版・ビルドを照合", "tester", "waiting",
                            "インストール済みの版とビルドの根拠が揃っていません。",
                            "端末を読み取るか、版・ビルドと確認元をインストール結果に記録する。", device=device)
    if running.get("outcome") == "mismatch":
        expected = f"{release['version']}（{release['build']}）"
        actual = f"{running['version']}（{running['build']}）"
        return step("running_app_mismatch", "起動中アプリの版を照合", "tester", "blocked",
                    f"アプリ内表示は {actual}、対象は {expected} です。",
                    "テスト配布画面で対象ビルドと表示された操作を確認し、更新後にアプリを開き直して版を記録する。", device=device)
    qa = {row["operation"]: row for row in stages["qa"] if row["device"] == device}
    missing = [name for name in operations if name not in qa or qa[name]["outcome"] != "pass"]
    failures = [name for name, row in qa.items() if row["outcome"] == "blocked"]
    remaining = list(dict.fromkeys([*failures, *missing]))
    if remaining or not qa:
        message = "確認する操作は " + "、".join(remaining) + " です。" if remaining else "実機での操作結果が未記録です。"
        return step("qa", "対象端末での操作確認", "tester", "blocked" if failures else "waiting", message,
                    "対象版で操作を実行し、操作ごとの結果を記録する。", device=device)
    return None


def test_audience(intake):
    if not intake or not intake["saved_at"]:
        return None
    answers = {item["key"]: item for item in intake["fields"]}
    group = answers.get("tester_group", {}).get("value")
    relevant = [key for key in DISTRIBUTION if key != "tester_roster" or group in ("invited", "closed")]
    pending = unresolved(intake, relevant)
    if group in ("invited", "closed") and answers.get("tester_roster", {}).get("value") == "na":
        pending.append("テスターの確定状況")
    if pending:
        return step("test_audience", "テスターと案内方法を確認", "owner", "waiting",
                    "参加前に確認する項目 " + "、".join(pending),
                    "開始時の確認リストにテスターと案内方法を記録する。")
    if any(item["key"] in {"tester_group", "delivery_method"} and item["value"] == "na" for item in intake["fields"]):
        return step("test_audience", "テスト案内は対象外", "operator", "waiting",
                    "今回の参加案内は該当なしと記録されています。",
                    "参加案内が必要になった時点で案内先と実機QAを確認する。")
    return None


def held_operations(testing):
    """保留した後で実施して合格した操作は、保留に数えない。"""
    passed = {(row["device"], row["operation"]) for row in testing.get("stages", {}).get("qa", [])
              if row["outcome"] == "pass"}
    return {(item["device"], item["operation"]) for item in testing.get("qa_decisions", [])} - passed


def test_record_progress(release, testing):
    """テスト記録の進み具合。計画した端末ごとに、参加・入手・インストール・操作確認の各段階の最新結果を並べる。"""
    stages = testing.get("stages", {})
    plan = release.get("test_plan", {})
    names = ("participation", "availability", "installation", "qa")
    devices = sorted(plan or {row["device"] for name in names for row in stages.get(name, [])})
    held = held_operations(testing)
    result = []
    for name in names:
        for device in devices:
            rows = [row for row in stages.get(name, []) if row["device"] == device]
            if name == "qa" and plan.get(device):
                wanted = [operation for operation in plan[device] if (device, operation) not in held]
                passed = all(any(row["operation"] == operation and row["outcome"] == "pass" for row in rows)
                             for operation in wanted) and bool(rows or not wanted)
            else:
                passed = bool(rows) and all(row["outcome"] == "pass" for row in rows)
            blocked = any(row["outcome"] == "blocked" for row in rows)
            result.append("blocked" if blocked else "pass" if passed else "pending")
    return result


def testing_started(release, testing):
    """本番の版で、テスト配信の作業を始めた形跡があるか。計画・招待・記録・保留判断のどれかがあれば始めたとみなす。"""
    return bool(release.get("test_plan") or testing.get("invite") or testing.get("qa_decisions")
                or any(testing.get("stages", {}).get(name) for name in TEST_LABELS))


def test_steps(release, testing, readbacks, intake=None, results=None):
    receipt = readbacks.get("test_store", {})
    if processing := apple_build_step(release, current_results(results, receipt), "test"):
        return [processing]
    distribution = distribution_step(release, testing, receipt)
    if distribution:
        return [distribution]
    stages = testing["stages"]
    matrix = release.get("test_plan", {})
    observed = {row["device"] for name in ("participation", "availability", "installation", "qa") for row in stages[name]}
    devices = sorted(matrix or (observed | readbacks.get("devices", {}).keys() | readbacks.get("running_apps", {}).keys()))
    if not devices:
        if handoff := test_audience(intake):
            return [handoff]
        return [step("participation", "テスターに参加を案内", "operator", "ready", "配信済みのテスト版があります。",
                     "招待をテスト端末へ渡し、参加した端末を記録する。")]
    tasks = []
    decisions = held_operations(testing)
    for device in devices:
        planned = matrix.get(device, [])
        active = [operation for operation in planned if (device, operation) not in decisions]
        failures = any(item["device"] == device and item["outcome"] == "blocked" for item in stages["qa"])
        if planned and not active and not failures:
            continue
        task = tester_step(release, device, stages, active, readbacks.get("devices", {}).get(device, {}),
                           readbacks.get("running_apps", {}).get(device, {}))
        if task:
            if task["code"] == "participation" and (handoff := test_audience(intake)):
                handoff["device"] = device
                task = handoff
            tasks.append(task)
    if tasks:
        return tasks
    if not matrix:
        return [step("test_plan", "実機QAの完了条件を確認", "operator", "waiting",
                     "記録済みの操作は確認済みです。追加のQA範囲は未登録です。",
                     "追加で実施する端末と操作がある場合に登録する。")]
    title = "テスト結果と追加QAの保留を記録済み" if decisions else "計画した実機QAを確認済み"
    reason = ("本人判断で保留した操作は未実施のまま記録しています。" if decisions else
              "対象ビルドのテスト配信と、登録した端末・操作の結果を確認しました。")
    return [step("test_complete", title, "none", "complete", reason,
                 "本番準備へ進む場合は本番の確認項目を開く。")]


def production_steps(release, state, receipt):
    identifier = release["id"]
    remote_state = receipt.get("state") if receipt.get("outcome") == "observed" else None
    matches = receipt.get("build", receipt.get("versionCode")) == release["build"]
    results = current_results(state.get("apple_results"), receipt)
    if matches and remote_state in PUBLISHED:
        published = any(item["name"] == "publication" and item["state"] == "pass" for item in state["checks"])
        if published:
            return [step("complete", "公開先を確認済み", "none", "complete", "予定地域で対象版の公開を確認しました。", "この版の確認は完了です。")]
        command = ["verify-publication", identifier] if release["platform"] != "android" and state["regions"] else None
        return [step("publication", "予定地域での入手を確認", "ai" if command else "operator", "ready",
                     "ストアで対象ビルドの公開を確認しました。",
                     "予定地域ごとに対象版の入手を確認する。", args=command)]
    review_wait = matches and remote_state in REVIEW_WAIT
    tasks, followups = [], []
    # 対象ビルドが版に紐づいて有効なら、処理の結果は済んだ話として出さない。
    if not (matches and receipt.get("build_state") == "VALID") and (
            processing := apple_build_step(release, results, "production")):
        tasks.append(processing)
    rejected = ((results or {}).get("review") or {}).get("stage") == "rejected"
    # 直した内容を記録した差し戻しは、下書きと同じように再提出の準備へ進める。
    resubmitting = bool(state.get("rejection_fixed"))
    if matches and remote_state in REVIEW_REJECTED or rejected:
        if not resubmitting:
            tasks.append(rejection_step(identifier, remote_state, results))
        review_wait = False
    for check in state["checks"]:
        name = check["name"]
        if check["state"] == "pass" and check.get("rules_updated"):
            # 記録は有効なまま。進行は止めず、見直しのおすすめとして後ろに並べる。
            advice = step(name + "_rules", f"{CHECK_LABELS.get(name, name)}の見直し（ルール更新）", "operator", "waiting",
                          check["rules_updated"]["message"],
                          "更新されたルールがこの版に関係するか確かめ、必要なら記録し直す。")
            advice.update(check_category="decision", impact="記録は有効なままです。提出までの進行は止めません。")
            followups.append(advice)
        if check["state"] == "pass" and check.get("weak_points") and not review_wait:
            # 審査には通る掲載。見つけてもらうための改善で、進行は止めない。
            advice = step("listing_strength", "掲載文と画像を見つけてもらいやすくする", "ai", "waiting",
                          "。".join(check["weak_points"]),
                          "アプリの実際の機能で書ける分を直し、掲載原稿の監査をやり直す。書けることがなければそのまま進める。")
            advice.update(check_category="decision", impact="審査の可否には関わりません。提出までの進行は止めません。")
            followups.append(advice)
        if check["state"] == "pass" or name == "publication":
            continue
        args = None
        # 要対応は観測した問題（blocked）だけ。未確認・古い記録・監査できなかったものは、発射台と同じく「未確認」として待つ。
        status = "blocked" if check["state"] == "blocked" else "waiting"
        owner = {"device": "tester", "intake_production": "owner", "conditions": "owner",
                 "account_setup": "owner", "child_law_attestation": "owner", "public_pages": "owner", "contacts": "owner", "play_account": "owner", "listing_copy": "owner"}.get(name, "operator")
        has_metadata = release.get("metadata") and Path(release["metadata"]).is_dir()
        if (name in ("source", "build_preflight") or name == "metadata" and has_metadata) and check["state"] in ("pending", "stale"):
            args, owner = ["resume", identifier, "--phase", "production", "--prepare"], "ai"
        elif (name == "qa" and check["state"] in ("pending", "stale", "not_checked") and state.get("can_run_qa")
              and any(item["name"] == "artifact" and item["state"] == "pass" for item in state["checks"])):
            args, owner = ["qa", identifier], "ai"
        if owner == "ai":
            status = "ready"
        if review_wait and owner != "ai" and check.get("category") != "observed_failure":
            continue
        task = step(name, CHECK_LABELS.get(name, name), owner, status, check["message"],
                    f"{CHECK_LABELS.get(name, name)}の根拠を対象版で確認する。", args=args)
        if name == "qa" and check["state"] == "not_checked":
            task["retry_only"] = True
            task["resume_when"] = "前回の実行環境を確認し、登録済みQAを再試行する。"
        if name == "production_access":
            task["resume_when"] = ("製品版アクセスの申請が可能になったらPlay Consoleで申請し、付与を確認する。"
                                   if check.get("value") == "application_available" else
                                   "Play Consoleで製品版アクセスと、適用される場合はクローズドテストの参加実績を再照会する。")
        task["check_category"] = check.get("category", "required")
        (followups if task["check_category"] in NON_GATING else tasks).append(task)
    if matches and remote_state in REVIEW_APPROVED and not rejected:
        # ストアが承認した版は、公開の本人確認が先頭に立つ。手元に残った確認は後ろに並べ、公開の判断材料として見せる。
        return [publish_approval(identifier), *tasks, *followups]
    if review_wait:
        waiting = step("review", "ストアの審査・配信処理待ち", "store", "waiting", f"最新のストア状態は {remote_state} です。",
                       "ストアの処理が進んだあとに対象版を再照会する。",
                       args=["resume", identifier, "--phase", "production", "--store"])
        return [waiting, *tasks, *followups]
    if tasks:
        return tasks + followups
    if receipt.get("outcome") == "unconfirmed":
        return [step("store_connection", "ストアの接続を確認", "operator", "blocked", receipt["message"],
                     "読み取り権限を確認するか、公式画面で版・ビルドを照合する。"), *followups]
    if not remote_state:
        return [step("store_readback", "対象版のストア状態を確認", "ai", "ready", "ローカルの確認項目が揃っています。",
                     "公式画面または対象ストアの読み取り照会で、保存済みの版・ビルドを照合する。",
                     args=["resume", identifier, "--phase", "production", "--store"]), *followups]
    draft = state.get("draft_settings") or {}
    if draft.get("play_production") and remote_state in {"not_observed", "RELEASE_LIFECYCLE_STATE_DRAFT", *SUBMISSION_READY}:
        if release.get("publication") == "manual" and not draft.get("managed_publishing"):
            return [step("managed_publishing", "公開の管理がオンかを確認", "operator", "waiting",
                         "公開方法は手動です。公開の管理がオフのまま送ると、審査の承認後に自動で公開されます。",
                         "Play ConsoleのPublishing overviewで読み、record-store-state の managed_publishing に on か off を記録する（24時間有効）。"),
                    *followups]
        return [publish_approval(identifier, "submit"), *followups]
    if not matches:
        return [step("store_build", "ストアの対象ビルドを照合", "operator", "blocked",
                     "最新のストア照会で対象ビルドを確認できません。",
                     "公式画面で対象版と紐づけるビルドを照合する。"), *followups]
    if remote_state not in REVIEW_APPROVED | SUBMISSION_READY and not (resubmitting and remote_state in REVIEW_REJECTED):
        return [step("store_state", "対象版のストア状態を確認", "operator", "waiting",
                     f"最新の状態は {remote_state} です。",
                     "公式画面で対象版の状態と次の操作を確認する。"), *followups]
    return [publish_approval(identifier, "publish" if remote_state in REVIEW_APPROVED else "submit"), *followups]


def publish_approval(identifier, action="publish"):
    label = "本番公開" if action == "publish" else "審査への提出"
    return step("approval", f"{label}の本人確認", "owner", "waiting",
                "対象版と操作内容を本人が確認する段階です。",
                f"{label}用の確認票を確認し、対象版と今回の操作を個別に承認する。",
                args=["approval-packet", identifier, "--action", action])


IMPACTS = {
    "conditions": "対象の価格・地域・公開方法を確定します。",
    "intake_production": "未定の回答に関係する本番申告・提出条件を確定します。",
    "test_approval": "対象トラックのテスターが対象ビルドを入手できる配信へ進みます。",
    "distribution": "対象トラックの配信状態を照合します。",
    "test_audience": "参加案内の宛先と経路に適用します。",
    "participation": "対象テスターのアカウントで参加状態を確認します。",
    "availability": "参加した端末とアカウントで入手できるか確認します。",
    "installation": "端末に対象ビルドを入れます。",
    "qa": "対象版の実機操作の根拠を記録します。",
    "device": "対象版の実機操作の根拠を記録します。",
    "review_draft": "対象版をAppleの提出下書きに追加し、読み戻します。審査に提出するには個別の承認が必要です。",
    "play_edit": "対象トラックの編集でAAB・掲載内容を検証します。公式画面でのレビュー保存は別工程です。",
    "play_review_save": "レビュー画面で変更を下書き保存し、版・ビルドと審査未送信を読み戻します。",
    "local_draft": "掲載原稿と画像をローカルで表示します。",
    "conditions_draft": "対象版の編集可能な下書きにだけ設定を反映し、保存内容を照合します。",
    "registration": "アプリへのストア接続・入稿に必要です。",
    "apple_processing": "Appleの処理が終わるまで、対象ビルドはテスト配信にも審査用の紐づけにも使えません。",
    "apple_processing_failed": "対象ビルドはテスト配信にも審査にも使えません。",
    "review_feedback": "却下された版は、指摘に対応して再提出するまで公開されません。",
    "local_audits": "ローカルの検証結果を記録します。",
}


def decorate_steps(release, state, phase, steps):
    channel = "TestFlight" if phase == "test" and release["platform"] == "ios" else release["track"]
    scope = {"app": state.get("app") or release["app"], "platform": release["platform"],
             "version": release["version"], "build": release["build"], "track": channel}
    for item in steps:
        code, owner = item["code"], item["owner"]
        if code == "approval":
            impact = ("対象版をストアで公開します。" if item["command"][-1] == "publish" else
                      "対象版をストアの審査に提出します。予定した公開方式が適用されます。")
        else:
            impact = item.get("impact") or IMPACTS.get(code) or (
                "対象版のローカル根拠を確認します。" if owner == "ai" and code in CHECK_LABELS else
                "対象版の次工程に必要な状態を照合します。")
        if item["state"] == "complete":
            category = "complete"
        elif owner == "ai" and item["state"] == "ready":
            category = "runnable"
        else:
            category = {"owner": "owner_action", "tester": "device_wait", "store": "store_wait"}.get(owner, "operator_action")
        item.update(scope=scope, category=category, impact=impact)
    return steps


def environment_steps(rows):
    tasks = []
    for row in rows:
        name = row["name"]
        if row.get("scope") == "build_host" and row["state"] != "pass":
            tasks.append(step(name, row["title"], row.get("owner", "operator"), "waiting", row["message"],
                              row["resume_when"]))
            tasks[-1]["impact"] = "対象のローカルビルドは解消するまで待機します。"
        elif row.get("scope") == "build" and row["state"] != "pass":
            tasks.append(step(name, row["title"], "operator", "waiting", row["message"],
                              "出力先と空き容量を確認して preflight を再実行する。"))
            tasks[-1]["impact"] = "対象のローカルビルドは空き容量を確認できるまで待機します。"
        elif row.get("scope") in ("workspace_write", "temporary_write") and row["state"] != "pass":
            tasks.append(step(name, row["title"], "operator", "waiting", row["message"],
                              "この領域の空き容量を確保し、失敗した保存・検査を再実行する。"))
            tasks[-1]["impact"] = "この領域に書き込む工程に影響します。"
        elif name == "authentication" and row["outcome"] != "credential_present":
            tasks.append(step(name, row["title"], "operator", "waiting", row["message"],
                              "既存の認証ランナーまたは権限のある管理画面で対象アプリを照合する。"))
            tasks[-1]["impact"] = "ストアAPIを使う照会・反映に影響します。"
        elif name == "connected_devices" and row["state"] != "pass":
            tasks.append(step(name, row["title"], "tester", "waiting", row["message"],
                              "予定した端末を照会できる状態にするか、対象版の実機結果を記録する。"))
        elif name in ("iphone", "ipad", "android_phone", "android_tablet", "mac") and row["outcome"] in ("none", "simulator"):
            tasks.append(step(name, row["title"], "tester", "waiting", row["message"],
                              "その機種で必要な実機QAを行える端末が確保できた時点で再開する。"))
    return tasks


def draft_steps(release, state, receipt, phase):
    settings = state.get("draft_settings")
    if not settings:
        return []
    open_checks = {check["name"] for check in state["checks"] if check["state"] != "pass" and check.get("category") not in NON_GATING}
    identifier = release["id"]
    android = release["platform"] == "android"
    tasks = []
    # 管理画面で掲載文まで済ませて（または審査へ送って）読み戻した記録があれば、掲載下書きの作業は済んだものとして出さない。
    listed = store_state_in_store(state.get("store_states", []), "listing_text")
    # 差し戻された版は、直した内容を記録したあとだけ、新しい下書きと同じ手順を出す。
    returned = bool(state.get("rejection_fixed")) and receipt.get("state") in REVIEW_REJECTED
    if (phase == "production" and (receipt.get("state") in SUBMISSION_READY or returned)
            and state["intake"]["saved_at"] and "storefront" in open_checks
            and not open_checks & {"conditions", "account", "account_setup"}):
        tasks.append(step("conditions_draft", "確定済みの条件を下書きで照合", "ai", "ready",
                          "対象版の価格・地域・公開方法は登録済みです。",
                          "公式画面で版と設定を照合し、下書き内で反映・保存できる差分を読み戻す。公開や審査へ進むボタンは操作ごとの承認を確認する。"))
        tasks[-1]["surface"] = "console"
    apple_api = (not android and phase == "production" and settings["api_ready"] and receipt.get("source") != "console")
    apple_draft = apple_api and (receipt.get("state") == "PREPARE_FOR_SUBMISSION" or returned)
    # 版の記録がまだない（registration_required）ときも出す。upload-build が版を作ってから投入するので、ここで隠すと
    # 初回の版は誰も作らず、先へ進む手順が現れない。
    if ((apple_draft or apple_api and receipt.get("state") == "registration_required")
            and settings.get("upload_ready") and (not receipt.get("build") or returned and receipt["build"] != release["build"])
            and not open_checks & {"account", "account_setup", "artifact"}):
        tasks.append(step("upload_build", "署名済みの対象ビルドを投入・照合", "ai", "ready",
                          "対象成果物とAppleの版の下書きを確認しました。",
                          "ビルドを投入、または前回投入分の処理を照会する。", args=["upload-build", identifier]))
        tasks[-1]["impact"] = "対象版の成果物をApp Store Connectへ投入し、処理後に下書きへ紐づけます。"
    if open_checks & {"metadata", "screenshots"} or not {"metadata", "screenshots"} <= {check["name"] for check in state["checks"]}:
        return tasks
    play_api = android and phase == "production" and settings.get("play_production")
    if android and not listed and not play_api and (phase == "production" or not settings["play_staging"]) and not settings.get("local_draft_prepared"):
        tasks.append(step("local_draft", "Playの掲載下書きを照合", "ai", "ready",
                          "監査済みの掲載原稿と画像を表示できます。",
                          "ローカルの原稿と画像を確認する。", args=["draft", identifier]))
    if android and phase == "test" or play_api and receipt.get("state") in {None, "not_observed", *SUBMISSION_READY}:
        edit = settings["play_edit_state"]
        if play_api and edit == "validated":
            pass  # 送信のときに承認した内容で作り直すので、画面での保存はいらない。
        elif edit == "validated":
            tasks.append(step("play_review_save", "Playのレビュー画面で下書きを保存", "operator", "waiting",
                              "Play APIの編集中の内容を検証しました。公式画面への反映は未確認です。",
                              "公式画面の版と差分を確認する。編集画面で下書きを整えた場合は「次へ」のレビュー画面で下書きを保存し、審査未送信を読み戻す。"))
        elif edit in ("changed", "opening") and not play_api:
            tasks.append(step("play_edit_reconcile", "既存のPlay編集を照合", "operator", "waiting",
                              "既存の編集と現在の案件設定が一致しないか、編集の開始結果が未確認です。",
                              "対象トラックと既存の変更を確認して再開する。"))
        elif settings["play_staging"] and not open_checks & {"account", "account_setup", "source", "artifact"} and settings["api_ready"]:
            tasks.append(step("play_edit", "Playの編集で下書きを検証", "ai", "ready", "対象版の原稿・画像・成果物を照合済みです。",
                              "編集を検証して対象ビルド・素材を読み戻す。", args=["draft", identifier]))
    if (not android and phase == "production" and settings["api_ready"] and receipt.get("source") != "console"
            and (receipt.get("state") in SUBMISSION_READY or returned)):
        if apple_draft and not listed and not open_checks & {"account", "account_setup"} and not settings.get("listing_verified"):
            tasks.append(step("apple_draft", "Appleの掲載下書きを保存・照合", "ai", "ready",
                              "編集可能な掲載下書きとローカル原稿を確認しました。",
                              "原稿・画像を保存し、対象版の内容を読み戻す。", args=["draft", identifier]))
            tasks[-1]["impact"] = "対象版の掲載下書きを更新します。"
        if (listed or settings.get("listing_verified")) and open_checks <= {"intake_production"} and receipt.get("build") == release["build"] and receipt.get("state") != "READY_FOR_REVIEW" and not settings.get("review_verified"):
            tasks.append(step("review_draft", "Appleの審査用下書きに追加", "ai", "ready",
                              "審査準備中の対象ビルドと提出前の根拠を照合しました。",
                              "審査用に追加し、下書き状態を読み戻す。", args=["review-draft", identifier]))
    return tasks


def test_prerequisites(release, state, steps, audits):
    """テスト phase の工程に現れない未確認を、段階の判定にだけ足す。"""
    rows = []
    if audits:
        rows.append(step("local_audits", "未確認の監査", "ai", "ready", "未実施の監査があります。",
                         "ローカルの監査を実行し、対象版に結果を記録する。"))
    # 配信を確認できるまでは、アカウントと成果物の未確認を完了扱いにしない。
    if any(item["code"] in ("distribution", "test_approval") for item in steps):
        rows.extend(step(check["name"], CHECK_LABELS[check["name"]],
                         "owner" if check["name"] == "account_setup" else "operator",
                         "blocked" if check["state"] == "blocked" else "waiting", check["message"],
                         "対象版で根拠を確認する。")
                    for check in state["checks"]
                    if check["name"] in TEST_PREREQUISITES and check["state"] != "pass" and check["name"] not in audits
                    and check.get("category") not in NON_GATING)
    return rows


def workflows(release, state, readbacks):
    phases = {}
    if "testing" in state:
        phases["test"] = test_steps(release, state["testing"], readbacks, state.get("intake"), state.get("apple_results"))
        checks = {item["name"]: item for item in state["checks"]}
        if release["platform"] == "android" and phases["test"][0]["code"] in {"distribution", "test_approval"}:
            needed = [step(name, CHECK_LABELS[name], "operator" if name == "store_declarations" else "owner", "blocked",
                           checks[name]["message"], "対象トラックで必要な回答を確定し、管理画面の保存状態を記録する。")
                      for name in ("account_setup", "child_law_attestation", "store_declarations") if name in checks]
            if needed:
                phases["test"] = needed + [item for item in phases["test"] if item["code"] != "test_approval"]
        if (state.get("can_run_qa") and checks.get("artifact", {}).get("state") == "pass"
                and checks.get("qa", {}).get("state") in {"pending", "stale", "not_checked"}):
            phases["test"].append(step("registered_qa", "登録済みQAを実行", "ai", "ready", checks["qa"]["message"],
                                       "対象成果物を使う登録済み手順を実行し、結果を保存する。", args=["qa", release["id"]],
                                       retry_only=checks["qa"]["state"] == "not_checked"))
    if release["track"] == "production":
        phases["production"] = production_steps(release, state, readbacks.get("production_store", {}))
    remote = readbacks.get("production_store", {})
    production_active = (remote.get("build", remote.get("versionCode")) == release["build"] and
                         remote.get("state") in REVIEW_WAIT | REVIEW_APPROVED | REVIEW_REJECTED | PUBLISHED)
    # 本番の版でテスト配信に手を付けていなければ、本番配信を開く（テストの工程は選べば見られる）。
    default = ("test" if "test" in phases and phases["test"][0]["state"] != "complete" and not production_active
               and (release["track"] != "production" or testing_started(release, state["testing"]))
               else next(reversed(phases), None))
    setup = next((item for item in (state.get("intake") or {}).get("fields", [])
                  if item["key"] == "account_setup" and item["state"] in {"saved", "observed"}), None)
    for phase, steps in phases.items():
        if steps[0]["state"] != "complete":
            steps.extend(draft_steps(release, state, readbacks.get(phase + "_store", {}), phase))
            actions = {"sign_in": "ストアにサインイン", "identity": "ストアで本人確認", "agreement": "規約・宣誓の内容を確認"}
            if setup and not any(item["code"] == "account_setup" for item in steps) and (label := actions.get(setup["value"])):
                tasks = step("registration", label, "owner", "waiting", "開始時に本人操作が必要と記録されています。",
                             "公式画面で操作し、開始時の確認リストを更新する。")
                steps.append(tasks)
        decorate_steps(release, state, phase, steps)
    audits = pending_audits(release, state, ("pending", "stale", "not_checked"))
    intake = state.get("intake")
    published = bool(state.get("published_record"))
    # 公開を確認した版に「最初の質問に答える」は出さない。発射台が打ち上げ成功と言う版の現在地を、計画へ戻さない。
    intake_pending = bool(intake) and not intake.get("saved_at") and not published
    journeys = {phase: journey(phase, steps + test_prerequisites(release, state, steps, audits)
                               if phase == "test" else steps, NON_GATING, intake_pending)
                for phase, steps in phases.items()}
    testing = state.get("testing") or {}
    flown = (any(row["outcome"] == "pass" for row in testing.get("stages", {}).get("installation", []))
             and not held_operations(testing))
    return {"default_phase": "production" if published and "production" in phases else default, "phases": phases,
            "flight": {phase: flight(phase, steps, state["checks"], NON_GATING, flown, published, journeys[phase]["next"],
                                     test_record_progress(release, testing) if phase == "test" else None)
                       for phase, steps in phases.items()},
            "journey": journeys,
            "pending_audits": audits,
            "automatic_audits": pending_audits(release, state, ("pending", "stale"))}


def pending_audits(release, state, retryable):
    metadata = release.get("metadata")
    return [item["name"] for item in state["checks"] if item["state"] in retryable
            and (item["name"] in ("source", "build_preflight") or item["name"] == "metadata" and metadata and Path(metadata).is_dir())]
