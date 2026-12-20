import Darwin
import Foundation

/// 実行中の1つの呼び出しを止める手がかり。画面の「中止」が使う。止めた呼び出しは「結果不明」として返る。
final class LaunchTowerCallControl: @unchecked Sendable {
    private let lock = NSLock()
    private var cancelled = false

    init() {}

    func cancel() {
        lock.lock()
        cancelled = true
        lock.unlock()
    }

    var isCancelled: Bool {
        lock.lock()
        defer { lock.unlock() }
        return cancelled
    }
}

/// 配信エンジン（delivery/launchtower.py）を呼ぶ窓口。
///
/// 呼ぶたびに Python を起動する待ち時間を省くため、`launchtower.py worker` を常駐させて使い回す。守ること:
/// - 要求が届いた後に応答が途切れたら、やり直さない。提出や公開を二重に実行しないよう、実行されたか分からないと返す。
/// - 要求が届かなかったと確かなとき（書き込めなかった、起動の合図が来なかった）だけ、別のワーカーか単発の起動で実行する。
/// - 長い処理（ビルドなど）の間も、ほかの呼び出しは別のワーカーで並行して進む。
/// - 終わるときに実行中の処理を止めない。待機中のワーカーの入力を閉じ、ワーカーは自分で終わる。
/// - 応答はコマンドごとの上限時間まで待つ。過ぎたときと「中止」のときは処理を止め、結果不明として返す。
final class LaunchTowerBridge: @unchecked Sendable {
    static let shared = LaunchTowerBridge()

    struct Settings: Sendable {
        /// Python を起動するコマンド。末尾に launchtower.py と引数が続く。PATH で別の Python が選ばれないよう、
        /// システムの Python を決め打ちし、Python の環境変数（-E）と利用者の site-packages（-s）を読まない。
        /// -I は使わない。-I はスクリプトのフォルダも sys.path から外し、launchtower.py が隣のモジュールを読めなくなる。
        var launcher = ["/usr/bin/python3", "-E", "-s", "-B", "-u"]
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
        /// 応答の上限時間を、コマンドから決める代わりに一律にする（確認用）。
        var timeLimitOverride: TimeInterval?
        /// 応答を待つ間に「中止」を確かめる間隔。
        var cancelPollInterval: TimeInterval = 0.2
    }

    struct Snapshot: Equatable, Sendable {
        var spawned = 0
        var idle = 0
        var oneShots = 0
    }

    /// 結果が分からなくなった理由。
    enum UnknownReason: Sendable {
        case interrupted, timedOut, cancelled, unreadable
    }

    static let interruptedMessage = unknownOutcomeMessage(.interrupted, arguments: [])

    /// 配信エンジンを起動できなかったとき。起動していないので、処理は実行されていない。
    static let launchFailureMessage = "配信エンジンを起動できませんでした。処理は実行していません。Appleの「コマンドライン・デベロッパ・ツール」が入っていないと、この表示になります。「コマンドライン・デベロッパ・ツールを入れる」を押し、入れ終わったらもう一度試してください。"

    /// 応答の上限時間。配信エンジン側の上限（ビルド・登録したテスト・撮影は7200秒、Transporterの送信は3600秒）が
    /// 先に切れて結果を記録できるよう、後始末の5分を足す。`resume --run` は、ビルド・テスト・送信を続けて行うことがある。
    /// 全アプリの `prepare` は、1アプリにつき最大で約9分（ガード180秒・掲載文の点検240秒・ビルド前検査120秒）かかる。
    static func timeLimit(for arguments: [String]) -> TimeInterval {
        let cleanup: TimeInterval = 300
        switch arguments.first ?? "" {
        case "build", "qa", "capture":
            return 7200 + cleanup
        case "resume" where arguments.contains("--run"):
            return 7200 + 7200 + 3600 + cleanup
        case "go":
            // 進行中の全バージョンで、点検・ビルド・テスト・送信を続けて行うことがある。
            return 2 * (7200 + 7200 + 3600) + cleanup
        case "upload-build":
            return 3600 + cleanup
        case "prepare" where arguments.count < 2:
            return 4 * 3600
        case "preflight" where arguments.contains("--store"):
            return 600
        case "prepare", "check", "draft", "resume":
            return 1800
        case "submit", "publish", "review-draft", "review-signin", "review-contact", "data-safety", "store-status",
             "verify-publication", "import-qa":
            return 600
        default:
            return 300
        }
    }

