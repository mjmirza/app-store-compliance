import SwiftUI

struct Flight: Decodable, Sendable {
    let state: String
    let label: String
    let headline: String
    let reason: String
    let systems: [System]

    struct System: Decodable, Identifiable, Sendable {
        let id: String
        let title: String
        let status: String
        let passed: Int
        let total: Int

        var statusLabel: String {
            ["complete": "確認済み", "partial": "一部確認", "pending": "未確認", "blocked": "要対応"][status] ?? "対象外"
        }

        /// 括弧の補足を除いた系統名（「機体（ビルド）」なら「機体」）。狭い幅で補足の途中から折り返さないために使う。
        var shortTitle: String {
            title.split(separator: "（", maxSplits: 1).first.map(String.init) ?? title
        }

        var symbol: String {
            ["complete": "checkmark.circle.fill", "partial": "circle.lefthalf.filled", "pending": "circle.dashed",
             "blocked": "exclamationmark.triangle.fill"][status] ?? "minus"
        }
    }

    var symbol: String {
        ["launched": "sparkles", "hopped": "arrow.up", "countdown": "clock", "go": "flag.fill",
         "confirming": "dot.radiowaves.up.forward", "hold": "pause.circle.fill", "reviewing": "clock",
         "recorded": "pause.circle"][state] ?? "wrench.and.screwdriver"
    }

    /// 確認が取れた割合。空の色にだけ使い、数字としては見せない。
    var altitude: Double {
        if state == "launched" { return 1 }
        let counted = systems.filter { $0.status != "none" }
        guard !counted.isEmpty else { return 0 }
        return Double(counted.filter { $0.status == "complete" }.count) / Double(counted.count) * 0.7
    }

    var allSystemsReady: Bool {
        let counted = systems.filter { $0.status != "none" }
        return !counted.isEmpty && counted.allSatisfy { $0.status == "complete" }
    }

    func status(_ id: String) -> String { systems.first { $0.id == id }?.status ?? "none" }
}

/// 打ち上げ演出を一度だけにするための記録。読めない場合は静止表示にする。
private struct FlightLog {
    let url: URL

    func claim(_ key: String) -> Bool {
        var seen: [String] = []
        if FileManager.default.fileExists(atPath: url.path) {
            guard let data = try? Data(contentsOf: url),
                  let saved = try? JSONDecoder().decode([String].self, from: data) else { return false }
            seen = saved
        }
        guard !seen.contains(key), let data = try? JSONEncoder().encode(seen + [key]) else { return false }
        return (try? data.write(to: url, options: .atomic)) != nil
    }
}

struct LaunchTowerView: View {
    let flight: Flight
    let key: String
    let workspace: URL
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var onPad = false

