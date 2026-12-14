// The drawing half of `screenshot-compose` (delivery/compose.py). Standard Apple frameworks only.
//
// One JSON request comes on standard input, and the first argument says which:
//   measure  the advance width of each string in a font at a size, the line metrics, the fonts the text was set in, and the
//            characters no font could draw (or, for a font file, the ones the file itself does not have);
//   segment  the word boundaries of each text in a language, from Core Foundation's CFStringTokenizer (word boundary
//            unit, the language's locale): the pieces that make up the text in order, spaces and punctuation included.
//            compose_layout.py decides which of them are places a line may break;
//   scan     reads the text in each capture with Vision (VNRecognizeTextRequest, accurate) and returns, for each match of
//            the request's patterns and of NSDataDetector's phone numbers, only its kind and its box in pixels. The text
//            that was read never leaves this process: it is not returned, printed or written, and errors do not quote it;
//   render   draws a scene (a background, rounded rectangles with a shadow, pictures clipped to a rounded rectangle, a frame
//            picture on top, lines of text at a baseline) and writes its pixels to standard output as raw 8-bit RGB rows,
//            top row first, nothing else. The PNG is made by compose.py, so no time or other metadata is ever written;
//   pixels   draws each picture at its own size and writes the pixels of the rectangles asked for to standard output as raw
//            8-bit RGBA rows (alpha premultiplied), top row first, rectangle after rectangle, nothing else. compose.py
//            decides which pixels a frame hides and whether they hold anything; this mode only reads.
// Coordinates are pixels with the origin at the top left. Line breaking, sizes and colours are decided by compose.py: this
// helper never wraps, shrinks or chooses anything. It reads only the files the request names (pictures, a font file), writes
// no file and opens no network connection. Errors go to standard error with exit code 2.
import CoreGraphics
import CoreText
import Foundation
import ImageIO
import Vision

let helperProtocol = 4

func fail(_ message: String) -> Never {
    FileHandle.standardError.write((message + "\n").data(using: .utf8)!)
    exit(2)
}

struct FontSpec: Codable {
    let kind: String          // "system" or "file"
    let weight: String?       // "bold" or "regular", for "system"
    let path: String?         // for "file"
    let name: String?         // PostScript name inside the file, optional
}

struct MeasureItem: Codable {
    let font: FontSpec
    let size: Double
    let language: String
    let texts: [String]
}

struct MeasureRequest: Codable {
    let items: [MeasureItem]
}

struct MeasureAnswer: Codable {
    let widths: [Double]
    let ascent: Double
    let descent: Double
    let fonts: [String]
    let missing: [[String]]   // per text: characters drawn with no glyph (U+XXXX)
    let fallback: [[String]]  // per text, for a font file: characters the file does not have (another font drew them)
}

struct SegmentItem: Codable {
    let language: String
    let texts: [String]
}

struct SegmentRequest: Codable {
    let items: [SegmentItem]
}

struct SegmentAnswer: Codable {
    let segments: [[String]]  // per text: its pieces, in order, joined back they are the text
}

struct Layer: Codable {
    let type: String          // "rect", "image", "overlay", "text"
    let rect: [Double]?
    let radius: Double?
    let color: [Double]?
    let shadow: Shadow?
    let path: String?
    let text: String?
    let font: FontSpec?
    let size: Double?
    let x: Double?
    let baseline: Double?
    let rtl: Bool?
    let language: String?
}

struct Shadow: Codable {
    let color: [Double]
    let blur: Double
    let offset: [Double]
}

struct Background: Codable {
    let type: String          // "solid" or "gradient"
    let color: [Double]?
    let colors: [[Double]]?
    let start: [Double]?
    let end: [Double]?
}

struct RenderRequest: Codable {
    let width: Int
    let height: Int
    let background: Background
    let layers: [Layer]
}

let space = CGColorSpace(name: CGColorSpace.sRGB)!
var fileFonts: [String: [CTFontDescriptor]] = [:]

func color(_ values: [Double]?) -> CGColor {
    guard let v = values, v.count == 3 || v.count == 4 else { fail("色の指定が不正です。") }
    let components: [CGFloat] = [CGFloat(v[0]), CGFloat(v[1]), CGFloat(v[2]), CGFloat(v.count == 4 ? v[3] : 1)]
    return CGColor(colorSpace: space, components: components)!
}