    /// ストアに書き込むことがあるコマンド（delivery/launchtower.py でストアの状態を変えるもの）。応答を受け取れなかったときは、
    /// 送られたかどうか分からないので、やり直しを勧めずにストアの照会を勧める。`submit`・`publish` は承認がないと内容の
    /// 表示だけだが、承認の有無を取り違えないよう、どちらも書き込みとして扱う。
    static func writesToStore(_ arguments: [String]) -> Bool {
        let command = arguments.first ?? ""
        if ["submit", "publish", "upload-build", "draft", "review-draft", "review-signin", "review-contact"].contains(command) {
            return true
        }
        if command == "data-safety" { return arguments.contains("--send") }
        if command == "resume" { return arguments.contains("--run") }
        if command == "go" { return arguments.contains("--to-store") }
        return false
    }

    /// 結果が分からないときの言葉。ストアに書くコマンドでは「結果不明」とし、やり直しではなく照会を勧める。
    static func unknownOutcomeMessage(_ reason: UnknownReason, arguments: [String], limit: TimeInterval = 0) -> String {
        let lead: String
        switch reason {
        case .interrupted: lead = "配信エンジンの応答が途中で途切れました。"
        case .timedOut: lead = "配信エンジンが上限時間（\(Int((limit / 60).rounded(.up)))分）を過ぎても応答しなかったため、処理を止めました。"
        case .cancelled: lead = "処理を中止しました。"
        case .unreadable: lead = "配信エンジンの応答を読み取れませんでした。"
        }
        // 一覧は読むだけなので、実行されたかどうかは案内しない。次にすることは画面の「読み込みを再試行」が示す。
        if arguments == ["list"] { return lead }
        if writesToStore(arguments) {
            return lead + "結果不明です。ストアに送られたかどうか分かりません。同じ操作をやり直さず、先に状況を照会してください（「審査と公開の状況を取得」か、ストアの管理画面）。"
        }
        return lead + "処理が実行されたかどうか分からないため、自動ではやり直していません。一覧を読み直して状態を確かめてから、必要なら実行し直してください。"
    }

    private static func unknownAnswer(_ reason: UnknownReason, _ arguments: [String], _ limit: TimeInterval) -> Data {
        errorAnswer(unknownOutcomeMessage(reason, arguments: arguments, limit: limit), outcome: "unknown")
    }

    private struct Key: Hashable {
        let script: String
        let workspace: String
    }

    private enum Failure: Error {
        case handshake
        case ended
        case timedOut
        case tooLarge
        case cancelled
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

