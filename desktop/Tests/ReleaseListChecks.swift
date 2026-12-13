import Foundation

@main
struct ReleaseListChecks {
    static func main() throws {
        func check(_ condition: Bool, _ message: String) {
            if !condition { print("失敗: \(message)"); exit(1) }
        }
        let manager = FileManager.default
        let root = manager.temporaryDirectory.appendingPathComponent("release-list-\(UUID().uuidString)")
        defer { try? manager.removeItem(at: root) }
        func put(_ path: String, bytes: Int) throws {
            let url = root.appendingPathComponent(path)
            try manager.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data(count: bytes).write(to: url)
        }
        func found(_ platform: String) -> String? {
            AppIconFinder.find(folder: root.path, platform: platform).map { $0.pathComponents.suffix(3).joined(separator: "/") }
        }
        try manager.createDirectory(at: root, withIntermediateDirectories: true)
        check(found("ios") == nil && found("android") == nil, "画像がなければ仮アイコン")
        try put("ios/Runner/Assets.xcassets/AppIcon.appiconset/small.png", bytes: 1)
        try put("ios/Runner/Assets.xcassets/AppIcon.appiconset/large.png", bytes: 9)
        try put("ios/Runner/Assets.xcassets/AppIconDebug.appiconset/debug.png", bytes: 99)
        try put("macos/Runner/Assets.xcassets/AppIcon.appiconset/mac.png", bytes: 5)
        try put("android/app/src/debug/res/mipmap-xxxhdpi/ic_launcher.png", bytes: 99)
        try put("android/app/src/main/res/mipmap-mdpi/ic_launcher.png", bytes: 2)
        try put("android/app/src/main/res/mipmap-xxxhdpi/ic_launcher.png", bytes: 8)
        check(found("ios") == "Assets.xcassets/AppIcon.appiconset/large.png", "iOS のアイコン \(found("ios") ?? "-")")
        check(found("macos") == "Assets.xcassets/AppIcon.appiconset/mac.png", "Mac のアイコン")
        check(found("android") == "res/mipmap-xxxhdpi/ic_launcher.png", "Android のアイコン \(found("android") ?? "-")")
        // キャッシュヒット後に対象アイコンを削除したら自動で再探索して別の候補に切り替わる。
        try manager.removeItem(at: root.appendingPathComponent("ios/Runner/Assets.xcassets/AppIcon.appiconset/large.png"))
        check(found("ios") == "Assets.xcassets/AppIcon.appiconset/small.png", "削除後の再探索 \(found("ios") ?? "-")")
        // 覚えた結果は、フォルダ直下が変わらず期限内なら探し直さない。消去か期限切れで、あとから置いた画像を拾う。
        try put("ios/Runner/Assets.xcassets/AppIcon.appiconset/later.png", bytes: 50)
        check(found("ios") == "Assets.xcassets/AppIcon.appiconset/small.png", "期限内は覚えた結果を使う")
        AppIconFinder.lifetime = 0
        check(found("ios") == "Assets.xcassets/AppIcon.appiconset/later.png", "期限切れで探し直す \(found("ios") ?? "-")")
        AppIconFinder.lifetime = 60
        let bare = root.appendingPathComponent("bare")
        try manager.createDirectory(at: bare, withIntermediateDirectories: true)
        check(AppIconFinder.find(folder: bare.path, platform: "ios") == nil, "画像がないフォルダ")
        try put("bare/AppIcon.appiconset/icon.png", bytes: 3)
        check(AppIconFinder.find(folder: bare.path, platform: "ios") != nil, "見つからなかった結果もフォルダが変われば探し直す")

        let file = root.appendingPathComponent("list-aliases.json")
        var aliases = ReleaseAliases(url: file)
        check(aliases.set("  本命  ", for: "a") && ReleaseAliases(url: file)["a"] == "本命", "別名の保存と読み直し")
        check(aliases.set("", for: "a") && ReleaseAliases(url: file)["a"] == nil, "空で別名を外す")
        try Data("broken".utf8).write(to: file)
        check(!aliases.set("x", for: "a"), "壊れた保存は上書きしない")

        check(ReleaseTone(flightState: "hold", label: "ホールド") == .hold, "ホールド")
        check(ReleaseTone(flightState: "preparing", label: "打ち上げ準備中・要対応") == .attention, "要対応")
        check(ReleaseTone(flightState: "preparing", label: "打ち上げ準備中") == .preparing, "準備中")
        check(ReleaseTone(flightState: "launched", label: "打ち上げ成功") == .published, "公開")
        check(ReleaseTone(progress: .inReview) == .waiting && ReleaseTone(progress: .revision) == .attention, "Mac の段階")

        func key(_ id: String, _ name: String, _ build: String, _ tone: ReleaseTone) -> ReleaseListKey {
            ReleaseListKey(id: id, name: name, text: "\(name) Google Play", version: "1.0", build: build, tone: tone)
        }
        let keys = [key("a", "Beta", "9", .preparing), key("b", "Alpha", "10", .published), key("c", "Gamma", "8", .attention)]
        func ids(_ sort: ReleaseSort, query: String = "", order: [String] = []) -> String {
            ReleaseListArrangement.arrange(keys, query: query, sort: sort, order: order).map(\.id).joined()
        }
        check(ids(.manual) == "abc" && ids(.manual, order: ["c", "a"]) == "cab", "自分で並べた順と新しい行")
        check(ids(.name) == "bac" && ids(.version) == "bac" && ids(.status) == "cab", "名前・版・状況の順")
        check(ids(.manual, query: "gam play") == "c" && ids(.manual, query: "zzz") == "", "検索")
        let orderFile = root.appendingPathComponent("list-order.json")
        var order = ReleaseOrder(url: orderFile)
        check(order.set(["b", "a"]) && ReleaseOrder(url: orderFile).ids == ["b", "a"], "並び順の保存と読み直し")
        try Data("broken".utf8).write(to: orderFile)
        check(!order.set(["a"]), "壊れた並び順は上書きしない")
        print("Release list checks passed.")
    }
}
