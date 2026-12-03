"""First-run guide: the questions asked before an app is registered, kept as a resumable draft.

The draft holds only choices and local names. URLs, contact addresses and credentials are never asked for or kept here."""
import json
import os
from pathlib import Path
import re
import subprocess

from idrules import bundle_problem, id_rules
from intake import PENDING, question
from leadtimes import lead_times
from preflight import tool_checks

DRAFT_ID = "start:draft"
PLATFORMS = ("ios", "android", "macos")
SECRET_LIKE = re.compile(r"[@]|https?:|\+\d|\d{2,}[- ]\d{2,}[- ]\d{3,}")
YES_NO = (("yes", "はい"), ("no", "いいえ"))
METHODS = (("flutter", "Flutter"), ("xcode", "Xcode（ネイティブiOS/macOS）"), ("gradle", "Gradle（ネイティブAndroid）"),
           ("ci", "CIが署名済み成果物を作る"))
PLACES = (("github_pages", "GitHub Pages（公開リポジトリが必要）"), ("own_domain", "自分のドメイン"), ("other", "その他"))
IRREVERSIBLE = ("Bundle ID / パッケージ名は、ストアにアプリを作った後は変更できない前提で決めてください。"
                "Google Playのパッケージ名は公式に永続・再利用不可です。Appleは未確認です。")

ROUNDS = (
    ("platforms", "対象とアプリ", (
        question("platforms", "対象ストア（複数可）", "ios, android, macos をカンマ区切りで", group="start"),
        question("app_source", "使うアプリ", "既存のアプリか、テスト用の新規か",
                 (("existing", "既存のアプリ"), ("new", "テスト用に新規"))),
        question("name", "アプリ名", "例　Simple Timer（連絡先やURLは入力しない）", group="start"))),
    ("ids", "手続きのIDルールとID", (
        question("bundle", "Bundle ID / パッケージ名", "手続きで入力するID。下のIDルールを読んでから決めます。例　com.example.timer", group="start"),)),
    ("identity", "IDの確認と題材", (
        question("bundle_confirm", "上のBundle ID / パッケージ名で確定しますか", IRREVERSIBLE, YES_NO),
        question("framework", "題材・フレームワーク", "ビルド方式を選びます", METHODS),
        question("repo", "アプリのフォルダ", "この端末にあるアプリのソースの場所（絶対パス）", group="start"))),
    ("release", "最初の版", (
        question("version", "最初の版", "例　1.0.0", group="start"),
        question("build", "ビルド番号", "例　1", group="start"))),
    ("accounts", "アカウントと端末", (
        question("apple_account", "Apple Developer Program", "加入済みか",
                 (("have", "加入済み"), ("none", "未加入"), ("na", "iOS/macOSは対象外"))),
        question("play_account", "Google Playの開発者アカウント", "個人か組織かで製品版までの待ち時間が変わる可能性があります",
                 (("personal", "個人"), ("organization", "組織"), ("none", "未作成"), ("na", "Androidは対象外"))),
        question("mac", "Macと Xcode", "iOS/macOSのビルドと署名に必要です",
                 (("yes", "使える"), ("no", "使えない"), ("na", "対象外"))))),
    ("public", "公開ページ", (
        question("support_place", "サポートページの置き場所", "URLとメールはここでは入力せず、掲載原稿に書きます", PLACES),
        question("policy_place", "プライバシーポリシーの置き場所", "アプリ内からもリンクが必要です", PLACES),
        question("public_ready", "サポートページとポリシーは公開済みですか", "公開していなければ「いいえ」で進めます",
                 YES_NO))),
)
FIELDS = {item["key"]: item for _, _, items in ROUNDS for item in items}
REQUIRED = ("platforms", "name", "framework", "repo", "bundle", "bundle_confirm", "version", "build")


def slug(name):
    value = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return value if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", value) else ""


