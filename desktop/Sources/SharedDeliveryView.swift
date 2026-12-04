import AppKit
import SwiftUI
import UniformTypeIdentifiers

private struct SharedImage: Decodable, Identifiable, Sendable {
    var id: String { "\(locale)/\(slot)/\(order)" }
    let path: String
    let slot: String
    let locale: String
    let order: Int
}

private struct SharedCheck: Decodable, Identifiable, Sendable {
    var id: String { name }
    let name: String
    let state: String
    let message: String
    let storefronts: [SharedStorefront]?
    let findingCounts: SharedFindingCounts?
    let category: String?
    let findings: [SharedSourceFinding]?
    let audit_complete: Bool?

    enum CodingKeys: String, CodingKey {
        case name, state, message, storefronts, category, findings, audit_complete
        case findingCounts = "finding_counts"
    }

    var symbol: String {
        switch state {
        case "pass": "checkmark.circle"
        case "blocked": "exclamationmark.triangle"
        case "not_checked": "questionmark.circle"
        case "stale": "arrow.trianglehead.clockwise"
        default: "circle"
        }
    }
}

private struct SharedSourceFinding: Decodable, Sendable {
    let id: String?
    let title: String?
    let severity: String
    let finding_key: String?
    let review_stale: Bool?
    let resolution: Decision?
    let confirmed_issue: Decision?

    struct Decision: Decodable, Sendable {
        let note: String?
        let evidence: String?
        let packaged_manifest: String?
    }
}

private struct StoreCondition: Decodable, Identifiable, Sendable {
    var id: String { key }
    let key: String
    let title: String
    let value: Value?
    let source: URL?
    let observed_at: String?
    let unavailable_since: String?
    let fields: [String: Entry]?

    struct Entry: Decodable, Sendable {
        let value: Value
        let source: URL
        let observed_at: String
        let unavailable_since: String?
    }

    struct Value: Decodable, Sendable {
        let text: String

        init(from decoder: Decoder) throws {
            let data = try decoder.singleValueContainer()
            if let count = try? data.decode(Int.self) { text = String(count) }
            else if let regions = try? data.decode([String].self) { text = regions.isEmpty ? "設定なし" : regions.joined(separator: "、") }
            else {
                let code = try data.decode(String.self)
                text = ["ready": "利用可", "active": "有効", "unknown": "未取得", "sign_in": "サインインが必要",
                        "restricted": "利用制限あり", "identity": "本人確認が必要", "action_required": "対応が必要",
                        "granted": "付与済み", "not_required": "申請不要を確認済み", "application_available": "申請可・未付与", "closed_test_required": "クローズドテストが必要",
                        "pending": "未完了", "draft": "下書き", "complete": "完了", "not_applicable": "該当なし"][code] ?? code
            }
        }
    }
}

private struct SharedFindingCounts: Decodable, Sendable {
    let unresolved: [String: Int]
    let resolved: Int

    var summary: String {
        let critical = unresolved["critical", default: 0]
        let high = unresolved["high", default: 0]
        let medium = unresolved["medium", default: 0]
        return "未対応の指摘 重大 \(critical)件・高 \(high)件・中 \(medium)件"
    }
}

private struct SharedStorefront: Decodable, Identifiable, Sendable {
    var id: String { region }
    let region: String
    let version: String?
    let url: URL?
    let matches: Bool
}

private struct SharedOperation: Decodable, Identifiable, Sendable {
    var id: String { "\(action)/\(time)" }
    let action: String
    let state: String
    let time: String
    let remoteState: String?

    var title: String {
        ["store-status": "ストアの状況取得", "submit": "審査送信", "publish": "本番公開",
         "upload-build": "ビルドのアップロード", "play-edit": "Google Playのテスト配信の編集"][action] ?? action
    }

    var status: String {
        remoteState ?? ["running": "実行中", "unknown": "結果未確定",
                        "requested": "依頼済み", "received": "ストアで受け付けを確認",
                        "verified": "保存内容を確認済み", "rejected": "拒否",
                        "validated": "内容をチェック済み"][state] ?? state
    }
}

private struct SharedRelease: Decodable, Identifiable, Sendable {
    let id: String
    let app: String
    let platform: String
    let version: String
    let build: String
    let track: String?
    let regions: [String]?
    let next: String?
    let phase: String?
    var checks: [SharedCheck]?
    let images: [SharedImage]?
    let console: URL?
    var operations: [SharedOperation]?
    var testing: SharedTesting?
    var workflow: ReleaseHandoff?
    var readbacks: ReleaseReadbacks?
    let intake: ReleaseIntake?
    var start_checks: [SharedPreflight.Check]?
    var store_conditions: [StoreCondition]?

    var platformTitle: String {
        switch platform {
        case "ios": "iPhone・iPad"
        case "android": track.map { "Google Play · \(["production": "本番", "internal": "内部テスト", "alpha": "クローズドテスト", "beta": "オープンテスト"][$0] ?? $0)" } ?? "Google Play"
        default: "Mac App Store"
        }
    }

    var publicationRegions: [String] { track == "production" ? regions ?? [] : [] }
}

private struct SharedResponse: Decodable, Sendable {
    let releases: [SharedRelease]?
    let legacy: [SharedRelease]?
    let error: String?
    let message: String?
    let confirmation: String?
    let state: String?
    let changed_inputs: [String]?
    let migrationError: String?
    let checks: [SharedCheck]?
    let testing: SharedTesting?
    let preflight: SharedPreflight?
    let environment: [SharedPreflight.Check]?
    let intake: ReleaseIntake?
    let resume: Resumed?
    let approval_packet: ReleaseApprovalPacket?
    let test_workflow: [HandoffStep]?

