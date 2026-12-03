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

        var symbol: String {
            ["complete": "checkmark.circle.fill", "partial": "circle.lefthalf.filled", "pending": "circle.dashed",
             "blocked": "exclamationmark.triangle.fill"][status] ?? "minus"
        }
    }

    var symbol: String {
        ["launched": "sparkles", "hopped": "arrow.up", "countdown": "clock", "go": "flag.fill",
         "confirming": "dot.radiowaves.up.forward", "hold": "pause.circle.fill"][state] ?? "wrench.and.screwdriver"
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
                ForEach(flight.systems) { system in
                    HStack(spacing: 6) {
                        Image(systemName: system.symbol)
                            .foregroundStyle(system.status == "blocked" ? Color.orange : Color.secondary)
                            .frame(width: 18)
                        Text(system.title)
                        Spacer(minLength: 8)
                        Text(system.statusLabel).foregroundStyle(.secondary)
                    }
                    .font(.callout)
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
        .storeGateCheckID("launch-tower-\(key)")
        .task(id: flight.state) {
            guard flight.state == "launched", !reduceMotion,
                  FlightLog(url: workspace.appendingPathComponent("flight-seen.json")).claim(key) else { return }
            await liftOff()
        }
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

    private var sky: Color {
        let level = onPad ? 0.7 : flight.altitude
        return Color(red: 0.24 - 0.21 * level, green: 0.48 - 0.43 * level, blue: 0.62 - 0.47 * level)
    }

    private var lift: CGFloat {
        if onPad { return 0 }
        return flight.state == "launched" ? -28 : flight.state == "hopped" ? -16 : 0
    }

    private var flying: Bool { flight.state == "launched" || flight.state == "hopped" }

    var body: some View {
        ZStack {
            sky
            Stars().fill(.white).opacity(flight.altitude)
            Rectangle().fill(Color(red: 0.03, green: 0.07, blue: 0.12))
                .frame(height: 22).frame(maxHeight: .infinity, alignment: .bottom)
            Tower().stroke(Self.mint, lineWidth: 2)
            arms
            lamps
            rocket.offset(y: lift)
        }
        .frame(width: 150, height: 200)
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .animation(reduceMotion ? nil : .easeOut(duration: 0.25), value: flight.systems.map(\.status))
    }

    private var arms: some View {
        // 管制がそろうと接続アームが実線になる。打ち上げ後は機体から離れる。
        Path { path in
            for y in [78.0, 120.0] {
                path.move(to: CGPoint(x: 42, y: y))
                path.addLine(to: CGPoint(x: flying && !onPad ? 56 : 78, y: y))
            }
        }
        .stroke(Self.mint, style: StrokeStyle(lineWidth: 3, dash: flight.status("control") == "complete" ? [] : [4, 4]))
    }

    private var lamps: some View {
        ForEach(0..<4, id: \.self) { index in
            Circle()
                .fill(flight.allSystemsReady ? Color.yellow : Color.white.opacity(0.2))
                .frame(width: 5, height: 5)
                .position(x: 20, y: 150 - CGFloat(index) * 34)
                .animation(reduceMotion ? nil : .easeOut(duration: 0.25).delay(Double(index) * 0.15),
                           value: flight.allSystemsReady)
        }
    }

    private var rocket: some View {
        ZStack {
            if flying || onPad { Flame().fill(.orange).opacity(onPad ? 0 : 1) }
            part(Fins(), status: flight.status("airframe"), fill: Self.mint)
            part(Hull(), status: flight.status("airframe"), fill: .white)
            part(Nose(), status: flight.status("payload"), fill: .white)
            // 燃料ゲージ。試験の確認が取れた分だけ満ちる。
            part(Gauge(level: 1), status: "pending", fill: .clear)
            Gauge(level: fuel).fill(.orange)
        }
        .frame(width: 150, height: 200)
    }

    private var fuel: Double {
        guard let trial = flight.systems.first(where: { $0.id == "trial" }), trial.total > 0 else { return 0 }
        return Double(trial.passed) / Double(trial.total)
    }

    @ViewBuilder private func part(_ shape: some Shape, status: String, fill: Color) -> some View {
        if status == "complete" || flight.state == "launched" {
            shape.fill(fill)
        } else {
            shape.fill(Color.white.opacity(status == "partial" ? 0.3 : 0.06))
            shape.stroke(status == "blocked" ? Color.orange : Color.white.opacity(0.8),
                         style: StrokeStyle(lineWidth: 1.5, dash: [4, 3]))
        }
    }
}

// 座標はすべて 150×200 の絵に対するもの。
private func polygon(_ points: [(CGFloat, CGFloat)]) -> Path {
    Path { path in
        path.addLines(points.map { CGPoint(x: $0.0, y: $0.1) })
        path.closeSubpath()
    }
}

private struct Hull: Shape {
    func path(in rect: CGRect) -> Path { polygon([(78, 76), (112, 76), (112, 164), (78, 164)]) }
}

private struct Nose: Shape {
    func path(in rect: CGRect) -> Path {
        Path { path in
            path.move(to: CGPoint(x: 78, y: 76))
            path.addQuadCurve(to: CGPoint(x: 95, y: 34), control: CGPoint(x: 78, y: 50))
            path.addQuadCurve(to: CGPoint(x: 112, y: 76), control: CGPoint(x: 112, y: 50))
            path.closeSubpath()
        }
    }
}

private struct Fins: Shape {
    func path(in rect: CGRect) -> Path {
        var path = polygon([(78, 134), (64, 170), (78, 164)])
        path.addPath(polygon([(112, 134), (126, 170), (112, 164)]))
        return path
    }
}

private struct Gauge: Shape {
    var level: Double
    func path(in rect: CGRect) -> Path {
        Path(CGRect(x: 90, y: 154 - 62 * level, width: 10, height: 62 * level))
    }
}

private struct Flame: Shape {
    func path(in rect: CGRect) -> Path { polygon([(84, 166), (106, 166), (95, 196)]) }
}

private struct Tower: Shape {
    func path(in rect: CGRect) -> Path {
        Path { path in
            for x in [26.0, 42.0] {
                path.move(to: CGPoint(x: x, y: 50))
                path.addLine(to: CGPoint(x: x, y: 178))
            }
            for y in stride(from: 50.0, to: 178.0, by: 32) {
                path.move(to: CGPoint(x: 26, y: y))
                path.addLine(to: CGPoint(x: 42, y: y))
                path.addLine(to: CGPoint(x: 26, y: y + 32))
            }
        }
    }
}

private struct Stars: Shape {
    func path(in rect: CGRect) -> Path {
        Path { path in
            for (x, y) in [(14.0, 18.0), (54, 34), (132, 22), (122, 88), (62, 12), (140, 128), (10, 84)] {
                path.addEllipse(in: CGRect(x: x, y: y, width: 2.5, height: 2.5))
            }
        }
    }
}