func makeFont(_ spec: FontSpec, _ size: Double, _ language: String) -> CTFont {
    if spec.kind == "file" {
        guard let path = spec.path else { fail("フォントファイルの場所がありません。") }
        if fileFonts[path] == nil {
            let url = URL(fileURLWithPath: path) as CFURL
            guard let list = CTFontManagerCreateFontDescriptorsFromURL(url) as? [CTFontDescriptor], !list.isEmpty else {
                fail("フォントファイルを読めません: \(path)")
            }
            fileFonts[path] = list
        }
        let list = fileFonts[path]!
        var chosen = list[0]
        if let name = spec.name {
            guard let match = list.first(where: {
                (CTFontDescriptorCopyAttribute($0, kCTFontNameAttribute) as? String) == name
            }) else { fail("フォントファイルに「\(name)」がありません。") }
            chosen = match
        }
        return CTFontCreateWithFontDescriptor(chosen, CGFloat(size), nil)
    }
    let type: CTFontUIFontType = spec.weight == "bold" ? .emphasizedSystem : .system
    guard let font = CTFontCreateUIFontForLanguage(type, CGFloat(size), language as CFString) else {
        fail("システムフォントを作れません（言語 \(language)）。")
    }
    return font
}

func line(_ text: String, _ font: CTFont, _ language: String, _ fill: CGColor?, _ rtl: Bool) -> CTLine {
    var direction = rtl ? CTWritingDirection.rightToLeft : CTWritingDirection.leftToRight
    let setting = withUnsafeBytes(of: &direction) { pointer in
        CTParagraphStyleSetting(spec: .baseWritingDirection, valueSize: MemoryLayout<CTWritingDirection>.size,
                                value: pointer.baseAddress!)
    }
    let style = withUnsafePointer(to: setting) { CTParagraphStyleCreate($0, 1) }
    var attributes: [CFString: Any] = [kCTFontAttributeName: font, kCTParagraphStyleAttributeName: style,
                                       kCTLanguageAttributeName: language as CFString]
    if let fill = fill {
        attributes[kCTForegroundColorAttributeName] = fill
    }
    let string = CFAttributedStringCreate(nil, text as CFString, attributes as CFDictionary)!
    return CTLineCreateWithAttributedString(string)
}

func codePoints(_ text: String, _ range: CFRange) -> [String] {
    let utf16 = Array(text.utf16)
    let start = max(0, range.location), end = min(utf16.count, range.location + range.length)
    guard start < end else { return [] }
    let piece = String(decoding: utf16[start..<end], as: UTF16.self)
    return piece.unicodeScalars.filter { !$0.properties.isWhitespace }.map { String(format: "U+%04X", $0.value) }
}

func measure(_ request: MeasureRequest) -> [MeasureAnswer] {
    var answers: [MeasureAnswer] = []
    for item in request.items {
        let font = makeFont(item.font, item.size, item.language)
        let primary = CTFontCopyPostScriptName(font) as String
        var widths: [Double] = [], fonts = Set<String>(), missing: [[String]] = [], fallback: [[String]] = []
        var ascent = Double(CTFontGetAscent(font)), descent = Double(CTFontGetDescent(font))
        for text in item.texts {
            let built = line(text, font, item.language, nil, false)
            var a: CGFloat = 0, d: CGFloat = 0, l: CGFloat = 0
            widths.append(Double(CTLineGetTypographicBounds(built, &a, &d, &l)))
            if !text.isEmpty {
                ascent = max(ascent, Double(a))
                descent = max(descent, Double(d))
            }
            var lost: [String] = [], borrowed: [String] = []
            for run in CTLineGetGlyphRuns(built) as! [CTRun] {
                let attributes = CTRunGetAttributes(run) as NSDictionary
                let runFont = attributes[kCTFontAttributeName as String] as! CTFont
                let name = CTFontCopyPostScriptName(runFont) as String
                fonts.insert(name)
                let count = CTRunGetGlyphCount(run)
                var glyphs = [CGGlyph](repeating: 0, count: count)
                CTRunGetGlyphs(run, CFRange(location: 0, length: count), &glyphs)
                let range = CTRunGetStringRange(run)
                if name.hasPrefix("LastResort") || glyphs.contains(0) {
                    lost += codePoints(text, range)
                } else if item.font.kind == "file" && name != primary {
                    borrowed += codePoints(text, range)
                }
            }
            missing.append(lost)
            fallback.append(borrowed)
        }
        answers.append(MeasureAnswer(widths: widths, ascent: ascent, descent: descent, fonts: fonts.sorted(),
                                     missing: missing, fallback: fallback))
    }
    return answers
}

