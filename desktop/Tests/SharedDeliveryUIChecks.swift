import AppKit
import ObjectiveC.runtime
import SwiftUI

@main
@MainActor
struct SharedDeliveryUIChecks {
    static let android = "fixture/android/1.0.12/108/internal"
    static let ios = "fixture/ios/1.0.12/108/production"

    struct Failure: Error, CustomStringConvertible {
        let description: String
    }

    static func main() {
        guard let folder = ProcessInfo.processInfo.environment["LAUNCHTOWER_WORKSPACE_DIR"] else { exit(2) }
        let workspace = URL(fileURLWithPath: folder, isDirectory: true)
        let result = workspace.appendingPathComponent("ui-result.txt")
        guard let board = isolatedPasteboard() else {
            try? "隔離したクリップボードを準備できません".write(to: result, atomically: true, encoding: .utf8)
            exit(2)
        }
        let app = NSApplication.shared
        app.setActivationPolicy(.regular)
        // 検査のウィンドウが裏に回っても、待ち（Task.sleep）がApp Napで引き延ばされないようにする。
        let awake = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .latencyCritical],
                                                          reason: "Launch Tower delivery UI check")
        let window = NSWindow(contentRect: NSRect(x: 50, y: 50, width: 1120, height: 1020),
                              styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
        window.title = "Launch Tower Delivery UI Check"
        // 詳細表示の検査は、前回「詳細」を選んだ状態から始める。未選択の状態は checkSimple で確認する。
        UserDefaults.standard.set(false, forKey: "simpleStatus")
        show(window, workspace: workspace)
        window.makeKeyAndOrderFront(nil)
        app.activate()
        Task {
            do {
                // 実画面を目で確かめるときは、指定した状態の画面を開いたままにする。
                if let hold = ProcessInfo.processInfo.environment["LAUNCHTOWER_UI_HOLD"] {
                    let fixture = workspace.appendingPathComponent("journey-\(hold).json")
                    if let data = try? Data(contentsOf: fixture) {
                        try data.write(to: workspace.appendingPathComponent("journey-fixture.json"))
                    }
                    show(window, workspace: workspace)
                    try await Task.sleep(for: .seconds(600))
                }
                try await checkUnreadableList(window, workspace: workspace)
                try await check(window, workspace: workspace, board: board)
                try await checkJourney(window, workspace: workspace)
                try await checkSimple(window, workspace: workspace, board: board)
                try "pass".write(to: result, atomically: true, encoding: .utf8)
            } catch {
                saveScreenshot(window, to: workspace.appendingPathComponent("ui-failure.png"))
                try? String(describing: error).write(to: result, atomically: true, encoding: .utf8)
            }
            ProcessInfo.processInfo.endActivity(awake)
            app.terminate(nil)
        }
        app.run()
    }

    private static func show(_ window: NSWindow, workspace: URL) {
        window.contentView = NSHostingView(rootView: SharedDeliveryView(
            workspace: workspace, delivery: DeliveryStore(url: workspace.appendingPathComponent("delivery-workspace.json")),
            startAdding: .constant(false), openMac: { _ in }, newMacProject: {}, openOnboarding: {}, openSample: {}))
        window.setContentSize(NSSize(width: 1120, height: 1020))
    }

    /// 一覧を読めないときは空の発射台にせず、読み直すと元の一覧に戻る。同梱漏れのある古いビルドが返した形
    /// （保存形のままの intake が混じった一覧）を、架空エンジンにそのまま返させる。
    private static func checkUnreadableList(_ window: NSWindow, workspace: URL) async throws {
        let fault = workspace.appendingPathComponent("list-fault.json")
        try Data(#"{"releases":[{"id":"fixture/ios/1.0.12/108/production","app":"fixture","platform":"ios","version":"1.0.12","build":"108","intake":{"saved_at":null,"answers":{}}}],"legacy":[]}"#.utf8)
            .write(to: fault)
        show(window, workspace: workspace)
        _ = try await anchor("list-unavailable")
        _ = try await anchor("list-retry")
        guard DeliveryCheckAnchor.views["list-empty"] == nil else {
            throw Failure(description: "読めていない一覧を、空の発射台として出しています")
        }
        try await capture(window, workspace: workspace, name: "list-unavailable")
        try FileManager.default.removeItem(at: fault)
        try await click("list-retry", in: window)
        _ = try await anchor("release-detail-\(android)")
        guard DeliveryCheckAnchor.views["list-unavailable"] == nil else {
            throw Failure(description: "読み直した後も、読み込めない表示が残っています")
        }
    }

    /// 現在地パネル。状態ごとに画面を作り直し、レールと実行中表示を確かめる。次の一手は中央にだけ出る。
    private static func checkJourney(_ window: NSWindow, workspace: URL) async throws {
        let manager = FileManager.default
        let live = workspace.appendingPathComponent("journey-fixture.json")
        func journey(_ name: String) throws -> Journey {
            try JSONDecoder().decode(Journey.self, from: Data(contentsOf: workspace.appendingPathComponent("journey-\(name).json")))
        }

        // journey のない出力は、空の案内だけを出す。
        show(window, workspace: workspace)
        _ = try await anchor("release-detail-\(android)")
        _ = try await anchor("journey-empty")
        guard DeliveryCheckAnchor.views["journey-next"] == nil else { throw Failure(description: "次の一手が現在地パネルに出ています") }
        try await capture(window, workspace: workspace, name: "none")

        for name in ["current", "waiting", "attention", "done"] {
            let expected = try journey(name)
            guard expected.stages.map(\.key) == ["setup", "preflight", "prepare", "build", "test", "review", "publish"] else {
                throw Failure(description: "フィクスチャが契約の7段階ではありません \(name)")
            }
            try? manager.removeItem(at: live)
            try manager.copyItem(at: workspace.appendingPathComponent("journey-\(name).json"), to: live)
            show(window, workspace: workspace)
            _ = try await anchor("release-detail-\(android)")
            for stage in expected.stages { _ = try await anchor("journey-stage-\(stage.key)") }
            // 次の一手はパネルに繰り返さない。中央の「次にすること」だけが示す。
            guard DeliveryCheckAnchor.views["journey-next"] == nil, DeliveryCheckAnchor.views["journey-no-next"] == nil else {
                throw Failure(description: "次の一手が現在地パネルに出ています \(name)")
            }
            try await capture(window, workspace: workspace, name: name)
        }

        let current = try journey("current")
        guard current.spoken(current.stages[2]) == "積み込み（点検と素材）、今ここ、AIの番" else {
            throw Failure(description: "段階の読み上げが違います \(current.spoken(current.stages[2]))")
        }
        // 後の段階の要対応は、現在地を動かさずに件数だけ添える。
        guard let review = current.stages.first(where: { $0.key == "review" }), review.flagged,
              current.place(review) == "これから・要対応 1件" else {
            throw Failure(description: "後の段階の要対応が出ていません")
        }
        guard JourneyActivity.name(["prepare", "x"]) == "点検・準備",
              JourneyActivity.name(["resume", "x", "--phase", "test", "--store"]) == "ストアの読み取り照会",
              JourneyActivity.name(["submit", "x"]) == "審査に提出する内容の確認" else {
            throw Failure(description: "操作名の対応が違います")
        }

        // 段階を押すと中央の該当箇所が見える。
        try manager.removeItem(at: live)
        try manager.copyItem(at: workspace.appendingPathComponent("journey-current.json"), to: live)
        show(window, workspace: workspace)
        _ = try await anchor("release-detail-\(android)")
        try await click("journey-stage-build", in: window)
        try await visible("section-build")
        try await click("journey-stage-setup", in: window)
        try await visible("section-registration")
        // 掲載画像の手順は、次の一手が掲載画像のときだけ積み込みの下に出る。押すと中央の手順が見える。
        guard DeliveryCheckAnchor.views["journey-screenshot-route"] == nil else {
            throw Failure(description: "次の一手が掲載画像でないのに、掲載画像の手順が出ています")
        }
        try manager.removeItem(at: live)
        try manager.copyItem(at: workspace.appendingPathComponent("journey-screenshots.json"), to: live)
        show(window, workspace: workspace)
        _ = try await anchor("release-detail-\(android)")
        for key in ["shoot", "compose", "look", "import"] { _ = try await anchor("journey-screenshot-\(key)") }
        try await click("journey-screenshot-route", in: window)
        try await visible("section-screenshots")
        for key in ["shoot", "compose", "look", "import"] { _ = try await anchor("screenshot-route-\(key)") }
        try await capture(window, workspace: workspace, name: "screenshots")

        // 次の一手の正本は journey.next で、中央の「次にすること」がその作業を出す。
        let listed = try cli(workspace, ["list"])["releases"] as? [[String: Any]]
        func steps(_ id: String, _ phase: String?) -> [[String: Any]] {
            let workflow = listed?.first { $0["id"] as? String == id }?["workflow"] as? [String: Any]
            let name = phase ?? workflow?["default_phase"] as? String ?? ""
            return (workflow?["phases"] as? [String: [[String: Any]]])?[name] ?? []
        }
        // 前半でテストを記録し終えた Android は、完了した作業だけが残る。それを指すときは「完了」を出し、作業名は出さない。
        guard let done = steps(android, nil).last, done["state"] as? String == "complete",
              let doneCode = done["code"] as? String else { throw Failure(description: "Androidのテスト完了を読めません") }
        var document = try JSONSerialization.jsonObject(with: Data(contentsOf: live)) as? [String: Any] ?? [:]
        let finished = document.merging(["next": ["code": doneCode, "title": "完了した作業"]]) { $1 }
        try JSONSerialization.data(withJSONObject: finished).write(to: live)
        show(window, workspace: workspace)
        _ = try await anchor("release-detail-\(android)")
        _ = try await anchor("next-finished")
        guard DeliveryCheckAnchor.views["next-title-\(doneCode)/\(done["device"] as? String ?? "")"] == nil else {
            throw Failure(description: "完了した作業が次にすることに出ています")
        }

        // 先頭ではない作業を指すときも、その作業を出す。未完了の作業が並ぶ iOS の本番工程で確かめる。
        let production = steps(ios, "production")
        guard production.count > 1,
              let target = production.last(where: { $0["state"] as? String != "complete" }),
              let code = target["code"] as? String, production.first?["code"] as? String != code else {
            throw Failure(description: "iOSの本番の作業一覧を読めません")
        }
        document["next"] = ["code": code, "title": "最後の作業へ移動"]
        document["phase"] = "production"
        try JSONSerialization.data(withJSONObject: document).write(to: live)
        show(window, workspace: workspace)
        _ = try await anchor("release-detail-\(android)")
        try await click("release-\(ios)", in: window)
        _ = try await anchor("release-detail-\(ios)")
        let device = target["device"] as? String ?? ""
        _ = try await anchor("next-title-\(code)/\(device)")
        try await visible("section-next")
        guard DeliveryCheckAnchor.views["journey-next"] == nil else { throw Failure(description: "次の一手が現在地パネルに出ています") }
        try await capture(window, workspace: workspace, name: "next")
        // 以降は、テストを終えた Android の状態で続ける。
        try JSONSerialization.data(withJSONObject: finished).write(to: live)

        // 実行中の表示と、終了後の1行。
        let delay = workspace.appendingPathComponent("ui-delay")
        try Data().write(to: delay)
        show(window, workspace: workspace)
        _ = try await anchor("journey-activity-running")
        try await capture(window, workspace: workspace, name: "running")
        _ = try await anchor("release-detail-\(android)")
        try await click("release-details", in: window, disclosure: true)
        try await click("journey-stage-preflight", in: window)
        try await click("preflight-open", in: window)
        _ = try await anchor("preflight-content")
        try manager.removeItem(at: delay)
        try await closeSheet(window)
        _ = try await anchor("journey-activity-result")
        try await capture(window, workspace: workspace, name: "finished")

        // 閉じて、開き直せる。
        try await click("journey-toggle", in: window)
        try await Task.sleep(for: .milliseconds(600))
        if let rail = DeliveryCheckAnchor.views["journey-rail"], !rail.isHiddenOrHasHiddenAncestor, !rail.visibleRect.isEmpty {
            let frame = rail.convert(rail.bounds, to: nil)
            if frame.width > 1, frame.minX < (window.contentView?.bounds.width ?? 0) - 1 {
                throw Failure(description: "現在地パネルを閉じられません \(frame)")
            }
        }
        try await click("journey-toggle", in: window)
        _ = try await anchor("journey-rail")
        try manager.removeItem(at: live)
    }

    /// 未選択なら一覧付きのシンプル表示で開き、アプリを選ぶと一覧がたたまれる。
    /// 選んだ表示は、画面を作り直しても同じ。
    private static func checkSimple(_ window: NSWindow, workspace: URL, board: NSPasteboard) async throws {
        defer { UserDefaults.standard.removeObject(forKey: "simpleStatus") }
        window.contentView = nil
        UserDefaults.standard.removeObject(forKey: "simpleStatus")
        show(window, workspace: workspace)
        try await visible("simple-title")
        try await visible("release-\(android)")
        try await visible("release-\(ios)")
        try await gone("release-detail-\(android)")
        try await capture(window, workspace: workspace, name: "simple-initial")

        // 最初から選択されているアプリをもう一度押しても一覧は閉じる。
        try await click("release-\(android)", in: window)
        try await visible("simple-title")
        try await gone("release-\(ios)")
        try await capture(window, workspace: workspace, name: "simple")

        // 一覧を出して別のバージョンを選ぶと、一覧はまたたたまれる。
        try await click("simple-back", in: window)
        try await click("release-\(ios)", in: window)
        _ = try await anchor("simple-title")
        try await gone("release-\(ios)")

        // 「詳細」で、選んだバージョンのまま今までの画面に戻る。
        try await click("simple-details", in: window)
        _ = try await anchor("release-detail-\(ios)")
        try await gone("simple-title")

        // 「詳細」は初期値と異なる。再度開いても選択が失われない。
        show(window, workspace: workspace)
        _ = try await anchor("release-detail-\(android)")
        try await gone("simple-title")
        try await capture(window, workspace: workspace, name: "saved-detail")

        // 「シンプル表示」に切り替えた直後は一覧が閉じ、開き直すと一覧も出る。
        try await click("simple-open", in: window)
        _ = try await anchor("simple-title")
        try await gone("release-\(ios)")
        guard UserDefaults.standard.object(forKey: "simpleStatus") as? Bool == true else {
            throw Failure(description: "シンプル表示の選択が保存されていません")
        }
        show(window, workspace: workspace)
        _ = try await anchor("simple-title")
        _ = try await anchor("release-\(ios)")
        try await checkSimpleAsk(window, workspace: workspace, board: board)
        try await checkSimpleQuestion(window, workspace: workspace)
        try await checkSimpleStore(window, workspace: workspace)
        try await checkSimpleReview(window, workspace: workspace)
    }

    /// 実際のローカル確認票と合成したストア応答を組み合わせ、承認の対象と引数を照合する。
    private static func checkSimpleReview(_ window: NSWindow, workspace: URL) async throws {
        let live = workspace.appendingPathComponent("journey-fixture.json")
        let answer = workspace.appendingPathComponent("submit-fixture.json")
        let log = workspace.appendingPathComponent("calls.jsonl")
        func calls() throws -> [[String]] {
            try String(contentsOf: log, encoding: .utf8).split(separator: "\n")
                .map { try JSONDecoder().decode([String].self, from: Data($0.utf8)) }
        }
        let next: [String: Any] = ["code": "approval", "title": "審査への提出の本人確認", "owner": "owner",
                                   "state": "waiting", "review_summary": true,
                                   "command": ["approval-packet", ios, "--action", "submit"]]
        let journey: [String: Any] = ["phase": "production", "current": "review", "turn": "owner",
                                      "stages": [], "next": next]
        try JSONSerialization.data(withJSONObject: journey).write(to: live)
        defer {
            try? FileManager.default.removeItem(at: live)
            try? FileManager.default.removeItem(at: answer)
        }
        let packet = try cli(workspace, ["approval-packet", ios])["approval_packet"] as? [String: Any]
        guard let sections = packet?["sections"] else { throw Failure(description: "確認票がありません") }
        func respond(_ result: [String: Any]) throws {
            try JSONSerialization.data(withJSONObject: result).write(to: answer, options: .atomic)
        }
        var expected = try calls()
        try respond(["state": "confirmation_required", "confirmation": "preview", "sections": sections])
        show(window, workspace: workspace)
        try await click("release-\(ios)", in: window)
        try await click("simple-review-open", in: window)
        _ = try await anchor("simple-review-summary")
        guard try calls() == expected, window.attachedSheet == nil,
              DeliveryCheckAnchor.views["simple-review-submit"] == nil,
              DeliveryCheckAnchor.views["simple-review-save"] == nil else {
            throw Failure(description: "全文の確認前に承認へ進みました")
        }
        try await capture(window, workspace: workspace, name: "review-summary")
        try await click("simple-review-read", in: window)
        _ = try await anchor("simple-review-full")
        expected.append(["submit", ios])
        try await capture(window, workspace: workspace, name: "review-full")
        try await click("simple-review-back", in: window)
        _ = try await anchor("simple-review-summary")
        guard try calls() == expected, window.attachedSheet == nil else {
            throw Failure(description: "戻る操作で承認しました")
        }
        for (button, flag) in [("save", "--save-approval"), ("submit", "--approve")] {
            let digest = "current-\(button)"
            try respond(["state": "confirmation_required", "confirmation": digest, "sections": sections])
            try await click("simple-review-read", in: window)
            _ = try await anchor("simple-review-full")
            expected.append(["submit", ios])
            guard try calls() == expected else { throw Failure(description: "全文を開くだけで承認しました") }
            try respond(button == "save" ? ["state": "approval_saved"] : ["error": "確認後に内容が変わりました。"])
            if button == "save" {
                let submit = try await anchor("simple-review-submit")
                submit.scrollToVisible(submit.bounds)
                try await capture(window, workspace: workspace, name: "review-actions")
            }
            try await click("simple-review-\(button)", in: window)
            expected.append(["submit", ios, flag, digest])
            _ = try await anchor("simple-review-open")
            guard try calls() == expected else { throw Failure(description: "承認の種類・版・確認値が違います") }
            if button == "save" { try await click("simple-review-open", in: window) }
        }
        _ = try await anchor("simple-attention")
        try await click("simple-review-open", in: window)
        try respond(["state": "confirmation_required", "confirmation": "incomplete", "sections": []])
        try await click("simple-review-read", in: window)
        _ = try await anchor("simple-attention")
        guard DeliveryCheckAnchor.views["simple-review-submit"] == nil, window.attachedSheet == nil else {
            throw Failure(description: "全文のない確認票で承認できます")
        }
    }

    /// その場の質問。選択肢が同じ重さのボタンで並び、押すと、その答えだけを保存する。応答は合成で、設定は変えない。
    private static func checkSimpleQuestion(_ window: NSWindow, workspace: URL) async throws {
        let manager = FileManager.default
        let live = workspace.appendingPathComponent("journey-fixture.json")
        let answer = workspace.appendingPathComponent("start-fixture.json")
        let log = workspace.appendingPathComponent("calls.jsonl")
        func calls() -> [[String]] {
            ((try? String(contentsOf: log, encoding: .utf8)) ?? "").split(separator: "\n")
                .compactMap { try? JSONDecoder().decode([String].self, from: Data($0.utf8)) }
        }
        try? manager.removeItem(at: live)
        try manager.copyItem(at: workspace.appendingPathComponent("journey-question.json"), to: live)
        try Data("{}".utf8).write(to: answer)
        defer {
            try? manager.removeItem(at: live)
            try? manager.removeItem(at: answer)
        }
        show(window, workspace: workspace)
        for value in ["existing", "github_pages", "own_site"] { _ = try await anchor("simple-answer-\(value)") }
        guard DeliveryCheckAnchor.views["simple-question-sheet"] == nil, DeliveryCheckAnchor.views["simple-ask-copy"] == nil else {
            throw Failure(description: "質問の選択肢のほかに、別のボタンが出ています")
        }
        try await capture(window, workspace: workspace, name: "simple-question")

        let before = calls().count
        try await click("simple-answer-github_pages", in: window)
        for _ in 0..<100 where calls().count == before { try await Task.sleep(for: .milliseconds(100)) }
        guard calls().count == before + 1,
              calls().last == ["start", "--app", "fixture", "--missing", "--answers-json", #"{"pages_place":"github_pages"}"#] else {
            throw Failure(description: "質問の答えが、選んだ値だけの保存として呼ばれていません \(calls().last ?? [])")
        }
        // 応答は合成なので、質問は残る。保存の後も、同じ画面に戻る。
        _ = try await anchor("simple-answer-existing")
    }

    /// ストアの画面でする作業。まとめて並び、最初はストアを開くボタンだけが出る。
    /// 開くボタンは、あることだけを見る（押すとブラウザが開く）。
    private static func checkSimpleStore(_ window: NSWindow, workspace: URL) async throws {
        let manager = FileManager.default
        let live = workspace.appendingPathComponent("journey-fixture.json")
        try? manager.removeItem(at: live)
        try manager.copyItem(at: workspace.appendingPathComponent("journey-store.json"), to: live)
        defer { try? manager.removeItem(at: live) }
        show(window, workspace: workspace)
        _ = try await anchor("simple-store-list")
        _ = try await anchor("simple-store-open")
        guard DeliveryCheckAnchor.views["simple-store-done"] == nil, DeliveryCheckAnchor.views["simple-store-again"] == nil else {
            throw Failure(description: "ストアを開く前から、終わったことを伝えるボタンが出ています")
        }
        try await capture(window, workspace: workspace, name: "simple-store")
    }

    /// AIアシスタントに頼める作業。文面をコピーすると「できた」に変わり、「できた」は点検をやり直すだけでストアに送らない。
    /// フォルダを開くボタンは、あることだけを見る（押すと Finder が開く）。応答は合成で、ビルドにもストアにも触れない。
    private static func checkSimpleAsk(_ window: NSWindow, workspace: URL, board: NSPasteboard) async throws {
        let manager = FileManager.default
        let live = workspace.appendingPathComponent("journey-fixture.json")
        let answer = workspace.appendingPathComponent("go-fixture.json")
        let log = workspace.appendingPathComponent("calls.jsonl")
        func calls() -> [[String]] {
            ((try? String(contentsOf: log, encoding: .utf8)) ?? "").split(separator: "\n")
                .compactMap { try? JSONDecoder().decode([String].self, from: Data($0.utf8)) }
        }
        let fixture = workspace.appendingPathComponent("journey-ask.json")
        guard let text = try JSONDecoder().decode(Journey.self, from: Data(contentsOf: fixture)).next?.ask?.text else {
            throw Failure(description: "フィクスチャに、頼む文面がありません")
        }
        try? manager.removeItem(at: live)
        try manager.copyItem(at: fixture, to: live)
        defer {
            try? manager.removeItem(at: live)
            try? manager.removeItem(at: answer)
        }
        show(window, workspace: workspace)
        _ = try await anchor("simple-ask-copy")
        _ = try await anchor("simple-ask-open")
        guard DeliveryCheckAnchor.views["simple-ask-done"] == nil else {
            throw Failure(description: "頼む前から「できた」が出ています")
        }
        try await capture(window, workspace: workspace, name: "simple-ask")

        board.clearContents()
        try await click("simple-ask-copy", in: window)
        _ = try await anchor("simple-ask-done")
        guard board.string(forType: .string) == text else { throw Failure(description: "頼む文面がコピーされていません") }
        try await gone("simple-ask-open")
        try await capture(window, workspace: workspace, name: "simple-ask-copied")

        try Data(#"""
        {"go":{"state":"in_progress","app":"fixture","releases":[],"left":{"person":[],"agent":[],"store":[]},"next":""}}
        """#.utf8).write(to: answer)
        let before = calls().count
        try await click("simple-ask-done", in: window)
        for _ in 0..<100 where calls().count == before { try await Task.sleep(for: .milliseconds(100)) }
        guard calls().count == before + 1, let sent = calls().last, sent.count == 2, sent[0] == "go" else {
            throw Failure(description: "「できた」で、点検のやり直し以外が呼ばれたか、何も呼ばれていません")
        }
        // 終わると、頼む前のボタンに戻る。
        _ = try await anchor("simple-ask-copy")
    }

    private static func gone(_ id: String) async throws {
        for _ in 0..<50 {
            if DeliveryCheckAnchor.views[id] == nil { return }
            try await Task.sleep(for: .milliseconds(80))
        }
        throw Failure(description: "消えるはずのUI項目が残っています \(id)")
    }

    private static func visible(_ id: String) async throws {
        for _ in 0..<50 {
            if let view = DeliveryCheckAnchor.views[id], !view.visibleRect.isEmpty { return }
            try await Task.sleep(for: .milliseconds(80))
        }
        throw Failure(description: "移動先が表示範囲にありません \(id)")
    }

    private static func capture(_ window: NSWindow, workspace: URL, name: String) async throws {
        // 画面外描画でも読めるように、撮影は明るい外観に固定する。
        window.appearance = NSAppearance(named: .aqua)
        defer { window.appearance = nil }
        try await Task.sleep(for: .milliseconds(700))
        let path = workspace.appendingPathComponent("journey-\(name).png")
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
        process.arguments = ["-x", "-o", "-l", String(window.windowNumber), path.path]
        process.standardError = FileHandle.nullDevice
        try process.run()
        process.waitUntilExit()
        // 画面収録の権限がない場合は、ウィンドウ内の描画を保存する。
        if !FileManager.default.fileExists(atPath: path.path) { saveScreenshot(window, to: path) }
    }

    private static func saveScreenshot(_ window: NSWindow, to path: URL) {
        guard let view = (window.attachedSheet ?? window).contentView,
              let image = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return }
        view.cacheDisplay(in: view.bounds, to: image)
        try? image.representation(using: .png, properties: [:])?.write(to: path, options: .atomic)
    }

    // Override only this test process. No operation reaches the user's normal pasteboard.
    private static func isolatedPasteboard() -> NSPasteboard? {
        let board = NSPasteboard.withUniqueName()
        let selector = NSSelectorFromString("generalPasteboard")
        guard let getter = class_getClassMethod(NSPasteboard.self, selector) else { return nil }
        let replacement: @convention(block) (AnyObject) -> NSPasteboard = { _ in board }
        method_setImplementation(getter, imp_implementationWithBlock(replacement))
        return NSPasteboard.general.name == board.name ? board : nil
    }

    private static func check(_ window: NSWindow, workspace: URL, board: NSPasteboard) async throws {
        try await click("release-details", in: window, disclosure: true)
        _ = try await anchor("test-copy")
        try await Task.sleep(for: .milliseconds(600))
        try await click("test-copy", in: window)
        let copied = board.string(forType: .string) ?? ""
        guard copied.contains("1.0.12（ビルド 108）"),
              copied.contains("https://play.google.com/apps/testing/org.example.fixture"),
              copied.contains("入手できない場合") else {
            throw Failure(description: "端末向け案内に対象版と参加リンクがありません")
        }
        try await click("test-other-stages", in: window, disclosure: true)
        try await click("test-stage-availability", in: window)
        try await type("Android QA", at: "test-device", in: window)
        try await type("配布ページが開いた", at: "test-note", in: window)
        try await save(in: window)
        try await click("test-stage-qa", in: window)
        try await type("PDFを開く", at: "test-operation", in: window)
        try await type("合成PDFを表示できた", at: "test-note", in: window)
        try await save(in: window)
        let first = try testing(workspace, stage: "qa").first
        guard let id = first?["id"] as? Int else { throw Failure(description: "QAを読み戻せません") }
        try await click("test-observation-\(id)", in: window, disclosure: true)
        try await click("test-rerecord-\(id)", in: window)
        try await type("再起動後も表示できた", at: "test-note", in: window)
        try await save(in: window)

        let qa = try testing(workspace, stage: "qa")
        let availability = try testing(workspace, stage: "availability")
        let history = try testing(workspace, stage: nil)
        guard qa.first?["note"] as? String == "再起動後も表示できた",
              qa.first?["build_source"] as? String == "store",
              availability.first?["outcome"] as? String == "pass",
              history.contains(where: { $0["stage"] as? String == "availability" && $0["outcome"] as? String == "blocked" }),
              history.contains(where: { $0["id"] as? Int == id }) else {
            throw Failure(description: "最新の結果、履歴、ビルドの確認元を読み戻せません")
        }

        try await click("release-\(ios)", in: window)
        _ = try await anchor("release-detail-\(ios)")
        // 本番の版は、テスト配信に手を付けるまで本番配信の工程で開く（delivery/workflow.py の default_phase）。
        _ = try await anchor("launch-tower-\(ios)#production")
        let unsaved = try cli(workspace, ["intake", ios])["intake"] as? [String: Any]
        guard unsaved?["saved_at"] is NSNull else { throw Failure(description: "既存案件に開始時の案内がありません") }
        try await click("intake-edit", in: window)
        let platform = try await anchor("intake-platform")
        guard platform.window === window.attachedSheet else { throw Failure(description: "開始時の対応プラットフォームを確認できません") }
        try await type("400", at: "intake-price", in: window, replacing: true)
        try await click("intake-save", in: window)
        try await waitForSheetToClose(window)
        let saved = try cli(workspace, ["intake", ios])["intake"] as? [String: Any]
        guard saved?["saved_at"] is String,
              (saved?["fields"] as? [[String: Any]])?.contains(where: {
                  $0["key"] as? String == "price" && $0["value"] as? String == "JPY 400"
              }) == true else {
            throw Failure(description: "GUIで保存した価格をCLIで読み戻せません")
        }
        try await click("release-details", in: window, disclosure: true)
        try await click("intake-edit", in: window)
        let price = try await anchor("intake-price")
        guard price.window === window.attachedSheet else { throw Failure(description: "保存した確認リストを開けません") }
        try await closeSheet(window)
        try await click("preflight-open", in: window)
        _ = try await anchor("preflight-content")
        let storeConditions = try await anchor("store-conditions")
        guard storeConditions.window === window.attachedSheet else {
            throw Failure(description: "ストア条件が事前確認に表示されません")
        }
        let preflight = try cli(workspace, ["preflight", ios])["preflight"] as? [String: Any]
        guard (preflight?["checks"] as? [[String: Any]])?.contains(where: {
            $0["name"] as? String == "authentication" && $0["outcome"] as? String == "reference_missing"
        }) == true else { throw Failure(description: "認証参照の未設定を照合できません") }
        guard (preflight?["store_conditions"] as? [[String: Any]])?.contains(where: {
            $0["key"] as? String == "agreements" && $0["value"] as? String == "active" && $0["observed_at"] is String
        }) == true else { throw Failure(description: "契約の確認元と値を読み戻せません") }
        try await closeSheet(window)
        try await click("approval-packet", in: window)
        _ = try await anchor("packet-content")
        try await click("packet-baseline", in: window)
        let stored = try cli(workspace, ["approval-packet", ios])["approval_packet"] as? [String: Any]
        guard stored?["baseline_at"] is String else {
            throw Failure(description: "確認票の比較基準が保存されていません")
        }
        try await closeSheet(window)
        _ = try cli(workspace, ["intake", ios, "--answers-json", "{\"price\":\"free\"}"])
        try await click("approval-packet", in: window)
        _ = try await anchor("packet-change-release")
        let compared = try cli(workspace, ["approval-packet", ios])["approval_packet"] as? [String: Any]
        let rows = (compared?["changes"] as? [[String: Any]])?.first { $0["id"] as? String == "release" }?["values"] as? [[String: Any]]
        guard rows?.contains(where: {
            $0["label"] as? String == "価格" && $0["before"] as? [String] == ["JPY 400"] && $0["after"] as? [String] == ["free"]
        }) == true else { throw Failure(description: "確認票の変更前・変更後を読み戻せません") }
        try await checkHandsFree(window, workspace: workspace)
    }

    /// 確認票から承認の画面へ進めることと、自動で進める操作が1回で実行されること。応答は合成で、ストアにもビルドにも触れない。
    private static func checkHandsFree(_ window: NSWindow, workspace: URL) async throws {
        func calls() throws -> [[String]] {
            try String(contentsOf: workspace.appendingPathComponent("calls.jsonl"), encoding: .utf8)
                .split(separator: "\n").map { try JSONDecoder().decode([String].self, from: Data($0.utf8)) }
        }
        try Data(#"""
        {"state":"confirmation_required","confirmation":"abc","summary":{"version":"1.0.12"},
         "sections":[{"id":"release","title":"対象版","rows":[{"label":"版","value":"1.0.12"}]}]}
        """#.utf8).write(to: workspace.appendingPathComponent("submit-fixture.json"))
        try await click("packet-proceed", in: window)
        let approval = try await anchor("approval-content")
        guard approval.window === window.attachedSheet else { throw Failure(description: "承認の画面を開けません") }
        guard try calls() == [["submit", ios]] else { throw Failure(description: "承認の前に送信が呼ばれました") }
        try await closeSheet(window)
        guard try calls() == [["submit", ios]] else { throw Failure(description: "「戻る」で送信が呼ばれました") }

        try Data(#"""
        {"go":{"state":"in_progress","app":"fixture","releases":[{"id":"fixture/ios/1.0.12/108/production","progress":[]}],
         "left":{"person":[{"title":"契約の確認","optional":false}],"agent":[],"store":[]},"next":""}}
        """#.utf8).write(to: workspace.appendingPathComponent("go-fixture.json"))
        try await click("go-run", in: window)
        _ = try await anchor("operation-message")
        guard try calls().last == ["go", "fixture"] else { throw Failure(description: "自動で進める操作が実行されていません") }

        // 登録すると、登録した版に移って自動の作業が始まる。
        // 結果の表示後も一覧の再読み込み中は「アプリを追加」が無効。操作の終了を待つ。
        try await gone("operation-cancel")
        try await click("start-guide", in: window)
        try await click("guide-finish", in: window)
        try await click("guide-register", in: window)
        for _ in 0..<200 where try calls().last == ["go", "fixture"] { try await Task.sleep(for: .milliseconds(100)) }
        guard let started = try calls().last, started.count == 2, started[0] == "go", started[1] != "fixture" else {
            throw Failure(description: "登録しても自動の作業が始まりません")
        }
        try await closeSheet(window)
        _ = try await anchor("release-detail-\(started[1])/ios/1.0/1/production")
        for name in ["submit-fixture.json", "go-fixture.json"] {
            try FileManager.default.removeItem(at: workspace.appendingPathComponent(name))
        }
    }

    private static func anchor(_ id: String) async throws -> NSView {
        for _ in 0..<600 {
            if let view = DeliveryCheckAnchor.views[id], view.window != nil,
               view.bounds.width > 0 && view.bounds.height > 0 { return view }
            try await Task.sleep(for: .milliseconds(80))
        }
        throw Failure(description: "UI項目が見つかりません \(id)")
    }

    private static func click(_ id: String, in window: NSWindow, disclosure: Bool = false) async throws {
        let view = try await anchor(id)
        guard view.window === (window.attachedSheet ?? window) else {
            throw Failure(description: "UI項目が操作対象のウィンドウにありません \(id)")
        }
        // 発射台の下にある項目は、操作の前に表示範囲へ移す。
        // 開いたばかりの項目は配置が動いている間に届かないことがあるので、見えるまで繰り返す。
        for _ in 0..<15 {
            view.scrollToVisible(view.bounds)
            try await Task.sleep(for: .milliseconds(200))
            let middle = view.convert(NSPoint(x: view.bounds.midX, y: view.bounds.midY), to: nil)
            if view.window?.contentView?.bounds.contains(middle) == true { break }
        }
        let x = disclosure ? view.bounds.minX + 5 : view.bounds.midX
        let location = view.convert(NSPoint(x: x, y: view.bounds.midY), to: nil)
        let number = (window.attachedSheet ?? window).windowNumber
        print("UI click \(id) at \(location)")
        for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
            guard let event = NSEvent.mouseEvent(with: type, location: location, modifierFlags: [],
                                                 timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: number,
                                                 context: nil, eventNumber: 0, clickCount: 1, pressure: 1) else {
                throw Failure(description: "UIイベントを作れません \(id)")
            }
            NSApplication.shared.postEvent(event, atStart: false)
        }
        try await Task.sleep(for: .milliseconds(600))
    }

    private static func type(_ text: String, at id: String, in window: NSWindow, replacing: Bool = false) async throws {
        try await click(id, in: window)
        guard let field = window.attachedSheet?.firstResponder as? NSTextView else {
            throw Failure(description: "入力欄を開けません \(id)")
        }
        if replacing { field.selectAll(nil) }
        field.insertText(text, replacementRange: NSRange(location: NSNotFound, length: 0))
    }

    private static func save(in window: NSWindow) async throws {
        try await click("test-save", in: window)
        try await waitForSheetToClose(window)
    }

    private static func closeSheet(_ window: NSWindow) async throws {
        try await click("release-sheet-close", in: window)
        try await waitForSheetToClose(window)
    }

    private static func waitForSheetToClose(_ window: NSWindow) async throws {
        for _ in 0..<600 {
            if window.attachedSheet == nil { return }
            try await Task.sleep(for: .milliseconds(80))
        }
        throw Failure(description: "保存後にシートが閉じません")
    }

    private static func testing(_ workspace: URL, stage: String?) throws -> [[String: Any]] {
        let result = try cli(workspace, ["test-status", android])["testing"] as? [String: Any]
        if let stage, let stages = result?["stages"] as? [String: [[String: Any]]] {
            return stages[stage] ?? []
        }
        return result?["history"] as? [[String: Any]] ?? []
    }

    private static func cli(_ workspace: URL, _ argv: [String]) throws -> [String: Any] {
        guard let script = Bundle.main.resourceURL?.appendingPathComponent("LaunchTowerTools/delivery/launchtower.py") else {
            throw Failure(description: "検証用の配信エンジンがありません")
        }
        let process = Process()
        let output = Pipe()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        process.arguments = ["python3", script.path, "--workspace", workspace.path] + argv
        process.standardOutput = output
        try process.run()
        let data = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        guard process.terminationStatus == 0,
              let result = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw Failure(description: "配信エンジンを読み戻せません \(argv.first ?? "")")
        }
        return result
    }
}
