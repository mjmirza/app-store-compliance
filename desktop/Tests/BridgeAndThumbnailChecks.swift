import AppKit
import CoreGraphics
import Darwin
import Foundation
import ImageIO

/// StoreGateBridge と ThumbnailCache の確認。ブリッジは、失敗の仕方を決めた偽ワーカーと、本物の配信エンジンの両方で確かめる。
@main
struct BridgeAndThumbnailChecks {
    nonisolated(unsafe) static var failures = 0

    static func main() throws {
        let root = try temporaryFolder("storegate-bridge-checks")
        defer { try? FileManager.default.removeItem(at: root) }
        let fakes = try writeFakeWorkers(in: root)

        try checkReuse(fakes, root)
        try checkParallelCalls(fakes, root)
        try checkCrashAfterReceiptIsNotRunAgain(fakes, root)
        try checkWorkerKilledWhileIdle(fakes, root)
        try checkStopAnswerThenNextRequest(fakes, root)
        try checkNoHandshakeFallsBackToOneShot(fakes, root)
        try checkClosedInputDoesNotKillTheApp(fakes, root)
        try checkEmptyOneShotAnswer(fakes, root)
        try checkLargeAndUnusualAnswers(fakes, root)
        try checkShutdownAndIdleLifetime(fakes, root)
        try checkRealEngine(root)
        try checkThumbnailDownsampleAndInvalidation()

        if failures > 0 {
            print("BridgeAndThumbnailChecks: \(failures) failure(s)")
            exit(1)
        }
        print("BridgeAndThumbnailChecks: ok")
    }

    // MARK: - 偽ワーカー

    /// 失敗の仕方はファイル名で決める。実行した要求は保存先の runs.log に1行ずつ残す。
    static let fakeWorker = #"""
    import json, os, sys, time
    from pathlib import Path

    argv = sys.argv[1:]
    workspace = Path(argv[argv.index("--workspace") + 1])
    rest = argv[argv.index("--workspace") + 2:]
    mode = Path(__file__).stem


    def record(kind, args):
        with open(workspace / "runs.log", "a", encoding="utf-8") as stream:
            stream.write(json.dumps([kind, args], ensure_ascii=False) + "\n")


