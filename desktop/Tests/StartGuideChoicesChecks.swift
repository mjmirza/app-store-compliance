import Foundation

/// アプリの追加で、コードを打たずに選ぶ部分の確認（StartGuideChoices.swift）。エンジンに渡す文字列が変わらないことを確かめる。
@main
struct StartGuideChoicesChecks {
    nonisolated(unsafe) static var failures = 0

    static func main() {
        let c = StartGuideChoices.self
        expect(c.chosen("ja, en-US,ja、fr-FR") == ["ja", "en-US", "fr-FR"], "chosen keeps order and drops repeats")
        expect(c.toggled("", value: "health", on: true, exclusive: ["none"]) == "health", "tick one")
        expect(c.toggled("health", value: "vpn", on: true, exclusive: ["none"]) == "health,vpn", "tick a second")
        expect(c.toggled("health,vpn", value: "none", on: true, exclusive: ["none"]) == "none", "none clears the rest")
        expect(c.toggled("none", value: "vpn", on: true, exclusive: ["none"]) == "vpn", "another clears none")
        expect(c.toggled("health,vpn", value: "health", on: false, exclusive: ["none"]) == "vpn", "untick")

        let rows = c.products("pro_unlock non_consumable JPY 500; pro_monthly subscription JPY 300 P1M")
        expect(rows.count == 2 && rows[1].period == "P1M" && rows[0].amount == "500", "products read back")
        expect(c.encoded(rows, repeating: ["subscription"]) == "pro_unlock non_consumable JPY 500; pro_monthly subscription JPY 300 P1M",
               "products written back the same")
        var one = c.Product(productID: "coins", type: "consumable", currency: "jpy", amount: "120", period: "P1M")
        expect(c.encoded([one], repeating: ["subscription"]) == "coins consumable JPY 120", "no period for a one-time product")
        one.productID = "  "
        expect(c.encoded([one], repeating: ["subscription"]) == "", "a row without an ID is left out")
        expect(c.products("half typed").first?.productID == "half typed", "a short entry is kept, not lost")

        let regions = c.regions()
        expect(regions.contains { $0.value == "JP" && $0.label.contains("日本") }, "regions have Japanese names")
        expect(regions.allSatisfy { $0.value.count == 2 }, "regions are two-letter codes")
        expect(c.filtered(regions, by: "日本").contains { $0.value == "JP" }, "regions can be searched by name")
        expect(c.languageName("ja", fallback: "Japanese").hasPrefix("日本語"), "language shown in Japanese")

        if failures > 0 {
            print("StartGuideChoicesChecks: \(failures) failure(s)")
            exit(1)
        }
        print("StartGuideChoicesChecks: ok")
    }

    static func expect(_ condition: Bool, _ message: String) {
        if !condition {
            failures += 1
            print("FAIL: \(message)")
        }
    }
}
