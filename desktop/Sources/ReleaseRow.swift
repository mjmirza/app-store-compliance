import AppKit
import SwiftUI

extension ReleaseTone {
    var color: Color {
        switch self {
        case .preparing: .gray
        case .attention: .orange
        case .hold: .red
        case .approval: .purple
        case .waiting: .blue
        case .tested: .teal
        case .published: .green
        }
    }
}

/// アプリ一覧の1行。アイコン、名前（別名があれば別名）、対象、状況。
struct ReleaseRow: View {
    let name: String
    let detail: String
    let icon: NSImage?
    /// 仮アイコンの色を決める種。案件ごとに色が変わり、再描画では変わらない。
    var seed: String = ""
    let status: (label: String, symbol: String, tone: ReleaseTone)

    /// 文字列から決まる色。Swift の `hashValue` は起動ごとに変わるので使わない。
    static func placeholderColor(_ seed: String) -> Color {
        var hash: UInt64 = 5381
        for byte in seed.utf8 { hash = (hash &* 33) &+ UInt64(byte) }
        return Color(hue: Double(hash % 360) / 360, saturation: 0.55, brightness: 0.95)
    }

    var body: some View {
        HStack(spacing: 10) {
            Group {
                if let icon {
                    Image(nsImage: icon).resizable().interpolation(.high)
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                } else {
                    // 仮アイコン。点線の枠と頭文字で、本物のアイコンではないと分かるようにする。
                    let tint = Self.placeholderColor(seed.isEmpty ? name : seed)
                    RoundedRectangle(cornerRadius: 8).fill(tint.opacity(0.28))
                        .overlay(RoundedRectangle(cornerRadius: 8)
                            .strokeBorder(tint.opacity(0.9), style: StrokeStyle(lineWidth: 1, dash: [3, 3])))
                        .overlay(Text(name.prefix(1).uppercased()).font(.headline).foregroundStyle(tint))
                }
            }
            .frame(width: 36, height: 36)
            .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                Text(name).font(.headline).lineLimit(2)
                Text(detail).font(.caption).foregroundStyle(Color.subtle)
                HStack(spacing: 4) {
                    Image(systemName: status.symbol).foregroundStyle(status.tone.color)
                    Text(status.label)
                }
                .font(.caption.weight(.medium))
                .padding(.horizontal, 7)
                .padding(.vertical, 2)
                .background(status.tone.color.opacity(0.2), in: Capsule())
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }
}

/// アプリを追加して打ち上げ準備へ進む入口。一覧で一番目立つ操作。
struct LaunchStartButton: View {
    let action: () -> Void
    @Environment(\.isEnabled) private var enabled

    var body: some View {
        Button(action: action) {
            HStack(spacing: 12) {
                Image(systemName: "paperplane.fill").font(.title).accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    Text("アプリを追加").font(.title3.bold())
                    Text("新しいロケットを発射台へ").font(.caption)
                }
                Spacer(minLength: 0)
            }
            .foregroundStyle(.white)
            .padding(.horizontal, 14)
            .padding(.vertical, 14)
            .frame(maxWidth: .infinity)
            // 白い文字が読めるよう、塗りは主ボタンの緑より暗い側へだけ変化させる。
            .background(LinearGradient(colors: [.launchTowerFill, Color(red: 0.05, green: 0.24, blue: 0.38)],
                                       startPoint: .topLeading, endPoint: .bottomTrailing),
                        in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous)
                .strokeBorder(Color(red: 0.45, green: 0.86, blue: 0.73), lineWidth: 1.5))
            .shadow(color: .launchTowerFill.opacity(0.45), radius: 8, y: 3)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .opacity(enabled ? 1 : 0.5)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
    }
}

/// 別名を付けるシート。
struct AliasSheet: View {
    let original: String
    let save: (String) -> Bool
    @State var alias: String
    @State private var failed = false
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("別名を付ける").font(.title2.bold())
            TextField(original, text: $alias).onSubmit(commit)
            Text("このMacの一覧だけで使います。空にすると元の名前に戻ります。")
                .font(.callout).foregroundStyle(Color.subtle)
            if failed { Text("別名を保存できませんでした。保存先を確認してください。").foregroundStyle(Color.danger) }
            HStack {
                Spacer()
                Button("キャンセル", role: .cancel) { dismiss() }.keyboardShortcut(.cancelAction)
                Button("保存", action: commit).buttonStyle(.borderedProminent).tint(.launchTowerFill).keyboardShortcut(.defaultAction)
            }
        }
        .padding(22)
        .frame(width: 420)
    }

    private func commit() {
        if save(alias) { dismiss() } else { failed = true }
    }
}