    var body: some View {
        HStack(alignment: .top, spacing: 16) {
            LaunchScene(flight: flight, onPad: onPad, reduceMotion: reduceMotion)
                .frame(width: 150, height: 200)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 8) {
                Label(flight.headline, systemImage: flight.symbol)
                    .font(.title3.weight(.semibold))
                    .fixedSize(horizontal: false, vertical: true)
                if flight.state == "launched" {
                    // 公開後は現在の確認状況を系統の一覧で並べず、公開時の事実と分けて伝える。
                    Text(flight.reason).font(.callout).foregroundStyle(Color.subtle)
                        .fixedSize(horizontal: false, vertical: true)
                }
                ForEach(flight.state == "launched" ? [] : flight.systems.filter { $0.statusLabel != "対象外" }) { system in
                    HStack(spacing: 6) {
                        Image(systemName: system.symbol)
                            .foregroundStyle(system.status == "blocked" ? Color.warning : Color.subtle)
                            .frame(width: 18)
                        // 幅が足りないときは補足ごと省き、「機体／（ビルド）」のような途中の折り返しを出さない。
                        ViewThatFits(in: .horizontal) {
                            Text(system.title)
                            Text(system.shortTitle).lineLimit(1)
                        }
                        .help(system.title)
                        .accessibilityLabel(system.title)
                        Spacer(minLength: 8)
                        Text(localNote(system) ? "ローカル" + system.statusLabel : system.statusLabel)
                            .foregroundStyle(Color.subtle)
                            .fixedSize(horizontal: true, vertical: false)
                    }
                    .font(.callout)
                }
                if flight.systems.contains(where: localNote) {
                    Text("テスト配信の確認は記録済みです。「ローカル」と付く行は、この Mac 上の確認がまだ揃っていないことを示します。")
                        .font(.caption).foregroundStyle(Color.subtle)
                        .fixedSize(horizontal: false, vertical: true)
                }
                let skipped = flight.systems.filter { $0.statusLabel == "対象外" }.map(\.title)
                if flight.state != "launched" && !skipped.isEmpty {
                    Text("対象外：" + skipped.joined(separator: "、"))
                        .font(.caption).foregroundStyle(Color.subtle)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if flight.state == "launched" && !reduceMotion {
                    Button("打ち上げをもう一度見る") { Task { await liftOff() } }
                        .disabled(onPad)
                }
            }
            .frame(maxWidth: 380, alignment: .leading)
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("打ち上げの状況　\(flight.headline)")
        .launchTowerCheckID("launch-tower-\(key)")
        .task(id: flight.state) {
            guard flight.state == "launched", !reduceMotion,
                  FlightLog(url: workspace.appendingPathComponent("flight-seen.json")).claim(key) else { return }
            await liftOff()
        }
    }

    /// テスト配信の確認を記録した後に残る、手元の未確認。現在地は記録を優先して完了にするので、食い違いの理由をここで伝える。
    private func localNote(_ system: Flight.System) -> Bool {
        ["hopped", "recorded"].contains(flight.state) && system.id != "trial"
            && ["pending", "partial", "blocked"].contains(system.status)
    }

    private func liftOff() async {
        var instant = Transaction()
        instant.disablesAnimations = true
        withTransaction(instant) { onPad = true }
        try? await Task.sleep(for: .milliseconds(400))
        withAnimation(.easeInOut(duration: 2.4)) { onPad = false }
    }
}

private struct LaunchScene: View {
    let flight: Flight
    let onPad: Bool
    let reduceMotion: Bool

    private static let mint = Color(red: 0.45, green: 0.86, blue: 0.73)
    private static let mintShade = Color(red: 0.27, green: 0.66, blue: 0.58)
    private static let white = Color(red: 0.97, green: 0.98, blue: 1)
    private static let whiteShade = Color(red: 0.76, green: 0.82, blue: 0.90)
    private static let ink = Color(red: 0.10, green: 0.18, blue: 0.29)
    private static let steel = Color(red: 0.36, green: 0.45, blue: 0.57)

    private var level: Double { onPad ? 0.7 : flight.altitude }

    private func blend(_ ground: (Double, Double, Double), _ space: (Double, Double, Double)) -> Color {
        Color(red: ground.0 + (space.0 - ground.0) * level,
              green: ground.1 + (space.1 - ground.1) * level,
              blue: ground.2 + (space.2 - ground.2) * level)
    }

    private var sky: LinearGradient {
        LinearGradient(colors: [blend((0.17, 0.36, 0.55), (0.02, 0.03, 0.11)),
                                blend((0.56, 0.74, 0.82), (0.10, 0.13, 0.30))],
                       startPoint: .top, endPoint: .bottom)
    }

    private var lift: CGFloat {
        if onPad { return 0 }
        return flight.state == "launched" ? -28 : flight.state == "hopped" ? -16 : 0
    }

    private var flying: Bool { flight.state == "launched" || flight.state == "hopped" }

