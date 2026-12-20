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
    /// 記録の後にLaunch Towerの確認ルールが変わったこと。記録は有効なままで、見直しをすすめるだけ。
    let rulesUpdated: RulesUpdate?

    struct RulesUpdate: Decodable, Sendable {
        let message: String
    }

    enum CodingKeys: String, CodingKey {
        case name, state, message, storefronts, category, findings, audit_complete
        case findingCounts = "finding_counts"
        case rulesUpdated = "rules_updated"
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

    var title: String { DeliveryCommandText.operationTitle(action) }

    var status: String { remoteState ?? DeliveryCommandText.operationStatus(state) }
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
    let repo: String?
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
    let build_stop: BuildStop?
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
    let go: GoReport?

    /// 失敗したビルドの出力を残した場所。
    struct BuildStop: Decodable, Sendable {
        let log: String?
    }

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
            let log: String?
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
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Binding var startAdding: Bool
    let openMac: (DeliveryProject.ID?) -> Void
    let newMacProject: () -> Void
    let openOnboarding: () -> Void
    let openSample: () -> Void
    @State private var showDetails = false
    @State private var showFullReason = false
    @State private var testEntry: TestEntryTarget?
    /// 変わるたびに版を上げ、一覧の並べ替え・絞り込みをやり直させる（変更の経路ごとに上げ忘れないように）。
    @State private var releases: [SharedRelease] = [] {
        didSet { releasesRevision &+= 1 }
    }
    @State private var selectedID: String?
    @State private var busy = false
    @State private var listLoad = ListLoadState()
    @State private var message: String?
    /// message と buildLog がどの版の操作の結果か。版を問わない操作では nil。
    @State private var messageRelease: String?
    @State private var buildLog: String?
    @State private var pending: Approval?
    @State private var review: InlineReview?

    private struct InlineReview {
        let releaseID: String
        let local: ReleaseApprovalPacket
        var confirmation: Approval?
        var playDetails = false
    }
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
    @State private var missingApp: StoreIdsTarget?
    @State private var aliases: ReleaseAliases
    @State private var aliasTarget: AliasTarget?
    @State private var order: ReleaseOrder
    @State private var query = ""
    @AppStorage("releaseSort") private var sort = ReleaseSort.manual
    @State private var icons: [String: NSImage] = [:]
    @State private var releasesRevision = 0
    @State private var cachedVisibleItems: [(id: String, item: ListItem)] = []
    @State private var cachedAllIDs: [String] = []
    @AppStorage("showJourneyRail") private var showJourney = true
    /// 表示をまだ選んでいないときはシンプル表示。保存済みの選択を優先する。
    @AppStorage("simpleStatus") private var simple = true
    /// シンプル表示で、アプリ一覧の列を出している。起動した直後は出しておく。
    @State private var showList = true
    /// シンプル表示で、AIアシスタントに頼む文面をコピーした・フォルダを開いた工程。画面を閉じるまでしか覚えない。
    @State private var handed: HandedStep?
    /// シンプル表示で、ストアの管理画面を開いた段階（版・フェーズ・段階）。画面を閉じるまでしか覚えない。
    @State private var storeOpened: String?
    /// 動いている操作の、いまの部分（配信エンジンの途中の知らせ）。操作が終わると消す。
    @State private var stage: SimpleStatus.Stage?
    @State private var activity: JourneyActivity?
    /// 追加した直後の版。一覧に出たら選んで、自動の作業を始める。
    @State private var registered: [String] = []
    /// ストアの下書きまで進める前の確認。
    @State private var storeRun: HandsFreeRun?
    /// ストアの処理や審査を待つ間、状態を自動で読み取る。本人がオンにしたときだけ。
    @AppStorage("watchStore") private var watchStore = false
    /// 最後の自動の読み取りの結果。
    @State private var watchNote: String?
    /// 保存した承認で送る前の確認。
    @State private var storedApproval: StoredApprovalConfirmation?
    /// 実行中の呼び出しを「中止」で止めるための手がかり。
    @State private var runningControl: LaunchTowerCallControl?
    @State private var cancelling = false
    /// 実行中に来た一覧の読み直しの予約。
    @State private var listQueue = ListReloadQueue()
    /// 最後に一覧を読んだときの記録の目印。アプリに戻ったときに変わっていれば読み直す（CLI での記録を反映する）。
    @State private var listedStamp: WorkspaceDatabaseStamp?
    /// 最初の配置が決まってから現在地を出す。出すのが早いと、オンボーディング直後に3列目が窓の右へはみ出す。
    @State private var railReady = false
    @State private var jump = Jump()
    /// 現在地から移動した直後だけ強調する見出しの ID。
    @State private var highlighted: String?

    /// 読み込み中は進行表示を現在地に出すので残し、案件がないと分かったら出さない。
    private var hasRail: Bool { !listLoad.attempted || !releases.isEmpty }

    private var listPlaceholder: ListLoadState.Placeholder {
        listLoad.placeholder(hasReleases: !releases.isEmpty, hasProjects: !delivery.workspace.projects.isEmpty)
    }

    /// 頼んだ工程（版と工程コード）と、その渡し方。
    private struct HandedStep: Equatable {
        let key: String
        let via: SimpleStatus.Handed
    }

    /// 現在地パネルから中央への移動先。
    private struct Jump: Equatable {
        var target = ""
        var step: String?
        var request = 0
    }

    private struct TestEntryTarget: Identifiable {
        var id: String { "\(release)/\(stage.rawValue)/\(device ?? "")" }
        let release: String
        let stage: TestStage
        let device: String?
    }

    private struct StoreIdsTarget: Identifiable {
        let id: String
    }

    private struct AliasTarget: Identifiable {
        let id: String
        let name: String
    }

    private struct IconSource: Hashable {
        let folder: String
        let platform: String
        var key: String { "\(platform):\(folder)" }
    }

    init(workspace: URL, delivery: DeliveryStore, startAdding: Binding<Bool>, openMac: @escaping (DeliveryProject.ID?) -> Void,
         newMacProject: @escaping () -> Void, openOnboarding: @escaping () -> Void, openSample: @escaping () -> Void) {
        self.workspace = workspace
        self.delivery = delivery
        _startAdding = startAdding
        self.openMac = openMac
        self.newMacProject = newMacProject
        self.openOnboarding = openOnboarding
        self.openSample = openSample
        _aliases = State(initialValue: ReleaseAliases(url: workspace.appendingPathComponent("list-aliases.json")))
        _order = State(initialValue: ReleaseOrder(url: workspace.appendingPathComponent("list-order.json")))
    }

    private var iconSources: Set<IconSource> {
        Set(releases.compactMap { release in release.repo.map { IconSource(folder: $0, platform: release.platform) } }
            + delivery.workspace.projects.map { IconSource(folder: $0.folder, platform: "macos") })
    }

    private func loadIcons() async {
        let sources = iconSources
        let found = await Task.detached(priority: .utility) {
            sources.compactMap { source -> (String, String)? in
                AppIconFinder.find(folder: source.folder, platform: source.platform).map { (source.key, $0.path) }
            }
        }.value
        icons = await ThumbnailCache.shared.loadBatch(items: found, maxPixelSize: 256)
    }

    private func status(_ release: SharedRelease) -> (label: String, symbol: String, tone: ReleaseTone) {
        if let workflow = release.workflow, let phase = workflow.default_phase, let flight = workflow.flight?[phase] {
            return (flight.label, flight.symbol, ReleaseTone(flightState: flight.state, label: flight.label))
        }
        return ("状況を読み取れません", "questionmark.circle", .attention)
    }

    private func status(_ project: DeliveryProject) -> (label: String, symbol: String, tone: ReleaseTone) {
        let tone = ReleaseTone(progress: project.phase)
        let symbol = switch tone {
        case .published: "sparkles"
        case .attention: "exclamationmark.circle.fill"
        case .waiting: "clock"
        case .approval: "flag.fill"
        default: "wrench.and.screwdriver"
        }
        return (project.phase.title, symbol, tone)
    }

    /// 別名があるときは、元のアプリ名を対象の行に残す。
    private func row(id: String, app: String, detail: String, source: IconSource?,
                     status: (label: String, symbol: String, tone: ReleaseTone)) -> ReleaseRow {
        ReleaseRow(name: aliases[id] ?? app, detail: aliases[id] == nil ? detail : "\(app) · \(detail)",
                   icon: source.flatMap { icons[$0.key] }, seed: id, status: status)
    }

    /// 配信案件と Mac 専用の案件を、同じ並びで扱う。
    private enum ListItem {
        case release(SharedRelease)
        case project(DeliveryProject)
    }

    private var listItems: [(key: ReleaseListKey, item: ListItem)] {
        func key(id: String, app: String, detail: String, version: String, build: String,
                 status: (label: String, symbol: String, tone: ReleaseTone)) -> ReleaseListKey {
            ReleaseListKey(id: id, name: aliases[id] ?? app,
                           text: [aliases[id] ?? "", app, detail, status.label].joined(separator: " "),
                           version: version, build: build, tone: status.tone)
        }
        return releases.map { release in
            (key(id: release.id, app: release.app, detail: detail(release), version: release.version,
                 build: release.build, status: status(release)), .release(release))
        } + delivery.workspace.projects.map { project in
            (key(id: project.id.uuidString, app: project.name, detail: detail(project), version: project.scope.version,
                 build: "", status: status(project)), .project(project))
        }
    }

    private func detail(_ release: SharedRelease) -> String {
        "\(release.platformTitle) · \(release.version) (\(release.build))"
    }

    private func detail(_ project: DeliveryProject) -> String {
        ["Mac App Store", project.scope.version].filter { !$0.isEmpty }.joined(separator: " · ")
    }

    private struct ArrangeTrigger: Equatable {
        let releasesRevision: Int
        let projects: [DeliveryProject]
        let aliases: [String: String]
        let order: [String]
        let sort: ReleaseSort
        let query: String
    }

    private var arrangeTrigger: ArrangeTrigger {
        ArrangeTrigger(releasesRevision: releasesRevision, projects: delivery.workspace.projects,
                       aliases: aliases.values, order: order.ids, sort: sort, query: query)
    }

    private func recomputeArranged() {
        let items = listItems
        let byID = Dictionary(items.map { ($0.key.id, $0.item) }, uniquingKeysWith: { first, _ in first })
        let keys = items.map(\.key)
        let all = ReleaseListArrangement.arrange(keys, query: "", sort: sort, order: order.ids)
        cachedAllIDs = all.map(\.id)
        let visibleKeys = query.trimmingCharacters(in: .whitespaces).isEmpty
            ? all
            : ReleaseListArrangement.arrange(keys, query: query, sort: sort, order: order.ids)
        cachedVisibleItems = visibleKeys.compactMap { key in byID[key.id].map { (key.id, $0) } }
    }

    /// 絞り込み中や読み込めていないときは一部しか見えないので、並べ替えは全件が見えるときだけ。
    private var canReorder: Bool {
        sort == .manual && query.trimmingCharacters(in: .whitespaces).isEmpty
            && !(releases.isEmpty && listLoad.failure != nil)
    }

    private func move(from offsets: IndexSet, to destination: Int) {
        var ids = cachedAllIDs
        ids.move(fromOffsets: offsets, toOffset: destination)
        if !order.set(ids) {
            messageRelease = nil
            message = "並び順を保存できませんでした。保存先を確認してください。"
        }
    }

    @ViewBuilder private func listRow(_ id: String, _ item: ListItem) -> some View {
        switch item {
        case .release(let release):
            Button {
                selectedID = release.id
                showList = false
            } label: {
                row(id: id, app: release.app, detail: detail(release),
                    source: release.repo.map { IconSource(folder: $0, platform: release.platform) },
                    status: status(release))
            }
            .buttonStyle(.plain)
            .tag(release.id)
            .contextMenu { rowMenu(id: id, app: release.app) }
            .launchTowerCheckID("release-\(release.id)")
        case .project(let project):
            Button { openMac(project.id) } label: {
                row(id: id, app: project.name, detail: detail(project),
                    source: IconSource(folder: project.folder, platform: "macos"), status: status(project))
            }
            .buttonStyle(.plain)
            .contextMenu { rowMenu(id: id, app: project.name) }
        }
    }

    @ViewBuilder private func rowMenu(id: String, app: String) -> some View {
        Button("別名を付ける…") { aliasTarget = AliasTarget(id: id, name: app) }
        if canReorder {
            if let index = cachedAllIDs.firstIndex(of: id) {
                Divider()
                Button("上へ移動") { move(from: [index], to: index - 1) }.disabled(index == 0)
                Button("下へ移動") { move(from: [index], to: index + 2) }.disabled(index == cachedAllIDs.count - 1)
            }
        }
    }

    private var listTools: some View {
        HStack(spacing: 8) {
            HStack(spacing: 6) {
                Image(systemName: "magnifyingglass").foregroundStyle(Color.subtle).accessibilityHidden(true)
                TextField("アプリ名・状況で検索", text: $query)
                    .textFieldStyle(.plain)
                    .accessibilityLabel("アプリを検索")
                if !query.isEmpty {
                    Button("検索を消す", systemImage: "xmark.circle.fill") { query = "" }
                        .labelStyle(SquareIconLabel()).buttonStyle(.borderless).tint(.secondary)
                }
            }
            .padding(.horizontal, 8)
            .frame(minHeight: 28)
            .background(.quaternary, in: RoundedRectangle(cornerRadius: 8))
            Menu {
                Picker("並べ替え", selection: $sort) {
                    ForEach(ReleaseSort.allCases, id: \.self) { Text($0.title).tag($0) }
                }
                .pickerStyle(.inline)
                if sort == .manual { Text("行をドラッグするか、右クリックで移動します") }
            } label: {
                Label("並べ替え", systemImage: "arrow.up.arrow.down")
            }
            .labelStyle(.iconOnly)
            .fixedSize()
            .tint(.primary)
            .help("並べ替え：\(sort.title)")
        }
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
        /// 承認するものの中身。確認票と同じ形で見せる。
        let packet: ReleaseApprovalPacket?

        init(arguments: [String], digest: String, response: Data, changed: Bool = false) throws {
            self.arguments = Array(arguments.prefix(2))
            self.digest = digest
            self.packet = ReleaseApprovalPacket(confirmation: response)
            let document = try JSONSerialization.jsonObject(with: response) as? [String: Any]
            let summary: Any = changed
                ? ["summary": document?["summary"] ?? [:], "changes": document?["changes"] ?? []]
                : document?["summary"] ?? [:]
            let data = try JSONSerialization.data(withJSONObject: summary,
                                                   options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
            self.text = String(decoding: data, as: UTF8.self)
        }
    }

    var body: some View {
        HSplitView {
            // シンプル表示では、一覧の列をたたむ。「アプリ一覧」で出し、行を選ぶとまたたたむ。
            if simpleRelease == nil || showList {
            VStack(alignment: .leading, spacing: 12) {
                Text("アプリ一覧").font(.title2.bold()).accessibilityAddTraits(.isHeader)
                // 空のときは、右側の主ボタン1つにする。
                if !releases.isEmpty || !delivery.workspace.projects.isEmpty {
                    LaunchStartButton { showStartGuide = true }.disabled(busy).launchTowerCheckID("start-guide")
                }
                if delivery.loadProblem != nil || delivery.saveProblem != nil {
                    Button("保存の問題を確認…", systemImage: "exclamationmark.triangle") { openMac(nil) }
                }
                if !releases.isEmpty || !delivery.workspace.projects.isEmpty { listTools }
                let visibleItems = cachedVisibleItems
                List(selection: $selectedID) {
                    ForEach(visibleItems, id: \.id) { entry in
                        listRow(entry.id, entry.item)
                    }
                    .onMove(perform: canReorder ? { move(from: $0, to: $1) } : nil)
                    if !query.isEmpty && visibleItems.isEmpty {
                        Text("一致するアプリはありません").foregroundStyle(Color.subtle)
                    }
                }
                .scrollContentBackground(.hidden)
                .accessibilityLabel("配信するアプリとバージョン")
                Menu("その他", systemImage: "ellipsis.circle") {
                    Button("一覧を更新") { perform(["list"]) }
                    Button("すべてのアプリの自動チェックをやり直す") { perform(["prepare"]) }
                    Divider()
                    Button("アプリの設定ファイルを読み込む…") { importFile(command: "register") }
                    Button("バージョンの設定ファイルを読み込む…") { importFile(command: "release") }
                    Button("Mac専用の手順で追加…", action: newMacProject)
                    Divider()
                    Button("はじめての使い方を見返す", action: openOnboarding)
                    Button("訓練モード", action: openSample)
                    if let skill = Bundle.main.resourceURL?.appendingPathComponent("skills/launchtower-review/SKILL.md") {
                        Button("審査判定スキルをFinderで表示") { NSWorkspace.shared.activateFileViewerSelecting([skill]) }
                    }
                }
                .fixedSize()
                .tint(.primary)
                .disabled(busy)
            }
            .padding(16)
            .frame(minWidth: 200, idealWidth: 290)
            }

            VStack(spacing: 0) {
            if let release = simpleRelease {
                if let review, review.releaseID == release.id, !busy {
                    reviewView(release, review)
                } else {
                    simpleStatus(release)
                }
            } else {
            // スクロールしても同じ場所で開閉できるようにする。現在地はシンプル表示では出さない。
            if hasRail && !simple {
                HStack {
                    if selected != nil {
                        Button("シンプル表示", systemImage: "rectangle.compress.vertical") { simple = true; showList = false }
                            .help("アイコンと次の操作だけの画面にします。")
                            .launchTowerCheckID("simple-open")
                    }
                    Spacer()
                    Button(showJourney ? "現在地を隠す" : "現在地を表示", systemImage: "sidebar.trailing") { showJourney.toggle() }
                        .launchTowerCheckID("journey-toggle")
                }
                .buttonStyle(.borderless)
                .tint(.secondary)
                .padding(.horizontal, 16)
                .padding(.vertical, 8)
                Divider()
            }
            ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    // 実行中の表示は現在地パネルが正本。閉じている間だけここに出す。
                    if busy {
                        HStack(spacing: 10) {
                            if !(showJourney && hasRail) { ProgressView().controlSize(.small).accessibilityLabel("確認中") }
                            if runningControl != nil {
                                // 止めた処理は、どこまで実行されたか分からない「結果不明」として扱う。
                                Button(cancelling ? "中止しています…" : "中止") {
                                    cancelling = true
                                    runningControl?.cancel()
                                }
                                .disabled(cancelling)
                                .help("実行中の処理を止めます。止めた処理の結果は不明として扱います。")
                                .launchTowerCheckID("operation-cancel")
                            }
                        }
                    }
                    if let message = visibleMessage {
                        Text(message).font(.callout).textSelection(.enabled).launchTowerCheckID("operation-message")
                    }
                    if let buildLog, visibleMessage != nil {
                        Button("ビルドのログをFinderで表示") {
                            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: buildLog)])
                        }
                    }
                    if let release = releases.first(where: { $0.id == selectedID }) {
                        details(release)
                    } else {
                        switch listPlaceholder {
                        case .loading:
                            EmptyView()
                        case .unavailable(let reason):
                            listUnavailable(reason)
                        case .empty:
                            Text("発射台は、まだ空いています").font(.title2.bold())
                                .launchTowerCheckID("list-empty")
                            Text("アプリを追加すると、乗組員であるあなたのアプリを乗せたロケットが発射台に立ちます。いくつかの質問に答えると、次にすることが分かります。ストアには何も送りません。")
                                .foregroundStyle(Color.subtle)
                            LaunchStartButton { showStartGuide = true }.disabled(busy).frame(maxWidth: 340)
                        case .choose:
                            Text("左の一覧から、様子を見るアプリを選んでください").foregroundStyle(Color.subtle)
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(24)
            }
            .task(id: jump.request) {
                guard jump.request > 0 else { return }
                // 開いた直後の項目が配置されるのを待つ。
                try? await Task.sleep(for: .milliseconds(150))
                withAnimation(reduceMotion ? nil : .easeOut(duration: 0.25)) {
                    proxy.scrollTo(jump.target, anchor: .top)
                }
                // 作業の行には行自身の強調があるので、区画の強調は出さない。
                guard jump.step == nil else { return }
                let target = jump.target
                withAnimation(reduceMotion ? nil : .easeOut(duration: 0.2)) { highlighted = target }
                try? await Task.sleep(for: .milliseconds(1800))
                if highlighted == target {
                    withAnimation(reduceMotion ? nil : .easeOut(duration: 0.6)) { highlighted = nil }
                }
            }
            }
            }
            }
            .frame(minWidth: 400, maxWidth: .infinity, maxHeight: .infinity)
        }
        // 案件がないうちは現在地に出すものがない。シンプル表示でも出さない。どちらも開閉の好みは変えない。
        .inspector(isPresented: Binding(get: { showJourney && hasRail && railReady && !simple },
                                        set: { if hasRail && !simple { showJourney = $0 } })) {
            JourneyRail(subject: journeySubject, activity: visibleActivity, openStage: openStage,
                        releaseID: selectedID ?? "")
                .inspectorColumnWidth(min: 210, ideal: 240, max: 320)
        }
        .task { perform(["list"]) }
        .task {
            // 左右の列の幅が決まった次の描画で現在地を出す。
            await Task.yield()
            railReady = true
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            // 画面の外（CLI など）で記録が変わっていたら、戻ったときに一覧を読み直す。変わっていなければ何もしない。
            guard WorkspaceDatabaseStamp.needsReload(listed: listedStamp,
                                                     now: WorkspaceDatabaseStamp.read(workspace: workspace)) else { return }
            listedStamp = nil
            if busy {
                _ = listQueue.request(whileBusy: true)
            } else {
                reloadQueuedList()
            }
        }
        .task(id: iconSources) { await loadIcons() }
        .onChange(of: arrangeTrigger, initial: true) { _, _ in recomputeArranged() }
        .sheet(item: $aliasTarget) { target in
            AliasSheet(original: target.name, save: { aliases.set($0, for: target.id) }, alias: aliases[target.id] ?? "")
        }
        .onChange(of: startAdding, initial: true) { _, start in
            if start { showStartGuide = true; startAdding = false }
        }
        .sheet(isPresented: $showStartGuide) {
            StartGuidePane(workspace: workspace) { added in
                registered = added
                perform(["list"])
            }
        }
        .sheet(item: $storeIdsApp) { target in
            StoreIdsPane(workspace: workspace, app: target.id) { perform(["list"]) }
        }
        .sheet(item: $missingApp) { target in
            MissingQuestionsPane(workspace: workspace, app: target.id) { perform(["list"]) }
        }
        .onChange(of: busy) { _, working in if !working { startRegistered() } }
        .task(id: watchKey) { await watch() }
        .alert(storeRun?.title ?? "", isPresented: Binding(get: { storeRun != nil }, set: { if !$0 { storeRun = nil } }),
               presenting: storeRun) { item in
            Button("下書きまで進める") { startRun(item) }
            Button("やめる", role: .cancel) {}
        } message: { _ in
            Text(HandsFreeRun.message)
        }
        .alert(storedApproval?.title ?? "", isPresented: Binding(get: { storedApproval != nil },
                                                                 set: { if !$0 { storedApproval = nil } }),
               presenting: storedApproval) { item in
            Button(item.confirmLabel) { perform(item.arguments) }
            Button("やめる", role: .cancel) {}
        } message: { item in
            Text(item.message)
        }
        .onChange(of: simple) { _, _ in review = nil }
        .onChange(of: selectedID) { _, _ in review = nil; selectedPhase = nil; showDetails = false; showFullReason = false; jump = Jump() }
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
                Text(item.arguments[0] == "submit" ? "審査に提出する内容を確認" : "本番公開の内容を確認").font(.title2.bold())
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        if let packet = item.packet {
                            ApprovalPacketBody(packet: packet, changesTitle: "前に承認した内容から変わったところ")
                            DisclosureGroup("送信する操作の詳細（技術情報）") { Text(item.text).textSelection(.enabled) }
                        } else {
                            Text(item.text).textSelection(.enabled)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .launchTowerCheckID("approval-content")
                HStack {
                    Spacer()
                    Button("戻る", role: .cancel) { pending = nil }.keyboardShortcut(.cancelAction)
                        .launchTowerCheckID("release-sheet-close")
                    Button("承認だけ保存") {
                        pending = nil
                        perform(item.arguments + ["--save-approval", item.digest])
                    }
                    Button(item.arguments[0] == "submit" ? "承認して審査に提出" : "承認して公開する") {
                        pending = nil
                        perform(item.arguments + ["--approve", item.digest])
                    }.buttonStyle(.borderedProminent).tint(.launchTowerFill)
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
                        .foregroundStyle(Color.subtle)
                    Text(regions.joined(separator: "、"))
                }
                TextField("確認した内容と点検記録", text: $evidenceNote, axis: .vertical)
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
                    .buttonStyle(.borderedProminent).tint(.launchTowerFill)
                    .disabled(evidenceNote.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
            .padding(22)
            .frame(width: 460)
        }
        .sheet(item: $editingIntake) { item in
            ReleaseIntakePane(intake: item.intake, scope: item.scope, busy: busy, error: intakeError,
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
                    Text("\(preflightReport.bundle) · \(["internal": "内部テスト", "closed": "クローズドテスト", "production": "本番"][preflightReport.track] ?? preflightReport.track)").foregroundStyle(Color.subtle)
                    ScrollView {
                        VStack(alignment: .leading, spacing: 14) {
                            if let conditions = preflightReport.store_conditions { storeConditions(conditions) }
                            ForEach(preflightReport.checks) { check in
                                VStack(alignment: .leading, spacing: 4) {
                                    LabeledContent(check.title, value: check.status).font(.headline)
                                    Text(check.message).textSelection(.enabled)
                                    if let date = check.observed_at { Text("確認した日時 \(date)").font(.caption).foregroundStyle(Color.subtle) }
                                }
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .launchTowerCheckID("preflight-content")
                }
                if busy { ProgressView().controlSize(.small).accessibilityLabel("確認中") }
                if let error = preflightError { Text(error).foregroundStyle(Color.danger) }
                HStack {
                    if let preflightID, let preflightReport {
                        Link("公式画面を開く", destination: preflightReport.console)
                        Button("ストアに接続して確認（読み取りのみ）") { perform(["preflight", preflightID, "--store"]) }
                            .disabled(busy)
                    }
                    Spacer()
                    Button("閉じる") { showPreflight = false }.keyboardShortcut(.cancelAction)
                        .launchTowerCheckID("release-sheet-close")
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
                    .buttonStyle(.borderedProminent).tint(.launchTowerFill)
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
                TextField("点検記録の場所（ファイルやURL）", text: $findingEvidence)
                HStack {
                    Spacer()
                    Button("キャンセル", role: .cancel) { findingReview = nil }.keyboardShortcut(.cancelAction)
                    Button("記録") {
                        findingReview = nil
                        perform(["review-finding", item.release, item.id, "--outcome", findingOutcome,
                                 "--note=\(findingReason)", "--evidence=\(findingEvidence)"])
                    }
                    .buttonStyle(.borderedProminent).tint(.launchTowerFill)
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
                    Text("審査に提出").tag("submit")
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
                    .launchTowerCheckID("packet-content")
                }
                if let packetError { Text(packetError).foregroundStyle(Color.danger) }
                if busy { ProgressView().controlSize(.small).accessibilityLabel("確認票を作成中") }
                HStack {
                    Button("次回と比べるために今の内容を保存") { loadPacket(baseline: true) }
                        .disabled(busy || packetReport == nil)
                        .launchTowerCheckID("packet-baseline")
                    Spacer()
                    Button("閉じる") { showPacket = false }.keyboardShortcut(.cancelAction).launchTowerCheckID("release-sheet-close")
                    // ストアの今の状態と照合してから、承認の画面を開く。ここではまだ何も送らない。
                    Button(packetAction == "submit" ? "審査に提出する内容を確認…" : "公開の承認へ…") {
                        guard let packetID else { return }
                        showPacket = false
                        perform([packetAction, packetID])
                    }
                    .buttonStyle(.borderedProminent).tint(.launchTowerFill)
                    .disabled(busy || packetReport == nil)
                    .launchTowerCheckID("packet-proceed")
                }
            }
            .padding(22)
            .frame(width: 650, height: 540)
        }
    }

    private var selected: SharedRelease? { releases.first { $0.id == selectedID } }

    /// シンプル表示で見ているバージョン。今までの画面と、選んだバージョンがないときは nil。
    private var simpleRelease: SharedRelease? { simple ? selected : nil }

    /// シンプル表示。出すものは `SimpleStatus` が決め、ボタンは「次にすること」と同じものを使う。
    /// 審査への提出だけは要約から全文へ進む。公開は従来の確認票を開く。
    @ViewBuilder private func simpleStatus(_ release: SharedRelease) -> some View {
        let phase = currentPhase(release)
        let (askIntake, step, _) = orderedSteps(release, phase: phase)
        let running: [String]? = activity.flatMap { $0.state == .running ? $0.arguments : nil }
        // 頼める作業・その場の質問・ストアでまとめてする作業は、配信エンジンが次の一手に付けたものだけで決める。
        let journey: Journey? = phase.flatMap { release.workflow?.journey?[$0] }
        let upcoming: Journey.Next? = step.flatMap { chosen in journey?.next?.code == chosen.code ? journey?.next : nil }
        let ask: SimpleStatus.Ask? = upcoming?.ask
        let question: SimpleStatus.Question? = upcoming?.question
        let askKey = "\(release.id)#\(step?.code ?? "")"
        let via: SimpleStatus.Handed? = handed?.key == askKey ? handed?.via : nil
        // 開く先（管理画面のURL）がないときは、ストアを開く流れにしない。
        let store: String? = release.console == nil ? nil : SimpleStatus.storeName(platform: release.platform)
        let storeKey = "\(release.id)#\(phase ?? "")#\(journey?.current ?? "")"
        let shown: SimpleStatus.Step? = step.map { next in
            SimpleStatus.Step(title: [stepTitle(next), next.device].compactMap { $0 }.joined(separator: " · "),
                              state: next.state, category: next.category, reason: next.reason, resumeWhen: next.resume_when,
                              code: next.code, ask: ask, question: question,
                              atStore: (upcoming?.at_store ?? []).map { stepTitle(code: $0.code, title: $0.title) })
        }
        let flight: Flight? = phase.flatMap { release.workflow?.flight?[$0] }
        let last = SimpleStatus.Last(message: visibleMessage, failed: visibleActivity?.state == .failed)
        let display = SimpleStatus.display(release: release.id, busy: busy, running: running, askIntake: askIntake, step: shown,
                                           fallback: release.next, launched: flight?.state == "launched", phase: phase, last: last,
                                           handed: via, stage: stage, store: store, storeOpened: storeOpened == storeKey)
        let askButtons: [SimpleStatus.AskButton] = step.flatMap { chosen in
            ask.map { SimpleStatus.askButtons($0, code: chosen.code, title: stepTitle(chosen), handed: via) }
        } ?? []
        let stop: (() -> Void)? = runningControl == nil ? nil : {
            cancelling = true
            runningControl?.cancel()
        }
        SimpleStatusView(display: display, name: aliases[release.id] ?? release.app,
                         scope: "\(release.platformTitle)　\(release.version)（ビルド \(release.build)）",
                         icon: release.repo.flatMap { icons[IconSource(folder: $0, platform: release.platform).key] },
                         seed: release.id, cancelling: cancelling, cancel: stop,
                         back: showList ? nil : { showList = true }, openDetails: { simple = false }) {
            if askIntake, let intake = release.intake {
                Button("質問に答える…") { openIntake(intake, release: release) }
                    .modifier(NextButtonLook(quiet: false))
                    .launchTowerCheckID("simple-intake")
            } else if let ask, !askButtons.isEmpty {
                HStack(spacing: 12) {
                    ForEach(askButtons) { button in
                        Button(button.label) { runAsk(button.action, ask: ask, key: askKey, release: release) }
                            .modifier(NextButtonLook(quiet: !button.main))
                            .launchTowerCheckID("simple-ask-\(button.action.rawValue)")
                    }
                }
            } else if let question {
                questionButtons(question, release: release)
            } else if let step, step.state != "complete", let store, let console = release.console, !(shown?.atStore.isEmpty ?? true) {
                storeWork(release, phase: phase, step: step, store: store, console: console, key: storeKey)
            } else if upcoming?.review_summary == true, phase == "production", release.track == "production",
                      upcoming?.code == "approval",
                      upcoming?.command == ["approval-packet", release.id, "--action", "submit"] {
                Button("内容を確認…") {
                    perform(["approval-packet", release.id, "--action", "submit"], inlineReview: true)
                }
                .modifier(NextButtonLook(quiet: false))
                .launchTowerCheckID("simple-review-open")
            } else if let step, step.state != "complete" {
                primaryButton(release, phase: phase, step: step, quiet: display.kind == .waiting)
            } else if step == nil {
                Button("詳細を見る") { simple = false }.modifier(NextButtonLook(quiet: false))
            }
        }
    }

    private func reviewView(_ release: SharedRelease, _ current: InlineReview) -> some View {
        let confirmed = current.confirmation
        let full = confirmed != nil || current.playDetails
        return VStack(spacing: 0) {
            HStack {
                Button("戻る", systemImage: "chevron.left") {
                    if full { review = InlineReview(releaseID: release.id, local: current.local) }
                    else { review = nil }
                }
                .launchTowerCheckID("simple-review-back")
                Spacer()
                Button("詳細") { simple = false }
            }
            .buttonStyle(.borderless).tint(.primary).padding()
            ScrollView {
                VStack(spacing: 16) {
                    if !full {
                        SimpleAppIcon(icon: release.repo.flatMap { icons[IconSource(folder: $0, platform: release.platform).key] },
                                      name: release.app, seed: release.id)
                            .frame(width: 76, height: 76)
                    }
                    Text("審査に提出する内容を確認").font(.title.bold()).accessibilityAddTraits(.isHeader)
                    Text("\(release.app)　\(release.platformTitle)　\(release.version)（ビルド \(release.build)）")
                    if full {
                        VStack(alignment: .leading, spacing: 14) {
                            ApprovalPacketBody(packet: confirmed?.packet ?? current.local, expanded: true)
                            if let confirmed {
                                DisclosureGroup("送信する操作の詳細（技術情報）") {
                                    Text(confirmed.text).textSelection(.enabled)
                                }
                            }
                        }
                        .launchTowerCheckID("simple-review-full")
                        if current.playDetails {
                            Text("この版の提出内容を確認し、Play Consoleで審査に提出してください。")
                            if let url = release.console { Link("Play Consoleを開く", destination: url) }
                        } else if let confirmed {
                            FittingRow {
                                Button("承認だけ保存") { submitReviewed(confirmed, saveOnly: true) }
                                    .launchTowerCheckID("simple-review-save")
                                Button("承認して審査に提出") { submitReviewed(confirmed, saveOnly: false) }
                                    .modifier(NextButtonLook(quiet: false))
                                    .launchTowerCheckID("simple-review-submit")
                            }
                        }
                    } else if let summary = current.local.review_summary {
                        ReviewSummaryView(summary: summary)
                        Button("確認票を読む") {
                            if release.platform == "android" { review?.playDetails = true }
                            else { perform(["submit", release.id], inlineReview: true) }
                        }
                        .modifier(NextButtonLook(quiet: false))
                        .launchTowerCheckID("simple-review-read")
                    }
                }
                .multilineTextAlignment(.leading)
                .frame(maxWidth: full ? 620 : 480)
                .padding(24)
                .frame(maxWidth: .infinity)
            }
            .id(full)
        }
    }

    private func submitReviewed(_ item: Approval, saveOnly: Bool) {
        guard !busy, let selectedID, review?.releaseID == selectedID,
              item.arguments == ["submit", selectedID], review?.confirmation?.digest == item.digest else { return }
        review = nil
        perform(item.arguments + [saveOnly ? "--save-approval" : "--approve", item.digest])
    }

    /// その場の質問。選択肢は同じ重さで縦に並べ、どれかを勧める見た目にしない。
    /// この画面で聞かない質問（続きの質問など）は、今までの質問のシートを開く。
    @ViewBuilder private func questionButtons(_ question: SimpleStatus.Question, release: SharedRelease) -> some View {
        if question.asksHere {
            VStack(spacing: 8) {
                ForEach(question.options) { option in
                    Button { answer(question.key, with: option.value, release: release) } label: {
                        Text(option.label).frame(maxWidth: .infinity)
                    }
                    .modifier(NextButtonLook(quiet: true))
                    .launchTowerCheckID("simple-answer-\(option.value)")
                }
            }
            .frame(width: 320)
        } else {
            Button("質問に答える…") { missingApp = StoreIdsTarget(id: SimpleStatus.app(of: release.id)) }
                .modifier(NextButtonLook(quiet: false))
                .launchTowerCheckID("simple-question-sheet")
        }
    }

    /// ストアの画面でする作業。まずストアを開く。開いた後は、その工程の今までの確かめ方（ストアの読み取りか、記録）を出す。
    @ViewBuilder private func storeWork(_ release: SharedRelease, phase: String?, step: HandoffStep, store: String,
                                        console: URL, key: String) -> some View {
        if storeOpened == key {
            HStack(spacing: 12) {
                if let phase, SimpleStatus.confirmedByStore.contains(step.code) {
                    // 済んだかどうかは、ストアを読み取って確かめる。押しただけで済んだことにはしない。
                    Button("終わった") {
                        storeOpened = nil
                        perform(["resume", release.id, "--phase", phase, "--store"])
                    }
                    .modifier(NextButtonLook(quiet: false))
                    .launchTowerCheckID("simple-store-done")
                } else {
                    primaryButton(release, phase: phase, step: step)
                }
                Button("もう一度開く") { openStore(console, key: key, release: release) }
                    .modifier(NextButtonLook(quiet: true))
                    .launchTowerCheckID("simple-store-again")
            }
        } else {
            Button("\(store)を開く") { openStore(console, key: key, release: release) }
                .modifier(NextButtonLook(quiet: false))
                .launchTowerCheckID("simple-store-open")
        }
    }

    /// その場の質問の答えを保存する。`start --app <ID> --missing` と同じ保存で、決まっている値は変えない。
    /// ストアには何も送らない。保存の後、一覧を読み直して次の一手へ進む。
    private func answer(_ key: String, with value: String, release: SharedRelease) {
        guard let data = try? JSONSerialization.data(withJSONObject: [key: value]) else { return }
        perform(["start", "--app", SimpleStatus.app(of: release.id), "--missing", "--answers-json",
                 String(decoding: data, as: UTF8.self)])
    }

    /// ストアの管理画面をブラウザで開く。開けたときだけ、済んだことを伝えるボタンへ進める。
    private func openStore(_ console: URL, key: String, release: SharedRelease) {
        if NSWorkspace.shared.open(console) {
            message = nil
            storeOpened = key
        } else {
            report("ブラウザで開けませんでした。", release: release)
        }
    }

    /// 頼める作業のボタン。コピーできた・開けたときだけ「できた」へ進める。「できた」は、点検とビルドをやり直すだけで、
    /// ストアには何も送らない。
    private func runAsk(_ action: SimpleStatus.AskAction, ask: SimpleStatus.Ask, key: String, release: SharedRelease) {
        switch action {
        case .copy:
            guard let text = ask.text else { return }
            NSPasteboard.general.clearContents()
            if NSPasteboard.general.setString(text, forType: .string) {
                handed = HandedStep(key: key, via: .copied)
            } else {
                report("コピーできませんでした。もう一度押してください。", release: release)
            }
        case .open:
            guard let folder = ask.folder else { return }
            if NSWorkspace.shared.open(URL(fileURLWithPath: folder, isDirectory: true)) {
                handed = HandedStep(key: key, via: .opened)
            } else {
                report("フォルダを開けませんでした。", release: release)
            }
        case .done:
            handed = nil
            startRun(handsFree(release, toStore: false))
        }
    }

    /// 配信エンジンを通らない操作の結果を、その版の上に出す。
    private func report(_ text: String, release: SharedRelease) {
        message = text
        messageRelease = release.id
    }

    private func currentPhase(_ release: SharedRelease) -> String? {
        release.workflow.flatMap { selectedPhase ?? $0.default_phase }
    }

    private var journeySubject: JourneyRail.Subject? {
        selected.map { release in
            let phase = currentPhase(release)
            return JourneyRail.Subject(phase: phase, journey: phase.flatMap { release.workflow?.journey?[$0] },
                                       screenshots: release.checks?.first { $0.name == "screenshots" }?.state)
        }
    }

    /// 操作の結果の文も同じく、その版を見ているときだけ出す。別の版のビルドの失敗を、選び直した版の上に残さない。
    private var visibleMessage: String? {
        guard let message, messageRelease == nil || messageRelease == selectedID else { return nil }
        return message
    }

    /// 終わった操作の1行は、その版を見ているときだけ出す。
    private var visibleActivity: JourneyActivity? {
        guard let activity, activity.state == .running || activity.release == nil || activity.release == selectedID else { return nil }
        return activity
    }

    private func openStage(_ key: String) {
        guard let release = selected else { return }
        let testing = release.testing != nil && currentPhase(release) != "production"
        let section = ["setup": "section-registration", "preflight": "section-checks", "prepare": "section-checks",
                       "screenshots": "section-screenshots",
                       "build": "section-build", "test": testing ? "section-test" : "section-tasks",
                       "review": "section-build", "publish": "section-store"][key] ?? "section-tasks"
        move(to: section)
    }

    /// 次の一手の正本は `journey.next`。古い出力では工程一覧の先頭を使う。
    private func orderedSteps(_ release: SharedRelease, phase: String?) -> (intake: Bool, next: HandoffStep?, steps: [HandoffStep]) {
        let steps = phase.flatMap { release.workflow?.phases[$0] } ?? []
        guard let journey = phase.flatMap({ release.workflow?.journey?[$0] }) else {
            let unanswered = release.intake.map { $0.saved_at == nil } ?? false
            return (unanswered, unanswered ? nil : steps.first, steps)
        }
        guard let next = journey.next else { return (false, steps.first, steps) }
        if next.code == "intake" { return (release.intake != nil, nil, steps) }
        guard let index = steps.firstIndex(where: { $0.code == next.code && $0.device == next.device }) else {
            return (false, next.step, steps)
        }
        var ordered = steps
        let chosen = ordered.remove(at: index)
        return (false, chosen, [chosen] + ordered)
    }

    private func move(to target: String, step: String? = nil) {
        if target != "section-next" { showDetails = true }
        jump = Jump(target: target, step: step, request: jump.request + 1)
    }

    @ViewBuilder private func details(_ release: SharedRelease) -> some View {
        HStack(alignment: .firstTextBaseline) {
            Text(aliases[release.id] ?? release.app).font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
                .launchTowerCheckID("release-detail-\(release.id)")
            Button("別名を付ける…", systemImage: "pencil") { aliasTarget = AliasTarget(id: release.id, name: release.app) }
                .labelStyle(SquareIconLabel()).buttonStyle(.borderless).help("別名を付ける")
        }
        Text("\(release.platformTitle)　\(release.version)（ビルド \(release.build)）")
            .foregroundStyle(Color.subtle)
        let phase = currentPhase(release)
        let (askIntake, nextStep, steps) = orderedSteps(release, phase: phase)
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
        nextAction(release, phase: phase, step: nextStep, askIntake: askIntake)
            .jumpHighlight(highlighted == "section-next")
            .id("section-next")
            .launchTowerCheckID("section-next")
        DisclosureGroup("詳細と操作", isExpanded: $showDetails) {
            VStack(alignment: .leading, spacing: 18) {
                moreDetails(release, phase: phase, steps: steps)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.top, 12)
        }
        .launchTowerCheckID("release-details")
    }

    /// The one thing to do now. Everything else lives under 詳細と操作.
    @ViewBuilder private func nextAction(_ release: SharedRelease, phase: String?, step: HandoffStep?, askIntake: Bool) -> some View {
        // 残りの作業がないときは、完了済みの項目を「次にすること」として出さない。
        let finished = !askIntake && (step.map { $0.state == "complete" } ?? false)
        WorkCard(title: finished ? "状況" : "次にすること") {
            if finished {
                Text(phase == "production" ? "本番配信は完了しています" : "テスト配信は完了しています").font(.title3.bold())
                    .launchTowerCheckID("next-finished")
            } else if askIntake, let intake = release.intake {
                Text("最初の質問に答える").font(.title3.bold())
                Button("質問に答える…") { openIntake(intake, release: release) }
                    .buttonStyle(.borderedProminent).tint(.launchTowerFill).controlSize(.large)
                    .launchTowerCheckID("intake-edit")
            } else if let step {
                Text([stepTitle(step), step.device].compactMap { $0 }.joined(separator: " · ")).font(.title3.bold())
                    .launchTowerCheckID("next-title-\(step.id)")
                Text(step.reason).foregroundStyle(Color.subtle).textSelection(.enabled)
                    .lineLimit(showFullReason ? nil : 3)
                if step.reason.count > 120 || step.reason.split(separator: "\n").count > 3 {
                    Button(showFullReason ? "短く表示" : "全文を表示") { showFullReason.toggle() }
                        .buttonStyle(.link)
                }
                Text("やること: \(step.resume_when)").textSelection(.enabled)
                primaryButton(release, phase: phase, step: step)
                if step.category == "store_wait" { watchToggle }
            } else {
                Text(release.next ?? "").font(.title3.bold())
            }
            if !finished {
                Divider()
                FittingRow {
                    Button("自動で進める") { startRun(handsFree(release, toStore: false)) }
                        .help("このアプリの進行中の全バージョンで、点検とビルドを続けて行います。ストアには何も送りません。")
                        .launchTowerCheckID("go-run")
                    Button("ストアの下書きまで進める…") { storeRun = handsFree(release, toStore: true) }
                        .launchTowerCheckID("go-store")
                }
            }
        }
        .disabled(busy)
    }

    private func handsFree(_ release: SharedRelease, toStore: Bool) -> HandsFreeRun {
        HandsFreeRun(app: HandsFreeRun.app(of: release.id), name: aliases[release.id] ?? release.app, toStore: toStore)
    }

    private func startRun(_ run: HandsFreeRun) {
        ReleaseNotice.allow()
        perform(run.arguments)
    }

    /// 追加した版が一覧に出たら選び、点検とビルドを始める。ストアには接続しない。
    private func startRegistered() {
        guard !busy, let first = registered.first(where: { id in releases.contains { $0.id == id } }) else { return }
        registered = []
        selectedID = first
        showList = false
        ReleaseNotice.allow()
        perform(["go", HandsFreeRun.app(of: first)])
    }

    private var watchToggle: some View {
        VStack(alignment: .leading, spacing: 4) {
            Toggle("30分ごとに状態を読み取り、変わったら通知する", isOn: $watchStore)
                .launchTowerCheckID("watch-store")
            Text(watchNote ?? "このアプリを開いている間だけ読み取ります。ストアには何も送りません。")
                .font(.caption).foregroundStyle(Color.subtle)
        }
        .onChange(of: watchStore) { _, on in if on { ReleaseNotice.allow() } }
    }

    /// ストアの処理や審査を待っている版。
    private var waiting: [(id: String, phase: String)] {
        releases.compactMap { release in
            guard let phase = release.workflow?.default_phase,
                  orderedSteps(release, phase: phase).next?.category == "store_wait" else { return nil }
            return (release.id, phase)
        }
    }

    private var watchKey: String {
        watchStore ? waiting.map { "\($0.id)#\($0.phase)" }.joined(separator: "\n") : ""
    }

    private func watch() async {
        guard !watchKey.isEmpty else { return }
        while !Task.isCancelled {
            try? await Task.sleep(for: StoreWatch.interval)
            // 実行中の操作があれば、終わるのを待つ。
            while busy, !Task.isCancelled { try? await Task.sleep(for: .seconds(30)) }
            guard !Task.isCancelled else { return }
            readWaiting(waiting)
        }
    }

    /// 待っている版の状態を読み取る。読み取りで待ちの顔ぶれが変わると見張りは作り直されるので、ここは独立した仕事にする。
    private func readWaiting(_ targets: [(id: String, phase: String)]) {
        guard !busy, !targets.isEmpty else { return }
        busy = true
        let script = Bundle.main.resourceURL?
            .appendingPathComponent("LaunchTowerTools/delivery/launchtower.py").path ?? ""
        let folder = workspace.path
        Task {
            defer {
                busy = false
                if listQueue.take() { reloadQueuedList() }
            }
            var problem: String?
            for target in targets {
                let arguments = ["resume", target.id, "--phase", target.phase, "--store"]
                let data = try? await Task.detached { try Self.call(script, folder, arguments) }.value
                let answer = data.flatMap { try? JSONDecoder().decode(SharedResponse.self, from: $0) }
                guard let result = answer?.resume, let release = releases.first(where: { $0.id == target.id }) else {
                    problem = answer?.error ?? "ストアの状態を読み取れませんでした。"
                    continue
                }
                if let issue = result.local_issue { problem = issue }
                let before = status(release).label
                apply(result)
                guard let now = releases.first(where: { $0.id == target.id }),
                      let text = StoreWatch.notice(app: aliases[now.id] ?? now.app, version: now.version,
                                                   before: before, after: status(now).label) else { continue }
                ReleaseNotice.post(title: "配信の状態が変わりました", body: text)
            }
            let time = Date().formatted(date: .omitted, time: .shortened)
            watchNote = problem.map { "\(time) に読み取れませんでした: \($0)" } ?? "最後に読み取った時刻 \(time)"
        }
    }

    private func apply(_ result: SharedResponse.Resumed) {
        guard let index = releases.firstIndex(where: { $0.id == result.id }) else { return }
        releases[index].workflow = result.workflow
        releases[index].readbacks = result.readbacks
        releases[index].checks = result.checks
        releases[index].start_checks = result.environment
        releases[index].store_conditions = result.store_conditions
        releases[index].testing = result.testing ?? releases[index].testing
        // Refresh reconciled request states without initiating a second store call.
        releases[index].operations = result.operations ?? releases[index].operations
    }

    private func stepTitle(_ step: HandoffStep) -> String {
        stepTitle(code: step.code, title: step.title)
    }

    private func stepTitle(code: String, title: String) -> String {
        ["source", "metadata", "artifact", "storefront"].contains(code) ? checkTitle(code) : title
    }

    /// 理由コードごとに、その場で進められる操作を1つ出す。
    @ViewBuilder private func storeButtons(_ release: SharedRelease, phase: String?) -> some View {
        if let phase {
            Button("ストアの状態を確認") { perform(["resume", release.id, "--phase", phase, "--store"]) }
            if release.platform != "macos" {
                Button("端末のバージョンを確認…") { openDeviceRead(release, phase: phase) }
            }
        }
        if let console = release.console { Link("公式画面を開く", destination: console) }
    }

    /// `quiet` は、待つだけの場面（シンプル表示のストア待ち）で主ボタンの見た目にしないために使う。
    @ViewBuilder private func primaryButton(_ release: SharedRelease, phase: String?, step: HandoffStep,
                                            quiet: Bool = false) -> some View {
        let command = step.command ?? []
        Group {
            if let runLabel = DeliveryCommandText.runLabel(command, category: step.category) {
                Button(runLabel) { perform(command) }
            } else if command.first == "approval-packet" {
                Button("内容を確認…") { openPacket(release, action: command.last ?? "submit") }
            } else if step.code == "artifact" {
                Button("アプリをビルド") { perform(["build", release.id]) }
            } else if ["source", "metadata", "screenshots", "build_preflight", "conditions", "local_audits"].contains(step.code) {
                Button("自動チェックを実行") { perform(["prepare", release.id]) }
                    .launchTowerCheckID("resume-run")
            } else if ["account", "device", "declarations", "checklist", "storefront"].contains(step.code) {
                Button("確認結果を記録…") { openEvidence(step.code) }
            } else if step.code == "publication", !release.publicationRegions.isEmpty {
                Button("確認結果を記録…") { openEvidence("publication") }
            } else if phase == "test", let stage = TestStage(rawValue: step.code), stage != .distribution, release.testing != nil {
                Button("結果を記録…") { testEntry = TestEntryTarget(release: release.id, stage: stage, device: step.device) }
                    .launchTowerCheckID("next-record")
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
                // シンプル表示から押したときは、今までの画面に切り替えてから開く。
                Button("詳細と操作を開く") { simple = false; showDetails = true }
            }
        }
        .modifier(NextButtonLook(quiet: quiet))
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
        detailSection("作業の一覧", id: "section-tasks") {
            ResumePane(steps: steps, history: release.readbacks?.history ?? [],
                       // 中央の「次にすること」に同じ作業が出ていれば、先頭の行は要約だけにする。
                       firstShownAbove: steps.first.map { $0.id == orderedSteps(release, phase: phase).next?.id } ?? false,
                       focus: jump.step, request: jump.step == nil ? 0 : jump.request) { arguments in
                perform(arguments)
            }
            .disabled(busy)
        }
        if let testing = release.testing, phase != "production" {
            Divider()
            TestingPane(testing: testing, releaseID: release.id, app: release.app, version: release.version,
                        build: release.build, busy: busy, save: perform)
                .id(release.id)
                .jumpHighlight(highlighted == "section-test")
                .id("section-test")
                .launchTowerCheckID("section-test")
        }
        Divider()
        detailSection("ストアと端末の状態", id: "section-store") {
            FittingRow { storeButtons(release, phase: phase) }
            .disabled(busy)
        }
        Divider()
        detailSection("ビルドと提出", id: "section-build") {
            FittingRow {
                Button("アプリをビルド") { perform(["build", release.id]) }
                if release.track == "production" {
                    Button("本番の確認票…") { openPacket(release, action: "submit") }
                        .launchTowerCheckID("approval-packet")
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
        detailSection("登録内容", id: "section-registration") {
            HStack {
                if let intake = release.intake, intake.saved_at != nil {
                    Button("最初の質問の回答を編集…") { openIntake(intake, release: release) }
                        .launchTowerCheckID("intake-edit")
                }
                Button("ストア側のIDを登録…") {
                    if let app = release.id.split(separator: "/").first { storeIdsApp = StoreIdsTarget(id: String(app)) }
                }
                Button("あとで答える質問に答える…") {
                    if let app = release.id.split(separator: "/").first { missingApp = StoreIdsTarget(id: String(app)) }
                }
                .launchTowerCheckID("missing-questions")
            }
            .disabled(busy)
            if release.intake?.saved_at != nil && release.intake?.needsReview == true {
                Text("登録した設定が変わっています。回答を見直してください。")
                    .font(.callout).foregroundStyle(Color.subtle)
            }
        }
        Divider()
        detailSection("チェック結果", id: "section-checks") {
            FittingRow {
                Button("自動チェックをやり直す") { perform(["prepare", release.id]) }
                Button("確認結果を記録…") { openEvidence("account") }
                Button("始める前の確認…") { openPreflight(release) }
                    .launchTowerCheckID("preflight-open")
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
        // 撮影と取り込みができるのは iOS と Google Play の対象版だけ（device-capture）。
        if ["ios", "android"].contains(release.platform) || !(release.images ?? []).isEmpty {
            Divider()
            detailSection("掲載画像", id: "section-screenshots") {
                if ["ios", "android"].contains(release.platform) {
                    ScreenshotRouteList(checkState: release.checks?.first { $0.name == "screenshots" }?.state,
                                        releaseID: release.id, platform: release.platform)
                }
                if let images = release.images, !images.isEmpty {
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 110), spacing: 12)], spacing: 12) {
                        ForEach(images) { item in
                            VStack {
                                AsyncThumbnail(path: item.path, height: 106, maxPixelSize: 220, revision: releasesRevision,
                                               accessibilityLabel: "\(item.locale) \(item.slot) \(item.order)枚目")
                                Text("\(item.locale) · \(item.slot) · \(item.order)").font(.caption)
                            }
                        }
                    }
                }
            }
        }
    }

    private func detailSection(_ title: String, id: String? = nil, @ViewBuilder content: () -> some View) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            if let id {
                Text(title).font(.headline).accessibilityAddTraits(.isHeader).id(id).launchTowerCheckID(id)
            } else {
                Text(title).font(.headline).accessibilityAddTraits(.isHeader)
            }
            content()
        }
        .jumpHighlight(id != nil && highlighted == id)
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
                Button("審査に提出する内容を表示…") { perform(["submit", release.id]) }
                Button("公開する内容を表示…") { perform(["publish", release.id]) }
                // ストアへすぐ送るので、メニュー1回では実行しない。アプリ名・版・送信先を示す確認を挟む。
                if (release.operations ?? []).contains(where: { $0.action == "authorization-submit" && $0.state == "approved" }) {
                    Button("保存した承認で審査に提出…") { storedApproval = confirmation(release, action: "submit") }
                }
                if (release.operations ?? []).contains(where: { $0.action == "authorization-publish" && $0.state == "approved" }) {
                    Button("保存した承認で公開する…") { storedApproval = confirmation(release, action: "publish") }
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

    private func confirmation(_ release: SharedRelease, action: String) -> StoredApprovalConfirmation {
        StoredApprovalConfirmation(releaseID: release.id, action: action, app: aliases[release.id] ?? release.app,
                                   version: release.version, build: release.build, platform: release.platform,
                                   platformTitle: release.platformTitle)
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
                    if let advice = check.rulesUpdated {
                        Text(advice.message).font(.caption).foregroundStyle(Color.subtle)
                    }
                    if let counts = check.findingCounts {
                        Text(counts.summary).font(.caption).foregroundStyle(Color.subtle)
                        if counts.resolved > 0 {
                            Text("確認済みの指摘 \(counts.resolved)件")
                                .font(.caption).foregroundStyle(Color.subtle)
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
        .launchTowerCheckID("store-conditions")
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
            "account": "アカウントと権限", "device": "対象バージョンの実機確認", "declarations": "申告",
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

    /// 一覧を読めなかったとき。空の案内は出さず、読めなかったことと読み直しだけを示す。
    @ViewBuilder private func listUnavailable(_ reason: String) -> some View {
        Label("アプリ一覧を読み込めません", systemImage: "exclamationmark.triangle")
            .font(.title2.bold())
            .accessibilityAddTraits(.isHeader)
            .launchTowerCheckID("list-unavailable")
        Text(reason).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
        Text("読み込みに失敗しても、保存したデータは消していません。").foregroundStyle(Color.subtle)
        if DeveloperToolsInstallButton.applies(to: reason) { DeveloperToolsInstallButton() }
        Button("読み込みを再試行", systemImage: "arrow.clockwise") { perform(["list"]) }
            .buttonStyle(.borderedProminent).tint(.launchTowerFill)
            .disabled(busy)
            .launchTowerCheckID("list-retry")
    }

    /// 一覧の読み込みに失敗した。案件が手元にあれば残して知らせ、なければ理由は中央の表示だけに出す。
    private func listFailed(_ reason: String) {
        listLoad.failed(reason)
        message = releases.isEmpty ? nil : reason + "\n表示しているのは、前に読み込んだ一覧です。"
    }

    private func perform(_ arguments: [String], onFinish: ((String?) -> Void)? = nil) {
        perform(arguments, inlineReview: false, onFinish: onFinish)
    }

    private func perform(_ arguments: [String], inlineReview: Bool, onFinish: ((String?) -> Void)? = nil) {
        if arguments == ["list"], !listQueue.request(whileBusy: busy) {
            // 実行中に来た読み直し（追加したアプリの反映など）は捨てずに、終わった後に行う。
            return
        }
        guard !busy else {
            onFinish?("実行中の処理が終わってから保存してください。")
            return
        }
        busy = true
        message = nil
        buildLog = nil
        let control = LaunchTowerCallControl()
        runningControl = control
        cancelling = false
        var running = JourneyActivity(arguments: arguments)
        activity = running
        // `go` はアプリ全体の操作。今見ている版がそのアプリのものなら、結果はその版の上に出す。
        messageRelease = running.release
            ?? (arguments[0] == "go" ? selectedID.flatMap { HandsFreeRun.app(of: $0) == arguments[1] ? $0 : nil } : nil)
        let checkingPreflight = arguments[0] == "preflight"
        let checkingPacket = arguments[0] == "approval-packet"
        let savingIntake = arguments[0] == "intake"
        if savingIntake { intakeError = nil }
        if checkingPreflight { preflightError = nil }
        if checkingPacket { packetError = nil }
        let script = Bundle.main.resourceURL?
            .appendingPathComponent("LaunchTowerTools/delivery/launchtower.py").path ?? ""
        let folder = workspace.path
        // 続けて行う作業（`go` と `resume`）は、どの部分が始まったかを途中で受け取り、シンプル表示の言葉にする。
        stage = nil
        let stages: AsyncStream<SimpleStatus.Stage>.Continuation?
        let onProgress: (@Sendable (String, String?) -> Void)?
        if ["go", "resume"].contains(arguments[0]) {
            let (notes, feed) = AsyncStream.makeStream(of: SimpleStatus.Stage.self, bufferingPolicy: .bufferingNewest(1))
            stages = feed
            onProgress = { name, release in _ = feed.yield(SimpleStatus.Stage(name: name, release: release)) }
            // 終わった操作の知らせが遅れて届いても、次の操作の表示にしない。
            Task { for await note in notes where runningControl === control { stage = note } }
        } else {
            stages = nil
            onProgress = nil
        }
        Task {
            // 途中で抜けた場合も含め、成否が分からないままの「実行中」を残さない。
            var outcome = JourneyActivity.State.failed
            defer {
                stages?.finish()
                stage = nil
                running.state = outcome
                activity = arguments == ["list"] && outcome == .finished ? nil : running
                // 時間のかかる作業は、ほかのアプリを見ている間に終わったら知らせる。本人が中止したときは出さない。
                if !cancelling, !NSApp.isActive, ["go", "build"].contains(arguments[0]) {
                    ReleaseNotice.post(title: running.text, body: message?.components(separatedBy: "\n").first ?? "")
                }
                runningControl = nil
                cancelling = false
                busy = false
                if listQueue.take() { reloadQueuedList() }
            }
            do {
                let first: Data
                do {
                    first = try await Task.detached {
                        try Self.call(script, folder, arguments, control: control, onProgress: onProgress)
                    }.value
                } catch {
                    throw EngineFailure.launch
                }
                guard let decoded = try? JSONDecoder().decode(SharedResponse.self, from: first) else {
                    throw EngineFailure.unreadable
                }
                outcome = decoded.error != nil ? .failed : decoded.state == "approval_changed" ? .notRun : .finished
                if savingIntake, let error = decoded.error {
                    intakeError = error
                    return
                }
                if checkingPreflight {
                    preflightError = decoded.error
                    if let result = decoded.preflight { preflightReport = result }
                    return
                }
                if inlineReview {
                    guard simple, let selectedID, selectedID == arguments[1] else { return }
                    if let error = decoded.error {
                        review = nil
                        message = error
                        return
                    }
                    if checkingPacket, let packet = decoded.approval_packet, packet.hasReviewContent,
                       packet.review_summary != nil {
                        review = InlineReview(releaseID: arguments[1], local: packet)
                        return
                    }
                    // 確認だけの応答に限る。保存済みの承認を使う呼び出しは行わない。
                    guard arguments == ["submit", selectedID], let current = review, current.releaseID == selectedID,
                          decoded.state == "confirmation_required", let digest = decoded.confirmation, !digest.isEmpty,
                          let approval = try? Approval(arguments: arguments, digest: digest, response: first),
                          let packet = approval.packet, packet.hasReviewContent,
                          Set(current.local.sections.map(\.id)).isSubset(of: Set(packet.sections.map(\.id))) else {
                        review = nil
                        outcome = .failed
                        message = DeliveryCommandText.sendingResult("submit", state: decoded.state)
                            ?? "確認票を読み取れませんでした。詳細で状態を確認してください。"
                        return
                    }
                    review?.confirmation = approval
                    return
                }
                if checkingPacket {
                    packetError = decoded.error
                    if let report = decoded.approval_packet { packetReport = report }
                    return
                }
                buildLog = decoded.build_stop?.log ?? decoded.go?.log ?? decoded.resume?.progress?.compactMap(\.log).first
                if arguments[0] == "resume" {
                    message = decoded.error ?? decoded.resume?.local_issue ?? decoded.resume?.message
                        ?? decoded.resume?.progress?.compactMap(\.message).first
                    if let result = decoded.resume { apply(result) }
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
                        // 打ち上げ状態も保存後の内容に合わせる（対象1案件のみ取得）。
                        if let data = try? await Task.detached(operation: { try Self.call(script, folder, ["status", arguments[1]]) }).value,
                           let updated = try? JSONDecoder().decode(SharedRelease.self, from: data) {
                            releases[index].workflow?.flight = updated.workflow?.flight
                            releases[index].workflow?.journey = updated.workflow?.journey
                            if let phase = updated.workflow?.default_phase { releases[index].workflow?.default_phase = phase }
                        }
                        onFinish(nil)
                    } else {
                        outcome = .failed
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
                    pending = try Approval(arguments: arguments, digest: digest, response: first,
                                           changed: decoded.state == "approval_changed")
                } else if let report = decoded.go {
                    message = report.summary
                } else if arguments[0] == "verify-publication" {
                    message = decoded.error ?? decoded.message
                } else if ["store-status", "review-draft", "draft", "upload-build"].contains(arguments[0]) ||
                            (["submit", "publish"].contains(arguments[0]) && decoded.error == nil) {
                    message = decoded.error ?? DeliveryCommandText.sendingResult(arguments[0], state: decoded.state)
                        ?? String(decoding: first, as: UTF8.self)
                }
                let directReleaseCommands: Set<String> = [
                    "attest", "check", "build", "qa", "capture", "review-finding", "import-qa", "prepare"
                ]
                let singleReleaseCommands: Set<String> = [
                    "intake", "submit", "publish", "store-status", "review-draft", "draft",
                    "upload-build", "verify-publication", "record-readback"
                ]
                let oneRelease = arguments.count >= 2 && releases.contains(where: { $0.id == arguments[1] })
                if arguments[0] == "list" {
                    // 応答が途切れたなどで一覧がないときは、いまの表示を消さない。
                    if decoded.error == nil, let fresh = decoded.releases {
                        releases = fresh
                        listLoad.succeeded()
                        listedStamp = WorkspaceDatabaseStamp.read(workspace: workspace)
                    } else {
                        listFailed(decoded.error
                            ?? LaunchTowerBridge.unknownOutcomeMessage(.unreadable, arguments: arguments))
                    }
                } else if oneRelease,
                          let index = releases.firstIndex(where: { $0.id == arguments[1] }),
                          directReleaseCommands.contains(arguments[0]),
                          decoded.error == nil,
                          var updated = try? JSONDecoder().decode(SharedRelease.self, from: first) {
                    updated.start_checks = updated.start_checks ?? releases[index].start_checks
                    releases[index] = updated
                } else if oneRelease,
                          directReleaseCommands.contains(arguments[0]) || singleReleaseCommands.contains(arguments[0]),
                          let result = try? await Task.detached(operation: { try Self.call(script, folder, ["status", arguments[1]]) }).value,
                          var updated = try? JSONDecoder().decode(SharedRelease.self, from: result),
                          updated.id == arguments[1],
                          let index = releases.firstIndex(where: { $0.id == arguments[1] }) {
                    updated.start_checks = decoded.resume?.environment ?? updated.start_checks ?? releases[index].start_checks
                    releases[index] = updated
                } else {
                    // 1件の読み直しができなかったときも、全件の読み直しで表示を実際の状態に合わせる。
                    switch await Self.readList(script, folder) {
                    case .success(let fresh):
                        releases = fresh
                        listLoad.succeeded()
                        listedStamp = WorkspaceDatabaseStamp.read(workspace: workspace)
                    case .failure(let failure):
                        listLoad.failed(failure.reason)
                        // 操作そのものは終わっている。一覧だけ古いままかもしれないことを、操作の結果に添えて伝える。
                        let stale = "操作は終わりましたが、一覧を読み直せませんでした。表示が古い可能性があります。一覧を読み直してください。"
                        message = [message, stale].compactMap { $0 }.joined(separator: "\n")
                    }
                }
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
                outcome = .failed
                // 起動できなかった（実行していない）のか、動いたが応答を読めなかった（結果が分からない）のかを分けて伝える。
                let error = (error as? EngineFailure) == .launch
                    ? LaunchTowerBridge.launchFailureMessage
                    : LaunchTowerBridge.unknownOutcomeMessage(.unreadable, arguments: arguments)
                if inlineReview {
                    review = nil
                    message = error
                } else if savingIntake {
                    intakeError = error
                } else if checkingPreflight {
                    preflightError = error
                } else if checkingPacket {
                    packetError = error
                } else if let onFinish {
                    onFinish(error)
                } else if arguments == ["list"] {
                    listFailed(error)
                } else {
                    message = error
                }
            }
        }
    }

    private enum EngineFailure: Error {
        case launch, unreadable
    }

    /// 実行中に予約された一覧の読み直し。直前の操作の結果（メッセージと直前の操作の1行）は消さない。
    private func reloadQueuedList() {
        guard !busy else {
            _ = listQueue.request(whileBusy: true)
            return
        }
        busy = true
        let script = Bundle.main.resourceURL?
            .appendingPathComponent("LaunchTowerTools/delivery/launchtower.py").path ?? ""
        let folder = workspace.path
        Task {
            defer {
                busy = false
                if listQueue.take() { reloadQueuedList() }
            }
            switch await Self.readList(script, folder) {
            case .success(let fresh):
                releases = fresh
                listLoad.succeeded()
                listedStamp = WorkspaceDatabaseStamp.read(workspace: workspace)
                if selectedID == nil || !releases.contains(where: { $0.id == selectedID }) {
                    selectedID = releases.first?.id
                }
            case .failure(let failure):
                listLoad.failed(failure.reason)
                let stale = "一覧を読み直せませんでした。表示が古い可能性があります。一覧を読み直してください。"
                message = [message, stale].compactMap { $0 }.joined(separator: "\n")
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

    private nonisolated static func call(_ script: String, _ folder: String, _ arguments: [String],
                                         control: LaunchTowerCallControl? = nil,
                                         onProgress: (@Sendable (String, String?) -> Void)? = nil) throws -> Data {
        try LaunchTowerBridge.shared.call(script: script, workspace: folder, arguments: arguments, control: control,
                                          onProgress: onProgress)
    }

    private struct ListFailure: Error {
        let reason: String
    }

    /// 一覧だけを読む。読めないときは、起動できなかったのか、応答を読み取れなかったのかを分けて返す。
    private nonisolated static func readList(_ script: String, _ folder: String) async -> Result<[SharedRelease], ListFailure> {
        await Task.detached { () -> Result<[SharedRelease], ListFailure> in
            guard let data = try? call(script, folder, ["list"]) else {
                return .failure(ListFailure(reason: LaunchTowerBridge.launchFailureMessage))
            }
            let response = try? JSONDecoder().decode(SharedResponse.self, from: data)
            if let response, response.error == nil, let releases = response.releases { return .success(releases) }
            return .failure(ListFailure(reason: response?.error
                ?? LaunchTowerBridge.unknownOutcomeMessage(.unreadable, arguments: ["list"])))
        }.value
    }
}

/// 掲載画像のサムネイルをバックグラウンドでダウンサンプリング・キャッシュして表示する。
private struct AsyncThumbnail: View {
    let path: String
    let height: CGFloat
    let maxPixelSize: Int
    /// 一覧を読み直すたびに変わる番号。撮り直しで同じパスの画像が変わっても読み直す。
    let revision: Int
    let accessibilityLabel: String
    @State private var image: NSImage?

    var body: some View {
        Group {
            if let image {
                Image(nsImage: image)
                    .resizable()
                    .scaledToFit()
                    .frame(height: height)
                    .accessibilityLabel(accessibilityLabel)
            } else {
                RoundedRectangle(cornerRadius: 6)
                    .fill(Color.secondary.opacity(0.08))
                    .frame(height: height)
                    .accessibilityHidden(true)
            }
        }
        // ファイルの更新時刻と大きさは、描画の中ではなく、バックグラウンドの読み込みの中で調べる
        // （ThumbnailCache はそれをキャッシュのキーに含める。変わっていなければキャッシュを返す）。
        .task(id: "\(revision)|\(path)") {
            let loaded = await ThumbnailCache.shared.load(path: path, maxPixelSize: maxPixelSize)
            if loaded !== image { image = loaded }
        }
    }
}

private extension View {
    /// 現在地から移動した先を一時的に見分けられるようにする。
    func jumpHighlight(_ on: Bool) -> some View {
        padding(on ? 8 : 0)
            .background(on ? Color.accentColor.opacity(0.15) : Color.clear, in: RoundedRectangle(cornerRadius: 8))
    }
}
