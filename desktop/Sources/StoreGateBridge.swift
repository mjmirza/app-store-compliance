import Darwin
import Foundation

/// 配信エンジン（delivery/storegate.py）を呼ぶ窓口。
///
/// 呼ぶたびに Python を起動する待ち時間を省くため、`storegate.py worker` を常駐させて使い回す。守ること:
/// - 要求が届いた後に応答が途切れたら、やり直さない。提出や公開を二重に実行しないよう、実行されたか分からないと返す。
/// - 要求が届かなかったと確かなとき（書き込めなかった、起動の合図が来なかった）だけ、別のワーカーか単発の起動で実行する。
/// - 長い処理（ビルドなど）の間も、ほかの呼び出しは別のワーカーで並行して進む。
/// - 終わるときに実行中の処理を止めない。待機中のワーカーの入力を閉じ、ワーカーは自分で終わる。
final class StoreGateBridge: @unchecked Sendable {
    static let shared = StoreGateBridge()

    struct Settings: Sendable {
        /// Python を起動するコマンド。末尾に storegate.py と引数が続く。
        var launcher = ["/usr/bin/env", "python3"]
        /// 起動の合図（1行目）を待つ時間。過ぎたら単発の起動に切り替える。
        var handshakeTimeout: TimeInterval = 15
        /// 合図が来なかった後、常駐を試さずに単発で起動する期間。
        var oneShotCooldown: TimeInterval = 60
        /// 保存先ごとに待機させておくワーカーの数。
        var maxIdleWorkers = 2
        /// 待機のまま使われなければ閉じるまでの時間。
        var idleLifetime: TimeInterval = 300
        /// 1つのワーカーに任せる要求の数。超えたら新しいワーカーに替える。
        var requestsPerWorker = 500
        /// 1つの応答として受け取る上限。
        var maxAnswerBytes = 256 * 1024 * 1024
        /// 入力を閉じた後、自分で終わるのを待つ時間。過ぎたら終了を求める。
        var exitGrace: TimeInterval = 30
    }

    struct Snapshot: Equatable, Sendable {
        var spawned = 0
        var idle = 0
        var oneShots = 0
    }

    static let interruptedMessage = "配信エンジンの応答が途中で途切れました。処理が実行されたかどうか分からないため、自動ではやり直していません。一覧を読み直して状態を確かめてから、必要なら実行し直してください。"

    private struct Key: Hashable {
        let script: String
        let workspace: String
    }

    private enum Failure: Error {
        case handshake
        case ended
        case timedOut
        case tooLarge
    }

    private let settings: Settings
    private let lock = NSLock()
    private var idle: [Key: [Worker]] = [:]
    private var oneShotUntil: [Key: Date] = [:]
    private var generation = 0
    private var counts = Snapshot()
    private var observer: NSObjectProtocol?

    init(settings: Settings = Settings()) {
        self.settings = settings
        observer = NotificationCenter.default.addObserver(
            forName: NSNotification.Name("NSApplicationWillTerminateNotification"), object: nil, queue: nil
        ) { [weak self] _ in
            self?.shutdownAll()
        }
    }

    deinit {
        if let observer { NotificationCenter.default.removeObserver(observer) }
    }

    /// `storegate.py --workspace <workspace> <arguments>` の応答（JSON 1つ）を返す。
    /// 応答が途切れたときや単発の起動が何も返さなかったときは、`error` を持つ JSON を返す。
    func call(script: String, workspace: String, arguments: [String]) throws -> Data {
        let key = Key(script: script, workspace: workspace)
        var request = try JSONSerialization.data(withJSONObject: ["args": arguments])
        request.append(0x0A)
        if usesOneShot(key) {
            return try runOneShot(key, arguments)
        }
        // 書き込めなかった要求は、どのワーカーにも届いていない。別のワーカーで1回だけ試す。
        for _ in 0..<2 {
            let worker: Worker
            do {
                worker = try checkout(key)
            } catch {
                startOneShotPeriod(key)
                return try runOneShot(key, arguments)
            }
            guard worker.send(request) else {
                worker.retire(grace: settings.exitGrace)
                continue
            }
            do {
                let answer = try worker.readLine(deadline: nil, maxBytes: settings.maxAnswerBytes)
                checkin(worker, key)
                return answer
            } catch {
                // 要求は届いている。実行されたかどうか分からないので、二重に実行しないよう、やり直さない。
                worker.retire(grace: settings.exitGrace)
                return Self.errorAnswer(Self.interruptedMessage)
            }
        }
        return try runOneShot(key, arguments)
    }

