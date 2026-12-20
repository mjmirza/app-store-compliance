import Foundation

/// 配信画面の言葉と小さな決まりごと。画面（SwiftUI）から切り離し、`build.sh --test` の確認で確かめる。
enum DeliveryCommandText {
    /// ストア操作の履歴に出す名前。配信エンジンの内部の操作名を、そのまま画面に出さない。
    static func operationTitle(_ action: String) -> String {
        if action.hasPrefix("resume-") { return "自動でできる作業" }
        return [
            "store-status": "ストアの状況取得", "submit": "審査に提出", "publish": "本番公開",
            "upload-build": "ビルドのアップロード", "play-edit": "Google Playのテスト配信の編集", "build": "ビルド",
            "authorization-submit": "審査に提出するための承認", "authorization-publish": "本番公開の承認",
            "listing-draft": "紹介文と画像の下書き", "review-draft": "審査の下書き",
            "review-watch": "審査状況の読み取り", "rejection-note": "リジェクト理由の記録",
        ][action] ?? action
    }

    /// 一覧の作業を、その場で押して進めるボタンの言葉。画面から進められない作業では nil。
    /// 審査への提出と公開はここに入れない。確認票と本人の承認を通す。
    static func runLabel(_ command: [String], category: String?) -> String? {
        if command.first == "resume", command.contains("--store") { return "ストアの状態を確認" }
        guard category == "runnable" else { return nil }
        return ["qa": "登録したテストを実行", "draft": "下書きを作成・保存", "review-draft": "審査の下書きを用意",
                "upload-build": "ビルドをアップロード"][command.first ?? ""]
    }

    /// 審査への提出と公開の結果の文。ほかの操作や知らない状態では nil。
    static func sendingResult(_ action: String, state: String?) -> String? {
        let name = ["submit": "審査への提出", "publish": "公開の依頼"][action]
        guard let name else { return nil }
        return ["received": "\(name)を、ストアが受け付けました。",
                "requested": "\(name)を依頼しました。ストアの受け付けはまだ確認できていません。「ストアの状態を確認」で確かめてください。",
                "reconciliation_required": "前に受け付けた操作と、今のストアの状態が合いません。送り直さず、公式画面で確かめてください。"][state ?? ""]
    }

    /// 履歴の状態の言葉。
    static func operationStatus(_ state: String) -> String {
        [
            "running": "実行中", "unknown": "結果未確定", "unconfirmed": "結果未確定",
            "requested": "依頼済み", "received": "ストアで受け付けを確認",
            "verified": "保存内容を確認済み", "rejected": "拒否", "validated": "内容をチェック済み", "failed": "失敗",
            "approved": "承認を保存済み", "opening": "編集を開始中", "open": "編集中",
            "observed": "読み取り済み", "recorded": "記録済み", "checked": "確認済み",
        ][state] ?? state
    }
}

/// `go` の結果。進めた後に何が残ったかを、担当ごとに短く伝える。
struct GoReport: Decodable, Sendable {
    struct Item: Decodable, Sendable {
        let title: String
        let optional: Bool?
        let code: String?
        let why: String?
        let `do`: String?
    }

    struct Release: Decodable, Sendable {
        let id: String
        let progress: [Progress]?
    }

    struct Progress: Decodable, Sendable {
        let outcome: String?
        let message: String?
        let log: String?
    }

    struct Unanswered: Decodable, Sendable {
        let title: String
    }

    let releases: [Release]?
    let left: [String: [Item]]?
    let unanswered: [Unanswered]?
    let build_held: String?

    var log: String? { releases?.flatMap { $0.progress ?? [] }.compactMap(\.log).first }

