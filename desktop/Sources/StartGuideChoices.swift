import Foundation

/// Lists a question can be answered from by ticking boxes, and the product rows, written back as the same text the
/// engine takes (comma-separated codes; "ID 種類 通貨 金額 [期間]" joined with "; "). Nothing here is sent anywhere.
enum StartGuideChoices {
    struct Choice: Equatable, Sendable {
        let value: String
        let label: String
    }

    /// The codes in an answer, in the order they were chosen, without blanks or repeats.
    static func chosen(_ answer: String) -> [String] {
        var seen = Set<String>()
        return answer.split(whereSeparator: { $0 == "," || $0 == "、" || $0 == " " })
            .map { String($0) }
            .filter { !$0.isEmpty && seen.insert($0.lowercased()).inserted }
    }

    /// The answer after ticking or unticking one box. An exclusive choice ("どれもない") clears the others, and ticking
    /// any other box clears it.
    static func toggled(_ answer: String, value: String, on: Bool, exclusive: [String]) -> String {
        var values = chosen(answer).filter { $0.caseInsensitiveCompare(value) != .orderedSame }
        if on {
            if exclusive.contains(value) {
                values = []
            } else {
                values.removeAll { exclusive.contains($0) }
            }
            values.append(value)
        }
        return values.joined(separator: ",")
    }

    /// The name shown for a language code: the Japanese name macOS has for it, otherwise the store's English name.
    static func languageName(_ code: String, fallback: String) -> String {
        let name = Locale(identifier: "ja").localizedString(forIdentifier: code)
        guard let name, !name.isEmpty, name != code else { return fallback }
        return "\(name)（\(fallback)）"
    }

    /// Every two-letter country or region macOS knows, with its Japanese name, sorted by that name.
    static func regions() -> [Choice] {
        let japanese = Locale(identifier: "ja")
        return Locale.Region.isoRegions
            .map(\.identifier)
            .filter { $0.count == 2 && $0.allSatisfy(\.isLetter) }
            .compactMap { code in
                guard let name = japanese.localizedString(forRegionCode: code), !name.isEmpty else { return nil }
                return Choice(value: code, label: "\(name)（\(code)）")
            }
            .sorted { $0.label.localizedStandardCompare($1.label) == .orderedAscending }
    }

    /// The choices whose label or code contains the typed words. Empty words keep every choice.
    static func filtered(_ choices: [Choice], by words: String) -> [Choice] {
        let words = words.trimmingCharacters(in: .whitespaces)
        guard !words.isEmpty else { return choices }
        return choices.filter { $0.label.localizedCaseInsensitiveContains(words) || $0.value.localizedCaseInsensitiveContains(words) }
    }

    /// One in-app product as the person entered it on the screen.
    struct Product: Equatable, Identifiable, Sendable {
        var id = UUID()
        var productID = ""
        var type = ""
        var currency = "JPY"
        var amount = ""
        var period = ""

        static func == (lhs: Product, rhs: Product) -> Bool {
            lhs.productID == rhs.productID && lhs.type == rhs.type && lhs.currency == rhs.currency
                && lhs.amount == rhs.amount && lhs.period == rhs.period
        }
    }

    /// The rows read back from a saved answer. A part that does not have the four words is kept as typed in the ID,
    /// so nothing the person wrote disappears; the engine names what is wrong with it when saving.
    static func products(_ answer: String) -> [Product] {
        answer.split(separator: ";").compactMap { part in
            let words = part.split(separator: " ").map(String.init)
            guard !words.isEmpty else { return nil }
            guard words.count >= 4 else { return Product(productID: words.joined(separator: " ")) }
            return Product(productID: words[0], type: words[1], currency: words[2], amount: words[3],
                           period: words.count > 4 ? words[4] : "")
        }
    }

    /// The text the engine takes for the rows. A row with no ID is left out; a period is written only for a type that renews.
    static func encoded(_ rows: [Product], repeating: [String]) -> String {
        rows.compactMap { row -> String? in
            let id = row.productID.trimmingCharacters(in: .whitespaces)
            guard !id.isEmpty else { return nil }
            var words = [id, row.type, row.currency.trimmingCharacters(in: .whitespaces).uppercased(),
                         row.amount.trimmingCharacters(in: .whitespaces)]
            if repeating.contains(row.type), !row.period.isEmpty { words.append(row.period) }
            return words.joined(separator: " ")
        }
        .joined(separator: "; ")
    }
}
