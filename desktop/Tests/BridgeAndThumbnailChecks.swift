import AppKit
import CoreGraphics
import Foundation
import ImageIO

@main
struct BridgeAndThumbnailChecks {
    static func main() throws {
        try checkBridgePersistentWorker()
        try checkThumbnailDownsampleAndInvalidation()
        print("BridgeAndThumbnailChecks: ok")
    }

    private static func checkBridgePersistentWorker() throws {
        let fm = FileManager.default
        let tempDir = fm.temporaryDirectory.appendingPathComponent("storegate-bridge-test-\(UUID().uuidString)")
        try fm.createDirectory(at: tempDir, withIntermediateDirectories: true)
        defer {
            StoreGateBridge.shared.shutdownAll()
            try? fm.removeItem(at: tempDir)
        }

        // Locate delivery/storegate.py relative to repository root (current working directory)
        let repoRoot = URL(fileURLWithPath: fm.currentDirectoryPath)
        let script = repoRoot.appendingPathComponent("delivery/storegate.py").path
        precondition(fm.fileExists(atPath: script), "delivery/storegate.py not found at \(script)")

        let bridge = StoreGateBridge()
        defer { bridge.shutdownAll() }

        // 1. Multiple sequential calls on warm worker
        let firstData = try bridge.call(script: script, workspace: tempDir.path, arguments: ["list"])
        let firstJSON = try JSONSerialization.jsonObject(with: firstData) as? [String: Any]
        precondition((firstJSON?["releases"] as? [Any])?.isEmpty == true, "Expected empty releases on first list")

        let secondData = try bridge.call(script: script, workspace: tempDir.path, arguments: ["defaults"])
        let secondJSON = try JSONSerialization.jsonObject(with: secondData) as? [String: Any]
        precondition(secondJSON?["error"] == nil, "Expected defaults to succeed on warm worker")

        // 2. Bad command returns JSON error without crashing worker
        let errorData = try bridge.call(script: script, workspace: tempDir.path, arguments: ["unknown-subcommand"])
        let errorJSON = try JSONSerialization.jsonObject(with: errorData) as? [String: Any]
        precondition(errorJSON?["error"] != nil, "Expected error payload on unknown command")

        // 3. Shutdown and auto-respawn
        bridge.shutdownAll()
        let afterShutdown = try bridge.call(script: script, workspace: tempDir.path, arguments: ["list"])
        let afterJSON = try JSONSerialization.jsonObject(with: afterShutdown) as? [String: Any]
        precondition((afterJSON?["releases"] as? [Any])?.isEmpty == true, "Expected worker to respawn after shutdown")
    }

    private static func checkThumbnailDownsampleAndInvalidation() throws {
        let fm = FileManager.default
        let tempDir = fm.temporaryDirectory.appendingPathComponent("storegate-thumb-test-\(UUID().uuidString)")
        try fm.createDirectory(at: tempDir, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: tempDir) }

        let pngURL = tempDir.appendingPathComponent("sample.png")
        try writeSolidPNG(to: pngURL, width: 1200, height: 800, red: 220, green: 40, blue: 40)

        let cache = ThumbnailCache()
        guard let first = cache.image(path: pngURL.path, maxPixelSize: 200) else {
            fatalError("Failed to decode downsampled thumbnail")
        }
        precondition(max(first.size.width, first.size.height) <= 200,
                     "Expected downsampled max dimension <= 200, got \(first.size)")

        // Cache hit returns identical NSImage instance
        guard let hit = cache.image(path: pngURL.path, maxPixelSize: 200) else {
            fatalError("Expected cache hit")
        }
        precondition(first === hit, "Expected identical cached NSImage instance on repeat call")

        // Updating file size + mtime invalidates cache entry
        try writeSolidPNG(to: pngURL, width: 1600, height: 800, red: 40, green: 200, blue: 60)
        let futureDate = Date().addingTimeInterval(5)
        try fm.setAttributes([.modificationDate: futureDate], ofItemAtPath: pngURL.path)

        guard let updated = cache.image(path: pngURL.path, maxPixelSize: 200) else {
            fatalError("Failed to decode updated thumbnail")
        }
        precondition(updated !== first, "Expected cache invalidation after file modification")
        precondition(Int(updated.size.width) == 200 && Int(updated.size.height) == 100,
                     "Expected updated aspect ratio 200x100, got \(updated.size)")
    }

    private static func writeSolidPNG(to url: URL, width: Int, height: Int, red: UInt8, green: UInt8, blue: UInt8) throws {
        let bytesPerRow = width * 4
        var pixels = [UInt8](repeating: 0, count: bytesPerRow * height)
        for i in stride(from: 0, to: pixels.count, by: 4) {
            pixels[i] = red
            pixels[i + 1] = green
            pixels[i + 2] = blue
            pixels[i + 3] = 255
        }
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        guard let context = CGContext(
            data: &pixels,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: bytesPerRow,
            space: colorSpace,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ), let cgImage = context.makeImage() else {
            fatalError("Failed to create test CGImage")
        }
        guard let dest = CGImageDestinationCreateWithURL(url as CFURL, "public.png" as CFString, 1, nil) else {
            fatalError("Failed to create PNG destination")
        }
        CGImageDestinationAddImage(dest, cgImage, nil)
        guard CGImageDestinationFinalize(dest) else {
            fatalError("Failed to finalize test PNG")
        }
    }
}