    /// 画面に出す文。CLIのコマンド名は出さない。
    var summary: String {
        var lines: [String] = []
        let stopped = (releases ?? []).flatMap { $0.progress ?? [] }.filter { $0.outcome == "unconfirmed" }.compactMap(\.message)
        var seen = Set<String>()
        let reasons = stopped.filter { seen.insert($0).inserted }
        lines.append(reasons.isEmpty ? "自動でできるところまで進めました。" : "自動で進めましたが、途中で止まった作業があります。")
        lines += reasons.prefix(3).map { "・" + $0 }
        // ビルドの前に本人が用意するもの（サインイン・証明書）は、何なのかと手順まで出す。
        for item in left?["person"] ?? [] where item.code == "mac_setup" {
            lines.append("先に用意するもの: \(item.title)")
            lines += [item.why, item.do.map { "手順: " + $0 }].compactMap { $0 }
        }
        if let build_held { lines.append(build_held) }
        for (side, label) in [("person", "あなたの作業"), ("agent", "AIエージェントの作業"), ("store", "ストアの処理待ち")] {
            let titles = (left?[side] ?? []).filter { $0.optional != true }.map(\.title)
            guard !titles.isEmpty else { continue }
            var known = Set<String>()
            let names = titles.filter { known.insert($0).inserted }
            lines.append("\(label) \(titles.count)件: " + names.prefix(5).joined(separator: "、") + (names.count > 5 ? "ほか" : ""))
        }
        if let unanswered, !unanswered.isEmpty {
            lines.append("まだ答えていない質問 \(unanswered.count)件: 「詳細と操作」の「あとで答える質問に答える…」から答えます。")
        }
        return lines.joined(separator: "\n")
    }
}

/// 自動で進める操作。ストアに書き込むほうは、押した後に範囲を示して確かめる。
struct HandsFreeRun: Identifiable, Equatable, Sendable {
    let app: String
    let name: String
    let toStore: Bool

    var id: String { app }
    var arguments: [String] { ["go", app] + (toStore ? ["--to-store"] : []) }
    var title: String { "\(name)を、ストアの下書きまで進めますか？" }

    /// `go --to-store` がすること。事前承認か保存済みの承認があれば審査に提出するので、必ず書く。
    static let message = "このアプリの進行中の全バージョンについて、点検、ビルド、ビルドのアップロード、紹介文と画像の下書き保存を続けて行います。\n"
        + "保存した承認か事前承認があるバージョンは、審査にも提出します。公開はしません。"

    static func app(of release: String) -> String { String(release.split(separator: "/").first ?? "") }
}

/// ストアの処理や審査を待っている間の、自動の読み取り。
enum StoreWatch {
    /// 読み取りの間隔。
    static let interval: Duration = .seconds(30 * 60)

    /// 状態が変わったときの通知の文。変わっていなければ nil。
    static func notice(app: String, version: String, before: String?, after: String?) -> String? {
        guard let after, let before, before != after else { return nil }
        return "\(app) \(version): \(after)"
    }
}

/// 掲載画像を作る4つの手順: 撮影 → 加工 → 目視 → 取り込み（docs/SCREENSHOT-COMPOSE.md）。
/// どこまで進んだかは、素材パックの照合（`screenshots` のチェックの状態）だけから読む。撮影フォルダや加工フォルダは
/// 配信エンジンが知らないので、それより細かい位置は言わない。コマンドは表示するだけで、画面からは実行しない
/// （加工にはテンプレートと書き出し先、取り込みには本人が見たあとの --reviewed が要る）。
enum ScreenshotRoute {
    struct Step: Identifiable, Equatable, Sendable {
        let key: String
        let title: String
        /// その手順をするのは誰か（`Journey.ownerLabel` と同じ値）。
        let owner: String
        let detail: String
        var id: String { key }
    }

    static let steps = [
        Step(key: "shoot", title: "撮影", owner: "ai",
             detail: "起動中のシミュレータやエミュレータの画面を、1枚ずつPNGで撮ります。アプリや端末は起動しません。"),
        Step(key: "compose", title: "加工", owner: "ai",
             detail: "あなたが書いたキャプションとテンプレートで、背景・枠・文字を付けます。新しい空のフォルダに書き出し、撮った画像は変えません。"
                 + "写り込んだメールアドレス・電話番号・仮の文言らしい文字は、位置だけを警告します。"),
        Step(key: "look", title: "目視", owner: "owner",
             detail: "書き出したフォルダの contact-sheet.html で、全部の画像と警告を見て確かめます。枠の中の画面が意図したものかは、人にしか分かりません。"),
        Step(key: "import", title: "取り込み", owner: "ai",
             detail: "計画を表示してから、見たあとで --reviewed <値> を付けて素材パックに入れます。古くなった画像は --replace-stale で差し替え、元の画像は .bak として残します。"),
    ]