def clean(key, value, values=None):
    values = values or {}
    if isinstance(value, list) and key == "platforms":
        value = ",".join(str(item) for item in value)
    if not isinstance(value, str) or len(value) > 300 or any(not c.isprintable() for c in value):
        raise ValueError("回答の形式を確認してください。")
    value = value.strip()
    if value in ("", PENDING):
        return PENDING
    options = {option["value"] for option in FIELDS[key]["options"]}
    if options:
        if value not in options:
            raise ValueError(f"{FIELDS[key]['title']}の選択肢を確認してください。")
    elif key == "platforms":
        chosen = sorted({part for part in re.split(r"[\s,、]+", value.lower()) if part})
        if not chosen or set(chosen) - set(PLATFORMS):
            raise ValueError("対象ストアは ios, android, macos から選んでください。")
        value = ",".join(chosen)
    elif key == "name":
        if SECRET_LIKE.search(value) or "/" in value or len(value) > 60 or not slug(value):
            raise ValueError("アプリ名は60字以内で、英数字を含め、連絡先やURLを入れないでください。")
    elif key == "bundle":
        problem = bundle_problem(value, platforms_of(values))
        if problem or len(value) > 155:
            raise ValueError(problem or "Bundle ID / パッケージ名は155字以内にしてください。")
    elif key == "version":
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", value):
            raise ValueError("版は 1.0.0 のような数字とドットで入力してください。")
    elif key == "build":
        if not re.fullmatch(r"[0-9]{1,9}", value):
            raise ValueError("ビルド番号は数字で入力してください。")
    elif key == "repo":
        path = Path(value).expanduser()
        if not path.is_absolute() or not path.is_dir():
            raise ValueError("アプリのフォルダは、存在する絶対パスで指定してください。")
        value = str(path.resolve())
    return value


def update(draft, answers):
    if not isinstance(answers, dict) or not answers or answers.keys() - FIELDS.keys():
        raise ValueError("表示された質問の項目だけを回答してください。")
    values = dict(draft.get("answers", {}))
    for key in sorted(answers, key=lambda name: name != "platforms"):
        values[key] = clean(key, answers[key], values)
    return {**{k: v for k, v in draft.items() if k not in ("written", "registered")}, "id": DRAFT_ID, "answers": values}


def platforms_of(values):
    value = values.get("platforms", "")
    return [] if value in ("", PENDING) else value.split(",")


def current_round(values):
    for number, (_, _, items) in enumerate(ROUNDS):
        if any(item["key"] not in values for item in items):
            return number
    return None


def blockers(values):
    missing = [FIELDS[key]["title"] for key in REQUIRED if values.get(key, PENDING) == PENDING
               or key == "bundle_confirm" and values.get(key) != "yes"]
    bundle = values.get("bundle", PENDING)
    if bundle != PENDING and bundle_problem(bundle, platforms_of(values)):
        missing.append(FIELDS["bundle"]["title"] + "（選んだストアのIDルールに合いません）")
    return missing


def waits(values):
    """Waiting periods for the chosen stores, from the verified lead-time file. A declared account kind only narrows them."""
    rows = []
    kind = values.get("play_account")
    for platform in platforms_of(values):
        for item in lead_times(platform):
            who = item.get("applies_to")
            if platform == "android" and kind in ("personal", "organization") and who not in (kind, "any"):
                continue
            rows.append(item)
    return rows


BROWSER = "browser"
PERSON = "person"
APPLE_CREATE = "https://developer.apple.com/help/app-store-connect/create-an-app-record/add-a-new-app"
APPLE_APP_ID = "https://developer.apple.com/help/account/identifiers/register-an-app-id"
PLAY_CREATE = "https://support.google.com/googleplay/android-developer/answer/9859152"
PLAY_TESTING = "https://support.google.com/googleplay/android-developer/answer/14151465"