    /// 待機中のワーカーの入力を閉じる。実行中のワーカーは、応答を返した後に閉じる。以後の呼び出しは新しいワーカーを起こす。
    func shutdownAll() {
        lock.lock()
        let waiting = idle.values.flatMap { $0 }
        idle.removeAll()
        oneShotUntil.removeAll()
        generation += 1
        counts.idle = 0
        lock.unlock()
        waiting.forEach { $0.retire(grace: settings.exitGrace) }
    }

    func snapshot() -> Snapshot {
        lock.lock()
        defer { lock.unlock() }
        return counts
    }

    // MARK: - ワーカーの貸し借り

    private func checkout(_ key: Key) throws -> Worker {
        var stale: [Worker] = []
        var found: Worker?
        lock.lock()
        var candidates = idle.removeValue(forKey: key) ?? []
        while found == nil, let candidate = candidates.popLast() {
            if candidate.generation == generation, candidate.served < settings.requestsPerWorker, candidate.idleAndAlive {
                found = candidate
            } else {
                stale.append(candidate)
            }
        }
        if !candidates.isEmpty { idle[key] = candidates }
        counts.idle = idle.values.reduce(0) { $0 + $1.count }
        let current = generation
        if found == nil { counts.spawned += 1 }
        lock.unlock()
        stale.forEach { $0.retire(grace: settings.exitGrace) }
        if let found { return found }

        let worker = try Worker(launcher: settings.launcher, script: key.script, workspace: key.workspace,
                                generation: current)
        do {
            try worker.handshake(timeout: settings.handshakeTimeout)
        } catch {
            worker.stop()
            throw error
        }
        return worker
    }

