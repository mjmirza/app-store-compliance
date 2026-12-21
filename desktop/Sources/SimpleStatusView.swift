import AppKit
import SwiftUI

/// シンプル表示。アプリのアイコン、いまの状態の短い言葉、次の操作を1つだけ出す。
/// 何を出すかは `SimpleStatus` が決める。操作の中身（実行とシート）は呼び出し側が `action` で渡す。
struct SimpleStatusView<Action: View>: View {
    let display: SimpleStatus.Display
    /// アプリ名（別名があれば別名）。
    let name: String
    /// 配信先・版・ビルド。別のバージョンと取り違えないよう、いつも上に出す。
    let scope: String
    let icon: NSImage?
    /// 仮アイコンの色を決める種。
    let seed: String
    let cancelling: Bool
    /// 実行中の作業を止める。止められる作業がないときは nil。
    let cancel: (() -> Void)?
    /// アプリ一覧の列を出す。もう出ているときは nil。
    let back: (() -> Void)?
    let openDetails: () -> Void
    @ViewBuilder var action: Action
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private struct Badge {
        let symbol: String
        let color: Color
        let label: String
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                if let back {
                    Button("アプリ一覧", systemImage: "chevron.left", action: back)
                        .launchTowerCheckID("simple-back")
                }
                VStack(spacing: 4) {
                    Text(name).font(.headline)
                    Text(scope).font(.callout).foregroundStyle(Color.subtle)
                }
                .multilineTextAlignment(.center)
                .frame(maxWidth: .infinity)
                .accessibilityElement(children: .combine)
                Button("詳細", action: openDetails)
                    .help("点検結果と記録、ほかの操作を表示")
                    .launchTowerCheckID("simple-details")
            }
            .buttonStyle(.borderless)
            .tint(.primary)
            .padding(.horizontal, 16)
            .padding(.vertical, 8)

            GeometryReader { space in
                ScrollView {
                    statusContent
                        .padding(.vertical, 24)
                        .frame(maxWidth: .infinity, minHeight: space.size.height)
                }
            }
        }
    }

    private var statusContent: some View {
        VStack(spacing: 16) {
            emblem
            Text(display.title).font(.largeTitle.bold()).multilineTextAlignment(.center)
                .accessibilityAddTraits(.isHeader)
                .launchTowerCheckID("simple-title")
            if let attention = display.attention {
                Label {
                    Text(attention)
                } icon: {
                    Image(systemName: "exclamationmark.circle.fill")
                }
                .foregroundStyle(Color.warning)
                .multilineTextAlignment(.center)
                .textSelection(.enabled)
                .launchTowerCheckID("simple-attention")
            }
            if let detail = display.detail {
                Text(detail).foregroundStyle(Color.subtle).multilineTextAlignment(.center)
            }
            if let quote = display.quote {
                // コピーされる文面の1行目。画面の言葉と区別するため、ガラスの面に乗せる。
                Text(quote).font(.callout)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 20)
                    .padding(.vertical, 14)
                    .readingGlass(radius: 16)
                    .accessibilityLabel("頼む文面: \(quote)")
                    .launchTowerCheckID("simple-quote")
            }
            if !display.list.isEmpty {
                // ストアでまとめてする作業。印は、現在地の「これから」と同じ点線の丸。
                VStack(spacing: 0) {
                    ForEach(Array(display.list.enumerated()), id: \.offset) { index, item in
                        if index > 0 { Divider() }
                        HStack(spacing: 12) {
                            Image(systemName: "circle.dotted").foregroundStyle(Color.subtle).accessibilityHidden(true)
                            Text(item)
                            Spacer(minLength: 0)
                        }
                        .frame(minHeight: 42)
                    }
                }
                .padding(.horizontal, 20)
                .padding(.vertical, 6)
                .readingGlass(radius: 16)
                .launchTowerCheckID("simple-store-list")
            }
            controls.padding(.top, 8)
            if let note = display.note {
                Text(note).font(.callout).foregroundStyle(Color.subtle).multilineTextAlignment(.center)
                    .launchTowerCheckID("simple-note")
            }
        }
        .frame(maxWidth: 460)
        .padding(.horizontal, 32)
    }

    /// アイコンと、状態の印。作業中は輪、待ち・要対応・完了は右下の小さな印。
    /// 状態が変わってもアイコンの大きさと位置は変えず、印だけを入れ替える。
    private var emblem: some View {
        ZStack {
            if display.kind == .working {
                WorkingRing().transition(.opacity)
            }
            SimpleAppIcon(icon: icon, name: name, seed: seed)
                .frame(width: 96, height: 96)
                .overlay(alignment: .bottomTrailing) {
                    if let badge {
                        Image(systemName: badge.symbol)
                            .font(.largeTitle)
                            .foregroundStyle(badge.color)
                            // 印の抜きの部分とアイコンの間を、窓の色で埋める。
                            .background { Circle().fill(Color(nsColor: .windowBackgroundColor)).padding(-2) }
                            .offset(x: 9, y: 9)
                            .transition(.opacity)
                            .accessibilityLabel(badge.label)
                    }
                }
        }
        .frame(width: 132, height: 132)
        .animation(reduceMotion ? nil : .easeOut(duration: 0.25), value: display.kind)
    }

    /// 色は一覧の状況の色に合わせる（青＝ストア待ち、橙＝要対応、緑＝完了）。色だけに頼らず、記号と題名の言葉を添える。
    private var badge: Badge? {
        switch display.kind {
        case .working:
            return nil
        case .waiting:
            return Badge(symbol: "clock.fill", color: ReleaseTone.waiting.color, label: "待ち")
        case .done:
            return Badge(symbol: "checkmark.circle.fill", color: .launchTower, label: "完了")
        case .turn:
            return display.attention == nil ? nil : Badge(symbol: "pause.circle.fill", color: .warning, label: "要対応")
        }
    }

    @ViewBuilder private var controls: some View {
        if display.kind == .working {
            if let cancel {
                // 止めた作業は、どこまで実行されたか分からない「結果不明」として扱う。
                Button(cancelling ? "中止しています…" : "中止", action: cancel)
                    .controlSize(.large)
                    .disabled(cancelling)
                    .help("実行中の作業を止めます。止めた作業の結果は不明として扱います。")
                    .launchTowerCheckID("simple-cancel")
            }
        } else {
            action.disabled(display.locked)
        }
    }
}

