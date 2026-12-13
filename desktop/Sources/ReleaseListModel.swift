import Foundation

/// 一覧の行の状況。色は同じ意味の状態にまとめ、記号と文字を必ず添える。
enum ReleaseTone: Equatable {
    case preparing, attention, hold, approval, waiting, tested, published

    init(flightState: String, label: String) {
        self = switch flightState {
        case "launched": .published
        case "hold": .hold
        case _ where label.contains("要対応"): .attention
        case "go": .approval
        case "countdown", "reviewing", "confirming": .waiting
        case "hopped", "recorded": .tested
        default: .preparing
        }
    }

    init(progress: StoreProgress) {
        self = switch progress {
        case .published: .published
        case .revision: .attention
        case .processing, .reviewQueue, .inReview, .propagation: .waiting
        case .submission, .approved: .approval
        case .upload: .preparing
        }
    }
}

/// 一覧の別名。この Mac の表示だけに使い、ストアや配信エンジンには渡さない。
struct ReleaseAliases {
    let url: URL
    private(set) var values: [String: String] = [:]

    init(url: URL) {
        self.url = url
        if let data = try? Data(contentsOf: url),
           let saved = try? JSONDecoder().decode([String: String].self, from: data) { values = saved }
    }

    subscript(id: String) -> String? { values[id] }

    /// 空にすると別名を外す。保存できなければ表示も変えない。
    mutating func set(_ alias: String, for id: String) -> Bool {
        var next = values
        let trimmed = alias.trimmingCharacters(in: .whitespacesAndNewlines)
        next[id] = trimmed.isEmpty ? nil : trimmed
        // 読めないファイルは上書きしない。
        if let data = try? Data(contentsOf: url), (try? JSONDecoder().decode([String: String].self, from: data)) == nil { return false }
        guard let data = try? JSONEncoder().encode(next), (try? data.write(to: url, options: .atomic)) != nil else { return false }
        values = next
        return true
    }
}

/// 一覧の並べ方。「自分で並べた順」だけが手で動かせる。
enum ReleaseSort: String, CaseIterable {
    case manual, status, name, version

    var title: String {
        switch self {
        case .manual: "自分で並べた順"
        case .status: "状況順（対応が必要なものを先）"
        case .name: "名前順"
        case .version: "バージョンが新しい順"
        }
    }
}

/// 検索と並べ替えに使う、一覧の1件分の値。
struct ReleaseListKey {
    let id: String
    let name: String
    /// 行に見えている文字と、別名を付ける前の名前。
    let text: String
    let version: String
    let build: String
    let tone: ReleaseTone

    /// 空白で区切った語がすべて含まれる行を残す。
    func matches(_ query: String) -> Bool {
        query.split(whereSeparator: \.isWhitespace).allSatisfy { text.localizedStandardContains($0) }
    }
}

enum ReleaseListArrangement {
    private static let urgency: [ReleaseTone] = [.attention, .hold, .approval, .waiting, .preparing, .tested, .published]

    /// 同じ順位の行は、自分で並べた順のままにする。並べた記録がない行は後ろに登録順で置く。
    static func arrange(_ keys: [ReleaseListKey], query: String, sort: ReleaseSort, order: [String]) -> [ReleaseListKey] {
        let place = Dictionary(order.enumerated().map { ($1, $0) }, uniquingKeysWith: { first, _ in first })
        let manual = keys.enumerated().sorted {
            (place[$0.element.id] ?? order.count + $0.offset) < (place[$1.element.id] ?? order.count + $1.offset)
        }.map(\.element)
        let sorted = manual.enumerated().sorted { left, right in
            let a = left.element, b = right.element
            let result: ComparisonResult = switch sort {
            case .manual: .orderedSame
            case .name: a.name.localizedStandardCompare(b.name)
            case .version: "\(b.version) \(b.build)".localizedStandardCompare("\(a.version) \(a.build)")
            case .status:
                compare(urgency.firstIndex(of: a.tone) ?? 0, urgency.firstIndex(of: b.tone) ?? 0)
            }
            return result == .orderedSame ? left.offset < right.offset : result == .orderedAscending
        }.map(\.element)
        return sorted.filter { $0.matches(query) }
    }

    private static func compare(_ a: Int, _ b: Int) -> ComparisonResult {
        a == b ? .orderedSame : a < b ? .orderedAscending : .orderedDescending
    }
}

/// 自分で並べた順。この Mac の表示だけに使う。
struct ReleaseOrder {
    let url: URL
    private(set) var ids: [String] = []