    /// 各手順の位置。`done`（済み）・`next`（ここから）・`later`（このあと）。照合の状態から言えないときは空。
    static func positions(checkState: String?) -> [String: String] {
        let start: Int
        switch checkState {
        case "pending": start = 0
        case "stale": start = 1
        case "pass": start = steps.count
        default: return [:]
        }
        var result: [String: String] = [:]
        for (index, step) in steps.enumerated() {
            result[step.key] = index < start ? "done" : index == start ? "next" : "later"
        }
        return result
    }

    static func positionLabel(_ position: String?) -> String {
        ["done": "済み", "next": "ここから", "later": "このあと"][position ?? ""] ?? ""
    }

    /// 照合の状態を、手順の前置きの1文にする。
    static func summary(checkState: String?) -> String {
        switch checkState {
        case "pending": "素材パックに、まだ掲載画像がありません。撮影から始めます。"
        case "stale": "加工した画像の元（撮影画像・キャプション・テンプレートなど）が、取り込んだあとで変わりました。加工からやり直し、差し替えます。"
        case "pass": "素材パックの掲載画像は、点検が済んでいます。"
        case "blocked": "素材パックの点検で止まっている点があります。チェック結果の指摘を直してから、必要な手順をやり直します。"
        default: "掲載画像は、この順に作ります。"
        }
    }

    /// 表示するコマンドの例。< > の部分は自分のフォルダやファイルに置き換える。
    static func command(_ key: String, releaseID: String, platform: String, stale: Bool) -> String {
        let id = releaseID.isEmpty ? "<ID>" : releaseID
        switch key {
        case "shoot":
            let device = platform == "android" ? " --platform android" : ""
            return "python3 delivery/launchtower.py device-capture shot --device <端末ID> --out <撮影フォルダ>/<言語>\(device)"
        case "compose":
            return "python3 delivery/launchtower.py screenshot-compose render \(id) --from <撮影フォルダ> --template <テンプレート.json> --out <新しいフォルダ>"
        case "look":
            return "open <新しいフォルダ>/contact-sheet.html"
        case "import":
            let replace = stale ? " --replace-stale" : ""
            return "python3 delivery/launchtower.py device-capture import \(id) --from <新しいフォルダ>\(replace)"
        default:
            return ""
        }
    }
}

/// 保存した承認で審査に提出する・公開する前に、1回だけ出す確認。アプリ名・版・送信先を示す。
struct StoredApprovalConfirmation: Identifiable, Equatable, Sendable {
    let releaseID: String
    /// `submit` か `publish`。
    let action: String
    let app: String
    let version: String
    let build: String
    let platform: String
    /// 一覧に出す配信先の名前（「iPhone・iPad」「Google Play · 本番」など）。
    let platformTitle: String

    var id: String { "\(releaseID)#\(action)" }

    /// 確認した後に実行するコマンド。
    var arguments: [String] { [action, releaseID, "--use-approval"] }

    var isSubmission: Bool { action == "submit" }

    var store: String { platform == "android" ? "Google Play" : "App Store" }

    var destination: String {
        if isSubmission {
            return platform == "android" ? "Google Playの審査（Play Console）" : "App Storeの審査（App Store Connect）"
        }
        return "\(store)での本番公開（ストアの利用者に公開されます）"
    }

    var title: String { isSubmission ? "保存した承認で審査に提出しますか？" : "保存した承認で公開しますか？" }

    var confirmLabel: String { isSubmission ? "審査に提出" : "公開する" }

    var message: String {
        "\(app) \(version)（ビルド \(build)）· \(platformTitle)\n送信先: \(destination)\n押すと、保存した承認を使ってすぐにストアへ送ります。"
    }
}