func words(_ text: String, _ language: String) -> [String] {
    let string = text as NSString
    let length = string.length
    guard length > 0 else { return [] }
    let locale = CFLocaleCreate(nil, CFLocaleIdentifier(rawValue: language as CFString))
    guard let tokenizer = CFStringTokenizerCreate(nil, text as CFString, CFRange(location: 0, length: length),
                                                  kCFStringTokenizerUnitWordBoundary, locale) else {
        fail("文字の区切りを調べられません（言語 \(language)）。")
    }
    var pieces: [String] = [], position = 0
    while CFStringTokenizerAdvanceToNextToken(tokenizer) != [] {
        let range = CFStringTokenizerGetCurrentTokenRange(tokenizer)
        guard range.location >= position, range.length > 0, range.location + range.length <= length else { continue }
        if range.location > position {
            // What the tokenizer passed over is kept as a piece of its own, so the pieces always make up the text.
            pieces.append(string.substring(with: NSRange(location: position, length: range.location - position)))
        }
        pieces.append(string.substring(with: NSRange(location: range.location, length: range.length)))
        position = range.location + range.length
    }
    if position < length {
        pieces.append(string.substring(with: NSRange(location: position, length: length - position)))
    }
    return pieces
}

func segment(_ request: SegmentRequest) -> [SegmentAnswer] {
    return request.items.map { item in SegmentAnswer(segments: item.texts.map { words($0, item.language) }) }
}

struct ScanItem: Codable {
    let path: String
    let languages: [String]
}

struct ScanRules: Codable {
    let patterns: [String: String]  // kind -> ICU regular expression
    let phone: Bool                  // also NSDataDetector's phone numbers, as kind "phone"
    let digits: [String: Int]        // kind -> the fewest digits a match of that kind must hold to count
}

struct ScanRequest: Codable {
    let items: [ScanItem]
    let rules: ScanRules
}

struct Finding: Codable {
    let kind: String
    let box: [Int]  // x, y, width, height in pixels of the capture, from the top left
}

struct ScanAnswer: Codable {
    let width: Int
    let height: Int
    let lines: Int
    let findings: [Finding]
}

/// The recognition language Vision has for a listing language: the same code, else the first of the same language.
func recognitionLanguage(_ language: String, _ supported: [String]) -> String? {
    if supported.contains(language) { return language }
    let base = language.split(separator: "-").first.map(String.init) ?? language
    if base == "zh" { return supported.first { $0 == (language.contains("Hant") ? "zh-Hant" : "zh-Hans") } }
    return supported.first { $0 == base || $0.hasPrefix(base + "-") }
}

func pixelBox(_ rect: CGRect, _ width: Int, _ height: Int) -> [Int] {
    // Vision's rectangles are shares of the picture with the origin at the bottom left.
    let x = Int((rect.minX * Double(width)).rounded(.down))
    let y = Int(((1 - rect.maxY) * Double(height)).rounded(.down))
    let right = Int((rect.maxX * Double(width)).rounded(.up))
    let bottom = Int(((1 - rect.minY) * Double(height)).rounded(.up))
    let left = max(0, min(width, x)), top = max(0, min(height, y))
    return [left, top, max(0, min(width, right) - left), max(0, min(height, bottom) - top)]
}

