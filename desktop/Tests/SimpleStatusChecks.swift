import Foundation

/// シンプル表示に何を出すかの確認（SimpleStatus.swift）。画面の組み立てに頼らない判定だけを確かめ、
/// 画面のファイルは、決めた書き方から外れていないかを文字列で確かめる。
@main
struct SimpleStatusChecks {
    nonisolated(unsafe) static var failures = 0

    static let android = "fixture/android/1.0.12/108/internal"
    static let ios = "fixture/ios/1.0.12/108/production"

    static func main() throws {
        checkWorkingTitles()
        checkConcerns()
        checkFirstLine()
        checkWorking()
        checkTurnAndWaiting()
        checkDone()
        checkLastResult()
        try checkAsk()
        checkStages()
        try checkQuestion()
        checkStore()
        try checkScreenSources()

        if failures > 0 {
            print("SimpleStatusChecks: \(failures) failure(s)")
            exit(1)
        }
        print("SimpleStatusChecks: ok")
    }

    static func step(_ title: String = "ビルドを作る", state: String = "ready", category: String? = "runnable",
                     reason: String = "ビルドがまだありません。", resumeWhen: String = "ビルドを作って記録する。",
                     code: String = "artifact", ask: SimpleStatus.Ask? = nil, question: SimpleStatus.Question? = nil,
                     atStore: [String] = []) -> SimpleStatus.Step {
        SimpleStatus.Step(title: title, state: state, category: category, reason: reason, resumeWhen: resumeWhen,
                          code: code, ask: ask, question: question, atStore: atStore)
    }

    static func display(release: String = android, busy: Bool = false, running: [String]? = nil, askIntake: Bool = false,
                        step: SimpleStatus.Step? = step(), fallback: String? = nil, launched: Bool = false,
                        phase: String? = "test", last: SimpleStatus.Last = .none,
                        handed: SimpleStatus.Handed? = nil, stage: SimpleStatus.Stage? = nil, store: String? = nil,
                        storeOpened: Bool = false) -> SimpleStatus.Display {
        SimpleStatus.display(release: release, busy: busy, running: running, askIntake: askIntake, step: step,
                             fallback: fallback, launched: launched, phase: phase, last: last, handed: handed, stage: stage,
                             store: store, storeOpened: storeOpened)
    }

    /// 作業中の言葉は短い「〜中」。配信エンジンのコマンド名や引数は出さない。
    static func checkWorkingTitles() {
        expect(SimpleStatus.workingTitle(nil) == "確認中", "working: an automatic read has a plain word")
        expect(SimpleStatus.workingTitle(["go", "fixture"]) == "点検とビルド中", "working: go")
        expect(SimpleStatus.workingTitle(["go", "fixture", "--to-store"]) == "ストアの下書きを準備中", "working: go to the store")
        expect(SimpleStatus.workingTitle(["submit", ios, "--approve", "x"]) == "審査に提出中", "working: approved submit")
        expect(SimpleStatus.workingTitle(["submit", ios, "--use-approval"]) == "審査に提出中", "working: stored approval submit")
        expect(SimpleStatus.workingTitle(["publish", ios, "--approve", "x"]) == "公開中", "working: approved publish")
        expect(SimpleStatus.workingTitle(["submit", ios, "--save-approval", "x"]) == "承認を保存中", "working: saving an approval")
        expect(SimpleStatus.workingTitle(["submit", ios]) == "内容を確認中", "working: a preview sends nothing")
        expect(SimpleStatus.workingTitle(["publish", ios]) == "内容を確認中", "working: a publish preview sends nothing")
        expect(SimpleStatus.workingTitle(["resume", ios, "--store"]) == "ストアを確認中", "working: store read")
        expect(SimpleStatus.workingTitle(["resume", android, "--device-version"]) == "端末を確認中", "working: device read")
        expect(SimpleStatus.workingTitle(["resume", android, "--run"]) == "作業中", "working: resume")
        expect(SimpleStatus.workingTitle(["preflight", ios, "--store"]) == "ストアを確認中", "working: preflight with the store")
        expect(SimpleStatus.workingTitle(["preflight", ios]) == "確認中", "working: preflight")
        expect(SimpleStatus.workingTitle(["build", android]) == "ビルド中", "working: build")
        expect(SimpleStatus.workingTitle(["prepare"]) == "点検中", "working: prepare")
        expect(SimpleStatus.workingTitle(["list"]) == "読み込み中", "working: list")
        expect(SimpleStatus.workingTitle(["something-new", ios]) == "作業中", "working: an unknown command has a plain word")

        let commands = ["go", "submit", "publish", "resume", "preflight", "build", "prepare", "qa", "capture", "draft",
                        "review-draft", "upload-build", "store-status", "verify-publication", "approval-packet", "list",
                        "register", "release", "import-qa", "intake", "attest", "review-finding", "record-readback",
                        "record-test", "test-link", "something-new"]
        for command in commands {
            for extra in [[], ["--store"], ["--to-store"], ["--approve", "x"], ["--device-version"]] {
                let title = SimpleStatus.workingTitle([command, ios] + extra)
                expect(title.hasSuffix("中"), "working: \(command) \(extra) ends with 中 (\(title))")
                expect(!title.contains(command) && !title.contains("--") && !title.contains("/"),
                       "working: \(command) \(extra) shows no command text (\(title))")
            }
        }
    }

