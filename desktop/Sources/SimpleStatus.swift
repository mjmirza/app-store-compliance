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
        var code: String = ""
        /// AIアシスタントに頼める作業なら、その中身。
        var ask: Ask?
    }

    /// AIアシスタントに頼める作業（配信エンジンの `journey.next.ask`）。どの作業が頼めるかは配信エンジンが決める。
    struct Ask: Decodable, Equatable, Sendable {
        /// AIアシスタントに貼る文面。紹介文を自分で書くと決めている人には付かない。
        let text: String?
        /// 自分でやるときに開くフォルダ。
        let folder: String?

        var isEmpty: Bool { text == nil && folder == nil }
    }

    /// 頼める作業で、どちらを押したか。押した後は「できた」を出す。
    enum Handed: Equatable, Sendable {
        case copied
        case opened
    }

    enum AskAction: String, Equatable, Sendable {
        case copy
        case open
        case done
    }

    struct AskButton: Equatable, Identifiable, Sendable {
        let action: AskAction
        let label: String
        /// 主ボタンか。1つ目だけが主ボタン。
        let main: Bool

        var id: String { action.rawValue }
    }

    /// 頼める作業の言葉。
    struct AskWords: Equatable, Sendable {
        let title: String
        /// 終わったことを伝えるボタン。
        let done: String
        /// 自分でやるほうのボタン。
        let own: String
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
        /// AIアシスタントに頼む文面の1行目。コピーされるものを、枠に入れて見せる。
        var quote: String? = nil
    }

    /// 直前の操作の結果。
    struct Last: Equatable, Sendable {
        let message: String?
        let failed: Bool

        static let none = Last(message: nil, failed: false)
    }

    static let lockedNote = "ほかのアプリの作業が終わると、操作できます。"
    static let askDetail = "AIアシスタントに頼めます。"
    static let copiedNote = "コピーしました。AIアシスタントに貼り付けてください。"
    static let openedNote = "フォルダを開きました。"

    /// - Parameters:
    ///   - release: 見ているバージョンのID（`アプリ/配信先/版/ビルド/トラック`）。
    ///   - busy: 配信エンジンの操作が動いているか。
    ///   - running: 動いている操作の引数。自動の読み取りや一覧の読み直しでは nil。
    ///   - launched: このバージョンの公開を確認済みか（発射台の `launched`）。
    ///   - handed: 頼める作業で、文面のコピーかフォルダを開くかを済ませたか。
    static func display(release: String, busy: Bool, running: [String]?, askIntake: Bool, step: Step?, fallback: String?,
                        launched: Bool, phase: String?, last: Last, handed: Handed? = nil) -> Display {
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
        if let ask = step.ask, !ask.isEmpty {
            // 点検の出力の1行目は出さない。何が指摘されたかは、頼む文面と「詳細」にある。
            let pressed = handed == .copied ? copiedNote : handed == .opened ? openedNote : nil
            return Display(kind: .turn, title: askWords(step.code, title: step.title).title,
                           detail: ask.text == nil ? nil : askDetail, attention: failure,
                           note: busy ? lockedNote : pressed ?? note, locked: busy, quote: ask.text.flatMap(firstLine))
        }
        let detail = firstLine(step.resumeWhen)
        if step.category == "store_wait" {
            return Display(kind: .waiting, title: step.title, detail: detail, attention: failure, note: note, locked: busy)
        }
        let blocked = step.state == "blocked" ? firstLine(step.reason) : nil
        return Display(kind: .turn, title: step.title, detail: detail, attention: failure ?? blocked, note: note, locked: busy)
    }

    /// 頼める作業の題名とボタンの言葉。知らない作業は、配信エンジンの題名のまま出す。
    static func askWords(_ code: String, title: String) -> AskWords {
        switch code {
        case "source": AskWords(title: "ソースコードの指摘を直す", done: "指摘を直した", own: "自分で直す")
        case "build_preflight": AskWords(title: "配布設定の指摘を直す", done: "指摘を直した", own: "自分で直す")
        case "metadata": AskWords(title: "紹介文を用意する", done: "紹介文ができた", own: "自分で書く")
        case "screenshots": AskWords(title: "掲載画像を用意する", done: "画像ができた", own: "自分で用意する")
        default: AskWords(title: title, done: "できた", own: "自分でやる")
        }
    }

    /// 頼める作業のボタン。最初は「頼む文面をコピー」と自分でやるほう。どちらかを押した後は、「できた」と同じ操作のやり直し。
    static func askButtons(_ ask: Ask, code: String, title: String, handed: Handed?) -> [AskButton] {
        let words = askWords(code, title: title)
        if handed == .copied, ask.text != nil {
            return [AskButton(action: .done, label: words.done, main: true),
                    AskButton(action: .copy, label: "もう一度コピー", main: false)]
        }
        if handed == .opened, ask.folder != nil {
            return [AskButton(action: .done, label: words.done, main: true),
                    AskButton(action: .open, label: "もう一度開く", main: false)]
        }
        var buttons: [AskButton] = []
        if ask.text != nil { buttons.append(AskButton(action: .copy, label: "頼む文面をコピー", main: true)) }
        if ask.folder != nil {
            buttons.append(AskButton(action: .open, label: ask.text == nil ? "フォルダを開く" : words.own, main: buttons.isEmpty))
        }
        return buttons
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