    var body: some View {
        ZStack {
            Rectangle().fill(sky)
            Stars().fill(.white).opacity(min(1, level * 1.4))
            Clouds().fill(.white).opacity(0.16 * (1 - level))
            ground
            tower
            arms
            lamps
            if flying && !onPad { smoke.transition(.opacity) }
            rocket.offset(y: lift)
            if flight.state == "hold" {
                Image(systemName: "pause.circle.fill").font(.title2)
                    .symbolRenderingMode(.palette)
                    .foregroundStyle(.white, .orange)
                    .position(x: 132, y: 18)
            }
        }
        .frame(width: 150, height: 200)
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.white.opacity(0.12), lineWidth: 1))
        .animation(reduceMotion ? nil : .easeOut(duration: 0.25), value: flight.systems.map(\.status))
    }

    private var ground: some View {
        ZStack {
            Hills(points: [(0, 166), (26, 156), (58, 168), (104, 160), (128, 152), (150, 162)])
                .fill(blend((0.25, 0.43, 0.54), (0.07, 0.10, 0.22)))
            Hills(points: [(0, 176), (40, 170), (92, 178), (150, 171)])
                .fill(blend((0.11, 0.22, 0.32), (0.03, 0.06, 0.12)))
            // 発射台と排気の逃げ道。
            polygon([(54, 173), (136, 173), (144, 186), (46, 186)]).fill(Self.steel)
            Rectangle().fill(.white.opacity(0.35)).frame(width: 82, height: 1.5).position(x: 95, y: 173.5)
            polygon([(80, 177), (112, 177), (116, 186), (76, 186)]).fill(Self.ink)
            Rectangle().fill(Color(red: 0.04, green: 0.08, blue: 0.14))
                .frame(width: 150, height: 15).position(x: 75, y: 192.5)
        }
    }

    private var tower: some View {
        ZStack {
            TowerBraces().stroke(Self.mintShade, style: StrokeStyle(lineWidth: 1.2, lineCap: .round))
            TowerFrame().stroke(Self.mint, style: StrokeStyle(lineWidth: 2.2, lineCap: .round, lineJoin: .round))
        }
    }

    private var arms: some View {
        // 管制がそろうと接続アームが実線になる。打ち上げ後は機体から離れる。
        let connected = flight.status("control") == "complete"
        let end: CGFloat = flying && !onPad ? 56 : 79
        return ZStack {
            Path { path in
                for y in [90.0, 132.0] {
                    path.move(to: CGPoint(x: 43, y: y))
                    path.addLine(to: CGPoint(x: end, y: y))
                }
            }
            .stroke(Self.mint, style: StrokeStyle(lineWidth: 3.5, dash: connected ? [] : [3, 4]))
            if connected {
                ForEach([90.0, 132.0], id: \.self) { y in
                    RoundedRectangle(cornerRadius: 1.5).fill(Self.mint)
                        .frame(width: 4, height: 10).position(x: end - 1, y: y)
                }
            }
        }
    }

    /// 塔の灯は全系統が確認済みで、止まっていないときだけ点く。
    private var lit: Bool { flight.allSystemsReady && flight.state != "hold" }

    private var lamps: some View {
        ForEach(0..<4, id: \.self) { index in
            ZStack {
                Circle().fill(Color.yellow.opacity(lit ? 0.3 : 0)).frame(width: 12, height: 12)
                Circle().fill(lit ? Color.yellow : Color.white.opacity(0.28)).frame(width: 5, height: 5)
            }
            .position(x: 15, y: 156 - CGFloat(index) * 32)
            .animation(reduceMotion ? nil : .easeOut(duration: 0.25).delay(Double(index) * 0.15),
                       value: lit)
        }
    }

    private var smoke: some View {
        ZStack {
            ForEach(Array([(62.0, 176.0, 20.0), (76, 172, 26), (95, 178, 24), (114, 172, 28), (130, 177, 19)].enumerated()),
                    id: \.offset) { _, puff in
                Circle().fill(Self.whiteShade).frame(width: puff.2, height: puff.2).position(x: puff.0, y: puff.1)
            }
        }
        .opacity(0.9)
    }

    private var airframeSolid: Bool { solid(flight.status("airframe")) }

    private func solid(_ status: String) -> Bool { status == "complete" || flight.state == "launched" }

    private var rocket: some View {
        ZStack {
            if flying && !onPad {
                Flame(width: 22, length: 32).fill(.orange)
                Flame(width: 14, length: 23).fill(.yellow)
                Flame(width: 7, length: 13).fill(.white)
            }
            part(Nozzle(), status: flight.status("airframe"), fill: Self.steel, shade: Self.ink)
            part(Fins(), status: flight.status("airframe"), fill: Self.mint, shade: Self.mintShade)
            part(Hull(), status: flight.status("airframe"), fill: Self.white, shade: Self.whiteShade)
            part(Nose(), status: flight.status("payload"), fill: Self.mint, shade: Self.mintShade)
            if airframeSolid {
                Rectangle().fill(Self.ink.opacity(0.85)).frame(width: 34, height: 3).position(x: 96, y: 149)
                CenterFin().fill(Self.mintShade)
                Circle().fill(Color(red: 0.30, green: 0.62, blue: 0.86)).frame(width: 16, height: 16)
                    .position(x: 96, y: 91)
                Circle().fill(.white.opacity(0.75)).frame(width: 4, height: 4).position(x: 93, y: 88)
            }
            Circle().stroke(airframeSolid ? Self.ink : .white.opacity(0.5), lineWidth: 2)
                .frame(width: 17, height: 17).position(x: 96, y: 91)
            // 燃料ゲージ。試験の確認が取れた分だけ満ちる。
            Gauge(level: 1).fill(Self.ink.opacity(airframeSolid ? 0.85 : 0.35))
            Gauge(level: fuel).fill(.orange)
            Gauge(level: 1).stroke(airframeSolid ? Self.ink : .white.opacity(0.6), lineWidth: 1.2)
        }
        .frame(width: 150, height: 200)
    }

    private var fuel: Double {
        guard let trial = flight.systems.first(where: { $0.id == "trial" }), trial.total > 0 else { return 0 }
        return Double(trial.passed) / Double(trial.total)
    }

    /// 確認済みは左右二色の塗り、未確認は設計図の点線。
    @ViewBuilder private func part(_ shape: some Shape, status: String, fill: Color, shade: Color) -> some View {
        if solid(status) {
            shape.fill(fill)
            Rectangle().fill(shade)
                .frame(width: 60, height: 200).position(x: 134, y: 100)
                .mask(shape)
        } else {
            shape.fill(Color.white.opacity(status == "partial" ? 0.34 : 0.10))
            shape.stroke(status == "blocked" ? Color.orange : Color.white.opacity(0.9),
                         style: StrokeStyle(lineWidth: 1.5, lineCap: .round, lineJoin: .round, dash: [3, 3.5]))
        }
    }
}