    private func checkin(_ worker: Worker, _ key: Key) {
        worker.served += 1
        lock.lock()
        let keep = worker.generation == generation && worker.served < settings.requestsPerWorker
            && (idle[key]?.count ?? 0) < settings.maxIdleWorkers
        var token = 0
        if keep {
            worker.idleToken += 1
            token = worker.idleToken
            idle[key, default: []].append(worker)
            counts.idle += 1
        }
        lock.unlock()
        guard keep else {
            worker.retire(grace: settings.exitGrace)
            return
        }
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + settings.idleLifetime) { [weak self, token] in
            self?.reap(worker, key: key, token: token)
        }
    }

    private func reap(_ worker: Worker, key: Key, token: Int) {
        lock.lock()
        var removed = false
        if worker.idleToken == token, var list = idle[key], let index = list.firstIndex(where: { $0 === worker }) {
            list.remove(at: index)
            idle[key] = list.isEmpty ? nil : list
            counts.idle -= 1
            removed = true
        }
        lock.unlock()
        if removed { worker.retire(grace: settings.exitGrace) }
    }

    private func usesOneShot(_ key: Key) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        guard let until = oneShotUntil[key] else { return false }
        if until > Date() { return true }
        oneShotUntil[key] = nil
        return false
    }

    private func startOneShotPeriod(_ key: Key) {
        lock.lock()
        oneShotUntil[key] = Date().addingTimeInterval(settings.oneShotCooldown)
        lock.unlock()
    }

    // MARK: - 単発の起動

    /// 1回だけ起動して応答を読む。標準入力は空にする（入力を読むコマンドがアプリの入力を待たないように）。
    private func runOneShot(_ key: Key, _ arguments: [String]) throws -> Data {
        lock.lock()
        counts.oneShots += 1
        lock.unlock()
        let process = Process()
        process.environment = Self.environment()
        process.executableURL = URL(fileURLWithPath: settings.launcher[0])
        process.arguments = Array(settings.launcher.dropFirst()) + [key.script, "--workspace", key.workspace] + arguments
        let output = Pipe()
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        try process.run()
        let result = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        try? output.fileHandleForReading.close()
        if result.allSatisfy({ [0x20, 0x09, 0x0A, 0x0D].contains($0) }) {
            return Self.errorAnswer("配信エンジンから応答がありませんでした（終了コード \(process.terminationStatus)）。Python 3と保存先を確認してください。")
        }
        return result
    }

    private static func environment() -> [String: String] {
        var environment = ProcessInfo.processInfo.environment
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        environment["PYTHONUNBUFFERED"] = "1"
        return environment
    }

    static func errorAnswer(_ message: String) -> Data {
        (try? JSONSerialization.data(withJSONObject: ["error": message])) ?? Data(#"{"error":"配信エンジンの応答を作れませんでした。"}"#.utf8)
    }

    // MARK: - 常駐ワーカー

    /// 1つの `storegate.py worker`。貸し出し中は1つの呼び出しだけが使う。
    private final class Worker: @unchecked Sendable {
        let generation: Int
        /// 貸し借りの記録。`served` は借り手だけが、`idleToken` はブリッジの鍵の内側だけが変える。
        var served = 0
        var idleToken = 0
        private let process = Process()
        private let input: FileHandle
        private let output: FileHandle
        private let exited = DispatchSemaphore(value: 0)
        private var buffer = Data()
        private var scanned = 0

        init(launcher: [String], script: String, workspace: String, generation: Int) throws {
            self.generation = generation
            let requests = Pipe()
            let answers = Pipe()
            input = requests.fileHandleForWriting
            output = answers.fileHandleForReading
            process.environment = StoreGateBridge.environment()
            process.executableURL = URL(fileURLWithPath: launcher[0])
            process.arguments = Array(launcher.dropFirst()) + [script, "--workspace", workspace, "worker"]
            process.standardInput = requests
            process.standardOutput = answers
            process.standardError = FileHandle.nullDevice
            let exited = self.exited
            process.terminationHandler = { _ in exited.signal() }
            // 読み手が先に閉じても、書き込みはシグナル（アプリの終了）ではなく EPIPE で失敗させる。
            _ = fcntl(input.fileDescriptor, F_SETNOSIGPIPE, 1)
            try process.run()
        }

        /// 1行目が `{"worker": "storegate", "protocol": 1}` であることを、時間内に確かめる。
        func handshake(timeout: TimeInterval) throws {
            let line = try readLine(deadline: Date().addingTimeInterval(timeout), maxBytes: 64 * 1024)
            guard let hello = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
                  hello["worker"] as? String == "storegate", hello["protocol"] as? Int == 1 else {
                throw Failure.handshake
            }
        }

        /// 待機中のまま使える状態か。動いていて、読み残しも予期しない出力（終わりを含む）もないこと。
        var idleAndAlive: Bool {
            guard process.isRunning, buffer.isEmpty else { return false }
            var poller = pollfd(fd: output.fileDescriptor, events: Int16(POLLIN), revents: 0)
            return poll(&poller, 1, 0) == 0
        }

        /// 要求をすべて書けたら true。false なら改行まで届いておらず、ワーカーは要求を実行しない。
        func send(_ request: Data) -> Bool {
            let descriptor = input.fileDescriptor
            return request.withUnsafeBytes { raw -> Bool in
                guard let base = raw.baseAddress else { return false }
                var offset = 0
                while offset < raw.count {
                    let written = Darwin.write(descriptor, base + offset, raw.count - offset)
                    if written > 0 {
                        offset += written
                    } else if written < 0 && errno == EINTR {
                        continue
                    } else {
                        return false
                    }
                }
                return true
            }
        }

        /// 改行までの1行。`deadline` がなければ、処理が終わるまで待つ（ビルドは何十分もかかる）。
        func readLine(deadline: Date?, maxBytes: Int) throws -> Data {
            let descriptor = output.fileDescriptor
            var chunk = [UInt8](repeating: 0, count: 64 * 1024)
            while true {
                if let newline = buffer[(buffer.startIndex + scanned)...].firstIndex(of: 0x0A) {
                    let line = Data(buffer[buffer.startIndex..<newline])
                    buffer = Data(buffer[buffer.index(after: newline)...])
                    scanned = 0
                    return line
                }
                scanned = buffer.count
                if buffer.count > maxBytes { throw Failure.tooLarge }
                if let deadline {
                    let remaining = deadline.timeIntervalSinceNow
                    if remaining <= 0 { throw Failure.timedOut }
                    var poller = pollfd(fd: descriptor, events: Int16(POLLIN), revents: 0)
                    let ready = poll(&poller, 1, Int32(min(remaining * 1000, 60_000)) + 1)
                    if ready < 0 && errno != EINTR { throw Failure.ended }
                    if ready <= 0 { continue }
                }
                let count = chunk.withUnsafeMutableBytes { Darwin.read(descriptor, $0.baseAddress, $0.count) }
                if count > 0 {
                    buffer.append(contentsOf: chunk[0..<count])
                } else if count == 0 || errno != EINTR {
                    throw Failure.ended
                }
            }
        }

        /// 入力を閉じて、自分で終わるのを待つ。待ちきれなければ終了を求める。実行中の要求は途中で止めない
        /// （閉じるのは、待機中か、応答を受け取った後か、応答が途切れた後だけ）。
        func retire(grace: TimeInterval) {
            try? input.close()
            DispatchQueue.global(qos: .utility).async { [self] in
                if exited.wait(timeout: .now() + grace) == .timedOut {
                    process.terminate()
                    _ = exited.wait(timeout: .now() + 5)
                }
                try? output.close()
            }
        }

        /// 起動の合図が来なかったワーカーを止める。まだ要求を何も渡していないので、止めても失うものはない。
        func stop() {
            if process.isRunning { process.terminate() }
            retire(grace: 5)
        }
    }
}
