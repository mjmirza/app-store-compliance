import Foundation

/// 保存先（案件の台帳などを置くフォルダ）の場所の決め方。delivery/workspace_location.py と同じ規則で、
/// アプリとエンジンが違うフォルダを見ないようにする。
///
/// 1. 環境変数 LAUNCHTOWER_WORKSPACE_DIR（旧名 STOREGATE_WORKSPACE_DIR）が指す場所。
/// 2. 新しい保存先 `LaunchTower` に記録がある。
/// 3. 旧保存先 `StoreGate` に記録がある（`migrate-workspace` で移すまでそのまま使う）。
/// 4. どちらにも無ければ新しい保存先。
///
/// 「記録がある」は、フォルダがあるかでなく、台帳・案件一覧・導入案内の状態・移行の印のどれかのファイルがあるかで決める。
/// 空のフォルダが先にできても、旧保存先の記録が消えたように見せないため。
enum WorkspaceLocation {
    static let name = "LaunchTower"
    static let legacyName = "StoreGate"
    static let sampleName = "LaunchTower Prototype"
    static let legacySampleName = "StoreGate Prototype"
    static let dataFiles = ["delivery.sqlite3", "delivery-workspace.json", "onboarding-state.json", "list-order.json",
                            ".migrated-from-storegate.json"]
    static let sampleFiles = ["release-progress.json"]

    /// 保存先を差し替える環境変数。LAUNCHTOWER_WORKSPACE_DIR を先に読み、無ければ旧名の STOREGATE_WORKSPACE_DIR を読む。
    static func override(_ environment: [String: String]) -> URL? {
        let path = ["LAUNCHTOWER_WORKSPACE_DIR", "STOREGATE_WORKSPACE_DIR"]
            .compactMap { environment[$0] }
            .first { !$0.trimmingCharacters(in: .whitespaces).isEmpty }
        return path.map { URL(fileURLWithPath: $0, isDirectory: true) }
    }

    static func hasData(_ folder: URL, files: [String], fileManager: FileManager = .default) -> Bool {
        var isDirectory: ObjCBool = false
        guard fileManager.fileExists(atPath: folder.path, isDirectory: &isDirectory), isDirectory.boolValue else { return false }
        return files.contains { fileManager.fileExists(atPath: folder.appendingPathComponent($0).path) }
    }

    static func workspace(environment: [String: String] = ProcessInfo.processInfo.environment,
                          support: URL = .applicationSupportDirectory, fileManager: FileManager = .default) -> URL {
        if let chosen = override(environment) { return chosen }
        let new = support.appendingPathComponent(name, isDirectory: true)
        let old = support.appendingPathComponent(legacyName, isDirectory: true)
        if hasData(new, files: dataFiles, fileManager: fileManager) { return new }
        if hasData(old, files: dataFiles, fileManager: fileManager) { return old }
        return new
    }

    static func sample(environment: [String: String] = ProcessInfo.processInfo.environment,
                       support: URL = .applicationSupportDirectory, fileManager: FileManager = .default) -> URL {
        if let chosen = override(environment) { return chosen }
        let new = support.appendingPathComponent(sampleName, isDirectory: true)
        let old = support.appendingPathComponent(legacySampleName, isDirectory: true)
        if hasData(new, files: sampleFiles, fileManager: fileManager) { return new }
        if hasData(old, files: sampleFiles, fileManager: fileManager) { return old }
        return new
    }

    static func workspaceFile(environment: [String: String] = ProcessInfo.processInfo.environment,
                              support: URL = .applicationSupportDirectory, fileManager: FileManager = .default) -> URL {
        workspace(environment: environment, support: support, fileManager: fileManager)
            .appendingPathComponent("delivery-workspace.json")
    }

    static func sampleFile(environment: [String: String] = ProcessInfo.processInfo.environment,
                           support: URL = .applicationSupportDirectory, fileManager: FileManager = .default) -> URL {
        sample(environment: environment, support: support, fileManager: fileManager)
            .appendingPathComponent("release-progress.json")
    }
}

/// 改名前のバンドル ID の設定（UserDefaults）から、並べ替えと進行表示の2つだけを新しい ID の設定へ1回だけ引き継ぐ。
/// ウインドウの位置と大きさは、画面の型の名前が変わって引き継げないので対象にしない。
enum LegacyPreferences {
    static let legacyDomain = "io.github.taigashinohara.storegate.prototype"
    static let carriedKeys = ["releaseSort", "showJourneyRail"]
    /// 引き継ぎを済ませた印。新しい設定に何も無くても置くので、2回目以降は旧設定を読まない。
    static let doneKey = "legacyPreferencesCarried"

    /// 引き継いだキーを返す。すでに済んでいれば、また新しい設定にある値は、旧設定で上書きしない。
    @discardableResult
    static func carryOver(from legacy: [String: Any]?, into defaults: UserDefaults) -> [String] {
        guard !defaults.bool(forKey: doneKey) else { return [] }
        var carried: [String] = []
        if let legacy {
            for key in carriedKeys where defaults.object(forKey: key) == nil {
                guard let value = legacy[key] else { continue }
                defaults.set(value, forKey: key)
                carried.append(key)
            }
        }
        defaults.set(true, forKey: doneKey)
        return carried
    }

    static func carryOver(defaults: UserDefaults = .standard) {
        // 設定の旧ドメインと新ドメインが同じ（旧名のビルド）なら、引き継ぐものは無い。
        if let own = Bundle.main.bundleIdentifier, own == legacyDomain { return }
        carryOver(from: UserDefaults.standard.persistentDomain(forName: legacyDomain), into: defaults)
    }
}
