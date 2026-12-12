import Foundation

/// 常駐 Python ワーカー（`storegate.py worker`）を共有し、毎回のインタプリタ起動コストを避けるブリッジ。
/// ワーカーが終了・応答不能になった場合は自動で再起動し、失敗時は単発プロセスにフォールバックする。
final class StoreGateBridge: @unchecked Sendable {
    static let shared = StoreGateBridge()

    private enum BridgeError: Error {
        case unexpectedEOF
        case invalidRequest
    }

    private struct Key: Hashable {
        let script: String
        let workspace: String
    }

    private final class WorkerSession {
        let process: Process
        let stdinPipe: Pipe
        let stdoutPipe: Pipe
        private var readBuffer = Data()

        init(script: String, workspace: String) throws {
            let process = Process()
            var environment = ProcessInfo.processInfo.environment
            environment["PYTHONDONTWRITEBYTECODE"] = "1"
            environment["PYTHONUNBUFFERED"] = "1"
            process.environment = environment
            let stdinPipe = Pipe()
            let stdoutPipe = Pipe()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
            process.arguments = ["python3", script, "--workspace", workspace, "worker"]
            process.standardInput = stdinPipe
            process.standardOutput = stdoutPipe
            process.standardError = FileHandle.nullDevice
            try process.run()
            self.process = process
            self.stdinPipe = stdinPipe
            self.stdoutPipe = stdoutPipe
            try verifyHandshake()
        }

        private func verifyHandshake() throws {
            let line = try readLine()
            guard let json = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
                  json["worker"] as? String == "storegate",
                  (json["protocol"] as? Int) == 1 else {
                terminate()
                throw BridgeError.invalidRequest
            }
        }

        private func readLine() throws -> Data {
            let reader = stdoutPipe.fileHandleForReading
            while true {
                if let newlineIndex = readBuffer.firstIndex(of: 0x0A) {
                    let line = Data(readBuffer[readBuffer.startIndex..<newlineIndex])
                    let nextStart = readBuffer.index(after: newlineIndex)
                    readBuffer.removeSubrange(readBuffer.startIndex..<nextStart)
                    return line
                }
                let chunk = reader.availableData
                if chunk.isEmpty {
                    throw BridgeError.unexpectedEOF
                }
                readBuffer.append(chunk)
            }
        }

        func send(arguments: [String]) throws -> Data {
            guard process.isRunning else { throw BridgeError.unexpectedEOF }
            var payload = try JSONSerialization.data(withJSONObject: ["args": arguments])
            payload.append(0x0A)
            try stdinPipe.fileHandleForWriting.write(contentsOf: payload)
            return try readLine()
        }

        func terminate() {
            try? stdinPipe.fileHandleForWriting.close()
            if process.isRunning {
                process.terminate()
            }
        }
    }

    private final class Slot {
        let lock = NSLock()
        var session: WorkerSession?
    }

    private let slotsLock = NSLock()
    private var slots: [Key: Slot] = [:]

    init() {
        NotificationCenter.default.addObserver(
            forName: NSNotification.Name("NSApplicationWillTerminateNotification"),
            object: nil,
            queue: nil
        ) { [weak self] _ in
            self?.shutdownAll()
        }
    }

    func call(script: String, workspace: String, arguments: [String]) throws -> Data {
        let slot = slotFor(Key(script: script, workspace: workspace))
        slot.lock.lock()
        defer { slot.lock.unlock() }

        for attempt in 0..<2 {
            do {
                let session: WorkerSession
                if let existing = slot.session, existing.process.isRunning {
                    session = existing
                } else {
                    slot.session?.terminate()
                    let created = try WorkerSession(script: script, workspace: workspace)
                    slot.session = created
                    session = created
                }
                return try session.send(arguments: arguments)
            } catch {
                slot.session?.terminate()
                slot.session = nil
                if attempt == 1 {
                    return try Self.runOneShot(script: script, workspace: workspace, arguments: arguments)
                }
            }
        }
        return try Self.runOneShot(script: script, workspace: workspace, arguments: arguments)
    }

    func shutdownAll() {
        slotsLock.lock()
        let current = Array(slots.values)
        slots.removeAll()
        slotsLock.unlock()

        for slot in current {
            slot.lock.lock()
            slot.session?.terminate()
            slot.session = nil
            slot.lock.unlock()
        }
    }

    private func slotFor(_ key: Key) -> Slot {
        slotsLock.lock()
        defer { slotsLock.unlock() }
        if let existing = slots[key] { return existing }
        let created = Slot()
        slots[key] = created
        return created
    }

    static func runOneShot(script: String, workspace: String, arguments: [String]) throws -> Data {
        let process = Process()
        var environment = ProcessInfo.processInfo.environment
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        process.environment = environment
        let output = Pipe()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        process.arguments = ["python3", script, "--workspace", workspace] + arguments
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        try process.run()
        let result = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        return result
    }
}
