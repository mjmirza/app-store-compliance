import AppKit
import SwiftUI

struct ReleaseHandoff: Decodable, Sendable {
    var default_phase: String?
    var phases: [String: [HandoffStep]]
    let pending_audits: [String]
    var flight: [String: Flight]?
}

struct HandoffStep: Decodable, Identifiable, Sendable {
    var id: String { "\(code)/\(device ?? "")" }
    let code: String
    let title: String
    let owner: String
    let state: String
    let reason: String
    let resume_when: String
    let device: String?
    let impact: String?
    let category: String?
    let command: [String]?

    var ownerLabel: String {
        ["ai": "AI", "operator": "配信担当", "tester": "テスター", "owner": "本人", "store": "ストア"][owner] ?? ""
    }

    var stateLabel: String {
        ["ready": "着手可", "blocked": "要対応", "waiting": "確認待ち", "complete": "完了"][state] ?? state
    }
}

struct ReleaseReadbacks: Decodable, Sendable {
    var history: [Observation]

    struct Observation: Decodable, Identifiable, Sendable {
        let id: Int
        let kind: String
        let subject: String
        let source: String
        let outcome: String
        let observed_at: String
        let state: String?
        let message: String?
        let version: String?
        let build: String?
        let versionCode: String?

        var title: String {
            switch kind {
            case "device": "端末 · \(subject)"
            case "running_app": "起動中アプリ · \(subject)"
            case "test_store": "ストア · テスト配信"
            default: "ストア · 本番配信"
            }
        }
    }
}

struct ReleaseApprovalPacket: Decodable, Sendable {
    let baseline_at: String?
    let changes: [Change]
    let sections: [Section]

    struct Change: Decodable, Identifiable, Sendable {
        let id: String
        let title: String
        let labels: [String]
        let values: [ValueChange]?

        struct ValueChange: Decodable, Identifiable, Sendable {
            var id: String { label }
            let label: String
            let before: [String]
            let after: [String]
        }
    }

    struct Section: Decodable, Identifiable, Sendable {
        let id: String
        let title: String
        let rows: [Row]

        struct Row: Decodable, Sendable {
            let label: String
            let value: String
        }
    }
}

struct WorkCard<Content: View>: View {
    let title: String
    @ViewBuilder var content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title).font(.headline).accessibilityAddTraits(.isHeader)
            content
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(15)
        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Color.secondary.opacity(0.17)))
    }
}

struct ResumePane: View {
    let steps: [HandoffStep]
    let history: [ReleaseReadbacks.Observation]
    /// 先頭の作業が「次にすること」に出ているときは、見出しと理由を繰り返さない。
    let firstShownAbove: Bool
    let run: ([String]) -> Void

    var body: some View {
        if let first = steps.first {
            task(first, summarized: firstShownAbove)
            if steps.count > 1 {
                DisclosureGroup("残りの作業 \(steps.count - 1)件") {
                    ForEach(steps.dropFirst()) { remaining in
                        task(remaining).padding(.top, 6)
                    }
                }
            }
        }
        if !history.isEmpty {
            DisclosureGroup("ストアや端末を確認した履歴") {
                ForEach(history) { observation in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(observation.title).font(.headline)
                        if let state = observation.state { Text(state) }
                        if let message = observation.message { Text(message) }
                        if let build = observation.build ?? observation.versionCode {
                            Text([observation.version, "ビルド \(build)"].compactMap { $0 }.joined(separator: " · "))
                        }
                        Text("\(observation.source) · \(displayTime(observation.observed_at))")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    .padding(.vertical, 4)
                }
            }
        }
    }

    private func task(_ step: HandoffStep, summarized: Bool = false) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            if !summarized {
                Text([step.title, step.device].compactMap { $0 }.joined(separator: " · ")).font(.headline)
            }
            Text([step.stateLabel, step.ownerLabel].filter { !$0.isEmpty }.joined(separator: " · "))
                .font(.callout).foregroundStyle(.secondary)
            if !summarized { Text(step.reason) }
            if step.state != "complete" {
                if let impact = step.impact { Text(impact).font(.callout) }
                if !summarized { Text(step.resume_when).foregroundStyle(.secondary) }
                if let command = step.command, ["qa", "draft", "review-draft"].contains(command.first ?? ""), step.category == "runnable" {
                    Button(step.title) { run(command) }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

struct ApprovalPacketBody: View {
    let packet: ReleaseApprovalPacket

    var body: some View {
        if let baseline = packet.baseline_at {
            Text("比べる相手: \(displayTime(baseline)) に保存した内容").foregroundStyle(.secondary)
            if packet.changes.isEmpty {
                Text("保存した内容から変更はありません")
            } else {
                ForEach(packet.changes) { change in
                    DisclosureGroup {
                        ForEach(change.values ?? []) { value in
                            VStack(alignment: .leading, spacing: 4) {
                                Text(value.label).font(.headline)
                                Text("変更前: \(value.before.isEmpty ? "未設定" : value.before.joined(separator: "\n"))")
                                Text("変更後: \(value.after.isEmpty ? "未設定" : value.after.joined(separator: "\n"))")
                            }
                            .textSelection(.enabled)
                            .padding(.vertical, 4)
                        }
                    } label: {
                        LabeledContent(change.title, value: change.labels.joined(separator: "、"))
                    }
                    .storeGateCheckID("packet-change-\(change.id)")
                }
            }
        }
        ForEach(packet.sections) { section in
            if section.id == "release" {
                Text(section.title).font(.headline)
                rows(section)
            } else {
                DisclosureGroup(section.title) { rows(section).padding(.top, 8) }
            }
        }
    }

    private func rows(_ section: ReleaseApprovalPacket.Section) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(section.rows.indices, id: \.self) { index in
                let row = section.rows[index]
                VStack(alignment: .leading, spacing: 3) {
                    Text(row.label).font(.callout).foregroundStyle(.secondary)
                    Text(row.value).textSelection(.enabled)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private func displayTime(_ date: String) -> String {
    (try? Date.ISO8601FormatStyle(includingFractionalSeconds: true).parse(date))
        .map { $0.formatted(date: .abbreviated, time: .shortened) } ?? date
}

extension View {
    @ViewBuilder func storeGateCheckID(_ id: String) -> some View {
        #if STOREGATE_UI_CHECK
        accessibilityIdentifier(id)
            .background { DeliveryCheckAnchor(id: id).allowsHitTesting(false) }
        #else
        accessibilityIdentifier(id)
        #endif
    }
}

#if STOREGATE_UI_CHECK
@MainActor
struct DeliveryCheckAnchor: NSViewRepresentable {
    private struct Entry { weak var view: Anchor? }
    private static var entries: [Entry] = []

    /// いま画面に出ている目印だけを返す。表示が移動・使い回しされても取り違えない。
    static var views: [String: NSView] {
        entries.removeAll { $0.view == nil }
        return entries.compactMap(\.view).filter { $0.window != nil }.reduce(into: [:]) { $0[$1.key] = $1 }
    }

    private final class Anchor: NSView {
        var key = ""
    }

    let id: String

    func makeNSView(context: Context) -> NSView {
        let view = Anchor()
        view.key = id
        Self.entries.append(Entry(view: view))
        return view
    }

    func updateNSView(_ nsView: NSView, context: Context) { (nsView as? Anchor)?.key = id }
}
#endif
