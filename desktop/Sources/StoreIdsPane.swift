import SwiftUI

struct StoreIdsReport: Decodable, Sendable {
    struct Field: Decodable, Identifiable, Sendable {
        var id: String { key }
        let key: String
        let title: String
        let place: String

        enum CodingKeys: String, CodingKey {
            case key, title
            case place = "where"
        }
    }

    struct Platform: Decodable, Sendable {
        let configured: [String]
        let missing: [Field]

        enum CodingKeys: String, CodingKey {
            case missing
            case configured = "set"
        }
    }

    let app: String
    let platforms: [String: Platform]
    let releases_updated: [String]?
    let next: String?
}

struct StoreIdsResponse: Decodable, Sendable {
    let store_ids: StoreIdsReport?
    let error: String?
}

/// Fills in the store IDs that only exist after the person has created the app in the store. Only IDs are accepted:
/// keys, passwords and credential files are never entered here, and an ID that is already set cannot be changed.
@MainActor
struct StoreIdsPane: View {
    let workspace: URL
    let app: String
    let finished: () -> Void
    @State private var report: StoreIdsReport?
    @State private var answers: [String: [String: String]] = [:]
    @State private var busy = false
    @State private var error: String?
    @State private var saved = false
    @Environment(\.dismiss) private var dismiss

    private static let titles = ["ios": "iOS／iPadOS", "macos": "macOS", "android": "Android"]

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("ストア側のIDを登録").font(.title2.bold()).accessibilityAddTraits(.isHeader)
            Text("ストアでアプリを作成した後に分かるIDだけを入力します。鍵・パスワード・認証用ファイルの中身は入力しません。登録済みのIDは変更できません。")
                .font(.callout).foregroundStyle(.secondary)
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    if let report {
                        ForEach(report.platforms.keys.sorted(), id: \.self) { platform in
                            if let value = report.platforms[platform] { section(platform, value) }
                        }
                    } else if busy {
                        ProgressView().controlSize(.small).accessibilityLabel("読み込み中")
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(12)
            }
            if saved { Text("保存しました。残りは「配信前の事前確認」で確認できます。").font(.callout) }
            if let error { Text(error).foregroundStyle(.red).accessibilityLabel(error) }
            HStack {
                if busy { ProgressView().controlSize(.small).accessibilityLabel("処理中") }
                Spacer()
                Button("閉じる", role: .cancel) { dismiss() }.keyboardShortcut(.cancelAction)
                Button("保存") { save() }
                    .buttonStyle(.borderedProminent)
                    .disabled(busy || given().isEmpty)
            }
        }
        .padding(22)
        .frame(width: 660, height: 620)
        .task { run([]) }
    }

    private func section(_ platform: String, _ value: StoreIdsReport.Platform) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(Self.titles[platform] ?? platform).font(.headline)
            if !value.configured.isEmpty {
                Text("登録済み　\(value.configured.joined(separator: "、"))").font(.callout).foregroundStyle(.secondary)
            }
            if value.missing.isEmpty {
                Text("このストアで不足しているIDはありません。").font(.callout)
            }
            ForEach(value.missing) { field in
                VStack(alignment: .leading, spacing: 4) {
                    Text(field.title)
                    TextField(field.title, text: binding(platform, field.key), prompt: Text(field.key))
                        .labelsHidden().textFieldStyle(.roundedBorder).autocorrectionDisabled()
                    Text(field.place).font(.caption).foregroundStyle(.secondary)
                }
            }
        }
    }

    private func binding(_ platform: String, _ key: String) -> Binding<String> {
        Binding(get: { answers[platform]?[key] ?? "" },
                set: { answers[platform, default: [:]][key] = $0 })
    }

    private func given() -> [String: [String: String]] {
        var result: [String: [String: String]] = [:]
        for (platform, values) in answers {
            let filled = values.filter { !$0.value.trimmingCharacters(in: .whitespaces).isEmpty }
            if !filled.isEmpty { result[platform] = filled }
        }
        return result
    }

    private func save() {
        guard let data = try? JSONEncoder().encode(given()) else { return }
        run(["--values-json", String(decoding: data, as: UTF8.self)])
    }

    private func run(_ arguments: [String]) {
        guard !busy else { return }
        busy = true
        error = nil
        saved = false
        let script = Bundle.main.resourceURL?
            .appendingPathComponent("StoreGateTools/delivery/storegate.py").path ?? ""
        let folder = workspace.path
        let app = app
        Task {
            defer { busy = false }
            do {
                let data = try await Task.detached { try Self.call(script, folder, ["store-ids", app] + arguments) }.value
                let decoded = try JSONDecoder().decode(StoreIdsResponse.self, from: data)
                if let message = decoded.error {
                    error = message
                    return
                }
                guard let value = decoded.store_ids else {
                    error = "IDの登録状況を読み込めませんでした。"
                    return
                }
                report = value
                if !arguments.isEmpty {
                    answers = [:]
                    saved = true
                    finished()
                }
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
