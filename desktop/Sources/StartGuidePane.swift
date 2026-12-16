import AppKit
import SwiftUI

struct StartGuideReport: Decodable, Sendable {
    struct Option: Decodable, Sendable {
        let value: String
        let label: String
    }

    /// A store or device listed beside the choices as coming soon (準備中), with the kind it is shown under.
    struct ComingSoon: Decodable, Sendable {
        let value: String
        let label: String
        let group: String?
    }

    struct Question: Decodable, Identifiable, Sendable {
        var id: String { key }
        let key: String
        let title: String
        let hint: String
        let options: [Option]
        /// The option taken when the person goes on without choosing (GitHub Pages for the policy place).
        let defaultValue: String?
        /// Stores listed beside the choices as coming soon (準備中). They are shown only and cannot be chosen.
        var comingSoon: [ComingSoon]? = nil
        /// Boxes to tick instead of typing codes. The answer stays the comma-separated codes the engine takes.
        var choices: [Option]? = nil
        var multi: Bool? = nil
        /// What the screen says instead of the typing instructions in `hint`.
        var choiceHint: String? = nil
        /// A choice that cannot be combined with the others ("どれもない").
        var exclusive: [String]? = nil
        /// Choices the app fills in itself ("regions": the countries macOS knows).
        var choicesFrom: String? = nil
        /// Rows entered one at a time (the in-app products).
        var builder: ProductBuilder? = nil
        /// The chosen stores' rules for this ID or name, in Japanese, each with its official page.
        var rules: [IdRule]? = nil
        /// A rule says the answer cannot be changed once the store record exists.
        var irreversible: Bool? = nil

        enum CodingKeys: String, CodingKey {
            case key, title, hint, options, choices, multi, exclusive, builder, rules, irreversible
            case defaultValue = "default"
            case comingSoon = "coming_soon"
            case choiceHint = "choice_hint"
            case choicesFrom = "choices_from"
        }

        /// The boxes to show, or nil when the question is typed or picked from a menu.
        var boxes: [StartGuideChoices.Choice]? {
            if choicesFrom == "regions" { return StartGuideChoices.regions() }
            guard multi == true, let choices, !choices.isEmpty else { return nil }
            return choices.map { option in
                StartGuideChoices.Choice(value: option.value,
                                         label: key == "locales" ? StartGuideChoices.languageName(option.value, fallback: option.label) : option.label)
            }
        }

        /// How a saved answer reads on the screen: names, not codes.
        func shown(_ value: String) -> String? {
            guard let boxes else { return nil }
            let names = StartGuideChoices.chosen(value).map { code in boxes.first { $0.value.caseInsensitiveCompare(code) == .orderedSame }?.label ?? code }
            return names.isEmpty ? nil : names.joined(separator: "、")
        }
    }

    struct IdRule: Decodable, Sendable, Identifiable {
        var id: String { title }
        let title: String
        let message: String
        let irreversible: Bool
        let source_url: String
    }

    struct ProductBuilder: Decodable, Sendable {
        let types: [Option]
        let periods: [Option]
        let repeating: [String]
    }

    struct Round: Decodable, Sendable {
        let number: Int
        let total: Int
        let title: String
        let questions: [Question]

        enum CodingKeys: String, CodingKey {
            case number, title, questions
            case total = "of"
        }
    }

    struct Wait: Decodable, Identifiable, Sendable {
        let id: String
        let title: String
        let state: String
        let message: String
        let source_url: String

        var status: String {
            switch state {
            case "verified": "公式で確認済み"
            case "stale": "再確認"
            default: "未確認"
            }
        }
    }

    struct Confirmation: Decodable, Identifiable, Sendable {
        var id: String { key }
        let key: String
        let title: String
        let value: String
        let change: String
        let note: String
        let source_url: String

        var changeLabel: String {
            switch change {
            case "fixed": "変更できない"
            case "changeable": "後から変更できる"
            default: "未確認（変更できない前提）"
            }
        }
    }

    /// A recommended answer read from the app folder (or Launch Tower's own default), with what it came from.
    struct Proposal: Decodable, Identifiable, Sendable {
        var id: String { key }
        let key: String
        let title: String
        let hint: String
        let options: [Option]
        let value: String
        let label: String
        let evidence: [String]
        let coming_soon: [ComingSoon]?
        var choices: [Option]? = nil
        var multi: Bool? = nil
        var choice_hint: String? = nil
        var exclusive: [String]? = nil
        var choices_from: String? = nil