    /// `launchtower.py --workspace <workspace> <arguments>` の応答（JSON 1つ）を返す。
    /// 応答が途切れたとき、上限時間を過ぎたとき、`control` で中止したときは、`error` と `"outcome": "unknown"` を持つ
    /// JSON を返す。単発の起動が何も返さなかったときも同じ（原因は分からないので、挙げない）。
    /// 例外を投げるのは、配信エンジンを起動できなかったとき（処理は実行されていない）だけ。
    /// `onProgress` を渡すと、長い処理のどの部分が始まったかを、応答の前に受け取る（工程の名前と、対象のバージョン）。
    /// 知らせが来るのは常駐ワーカーで実行したときだけで、来なくても応答は変わらない。呼び出したスレッドで呼ばれる。
    func call(script: String, workspace: String, arguments: [String], control: LaunchTowerCallControl? = nil,
              onProgress: ((_ stage: String, _ release: String?) -> Void)? = nil) throws -> Data {
        let key = Key(script: script, workspace: workspace)
        var body: [String: Any] = ["args": arguments]
        if onProgress != nil { body["progress"] = true }
        var request = try JSONSerialization.data(withJSONObject: body)
        request.append(0x0A)
        let limit = settings.timeLimitOverride ?? Self.timeLimit(for: arguments)
        let deadline = Date().addingTimeInterval(limit)
        if control?.isCancelled == true {
            return Self.errorAnswer("処理を中止しました。まだ何も実行していません。")
        }
        if usesOneShot(key) {
            return try runOneShot(key, arguments, deadline: deadline, limit: limit, control: control)
        }
        // 書き込めなかった要求は、どのワーカーにも届いていない。別のワーカーで1回だけ試す。
        for _ in 0..<2 {
            let worker: Worker
            do {
                worker = try checkout(key)
            } catch {
                startOneShotPeriod(key)
                return try runOneShot(key, arguments, deadline: deadline, limit: limit, control: control)
            }
            guard worker.send(request) else {
                worker.retire(grace: settings.exitGrace)
                continue
            }
            do {
                while true {
                    let line = try worker.readLine(deadline: deadline, maxBytes: settings.maxAnswerBytes, control: control,
                                                   pollInterval: settings.cancelPollInterval)
                    // 途中の知らせは、頼んだときだけ届く。応答はいつもオブジェクトなので、この形の行は応答ではない。
                    if let onProgress, line.starts(with: Self.progressPrefix) {
                        if let note = Self.progressNote(line) { onProgress(note.stage, note.release) }
                        continue
                    }
                    checkin(worker, key)
                    return line
                }
            } catch let failure as Failure where failure == .timedOut || failure == .cancelled {
                // 上限を過ぎた・中止した処理は止める。どこまで実行されたか分からないので、やり直さない。
                worker.stop()
                return Self.unknownAnswer(failure == .timedOut ? .timedOut : .cancelled, arguments, limit)
            } catch {
                // 要求は届いている。実行されたかどうか分からないので、二重に実行しないよう、やり直さない。
                worker.retire(grace: settings.exitGrace)
                return Self.unknownAnswer(.interrupted, arguments, limit)
            }
        }
        return try runOneShot(key, arguments, deadline: deadline, limit: limit, control: control)
    }