// 座標はすべて 150×200 の絵に対するもの。機体の中心は x = 96。
private func polygon(_ points: [(CGFloat, CGFloat)]) -> Path {
    Path { path in
        path.addLines(points.map { CGPoint(x: $0.0, y: $0.1) })
        path.closeSubpath()
    }
}

private func point(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: x, y: y) }

private struct Hull: Shape {
    func path(in rect: CGRect) -> Path {
        Path { path in
            path.move(to: point(80, 72))
            path.addLine(to: point(112, 72))
            path.addCurve(to: point(109, 160), control1: point(116, 100), control2: point(115, 134))
            path.addLine(to: point(83, 160))
            path.addCurve(to: point(80, 72), control1: point(77, 134), control2: point(76, 100))
            path.closeSubpath()
        }
    }
}

private struct Nose: Shape {
    func path(in rect: CGRect) -> Path {
        Path { path in
            path.move(to: point(80, 72))
            path.addCurve(to: point(96, 30), control1: point(81, 52), control2: point(88, 37))
            path.addCurve(to: point(112, 72), control1: point(104, 37), control2: point(111, 52))
            path.closeSubpath()
        }
    }
}

private struct Fins: Shape {
    func path(in rect: CGRect) -> Path {
        Path { path in
            for side in [-1.0, 1.0] {
                path.move(to: point(96 + side * 16, 126))
                path.addCurve(to: point(96 + side * 31, 171), control1: point(96 + side * 27, 136),
                              control2: point(96 + side * 32, 150))
                path.addLine(to: point(96 + side * 24, 171))
                path.addQuadCurve(to: point(96 + side * 13, 155), control: point(96 + side * 21, 156))
                path.closeSubpath()
            }
        }
        // 点線の状態でも胴体の中に線が透けないようにする。
        .subtracting(Hull().path(in: rect))
    }
}