    /// 別のアプリの作業を、見ているアプリの作業として見せない。
    static func checkConcerns() {
        expect(SimpleStatus.concerns(nil, release: android), "concerns: an automatic read concerns every app")
        expect(SimpleStatus.concerns(["list"], release: android), "concerns: a list reload concerns every app")
        expect(SimpleStatus.concerns(["prepare"], release: android), "concerns: all-apps work concerns every app")
        expect(SimpleStatus.concerns(["go", "fixture"], release: android), "concerns: go names the app")
        expect(SimpleStatus.concerns(["go", "fixture", "--to-store"], release: ios), "concerns: go covers every version of the app")
        expect(!SimpleStatus.concerns(["go", "other"], release: android), "concerns: go of another app")
        expect(SimpleStatus.concerns(["build", android], release: android), "concerns: the same version")
        expect(!SimpleStatus.concerns(["build", ios], release: android), "concerns: another version")
        expect(SimpleStatus.concerns(["register", "/tmp/app.json"], release: android), "concerns: a file path names no version")
        expect(SimpleStatus.concerns(["record-test", "fixture"], release: android), "concerns: a target without a version is not excluded")
    }

    static func checkFirstLine() {
        expect(SimpleStatus.firstLine("") == nil, "first line: empty")
        expect(SimpleStatus.firstLine("\n  \n") == nil, "first line: only blanks")
        expect(SimpleStatus.firstLine("\n  ビルドできました。 \n2行目") == "ビルドできました。", "first line: trimmed first line")
        expect(SimpleStatus.firstLine("1行だけ") == "1行だけ", "first line: single line")
    }

    /// 作業中は輪と短い言葉だけ。前の結果も、止まっている理由も出さない。
    static func checkWorking() {
        let own = display(busy: true, running: ["go", "fixture"], step: step(state: "blocked"),
                          last: SimpleStatus.Last(message: "前の結果", failed: true))
        expect(own == SimpleStatus.Display(kind: .working, title: "点検とビルド中", detail: nil, attention: nil, note: nil, locked: false),
               "working: only the short word while this app's work runs")
        let reading = display(busy: true, running: nil)
        expect(reading.kind == .working && reading.title == "確認中", "working: an automatic read")

        // ほかのアプリの作業中は、このアプリの次の一手を出したまま、操作だけ止める。
        let other = display(busy: true, running: ["go", "other"], last: SimpleStatus.Last(message: "前の結果", failed: false))
        expect(other.kind == .turn && other.title == "ビルドを作る", "locked: the next step stays")
        expect(other.locked && other.note == SimpleStatus.lockedNote, "locked: says when it can be operated")
        expect(other.attention == nil, "locked: no stale failure")
    }

    static func checkTurnAndWaiting() {
        let ready = display()
        expect(ready == SimpleStatus.Display(kind: .turn, title: "ビルドを作る", detail: "ビルドを作って記録する。", attention: nil,
                                             note: nil, locked: false), "turn: title and what to do")
        let blocked = display(step: step(state: "blocked", reason: "署名の設定がありません。\n詳しい出力"))
        expect(blocked.kind == .turn && blocked.attention == "署名の設定がありません。", "turn: a blocked step says why, in one line")
        expect(blocked.detail == "ビルドを作って記録する。", "turn: a blocked step still says what to do")
        let waitingPerson = display(step: step(state: "waiting", category: "owner_action"))
        expect(waitingPerson.kind == .turn && waitingPerson.attention == nil, "turn: waiting for the person is the person's turn")

        let store = display(step: step("審査の結果を待つ", state: "waiting", category: "store_wait",
                                       reason: "審査中です。", resumeWhen: "審査が終わると、次へ進めます。"))
        expect(store == SimpleStatus.Display(kind: .waiting, title: "審査の結果を待つ", detail: "審査が終わると、次へ進めます。",
                                             attention: nil, note: nil, locked: false), "waiting: the store's turn")

        let intake = display(askIntake: true, step: nil)
        expect(intake.kind == .turn && intake.title == "最初の質問に答える", "turn: the first questions")
        let intakeBeforeComplete = display(askIntake: true, step: step(state: "complete"))
        expect(intakeBeforeComplete.kind == .turn && intakeBeforeComplete.title == "最初の質問に答える",
               "turn: unanswered questions come before a finished step")

        let unknown = display(step: nil, fallback: "配信の準備をする\n2行目")
        expect(unknown.kind == .turn && unknown.title == "配信の準備をする", "turn: an older answer falls back to its own next line")
        let nothing = display(step: nil, fallback: nil)
        expect(nothing.kind == .turn && nothing.title == "状況を読み取れません", "turn: nothing to read is said plainly")
    }

