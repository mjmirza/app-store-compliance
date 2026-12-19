import Foundation

/// シンプル表示に何を出すかの確認（SimpleStatus.swift）。画面の組み立てに頼らない判定だけを確かめ、
/// 画面のファイルは、決めた書き方から外れていないかを文字列で確かめる。
@main
struct SimpleStatusChecks {
    nonisolated(unsafe) static var failures = 0

    static let android = "fixture/android/1.0.12/108/internal"
    static let ios = "fixture/ios/1.0.12/108/production"

    static func main() throws {
        checkWorkingTitles()
        checkConcerns()
        checkFirstLine()
        checkWorking()
        checkTurnAndWaiting()
        checkDone()
        checkLastResult()
        try checkScreenSources()

        if failures > 0 {
            print("SimpleStatusChecks: \(failures) failure(s)")
            exit(1)
        }
        print("SimpleStatusChecks: ok")
    }

    static func step(_ title: String = "ビルドを作る", state: String = "ready", category: String? = "runnable",
                     reason: String = "ビルドがまだありません。", resumeWhen: String = "ビルドを作って記録する。") -> SimpleStatus.Step {
        SimpleStatus.Step(title: title, state: state, category: category, reason: reason, resumeWhen: resumeWhen)
    }

    static func display(release: String = android, busy: Bool = false, running: [String]? = nil, askIntake: Bool = false,
                        step: SimpleStatus.Step? = step(), fallback: String? = nil, launched: Bool = false,
                        phase: String? = "test", last: SimpleStatus.Last = .none) -> SimpleStatus.Display {
        SimpleStatus.display(release: release, busy: busy, running: running, askIntake: askIntake, step: step,
                             fallback: fallback, launched: launched, phase: phase, last: last)
    }

    /// 作業中の言葉は短い「〜中」。配信エンジンのコマンド名や引数は出さない。
    static func checkWorkingTitles() {
        expect(SimpleStatus.workingTitle(nil) == "確認中", "working: an automatic read has a plain word")
        expect(SimpleStatus.workingTitle(["go", "fixture"]) == "点検とビルド中", "working: go")
        expect(SimpleStatus.workingTitle(["go", "fixture", "--to-store"]) == "ストアの下書きを準備中", "working: go to the store")
        expect(SimpleStatus.workingTitle(["submit", ios, "--approve", "x"]) == "審査に提出中", "working: approved submit")
        expect(SimpleStatus.workingTitle(["submit", ios, "--use-approval"]) == "審査に提出中", "working: stored approval submit")
        expect(SimpleStatus.workingTitle(["publish", ios, "--approve", "x"]) == "公開中", "working: approved publish")
        expect(SimpleStatus.workingTitle(["submit", ios, "--save-approval", "x"]) == "承認を保存中", "working: saving an approval")
        expect(SimpleStatus.workingTitle(["submit", ios]) == "内容を確認中", "working: a preview sends nothing")
        expect(SimpleStatus.workingTitle(["publish", ios]) == "内容を確認中", "working: a publish preview sends nothing")
        expect(SimpleStatus.workingTitle(["resume", ios, "--store"]) == "ストアを確認中", "working: store read")
        expect(SimpleStatus.workingTitle(["resume", android, "--device-version"]) == "端末を確認中", "working: device read")
        expect(SimpleStatus.workingTitle(["resume", android, "--run"]) == "作業中", "working: resume")
        expect(SimpleStatus.workingTitle(["preflight", ios, "--store"]) == "ストアを確認中", "working: preflight with the store")
        expect(SimpleStatus.workingTitle(["preflight", ios]) == "確認中", "working: preflight")
        expect(SimpleStatus.workingTitle(["build", android]) == "ビルド中", "working: build")
        expect(SimpleStatus.workingTitle(["prepare"]) == "点検中", "working: prepare")
        expect(SimpleStatus.workingTitle(["list"]) == "読み込み中", "working: list")
        expect(SimpleStatus.workingTitle(["something-new", ios]) == "作業中", "working: an unknown command has a plain word")

        let commands = ["go", "submit", "publish", "resume", "preflight", "build", "prepare", "qa", "capture", "draft",
                        "review-draft", "upload-build", "store-status", "verify-publication", "approval-packet", "list",
                        "register", "release", "import-qa", "intake", "attest", "review-finding", "record-readback",
                        "record-test", "test-link", "something-new"]
        for command in commands {
            for extra in [[], ["--store"], ["--to-store"], ["--approve", "x"], ["--device-version"]] {
                let title = SimpleStatus.workingTitle([command, ios] + extra)
                expect(title.hasSuffix("中"), "working: \(command) \(extra) ends with 中 (\(title))")
                expect(!title.contains(command) && !title.contains("--") && !title.contains("/"),
                       "working: \(command) \(extra) shows no command text (\(title))")
            }
        }
    }

