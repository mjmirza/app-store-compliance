import SwiftUI

// Simple Glass の面。数値は simple-glass-ui-skill の tokens に合わせる。
// 打ち上げのイラストには使わない（ART-DIRECTION.md）。

private extension Color {
    init(hex: UInt32) {
        self.init(red: Double(hex >> 16 & 0xFF) / 255, green: Double(hex >> 8 & 0xFF) / 255,
                  blue: Double(hex & 0xFF) / 255)
    }
}

/// 窓全体の土台。ガラスの下に透ける、ミントと空色の淡い光。画面ごとに作らない。
struct AppBackdrop: View {
    @Environment(\.colorScheme) private var scheme
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    var body: some View {
        let dark = scheme == .dark
        GeometryReader { space in
            ZStack {
                LinearGradient(colors: (dark ? [0x101821, 0x12201F, 0x131B28] : [0xF6F9F9, 0xEAF6F1, 0xEBF1FA]).map { Color(hex: $0) },
                               startPoint: .topLeading, endPoint: .bottomTrailing)
                if !reduceTransparency {
                    light(dark ? 0x17382F : 0xBDEBDC, at: CGPoint(x: 0, y: 0))
                    light(dark ? 0x172A3F : 0xC9DDF7, at: CGPoint(x: space.size.width, y: space.size.height * 0.8))
                    light(dark ? 0x152F36 : 0xD3F0EE, at: CGPoint(x: space.size.width * 0.45, y: space.size.height))
                }
            }
        }
        .ignoresSafeArea()
        .accessibilityHidden(true)
        .allowsHitTesting(false)
    }

    private func light(_ hex: UInt32, at point: CGPoint) -> some View {
        Circle().fill(Color(hex: hex)).frame(width: 340, height: 340).blur(radius: 70).position(point)
    }
}

/// 文字が乗る「読み物ガラス」。透明度を下げる・コントラストを上げる設定では不透明の面にする。
private struct ReadingGlass: ViewModifier {
    let radius: CGFloat
    let edged: Bool
    @Environment(\.colorScheme) private var scheme
    @Environment(\.colorSchemeContrast) private var contrast
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: radius, style: .continuous)
        let dark = scheme == .dark
        let solid = reduceTransparency || contrast == .increased
        content
            .background {
                if solid {
                    shape.fill(Color(nsColor: .controlBackgroundColor))
                } else {
                    ZStack {
                        if dark { shape.fill(Color.black.opacity(0.30)) }
                        shape.fill(LinearGradient(colors: [.white.opacity(dark ? 0.19 : 0.62), .white.opacity(dark ? 0.13 : 0.54)],
                                                  startPoint: .top, endPoint: .bottom))
                    }
                }
            }
            .overlay {
                if !edged {
                    EmptyView()
                } else if solid {
                    shape.strokeBorder(Color(nsColor: .separatorColor))
                } else {
                    shape.strokeBorder(LinearGradient(colors: [.white.opacity(dark ? 0.38 : 0.75), .white.opacity(dark ? 0.06 : 0.15)],
                                                      startPoint: .top, endPoint: .bottom))
                }
            }
            // 明るい地では白いふちだけだと分かれないため、外側に細い輪郭を足す。
            .overlay {
                if edged && !solid && !dark { shape.inset(by: -0.5).stroke(Color.black.opacity(0.07), lineWidth: 1) }
            }
    }
}

extension View {
    func readingGlass(radius: CGFloat = 20) -> some View { modifier(ReadingGlass(radius: radius, edged: true)) }

    /// サイドバーなど、窓の端から端までの帯。ふちは付けない。
    func glassPanel() -> some View { modifier(ReadingGlass(radius: 0, edged: false)) }
}

extension Color {
    /// 文字や記号に使う緑。ダークでは濃い緑が読めないため、塔のミントにする。
    static let launchTower = Color(nsColor: NSColor(name: nil) { appearance in
        appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
            ? NSColor(srgbRed: 0.45, green: 0.86, blue: 0.73, alpha: 1)
            : NSColor(srgbRed: 0.07, green: 0.42, blue: 0.37, alpha: 1)
    })
    /// 白い文字を乗せる主ボタンの塗り。明暗で同じ。
    static let launchTowerFill = Color(red: 0.07, green: 0.42, blue: 0.37)
}

/// チェックの印は白いので、塗りは主ボタンと同じ濃い緑にする。
struct LaunchTowerCheckbox: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        Toggle(configuration).toggleStyle(.checkbox).tint(.launchTowerFill)
    }
}

/// 記号だけのボタン。押せる範囲を24pt角にする。読み上げ名はラベルの文字。
struct SquareIconLabel: LabelStyle {
    func makeBody(configuration: Configuration) -> some View {
        Label(configuration).labelStyle(.iconOnly).frame(width: 24, height: 24).contentShape(Rectangle())
    }
}

/// ボタンの並び。幅が足りなければ縦に並べ、文字を省略しない。
struct FittingRow<Content: View>: View {
    @ViewBuilder var content: Content

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack { content }.fixedSize()
            VStack(alignment: .leading) { content }
        }
    }
}

extension Color {
    private static func adaptive(light: UInt32, dark: UInt32) -> Color {
        Color(nsColor: NSColor(name: nil) { appearance in
            let value = appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? dark : light
            return NSColor(srgbRed: CGFloat(value >> 16 & 0xFF) / 255, green: CGFloat(value >> 8 & 0xFF) / 255,
                           blue: CGFloat(value & 0xFF) / 255, alpha: 1)
        })
    }
    /// 補足の文字。土台の最も濃い光やガラスの上でも4.5:1を保つ。
    static let subtle = adaptive(light: 0x4A5250, dark: 0xCCD2D0)
    /// 要対応の文字と記号。
    static let warning = adaptive(light: 0x8A4200, dark: 0xFFBC74)
    /// エラーの文字。
    static let danger = adaptive(light: 0xA81C14, dark: 0xFFB6B0)
}