    if rest != ["worker"]:
        record("oneshot", rest)
        if mode == "empty":
            sys.exit(3)
        print(json.dumps({"ok": True, "mode": "oneshot", "args": rest}, ensure_ascii=False))
        sys.exit(0)
    if mode in ("silent", "empty"):
        time.sleep(0 if mode == "empty" else 30)
        sys.exit(3)
    answers = sys.stdout
    if mode == "badhello":
        answers.write("hello\n")
        answers.flush()
        time.sleep(30)
        sys.exit(0)
    answers.write(json.dumps({"worker": "storegate", "protocol": 1}) + "\n")
    answers.flush()
    if mode == "closed":
        os.close(0)
        time.sleep(2)
        os._exit(0)
    for raw in sys.stdin.buffer:
        if not raw.endswith(b"\n"):
            break
        args = json.loads(raw)["args"]
        record("worker", args)
        if args == ["crash"]:
            os._exit(1)
        if args == ["stop"]:
            os.close(0)
            answers.write(json.dumps({"error": "stopped"}) + "\n")
            answers.flush()
            time.sleep(1)
            os._exit(0)
        if args[:1] == ["sleep"]:
            time.sleep(float(args[1]))
        payload = {"ok": True, "args": args, "pid": os.getpid()}
        if args[:1] == ["big"]:
            payload["data"] = "x" * int(args[1])
        answers.write(json.dumps(payload, ensure_ascii=False) + "\n")
        answers.flush()
    """#

    struct Fakes {
        let good, silent, badhello, closed, empty: String
    }

    static func writeFakeWorkers(in root: URL) throws -> Fakes {
        func write(_ name: String) throws -> String {
            let url = root.appendingPathComponent("\(name).py")
            try fakeWorker.write(to: url, atomically: true, encoding: .utf8)
            return url.path
        }
        return Fakes(good: try write("good"), silent: try write("silent"), badhello: try write("badhello"),
                     closed: try write("closed"), empty: try write("empty"))
    }

    // MARK: - ブリッジ

    static func checkReuse(_ fakes: Fakes, _ root: URL) throws {
        let workspace = try temporaryFolder("reuse", in: root)
        let bridge = StoreGateBridge()
        defer { bridge.shutdownAll() }
        var pids: Set<Int> = []
        for index in 0..<3 {
            let answer = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["ping", "\(index)"]))
            expect(answer["ok"] as? Bool == true, "reuse: answer \(index)")
            pids.insert(answer["pid"] as? Int ?? -1)
        }
        expect(pids.count == 1, "reuse: one worker answers every call (\(pids))")
        expect(bridge.snapshot().spawned == 1, "reuse: one worker started (\(bridge.snapshot()))")
        expect(runs(workspace).count == 3, "reuse: each request ran once")
    }

    static func checkParallelCalls(_ fakes: Fakes, _ root: URL) throws {
        let workspace = try temporaryFolder("parallel", in: root)
        let bridge = StoreGateBridge()
        defer { bridge.shutdownAll() }
        let group = DispatchGroup()
        let script = fakes.good
        let path = workspace.path
        DispatchQueue.global().async(group: group) {
            _ = try? bridge.call(script: script, workspace: path, arguments: ["sleep", "2"])
        }
        Thread.sleep(forTimeInterval: 0.5)
        let started = Date()
        let quick = try object(bridge.call(script: script, workspace: path, arguments: ["quick"]))
        let elapsed = Date().timeIntervalSince(started)
        expect(quick["ok"] as? Bool == true, "parallel: quick call answered")
        expect(elapsed < 1.4, "parallel: a long call does not hold up another (\(elapsed) s)")
        group.wait()
        let calls = DispatchGroup()
        for index in 0..<4 {
            DispatchQueue.global().async(group: calls) {
                _ = try? bridge.call(script: script, workspace: path, arguments: ["sleep", "0.3", "\(index)"])
            }
        }
        calls.wait()
        expect(bridge.snapshot().idle <= 2, "parallel: at most two workers wait (\(bridge.snapshot()))")
        expect(runs(workspace).count == 6, "parallel: each request ran once")
    }

    static func checkCrashAfterReceiptIsNotRunAgain(_ fakes: Fakes, _ root: URL) throws {
        let workspace = try temporaryFolder("crash", in: root)
        let bridge = StoreGateBridge()
        defer { bridge.shutdownAll() }
        let answer = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["crash"]))
        expect(answer["error"] as? String == StoreGateBridge.interruptedMessage, "crash: reported as interrupted (\(answer))")
        let executed = runs(workspace)
        expect(executed.count == 1, "crash: the delivered request is not run again (\(executed))")
        let next = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["after-crash"]))
        expect(next["ok"] as? Bool == true, "crash: the next call gets a new worker")
    }

    static func checkWorkerKilledWhileIdle(_ fakes: Fakes, _ root: URL) throws {
        let workspace = try temporaryFolder("killed", in: root)
        let bridge = StoreGateBridge()
        defer { bridge.shutdownAll() }
        let first = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["first"]))
        guard let pid = first["pid"] as? Int else { return expect(false, "killed: no pid") }
        kill(pid_t(pid), SIGKILL)
        expect(waitUntilGone(pid), "killed: the worker ended")
        let second = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["second"]))
        expect(second["ok"] as? Bool == true && second["pid"] as? Int != pid, "killed: a new worker answers")
        expect(runs(workspace).filter { $0 == ["worker", ["second"]] }.count == 1, "killed: the request ran once")
    }

    static func checkStopAnswerThenNextRequest(_ fakes: Fakes, _ root: URL) throws {
        let workspace = try temporaryFolder("stop", in: root)
        let bridge = StoreGateBridge()
        defer { bridge.shutdownAll() }
        let stopped = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["stop"]))
        expect(stopped["error"] as? String == "stopped", "stop: the stop answer is returned")
        // 止まったワーカーは要求を受け取れない。届かなかった要求は、別のワーカーで1回だけ実行される。
        let next = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["after-stop"]))
        expect(next["ok"] as? Bool == true, "stop: the next request is answered (\(next))")
        let executed = runs(workspace)
        expect(executed.filter { $0 == ["worker", ["after-stop"]] }.count == 1 && !executed.contains { $0.first == AnyHashable("oneshot") },
               "stop: the next request ran once in a worker (\(executed))")
    }

    static func checkNoHandshakeFallsBackToOneShot(_ fakes: Fakes, _ root: URL) throws {
        for script in [fakes.silent, fakes.badhello] {
            let workspace = try temporaryFolder("handshake", in: root)
            var settings = StoreGateBridge.Settings()
            settings.handshakeTimeout = 1
            let bridge = StoreGateBridge(settings: settings)
            defer { bridge.shutdownAll() }
            let started = Date()
            let first = try object(bridge.call(script: script, workspace: workspace.path, arguments: ["a"]))
            expect(first["mode"] as? String == "oneshot", "handshake \(script): answered by a one-shot run (\(first))")
            expect(Date().timeIntervalSince(started) < 5, "handshake \(script): gave up on time")
            let second = try object(bridge.call(script: script, workspace: workspace.path, arguments: ["b"]))
            expect(second["mode"] as? String == "oneshot", "handshake \(script): stays one-shot for a while")
            let snapshot = bridge.snapshot()
            expect(snapshot.spawned == 1 && snapshot.oneShots == 2, "handshake \(script): no second worker (\(snapshot))")
            expect(runs(workspace) == [["oneshot", ["a"]], ["oneshot", ["b"]]], "handshake \(script): each request ran once")
        }
    }

    static func checkClosedInputDoesNotKillTheApp(_ fakes: Fakes, _ root: URL) throws {
        // 合図の後すぐに入力を閉じるワーカーには書き込めない（SIGPIPE ではなく EPIPE）。届いていないので単発で実行する。
        let workspace = try temporaryFolder("closed", in: root)
        let bridge = StoreGateBridge()
        defer { bridge.shutdownAll() }
        let answer = try object(bridge.call(script: fakes.closed, workspace: workspace.path, arguments: ["x"]))
        expect(answer["mode"] as? String == "oneshot", "closed: answered by a one-shot run (\(answer))")
        expect(runs(workspace) == [["oneshot", ["x"]]], "closed: the request ran once")
        expect(bridge.snapshot().spawned == 2, "closed: tried two workers first (\(bridge.snapshot()))")
    }

    static func checkEmptyOneShotAnswer(_ fakes: Fakes, _ root: URL) throws {
        let workspace = try temporaryFolder("empty", in: root)
        var settings = StoreGateBridge.Settings()
        settings.handshakeTimeout = 2
        let bridge = StoreGateBridge(settings: settings)
        defer { bridge.shutdownAll() }
        let answer = try object(bridge.call(script: fakes.empty, workspace: workspace.path, arguments: ["x"]))
        let message = answer["error"] as? String ?? ""
        expect(message.contains("終了コード 3"), "empty: the exit status is reported (\(answer))")
    }

    static func checkLargeAndUnusualAnswers(_ fakes: Fakes, _ root: URL) throws {
        let workspace = try temporaryFolder("large", in: root)
        let bridge = StoreGateBridge()
        defer { bridge.shutdownAll() }
        let big = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["big", "3000000"]))
        expect((big["data"] as? String)?.count == 3_000_000, "large: a 3 MB answer arrives whole")
        let unusual = ["改行\nを含む", "行区切り\u{2028}", "\"引用\"", "タブ\t", ""]
        let echoed = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: unusual))
        expect(echoed["args"] as? [String] == unusual, "unusual: arguments arrive unchanged (\(echoed))")
        expect(bridge.snapshot().spawned == 1, "unusual: one worker for both")
    }

    static func checkShutdownAndIdleLifetime(_ fakes: Fakes, _ root: URL) throws {
        let workspace = try temporaryFolder("shutdown", in: root)
        let bridge = StoreGateBridge()
        let first = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["one"]))
        bridge.shutdownAll()
        expect(waitUntilGone(first["pid"] as? Int ?? -1), "shutdown: the waiting worker ends after its input closes")
        let again = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["two"]))
        expect(again["ok"] as? Bool == true, "shutdown: later calls start a new worker")
        bridge.shutdownAll()

        var settings = StoreGateBridge.Settings()
        settings.idleLifetime = 1
        let short = StoreGateBridge(settings: settings)
        let idle = try object(short.call(script: fakes.good, workspace: workspace.path, arguments: ["three"]))
        expect(waitUntilGone(idle["pid"] as? Int ?? -1, seconds: 6), "idle lifetime: an unused worker is closed")
        expect(short.snapshot().idle == 0, "idle lifetime: nothing waits")
    }

    static func checkRealEngine(_ root: URL) throws {
        let repository = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent()
        let script = repository.appendingPathComponent("delivery/storegate.py").path
        guard FileManager.default.fileExists(atPath: script) else { return expect(false, "real: \(script) not found") }
        let workspace = try temporaryFolder("real", in: root)
        let bridge = StoreGateBridge()
        defer { bridge.shutdownAll() }
        let listed = try object(bridge.call(script: script, workspace: workspace.path, arguments: ["list"]))
        expect((listed["releases"] as? [Any])?.isEmpty == true, "real: empty list")
        let defaults = try object(bridge.call(script: script, workspace: workspace.path, arguments: ["defaults"]))
        expect(defaults["error"] == nil, "real: defaults")
        let unknown = try object(bridge.call(script: script, workspace: workspace.path, arguments: ["no-such-command"]))
        expect(unknown["error"] != nil, "real: an unknown command is an error answer")
        // 標準入力を読むコマンドが、次の要求を読んでしまわないこと。
        let checked = try object(bridge.call(script: script, workspace: workspace.path, arguments: ["tester-check"]))
        expect(checked["error"] == nil, "real: tester-check (\(checked))")
        let after = try object(bridge.call(script: script, workspace: workspace.path, arguments: ["list"]))
        expect((after["releases"] as? [Any])?.isEmpty == true, "real: the next request is answered")
        expect(bridge.snapshot().spawned == 1, "real: one worker for every call (\(bridge.snapshot()))")
    }

    // MARK: - サムネイル

    static func checkThumbnailDownsampleAndInvalidation() throws {
        let fm = FileManager.default
        let tempDir = try temporaryFolder("storegate-thumb-test")
        defer { try? fm.removeItem(at: tempDir) }

        let pngURL = tempDir.appendingPathComponent("sample.png")
        try writeSolidPNG(to: pngURL, width: 1200, height: 800, red: 220, green: 40, blue: 40)

        let cache = ThumbnailCache()
        guard let first = cache.image(path: pngURL.path, maxPixelSize: 200) else {
            return expect(false, "thumbnail: decode")
        }
        expect(max(first.size.width, first.size.height) <= 200, "thumbnail: downsampled (\(first.size))")
        // NSCache はメモリが逼迫するといつでも項目を捨てる。1回の取りこぼしは許し、3回のうち1回は再利用されること。
        let hits = (0..<3).filter { _ in
            let decoded = cache.image(path: pngURL.path, maxPixelSize: 200)
            return decoded != nil && cache.image(path: pngURL.path, maxPixelSize: 200) === decoded
        }.count
        expect(hits > 0, "thumbnail: cache hit")

        try writeSolidPNG(to: pngURL, width: 1600, height: 800, red: 40, green: 200, blue: 60)
        try fm.setAttributes([.modificationDate: Date().addingTimeInterval(5)], ofItemAtPath: pngURL.path)
        guard let updated = cache.image(path: pngURL.path, maxPixelSize: 200) else {
            return expect(false, "thumbnail: decode after change")
        }
        expect(updated !== first, "thumbnail: a changed file is decoded again")
        expect(Int(updated.size.width) == 200 && Int(updated.size.height) == 100, "thumbnail: aspect (\(updated.size))")

        let small = tempDir.appendingPathComponent("small.png")
        try writeSolidPNG(to: small, width: 40, height: 20, red: 0, green: 0, blue: 0)
        let kept = cache.image(path: small.path, maxPixelSize: 200)
        expect(kept.map { Int($0.size.width) == 40 && Int($0.size.height) == 20 } == true, "thumbnail: a small image is not enlarged")
        expect(cache.image(path: tempDir.appendingPathComponent("missing.png").path, maxPixelSize: 200) == nil,
               "thumbnail: a missing file gives nothing")
    }

    // MARK: - 道具

    static func expect(_ condition: Bool, _ message: @autoclosure () -> String) {
        if !condition {
            failures += 1
            print("FAIL: \(message())")
        }
    }

    static func object(_ data: Data) throws -> [String: Any] {
        guard let value = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw NSError(domain: "BridgeAndThumbnailChecks", code: 1,
                          userInfo: [NSLocalizedDescriptionKey: "not an object: \(String(decoding: data, as: UTF8.self))"])
        }
        return value
    }

    static func runs(_ workspace: URL) -> [[AnyHashable]] {
        guard let text = try? String(contentsOf: workspace.appendingPathComponent("runs.log"), encoding: .utf8) else { return [] }
        return text.split(separator: "\n").compactMap { line in
            guard let pair = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [Any], pair.count == 2,
                  let kind = pair[0] as? String, let args = pair[1] as? [String] else { return nil }
            return [kind, args]
        }
    }

    static func waitUntilGone(_ pid: Int, seconds: TimeInterval = 5) -> Bool {
        guard pid > 0 else { return false }
        let deadline = Date().addingTimeInterval(seconds)
        while Date() < deadline {
            if kill(pid_t(pid), 0) != 0 && errno == ESRCH { return true }
            Thread.sleep(forTimeInterval: 0.05)
        }
        return false
    }

    static func temporaryFolder(_ name: String, in parent: URL? = nil) throws -> URL {
        let base = parent ?? FileManager.default.temporaryDirectory
        let url = base.appendingPathComponent("\(name)-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    static func writeSolidPNG(to url: URL, width: Int, height: Int, red: UInt8, green: UInt8, blue: UInt8) throws {
        let bytesPerRow = width * 4
        var pixels = [UInt8](repeating: 0, count: bytesPerRow * height)
        for index in stride(from: 0, to: pixels.count, by: 4) {
            pixels[index] = red
            pixels[index + 1] = green
            pixels[index + 2] = blue
            pixels[index + 3] = 255
        }
        let image = pixels.withUnsafeMutableBytes { raw -> CGImage? in
            CGContext(data: raw.baseAddress, width: width, height: height, bitsPerComponent: 8, bytesPerRow: bytesPerRow,
                      space: CGColorSpaceCreateDeviceRGB(),
                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)?.makeImage()
        }
        guard let image, let destination = CGImageDestinationCreateWithURL(url as CFURL, "public.png" as CFString, 1, nil) else {
            throw NSError(domain: "BridgeAndThumbnailChecks", code: 2)
        }
        CGImageDestinationAddImage(destination, image, nil)
        guard CGImageDestinationFinalize(destination) else { throw NSError(domain: "BridgeAndThumbnailChecks", code: 3) }
    }
}