/// 作業が続いている間だけ回る輪。「視差効果を減らす」では回さず、止まった形で出す（作業中であることは題名が伝える）。
private struct WorkingRing: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var turning = false

    var body: some View {
        ZStack {
            Circle().stroke(Color.launchTower.opacity(0.18), lineWidth: 3)
            Circle().trim(from: 0, to: 0.25)
                .stroke(Color.launchTower, style: StrokeStyle(lineWidth: 3, lineCap: .round))
                .rotationEffect(.degrees(turning ? 270 : -90))
                .animation(reduceMotion ? nil : Animation.linear(duration: 2.4).repeatForever(autoreverses: false),
                           value: turning)
        }
        .padding(1.5)
        .onAppear { turning = true }
        .accessibilityHidden(true)
    }
}

/// アプリのアイコン。見つからないときは、一覧と同じ点線の仮アイコン。
struct SimpleAppIcon: View {
    let icon: NSImage?
    let name: String
    let seed: String
    var compact = false

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: compact ? 8 : 22, style: .continuous)
        Group {
            if let icon {
                Image(nsImage: icon).resizable().interpolation(.high).clipShape(shape)
            } else {
                let tint = ReleaseRow.placeholderColor(seed.isEmpty ? name : seed)
                shape.fill(tint.opacity(0.28))
                    .overlay { shape.strokeBorder(tint.opacity(0.9), style: StrokeStyle(lineWidth: compact ? 1 : 2, dash: compact ? [3, 3] : [6, 6])) }
                    .overlay { Text(name.prefix(1).uppercased()).font(compact ? .headline : .largeTitle.bold()).foregroundStyle(.primary) }
            }
        }
        .accessibilityHidden(true)
    }
}

/// 次の一手のボタンの見た目。待つだけの場面では、主ボタンにしない。
struct NextButtonLook: ViewModifier {
    let quiet: Bool

    func body(content: Content) -> some View {
        if quiet {
            content.buttonStyle(.bordered).controlSize(.large)
        } else {
            content.buttonStyle(.borderedProminent).tint(.launchTowerFill).controlSize(.large)
        }
    }
}
