import AppKit
import Foundation
import ImageIO

/// ImageIO のダウンサンプリングと NSCache を使って、サムネイルとアプリアイコンのデコード負荷とメモリ使用量を抑える。
final class ThumbnailCache: @unchecked Sendable {
    static let shared = ThumbnailCache()

    private let cache: NSCache<NSString, NSImage>

    init(countLimit: Int = 128, totalCostLimit: Int = 32 * 1024 * 1024) {
        let cache = NSCache<NSString, NSImage>()
        cache.countLimit = countLimit
        cache.totalCostLimit = totalCostLimit
        cache.evictsObjectsWithDiscardedContent = false
        self.cache = cache
    }

    func image(path: String, maxPixelSize: Int) -> NSImage? {
        let targetSize = max(1, maxPixelSize)
        let key = cacheKey(path: path, maxPixelSize: targetSize)
        if let cached = cache.object(forKey: key) {
            return cached
        }
        let url = URL(fileURLWithPath: path)
        guard let decoded = Self.downsample(url: url, maxPixelSize: targetSize) else {
            return nil
        }
        let cost = estimatedBytes(decoded)
        cache.setObject(decoded, forKey: key, cost: cost)
        return decoded
    }

    private struct ImageBox: @unchecked Sendable {
        let image: NSImage?
    }

    private struct ImageMapBox: @unchecked Sendable {
        let images: [String: NSImage]
    }

    func load(path: String, maxPixelSize: Int) async -> NSImage? {
        await Task.detached(priority: .userInitiated) { [self] in
            ImageBox(image: self.image(path: path, maxPixelSize: maxPixelSize))
        }.value.image
    }

    func loadBatch(items: [(String, String)], maxPixelSize: Int) async -> [String: NSImage] {
        await Task.detached(priority: .utility) { [self] in
            var loaded: [String: NSImage] = [:]
            loaded.reserveCapacity(items.count)
            for (key, path) in items {
                if let image = self.image(path: path, maxPixelSize: maxPixelSize) {
                    loaded[key] = image
                }
            }
            return ImageMapBox(images: loaded)
        }.value.images
    }

    func clear() {
        cache.removeAllObjects()
    }

    private func cacheKey(path: String, maxPixelSize: Int) -> NSString {
        let attrs = try? FileManager.default.attributesOfItem(atPath: path)
        let mtime = (attrs?[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0
        let size = (attrs?[.size] as? NSNumber)?.int64Value ?? 0
        return "\(path)|\(maxPixelSize)|\(Int64(mtime * 1000))|\(size)" as NSString
    }

    private func estimatedBytes(_ image: NSImage) -> Int {
        if let rep = image.representations.first, rep.pixelsWide > 0, rep.pixelsHigh > 0 {
            return rep.pixelsWide * rep.pixelsHigh * 4
        }
        let width = max(1, Int(image.size.width))
        let height = max(1, Int(image.size.height))
        return width * height * 4
    }

    static func downsample(url: URL, maxPixelSize: Int) -> NSImage? {
        let sourceOptions: [CFString: Any] = [
            kCGImageSourceShouldCache: false,
        ]
        if let source = CGImageSourceCreateWithURL(url as CFURL, sourceOptions as CFDictionary) {
            let thumbnailOptions: [CFString: Any] = [
                kCGImageSourceCreateThumbnailFromImageAlways: true,
                kCGImageSourceCreateThumbnailWithTransform: true,
                kCGImageSourceShouldCacheImmediately: true,
                kCGImageSourceThumbnailMaxPixelSize: max(1, maxPixelSize),
            ]
            if let cgImage = CGImageSourceCreateThumbnailAtIndex(source, 0, thumbnailOptions as CFDictionary) {
                return NSImage(cgImage: cgImage, size: NSSize(width: cgImage.width, height: cgImage.height))
            }
        }
        return NSImage(contentsOf: url)
    }
}
