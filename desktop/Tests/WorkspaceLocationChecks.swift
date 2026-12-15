import Foundation

@main
struct WorkspaceLocationChecks {
    static func main() throws {
        let fileManager = FileManager.default
        let root = fileManager.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try fileManager.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? fileManager.removeItem(at: root) }
        let support = root.appendingPathComponent("Application Support", isDirectory: true)
        try fileManager.createDirectory(at: support, withIntermediateDirectories: true)
        let new = support.appendingPathComponent("LaunchTower", isDirectory: true)
        let old = support.appendingPathComponent("StoreGate", isDirectory: true)

        func workspace(_ environment: [String: String] = [:]) -> URL {
            WorkspaceLocation.workspace(environment: environment, support: support)
        }
        func touch(_ folder: URL, _ name: String) throws {
            try fileManager.createDirectory(at: folder, withIntermediateDirectories: true)
            try Data().write(to: folder.appendingPathComponent(name))
        }

        // 何も無ければ新しい保存先。
        precondition(workspace() == new, "A first run uses the new place")
        // 記録の無い旧フォルダは数えない。
        try fileManager.createDirectory(at: old, withIntermediateDirectories: true)
        try Data().write(to: old.appendingPathComponent("stray.txt"))
        precondition(workspace() == new, "An old folder without records does not count")
        // 旧保存先に記録があれば、移行するまでそれを使う。
        try touch(old, "delivery.sqlite3")
        precondition(workspace() == old, "The old place with records keeps being used")
        precondition(WorkspaceLocation.workspaceFile(support: support) == old.appendingPathComponent("delivery-workspace.json"))
        // 空の新フォルダが先にできても、旧保存先の記録を隠さない。
        try fileManager.createDirectory(at: new, withIntermediateDirectories: true)
        precondition(workspace() == old, "An empty new folder does not hide the old records")
        // 新しい保存先に記録ができたら新しい方。
        try touch(new, ".migrated-from-storegate.json")
        precondition(workspace() == new, "The new place wins once it has records")
        // 環境変数が最優先。新名が先、空白は無視して旧名。
        let elsewhere = root.appendingPathComponent("elsewhere").path
        precondition(workspace(["LAUNCHTOWER_WORKSPACE_DIR": elsewhere]).path == elsewhere)
        precondition(workspace(["STOREGATE_WORKSPACE_DIR": elsewhere]).path == elsewhere)
        precondition(workspace(["LAUNCHTOWER_WORKSPACE_DIR": "   ", "STOREGATE_WORKSPACE_DIR": elsewhere]).path == elsewhere)
        precondition(workspace(["LAUNCHTOWER_WORKSPACE_DIR": "/a", "STOREGATE_WORKSPACE_DIR": "/b"]).path == "/a")
        precondition(workspace(["LAUNCHTOWER_WORKSPACE_DIR": ""]) == new)

        // 訓練モードの保存先も同じ規則。
        let sampleNew = support.appendingPathComponent("LaunchTower Prototype", isDirectory: true)
        let sampleOld = support.appendingPathComponent("StoreGate Prototype", isDirectory: true)
        func sample() -> URL { WorkspaceLocation.sample(environment: [:], support: support) }
        precondition(sample() == sampleNew)
        try touch(sampleOld, "release-progress.json")
        precondition(sample() == sampleOld)
        try touch(sampleNew, "release-progress.json")
        precondition(sample() == sampleNew)
        precondition(WorkspaceLocation.sampleFile(environment: [:], support: support)
            == sampleNew.appendingPathComponent("release-progress.json"))

        // 旧バンドル ID の設定からの1回だけの引き継ぎ。
        let suite = "launchtower.checks.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let legacy: [String: Any] = ["releaseSort": "name", "showJourneyRail": false, "NSWindow Frame Main": "0 0 1 1",
                                     "unrelated": 3]
        let carried = LegacyPreferences.carryOver(from: legacy, into: defaults)
        precondition(Set(carried) == ["releaseSort", "showJourneyRail"], "Only the two settings are carried")
        precondition(defaults.string(forKey: "releaseSort") == "name")
        precondition(defaults.object(forKey: "showJourneyRail") as? Bool == false)
        precondition(defaults.object(forKey: "NSWindow Frame Main") == nil && defaults.object(forKey: "unrelated") == nil)
        // 2回目は、旧設定が変わっても、利用者がその後に変えた値を上書きしない。
        defaults.set("date", forKey: "releaseSort")
        precondition(LegacyPreferences.carryOver(from: ["releaseSort": "name"], into: defaults).isEmpty)
        precondition(defaults.string(forKey: "releaseSort") == "date")
        // 旧設定が無くても、済んだ印は置く。
        let empty = UserDefaults(suiteName: suite + ".empty")!
        defer { empty.removePersistentDomain(forName: suite + ".empty") }
        precondition(LegacyPreferences.carryOver(from: nil, into: empty).isEmpty)
        precondition(empty.bool(forKey: LegacyPreferences.doneKey))
        // すでに新しい設定にある値は、初回でも上書きしない。
        let existing = UserDefaults(suiteName: suite + ".existing")!
        defer { existing.removePersistentDomain(forName: suite + ".existing") }
        existing.set("manual", forKey: "releaseSort")
        precondition(Set(LegacyPreferences.carryOver(from: legacy, into: existing)) == ["showJourneyRail"])
        precondition(existing.string(forKey: "releaseSort") == "manual")
        print("WorkspaceLocationChecks passed")
    }
}
