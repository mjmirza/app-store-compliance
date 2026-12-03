import SwiftUI

struct StartGuideReport: Decodable, Sendable {
    struct Option: Decodable, Sendable {
        let value: String
        let label: String
    }

    struct Question: Decodable, Identifiable, Sendable {
        var id: String { key }
        let key: String
        let title: String
        let hint: String
        let options: [Option]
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

    let state: String
    let round: Round?
    let notes: [String]
    let waits: [Wait]
    let your_tasks: [String]
    let blockers: [String]
    let undecided: [String]
    let next: String
    let folder: String?
    let files: [String]?
    let releases: [String]?
}

struct StartGuideResponse: Decodable, Sendable {
    let start: StartGuideReport?
    let error: String?
}

/// First-run guide. It asks a few questions at a time, keeps the draft in the workspace, and registers the app on
/// this Mac only. Nothing is sent to a store, and no URL, contact address or credential is entered here.
@MainActor
struct StartGuidePane: View {
    let workspace: URL
    let finished: () -> Void
    @State private var report: StartGuideReport?
    @State private var answers: [String: String] = [:]
    @State private var busy = false
    @State private var error: String?
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("アプリを追加").font(.title2.bold()).accessibilityAddTraits(.isHeader)
            Text("質問は少しずつ。「未定」でも進めます。途中で閉じても、続きから再開できます。URL・メール・鍵はここに入力しません。")
                .font(.callout).foregroundStyle(.secondary)
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let report { content(report) } else if busy {
                        ProgressView().controlSize(.small).accessibilityLabel("読み込み中")
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(12)
            }
            if let error { Text(error).foregroundStyle(.red).accessibilityLabel(error) }
            HStack {
                if busy { ProgressView().controlSize(.small).accessibilityLabel("処理中") }
                Spacer()
                Button("閉じる", role: .cancel) { dismiss() }.keyboardShortcut(.cancelAction)
                if let report { primary(report) }
            }
        }
        .padding(22)
        .frame(width: 660, height: 640)
        .task { run([]) }
    }

    @ViewBuilder private func content(_ report: StartGuideReport) -> some View {
        if let round = report.round {
            Text("\(round.number) / \(round.total)　\(round.title)").font(.headline)
            ForEach(round.questions) { question in entry(question) }
        } else if report.state == "files_ready", let folder = report.folder {
            Text("登録用ファイルを作りました").font(.headline)
            Text(folder).textSelection(.enabled).font(.callout)
            Text((report.files ?? []).joined(separator: "\n")).font(.callout).foregroundStyle(.secondary)
            Text("内容を確認し、問題なければ「この端末に登録」を押します。ストアには何も送りません。")
                .font(.callout)
        } else if report.state == "registered" {
            Text("この端末への登録が完了しました").font(.headline)
            Text((report.releases ?? []).joined(separator: "\n")).textSelection(.enabled).font(.callout)
        } else if !report.blockers.isEmpty {
            Text("先に答える項目").font(.headline)
            Text(report.blockers.joined(separator: "、")).font(.callout)
        }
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
            VStack(alignment: .leading, spacing: 4) {
                Text("あなたがストア画面で行う作業").font(.headline)
                ForEach(report.your_tasks, id: \.self) { Text("・\($0)").font(.callout) }
            }
        }
    }

    @ViewBuilder private func primary(_ report: StartGuideReport) -> some View {
        switch report.state {
        case "in_progress":
            Button("保存して次へ") { run(["--answers-json", encodedAnswers()]) }
                .buttonStyle(.borderedProminent).disabled(busy || answers.values.allSatisfy { $0.isEmpty })
        case "ready":
            Button("登録用ファイルを作る") { run(["--finish"]) }.buttonStyle(.borderedProminent).disabled(busy)
        case "files_ready":
            Button("この端末に登録") { run(["--register"]) }.buttonStyle(.borderedProminent).disabled(busy)
        default:
            EmptyView()
        }
    }

    private func entry(_ question: StartGuideReport.Question) -> some View {
        let answer = Binding(get: { answers[question.key] ?? "" }, set: { answers[question.key] = $0 })
        return VStack(alignment: .leading, spacing: 4) {
            Text(question.title)
            if question.options.isEmpty {
                TextField(question.title, text: answer, prompt: Text(question.hint))
                    .labelsHidden().textFieldStyle(.roundedBorder)
            } else {
                Picker(question.title, selection: answer) {
                    Text("未記入").tag("")
                    ForEach(question.options, id: \.value) { option in Text(option.label).tag(option.value) }
                }
                .labelsHidden()
            }
            Text(question.hint).font(.caption).foregroundStyle(.secondary)
        }
    }

    private func encodedAnswers() -> String {
        let given = answers.filter { !$0.value.isEmpty }
        guard let data = try? JSONEncoder().encode(given) else { return "{}" }
        return String(decoding: data, as: UTF8.self)
    }

    private func run(_ arguments: [String]) {
        guard !busy else { return }
        busy = true
        error = nil
        let script = Bundle.main.resourceURL?
            .appendingPathComponent("StoreGateTools/delivery/storegate.py").path ?? ""
        let folder = workspace.path
        Task {
            defer { busy = false }
            do {
                let data = try await Task.detached { try Self.call(script, folder, ["start"] + arguments) }.value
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
                if value.state == "registered" { finished() }
            } catch {
                self.error = "配信エンジンを読み込めませんでした。Python 3と保存先を確認してください。"
            }
        }
    }

    private nonisolated static func call(_ script: String, _ folder: String, _ arguments: [String]) throws -> Data {
        let process = Process()
        var environment = ProcessInfo.processInfo.environment
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        process.environment = environment
        let output = Pipe()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        process.arguments = ["python3", script, "--workspace", folder] + arguments
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        try process.run()
        let result = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        return result
    }
}
