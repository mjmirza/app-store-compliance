import Foundation

/// 配信画面の言葉と決まりごとの確認（DeliveryCommandText.swift）。画面の組み立てに頼らない部分だけを確かめ、
/// 画面のファイルは、直した書き方に戻っていないかを文字列で確かめる。
@main
struct DeliveryCommandTextChecks {
    nonisolated(unsafe) static var failures = 0

    static func main() throws {
        checkOperationNames()
        checkStoredApprovalConfirmation()
        checkStartGuideAnswers()
        checkListReloadQueue()
        try checkWorkspaceDatabaseStamp()
        checkListLoadState()
        checkScreenshotRoute()
        try checkHandsFree()
        try checkScreenSources()

        if failures > 0 {
            print("DeliveryCommandTextChecks: \(failures) failure(s)")
            exit(1)
        }
        print("DeliveryCommandTextChecks: ok")
    }

    /// 履歴に内部の操作名を出さない。
    static func checkOperationNames() {
        expect(DeliveryCommandText.operationTitle("submit") == "審査に提出", "names: submit")
        expect(DeliveryCommandText.operationTitle("authorization-submit") == "審査に提出するための承認", "names: authorization-submit")
        expect(DeliveryCommandText.operationTitle("authorization-publish") == "本番公開の承認", "names: authorization-publish")
        expect(DeliveryCommandText.operationTitle("resume-upload_build") == "自動でできる作業", "names: resume-*")
        for action in ["store-status", "submit", "publish", "upload-build", "play-edit", "build", "authorization-submit",
                       "authorization-publish", "listing-draft", "review-draft", "review-watch", "rejection-note", "resume-build"] {
            let title = DeliveryCommandText.operationTitle(action)
            expect(title != action && !title.contains("-"), "names: \(action) has a screen name (\(title))")
        }
        expect(DeliveryCommandText.operationStatus("approved") == "承認を保存済み", "status: approved")
        expect(DeliveryCommandText.operationStatus("unknown") == "結果未確定", "status: unknown")
    }

    /// 掲載画像の手順は 撮影 → 加工 → 目視 → 取り込み の順。位置は照合の状態だけから言い、言えないときは言わない。
    static func checkScreenshotRoute() {
        expect(ScreenshotRoute.steps.map(\.title) == ["撮影", "加工", "目視", "取り込み"], "route: order")
        expect(ScreenshotRoute.steps.first { $0.key == "look" }?.owner == "owner", "route: looking is the person's")
        let pending = ScreenshotRoute.positions(checkState: "pending")
        expect(pending == ["shoot": "next", "compose": "later", "look": "later", "import": "later"], "route: pending starts at shooting")
        let stale = ScreenshotRoute.positions(checkState: "stale")
        expect(stale == ["shoot": "done", "compose": "next", "look": "later", "import": "later"], "route: stale starts at composing")
        expect(Set(ScreenshotRoute.positions(checkState: "pass").values) == ["done"], "route: pass is done")
        for state in [nil, "blocked", "not_checked", "unknown"] {
            expect(ScreenshotRoute.positions(checkState: state).isEmpty, "route: \(state ?? "nil") says no position")
        }
        let id = "demo/ios/1.0.0/1/production"
        expect(ScreenshotRoute.command("import", releaseID: id, platform: "ios", stale: true).hasSuffix("--replace-stale"),
               "route: a stale pack is replaced")
        expect(!ScreenshotRoute.command("import", releaseID: id, platform: "ios", stale: false).contains("--reviewed"),
               "route: the shown import is the plan; --reviewed comes after looking")
        expect(ScreenshotRoute.command("shoot", releaseID: id, platform: "android", stale: false).contains("--platform android"),
               "route: android shots name the platform")
        expect(ScreenshotRoute.command("compose", releaseID: id, platform: "ios", stale: false).contains("screenshot-compose render \(id)"),
               "route: composing names the release")
        for step in ScreenshotRoute.steps {
            expect(!ScreenshotRoute.command(step.key, releaseID: id, platform: "ios", stale: false).isEmpty, "route: \(step.key) has a command")
        }
    }

