import AppKit
import CoreGraphics
import Darwin
import Foundation
import ImageIO

/// LaunchTowerBridge と ThumbnailCache の確認。ブリッジは、失敗の仕方を決めた偽ワーカーと、本物の配信エンジンの両方で確かめる。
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
        try checkTimeLimitStopsTheWorker(fakes, root)
        try checkCancelReportsUnknown(fakes, root)
        try checkOneShotTimeLimitAndCancel(fakes, root)
        try checkProgress(fakes, root)
        checkLimitsAndStoreWrites()
        checkLauncherAndEnvironment()
        try checkRealEngine(root)
        try checkThumbnailDownsampleAndInvalidation()
        try checkAsyncThumbnailFollowsTheFile()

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


    def nap(args):
        if "--fake-sleep" in args:
            time.sleep(float(args[args.index("--fake-sleep") + 1]))


    if rest != ["worker"]:
        record("oneshot", rest)
        nap(rest)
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
    answers.write(json.dumps({"worker": "launchtower", "protocol": 1}) + "\n")
    answers.flush()
    if mode == "closed":
        os.close(0)
        time.sleep(2)
        os._exit(0)
    for raw in sys.stdin.buffer:
        if not raw.endswith(b"\n"):
            break
        request = json.loads(raw)
        args = request["args"]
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
        nap(args)
        payload = {"ok": True, "args": args, "pid": os.getpid()}
        if args[:1] == ["big"]:
            payload["data"] = "x" * int(args[1])
        if args[:1] == ["steps"]:
            payload["asked"] = request.get("progress") is True
            if payload["asked"]:
                for note in ('["progress",{"release":"app/ios/1.0/1/production","stage":"build"}]', '["progress",{"stage":""}]',
                             '["progress","broken"]', '["progress",{"stage":"store"}]'):
                    answers.write(note + "\n")
                    answers.flush()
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
        let bridge = LaunchTowerBridge()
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
        let bridge = LaunchTowerBridge()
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
        let bridge = LaunchTowerBridge()
        defer { bridge.shutdownAll() }
        let answer = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["crash"]))
        expect(answer["error"] as? String == LaunchTowerBridge.interruptedMessage, "crash: reported as interrupted (\(answer))")
        let executed = runs(workspace)
        expect(executed.count == 1, "crash: the delivered request is not run again (\(executed))")
        let next = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["after-crash"]))
        expect(next["ok"] as? Bool == true, "crash: the next call gets a new worker")
    }

    static func checkWorkerKilledWhileIdle(_ fakes: Fakes, _ root: URL) throws {
        let workspace = try temporaryFolder("killed", in: root)
        let bridge = LaunchTowerBridge()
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
        let bridge = LaunchTowerBridge()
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
            var settings = LaunchTowerBridge.Settings()
            settings.handshakeTimeout = 1
            let bridge = LaunchTowerBridge(settings: settings)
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
        let bridge = LaunchTowerBridge()
        defer { bridge.shutdownAll() }
        let answer = try object(bridge.call(script: fakes.closed, workspace: workspace.path, arguments: ["x"]))
        expect(answer["mode"] as? String == "oneshot", "closed: answered by a one-shot run (\(answer))")
        expect(runs(workspace) == [["oneshot", ["x"]]], "closed: the request ran once")
        expect(bridge.snapshot().spawned == 2, "closed: tried two workers first (\(bridge.snapshot()))")
    }

    static func checkEmptyOneShotAnswer(_ fakes: Fakes, _ root: URL) throws {
        let workspace = try temporaryFolder("empty", in: root)
        var settings = LaunchTowerBridge.Settings()
        settings.handshakeTimeout = 2
        let bridge = LaunchTowerBridge(settings: settings)
        defer { bridge.shutdownAll() }
        let answer = try object(bridge.call(script: fakes.empty, workspace: workspace.path, arguments: ["x"]))
        let message = answer["error"] as? String ?? ""
        expect(message.contains("終了コード 3"), "empty: the exit status is reported (\(answer))")
        expect(message.contains("読み取れません") && !message.contains("Python") && !message.contains("保存先"),
               "empty: no unchecked cause is named (\(message))")
        expect(answer["outcome"] as? String == "unknown", "empty: reported as unknown (\(answer))")
    }

    static func checkLargeAndUnusualAnswers(_ fakes: Fakes, _ root: URL) throws {
        let workspace = try temporaryFolder("large", in: root)
        let bridge = LaunchTowerBridge()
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
        let bridge = LaunchTowerBridge()
        let first = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["one"]))
        bridge.shutdownAll()
        expect(waitUntilGone(first["pid"] as? Int ?? -1), "shutdown: the waiting worker ends after its input closes")
        let again = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["two"]))
        expect(again["ok"] as? Bool == true, "shutdown: later calls start a new worker")
        bridge.shutdownAll()

        var settings = LaunchTowerBridge.Settings()
        settings.idleLifetime = 1
        let short = LaunchTowerBridge(settings: settings)
        let idle = try object(short.call(script: fakes.good, workspace: workspace.path, arguments: ["three"]))
        expect(waitUntilGone(idle["pid"] as? Int ?? -1, seconds: 6), "idle lifetime: an unused worker is closed")
        expect(short.snapshot().idle == 0, "idle lifetime: nothing waits")
    }

    /// 上限時間を過ぎた処理は止め、結果不明として返す。やり直さず、止めたワーカーは使い回さない。
    static func checkTimeLimitStopsTheWorker(_ fakes: Fakes, _ root: URL) throws {
        let workspace = try temporaryFolder("limit", in: root)
        var settings = LaunchTowerBridge.Settings()
        settings.timeLimitOverride = 2
        let bridge = LaunchTowerBridge(settings: settings)
        defer { bridge.shutdownAll() }
        let warm = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["warm"]))
        let started = Date()
        let late = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["sleep", "8"]))
        let elapsed = Date().timeIntervalSince(started)
        expect(late["outcome"] as? String == "unknown", "limit: reported as unknown (\(late))")
        expect((late["error"] as? String ?? "").contains("上限時間"), "limit: says the time limit passed (\(late))")
        expect(elapsed < 5, "limit: gave up on time (\(elapsed) s)")
        expect(waitUntilGone(warm["pid"] as? Int ?? -1), "limit: the worker past its limit is stopped")
        let next = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["next"]))
        expect(next["ok"] as? Bool == true && next["pid"] as? Int != warm["pid"] as? Int, "limit: the next call gets a new worker")
        expect(runs(workspace).filter { $0 == ["worker", ["sleep", "8"]] }.count == 1, "limit: the late request ran once")
    }

    /// 「中止」は処理を止め、結果不明として返す。ストアに書くコマンドでは、やり直しではなく照会を勧める。
    static func checkCancelReportsUnknown(_ fakes: Fakes, _ root: URL) throws {
        let workspace = try temporaryFolder("cancel", in: root)
        let bridge = LaunchTowerBridge()
        defer { bridge.shutdownAll() }
        let control = LaunchTowerCallControl()
        DispatchQueue.global().asyncAfter(deadline: .now() + 0.7) { control.cancel() }
        let started = Date()
        let arguments = ["submit", "app/ios/1.0/1/production", "--use-approval", "--fake-sleep", "10"]
        let stopped = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: arguments, control: control))
        let message = stopped["error"] as? String ?? ""
        expect(stopped["outcome"] as? String == "unknown", "cancel: reported as unknown (\(stopped))")
        expect(message.contains("中止") && message.contains("結果不明") && message.contains("照会"),
               "cancel: a store write asks for a status check (\(message))")
        expect(!message.contains("実行し直して"), "cancel: a store write is not offered a rerun (\(message))")
        expect(Date().timeIntervalSince(started) < 4, "cancel: stopped promptly")
        expect(runs(workspace).filter { $0 == ["worker", arguments] }.count == 1, "cancel: the request ran once")
        let before = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["x"], control: control))
        expect((before["error"] as? String ?? "").contains("まだ何も実行していません"),
               "cancel: a call cancelled before it starts runs nothing (\(before))")
        expect(!runs(workspace).contains { $0 == ["worker", ["x"]] }, "cancel: nothing ran after the cancel")
    }

    /// 合図が来ずに単発で起動した場合も、上限時間と中止で止まる。
    static func checkOneShotTimeLimitAndCancel(_ fakes: Fakes, _ root: URL) throws {
        let workspace = try temporaryFolder("oneshot-limit", in: root)
        var settings = LaunchTowerBridge.Settings()
        settings.handshakeTimeout = 1
        settings.timeLimitOverride = 3
        let bridge = LaunchTowerBridge(settings: settings)
        defer { bridge.shutdownAll() }
        let started = Date()
        let late = try object(bridge.call(script: fakes.badhello, workspace: workspace.path, arguments: ["a", "--fake-sleep", "10"]))
        expect(late["outcome"] as? String == "unknown" && (late["error"] as? String ?? "").contains("上限時間"),
               "one-shot limit: reported as unknown (\(late))")
        expect(Date().timeIntervalSince(started) < 7, "one-shot limit: gave up on time")
        let control = LaunchTowerCallControl()
        DispatchQueue.global().asyncAfter(deadline: .now() + 0.5) { control.cancel() }
        let cancelled = try object(bridge.call(script: fakes.badhello, workspace: workspace.path,
                                               arguments: ["b", "--fake-sleep", "10"], control: control))
        let message = cancelled["error"] as? String ?? ""
        expect(cancelled["outcome"] as? String == "unknown" && message.contains("中止") && message.contains("実行し直して"),
               "one-shot cancel: a local command may be run again after checking (\(message))")
        expect(runs(workspace) == [["oneshot", ["a", "--fake-sleep", "10"]], ["oneshot", ["b", "--fake-sleep", "10"]]],
               "one-shot: each request ran once (\(runs(workspace)))")
    }

    /// コマンドごとの上限時間と、ストアに書くコマンドの区別。
    /// 途中の知らせは、頼んだ呼び出しにだけ、応答の前に届く。読めない知らせは捨て、応答と取り違えない。
    static func checkProgress(_ fakes: Fakes, _ root: URL) throws {
        let workspace = try temporaryFolder("progress", in: root)
        let bridge = LaunchTowerBridge()
        defer { bridge.shutdownAll() }
        var notes: [String] = []
        let asked = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["steps"]) { stage, release in
            notes.append("\(stage)@\(release ?? "-")")
        })
        expect(asked["ok"] as? Bool == true && asked["asked"] as? Bool == true, "progress: the answer is the object after the notes (\(asked))")
        expect(notes == ["build@app/ios/1.0/1/production", "store@-"], "progress: notes arrive in order, unreadable ones are dropped (\(notes))")
        let plain = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["steps"]))
        expect(plain["ok"] as? Bool == true && plain["asked"] as? Bool == false, "progress: a call that does not listen does not ask (\(plain))")
        // 同じワーカーの次の呼び出しに、前の知らせは残らない。
        var later: [String] = []
        let next = try object(bridge.call(script: fakes.good, workspace: workspace.path, arguments: ["ping"]) { stage, _ in later.append(stage) })
        expect(next["ok"] as? Bool == true && later.isEmpty, "progress: nothing is left for the next call (\(later))")
        expect(bridge.snapshot().spawned == 1 && runs(workspace).count == 3, "progress: one worker, each request ran once (\(bridge.snapshot()))")

        // 単発の実行では知らせは来ない。応答は同じように返る。
        let other = try temporaryFolder("progress-oneshot", in: root)
        var settings = LaunchTowerBridge.Settings()
        settings.handshakeTimeout = 1
        let fallback = LaunchTowerBridge(settings: settings)
        defer { fallback.shutdownAll() }
        var none: [String] = []
        let oneShot = try object(fallback.call(script: fakes.badhello, workspace: other.path, arguments: ["steps"]) { stage, _ in none.append(stage) })
        expect(oneShot["mode"] as? String == "oneshot" && none.isEmpty, "progress: a one-shot run answers without notes (\(oneShot))")

        let note = LaunchTowerBridge.progressNote(Data(#"["progress",{"release":"app/ios/1.0/1/production","stage":"build"}]"#.utf8))
        expect(note?.stage == "build" && note?.release == "app/ios/1.0/1/production", "progress: a note names the part and the version")
        expect(LaunchTowerBridge.progressNote(Data(#"["progress",{"stage":"store"}]"#.utf8))?.release == nil, "progress: a note may name no version")
        for broken in [#"["progress","broken"]"#, #"["progress",{"stage":""}]"#, #"["progress",{"stage":3}]"#, #"["progress",{}]"#,
                       #"["progress",{"stage":"build"},1]"#, #"["progress","#] {
            expect(LaunchTowerBridge.progressNote(Data(broken.utf8)) == nil, "progress: \(broken) is not a note")
        }
        expect(!Data(#"{"progress":true}"#.utf8).starts(with: LaunchTowerBridge.progressPrefix)
               && Data(#"["progress",{"stage":"build"}]"#.utf8).starts(with: LaunchTowerBridge.progressPrefix),
               "progress: an answer is an object and never starts like a note")
    }

    static func checkLimitsAndStoreWrites() {
        expect(LaunchTowerBridge.timeLimit(for: ["build", "x"]) > 7200, "limits: a build outlasts the engine's 7200 s")
        expect(LaunchTowerBridge.timeLimit(for: ["qa", "x"]) > 7200 && LaunchTowerBridge.timeLimit(for: ["capture", "x"]) > 7200,
               "limits: QA and capture outlast the engine's 7200 s")
        expect(LaunchTowerBridge.timeLimit(for: ["upload-build", "x"]) > 3600, "limits: an upload outlasts Transporter's 3600 s")
        expect(LaunchTowerBridge.timeLimit(for: ["resume", "x", "--phase", "test", "--run"]) > 7200 + 3600,
               "limits: resume --run may build, test and upload in a row")
        expect(LaunchTowerBridge.timeLimit(for: ["go", "x"]) > 2 * 7200, "limits: go may build more than one version")
        expect(LaunchTowerBridge.timeLimit(for: ["list"]) <= 300, "limits: a list does not wait for long")
        expect(LaunchTowerBridge.timeLimit(for: ["prepare"]) > LaunchTowerBridge.timeLimit(for: ["prepare", "x"]),
               "limits: preparing every app waits longer than one app")
        for command in [["submit", "x"], ["publish", "x", "--use-approval"], ["upload-build", "x"], ["draft", "x"],
                        ["review-draft", "x"], ["review-signin", "x"], ["review-contact", "x"],
                        ["data-safety", "x", "--send"], ["resume", "x", "--phase", "test", "--run"], ["go", "x", "--to-store"]] {
            expect(LaunchTowerBridge.writesToStore(command), "store writes: \(command)")
        }
        for command in [["list"], ["status", "x"], ["store-status", "x"], ["data-safety", "x"], ["prepare", "x"],
                        ["resume", "x", "--phase", "test", "--store"], ["verify-publication", "x"], ["start", "--screen"], ["go", "x"]] {
            expect(!LaunchTowerBridge.writesToStore(command), "not a store write: \(command)")
        }
        let store = LaunchTowerBridge.unknownOutcomeMessage(.unreadable, arguments: ["upload-build", "x"])
        expect(store.contains("読み取れません") && store.contains("結果不明") && store.contains("照会") && !store.contains("実行し直して"),
               "unreadable store write: unknown, check the status (\(store))")
        let local = LaunchTowerBridge.unknownOutcomeMessage(.unreadable, arguments: ["prepare", "x"])
        expect(local.contains("読み取れません") && local.contains("実行し直して") && !local.contains("結果不明"),
               "unreadable local command: read the list again (\(local))")
        let list = LaunchTowerBridge.unknownOutcomeMessage(.unreadable, arguments: ["list"])
        expect(list == "配信エンジンの応答を読み取れませんでした。", "unreadable list: only says what was seen (\(list))")
        expect(LaunchTowerBridge.launchFailureMessage.contains("起動できません") && LaunchTowerBridge.launchFailureMessage.contains("実行していません"),
               "launch failure: says nothing ran")
        expect(!LaunchTowerBridge.launchFailureMessage.contains("同梱") && !LaunchTowerBridge.launchFailureMessage.contains("保存先"),
               "launch failure: names only what a launch depends on")
        expect(LaunchTowerBridge.interruptedMessage.hasPrefix("配信エンジンの応答が途中で途切れました。"), "interrupted: message kept")
    }

    /// PATH ではなくシステムの Python を使い、Python や子のシェルに別のコードを読ませる変数だけを外す。
    static func checkLauncherAndEnvironment() {
        let launcher = LaunchTowerBridge.Settings().launcher
        expect(launcher.first == "/usr/bin/python3", "launcher: the system Python (\(launcher))")
        expect(launcher.contains("-E") && launcher.contains("-s") && launcher.contains("-B"), "launcher: isolated flags (\(launcher))")
        expect(!launcher.contains("-I"), "launcher: -I would hide launchtower.py's own modules")
        let inherited = [
            "PATH": "/opt/tools/bin:/usr/bin:/bin", "HOME": "/Users/example", "JAVA_HOME": "/opt/jdk",
            "ANDROID_HOME": "/opt/android", "LAUNCHTOWER_REVIEW_CONTACT_EMAIL": "review@example.com",
            "PLAY_SERVICE_ACCOUNT_JSON": "/secure/key-path", "APP_STORE_CONNECT_API_KEY_ID": "ABC123",
            "PYTHONPATH": "/tmp/shadow", "PYTHONHOME": "/nowhere", "PYTHONSTARTUP": "/tmp/start.py", "PYTHONINSPECT": "1",
            "DYLD_INSERT_LIBRARIES": "/tmp/x.dylib", "BASH_ENV": "/tmp/env.sh", "ENV": "/tmp/env.sh",
            "VIRTUAL_ENV": "/tmp/venv", "__PYVENV_LAUNCHER__": "/tmp/venv/bin/python",
        ]
        let environment = LaunchTowerBridge.environment(from: inherited)
        for kept in ["PATH", "HOME", "JAVA_HOME", "ANDROID_HOME", "LAUNCHTOWER_REVIEW_CONTACT_EMAIL", "PLAY_SERVICE_ACCOUNT_JSON",
                     "APP_STORE_CONNECT_API_KEY_ID"] {
            expect(environment[kept] == inherited[kept], "environment: \(kept) is kept")
        }
        for removed in ["PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONINSPECT", "DYLD_INSERT_LIBRARIES", "BASH_ENV",
                        "ENV", "VIRTUAL_ENV", "__PYVENV_LAUNCHER__"] {
            expect(environment[removed] == nil, "environment: \(removed) is removed")
        }
        expect(environment["PYTHONDONTWRITEBYTECODE"] == "1", "environment: no bytecode inside the signed app")
    }

    static func checkRealEngine(_ root: URL) throws {
        let repository = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent()
        let script = repository.appendingPathComponent("delivery/launchtower.py").path
        guard FileManager.default.fileExists(atPath: script) else { return expect(false, "real: \(script) not found") }
        let workspace = try temporaryFolder("real", in: root)
        // 起動したシェルの Python の設定は届かない。届けば、偽の assets.py で import が壊れ、PYTHONHOME で起動もできない。
        let shadow = try temporaryFolder("shadow", in: root)
        try "raise ImportError('shadowed')\n".write(to: shadow.appendingPathComponent("assets.py"), atomically: true, encoding: .utf8)
        setenv("PYTHONPATH", shadow.path, 1)
        setenv("PYTHONHOME", shadow.appendingPathComponent("no-such-home").path, 1)
        defer {
            unsetenv("PYTHONPATH")
            unsetenv("PYTHONHOME")
        }
        let bridge = LaunchTowerBridge()
        defer { bridge.shutdownAll() }
        let listed = try object(bridge.call(script: script, workspace: workspace.path, arguments: ["list"]))
        expect((listed["releases"] as? [Any])?.isEmpty == true, "real: empty list")
        let defaults = try object(bridge.call(script: script, workspace: workspace.path, arguments: ["defaults"]))
        expect(defaults["error"] == nil, "real: defaults")
        let unknown = try object(bridge.call(script: script, workspace: workspace.path, arguments: ["no-such-command"]))
        expect(unknown["error"] != nil, "real: an unknown command is an error answer")
        // 標準入力を読むコマンドが、次の要求を読んでしまわないこと。worker では標準入力が要求の通り道なので、
        // tester-check は理由を添えて断られ（0件の答えに見せない）、次の要求には答える（delivery/test_worker.py と同じ）。
        let checked = try object(bridge.call(script: script, workspace: workspace.path, arguments: ["tester-check"]))
        expect((checked["error"] as? String)?.contains("単発の実行") == true && checked["testers"] == nil,
               "real: tester-check is refused in the worker with the reason (\(checked))")
        let after = try object(bridge.call(script: script, workspace: workspace.path, arguments: ["list"]))
        expect((after["releases"] as? [Any])?.isEmpty == true, "real: the next request is answered")
        // 途中の知らせを頼んでも、知らせのない操作の応答は変わらない。
        var notes: [String] = []
        let listening = try object(bridge.call(script: script, workspace: workspace.path, arguments: ["list"]) { stage, _ in
            notes.append(stage)
        })
        expect((listening["releases"] as? [Any])?.isEmpty == true && notes.isEmpty, "real: asking for progress changes no answer (\(notes))")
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

    private final class ImageBox: @unchecked Sendable {
        var image: NSImage?
    }

    /// 画面のサムネイルは、描画の中でファイルを調べず、非同期の読み込みに任せる。同じパスで撮り直した画像も読み直すこと。
    static func checkAsyncThumbnailFollowsTheFile() throws {
        let folder = try temporaryFolder("storegate-async-thumb")
        defer { try? FileManager.default.removeItem(at: folder) }
        let png = folder.appendingPathComponent("shot.png")
        try writeSolidPNG(to: png, width: 800, height: 400, red: 10, green: 20, blue: 30)
        let cache = ThumbnailCache()
        func load() -> NSImage? {
            let box = ImageBox()
            let done = DispatchSemaphore(value: 0)
            let path = png.path
            Task.detached {
                box.image = await cache.load(path: path, maxPixelSize: 200)
                done.signal()
            }
            done.wait()
            return box.image
        }
        guard let first = load() else { return expect(false, "async thumbnail: decode") }
        try writeSolidPNG(to: png, width: 400, height: 400, red: 200, green: 20, blue: 30)
        try FileManager.default.setAttributes([.modificationDate: Date().addingTimeInterval(5)], ofItemAtPath: png.path)
        guard let second = load() else { return expect(false, "async thumbnail: decode after change") }
        expect(second !== first && Int(second.size.width) == Int(second.size.height),
               "async thumbnail: a retaken image at the same path is read again (\(second.size))")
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
