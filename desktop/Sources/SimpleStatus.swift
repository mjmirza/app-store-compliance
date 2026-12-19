import Foundation

/// シンプル表示に何を出すかの判定。画面（SwiftUI）から切り離し、`build.sh --test` の確認で確かめる。
/// 次に何をするか・誰の番かは配信エンジンの `journey.next` が決める。ここは見せ方だけを決め、操作は増やさない。
enum SimpleStatus {
    /// 画面の4つの状態。
    enum Kind: Equatable, Sendable {
        /// 自動の作業が動いている。輪が回る。
        case working
        /// ストアの処理や審査を待っている。
        case waiting
        /// 人の操作や判断が要る。
        case turn
        /// この工程は終わっている。
        case done
    }

    /// 次の一手のうち、表示に使う部分。題名は呼び出し側で画面の言葉にしてから渡す。
    struct Step: Equatable, Sendable {
        let title: String
        let state: String
        let category: String?
        let reason: String
        let resumeWhen: String
    }

    struct Display: Equatable, Sendable {
        let kind: Kind
        let title: String
        /// 題名の下の短い文（やること、待っているもの）。
        let detail: String?
        /// 止まっている理由。橙の印と一緒に出す。
        let attention: String?
        /// 直前の操作の結果など、下に小さく添える1文。
        let note: String?
        /// ほかのアプリの作業が動いていて、いまは操作できない。
        let locked: Bool
    }

    /// 直前の操作の結果。
    struct Last: Equatable, Sendable {
        let message: String?
        let failed: Bool

        static let none = Last(message: nil, failed: false)
    }

    static let lockedNote = "ほかのアプリの作業が終わると、操作できます。"

    /// - Parameters:
    ///   - release: 見ているバージョンのID（`アプリ/配信先/版/ビルド/トラック`）。
    ///   - busy: 配信エンジンの操作が動いているか。
    ///   - running: 動いている操作の引数。自動の読み取りや一覧の読み直しでは nil。
    ///   - launched: このバージョンの公開を確認済みか（発射台の `launched`）。
    static func display(release: String, busy: Bool, running: [String]?, askIntake: Bool, step: Step?, fallback: String?,
                        launched: Bool, phase: String?, last: Last) -> Display {
        if busy, concerns(running, release: release) {
            return Display(kind: .working, title: workingTitle(running), detail: nil, attention: nil, note: nil, locked: false)
        }
        // 作業中は、前の操作の結果を出さない。終わってから、失敗は理由として、それ以外は添え書きとして出す。
        let message = busy ? nil : last.message.flatMap(firstLine)
        let failure = last.failed ? message : nil
        let note = busy ? lockedNote : (last.failed ? nil : message)
        if !askIntake, let step, step.state == "complete" {
            if launched {
                return Display(kind: .done, title: "打ち上げ成功", detail: "公開を確認しました。", attention: failure, note: note, locked: busy)
            }
            return Display(kind: .done, title: phase == "production" ? "本番配信は完了しています" : "テスト配信は完了しています",
                           detail: nil, attention: failure, note: note, locked: busy)
        }
        if askIntake {
            return Display(kind: .turn, title: "最初の質問に答える", detail: nil, attention: failure, note: note, locked: busy)
        }
        guard let step else {
            let title = fallback.flatMap(firstLine) ?? "状況を読み取れません"
            return Display(kind: .turn, title: title, detail: nil, attention: failure, note: note, locked: busy)
        }
        let detail = firstLine(step.resumeWhen)
        if step.category == "store_wait" {
            return Display(kind: .waiting, title: step.title, detail: detail, attention: failure, note: note, locked: busy)
        }
        let blocked = step.state == "blocked" ? firstLine(step.reason) : nil
        return Display(kind: .turn, title: step.title, detail: detail, attention: failure ?? blocked, note: note, locked: busy)
    }

    /// 動いている操作を、短い言葉にする。配信エンジンのコマンド名は出さない。
    static func workingTitle(_ arguments: [String]?) -> String {
        guard let arguments, let command = arguments.first else { return "確認中" }
        switch command {
        case "go":
            return arguments.contains("--to-store") ? "ストアの下書きを準備中" : "点検とビルド中"
        case "submit", "publish":
            if arguments.contains("--approve") || arguments.contains("--use-approval") {
                return command == "submit" ? "審査に提出中" : "公開中"
            }
            return arguments.contains("--save-approval") ? "承認を保存中" : "内容を確認中"
        case "resume":
            if arguments.contains("--store") { return "ストアを確認中" }
            if arguments.contains(where: { $0.hasPrefix("--device") }) { return "端末を確認中" }
            return "作業中"
        case "preflight":
            return arguments.contains("--store") ? "ストアを確認中" : "確認中"
        default:
            return [
                "build": "ビルド中", "prepare": "点検中", "qa": "テスト中", "capture": "スクリーンショットを撮影中",
                "draft": "下書きを保存中", "review-draft": "審査の下書きを準備中", "upload-build": "ビルドをアップロード中",
                "store-status": "ストアを確認中", "verify-publication": "公開を確認中", "approval-packet": "内容を確認中",
                "list": "読み込み中", "register": "読み込み中", "release": "読み込み中", "import-qa": "読み込み中",
                "intake": "保存中", "attest": "保存中", "review-finding": "保存中", "record-readback": "保存中",
                "record-test": "保存中", "test-link": "保存中",
            ][command] ?? "作業中"
        }
    }

    /// 動いている操作が、見ているバージョンのものか。別のアプリの作業を、このアプリの作業として見せない。
    /// 対象を名指ししない操作（一覧の読み直し、全アプリの点検、待ちの自動の読み取り）は、どのアプリにも関わる。
    static func concerns(_ arguments: [String]?, release: String) -> Bool {
        guard let arguments, arguments.count > 1 else { return true }
        let target = arguments[1]
        if arguments[0] == "go" { return target == release.split(separator: "/").first.map(String.init) }
        // 「/」で始まるのはファイルの場所（設定ファイルの読み込み）で、バージョンの名指しではない。
        guard target.contains("/"), !target.hasPrefix("/") else { return true }
        return target == release
    }

    /// 空でない最初の行。長い結果や監査の出力から、1文だけを取り出す。
    static func firstLine(_ text: String) -> String? {
        text.split(whereSeparator: \.isNewline).lazy
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .first { !$0.isEmpty }
    }
}