def procedures(values):
    """Store-screen steps and who does each. The agent does the console steps through browser use; only what needs the
    person (sign-in, agreements, payments, secrets, final approval) is theirs. See docs/BROWSER-PROCEDURES.md."""
    steps = []
    platforms = platforms_of(values)
    if {"ios", "macos"} & set(platforms):
        if values.get("apple_account") == "none":
            steps.append((PERSON, "Apple Developer Program に加入する（本人確認・支払い・規約は本人。審査や日数は未確認）", ""))
        steps.append((PERSON, "App Store Connect の最新の契約に、アカウントホルダーが同意する（同意するまでアプリを追加できません）", APPLE_CREATE))
        steps.append((BROWSER, "Certificates, Identifiers & Profiles で Explicit App ID を登録する（必要な場合。アカウントホルダーか管理者の権限）", APPLE_APP_ID))
        steps.append((BROWSER, "App Store Connect で New App を作成する（プラットフォーム、名前、言語、Bundle ID、SKU）。入力する前に、決めたIDを本人に最終確認する", APPLE_CREATE))
        steps.append((PERSON, "APIキーを使う場合は、本人が発行してダウンロードする（.p8 は一度しか表示されません。チャットやリポジトリに貼らない）", ""))
    if "android" in platforms:
        if values.get("play_account") == "none":
            steps.append((PERSON, "Play Console の開発者アカウントを作成する（個人か組織かは作成時に決まる）", ""))
        steps.append((BROWSER, "Play Console で Create app を実行する（名前、パッケージ名、既定の言語、アプリかゲームか、無料か有料か）。入力する前に、決めたIDを本人に最終確認する", PLAY_CREATE))
        steps.append((PERSON, "Create app の宣言（デベロッパープログラムポリシー・米国輸出法・Play App Signing の利用規約）に同意し、サポート用メールを決める", PLAY_CREATE))
        if values.get("play_account") in ("personal", None, PENDING):
            steps.append((PERSON, "個人アカウントの場合は、12人のテスターを集めてクローズドテストを始める（待機表示を参照）", PLAY_TESTING))
    steps.append((BROWSER, "審査に必要な残りの入力（App Privacy、Data safety、年齢、価格・地域、掲載内容など）は、`resume` が示す項目ごとにブラウザ操作で入力する", ""))
    steps.append((PERSON, "審査への提出と公開は、版ごとの承認（`approval-packet`）のあと、本人の承認で実行する", ""))
    if values.get("public_ready") != "yes":
        steps.append((PERSON, "サポートページとプライバシーポリシーを公開する（URLは掲載原稿に書く。ここには入力しない）", ""))
    return [{"who": who, "text": text, "official_page": page} for who, text, page in steps]


def your_tasks(values):
    """Every store-screen step, worded with who does it. The Mac app shows this list as it is."""
    label = {BROWSER: "ブラウザ操作で進める：", PERSON: "本人：" }
    return [label[step["who"]] + step["text"] for step in procedures(values)]