    /// 「打ち上げ成功」は、公開を確認できたときだけ。
    static func checkDone() {
        let launched = display(step: step(state: "complete"), launched: true, phase: "production")
        expect(launched == SimpleStatus.Display(kind: .done, title: "打ち上げ成功", detail: "公開を確認しました。", attention: nil,
                                                note: nil, locked: false), "done: publication confirmed")
        let production = display(step: step(state: "complete"), launched: false, phase: "production")
        expect(production.kind == .done && production.title == "本番配信は完了しています", "done: production without the launch word")
        let test = display(step: step(state: "complete"), launched: false, phase: "test")
        expect(test.kind == .done && test.title == "テスト配信は完了しています", "done: test")
        let notDone = display(step: step(state: "ready"), launched: true, phase: "production")
        expect(notDone.kind == .turn && notDone.title != "打ち上げ成功", "done: work left is never shown as a success")
    }

    /// 直前の結果は、失敗なら理由として、それ以外は下の添え書きとして、1行だけ出す。
    static func checkLastResult() {
        let failed = display(last: SimpleStatus.Last(message: "ビルドに失敗しました。\n出力の末尾…", failed: true))
        expect(failed.attention == "ビルドに失敗しました。" && failed.note == nil, "last: a failure is the reason")
        let failedBlocked = display(step: step(state: "blocked", reason: "古い理由"),
                                    last: SimpleStatus.Last(message: "新しい失敗", failed: true))
        expect(failedBlocked.attention == "新しい失敗", "last: the newest failure comes before the step's reason")
        let succeeded = display(last: SimpleStatus.Last(message: "点検が終わりました。\n詳細", failed: false))
        expect(succeeded.attention == nil && succeeded.note == "点検が終わりました。", "last: a result is a quiet note")
        let silent = display(last: SimpleStatus.Last(message: nil, failed: true))
        expect(silent.attention == nil && silent.note == nil, "last: a failure without words adds nothing")
        let doneNote = display(step: step(state: "complete"), launched: true, last: SimpleStatus.Last(message: "公開を確認しました", failed: false))
        expect(doneNote.kind == .done && doneNote.note == "公開を確認しました", "last: a finished version keeps the note")
    }