    /// 途中の知らせの行の始まり（`delivery/launchtower.py` の serve_worker と同じ形）。
    static let progressPrefix = Data(#"["progress","#.utf8)

    /// `["progress", {"stage": "build", "release": "<ID>"}]` の中身。読めない行は nil。
    static func progressNote(_ line: Data) -> (stage: String, release: String?)? {
        guard let parts = try? JSONSerialization.jsonObject(with: line) as? [Any], parts.count == 2,
              let note = parts[1] as? [String: Any], let stage = note["stage"] as? String, !stage.isEmpty else { return nil }
        return (stage, note["release"] as? String)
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

    private final class OutputBox: @unchecked Sendable {
        var data = Data()
    }

    /// 1回だけ起動して応答を読む。標準入力は空にする（入力を読むコマンドがアプリの入力を待たないように）。
    /// 上限時間を過ぎたときと中止したときは、処理を止めて結果不明を返す。
    private func runOneShot(_ key: Key, _ arguments: [String], deadline: Date, limit: TimeInterval,
                            control: LaunchTowerCallControl?) throws -> Data {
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
        let exited = DispatchSemaphore(value: 0)
        process.terminationHandler = { _ in exited.signal() }
        try process.run()
        // 出力は別のスレッドで最後まで読み、その間に中止と上限時間を確かめる。
        let reader = output.fileHandleForReading
        let box = OutputBox()
        let read = DispatchSemaphore(value: 0)
        DispatchQueue.global(qos: .userInitiated).async {
            box.data = reader.readDataToEndOfFile()
            read.signal()
        }
        var stopped: UnknownReason?
        while read.wait(timeout: .now() + settings.cancelPollInterval) == .timedOut {
            if control?.isCancelled == true {
                stopped = .cancelled
            } else if Date() >= deadline {
                stopped = .timedOut
            }
            if stopped != nil { break }
        }
        if let stopped {
            process.terminate()
            if exited.wait(timeout: .now() + 5) == .timedOut, process.isRunning {
                _ = kill(process.processIdentifier, SIGKILL)
                _ = exited.wait(timeout: .now() + 5)
            }
            return Self.unknownAnswer(stopped, arguments, limit)
        }
        _ = exited.wait(timeout: .now() + 30)
        try? reader.close()
        let result = box.data
        if result.allSatisfy({ [0x20, 0x09, 0x0A, 0x0D].contains($0) }) {
            let status = process.isRunning ? "不明" : String(process.terminationStatus)
            return Self.errorAnswer(Self.unknownOutcomeMessage(.unreadable, arguments: arguments) + "（終了コード \(status)）",
                                    outcome: "unknown")
        }
        return result
    }

    /// 起動時に読まれ、別のコードを読み込ませる変数。Python の変数（PYTHON*）と動的リンカの差し込み（DYLD_*）は前方一致で外す。
    static let removedVariables: Set<String> = ["BASH_ENV", "ENV", "__PYVENV_LAUNCHER__", "VIRTUAL_ENV"]

    /// 配信エンジンに渡す環境。PATH・道具の場所（JAVA_HOME、ANDROID_HOME など）・LAUNCHTOWER_*・認証ランナーが渡す変数
    /// （プロファイルの auth_env など、名前は利用者が決める）は残す。外すのは、Python や子のシェルに別のコードを
    /// 読み込ませる変数だけ: PYTHON*（PYTHONPATH、PYTHONHOME、PYTHONSTARTUP、PYTHONINSPECT など）、仮想環境の指定、
    /// DYLD_*、bash・sh が起動時に読むファイル（BASH_ENV、ENV）。
    static func environment(from inherited: [String: String] = ProcessInfo.processInfo.environment) -> [String: String] {
        var environment = inherited.filter { key, _ in
            !key.hasPrefix("PYTHON") && !key.hasPrefix("DYLD_") && !removedVariables.contains(key)
        }
        // 子の Python（scripts/*.py）も、署名したアプリの中に __pycache__ を作らない。
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        environment["PYTHONUNBUFFERED"] = "1"
        return environment
    }

    static func errorAnswer(_ message: String, outcome: String? = nil) -> Data {
        var object = ["error": message]
        if let outcome { object["outcome"] = outcome }
        return (try? JSONSerialization.data(withJSONObject: object)) ?? Data(#"{"error":"配信エンジンの応答を作れませんでした。"}"#.utf8)
    }

    // MARK: - 常駐ワーカー

    /// 1つの `launchtower.py worker`。貸し出し中は1つの呼び出しだけが使う。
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
            process.environment = LaunchTowerBridge.environment()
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

        /// 1行目が `{"worker": "launchtower", "protocol": 1}` であることを、時間内に確かめる。
        func handshake(timeout: TimeInterval) throws {
            let line = try readLine(deadline: Date().addingTimeInterval(timeout), maxBytes: 64 * 1024)
            guard let hello = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
                  hello["worker"] as? String == "launchtower", hello["protocol"] as? Int == 1 else {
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

        /// 改行までの1行。`deadline` を過ぎたら `timedOut`、`control` で中止したら `cancelled` を投げる。
        /// `deadline` がなければ、処理が終わるまで待つ。
        func readLine(deadline: Date?, maxBytes: Int, control: LaunchTowerCallControl? = nil,
                      pollInterval: TimeInterval = 0.2) throws -> Data {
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
                if control?.isCancelled == true { throw Failure.cancelled }
                if deadline != nil || control != nil {
                    let remaining = deadline?.timeIntervalSinceNow ?? .infinity
                    if remaining <= 0 { throw Failure.timedOut }
                    let slice = control == nil ? min(remaining, 60) : min(remaining, pollInterval)
                    var poller = pollfd(fd: descriptor, events: Int16(POLLIN), revents: 0)
                    let ready = poll(&poller, 1, Int32(slice * 1000) + 1)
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
