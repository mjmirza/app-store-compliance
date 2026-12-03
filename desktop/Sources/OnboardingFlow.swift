import Foundation

enum OnboardingFocus: String, Codable {
    case starting, checks, exploring
}

enum OnboardingPage: String, Codable, CaseIterable, Identifiable {
    case welcome, stores, start, practice, practiceResult
    var id: Self { self }

    // 以前の13ページ版で保存した位置も、近いページとして読み込む。
    init(from decoder: Decoder) throws {
        let raw = try decoder.singleValueContainer().decode(String.self)
        switch raw {
        case "goal", "match", "identity", "nextTask", "remainingChecks", "register", "verify", "record": self = .welcome
        case "expectation": self = .start
        default:
            guard let value = Self(rawValue: raw) else {
                throw DecodingError.dataCorrupted(.init(codingPath: decoder.codingPath, debugDescription: "unknown page"))
            }
            self = value
        }
    }

    var title: String {
        switch self {
        case .welcome: "配信までの準備を、次にやることから"
        case .stores: "3つのストアに対応します"
        case .start: "あなたのアプリを追加しましょう"
        case .practice: "次の作業を、開いてみる"
        case .practiceResult: "最初の作業が見つかりました"
        }
    }

    var subtitle: String {
        switch self {
        case .welcome: "アプリを登録し、確認した結果をこのMacに残せます。"
        case .stores: "どのストアに出すかは、アプリを追加するときに選びます。"
        case .start: "質問に少しずつ答えます。「未定」でも進めます。"
        case .practice: ""
        case .practiceResult: "この画面から、配信する版を設定していきます。"
        }
    }
}

enum OnboardingCompletion: String, Codable { case completed, skipped, deferred }

struct OnboardingState: Codable, Equatable {
    static let currentVersion = 1
    var version = Self.currentVersion
    var completedVersion = 0
    var page: OnboardingPage = .welcome
    // 以前の版で選んだ困りごと。案件一覧の最初の提案に使う。
    var focus: OnboardingFocus?
    var practicedThisRun = false
    var hasPracticed = false
    var completion: OnboardingCompletion?
    // Local aggregate counts only: no session IDs, timestamps or answer values.
    var counters: [String: Int] = [:]

    var isComplete: Bool { completedVersion >= Self.currentVersion }
    var pages: [OnboardingPage] {
        page == .practice || page == .practiceResult ? [.practice, .practiceResult] : [.welcome, .stores, .start]
    }
    var index: Int { pages.firstIndex(of: page) ?? 0 }

    mutating func count(_ key: String) {
        counters[key] = min(999_999, max(0, counters[key] ?? 0)) + 1
    }
    mutating func practice() -> Bool {
        guard page == .practice else { return false }
        practicedThisRun = true
        hasPracticed = true
        count("practice.open")
        return true
    }
    mutating func advance(from expected: OnboardingPage) -> Bool {
        guard page == expected, index + 1 < pages.count, page != .practice || practicedThisRun else { return false }
        page = pages[index + 1]
        return true
    }
    mutating func back() -> Bool {
        guard index > 0 else { return false }
        page = pages[index - 1]
        return true
    }
    mutating func finish(_ reason: OnboardingCompletion) -> Bool {
        guard reason != .completed || page == .start || page == .practiceResult,
              reason != .deferred || page == .practice else { return false }
        completedVersion = Self.currentVersion
        completion = reason
        count("finish.\(reason.rawValue)")
        return true
    }
    mutating func restart(at entry: OnboardingPage) -> Bool {
        guard entry == .welcome || entry == .practice else { return false }
        page = entry
        practicedThisRun = false
        completion = nil
        // A replay must not make a previously completed guide mandatory again.
        count("replay.\(entry.rawValue)")
        return true
    }
}