func scan(_ request: ScanRequest) -> [ScanAnswer] {
    var patterns: [(String, NSRegularExpression)] = []
    for (kind, pattern) in request.rules.patterns.sorted(by: { $0.key < $1.key }) {
        guard let expression = try? NSRegularExpression(pattern: pattern) else { fail("読み取りの規則（\(kind)）を読めません。") }
        patterns.append((kind, expression))
    }
    let phones = request.rules.phone ? try? NSDataDetector(types: NSTextCheckingResult.CheckingType.phoneNumber.rawValue) : nil
    return request.items.map { item in
        let image = loadImage(item.path)
        let width = image.width, height = image.height
        let reading = VNRecognizeTextRequest()
        reading.recognitionLevel = .accurate
        reading.usesLanguageCorrection = false
        let supported = (try? reading.supportedRecognitionLanguages()) ?? []
        var chosen: [String] = []
        for language in item.languages + ["en-US"] {
            if let match = recognitionLanguage(language, supported), !chosen.contains(match) { chosen.append(match) }
        }
        reading.recognitionLanguages = chosen
        if #available(macOS 13.0, *) { reading.automaticallyDetectsLanguage = false }
        let handler = VNImageRequestHandler(cgImage: image, options: [:])
        do {
            try handler.perform([reading])
        } catch {
            fail("画像の文字を読み取れません（Vision）。")
        }
        let observations = reading.results ?? []
        var findings: [Finding] = []
        for observation in observations {
            guard let candidate = observation.topCandidates(1).first else { continue }
            let text = candidate.string
            let whole = NSRange(text.startIndex..., in: text)
            var matches: [(String, NSRange)] = []
            for (kind, expression) in patterns {
                matches += expression.matches(in: text, range: whole).map { (kind, $0.range) }
            }
            if let phones { matches += phones.matches(in: text, range: whole).map { ("phone", $0.range) } }
            var taken: [(String, NSRange)] = []
            for (kind, range) in matches {
                // The same place found twice (a pattern and the detector) is one finding.
                if taken.contains(where: { $0.0 == kind && NSIntersectionRange($0.1, range).length > 0 }) { continue }
                guard let span = Range(range, in: text) else { continue }
                if let fewest = request.rules.digits[kind], text[span].filter({ $0.isASCII && $0.isNumber }).count < fewest { continue }
                taken.append((kind, range))
                let rect = (try? candidate.boundingBox(for: span))?.boundingBox ?? observation.boundingBox
                findings.append(Finding(kind: kind, box: pixelBox(rect, width, height)))
            }
        }
        findings.sort { ($0.box[1], $0.box[0], $0.kind) < ($1.box[1], $1.box[0], $1.kind) }
        return ScanAnswer(width: width, height: height, lines: observations.count, findings: findings)
    }
}

func loadImage(_ path: String) -> CGImage {
    guard let source = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
          let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
        fail("画像を読めません: \(path)")
    }
    return image
}

func rectangle(_ values: [Double]?, _ height: Int) -> CGRect {
    guard let v = values, v.count == 4 else { fail("矩形の指定が不正です。") }
    // compose.py gives the top left corner; Core Graphics counts from the bottom left.
    return CGRect(x: v[0], y: Double(height) - v[1] - v[3], width: v[2], height: v[3])
}

func rounded(_ rect: CGRect, _ radius: Double?) -> CGPath {
    let r = min(CGFloat(radius ?? 0), rect.width / 2, rect.height / 2)
    return r > 0 ? CGPath(roundedRect: rect, cornerWidth: r, cornerHeight: r, transform: nil) : CGPath(rect: rect, transform: nil)
}

func render(_ request: RenderRequest) -> Data {
    let width = request.width, height = request.height
    guard width > 0, height > 0, width <= 8192, height <= 8192 else { fail("画像の寸法が不正です。") }
    let bitmap = CGBitmapInfo.byteOrder32Big.rawValue | CGImageAlphaInfo.noneSkipLast.rawValue
    guard let context = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
                                  space: space, bitmapInfo: bitmap) else { fail("描画の領域を作れません。") }
    context.setShouldSmoothFonts(false)
    context.setAllowsFontSmoothing(false)
    context.setShouldAntialias(true)
    context.interpolationQuality = .high
    let whole = CGRect(x: 0, y: 0, width: width, height: height)
    let back = request.background
    if back.type == "gradient" {
        guard let pair = back.colors, pair.count == 2, let start = back.start, let end = back.end else {
            fail("グラデーションの指定が不正です。")
        }
        let colors = [color(pair[0]), color(pair[1])] as CFArray
        let gradient = CGGradient(colorsSpace: space, colors: colors, locations: [0, 1])!
        context.drawLinearGradient(gradient, start: CGPoint(x: start[0], y: Double(height) - start[1]),
                                   end: CGPoint(x: end[0], y: Double(height) - end[1]),
                                   options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
    } else {
        context.setFillColor(color(back.color))
        context.fill(whole)
    }
    for layer in request.layers {
        switch layer.type {
        case "rect":
            let rect = rectangle(layer.rect, height)
            context.saveGState()
            if let shadow = layer.shadow {
                context.setShadow(offset: CGSize(width: shadow.offset[0], height: -shadow.offset[1]), blur: CGFloat(shadow.blur),
                                  color: color(shadow.color))
            }
            context.setFillColor(color(layer.color))
            context.addPath(rounded(rect, layer.radius))
            context.fillPath()
            context.restoreGState()
        case "image", "overlay":
            guard let path = layer.path else { fail("画像の場所がありません。") }
            let rect = rectangle(layer.rect, height)
            context.saveGState()
            if layer.type == "image" {
                context.addPath(rounded(rect, layer.radius))
                context.clip()
            }
            context.draw(loadImage(path), in: rect)
            context.restoreGState()
        case "text":
            guard let text = layer.text, let spec = layer.font, let size = layer.size, let x = layer.x,
                  let baseline = layer.baseline else { fail("文字の指定が不正です。") }
            let language = layer.language ?? "en"
            let built = line(text, makeFont(spec, size, language), language, color(layer.color), layer.rtl ?? false)
            context.textMatrix = .identity
            context.textPosition = CGPoint(x: x, y: Double(height) - baseline)
            CTLineDraw(built, context)
        default:
            fail("描画の層の種類が不正です: \(layer.type)")
        }
    }
    guard let data = context.data else { fail("描画の結果を読めません。") }
    let pixels = data.bindMemory(to: UInt8.self, capacity: width * height * 4)
    var out = Data(count: width * height * 3)
    out.withUnsafeMutableBytes { (target: UnsafeMutableRawBufferPointer) in
        let rgb = target.bindMemory(to: UInt8.self)
        var o = 0
        for i in stride(from: 0, to: width * height * 4, by: 4) {
            rgb[o] = pixels[i]
            rgb[o + 1] = pixels[i + 1]
            rgb[o + 2] = pixels[i + 2]
            o += 3
        }
    }
    return out
}