    /// 別のアプリの作業を、見ているアプリの作業として見せない。
    static func checkConcerns() {
        expect(SimpleStatus.concerns(nil, release: android), "concerns: an automatic read concerns every app")
        expect(SimpleStatus.concerns(["list"], release: android), "concerns: a list reload concerns every app")
        expect(SimpleStatus.concerns(["prepare"], release: android), "concerns: all-apps work concerns every app")
        expect(SimpleStatus.concerns(["go", "fixture"], release: android), "concerns: go names the app")
        expect(SimpleStatus.concerns(["go", "fixture", "--to-store"], release: ios), "concerns: go covers every version of the app")
        expect(!SimpleStatus.concerns(["go", "other"], release: android), "concerns: go of another app")
        expect(SimpleStatus.concerns(["build", android], release: android), "concerns: the same version")
        expect(!SimpleStatus.concerns(["build", ios], release: android), "concerns: another version")
        expect(SimpleStatus.concerns(["register", "/tmp/app.json"], release: android), "concerns: a file path names no version")
        expect(SimpleStatus.concerns(["record-test", "fixture"], release: android), "concerns: a target without a version is not excluded")
    }

    static func checkFirstLine() {
        expect(SimpleStatus.firstLine("") == nil, "first line: empty")
        expect(SimpleStatus.firstLine("\n  \n") == nil, "first line: only blanks")
        expect(SimpleStatus.firstLine("\n  ビルドできました。 \n2行目") == "ビルドできました。", "first line: trimmed first line")
        expect(SimpleStatus.firstLine("1行だけ") == "1行だけ", "first line: single line")
    }

    /// 作業中は輪と短い言葉だけ。前の結果も、止まっている理由も出さない。
    static func checkWorking() {
        let own = display(busy: true, running: ["go", "fixture"], step: step(state: "blocked"),
                          last: SimpleStatus.Last(message: "前の結果", failed: true))
        expect(own == SimpleStatus.Display(kind: .working, title: "点検とビルド中", detail: nil, attention: nil, note: nil, locked: false),
               "working: only the short word while this app's work runs")
        let reading = display(busy: true, running: nil)
        expect(reading.kind == .working && reading.title == "確認中", "working: an automatic read")

        // ほかのアプリの作業中は、このアプリの次の一手を出したまま、操作だけ止める。
        let other = display(busy: true, running: ["go", "other"], last: SimpleStatus.Last(message: "前の結果", failed: false))
        expect(other.kind == .turn && other.title == "ビルドを作る", "locked: the next step stays")
        expect(other.locked && other.note == SimpleStatus.lockedNote, "locked: says when it can be operated")
        expect(other.attention == nil, "locked: no stale failure")
    }

    static func checkTurnAndWaiting() {
        let ready = display()
        expect(ready == SimpleStatus.Display(kind: .turn, title: "ビルドを作る", detail: "ビルドを作って記録する。", attention: nil,
                                             note: nil, locked: false), "turn: title and what to do")
        let blocked = display(step: step(state: "blocked", reason: "署名の設定がありません。\n詳しい出力"))
        expect(blocked.kind == .turn && blocked.attention == "署名の設定がありません。", "turn: a blocked step says why, in one line")
        expect(blocked.detail == "ビルドを作って記録する。", "turn: a blocked step still says what to do")
        let waitingPerson = display(step: step(state: "waiting", category: "owner_action"))
        expect(waitingPerson.kind == .turn && waitingPerson.attention == nil, "turn: waiting for the person is the person's turn")

        let store = display(step: step("審査の結果を待つ", state: "waiting", category: "store_wait",
                                       reason: "審査中です。", resumeWhen: "審査が終わると、次へ進めます。"))
        expect(store == SimpleStatus.Display(kind: .waiting, title: "審査の結果を待つ", detail: "審査が終わると、次へ進めます。",
                                             attention: nil, note: nil, locked: false), "waiting: the store's turn")

        let intake = display(askIntake: true, step: nil)
        expect(intake.kind == .turn && intake.title == "最初の質問に答える", "turn: the first questions")
        let intakeBeforeComplete = display(askIntake: true, step: step(state: "complete"))
        expect(intakeBeforeComplete.kind == .turn && intakeBeforeComplete.title == "最初の質問に答える",
               "turn: unanswered questions come before a finished step")

        let unknown = display(step: nil, fallback: "配信の準備をする\n2行目")
        expect(unknown.kind == .turn && unknown.title == "配信の準備をする", "turn: an older answer falls back to its own next line")
        let nothing = display(step: nil, fallback: nil)
        expect(nothing.kind == .turn && nothing.title == "状況を読み取れません", "turn: nothing to read is said plainly")
    }

