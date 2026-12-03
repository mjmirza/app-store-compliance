// アプリアイコンの描画。使い方: swift desktop/Resources/render-icon.swift desktop/Resources/AppIcon.png
import AppKit

let size = 1024
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size, bitsPerSample: 8,
                           samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                           bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)

func color(_ r: Double, _ g: Double, _ b: Double) -> NSColor { NSColor(red: r, green: g, blue: b, alpha: 1) }
func shape(_ points: [(Double, Double)], _ fill: NSColor) {
    let path = NSBezierPath()
    path.move(to: NSPoint(x: points[0].0, y: points[0].1))
    for point in points.dropFirst() { path.line(to: NSPoint(x: point.0, y: point.1)) }
    path.close()
    fill.setFill()
    path.fill()
}

let background = NSBezierPath(roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 185, yRadius: 185)
NSGradient(starting: color(0.10, 0.45, 0.45), ending: color(0.04, 0.08, 0.20))!.draw(in: background, angle: 90)
background.addClip()

color(1, 1, 1).setFill()
for (x, y, r) in [(240.0, 800.0, 7.0), (380, 720, 4), (790, 830, 6), (820, 620, 4), (200, 560, 4)] {
    NSBezierPath(ovalIn: NSRect(x: x - r, y: y - r, width: r * 2, height: r * 2)).fill()
}

// 発射塔
let mint = color(0.45, 0.86, 0.73)
let tower = NSBezierPath()
tower.lineWidth = 20
for x in [250.0, 350.0] { tower.move(to: NSPoint(x: x, y: 220)); tower.line(to: NSPoint(x: x, y: 700)) }
for y in stride(from: 220.0, to: 700.0, by: 120) {
    tower.move(to: NSPoint(x: 250, y: y)); tower.line(to: NSPoint(x: 350, y: y + 120))
    tower.move(to: NSPoint(x: 250, y: y + 120)); tower.line(to: NSPoint(x: 350, y: y + 120))
}
for y in [460.0, 580.0] { tower.move(to: NSPoint(x: 350, y: y)); tower.line(to: NSPoint(x: 500, y: y)) }
mint.setStroke()
tower.stroke()

// 地面と炎
shape([(100, 100), (924, 100), (924, 220), (100, 220)], color(0.03, 0.06, 0.12))
shape([(545, 300), (655, 300), (600, 190)], color(1.0, 0.62, 0.22))

// ロケット
let white = color(0.96, 0.97, 0.98)
shape([(520, 300), (460, 300), (520, 430)], mint)
shape([(680, 300), (740, 300), (680, 430)], mint)
let body = NSBezierPath()
body.move(to: NSPoint(x: 515, y: 300))
body.line(to: NSPoint(x: 515, y: 620))
body.curve(to: NSPoint(x: 600, y: 850), controlPoint1: NSPoint(x: 515, y: 730), controlPoint2: NSPoint(x: 555, y: 810))
body.curve(to: NSPoint(x: 685, y: 620), controlPoint1: NSPoint(x: 645, y: 810), controlPoint2: NSPoint(x: 685, y: 730))
body.line(to: NSPoint(x: 685, y: 300))
body.close()
white.setFill()
body.fill()
color(0.10, 0.45, 0.45).setFill()
NSBezierPath(ovalIn: NSRect(x: 558, y: 560, width: 84, height: 84)).fill()

NSGraphicsContext.current?.flushGraphics()
try rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