    init(url: URL) {
        self.url = url
        if let data = try? Data(contentsOf: url),
           let saved = try? JSONDecoder().decode([String].self, from: data) { ids = saved }
    }

    /// 保存できなければ表示も変えない。読めないファイルは上書きしない。
    mutating func set(_ next: [String]) -> Bool {
        if let data = try? Data(contentsOf: url), (try? JSONDecoder().decode([String].self, from: data)) == nil { return false }
        guard let data = try? JSONEncoder().encode(next), (try? data.write(to: url, options: .atomic)) != nil else { return false }
        ids = next
        return true
    }
}

/// プロジェクトのフォルダからアプリアイコンの画像を探す。読み取りだけで、見つからなければ nil。
enum AppIconFinder {
    private static let skipped: Set<String> = [
        "node_modules", "build", "Pods", "DerivedData", "vendor", "Carthage",
        "target", "dist", "out", "xcuserdata", "SourcePackages", "__pycache__", "venv",
    ]

    private struct CacheKey: Hashable {
        let folder: String
        let platform: String
    }

    /// 見つからなかった結果も覚える。フォルダ直下の更新時刻が変わったとき、覚えた画像が消えたとき、
    /// 覚えてから `lifetime` 秒たったときは探し直すので、あとから置いたよりよいアイコンもその時間内に拾う。
    private struct CacheEntry {
        let url: URL?
        let rootModified: Date?
        let stored: Date
    }

    private static let cacheLock = NSLock()
    private nonisolated(unsafe) static var cache: [CacheKey: CacheEntry] = [:]
    nonisolated(unsafe) static var lifetime: TimeInterval = 60

    static func clearCache() {
        cacheLock.lock()
        cache.removeAll()
        cacheLock.unlock()
    }

    static func find(folder: String, platform: String) -> URL? {
        guard !folder.isEmpty else { return nil }
        let root = URL(fileURLWithPath: folder, isDirectory: true).resolvingSymlinksInPath()
        let key = CacheKey(folder: root.path, platform: platform)
        let rootModified = (try? root.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate

        cacheLock.lock()
        let cached = cache[key]
        cacheLock.unlock()
        if let cached, cached.rootModified == rootModified, Date().timeIntervalSince(cached.stored) < lifetime,
           cached.url.map({ FileManager.default.fileExists(atPath: $0.path) }) ?? true {
            return cached.url
        }
        let found = search(root: root, platform: platform)
        cacheLock.lock()
        cache[key] = CacheEntry(url: found, rootModified: rootModified, stored: Date())
        cacheLock.unlock()
        return found
    }

    private static func search(root: URL, platform: String) -> URL? {
        guard let walker = FileManager.default.enumerator(at: root, includingPropertiesForKeys: [.isDirectoryKey, .fileSizeKey],
                                                          options: [.skipsHiddenFiles]) else { return nil }
        // 小さいほど優先する。同順位なら大きい画像を使う。
        var best: (url: URL, rank: [Int])?
        var visited = 0
        for case let url as URL in walker {
            visited += 1
            if visited > 20_000 { break }
            let name = url.lastPathComponent
            if skipped.contains(name) || walker.level > 9 { walker.skipDescendants(); continue }
            guard ["png", "webp", "jpg", "jpeg"].contains(url.pathExtension.lowercased()),
                  let kind = priority(of: url, platform: platform) else { continue }
            let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
            let rank = kind + [walker.level, -size]
            if best.map({ rank.lexicographicallyPrecedes($0.rank) }) ?? true { best = (url, rank) }
        }
        return best?.url
    }

    private static func priority(of url: URL, platform: String) -> [Int]? {
        let name = url.deletingPathExtension().lastPathComponent
        let parts = url.pathComponents
        let parent = parts.dropLast().last ?? ""
        if platform == "android" {
            // デバッグ版のアイコンは使わない。
            guard !parts.contains("debug") else { return nil }
            if name == "ic_launcher-playstore" { return [0] }
            guard parent.hasPrefix("mipmap") else { return nil }
            return name == "ic_launcher" ? [1] : name == "ic_launcher_round" ? [2] : nil
        }
        guard parent.hasSuffix(".appiconset"), !parent.contains("Debug") else { return nil }
        let wanted = platform == "macos" ? "macos" : "ios"
        return [parent == "AppIcon.appiconset" ? 0 : 1, parts.contains(wanted) ? 0 : 1]
    }
}