struct PixelItem: Codable {
    let path: String
    let rects: [[Int]]  // x, y, width, height in pixels of the picture, from the top left
}

struct PixelRequest: Codable {
    let items: [PixelItem]
}

func pixels(_ request: PixelRequest) -> Data {
    var out = Data()
    for item in request.items {
        let image = loadImage(item.path)
        let width = image.width, height = image.height
        guard width > 0, height > 0, width <= 16384, height <= 16384 else { fail("画像の寸法が不正です: \(item.path)") }
        let bitmap = CGBitmapInfo.byteOrder32Big.rawValue | CGImageAlphaInfo.premultipliedLast.rawValue
        guard let context = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
                                      space: space, bitmapInfo: bitmap) else { fail("画素を読む領域を作れません。") }
        // The picture is drawn at its own size, so each pixel is copied, not resampled.
        context.interpolationQuality = .none
        context.setBlendMode(.copy)
        context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        guard let data = context.data else { fail("画素を読めません: \(item.path)") }
        let bytes = data.bindMemory(to: UInt8.self, capacity: width * height * 4)
        for rect in item.rects {
            guard rect.count == 4, rect[0] >= 0, rect[1] >= 0, rect[2] > 0, rect[3] > 0, rect[0] + rect[2] <= width,
                  rect[1] + rect[3] <= height else { fail("読む範囲が画像の外にはみ出しています: \(item.path)") }
            for row in rect[1]..<(rect[1] + rect[3]) {
                let start = (row * width + rect[0]) * 4
                out.append(bytes + start, count: rect[2] * 4)
            }
        }
    }
    return out
}

let arguments = CommandLine.arguments
guard arguments.count == 2 else { fail("使い方: compose-render measure|segment|scan|render|pixels|version") }
if arguments[1] == "version" {
    print("{\"protocol\":\(helperProtocol)}")
    exit(0)
}
let input = FileHandle.standardInput.readDataToEndOfFile()
let decoder = JSONDecoder()
switch arguments[1] {
case "measure":
    guard let request = try? decoder.decode(MeasureRequest.self, from: input) else { fail("測る依頼のJSONを読めません。") }
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    FileHandle.standardOutput.write(try! encoder.encode(["items": measure(request)]))
case "segment":
    guard let request = try? decoder.decode(SegmentRequest.self, from: input) else { fail("区切りの依頼のJSONを読めません。") }
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    FileHandle.standardOutput.write(try! encoder.encode(["items": segment(request)]))
case "scan":
    guard let request = try? decoder.decode(ScanRequest.self, from: input) else { fail("読み取りの依頼のJSONを読めません。") }
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    FileHandle.standardOutput.write(try! encoder.encode(["items": scan(request)]))
case "render":
    guard let request = try? decoder.decode(RenderRequest.self, from: input) else { fail("描く依頼のJSONを読めません。") }
    FileHandle.standardOutput.write(render(request))
case "pixels":
    guard let request = try? decoder.decode(PixelRequest.self, from: input) else { fail("画素を読む依頼のJSONを読めません。") }
    FileHandle.standardOutput.write(pixels(request))
default:
    fail("使い方: compose-render measure|segment|scan|render|pixels|version")
}