def git_output(repo, *argv):
    result = subprocess.run(["git", "-C", str(repo), *argv], capture_output=True, text=True, timeout=20, check=False,
                            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    return result.returncode, result.stdout.strip()


def source_state(repo):
    """Whether the app's source has a copy outside this machine. Read-only: no fetch, no network, no remote address is kept."""
    try:
        code, inside = git_output(repo, "rev-parse", "--is-inside-work-tree")
        if code or inside != "true":
            return {"state": "no_git", "count": 0}
        _, remotes = git_output(repo, "remote")
        if not remotes:
            return {"state": "no_remote", "count": 0}
        _, changed = git_output(repo, "status", "--porcelain")
        if changed:
            return {"state": "uncommitted", "count": len(changed.splitlines())}
        code, upstream = git_output(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
        if code or not upstream:
            return {"state": "no_upstream", "count": 0}
        code, ahead = git_output(repo, "rev-list", "--count", "@{u}..HEAD")
        if code or not ahead.isdigit():
            return {"state": "unknown", "count": 0}
        return {"state": "unpushed", "count": int(ahead)} if int(ahead) else {"state": "ok", "count": 0}
    except (OSError, subprocess.SubprocessError):
        return {"state": "unknown", "count": 0}


SOURCE_MESSAGES = {
    "no_git": "このフォルダはGit管理されていません。バックアップがなく、クラウド環境や端末が消えるとソースを失います。"
              "`git init` で履歴を作り、非公開（Private）のリモートへ push する構成を勧めます。",
    "no_remote": "Gitのリモートが設定されていません。ソースがこの端末・環境の中にしかなく、失われる可能性があります。"
                 "非公開（Private）のリモートを作って push してください（作成と push は本人が承認して実行します）。",
    "uncommitted": "コミットされていない変更が{count}件あります。コミットして push するまで、リモートには残りません。",
    "no_upstream": "現在のブランチにpush先（追跡先）がありません。`git push -u origin <ブランチ名>` で非公開リモートへ送ってください。",
    "unpushed": "pushされていないコミットが{count}件あります。pushするまで、リモートには残りません。",
    "unknown": "Gitの状態を確認できませんでした。手元で `git status` を確認し、リモートへ push 済みか確かめてください。",
}


def notes(values, number):
    result = []
    repo = values.get("repo")
    if repo not in (None, PENDING):
        source = source_state(repo)
        if source["state"] in SOURCE_MESSAGES:
            result.append(SOURCE_MESSAGES[source["state"]].format(count=source["count"]))
    if number == 1 or values.get("bundle") not in (None, PENDING):
        result.append(IRREVERSIBLE)
    if {"ios", "macos"} & set(platforms_of(values)) and values.get("mac") == "no":
        result.append("iOS/macOSのビルドにはMacが必要です。Claude CodeならMacを接続、またはMacで直接実行してください。")
    if values.get("framework") == "flutter" and values.get("repo") not in (None, PENDING):
        result.append("ガードで指摘されやすい点（暗号化の申告、R8、アプリ内のポリシーリンク、署名鍵の除外）は "
                      "`fix-plan --repo <フォルダ>` で、ファイルを変えずに修正案を確認できます。")
    if "github_pages" in (values.get("support_place"), values.get("policy_place")):
        result.append("GitHub Pagesの公開には公開リポジトリが必要です。アプリ本体は非公開のまま、ページ専用の公開リポジトリを別に作る構成を勧めます。")
    return result


def report(draft):
    values = draft.get("answers", {})
    number = current_round(values)
    repo = values.get("repo")
    result = {"answers": values, "waits": waits(values), "id_rules": id_rules(platforms_of(values)),
              "procedures": procedures(values),
              "source": source_state(repo) if repo not in (None, PENDING) else None, "your_tasks": your_tasks(values),
              "undecided": [FIELDS[key]["title"] for key, value in values.items() if value == PENDING]}
    if number is None:
        missing = blockers(values)
        result.update(state="ready" if not missing else "incomplete", round=None, blockers=missing,
                      notes=notes(values, 99),
                      next="`start --finish` で登録用ファイルを作り、内容を確認してから `start --register` で登録します。"
                      if not missing else "未定の項目に答えると登録用ファイルを作れます。")
    else:
        key, title, items = ROUNDS[number]
        result.update(state="in_progress", blockers=[], notes=notes(values, number),
                      round={"number": number + 1, "of": len(ROUNDS), "key": key, "title": title,
                             "questions": [item for item in items if item["key"] not in values]},
                      next="`start --answers-json '{...}'` で、この回の質問に答えてください。「未定」でも進めます。")
    if "mac" in values or {"ios", "macos"} & set(platforms_of(values)):
        result["environment"] = tool_checks(platforms_of(values))
    return result


COMMANDS = {
    "ios": (["flutter", "build", "ipa", "--release", "--build-name", "{version}", "--build-number", "{build}"],
            "build/ios/ipa/*.ipa"),
    "android": (["flutter", "build", "appbundle", "--release", "--build-name", "{version}", "--build-number", "{build}"],
                "build/app/outputs/bundle/release/app-release.aab"),
}


def files(values):
    """The profile and release records this draft would register. Nothing here is written to the workspace."""
    missing = blockers(values)
    if missing:
        raise ValueError("先に答える項目があります。" + "、".join(missing))
    app = slug(values["name"])
    method = values["framework"]
    targets = {}
    for platform in platforms_of(values):
        target = {"bundle": values["bundle"], "build_method": method}
        if method == "flutter" and platform in COMMANDS:
            target["build_command"] = COMMANDS[platform][0]
        if platform == "android":
            target["store_id"] = values["bundle"]
        targets[platform] = target
    profile = {"id": app, "name": values["name"], "repo": values["repo"], "targets": targets}
    releases = {}
    for platform in targets:
        base = {"app": app, "platform": platform, "version": values["version"], "build": values["build"]}
        if method == "flutter" and platform in COMMANDS:
            base["artifact_pattern"] = str(Path(values["repo"]) / COMMANDS[platform][1])
        releases[f"release-{platform}-production.json"] = {**base, "track": "production"}
        if platform == "android" and values.get("play_account") != "organization":
            releases["release-android-closed.json"] = {**base, "track": "closed"}
    return app, profile, releases


# Store-side IDs that only exist after the person has created the app record in the store.
# None of them is a secret. Keys, tokens and passwords are never accepted here.
HEX64 = re.compile(r"(?:[A-Fa-f0-9]{2}:?){31}[A-Fa-f0-9]{2}\Z")
UUID = re.compile(r"[A-Fa-f0-9]{8}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{4}-[A-Fa-f0-9]{12}\Z")
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
STORE_IDS = {
    "apple": {
        "store_id": (re.compile(r"[0-9]{5,15}\Z"), "アプリのApple ID（数字）",
                     "App Store Connectで本人がアプリを作成した後、そのアプリの情報画面で確認します。画面の表示名は変わることがあります。"),
        "team_id": (re.compile(r"[A-Z0-9]{10}\Z"), "配布チームID（10桁の英数字）",
                    "Apple Developerのアカウント情報（Membership）で確認します。"),
        "provider": (TOKEN, "配信プロバイダ名", "Transporterで入稿する場合の配信プロバイダ。管理画面だけで進める場合は不要です。"),
        "issuer_id": (UUID, "APIキーのIssuer ID", "App Store ConnectでAPIキーを発行する画面に表示されます。キー本体ではありません。"),
        "transporter_key_id": (re.compile(r"[A-Z0-9]{10}\Z"), "APIキーのキーID（10桁）",
                               "APIキーの一覧に表示されるキーIDです。キー本体（.p8）は入力しません。"),
    },
    "android": {
        "play_console_developer_id": (re.compile(r"[0-9]{1,24}\Z"), "Play Consoleの開発者ID（数字）",
                                      "Play Consoleでアプリを開いたときのURL /console/.../developers/<開発者ID>/app/<アプリID> の数字です。"),
        "play_console_app_id": (re.compile(r"[0-9]{1,24}\Z"), "Play ConsoleのアプリID（数字）",
                                "同じURLの app/ の後ろの数字です。"),
        "signer_sha256": (HEX64, "アップロード証明書のSHA-256（64桁の16進数）",
                          "Play Consoleのアプリの署名の画面に表示される公開情報です。キーストアやパスワードではありません。"),
        "bundletool": (None, "bundletool の JAR の場所（絶対パス）", "本人が取得したJARのパス。ファイルの中身は読み込みません。"),
        "provider": (TOKEN, "Play Consoleのアカウント名の識別子", "プロファイル内で使う半角の識別子（例 my-play-account）。"),
        "auth_env": (re.compile(r"[A-Z_][A-Z0-9_]{0,63}\Z"), "認証情報を渡す環境変数の名前",
                     "サービスアカウントJSONの場所を入れる環境変数の「名前」だけを登録します。値やJSONは入力しません。"),
    },
}


def family(platform):
    return "android" if platform == "android" else "apple"


def id_guide(profile):
    """What is still missing per platform, with where the person finds it. Only names and places, no values."""
    result = {}
    for platform, target in profile["targets"].items():
        fields = STORE_IDS[family(platform)]
        result[platform] = {
            "set": sorted(key for key in fields if target.get(key)),
            "missing": [{"key": key, "title": title, "where": where}
                        for key, (_, title, where) in fields.items() if not target.get(key)
                        and not (platform == "android" and key == "store_id")],
        }
    return result


def apply_ids(profile, values):
    """The profile with the given store IDs filled in. An ID that is already set is never changed here."""
    if not isinstance(values, dict) or not values or values.keys() - profile["targets"].keys():
        raise ValueError("プロファイルにある対象ストア（ios・android・macos）ごとに値を指定してください。")
    updated = json.loads(json.dumps(profile))
    for platform, given in values.items():
        fields = STORE_IDS[family(platform)]
        if not isinstance(given, dict) or not given or given.keys() - fields.keys():
            raise ValueError(f"{platform}に登録できる項目は {', '.join(fields)} です。")
        target = updated["targets"][platform]
        for key, value in given.items():
            if not isinstance(value, str) or len(value) > 400 or any(not c.isprintable() for c in value):
                raise ValueError("値の形式を確認してください。")
            value = value.strip()
            pattern = fields[key][0]
            if key == "bundletool":
                path = Path(value).expanduser()
                if not path.is_absolute() or path.suffix != ".jar" or not path.is_file():
                    raise ValueError("bundletool は存在するJARの絶対パスで指定してください。")
                value = str(path)
            elif not pattern.match(value):
                raise ValueError(f"{fields[key][1]}の形式を確認してください。")
            if target.get(key) and target[key] != value:
                raise ValueError(f"{key} はすでに登録されています。変更する場合は設定ファイルを直して register と release をやり直してください。")
            target[key] = value
    for target in updated["targets"].values():
        if target["platform"] == "android" and not target.get("store_id"):
            target["store_id"] = target["bundle"]
    return updated