private struct CenterFin: Shape {
    func path(in rect: CGRect) -> Path {
        Path(roundedRect: CGRect(x: 94.2, y: 145, width: 3.6, height: 23), cornerRadius: 1.8)
    }
}

private struct Nozzle: Shape {
    func path(in rect: CGRect) -> Path { polygon([(87, 160), (105, 160), (108, 168), (84, 168)]) }
}

private struct Gauge: Shape {
    var level: Double
    var animatableData: Double {
        get { level }
        set { level = newValue }
    }
    func path(in rect: CGRect) -> Path {
        guard level > 0 else { return Path() }
        let track = Path(roundedRect: CGRect(x: 91, y: 106, width: 10, height: 36), cornerRadius: 5)
        return track.intersection(Path(CGRect(x: 91, y: 142 - 36 * level, width: 10, height: 36 * level)))
    }
}

private struct Flame: Shape {
    let width: CGFloat
    let length: CGFloat
    func path(in rect: CGRect) -> Path {
        Path { path in
            path.move(to: point(96 - width / 2, 167))
            path.addQuadCurve(to: point(96, 167 + length), control: point(96 - width / 2, 167 + length * 0.5))
            path.addQuadCurve(to: point(96 + width / 2, 167), control: point(96 + width / 2, 167 + length * 0.5))
            path.closeSubpath()
        }
    }
}

private struct TowerFrame: Shape {
    func path(in rect: CGRect) -> Path {
        Path { path in
            for x in [25.0, 43.0] {
                path.move(to: point(x, 46))
                path.addLine(to: point(x, 180))
            }
            for y in stride(from: 46.0, through: 174.0, by: 32) {
                path.move(to: point(22, y))
                path.addLine(to: point(46, y))
            }
            // 避雷針。
            path.move(to: point(25, 46))
            path.addLine(to: point(34, 36))
            path.addLine(to: point(43, 46))
            path.move(to: point(34, 36))
            path.addLine(to: point(34, 22))
        }
    }
}

private struct TowerBraces: Shape {
    func path(in rect: CGRect) -> Path {
        Path { path in
            for y in stride(from: 46.0, to: 174.0, by: 32) {
                path.move(to: point(25, y))
                path.addLine(to: point(43, y + 32))
                path.move(to: point(43, y))
                path.addLine(to: point(25, y + 32))
            }
        }
    }
}

private struct Hills: Shape {
    let points: [(CGFloat, CGFloat)]
    func path(in rect: CGRect) -> Path {
        Path { path in
            path.move(to: point(points[0].0, points[0].1))
            for (previous, next) in zip(points, points.dropFirst()) {
                let middle = (previous.0 + next.0) / 2
                path.addCurve(to: point(next.0, next.1), control1: point(middle, previous.1),
                              control2: point(middle, next.1))
            }
            path.addLine(to: point(150, 200))
            path.addLine(to: point(0, 200))
            path.closeSubpath()
        }
    }
}

private struct Clouds: Shape {
    func path(in rect: CGRect) -> Path {
        var path = Path()
        for (x, y, width) in [(48.0, 46.0, 34.0), (112, 108, 44), (-8, 126, 40)] {
            var cloud = Path(roundedRect: CGRect(x: x, y: y, width: width, height: 9), cornerRadius: 4.5)
            cloud = cloud.union(Path(ellipseIn: CGRect(x: x + width * 0.22, y: y - 6, width: width * 0.45, height: 13)))
            path.addPath(cloud)
        }
        return path
    }
}

private struct Stars: Shape {
    func path(in rect: CGRect) -> Path {
        Path { path in
            for (x, y, size) in [(14.0, 18.0, 2.5), (56, 34, 1.5), (132, 40, 2.0), (124, 88, 1.5), (66, 12, 2.0),
                                 (140, 128, 2.5), (8, 78, 1.5), (110, 14, 1.2), (60, 66, 1.2), (138, 70, 1.2)] {
                path.addEllipse(in: CGRect(x: x, y: y, width: size, height: size))
            }
        }
    }
}