/// 開始ガイドで送る回答。
enum StartGuideAnswers {
    /// 触っていない問い（値がない）は、既定値があればそれで答える（`start --accept-defaults` と同じ）。
    /// 本人が「未記入」を選んだ問い（空文字）は送らない。既定値でも埋めない。
    static func encode(_ answers: [String: String], defaults: [(key: String, value: String?)]) -> [String: String] {
        var given = answers.filter { !$0.value.isEmpty }
        for item in defaults where answers[item.key] == nil {
            if let value = item.value, !value.isEmpty { given[item.key] = value }
        }
        return given
    }

    /// 推奨値の採用では、空欄を送っても推奨値が採られる。空欄にした行のキーを返す（採用の前に埋めてもらう）。
    static func blanked(_ answers: [String: String], keys: [String]) -> [String] {
        keys.filter { answers[$0] == "" }
    }
}

/// 実行中に来た一覧の読み直しを捨てず、終わった後に1回だけ行うための予約。
struct ListReloadQueue: Equatable, Sendable {
    private(set) var queued = false

    /// 実行中なら予約して false を返す。そうでなければ、今すぐ読んでよいので true を返す。
    mutating func request(whileBusy busy: Bool) -> Bool {
        guard busy else { return true }
        queued = true
        return false
    }

    /// 予約があれば取り出す。何度要求されても、読み直しは1回にまとめる。
    mutating func take() -> Bool {
        defer { queued = false }
        return queued
    }
}

/// 配信の記録（SQLite）が最後に一覧を読んだ後で変わったかを見分ける目印。
/// CLI など画面の外からの記録は、アプリに戻ったときにこれが変わっていれば読み直す。
struct WorkspaceDatabaseStamp: Equatable, Sendable {
    let parts: [String]

    /// 本体と WAL の更新時刻と大きさ。CLI は書き込んで閉じると WAL を本体へ戻して消すので、見出しの変更回数は
    /// 当てにならない（WAL 方式では増えない）。更新時刻（自分の記録ファイルの時刻＝PrivacyInfo の C617.1）で拾う。
    /// 読めないファイルは「無い」として扱う（作られたら変化として拾う）。
    static func read(workspace: URL) -> WorkspaceDatabaseStamp {
        let names = ["delivery.sqlite3", "delivery.sqlite3-wal"]
        return WorkspaceDatabaseStamp(parts: names.map { name in
            let path = workspace.appendingPathComponent(name).path
            guard let attributes = try? FileManager.default.attributesOfItem(atPath: path) else { return name + ":-" }
            let modified = (attributes[.modificationDate] as? Date)?.timeIntervalSinceReferenceDate ?? 0
            let size = (attributes[.size] as? NSNumber)?.int64Value ?? -1
            return "\(name):\(modified):\(size)"
        })
    }

    /// 一覧を読んだ時点の目印がない（まだ読めていない）ときは、読み直しを決めない。
    static func needsReload(listed: WorkspaceDatabaseStamp?, now: WorkspaceDatabaseStamp) -> Bool {
        guard let listed else { return false }
        return listed != now
    }
}

/// 一覧を読めたかどうか。読めていない一覧を「まだ何もない」と取り違えないために、画面はこれで出し分ける。
struct ListLoadState: Equatable, Sendable {
    /// 読み込みの結果（成否を問わない）が一度でも出たか。
    private(set) var attempted = false
    /// 直近の読み込みが失敗した理由。読めていれば nil。
    private(set) var failure: String?

    /// 案件を開いていないときに、中央へ出すもの。
    enum Placeholder: Equatable, Sendable {
        case loading
        case unavailable(String)
        case empty
        case choose
    }

    mutating func succeeded() {
        attempted = true
        failure = nil
    }

    mutating func failed(_ reason: String) {
        attempted = true
        failure = reason
    }

    /// 前に読めた案件は、失敗しても残して選んでもらう。案件が手元にないまま失敗したときは、空とは言わない。
    func placeholder(hasReleases: Bool, hasProjects: Bool) -> Placeholder {
        if !hasReleases, let failure { return .unavailable(failure) }
        if !attempted { return .loading }
        return hasReleases || hasProjects ? .choose : .empty
    }
}