    struct Resumed: Decodable, Sendable {
        let id: String
        let workflow: ReleaseHandoff?
        let readbacks: ReleaseReadbacks?
        let checks: [SharedCheck]?
        let local_issue: String?
        let message: String?
        let progress: [Progress]?
        let environment: [SharedPreflight.Check]?
        let store_conditions: [StoreCondition]?
        let testing: SharedTesting?
        let operations: [SharedOperation]?
        struct Progress: Decodable, Sendable {
            let message: String?
        }
    }
}

private struct SharedPreflight: Decodable, Sendable {
    struct Check: Decodable, Identifiable, Sendable {
        var id: String { name }
        let name: String
        let title: String
        let state: String
        let message: String
        let outcome: String?
        let observed_at: String?

        var status: String {
            switch outcome {
            case "reference_present", "credential_present": return "設定あり"
            case "reference_missing": return "認証の設定なし"
            case "credential_unavailable": return "このMacで未設定"
            case "sign_in_required": return "認証の更新が必要"
            case "none": return "端末なし"
            case "disconnected": return "未接続"
            case "unreadable": return "読み取り不可"
            case "simulator": return "シミュレータのみ"
            case "available": return "実機あり"
            case "na": return "該当なし"
            default: break
            }
            return switch state {
            case "pass": "確認済み"
            case "blocked": "要対応"
            case "stale": "再確認"
            default: "未確認"
            }
        }
    }

    let app: String
    let bundle: String
    let version: String
    let build: String
    let track: String
    let console: URL
    let checks: [Check]
    let store_conditions: [StoreCondition]?
}

@MainActor
struct SharedDeliveryView: View {
    let workspace: URL
    @ObservedObject var delivery: DeliveryStore
    @Binding var startAdding: Bool
    let openMac: (DeliveryProject.ID?) -> Void
    let newMacProject: () -> Void
    let openOnboarding: () -> Void
    let openSample: () -> Void
    @State private var showDetails = false
    @State private var showFullReason = false
    @State private var testEntry: TestEntryTarget?
    @State private var releases: [SharedRelease] = []
    @State private var selectedID: String?
    @State private var busy = false
    @State private var listed = false
    @State private var message: String?
    @State private var pending: Approval?
    @State private var showEvidence = false
    @State private var evidenceCheck = "account"
    @State private var evidenceNote = ""
    @State private var preflightID: String?
    @State private var preflightReport: SharedPreflight?
    @State private var showPreflight = false
    @State private var preflightError: String?
    @State private var selectedPhase: String?
    @State private var deviceRead: DeviceRead?
    @State private var deviceAlias = ""
    @State private var deviceIdentifier = ""
    @State private var deviceMode = "connected"
    @State private var appVersion = ""
    @State private var appBuild = ""
    @State private var appEvidence = ""
    @State private var findingReview: FindingReview?
    @State private var findingOutcome = "not_applicable"
    @State private var findingReason = ""
    @State private var findingEvidence = ""

    private struct FindingReview: Identifiable {
        let id: String
        let release: String
        let title: String
    }
    @State private var editingIntake: IntakePresentation?
    @State private var intakeError: String?
    @State private var packetID: String?
    @State private var packetAction = "submit"
    @State private var packetReport: ReleaseApprovalPacket?
    @State private var packetError: String?
    @State private var showPacket = false
    @State private var showStartGuide = false
    @State private var storeIdsApp: StoreIdsTarget?

    private struct TestEntryTarget: Identifiable {
        var id: String { "\(release)/\(stage.rawValue)/\(device ?? "")" }
        let release: String
        let stage: TestStage
        let device: String?
    }

    private struct StoreIdsTarget: Identifiable {
        let id: String
    }

    private struct IntakePresentation: Identifiable {
        var id: String { intake.id }
        let intake: ReleaseIntake
        let scope: String
        let platform: String
    }

    private struct DeviceRead: Identifiable {
        let id: String
        let phase: String
    }

    private struct Approval: Identifiable {
        var id: String { digest }
        let arguments: [String]
        let digest: String
        let text: String
    }