    /// AIアシスタントに頼める作業。最初は頼むか自分でやるかを選び、どちらかを押した後は「できた」が主ボタンになる。
    static func checkAsk() throws {
        func labels(_ buttons: [SimpleStatus.AskButton]) -> [String] {
            buttons.map { "\($0.action.rawValue):\($0.label):\($0.main ? "main" : "quiet")" }
        }
        let both = SimpleStatus.Ask(text: "頼む文面\n\n対象の工程: 掲載原稿", folder: "/tmp/listing")
        let listing = step("ストアの紹介文", state: "blocked", category: "operator_action", reason: "== 点検 ==\n[HIGH] X",
                           resumeWhen: "紹介文の根拠を確認する。", code: "metadata", ask: both)
        expect(display(step: listing) == SimpleStatus.Display(kind: .turn, title: "紹介文を用意する", detail: SimpleStatus.askDetail,
                                                              attention: nil, note: nil, locked: false, quote: "頼む文面"),
               "ask: the work, in the screen's words, with the first line of what is copied and not the audit's raw line")
        expect(labels(SimpleStatus.askButtons(both, code: "metadata", title: "ストアの紹介文", handed: nil))
               == ["copy:頼む文面をコピー:main", "open:自分で書く:quiet"], "ask: copy the request, or do it yourself")

        let copied = display(step: listing, handed: .copied)
        expect(copied.note == SimpleStatus.copiedNote && copied.attention == nil, "ask: copying is answered at once")
        expect(labels(SimpleStatus.askButtons(both, code: "metadata", title: "ストアの紹介文", handed: .copied))
               == ["done:紹介文ができた:main", "copy:もう一度コピー:quiet"], "ask: after copying, done is the main button")
        let opened = display(step: listing, handed: .opened)
        expect(opened.note == SimpleStatus.openedNote, "ask: opening the folder is answered at once")
        expect(labels(SimpleStatus.askButtons(both, code: "metadata", title: "ストアの紹介文", handed: .opened))
               == ["done:紹介文ができた:main", "open:もう一度開く:quiet"], "ask: after opening, done is the main button")

        // 文面だけ、フォルダだけ。紹介文を自分で書くと決めている人には、文面が付かない。
        let textOnly = SimpleStatus.Ask(text: "頼む文面", folder: nil)
        expect(display(step: step("ソースコードのチェック", state: "blocked", code: "source", ask: textOnly)).quote == "頼む文面",
               "ask: a request of one line is quoted whole")
        expect(display().quote == nil, "ask: a step with no request quotes nothing")
        expect(labels(SimpleStatus.askButtons(textOnly, code: "source", title: "ソースコードのチェック", handed: nil))
               == ["copy:頼む文面をコピー:main"], "ask: without a folder there is only the request")
        expect(labels(SimpleStatus.askButtons(textOnly, code: "source", title: "ソースコードのチェック", handed: .opened))
               == ["copy:頼む文面をコピー:main"], "ask: a folder that was never offered was not opened")
        let folderOnly = SimpleStatus.Ask(text: nil, folder: "/tmp/listing")
        let own = display(step: step("ストアの紹介文", state: "blocked", category: "operator_action", code: "metadata", ask: folderOnly))
        expect(own.title == "紹介文を用意する" && own.detail == nil && own.quote == nil,
               "ask: the person who writes the text is not told to ask an assistant")
        expect(labels(SimpleStatus.askButtons(folderOnly, code: "metadata", title: "ストアの紹介文", handed: nil))
               == ["open:フォルダを開く:main"], "ask: the folder is the main button for the person who writes")
        expect(labels(SimpleStatus.askButtons(folderOnly, code: "metadata", title: "ストアの紹介文", handed: .copied))
               == ["open:フォルダを開く:main"], "ask: nothing was copied when there is no request")
        expect(labels(SimpleStatus.askButtons(folderOnly, code: "metadata", title: "ストアの紹介文", handed: .opened))
               == ["done:紹介文ができた:main", "open:もう一度開く:quiet"], "ask: the person who writes also says when it is done")

        // 中身のない ask は、頼める作業として扱わない。
        let empty = display(step: step("ストアの紹介文", state: "blocked", category: "operator_action", reason: "指摘があります。",
                                       code: "metadata", ask: SimpleStatus.Ask(text: nil, folder: nil)))
        expect(empty.title == "ストアの紹介文" && empty.attention == "指摘があります。", "ask: an empty request changes nothing")
        expect(SimpleStatus.askButtons(SimpleStatus.Ask(text: nil, folder: nil), code: "metadata", title: "x", handed: nil).isEmpty,
               "ask: an empty request has no button")

        // 直前の失敗、ほかのアプリの作業中。
        let failed = display(step: listing, last: SimpleStatus.Last(message: "点検に失敗しました。", failed: true), handed: .copied)
        expect(failed.attention == "点検に失敗しました。" && failed.note == SimpleStatus.copiedNote, "ask: a failure is still the reason")
        let result = display(step: listing, last: SimpleStatus.Last(message: "自動でできるところまで進めました。", failed: false))
        expect(result.note == "自動でできるところまで進めました。", "ask: the last result stays a quiet note until a button is pressed")
        let locked = display(busy: true, running: ["go", "other"], step: listing, handed: .copied)
        expect(locked.locked && locked.note == SimpleStatus.lockedNote && locked.title == "紹介文を用意する", "ask: locked by another app's work")
        let working = display(busy: true, running: ["go", "fixture"], step: listing, handed: .copied)
        expect(working.kind == .working && working.title == "点検とビルド中" && working.note == nil, "ask: after done, only the working word")

        // 言葉は作業ごと。知らない作業は配信エンジンの題名のまま出す。コマンドの文字は出さない。
        let words = ["source": ["ソースコードの指摘を直す", "指摘を直した", "自分で直す"],
                     "build_preflight": ["配布設定の指摘を直す", "指摘を直した", "自分で直す"],
                     "metadata": ["紹介文を用意する", "紹介文ができた", "自分で書く"],
                     "screenshots": ["掲載画像を用意する", "画像ができた", "自分で用意する"],
                     "something_new": ["新しい作業", "できた", "自分でやる"]]
        for (code, expected) in words {
            let found = SimpleStatus.askWords(code, title: "新しい作業")
            expect([found.title, found.done, found.own] == expected, "ask: words for \(code)")
            for handed in [nil, SimpleStatus.Handed.copied, .opened] {
                for button in SimpleStatus.askButtons(both, code: code, title: "新しい作業", handed: handed) {
                    expect(!button.label.contains("go") && !button.label.contains("--") && !button.label.contains("/"),
                           "ask: \(code) shows no command text (\(button.label))")
                }
            }
        }

        // 配信エンジンの出力の形。
        let decoder = JSONDecoder()
        let full = try decoder.decode(SimpleStatus.Ask.self,
                                      from: Data(#"{"text":"頼む文面\n\n対象の工程: 掲載原稿","folder":"/tmp/listing"}"#.utf8))
        expect(full == both, "ask: decodes the text and the folder")
        let folder = try decoder.decode(SimpleStatus.Ask.self, from: Data(#"{"folder":"/tmp/listing"}"#.utf8))
        expect(folder == folderOnly, "ask: decodes a folder alone")
    }

    /// 続けて行う作業の途中では、いまの部分の言葉を出す。配信エンジンが知らせた名前（`launchtower.STAGES`）を使う。
    static func checkStages() {
        func stage(_ name: String, _ release: String? = android) -> SimpleStatus.Stage { SimpleStatus.Stage(name: name, release: release) }
        let go = ["go", "fixture"]
        expect(SimpleStatus.workingTitle(go, stage: stage("build"), release: android) == "ビルド中", "stage: the build")
        expect(SimpleStatus.workingTitle(go, stage: stage("build_wait"), release: android) == "ビルドの開始待ち", "stage: waiting to build")
        expect(SimpleStatus.workingTitle(go, stage: stage("source"), release: android) == "点検中", "stage: the source audit")
        expect(SimpleStatus.workingTitle(go, stage: stage("metadata"), release: android) == "紹介文を点検中", "stage: the listing audit")
        expect(SimpleStatus.workingTitle(go + ["--to-store"], stage: stage("apple_draft", ios), release: ios) == "下書きを保存中",
               "stage: saving the draft")
        expect(SimpleStatus.workingTitle(go, stage: stage("something_new"), release: android) == "点検とビルド中",
               "stage: an unknown part keeps the word of the whole run")
        expect(SimpleStatus.workingTitle(go, stage: nil, release: android) == "点検とビルド中", "stage: no note keeps the word of the whole run")
        // 同じアプリの別のバージョンの部分は出す（`go` はアプリ全体の操作）。別のアプリのものは出さない。
        expect(SimpleStatus.workingTitle(go, stage: stage("build", ios), release: android) == "ビルド中", "stage: another version of the same app")
        expect(SimpleStatus.workingTitle(go, stage: stage("build", "other/ios/1.0/1/production"), release: android) == "点検とビルド中",
               "stage: another app's part is not shown as this app's")
        expect(SimpleStatus.workingTitle(go, stage: stage("store", nil), release: android) == "ストアを確認中", "stage: a note that names no version")
        // 審査に提出する呼び出しの前の知らせは、保存済みの承認の確認。送ったとは言わない。
        let approval = SimpleStatus.workingTitle(["resume", ios, "--run", "--store", "--submit"], stage: stage("approval", ios), release: ios)
        expect(approval == "承認を確認中" && !approval.contains("提出") && !approval.contains("送"), "stage: checking an approval is not a submission")
        for name in ["store", "device", "build_wait", "build", "source", "build_preflight", "metadata", "qa", "registered_qa", "local_draft",
                     "publication", "upload_build", "apple_draft", "review_draft", "play_edit", "approval"] {
            let title = SimpleStatus.stageTitle(name) ?? ""
            expect(!title.isEmpty && title.count <= 12 && !title.contains(name) && !title.contains("%"), "stage: \(name) has a short word")
        }

        let working = display(busy: true, running: go, stage: stage("build"))
        expect(working == SimpleStatus.Display(kind: .working, title: "ビルド中", detail: nil, attention: nil, note: nil, locked: false),
               "stage: the working screen shows the part and nothing else")
        let other = display(busy: true, running: ["go", "other"], stage: stage("build", "other/ios/1.0/1/production"))
        expect(other.kind == .turn && other.locked && other.title == "ビルドを作る", "stage: another app's part does not turn this app's ring")
        let idle = display(busy: false, running: nil, stage: stage("build"))
        expect(idle.kind == .turn && idle.title == "ビルドを作る", "stage: a late note changes nothing once the work has ended")

        // 質問の答えの保存は、そのアプリだけの操作。
        let save = ["start", "--app", "fixture", "--missing", "--answers-json", "{}"]
        expect(SimpleStatus.workingTitle(save) == "保存中", "stage: saving an answer")
        expect(SimpleStatus.concerns(save, release: android) && SimpleStatus.concerns(save, release: ios), "concerns: an answer is the app's")
        expect(!SimpleStatus.concerns(["start", "--app", "other", "--missing"], release: android), "concerns: another app's answer")
        expect(SimpleStatus.concerns(["start"], release: android) && SimpleStatus.concerns(["start", "--app"], release: android),
               "concerns: a start that names no app concerns every app")
    }

    /// 選ぶだけで片づく工程は、その場で聞く。何を聞くか・選択肢・言葉は配信エンジンが決める。
    static func checkQuestion() throws {
        let decoder = JSONDecoder()
        let asked = try decoder.decode(SimpleStatus.Question.self, from: Data(#"""
            {"key":"pages_place","title":"ポリシーとサポートのページを、どこに置きますか？",
             "options":[{"value":"existing","label":"すでにあるURL"},{"value":"github_pages","label":"GitHub Pages"},
                        {"value":"own_site","label":"自分のサイト"}]}
            """#.utf8))
        expect(asked.asksHere && asked.options.map(\.value) == ["existing", "github_pages", "own_site"] && asked.detail == nil,
               "question: decodes the key, the words and the choices in the engine's order")
        let pages = step("ポリシーとサポートのページ", state: "blocked", category: "owner_action",
                         reason: "置き場所が決まっていません。", resumeWhen: "置き場所を決める。", code: "public_pages", question: asked)
        expect(display(step: pages) == SimpleStatus.Display(kind: .turn, title: "ポリシーとサポートのページを、どこに置きますか？",
                                                            detail: nil, attention: nil, note: nil, locked: false),
               "question: the question is the title, with no warning mark for a choice nobody made yet")

        let contact = try decoder.decode(SimpleStatus.Question.self, from: Data(#"""
            {"key":"contact_public","title":"ストアに載せる連絡先は、どれにしますか？","detail":"選んだ種類のアドレスが、ストアに表示されます。",
             "options":[{"value":"app","label":"アプリ専用"},{"value":"shared","label":"共通の窓口"},{"value":"personal","label":"個人のアドレス"}]}
            """#.utf8))
        expect(display(step: step(code: "contacts", question: contact)).detail == "選んだ種類のアドレスが、ストアに表示されます。",
               "question: what the choice makes public is said under it")

        // 続きの質問や、選択肢のない質問は、この画面では聞かない。工程の題名のまま、質問のシートを開く。
        let later = try decoder.decode(SimpleStatus.Question.self, from: Data(#"{"key":"pages_connect","options":[]}"#.utf8))
        expect(!later.asksHere, "question: a follow-up is not asked here")
        let sheet = display(step: step("ポリシーとサポートのページ", state: "blocked", category: "owner_action",
                                       reason: "GitHubへのつなぎ方が決まっていません。", resumeWhen: "つなぎ方を決める。",
                                       code: "public_pages", question: later))
        expect(sheet.title == "ポリシーとサポートのページ" && sheet.attention == "GitHubへのつなぎ方が決まっていません。"
               && sheet.detail == "つなぎ方を決める。", "question: a follow-up keeps the step's own words")

        // 直前の失敗（答えを保存できなかった）、ほかのアプリの作業中、保存中。
        let failed = display(step: pages, last: SimpleStatus.Last(message: "保存できませんでした。", failed: true))
        expect(failed.attention == "保存できませんでした。" && failed.title == asked.title, "question: a failed save is the reason, and it asks again")
        let locked = display(busy: true, running: ["go", "other"], step: pages)
        expect(locked.locked && locked.note == SimpleStatus.lockedNote && locked.title == asked.title, "question: locked by another app's work")
        let saving = display(busy: true, running: ["start", "--app", "fixture", "--missing", "--answers-json", "{}"], step: pages)
        expect(saving.kind == .working && saving.title == "保存中", "question: saving shows only the working word")
        // 頼める作業が付いていれば、そちらを先に出す（同じ工程に両方は付かない）。
        let both = display(step: step(code: "metadata", ask: SimpleStatus.Ask(text: "頼む文面", folder: nil), question: asked))
        expect(both.title == "紹介文を用意する", "question: a request comes first")
    }

    /// ストアの画面でする工程は、まずストアを開く。同じ段階に残っている分は、まとめて並べる。
    static func checkStore() {
        let account = step("アカウントと契約", state: "ready", category: "owner_action", reason: "契約の状態を確認していません。",
                           resumeWhen: "管理画面で契約と権限を確認して記録する。", code: "account",
                           atStore: ["アカウントと契約", "申告"])
        let many = display(step: account, store: "App Store Connect")
        expect(many == SimpleStatus.Display(kind: .turn, title: "App Store Connectでやること", detail: nil, attention: nil, note: nil,
                                            locked: false, list: ["アカウントと契約", "申告"]),
               "store: two or more are listed under the store's name")
        let opened = display(step: account, store: "App Store Connect", storeOpened: true)
        expect(opened.note == SimpleStatus.storeOpenedNote && opened.list == many.list && opened.title == many.title,
               "store: opening is answered at once and the list stays")

        // 1つだけなら、並べずに工程の言葉のまま出す。
        let one = step("配信の設定", state: "ready", category: "operator_action", reason: "テスターに配っていません。",
                       resumeWhen: "テスターに配信する。", code: "distribution", atStore: ["配信の設定"])
        let single = display(step: one, store: "Play Console")
        expect(single.title == "配信の設定" && single.detail == "テスターに配信する。" && single.list.isEmpty && single.attention == nil,
               "store: a single step keeps its own words")
        expect(display(step: one, store: "Play Console", storeOpened: true).note == SimpleStatus.storeOpenedNote, "store: a single step is answered too")

        // 開く先がないとき、ストアの工程でないときは、今までと同じ。
        expect(display(step: account, store: nil).title == "アカウントと契約" && display(step: account, store: nil).list.isEmpty,
               "store: without a console to open, nothing changes")
        expect(display(store: "App Store Connect", storeOpened: true).note == nil && display(store: "App Store Connect").title == "ビルドを作る",
               "store: a step that is not the store's is not turned into one")

        // 止まっている理由、直前の失敗、結果、ほかのアプリの作業中。
        let blocked = step("アプリの登録", state: "blocked", category: "owner_action", reason: "ストアにアプリがありません。\n詳細",
                           resumeWhen: "アプリを作成する。", code: "registration", atStore: ["アプリの登録", "アカウントと契約"])
        expect(display(step: blocked, store: "App Store Connect").attention == "ストアにアプリがありません。", "store: the reason it stopped is kept")
        let failed = display(step: blocked, last: SimpleStatus.Last(message: "ストアを読み取れませんでした。", failed: true), store: "App Store Connect")
        expect(failed.attention == "ストアを読み取れませんでした。" && failed.note == nil, "store: a failed read is the reason")
        let result = display(step: account, last: SimpleStatus.Last(message: "ストアを読み取りました。", failed: false), store: "App Store Connect")
        expect(result.note == "ストアを読み取りました。", "store: the last result is a quiet note until the store is opened again")
        let locked = display(busy: true, running: ["go", "other"], step: account, store: "App Store Connect", storeOpened: true)
        expect(locked.locked && locked.note == SimpleStatus.lockedNote && !locked.list.isEmpty, "store: locked by another app's work")
        let reading = display(busy: true, running: ["resume", android, "--phase", "test", "--store"], step: one, store: "Play Console")
        expect(reading.kind == .working && reading.title == "ストアを確認中" && reading.list.isEmpty, "store: reading the store shows only the working word")

        // 終わった工程、ストア待ちは、ストアを開く流れにしない。
        let waiting = step("審査の結果を待つ", state: "waiting", category: "store_wait", reason: "審査中です。", resumeWhen: "結果を待つ。", code: "store_state")
        expect(display(step: waiting, store: "App Store Connect").kind == .waiting, "store: waiting for the store stays a wait")

        expect(SimpleStatus.storeName(platform: "android") == "Play Console" && SimpleStatus.storeName(platform: "ios") == "App Store Connect"
               && SimpleStatus.storeName(platform: "macos") == "App Store Connect", "store: the console's name by platform")
        // 「終わった」はストアの読み取りで確かめる工程だけ。見て記録する工程は、今までの記録のボタンのまま。
        for code in ["account", "account_setup", "declarations", "storefront", "store_declarations", "child_law_attestation"] {
            expect(!SimpleStatus.confirmedByStore.contains(code), "store: \(code) is recorded by the person, not by pressing done")
        }
        expect(SimpleStatus.confirmedByStore.contains("distribution") && SimpleStatus.confirmedByStore.contains("registration"),
               "store: a step the store can show is confirmed by reading it")
    }

    /// 画面のファイルが、決めた書き方から外れていないか。
    static func checkScreenSources() throws {
        let desktop = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        func read(_ path: String) throws -> String {
            try String(contentsOf: desktop.appendingPathComponent(path), encoding: .utf8)
        }
        let screen = try read("Sources/SharedDeliveryView.swift")
        expect(screen.contains("@AppStorage(\"simpleStatus\") private var simple = false"),
               "screen: the existing screen stays the default until the simple one is chosen")
        expect(screen.contains("SimpleStatus.display(") && screen.contains("primaryButton(release, phase: phase, step: step, quiet:"),
               "screen: the simple view shows the same next step and the same button as the existing screen")

        // 頼める作業は、配信エンジンが次の一手に付けたものだけ。「できた」は、ストアに何も送らない点検とビルドをやり直す。
        expect(try read("Sources/JourneyRail.swift").contains("let ask: SimpleStatus.Ask?"), "journey: the next step carries the request")
        expect(screen.contains("SimpleStatus.askButtons("), "screen: the request buttons come from the model")
        if let start = screen.range(of: "private func runAsk("), let end = screen.range(of: "\n    }\n", range: start.upperBound..<screen.endIndex) {
            let body = String(screen[start.lowerBound..<end.upperBound])
            expect(body.contains("startRun(handsFree(release, toStore: false))"), "screen: done runs the local checks again")
            for forbidden in ["toStore: true", "perform(", "\"submit\"", "\"publish\"", "--to-store"] {
                expect(!body.contains(forbidden), "screen: a request button sends nothing to a store (\(forbidden))")
            }
            expect(body.contains("NSPasteboard.general.setString(text, forType: .string)") && body.contains("NSWorkspace.shared.open("),
                   "screen: the request is copied and the folder is opened")
        } else {
            expect(false, "screen: the request buttons have one place that runs them")
        }

        // その場の質問・ストアの作業・途中の知らせも、配信エンジンが次の一手に付けたものだけで決める。
        let rail = try read("Sources/JourneyRail.swift")
        expect(rail.contains("let question: SimpleStatus.Question?") && rail.contains("let at_store: [Together]?"),
               "journey: the next step carries the question and the store's work")
        func body(of start: String) -> String? {
            guard let from = screen.range(of: start), let to = screen.range(of: "\n    }\n", range: from.upperBound..<screen.endIndex) else { return nil }
            return String(screen[from.lowerBound..<to.upperBound])
        }
        let sending = ["toStore: true", "\"submit\"", "\"publish\"", "--to-store", "--approve", "--use-approval", "--submit", "--run"]
        if let answer = body(of: "private func answer(") {
            expect(answer.contains("[\"start\", \"--app\", SimpleStatus.app(of: release.id), \"--missing\", \"--answers-json\","),
                   "screen: an answer is saved the way the later questions are, and never changes a decided value")
            for forbidden in sending { expect(!answer.contains(forbidden), "screen: an answer sends nothing to a store (\(forbidden))") }
        } else {
            expect(false, "screen: the answers have one place that saves them")
        }
        expect(screen.contains("ForEach(question.options)") && screen.contains("answer(question.key, with: option.value, release: release)"),
               "screen: the choices are the engine's, each saved as its own value")
        expect(screen.contains("missingApp = StoreIdsTarget(id: SimpleStatus.app(of: release.id))"),
               "screen: a question that is not asked here opens the existing questions sheet")
        if let open = body(of: "private func openStore(") {
            expect(open.contains("NSWorkspace.shared.open(console)") && open.contains("storeOpened = key"), "screen: the store's console is opened in the browser")
            expect(!open.contains("perform("), "screen: opening the store runs nothing")
        } else {
            expect(false, "screen: the store is opened from one place")
        }
        if let work = body(of: "private func storeWork(") {
            expect(work.contains("if let phase, SimpleStatus.confirmedByStore.contains(step.code)")
                   && work.contains("perform([\"resume\", release.id, \"--phase\", phase, \"--store\"])")
                   && work.contains("primaryButton(release, phase: phase, step: step)"),
                   "screen: done reads the store, and a step the person records keeps its record button")
            expect(work.components(separatedBy: "perform(").count == 2, "screen: the store's work runs nothing but the store read")
            for forbidden in sending + ["attest", "record-"] {
                expect(!work.contains(forbidden), "screen: pressing done records and sends nothing by itself (\(forbidden))")
            }
        } else {
            expect(false, "screen: the store's work has one place for its buttons")
        }
        expect(screen.contains("[\"go\", \"resume\"].contains(arguments[0])") && screen.contains("onProgress: onProgress")
               && screen.contains("where runningControl === control"),
               "screen: the parts of a long run are asked for, and a late note is not shown on the next run")

        // シンプル表示は見せ方だけ。操作の実行と、ストアへ送る引数は持たない。
        let view = try read("Sources/SimpleStatusView.swift")
        for forbidden in ["perform(", "LaunchTowerBridge", "\"--approve\"", "\"--use-approval\"", "\"--to-store\"", "\"submit\"", "\"publish\""] {
            expect(!view.contains(forbidden), "view: the simple view runs nothing itself (\(forbidden))")
        }
        expect(view.contains("accessibilityReduceMotion") && view.contains("reduceMotion ? nil :"),
               "view: the ring does not turn with reduced motion")
        expect(view.components(separatedBy: "repeatForever").count == 2, "view: the working ring is the only loop")
        expect(view.contains("if let quote = display.quote") && view.contains(".readingGlass("),
               "view: the first line of the request is shown on the app's own glass")
        expect(!view.contains("%") && !view.contains("残り"), "view: no percentage or remaining time")
        expect(view.contains("if !display.list.isEmpty") && view.contains("\"circle.dotted\"")
               && view.components(separatedBy: ".readingGlass(").count == 3,
               "view: the store's work is one list on the app's own glass, marked like the steps that are still to come")

        let model = try read("Sources/SimpleStatus.swift")
        expect(!model.contains("import SwiftUI") && !model.contains("import AppKit"), "model: the decision does not depend on the screen")

        let build = try read("build.sh")
        expect(build.contains("Tests/SimpleStatusChecks.swift"), "build.sh: --test runs these checks")
        let uiCheck = try read("check-delivery-ui.sh")
        expect(uiCheck.contains("Sources/SimpleStatus.swift") && uiCheck.contains("Sources/SimpleStatusView.swift"),
               "check-delivery-ui.sh: the screen check compiles the simple view")
    }

    static func expect(_ condition: Bool, _ message: @autoclosure () -> String) {
        if !condition {
            failures += 1
            print("FAIL: \(message())")
        }
    }
}
