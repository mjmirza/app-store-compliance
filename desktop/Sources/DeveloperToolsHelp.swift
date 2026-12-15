import SwiftUI

/// 配信エンジンを起動できなかったときに添えるボタン。Apple の「コマンドライン・デベロッパ・ツール」のインストールの案内を開く。
/// 入れるかどうか・使用許諾への同意は、macOS が出す窓で本人が決める。このボタンは案内を開くだけで、何もダウンロードしない。
struct DeveloperToolsInstallButton: View {
    @State private var note: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Button("コマンドライン・デベロッパ・ツールを入れる", systemImage: "wrench.and.screwdriver") { open() }
            if let note { Text(note).font(.caption).foregroundStyle(Color.subtle).fixedSize(horizontal: false, vertical: true) }
        }
    }

    private func open() {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/xcode-select")
        process.arguments = ["--install"]
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        do {
            try process.run()
            process.waitUntilExit()
            note = process.terminationStatus == 0
                ? "macOS の案内の窓で「インストール」を押してください。終わったら「読み込みを再試行」を押します。"
                : "すでに入っているか、案内を開けませんでした。Mac を再起動してから、もう一度試してください。"
        } catch {
            note = "案内を開けませんでした。Mac を再起動してから、もう一度試してください。"
        }
    }

    /// このボタンを添えるべき表示か。起動の失敗だけが対象で、結果が分からないときには出さない。
    static func applies(to message: String?) -> Bool {
        message == LaunchTowerBridge.launchFailureMessage
    }
}
