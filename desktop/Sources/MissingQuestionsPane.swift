import SwiftUI

struct MissingQuestionsReport: Decodable, Sendable {
    let app: String
    let missing: [StartGuideReport.Question]
    let next: String
    let added: [String]?
}

struct MissingQuestionsResponse: Decodable, Sendable {
    let start_missing: MissingQuestionsReport?
    let error: String?
}

/// 登録した後に答える質問（「まず登録だけ」で後回しにした回と、後から加わった質問）。答えた項目だけを登録内容へ足し、
/// すでに保存した値は変えない（`start --app <ID> --missing`）。URL・メールアドレス・鍵はここに入力しない。
@MainActor
struct MissingQuestionsPane: View {
    let workspace: URL
    let app: String
    let finished: () -> Void
    @State private var report: MissingQuestionsReport?
    @State private var answers: [String: String] = [:]
    @State private var busy = false
    @State private var error: String?
    @State private var saved = false
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("あとで答える質問").font(.title2.bold()).accessibilityAddTraits(.isHeader)
            Text("分かるものだけ答えて「保存」を押します。空欄の質問は、次に開いたときにまた出ます。答えによっては、続きの質問が増えます。すでに保存した答えは変わりません。URL・メールアドレス・鍵はここに入力しません。")
                .font(.callout).foregroundStyle(Color.subtle)
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let report {
                        if report.missing.isEmpty {
                            Text("答えていない質問はありません。").font(.callout)
                        }
                        ForEach(report.missing) { question in
                            VStack(alignment: .leading, spacing: 4) {
                                Text(question.title).font(.callout.bold())
                                QuestionInput(question: question, answer: binding(question.key))
                                Text(question.choiceHint ?? question.hint).font(.caption).foregroundStyle(Color.subtle)
                            }
                            Divider()
                        }
                    } else if busy {
                        ProgressView().controlSize(.small).accessibilityLabel("読み込み中")
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(12)
            }
            if saved { Text("保存しました。").font(.callout) }
            if let error {
                Text(error).foregroundStyle(Color.danger).accessibilityLabel(error)
                if DeveloperToolsInstallButton.applies(to: error) { DeveloperToolsInstallButton() }
            }
            HStack {
                if busy { ProgressView().controlSize(.small).accessibilityLabel("処理中") }
                Spacer()
                Button("閉じる", role: .cancel) { dismiss() }.keyboardShortcut(.cancelAction)
                Button("保存") { save() }
                    .buttonStyle(.borderedProminent).tint(.launchTowerFill)
                    .disabled(busy || given().isEmpty)
            }
        }
        .padding(22)
        .frame(width: 660, height: 560)
        .task { run([]) }
    }

    private func binding(_ key: String) -> Binding<String> {
        Binding(get: { answers[key] ?? "" }, set: { answers[key] = $0 })
    }

    private func given() -> [String: String] {
        answers.filter { !$0.value.trimmingCharacters(in: .whitespaces).isEmpty }
    }

    private func save() {
        guard let data = try? JSONEncoder().encode(given()) else { return }
        run(["--answers-json", String(decoding: data, as: UTF8.self)])
    }

    private func run(_ arguments: [String]) {
        guard !busy else { return }
        busy = true
        error = nil
        saved = false
        let script = Bundle.main.resourceURL?
            .appendingPathComponent("LaunchTowerTools/delivery/launchtower.py").path ?? ""
        let folder = workspace.path
        let app = app
        Task {
            defer { busy = false }
            let command = ["start", "--app", app, "--missing"] + arguments
            let data: Data
            do {
                data = try await Task.detached { try Self.call(script, folder, command) }.value
            } catch {
                self.error = LaunchTowerBridge.launchFailureMessage
                return
            }
            do {
                let decoded = try JSONDecoder().decode(MissingQuestionsResponse.self, from: data)
                if let message = decoded.error {
                    error = message
                    return
                }
                guard let value = decoded.start_missing else {
                    error = "質問を読み込めませんでした。"
                    return
                }
                report = value
                if !arguments.isEmpty {
                    answers = [:]
                    saved = true
                    finished()
                }
            } catch {
                self.error = LaunchTowerBridge.unknownOutcomeMessage(.unreadable, arguments: command)
            }
        }
    }

    private nonisolated static func call(_ script: String, _ folder: String, _ arguments: [String]) throws -> Data {
        try LaunchTowerBridge.shared.call(script: script, workspace: folder, arguments: arguments)
    }
}