    var body: some View {
        HSplitView {
            VStack(alignment: .leading, spacing: 12) {
                Text("配信案件").font(.title2.bold()).accessibilityAddTraits(.isHeader)
                // 空のときは、右側の主ボタン1つにする。
                if !releases.isEmpty || !delivery.workspace.projects.isEmpty {
                    Button("アプリを追加", systemImage: "plus") { showStartGuide = true }
                        .disabled(busy)
                }
                if delivery.loadProblem != nil || delivery.saveProblem != nil {
                    Button("保存の問題を確認…", systemImage: "exclamationmark.triangle") { openMac(nil) }
                }
                List(selection: $selectedID) {
                    ForEach(releases) { release in
                        Button {
                            selectedID = release.id
                        } label: {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(release.app).font(.headline)
                                Text("\(release.platformTitle) · \(release.version) (\(release.build))")
                                    .font(.caption).foregroundStyle(.secondary)
                                if let workflow = release.workflow, let phase = workflow.default_phase,
                                   let flight = workflow.flight?[phase] {
                                    Label(flight.label, systemImage: flight.symbol)
                                        .font(.caption).foregroundStyle(.secondary)
                                }
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .tag(release.id)
                        .storeGateCheckID("release-\(release.id)")
                    }
                    ForEach(delivery.workspace.projects) { project in
                        Button { openMac(project.id) } label: {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(project.name).font(.headline)
                                Text(["Mac App Store", project.scope.version].filter { !$0.isEmpty }.joined(separator: " · "))
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                    }
                }
                .accessibilityLabel("配信するアプリとバージョン")
                Menu("その他", systemImage: "ellipsis.circle") {
                    Button("一覧を更新") { perform(["list"]) }
                    Button("すべてのアプリの自動チェックをやり直す") { perform(["prepare"]) }
                    Divider()
                    Button("アプリの設定ファイル（JSON）を読み込む…") { importFile(command: "register") }
                    Button("バージョンの設定ファイル（JSON）を読み込む…") { importFile(command: "release") }
                    Button("Mac専用の手順で追加…", action: newMacProject)
                    Divider()
                    Button("はじめての使い方を見返す", action: openOnboarding)
                    Button("サンプルで試す", action: openSample)
                    if let skill = Bundle.main.resourceURL?.appendingPathComponent("skills/storegate-review/SKILL.md") {
                        Button("審査判定スキルをFinderで表示") { NSWorkspace.shared.activateFileViewerSelecting([skill]) }
                    }
                }
                .fixedSize()
                .disabled(busy)
            }
            .padding(16)
            .frame(minWidth: 250, idealWidth: 290)

            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    if busy { ProgressView().controlSize(.small).accessibilityLabel("確認中") }
                    if let message { Text(message).font(.callout).textSelection(.enabled) }
                    if let release = releases.first(where: { $0.id == selectedID }) {
                        details(release)
                    } else if !listed {
                        EmptyView()
                    } else if releases.isEmpty && delivery.workspace.projects.isEmpty {
                        Text("配信するアプリを追加しましょう").font(.title2.bold())
                        Text("いくつかの質問に答えると、次にすることが分かります。ストアには何も送りません。")
                            .foregroundStyle(.secondary)
                        Button("アプリを追加", systemImage: "plus") { showStartGuide = true }
                            .buttonStyle(.borderedProminent).controlSize(.large).disabled(busy)
                    } else {
                        Text("左の一覧からアプリを選んでください").foregroundStyle(.secondary)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(24)
            }
            .frame(minWidth: 485, maxWidth: .infinity, maxHeight: .infinity)
        }
        .task { perform(["list"]) }
        .onChange(of: startAdding, initial: true) { _, start in
            if start { showStartGuide = true; startAdding = false }
        }
        .sheet(isPresented: $showStartGuide) {
            StartGuidePane(workspace: workspace) { perform(["list"]) }
        }
        .sheet(item: $storeIdsApp) { target in
            StoreIdsPane(workspace: workspace, app: target.id) { perform(["list"]) }
        }
        .onChange(of: selectedID) { _, _ in selectedPhase = nil; showDetails = false; showFullReason = false }
        .sheet(item: $testEntry) { target in
            if let release = releases.first(where: { $0.id == target.release }), let testing = release.testing {
                TestEntrySheet(
                    releaseID: release.id,
                    scope: "\(release.app) \(release.version)（ビルド \(release.build)） · \(testing.channelTitle)",
                    stage: target.stage, entry: nil, device: target.device, installedDevices: testing.installedDevices,
                    isTestFlight: testing.channel == "TestFlight", invite: testing.invite, busy: busy, save: perform
                )
            }
        }
        .sheet(item: $pending) { item in
            VStack(alignment: .leading, spacing: 12) {
                Text(item.arguments[0] == "submit" ? "審査送信の内容を確認" : "本番公開の内容を確認").font(.title2.bold())
                ScrollView { Text(item.text).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
                HStack {
                    Spacer()
                    Button("戻る", role: .cancel) { pending = nil }
                    Button("承認を保存") {
                        pending = nil
                        perform(item.arguments + ["--save-approval", item.digest])
                    }
                    Button("この内容で実行") {
                        pending = nil
                        perform(item.arguments + ["--approve", item.digest])
                    }.buttonStyle(.borderedProminent)
                }
            }
            .padding(22)
            .frame(width: 690, height: 520)
        }
        .sheet(isPresented: $showEvidence) {
            let regions = releases.first(where: { $0.id == selectedID })?.publicationRegions ?? []
            VStack(alignment: .leading, spacing: 14) {
                Text("このバージョンの確認結果を記録").font(.title2.bold())
                Picker("確認項目", selection: $evidenceCheck) {
                    Text("アカウント・権限").tag("account")
                    Text("申告の準備").tag("declaration_plan")
                    Text("実機での確認").tag("device")
                    Text("担当者による申告").tag("declarations")
                    Text("提出前チェックリスト").tag("checklist")
                    Text("ストアに保存した内容").tag("storefront")
                    if !regions.isEmpty { Text("公開後の入手確認").tag("publication") }
                }
                if evidenceCheck == "publication" {
                    Text("このバージョンを入手できることを各地域で確認し、確認したURLや端末での結果を記録してください。")
                        .foregroundStyle(.secondary)
                    Text(regions.joined(separator: "、"))
                }
                TextField("確認した内容と根拠", text: $evidenceNote, axis: .vertical)
                    .lineLimit(3...5)
                HStack {
                    Spacer()
                    Button("キャンセル", role: .cancel) { showEvidence = false }.keyboardShortcut(.cancelAction)
                    Button("確認済みとして保存") {
                        guard let selectedID else { return }
                        let scope = evidenceCheck == "publication" ? regions.flatMap { ["--region", $0] } : []
                        perform(["attest", selectedID, evidenceCheck, "--note=\(evidenceNote)"] + scope)
                        showEvidence = false
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(evidenceNote.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
            .padding(22)
            .frame(width: 460)
        }
        .sheet(item: $editingIntake) { item in
            ReleaseIntakePane(intake: item.intake, scope: item.scope, platform: item.platform, busy: busy, error: intakeError,
                              close: { editingIntake = nil }) { answers in
                guard let data = try? JSONEncoder().encode(answers) else { return }
                perform(["intake", item.id, "--revision", item.intake.revision, "--answers-json", String(decoding: data, as: UTF8.self)])
            }
        }
        .sheet(isPresented: $showPreflight) {
            VStack(alignment: .leading, spacing: 14) {
                Text("始める前の確認").font(.title2.bold())
                if let preflightReport {
                    Text("\(preflightReport.app) · \(preflightReport.version)（ビルド \(preflightReport.build)）")
                    Text("\(preflightReport.bundle) · \(preflightReport.track)").foregroundStyle(.secondary)
                    ScrollView {
                        VStack(alignment: .leading, spacing: 14) {
                            if let conditions = preflightReport.store_conditions { storeConditions(conditions) }
                            ForEach(preflightReport.checks) { check in
                                VStack(alignment: .leading, spacing: 4) {
                                    LabeledContent(check.title, value: check.status).font(.headline)
                                    Text(check.message).textSelection(.enabled)
                                    if let date = check.observed_at { Text("確認した日時 \(date)").font(.caption).foregroundStyle(.secondary) }
                                }
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .storeGateCheckID("preflight-content")
                }
                if busy { ProgressView().controlSize(.small).accessibilityLabel("確認中") }
                if let error = preflightError { Text(error).foregroundStyle(.red) }
                HStack {
                    if let preflightID, let preflightReport {
                        Link("公式画面を開く", destination: preflightReport.console)
                        Button("ストアに接続して確認（読み取りのみ）") { perform(["preflight", preflightID, "--store"]) }
                            .disabled(busy)
                    }
                    Spacer()
                    Button("閉じる") { showPreflight = false }.keyboardShortcut(.cancelAction)
                        .storeGateCheckID("release-sheet-close")
                }
            }
            .padding(22)
            .frame(width: 590, height: 520)
        }
        .sheet(item: $deviceRead) { item in
            VStack(alignment: .leading, spacing: 12) {
                Text("端末に入っているバージョンを確認").font(.title2.bold())
                Picker("確認元", selection: $deviceMode) {
                    Text("接続端末から読み取る").tag("connected")
                    Text("アプリ内表示を記録").tag("running_app")
                }
                TextField("記録に使う端末名", text: $deviceAlias)
                if deviceMode == "connected" {
                    TextField("adbまたはdevicectlの端末ID", text: $deviceIdentifier)
                } else {
                    TextField("アプリで表示されたバージョン", text: $appVersion)
                    TextField("アプリで表示されたビルド", text: $appBuild)
                    TextField("確認したアプリ内の画面", text: $appEvidence)
                }
                HStack {
                    Spacer()
                    Button("キャンセル", role: .cancel) { deviceRead = nil }.keyboardShortcut(.cancelAction)
                    Button(deviceMode == "connected" ? "読み取って保存" : "表示を記録") {
                        deviceRead = nil
                        if deviceMode == "connected" {
                            perform(["resume", item.id, "--phase", item.phase,
                                     "--device=\(deviceAlias)", "--device-id=\(deviceIdentifier)"])
                        } else {
                            perform(["record-readback", item.id, "running_app", "--device=\(deviceAlias)",
                                     "--version=\(appVersion)", "--build=\(appBuild)", "--note=\(appEvidence)"])
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(([deviceAlias] + (deviceMode == "connected" ? [deviceIdentifier] : [appVersion, appBuild, appEvidence]))
                        .contains { $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty })
                }
            }
            .padding(22)
            .frame(width: 490)
        }
        .sheet(item: $findingReview) { item in
            VStack(alignment: .leading, spacing: 12) {
                Text("指摘の確認結果を記録").font(.title2.bold())
                Text(item.title).textSelection(.enabled)
                Picker("判断", selection: $findingOutcome) {
                    Text("判断を選択").tag("")
                    Text("このビルドには当てはまらない").tag("not_applicable")
                    Text("このビルドで直っていることを確認した").tag("verified_fixed")
                    Text("問題を確認").tag("confirmed_issue")
                }
                TextField("判断理由", text: $findingReason, axis: .vertical).lineLimit(2...4)
                TextField("根拠を確認できる場所（ファイルやURL）", text: $findingEvidence)
                HStack {
                    Spacer()
                    Button("キャンセル", role: .cancel) { findingReview = nil }.keyboardShortcut(.cancelAction)
                    Button("記録") {
                        findingReview = nil
                        perform(["review-finding", item.release, item.id, "--outcome", findingOutcome,
                                 "--note=\(findingReason)", "--evidence=\(findingEvidence)"])
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled([findingOutcome, findingReason, findingEvidence].contains { $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty })
                }
            }
            .padding(22)
            .frame(width: 530)
        }
        .sheet(isPresented: $showPacket) {
            VStack(alignment: .leading, spacing: 14) {
                Text("本番の確認票").font(.title2.bold())
                Picker("確認する操作", selection: $packetAction) {
                    Text("審査送信").tag("submit")
                    Text("本番公開").tag("publish")
                }
                .pickerStyle(.segmented)
                .disabled(busy)
                .onChange(of: packetAction) { _, _ in
                    packetReport = nil
                    loadPacket()
                }
                if let packetReport {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 12) { ApprovalPacketBody(packet: packetReport) }
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .storeGateCheckID("packet-content")
                }
                if let packetError { Text(packetError).foregroundStyle(.red) }
                if busy { ProgressView().controlSize(.small).accessibilityLabel("確認票を作成中") }
                HStack {
                    Button("次回と比べるために今の内容を保存") { loadPacket(baseline: true) }
                        .disabled(busy || packetReport == nil)
                        .storeGateCheckID("packet-baseline")
                    Spacer()
                    Button("閉じる") { showPacket = false }.keyboardShortcut(.cancelAction).storeGateCheckID("release-sheet-close")
                }
            }
            .padding(22)
            .frame(width: 650, height: 560)
        }
    }

    @ViewBuilder private func details(_ release: SharedRelease) -> some View {
        Text(release.app).font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
            .storeGateCheckID("release-detail-\(release.id)")
        Text("\(release.platformTitle)　\(release.version)（ビルド \(release.build)）")
            .foregroundStyle(.secondary)
        let phase = release.workflow.flatMap { selectedPhase ?? $0.default_phase }
        let steps = phase.flatMap { release.workflow?.phases[$0] } ?? []
        if let workflow = release.workflow, let phase {
            if workflow.phases.count > 1 {
                Picker("工程", selection: Binding(get: { phase }, set: { selectedPhase = $0 })) {
                    Text("テスト配信").tag("test")
                    Text("本番配信").tag("production")
                }
                .pickerStyle(.segmented)
            }
            if let flight = workflow.flight?[phase] {
                LaunchTowerView(flight: flight, key: "\(release.id)#\(phase)", workspace: workspace)
                    .id("\(release.id)#\(phase)")
            }
        }
        nextAction(release, phase: phase, step: steps.first)
        DisclosureGroup("詳細と操作", isExpanded: $showDetails) {
            VStack(alignment: .leading, spacing: 18) {
                moreDetails(release, phase: phase, steps: steps)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.top, 12)
        }
        .storeGateCheckID("release-details")
    }

    /// The one thing to do now. Everything else lives under 詳細と操作.
    @ViewBuilder private func nextAction(_ release: SharedRelease, phase: String?, step: HandoffStep?) -> some View {
        WorkCard(title: "次にすること") {
            if let intake = release.intake, intake.saved_at == nil {
                Text("最初の質問に答える").font(.title3.bold())
                Button("質問に答える…") { openIntake(intake, release: release) }
                    .buttonStyle(.borderedProminent).controlSize(.large)
                    .storeGateCheckID("intake-edit")
            } else if let step {
                Text([stepTitle(step), step.device].compactMap { $0 }.joined(separator: " · ")).font(.title3.bold())
                Text(step.reason).foregroundStyle(.secondary).textSelection(.enabled)
                    .lineLimit(showFullReason ? nil : 3)
                if step.reason.count > 120 || step.reason.split(separator: "\n").count > 3 {
                    Button(showFullReason ? "短く表示" : "全文を表示") { showFullReason.toggle() }
                        .buttonStyle(.link)
                }
                if step.state != "complete" {
                    Text("やること: \(step.resume_when)").textSelection(.enabled)
                    primaryButton(release, phase: phase, step: step)
                }
            } else {
                Text(release.next ?? "").font(.title3.bold())
            }
        }
        .disabled(busy)
    }

    private func stepTitle(_ step: HandoffStep) -> String {
        ["source", "metadata", "artifact", "storefront"].contains(step.code) ? checkTitle(step.code) : step.title
    }

    /// 理由コードごとに、その場で進められる操作を1つ出す。
    @ViewBuilder private func primaryButton(_ release: SharedRelease, phase: String?, step: HandoffStep) -> some View {
        let command = step.command ?? []
        let runLabel = ["qa": "登録したテストを実行", "draft": "下書きを作成・保存", "review-draft": "審査の下書きを用意",
                        "upload-build": "ビルドをアップロード"][command.first ?? ""]
        Group {
            if step.category == "runnable", let runLabel {
                Button(runLabel) { perform(command) }
            } else if command.first == "resume", command.contains("--store") {
                Button("ストアの状態を確認") { perform(command) }
            } else if command.first == "approval-packet" {
                Button("内容を確認…") { openPacket(release, action: command.last ?? "submit") }
            } else if ["source", "metadata", "screenshots", "artifact", "build_preflight", "conditions", "local_audits"].contains(step.code) {
                Button("自動チェックを実行") { perform(["prepare", release.id]) }
                    .storeGateCheckID("resume-run")
            } else if ["account", "device", "declarations", "checklist", "storefront"].contains(step.code) {
                Button("確認結果を記録…") { openEvidence(step.code) }
            } else if step.code == "publication", !release.publicationRegions.isEmpty {
                Button("確認結果を記録…") { openEvidence("publication") }
            } else if phase == "test", let stage = TestStage(rawValue: step.code), stage != .distribution, release.testing != nil {
                Button("結果を記録…") { testEntry = TestEntryTarget(release: release.id, stage: stage, device: step.device) }
                    .storeGateCheckID("next-record")
            } else if let phase, ["device_identity", "device_mismatch", "running_app_mismatch"].contains(step.code), release.platform != "macos" {
                Button("端末のバージョンを確認…") {
                    openDeviceRead(release, phase: phase, device: step.device ?? "",
                                   mode: step.code == "running_app_mismatch" ? "running_app" : "connected")
                }
            } else if let intake = release.intake,
                      ["intake_production", "test_audience", "store_declarations", "child_law_attestation"].contains(step.code) {
                Button("質問の回答を編集…") { openIntake(intake, release: release) }
            } else if ["account_setup", "authentication", "connected_devices"].contains(step.code) {
                Button("始める前の確認…") { openPreflight(release) }
            } else if let console = release.console,
                      ["distribution", "test_approval", "registration", "production_access", "review_feedback", "store_connection",
                       "store_build", "store_state", "conditions_draft", "play_review_save", "play_edit_reconcile"].contains(step.code) {
                Link("ストアの公式画面を開く", destination: console)
            } else {
                Button("詳細と操作を開く") { showDetails = true }
            }
        }
        .buttonStyle(.borderedProminent)
        .controlSize(.large)
    }

    private func openPreflight(_ release: SharedRelease) {
        preflightID = release.id
        preflightReport = nil
        showPreflight = true
        perform(["preflight", release.id])
    }

    private func openDeviceRead(_ release: SharedRelease, phase: String, device: String = "", mode: String = "connected") {
        deviceAlias = device
        deviceIdentifier = ""
        deviceMode = mode
        appVersion = ""
        appBuild = ""
        appEvidence = ""
        deviceRead = DeviceRead(id: release.id, phase: phase)
    }

    private func openEvidence(_ check: String) {
        evidenceCheck = check
        evidenceNote = ""
        showEvidence = true
    }

    private func openPacket(_ release: SharedRelease, action: String) {
        packetID = release.id
        packetAction = action
        packetReport = nil
        showPacket = true
        loadPacket()
    }

    @ViewBuilder private func moreDetails(_ release: SharedRelease, phase: String?, steps: [HandoffStep]) -> some View {
        detailSection("作業の一覧") {
            ResumePane(steps: steps, history: release.readbacks?.history ?? [],
                       firstShownAbove: release.intake.map { $0.saved_at != nil } ?? true) { arguments in
                perform(arguments)
            }
            .disabled(busy)
            if let phase {
                Button("自動でできる作業をまとめて実行") { perform(["resume", release.id, "--phase", phase, "--run"]) }
                    .disabled(busy)
                Text("未実施のチェックと、登録済みのテストを順に実行します。ストアには何も送りません。")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        if let testing = release.testing, phase != "production" {
            Divider()
            TestingPane(testing: testing, releaseID: release.id, app: release.app, version: release.version,
                        build: release.build, busy: busy, save: perform)
                .id(release.id)
        }
        Divider()
        detailSection("ストアと端末の状態") {
            HStack {
                if let phase {
                    Button("ストアの状態を確認") { perform(["resume", release.id, "--phase", phase, "--store"]) }
                    if release.platform != "macos" {
                        Button("端末のバージョンを確認…") { openDeviceRead(release, phase: phase) }
                    }
                }
                if let console = release.console { Link("公式画面を開く", destination: console) }
            }
            .disabled(busy)
        }
        Divider()
        detailSection("ビルドと提出") {
            HStack {
                Button("アプリをビルド") { perform(["build", release.id]) }
                if release.track == "production" {
                    Button("本番の確認票…") { openPacket(release, action: "submit") }
                        .storeGateCheckID("approval-packet")
                }
                releaseMenu(release)
            }
            .disabled(busy)
            if let operations = release.operations, !operations.isEmpty {
                DisclosureGroup("ストア操作の履歴") {
                    ForEach(operations) { item in
                        LabeledContent(item.title, value: item.status)
                    }
                }
            }
        }
        Divider()
        detailSection("登録内容") {
            HStack {
                if let intake = release.intake, intake.saved_at != nil {
                    Button("最初の質問の回答を編集…") { openIntake(intake, release: release) }
                        .storeGateCheckID("intake-edit")
                }
                Button("ストア側のIDを登録…") {
                    if let app = release.id.split(separator: "/").first { storeIdsApp = StoreIdsTarget(id: String(app)) }
                }
            }
            .disabled(busy)
            if release.intake?.saved_at != nil && release.intake?.needsReview == true {
                Text("登録した設定が変わっています。回答を見直してください。")
                    .font(.callout).foregroundStyle(.secondary)
            }
        }
        Divider()
        detailSection("チェック結果") {
            HStack {
                Button("自動チェックをやり直す") { perform(["prepare", release.id]) }
                Button("確認結果を記録…") { openEvidence("account") }
                Button("始める前の確認…") { openPreflight(release) }
                    .storeGateCheckID("preflight-open")
            }
            .disabled(busy)
            let earlyChecks = (release.start_checks ?? []).filter {
                $0.state == "blocked" || $0.state == "not_checked" ||
                    ($0.name == "authentication" && $0.outcome != "credential_present")
            }
            if !earlyChecks.isEmpty {
                DisclosureGroup("始める前に対応する項目 \(earlyChecks.count)件") {
                    ForEach(earlyChecks) { check in
                        LabeledContent(check.title, value: check.status).padding(.vertical, 3)
                    }
                }
            }
            checkResults(release)
        }
        if let images = release.images, !images.isEmpty {
            Divider()
            detailSection("掲載画像") {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 110), spacing: 12)], spacing: 12) {
                    ForEach(images) { item in
                        VStack {
                            if let image = NSImage(contentsOfFile: item.path) {
                                Image(nsImage: image).resizable().scaledToFit().frame(height: 106)
                                    .accessibilityLabel("\(item.locale) \(item.slot) \(item.order)枚目")
                            }
                            Text("\(item.locale) · \(item.slot) · \(item.order)").font(.caption)
                        }
                    }
                }
            }
        }
    }

    private func detailSection(_ title: String, @ViewBuilder content: () -> some View) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(.headline).accessibilityAddTraits(.isHeader)
            content()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func releaseMenu(_ release: SharedRelease) -> some View {
        Menu("その他の操作") {
            Section("テストと素材") {
                Button("登録した実機テストを実行") { perform(["qa", release.id]) }
                Button("CIのテスト結果を読み込む…") { importFile(command: "import-qa", releaseID: release.id) }
                Button("スクリーンショットを撮り直す") { perform(["capture", release.id]) }
            }
            Section("ストアに保存する") {
                Button("紹介文と画像の下書きを保存") { perform(["draft", release.id]) }
                Button("提出するビルドをアップロード") { perform(["upload-build", release.id]) }
                Button("審査の下書きを用意") { perform(["review-draft", release.id]) }
            }
            Section("審査と公開") {
                Button("審査に送る内容を表示…") { perform(["submit", release.id]) }
                Button("公開する内容を表示…") { perform(["publish", release.id]) }
                if (release.operations ?? []).contains(where: { $0.action == "authorization-submit" && $0.state == "approved" }) {
                    Button("保存した承認で審査に送る") { perform(["submit", release.id, "--use-approval"]) }
                }
                if (release.operations ?? []).contains(where: { $0.action == "authorization-publish" && $0.state == "approved" }) {
                    Button("保存した承認で公開する") { perform(["publish", release.id, "--use-approval"]) }
                }
                Button("審査と公開の状況を取得") { perform(["store-status", release.id]) }
                if release.platform != "android" {
                    Button("App Storeで公開されたか確認") { perform(["verify-publication", release.id]) }
                        .disabled(release.publicationRegions.isEmpty)
                }
            }
        }
        .fixedSize()
    }

    @ViewBuilder private func checkResults(_ release: SharedRelease) -> some View {
        let checks = release.checks ?? []
        // 結果や指摘があるものを先に出し、まだ確かめていないものは件数にまとめる。
        let untouched = checks.filter { !["pass", "blocked", "stale"].contains($0.state) && ($0.findings ?? []).isEmpty }
        ForEach(checks.filter { check in !untouched.contains { $0.name == check.name } }) { check in
            checkRow(check, release: release)
        }
        if !untouched.isEmpty {
            DisclosureGroup("未確認の項目 \(untouched.count)件") {
                ForEach(untouched) { check in checkRow(check, release: release) }
            }
        }
    }

    private func checkRow(_ check: SharedCheck, release: SharedRelease) -> some View {
            DisclosureGroup {
                Text(check.message).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                ForEach(Array((check.findings ?? []).enumerated()), id: \.offset) { _, finding in
                    if let title = finding.title, let key = finding.finding_key {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(title).textSelection(.enabled)
                            if finding.review_stale == true { Text("ビルドまたは確認条件が変わりました").font(.caption) }
                            if let decision = finding.resolution ?? finding.confirmed_issue {
                                Text([decision.note, decision.evidence, decision.packaged_manifest].compactMap { $0 }.joined(separator: "\n"))
                                    .font(.caption).textSelection(.enabled)
                            }
                            if check.audit_complete == true && release.checks?.contains(where: { $0.name == "artifact" && $0.state == "pass" }) == true {
                                Button("この指摘を確認…") {
                                    findingOutcome = ""
                                    findingReason = ""
                                    findingEvidence = ""
                                    findingReview = FindingReview(id: key, release: release.id, title: title)
                                }
                            }
                        }.padding(.vertical, 3)
                    }
                }
                ForEach(check.storefronts ?? []) { storefront in
                    if let url = storefront.url, let version = storefront.version {
                        Link(destination: url) {
                            Label("\(storefront.region) · \(version)",
                                  systemImage: storefront.matches ? "checkmark.circle" : "exclamationmark.triangle")
                        }
                    } else {
                        Text("\(storefront.region) · 公開情報を取得できません")
                    }
                }
            } label: {
                VStack(alignment: .leading, spacing: 3) {
                    let category = ["additional_qa": " · 追加のテスト", "unverified_risk": " · 未確認のリスク",
                                    "observed_failure": " · 確認済みの問題"][check.category ?? ""] ?? ""
                    Label(checkTitle(check.name) + category, systemImage: check.symbol)
                    if let counts = check.findingCounts {
                        Text(counts.summary).font(.caption).foregroundStyle(.secondary)
                        if counts.resolved > 0 {
                            Text("確認済みの指摘 \(counts.resolved)件")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
            }
    }

    private func storeConditions(_ conditions: [StoreCondition]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("ストアで取得した条件").font(.headline)
            ForEach(conditions) { condition in
                if let fields = condition.fields {
                    Text(condition.title).font(.subheadline.bold())
                    ForEach(fields.keys.sorted(), id: \.self) { key in
                        if let entry = fields[key] {
                            conditionRow(key, entry.value.text, entry.source, entry.observed_at, entry.unavailable_since)
                        }
                    }
                } else {
                    conditionRow(condition.title, condition.value?.text ?? "未取得", condition.source,
                                 condition.observed_at, condition.unavailable_since)
                }
            }
        }
        .storeGateCheckID("store-conditions")
    }

    private func conditionRow(_ title: String, _ value: String, _ source: URL?, _ date: String?, _ unavailable: String?) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            LabeledContent(title, value: value)
            if let source, let date { Link("確認元 · \(date)", destination: source).font(.caption) }
            if let unavailable { Text("再取得できなかった日時 \(unavailable)").font(.caption) }
        }
    }

    private func checkTitle(_ name: String) -> String {
        [
            "conditions": "配信条件", "screenshots": "掲載画像", "artifact": "署名済みのビルド",
            "build_preflight": "配布設定", "source": "ソースコードのチェック", "metadata": "ストアの紹介文",
            "account": "アカウントと権限", "device": "対象版の実機確認", "declarations": "申告",
            "checklist": "提出前チェックリスト", "storefront": "ストアに保存した内容",
            "qa": "登録したテスト", "test_regressions": "実機テストで見つかった重大な問題",
            "account_setup": "ストアの認証・契約", "store_declarations": "ストアの未確定申告",
            "child_law_attestation": "児童関連法令の準拠保証", "production_access": "Google Playの製品版アクセス", "publication": "公開確認"
        ][name] ?? name
    }

    private func importFile(command: String, releaseID: String? = nil) {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.json]
        panel.begin { response in
            if response == .OK, let url = panel.url {
                perform([command] + (releaseID.map { [$0] } ?? []) + [url.path])
            }
        }
    }

    private func perform(_ arguments: [String], onFinish: ((String?) -> Void)? = nil) {
        guard !busy else {
            onFinish?("実行中の処理が終わってから保存してください。")
            return
        }
        busy = true
        message = nil
        let checkingPreflight = arguments[0] == "preflight"
        let checkingPacket = arguments[0] == "approval-packet"
        let savingIntake = arguments[0] == "intake"
        if savingIntake { intakeError = nil }
        if checkingPreflight { preflightError = nil }
        if checkingPacket { packetError = nil }
        let script = Bundle.main.resourceURL?
            .appendingPathComponent("StoreGateTools/delivery/storegate.py").path ?? ""
        let folder = workspace.path
        Task {
            defer {
                busy = false
                if arguments == ["list"] { listed = true }
            }
            do {
                let first = try await Task.detached { try Self.call(script, folder, arguments) }.value
                let decoded = try JSONDecoder().decode(SharedResponse.self, from: first)
                if savingIntake, let error = decoded.error {
                    intakeError = error
                    return
                }
                if checkingPreflight {
                    preflightError = decoded.error
                    if let result = decoded.preflight { preflightReport = result }
                    return
                }
                if checkingPacket {
                    packetError = decoded.error
                    if let report = decoded.approval_packet { packetReport = report }
                    return
                }
                if arguments[0] == "resume" {
                    message = decoded.error ?? decoded.resume?.local_issue ?? decoded.resume?.message
                        ?? decoded.resume?.progress?.compactMap(\.message).first
                    if let result = decoded.resume, let index = releases.firstIndex(where: { $0.id == result.id }) {
                        releases[index].workflow = result.workflow
                        releases[index].readbacks = result.readbacks
                        releases[index].checks = result.checks
                        releases[index].start_checks = result.environment
                        releases[index].store_conditions = result.store_conditions
                        releases[index].testing = result.testing ?? releases[index].testing
                        // Refresh reconciled request states without initiating a second store call.
                        releases[index].operations = result.operations ?? releases[index].operations
                    }
                    return
                }
                if let onFinish {
                    if let error = decoded.error {
                        onFinish(error)
                    } else if let testing = decoded.testing, let index = releases.firstIndex(where: { $0.id == arguments[1] }) {
                        releases[index].testing = testing
                        if let testSteps = decoded.test_workflow {
                            releases[index].workflow?.phases["test"] = testSteps
                            if testSteps.first?.state == "complete", releases[index].track == "production" {
                                releases[index].workflow?.default_phase = "production"
                            } else {
                                releases[index].workflow?.default_phase = "test"
                            }
                        }
                        // 打ち上げ状態も保存後の内容に合わせる。
                        if let data = try? await Task.detached(operation: { try Self.call(script, folder, ["list"]) }).value,
                           let fresh = try? JSONDecoder().decode(SharedResponse.self, from: data),
                           let updated = fresh.releases?.first(where: { $0.id == arguments[1] }) {
                            releases[index].workflow?.flight = updated.workflow?.flight
                        }
                        onFinish(nil)
                    } else {
                        onFinish("テストの保存結果を読み込めませんでした。")
                    }
                    return
                }
                message = decoded.error ?? decoded.migrationError
                if decoded.state == "approval_saved" {
                    message = "このバージョンと操作の承認を保存しました。"
                } else if let digest = decoded.confirmation {
                    if decoded.state == "approval_changed" {
                        message = "承認後に配信内容が変わりました。確認票を見直してください。"
                    }
                    let preview = Array(arguments.prefix(2))
                    let document = try JSONSerialization.jsonObject(with: first) as? [String: Any]
                    let summary: Any = decoded.state == "approval_changed"
                        ? ["summary": document?["summary"] ?? [:], "changes": document?["changes"] ?? []]
                        : document?["summary"] ?? [:]
                    let data = try JSONSerialization.data(withJSONObject: summary,
                                                          options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
                    pending = Approval(arguments: preview, digest: digest, text: String(decoding: data, as: UTF8.self))
                } else if arguments[0] == "verify-publication" {
                    message = decoded.error ?? decoded.message
                } else if ["store-status", "review-draft", "draft", "upload-build"].contains(arguments[0]) ||
                            (["submit", "publish"].contains(arguments[0]) && decoded.error == nil) {
                    message = decoded.error ?? String(decoding: first, as: UTF8.self)
                }
                let list: SharedResponse
                if arguments[0] == "list" {
                    list = decoded
                } else {
                    let result = try await Task.detached { try Self.call(script, folder, ["list"]) }.value
                    list = try JSONDecoder().decode(SharedResponse.self, from: result)
                }
                releases = list.releases ?? []
                if arguments[0] == "release", let intake = decoded.intake {
                    selectedID = intake.id
                    if let index = releases.firstIndex(where: { $0.id == intake.id }) {
                        releases[index].start_checks = decoded.environment
                    }
                    if intake.saved_at == nil || intake.needsReview,
                       let release = releases.first(where: { $0.id == intake.id }) {
                        openIntake(intake, release: release)
                    }
                } else if selectedID == nil || !releases.contains(where: { $0.id == selectedID }) {
                    selectedID = releases.first?.id
                }
                if savingIntake {
                    message = decoded.resume?.local_issue ?? decoded.resume?.progress?.compactMap(\.message).first
                    editingIntake = nil
                }
            } catch {
                let error = "配信エンジンを読み込めませんでした。Python 3と保存先を確認してください。"
                if savingIntake {
                    intakeError = error
                } else if checkingPreflight {
                    preflightError = error
                } else if checkingPacket {
                    packetError = error
                } else if let onFinish {
                    onFinish(error)
                } else {
                    message = error
                }
            }
        }
    }

    private func openIntake(_ intake: ReleaseIntake, release: SharedRelease) {
        intakeError = nil
        let target = release.platform == "ios" ? "App Store Connect · TestFlight／本番" : release.platformTitle
        let platform = ["ios": "iOS／iPadOS", "android": "Android", "macos": "macOS"][release.platform] ?? release.platform
        editingIntake = IntakePresentation(
            intake: intake, scope: "\(release.app) · \(target) · \(release.version)（ビルド \(release.build)）",
            platform: platform
        )
    }

    private func loadPacket(baseline: Bool = false) {
        guard let packetID else { return }
        let suffix = baseline ? ["--baseline"] : []
        perform(["approval-packet", packetID, "--action", packetAction] + suffix)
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