    /// 保存した承認で送る前の確認は、アプリ名・版・送信先を示し、確認した後にだけ --use-approval を渡す。
    static func checkStoredApprovalConfirmation() {
        let submit = StoredApprovalConfirmation(releaseID: "demo/ios/1.2.0/34/production", action: "submit", app: "デモ",
                                                version: "1.2.0", build: "34", platform: "ios", platformTitle: "iPhone・iPad")
        expect(submit.arguments == ["submit", "demo/ios/1.2.0/34/production", "--use-approval"], "confirm: submit arguments")
        expect(submit.message.contains("デモ") && submit.message.contains("1.2.0") && submit.message.contains("ビルド 34"),
               "confirm: app, version and build are shown (\(submit.message))")
        expect(submit.message.contains("App Storeの審査"), "confirm: the destination is the review (\(submit.message))")
        expect(submit.title == "保存した承認で審査に提出しますか？" && submit.confirmLabel == "審査に提出", "confirm: submit wording")
        let publish = StoredApprovalConfirmation(releaseID: "demo/android/1.2.0/34/production", action: "publish", app: "デモ",
                                                 version: "1.2.0", build: "34", platform: "android",
                                                 platformTitle: "Google Play · 本番")
        expect(publish.arguments == ["publish", "demo/android/1.2.0/34/production", "--use-approval"], "confirm: publish arguments")
        expect(publish.message.contains("Google Playでの本番公開"), "confirm: the destination is production (\(publish.message))")
        expect(publish.title.contains("公開") && publish.confirmLabel == "公開する", "confirm: publish wording")
        expect(submit.id != publish.id, "confirm: distinct ids")
    }

    /// 「未記入」を選んだ問いと、まだ触っていない問いを分ける。
    static func checkStartGuideAnswers() {
        let defaults: [(key: String, value: String?)] = [
            (key: "pages_place", value: "github_pages"), (key: "distribution", value: "worldwide"), (key: "name", value: nil),
        ]
        let untouched = StartGuideAnswers.encode([:], defaults: defaults)
        expect(untouched == ["pages_place": "github_pages", "distribution": "worldwide"], "answers: untouched questions take the default (\(untouched))")
        let blank = StartGuideAnswers.encode(["pages_place": "", "distribution": ""], defaults: defaults)
        expect(blank.isEmpty, "answers: a chosen 未記入 is not replaced by the default (\(blank))")
        let mixed = StartGuideAnswers.encode(["pages_place": "", "distribution": "list", "name": "デモ"], defaults: defaults)
        expect(mixed == ["distribution": "list", "name": "デモ"], "answers: given values are sent as they are (\(mixed))")
        expect(StartGuideAnswers.blanked(["a": "", "b": "x"], keys: ["a", "b", "c"]) == ["a"], "answers: blanked review rows")
    }

    /// 実行中に来た一覧の読み直しは捨てず、終わった後に1回だけ行う。
    static func checkListReloadQueue() {
        var queue = ListReloadQueue()
        expect(queue.request(whileBusy: false) && !queue.queued, "reload: runs now when idle")
        expect(!queue.request(whileBusy: true) && queue.queued, "reload: queued while busy")
        expect(!queue.request(whileBusy: true), "reload: queued again while busy")
        expect(queue.take(), "reload: the queued reload runs after the work")
        expect(!queue.take(), "reload: two requests become one reload")
    }