        var question: Question {
            Question(key: key, title: title, hint: hint, options: options, defaultValue: value, comingSoon: coming_soon,
                     choices: choices, multi: multi, choiceHint: choice_hint, exclusive: exclusive, choicesFrom: choices_from)
        }

        var shown: String {
            if key == "platforms" {
                return value.split(separator: ",").map { platformNames[String($0)] ?? String($0) }.joined(separator: "、")
            }
            return question.shown(value) ?? label
        }
    }

    static let platformNames = ["ios": "iOS／iPadOS", "android": "Android", "macos": "macOS"]

    let state: String
    let round: Round?
    let proposal: [Proposal]?
    let later: [String]?
    let confirmation: [Confirmation]?
    let notes: [String]
    let waits: [Wait]
    let your_tasks: [String]
    let blockers: [String]
    let undecided: [String]
    let next: String
    let folder: String?
    let files: [String]?
    let releases: [String]?
    /// 「まず登録だけ」で進めているか。後回しにした回の題名は `deferred`。
    var quick: Bool? = nil
    var deferred: [String]? = nil
}

struct StartGuideResponse: Decodable, Sendable {
    let start: StartGuideReport?
    let error: String?
}

/// First-run guide. It asks a few questions at a time, keeps the draft in the workspace, and registers the app on
/// this Mac only. Nothing is sent to a store, and no URL, contact address or credential is entered here (the tester
/// plan, the contact email policy and the listing text writer are kinds and states only; the addresses are given at the store step).
@MainActor
struct StartGuidePane: View {
    let workspace: URL
    /// 登録した版のIDを渡す。
    let finished: ([String]) -> Void
    @State private var report: StartGuideReport?
    @State private var answers: [String: String] = [:]
    @State private var editing: Set<String> = []
    @State private var busy = false
    @State private var error: String?
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("アプリを追加").font(.title2.bold()).accessibilityAddTraits(.isHeader)
            Text("アプリのフォルダを選ぶと、推奨値を読み取ります。確認して、直したい所だけ変えます。途中で閉じても続きから再開できます。URL・メール・鍵はここに入力しません。")
                .font(.callout).foregroundStyle(Color.subtle)
            if let error {
                Text(error).foregroundStyle(Color.danger).font(.callout.bold()).textSelection(.enabled)
                    .accessibilityLabel(error)
                if DeveloperToolsInstallButton.applies(to: error) { DeveloperToolsInstallButton() }
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let report { content(report) } else if busy {
                        ProgressView().controlSize(.small).accessibilityLabel("読み込み中")
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(12)
            }
            HStack {
                if busy { ProgressView().controlSize(.small).accessibilityLabel("処理中") }
                Spacer()
                Button("閉じる", role: .cancel) { dismiss() }.keyboardShortcut(.cancelAction).launchTowerCheckID("release-sheet-close")
                if let report { primary(report) }
            }
        }
        .padding(22)
        .frame(width: 660, height: 540)
        .task { run(["--quick"]) }
    }

    /// 「まず登録だけ」の案内。後回しにした質問は、登録した後にアプリの画面の「あとで答える質問」から答える。
    @ViewBuilder private func pace(_ report: StartGuideReport) -> some View {
        if report.quick == true, let later = report.deferred, !later.isEmpty {
            VStack(alignment: .leading, spacing: 4) {
                Text("まず登録に要る質問だけを聞いています。次の\(later.count)つは、登録した後にアプリの画面の「あとで答える質問」から答えます。")
                    .font(.caption)
                Text(later.joined(separator: "、")).font(.caption).foregroundStyle(Color.subtle)
                Button("残りの質問も今答える") { run(["--full"]) }.buttonStyle(.link).font(.caption).disabled(busy)
            }
        } else if report.quick == false, report.state == "in_progress" {
            Button("まず登録に要る質問だけにする") { run(["--quick"]) }.buttonStyle(.link).font(.caption).disabled(busy)
        }
    }

    @ViewBuilder private func content(_ report: StartGuideReport) -> some View {
        if let rows = report.confirmation, !rows.isEmpty { confirmation(rows) }
        if let round = report.round, round.questions.contains(where: { $0.key == "repo" }) {
            Text("\(round.number) / \(round.total)　\(round.title)").font(.headline)
            Text("最初に、この端末にあるアプリのソースのフォルダを選びます。中のファイルを読み取るだけで、何も書き換えません。")
                .font(.callout)
        } else if report.state == "review", let rows = report.proposal {
            review(rows, later: report.later ?? [])
        } else if let round = report.round {
            Text("\(round.number) / \(round.total)　\(round.title)").font(.headline)
            pace(report)
            ForEach(round.questions) { question in entry(question) }
        } else if report.state == "files_ready", let folder = report.folder {
            Text("打ち上げ計画の設定ファイルを作りました").font(.headline)
            Text(folder).textSelection(.enabled).font(.callout)
            Text((report.files ?? []).joined(separator: "\n")).font(.callout).foregroundStyle(Color.subtle)
            Text("内容を確認し、問題なければ「このMacに追加して始める」を押します。続けて点検とビルドを自動で始めます。ストアには何も送りません。")
                .font(.callout)
        } else if report.state == "registered" {
            Text("ロケットが発射台に立ちました").font(.headline)
            Text((report.releases ?? []).joined(separator: "\n")).textSelection(.enabled).font(.callout)
            Text("点検とビルドを始めました。この画面を閉じると、進みぐあいが見えます。").font(.callout)
            if report.quick == true, !(report.deferred ?? []).isEmpty {
                Text("後回しにした質問は、アプリの画面の「詳細と操作」→「登録内容」にある「あとで答える質問に答える…」から答えます。")
                    .font(.callout)
            }
        } else if !report.blockers.isEmpty {
            Text("先に答える項目").font(.headline)
            Text(report.blockers.joined(separator: "、")).font(.callout)
        }
        // フォルダ選びと推奨値の確認では、読むものを画面の主役だけにする。
        if report.state != "review", report.round?.questions.contains(where: { $0.key == "repo" }) != true {
            extras(report)
        }
    }

    private func review(_ rows: [StartGuideReport.Proposal], later: [String]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                Text("推奨設定").font(.headline)
                Spacer()
                Button("フォルダを選び直す…") { chooseFolder() }.buttonStyle(.link).disabled(busy)
            }
            Text("このまま進めるか、直したい行だけ「変更」を押します。取り消せない値は、登録前の確認表でもう一度確認します。")
                .font(.callout).foregroundStyle(Color.subtle)
            ForEach(rows) { row in
                VStack(alignment: .leading, spacing: 4) {
                    if editing.contains(row.key) {
                        // 推奨値の採用では空欄を送っても推奨値が採られるので、「未記入」は出さない。
                        entry(row.question, allowsBlank: false)
                    } else {
                        HStack(alignment: .firstTextBaseline) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(row.title).font(.callout.bold())
                                Text(row.shown).font(.callout).textSelection(.enabled)
                            }
                            .accessibilityElement(children: .combine)
                            Spacer()
                            Button("変更") { editing.insert(row.key) }
                                .accessibilityLabel("\(row.title)を変更")
                        }
                    }
                    Text("根拠: " + row.evidence.joined(separator: "、"))
                        .font(.caption).foregroundStyle(Color.subtle)
                }
                Divider()
            }
            if !later.isEmpty {
                Text("このあと質問する項目（\(later.count)件）: " + later.joined(separator: "、"))
                    .font(.caption).foregroundStyle(Color.subtle)
            }
            if !StartGuideAnswers.blanked(answers, keys: rows.map(\.key)).isEmpty {
                Text("空欄にした項目があります。値を入れてから進めてください（空欄のままでは推奨値が使われます）。")
                    .font(.caption).foregroundStyle(Color.danger)
            }
        }
    }

    @ViewBuilder private func extras(_ report: StartGuideReport) -> some View {
        if !report.notes.isEmpty {
            VStack(alignment: .leading, spacing: 4) {
                ForEach(report.notes, id: \.self) { Text($0).font(.callout) }
            }
        }
        if !report.waits.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                Text("待ち時間が入る可能性").font(.headline)
                ForEach(report.waits) { wait in
                    VStack(alignment: .leading, spacing: 2) {
                        Text("\(wait.title)（\(wait.status)）").font(.callout.bold())
                        Text(wait.message).font(.callout).textSelection(.enabled)
                        if let link = URL(string: wait.source_url), link.scheme == "https" {
                            Link("公式ページを開く", destination: link).font(.caption)
                        }
                    }
                }
            }
        }
        if !report.your_tasks.isEmpty {
            // 主役は質問。この一覧は必要な人だけ開き、コマンド名は画面の言葉に置き換える。
            DisclosureGroup("あなたがストア画面で行う作業（\(report.your_tasks.count)件）") {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(report.your_tasks, id: \.self) { task in
                        Text("・" + task.replacingOccurrences(of: "`resume` が示す", with: "アプリの画面が示す")
                            .replacingOccurrences(of: "（`approval-packet`）", with: "（確認票）"))
                            .font(.callout)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.top, 8)
            }
            .font(.headline)
        }
    }

    /// The values the store fixes at creation. The same rows are shown to the person before any store screen is touched.
    private func confirmation(_ rows: [StartGuideReport.Confirmation]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("ストアに入力する値の確認表").font(.headline)
            Text("ストアでアプリを作る前に、この表を見て確定します。変更できない値は、ここで決めたとおりに入力します。")
                .font(.callout).foregroundStyle(Color.subtle)
            Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 6) {
                ForEach(rows) { row in
                    GridRow(alignment: .firstTextBaseline) {
                        Text(row.title).font(.callout.bold())
                        Text(row.value).font(.callout).textSelection(.enabled)
                        Text(row.changeLabel).font(.caption).foregroundStyle(row.change == "fixed" ? Color.danger : Color.subtle)
                    }
                    .accessibilityElement(children: .combine)
                    .accessibilityLabel("\(row.title)、\(row.value)、\(row.changeLabel)。\(row.note)")
                    GridRow {
                        Text(row.note).font(.caption).foregroundStyle(Color.subtle).gridCellColumns(3)
                        if let link = URL(string: row.source_url), link.scheme == "https" {
                            Link("公式", destination: link).font(.caption)
                        }
                    }
                }
            }
        }
        .padding(10)
        .readingGlass(radius: 16)
    }

    @ViewBuilder private func primary(_ report: StartGuideReport) -> some View {
        switch report.state {
        case "in_progress" where report.round?.questions.contains(where: { $0.key == "repo" }) == true:
            Button("アプリのフォルダを選ぶ…") { chooseFolder() }
                .buttonStyle(.borderedProminent).tint(.launchTowerFill).disabled(busy)
        case "in_progress":
            Button("保存して次へ") { run(["--answers-json", encodedAnswers()]) }
                .buttonStyle(.borderedProminent).tint(.launchTowerFill).disabled(busy || encodedAnswers() == "{}")
        case "review":
            Button("この内容で進める") {
                let changed = encodedAnswers()
                run(["--adopt-proposal"] + (changed == "{}" ? [] : ["--answers-json", changed]))
            }
            .buttonStyle(.borderedProminent).tint(.launchTowerFill)
            .disabled(busy || !StartGuideAnswers.blanked(answers, keys: (report.proposal ?? []).map(\.key)).isEmpty)
        case "ready":
            Button("設定ファイルを作る") { run(["--finish"]) }.buttonStyle(.borderedProminent).tint(.launchTowerFill).disabled(busy)
                .launchTowerCheckID("guide-finish")
        case "files_ready":
            Button("このMacに追加して始める") { run(["--register"]) }.buttonStyle(.borderedProminent).tint(.launchTowerFill).disabled(busy)
                .launchTowerCheckID("guide-register")
        default:
            EmptyView()
        }
    }

    private func entry(_ question: StartGuideReport.Question, allowsBlank: Bool = true) -> some View {
        let answer = Binding(get: { answers[question.key] ?? question.defaultValue ?? "" }, set: { answers[question.key] = $0 })
        return VStack(alignment: .leading, spacing: 4) {
            Text(question.title)
            if question.key == "platforms" {
                // 決まった3つから選ぶので、文字を打たせない。送る値はエンジンの形式のまま。
                HStack(spacing: 16) {
                    ForEach([("ios", "iOS／iPadOS"), ("android", "Android"), ("macos", "macOS")], id: \.0) { value, label in
                        Toggle(label, isOn: Binding(
                            get: { chosen(answer.wrappedValue).contains(value) },
                            set: { on in
                                var values = chosen(answer.wrappedValue).filter { $0 != value }
                                if on { values.append(value) }
                                answer.wrappedValue = values.joined(separator: ",")
                            }))
                    }
                }
                if let soon = question.comingSoon, !soon.isEmpty { comingSoon(soon) }
            } else {
                QuestionInput(question: question, allowsBlank: allowsBlank, answer: answer)
            }
            if question.key != "platforms" { Text(question.choiceHint ?? question.hint).font(.caption).foregroundStyle(Color.subtle) }
            if let rules = question.rules, !rules.isEmpty { IdRulesBox(rules: rules, permanent: question.irreversible == true) }
        }
    }

    private struct ComingSoonGroup: Identifiable {
        let id: String
        var stores: [StartGuideReport.ComingSoon]
    }

    /// Stores and devices that are on the way, by kind. They sit with the choices so the person knows they are planned,
    /// but are drawn smaller, stay off and cannot be switched on until Launch Tower supports them.
    private func comingSoon(_ stores: [StartGuideReport.ComingSoon]) -> some View {
        let groups = stores.reduce(into: [ComingSoonGroup]()) { groups, store in
            let kind = store.group ?? ""
            if let index = groups.firstIndex(where: { $0.id == kind }) {
                groups[index].stores.append(store)
            } else {
                groups.append(ComingSoonGroup(id: kind, stores: [store]))
            }
        }
        return VStack(alignment: .leading, spacing: 8) {
            Text("準備中（まだ選べません）").font(.callout).foregroundStyle(Color.subtle)
            ForEach(groups) { group in
                VStack(alignment: .leading, spacing: 4) {
                    if !group.id.isEmpty { Text(group.id).font(.caption).foregroundStyle(Color.subtle) }
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 170), alignment: .leading)], alignment: .leading, spacing: 4) {
                        ForEach(group.stores, id: \.value) { store in
                            Toggle(store.label, isOn: .constant(false))
                                .disabled(true)
                                .accessibilityLabel("\(store.label)、準備中")
                        }
                    }
                    .controlSize(.small)
                }
            }
        }
        .padding(.top, 6)
    }

    private func chooseFolder() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.message = "アプリのソースがあるフォルダを選びます"
        panel.prompt = "このフォルダを使う"
        guard panel.runModal() == .OK, let folder = panel.url?.path,
              let data = try? JSONEncoder().encode(["repo": folder]) else { return }
        run(["--answers-json", String(decoding: data, as: UTF8.self)])
    }

    private func chosen(_ answer: String) -> [String] {
        answer.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
    }

    private func encodedAnswers() -> String {
        // 触っていない問いは既定値で答える（`start --accept-defaults` と同じ）。「未記入」を選んだ問いは送らない。
        let defaults = (report?.round?.questions ?? []).map { (key: $0.key, value: $0.defaultValue) }
        let given = StartGuideAnswers.encode(answers, defaults: defaults)
        guard let data = try? JSONEncoder().encode(given) else { return "{}" }
        return String(decoding: data, as: UTF8.self)
    }

    private func run(_ arguments: [String]) {
        guard !busy else { return }
        busy = true
        error = nil
        let script = Bundle.main.resourceURL?
            .appendingPathComponent("LaunchTowerTools/delivery/launchtower.py").path ?? ""
        let folder = workspace.path
        Task {
            defer { busy = false }
            let command = ["start", "--screen"] + arguments
            let data: Data
            do {
                data = try await Task.detached { try Self.call(script, folder, command) }.value
            } catch {
                self.error = LaunchTowerBridge.launchFailureMessage
                return
            }
            do {
                let decoded = try JSONDecoder().decode(StartGuideResponse.self, from: data)
                if let message = decoded.error {
                    error = message
                    return
                }
                guard let value = decoded.start else {
                    error = "初回ガイドの結果を読み込めませんでした。"
                    return
                }
                report = value
                answers = [:]
                editing = []
                if value.state == "registered" { finished(value.releases ?? []) }
            } catch {
                self.error = LaunchTowerBridge.unknownOutcomeMessage(.unreadable, arguments: command)
            }
        }
    }

    private nonisolated static func call(_ script: String, _ folder: String, _ arguments: [String]) throws -> Data {
        try LaunchTowerBridge.shared.call(script: script, workspace: folder, arguments: arguments)
    }
}