    /// 「打ち上げ成功」は、公開を確認できたときだけ。
    static func checkDone() {
        let launched = display(step: step(state: "complete"), launched: true, phase: "production")
        expect(launched == SimpleStatus.Display(kind: .done, title: "打ち上げ成功", detail: "公開を確認しました。", attention: nil,
                                                note: nil, locked: false), "done: publication confirmed")
        let production = display(step: step(state: "complete"), launched: false, phase: "production")
        expect(production.kind == .done && production.title == "本番配信は完了しています", "done: production without the launch word")
        let test = display(step: step(state: "complete"), launched: false, phase: "test")
        expect(test.kind == .done && test.title == "テスト配信は完了しています", "done: test")
        let notDone = display(step: step(state: "ready"), launched: true, phase: "production")
        expect(notDone.kind == .turn && notDone.title != "打ち上げ成功", "done: work left is never shown as a success")
    }

    /// 直前の結果は、失敗なら理由として、それ以外は下の添え書きとして、1行だけ出す。
    static func checkLastResult() {
        let failed = display(last: SimpleStatus.Last(message: "ビルドに失敗しました。\n出力の末尾…", failed: true))
        expect(failed.attention == "ビルドに失敗しました。" && failed.note == nil, "last: a failure is the reason")
        let failedBlocked = display(step: step(state: "blocked", reason: "古い理由"),
                                    last: SimpleStatus.Last(message: "新しい失敗", failed: true))
        expect(failedBlocked.attention == "新しい失敗", "last: the newest failure comes before the step's reason")
        let succeeded = display(last: SimpleStatus.Last(message: "点検が終わりました。\n詳細", failed: false))
        expect(succeeded.attention == nil && succeeded.note == "点検が終わりました。", "last: a result is a quiet note")
        let silent = display(last: SimpleStatus.Last(message: nil, failed: true))
        expect(silent.attention == nil && silent.note == nil, "last: a failure without words adds nothing")
        let doneNote = display(step: step(state: "complete"), launched: true, last: SimpleStatus.Last(message: "公開を確認しました", failed: false))
        expect(doneNote.kind == .done && doneNote.note == "公開を確認しました", "last: a finished version keeps the note")
    }

    /// 画面のファイルが、決めた書き方から外れていないか。
    static func checkScreenSources() throws {
        let desktop = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        func read(_ path: String) throws -> String {
            try String(contentsOf: desktop.appendingPathComponent(path), encoding: .utf8)
        }
        let screen = try read("Sources/SharedDeliveryView.swift")
        expect(screen.contains("@AppStorage(\"simpleStatus\") private var simple = false"),
               "screen: the existing screen stays the default until the simple one is chosen")
        expect(screen.contains("SimpleStatus.display(") && screen.contains("primaryButton(release, phase: phase, step: step, quiet:"),
               "screen: the simple view shows the same next step and the same button as the existing screen")

        // シンプル表示は見せ方だけ。操作の実行と、ストアへ送る引数は持たない。
        let view = try read("Sources/SimpleStatusView.swift")
        for forbidden in ["perform(", "LaunchTowerBridge", "\"--approve\"", "\"--use-approval\"", "\"--to-store\"", "\"submit\"", "\"publish\""] {
            expect(!view.contains(forbidden), "view: the simple view runs nothing itself (\(forbidden))")
        }
        expect(view.contains("accessibilityReduceMotion") && view.contains("reduceMotion ? nil :"),
               "view: the ring does not turn with reduced motion")
        expect(view.components(separatedBy: "repeatForever").count == 2, "view: the working ring is the only loop")
        expect(!view.contains("%") && !view.contains("残り"), "view: no percentage or remaining time")

        let model = try read("Sources/SimpleStatus.swift")
        expect(!model.contains("import SwiftUI") && !model.contains("import AppKit"), "model: the decision does not depend on the screen")

        let build = try read("build.sh")
        expect(build.contains("Tests/SimpleStatusChecks.swift"), "build.sh: --test runs these checks")
        let uiCheck = try read("check-delivery-ui.sh")
        expect(uiCheck.contains("Sources/SimpleStatus.swift") && uiCheck.contains("Sources/SimpleStatusView.swift"),
               "check-delivery-ui.sh: the screen check compiles the simple view")
    }

    static func expect(_ condition: Bool, _ message: @autoclosure () -> String) {
        if !condition {
            failures += 1
            print("FAIL: \(message())")
        }
    }
}