    /// 画面の外（CLI）で記録が変わったら、アプリに戻ったときに一覧を読み直す。
    static func checkWorkspaceDatabaseStamp() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let empty = WorkspaceDatabaseStamp.read(workspace: folder)
        expect(!WorkspaceDatabaseStamp.needsReload(listed: nil, now: empty), "stamp: nothing listed yet, no reload")
        expect(!WorkspaceDatabaseStamp.needsReload(listed: empty, now: WorkspaceDatabaseStamp.read(workspace: folder)),
               "stamp: unchanged files do not reload")
        try Data("a".utf8).write(to: folder.appendingPathComponent("delivery.sqlite3"))
        let created = WorkspaceDatabaseStamp.read(workspace: folder)
        expect(WorkspaceDatabaseStamp.needsReload(listed: empty, now: created), "stamp: a created database reloads")
        try Data("ab".utf8).write(to: folder.appendingPathComponent("delivery.sqlite3-wal"))
        let logged = WorkspaceDatabaseStamp.read(workspace: folder)
        expect(WorkspaceDatabaseStamp.needsReload(listed: created, now: logged), "stamp: a write to the WAL reloads")
        // 長さが変わらない書き込みも、更新時刻で拾う（CLI が閉じるときに WAL を本体へ戻した後など）。
        let database = folder.appendingPathComponent("delivery.sqlite3")
        try FileManager.default.setAttributes([.modificationDate: Date(timeIntervalSince1970: 1_000)], ofItemAtPath: database.path)
        let before = WorkspaceDatabaseStamp.read(workspace: folder)
        try FileManager.default.setAttributes([.modificationDate: Date(timeIntervalSince1970: 2_000)], ofItemAtPath: database.path)
        expect(WorkspaceDatabaseStamp.needsReload(listed: before, now: WorkspaceDatabaseStamp.read(workspace: folder)),
               "stamp: a write that keeps the size still reloads")
    }

    /// 読めていない一覧を、空の一覧と取り違えない。
    static func checkListLoadState() {
        let reason = "配信エンジンの応答を読み取れませんでした。"
        var load = ListLoadState()
        expect(load.placeholder(hasReleases: false, hasProjects: false) == .loading, "list load: nothing is claimed while reading")
        load.failed(reason)
        expect(load.placeholder(hasReleases: false, hasProjects: false) == .unavailable(reason),
               "list load: a failed first read is not an empty list")
        expect(load.placeholder(hasReleases: false, hasProjects: true) == .unavailable(reason),
               "list load: Mac projects do not hide the failure")
        load.succeeded()
        expect(load.failure == nil && load.placeholder(hasReleases: false, hasProjects: false) == .empty,
               "list load: empty only after a read")
        expect(load.placeholder(hasReleases: false, hasProjects: true) == .choose, "list load: Mac projects to choose from")
        load.failed(reason)
        expect(load.placeholder(hasReleases: true, hasProjects: false) == .choose,
               "list load: releases read before stay on screen")
        expect(load.placeholder(hasReleases: false, hasProjects: false) == .unavailable(reason),
               "list load: a failed reload of an empty list is not empty either")
    }

    /// 自動で進める操作、画面から押せる作業、待っている間の通知。
    static func checkHandsFree() throws {
        expect(DeliveryCommandText.runLabel(["upload-build", "a/ios/1/1/production"], category: "runnable") != nil,
               "run: an upload that can run has a button")
        expect(DeliveryCommandText.runLabel(["upload-build", "a/ios/1/1/production"], category: "operator_action") == nil,
               "run: a step that waits for something has no button")
        expect(DeliveryCommandText.runLabel(["resume", "a/ios/1/1/production", "--store"], category: "store_wait") != nil,
               "run: a store read can always be pressed")
        for action in ["submit", "publish", "approval-packet"] {
            expect(DeliveryCommandText.runLabel([action, "x"], category: "runnable") == nil, "run: \(action) goes through the packet")
        }
        expect(DeliveryCommandText.sendingResult("submit", state: "received") != nil
               && DeliveryCommandText.sendingResult("draft", state: "received") == nil, "run: only sending has its own result line")

        expect(HandsFreeRun.app(of: "myapp/ios/1.0/1/production") == "myapp", "go: the app comes from the release ID")
        expect(HandsFreeRun(app: "myapp", name: "App", toStore: false).arguments == ["go", "myapp"], "go: nothing goes to the store")
        expect(HandsFreeRun(app: "myapp", name: "App", toStore: true).arguments == ["go", "myapp", "--to-store"], "go: drafts on request")
        expect(HandsFreeRun.message.contains("審査にも提出します"), "go: the confirmation says an approved version is submitted")

        let report = try JSONDecoder().decode(GoReport.self, from: Data(#"""
        {"state":"in_progress","app":"a","releases":[{"id":"a/ios/1/1/production","progress":[
          {"check":"source","outcome":"checked"},
          {"check":"build","outcome":"unconfirmed","message":"ビルドできません","log":"/tmp/build.log"}]}],
         "left":{"person":[{"code":"account","title":"契約","optional":false},{"code":"x","title":"任意","optional":true}],
                 "agent":[{"code":"metadata","title":"紹介文","optional":false}],"store":[]},
         "unanswered":[{"key":"k","title":"質問"}]}
        """#.utf8))
        expect(report.log == "/tmp/build.log", "go: the build log is found")
        expect(report.summary.contains("止まった作業") && report.summary.contains("ビルドできません"), "go: a stopped step is named")
        expect(report.summary.contains("あなたの作業 1件: 契約") && report.summary.contains("AIエージェントの作業 1件: 紹介文"),
               "go: what is left is divided by who does it")
        let setup = try JSONDecoder().decode(GoReport.self, from: Data(#"""
        {"left":{"person":[{"code":"mac_setup","title":"証明書","why":"署名に使います。","do":"＋から選ぶ。","optional":false}]}}
        """#.utf8))
        expect(setup.summary.contains("先に用意するもの: 証明書\n署名に使います。\n手順: ＋から選ぶ。"),
               "go: what signing needs is explained with its steps")
        expect(!report.summary.contains("任意") && !report.summary.contains("ストアの処理待ち"), "go: optional and empty groups are left out")

        expect(StoreWatch.notice(app: "A", version: "1", before: "審査中", after: "公開済み") == "A 1: 公開済み", "watch: a change is told")
        expect(StoreWatch.notice(app: "A", version: "1", before: "審査中", after: "審査中") == nil, "watch: no change, no notice")
    }

    /// 画面と同梱ファイルが、直した書き方に戻っていないこと。
    static func checkScreenSources() throws {
        let desktop = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        func read(_ path: String) throws -> String {
            try String(contentsOf: desktop.appendingPathComponent(path), encoding: .utf8)
        }
        let view = try read("Sources/SharedDeliveryView.swift")
        expect(!view.contains("attributesOfItem"), "screen: thumbnails do not read file attributes while drawing")
        expect(!view.contains("\"--use-approval\""), "screen: stored approvals run only through the confirmation")
        expect(view.contains("StoredApprovalConfirmation(") && view.contains(".alert(storedApproval"),
               "screen: the stored approval confirmation is shown")
        expect(view.contains("perform([\"go\", HandsFreeRun.app(of: first)])") && !view.contains("\"--to-store\""),
               "screen: registering starts the local work, and store drafts run only through the confirmation")
        expect(!view.contains("配信エンジンを読み込めませんでした"), "screen: launch and unreadable answers are told apart")
        expect(view.contains("case .unavailable(let reason):") && view.contains("読み込みを再試行"),
               "screen: a list that could not be read offers a retry instead of the empty pad")
        expect(view.contains("listQueue.request(whileBusy: busy)") && view.contains("listQueue.take()"),
               "screen: a list reload during work is queued")
        expect(view.contains("control: control") && view.contains("runningControl?.cancel()"), "screen: work can be cancelled")

        let usesDefaults = try FileManager.default.contentsOfDirectory(atPath: desktop.appendingPathComponent("Sources").path)
            .filter { $0.hasSuffix(".swift") }
            .contains { (try? read("Sources/\($0)"))?.contains("@AppStorage") == true }
        let privacy = try read("Resources/PrivacyInfo.xcprivacy")
        expect(!usesDefaults || (privacy.contains("NSPrivacyAccessedAPICategoryUserDefaults") && privacy.contains("CA92.1")),
               "privacy: @AppStorage is declared as UserDefaults (CA92.1)")

        let build = try read("build.sh")
        if let validate = build.range(of: "validate-privacy-manifest.py\" \"$here/Resources/PrivacyInfo.xcprivacy\""),
           let copy = build.range(of: "cp \"$here/Resources/PrivacyInfo.xcprivacy\" \"$privacy_dst\"") {
            expect(validate.lowerBound < copy.lowerBound, "build.sh: the privacy manifest is validated before it is copied")
            expect(build.contains("rm -f \"$privacy_dst\""), "build.sh: a failed validation removes the copy")
        } else {
            expect(false, "build.sh: privacy manifest validation and copy not found")
        }
    }

    static func expect(_ condition: Bool, _ message: @autoclosure () -> String) {
        if !condition {
            failures += 1
            print("FAIL: \(message())")
        }
    }
}
