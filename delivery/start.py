"""First-run guide: the questions asked before an app is registered, kept as a resumable draft.

The draft holds only choices and local names. URLs, contact addresses and credentials are never asked for or kept here."""
import json
from pathlib import Path
import re

from intake import PENDING, question
from leadtimes import lead_times
from preflight import tool_checks

DRAFT_ID = "start:draft"
PLATFORMS = ("ios", "android", "macos")
BUNDLE = re.compile(r"[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)+\Z")
SECRET_LIKE = re.compile(r"[@]|https?:|\+\d|\d{2,}[- ]\d{2,}[- ]\d{3,}")
YES_NO = (("yes", "はい"), ("no", "いいえ"))
METHODS = (("flutter", "Flutter"), ("xcode", "Xcode（ネイティブiOS/macOS）"), ("gradle", "Gradle（ネイティブAndroid）"),
           ("ci", "CIが署名済み成果物を作る"))
PLACES = (("github_pages", "GitHub Pages（公開リポジトリが必要）"), ("own_domain", "自分のドメイン"), ("other", "その他"))
IRREVERSIBLE = ("Bundle ID / パッケージ名は、ストアにアプリを作った後は変更できません。"
                "先に決めた名前が公開後もずっと残ります。")

ROUNDS = (
    ("platforms", "対象とアプリ", (
        question("platforms", "対象ストア（複数可）", "ios, android, macos をカンマ区切りで", group="start"),
        question("app_source", "使うアプリ", "既存のアプリか、テスト用の新規か",
                 (("existing", "既存のアプリ"), ("new", "テスト用に新規"))),
        question("name", "アプリ名", "例　Simple Timer（連絡先やURLは入力しない）", group="start"))),
    ("identity", "題材と識別子", (
        question("framework", "題材・フレームワーク", "ビルド方式を選びます", METHODS),
        question("repo", "アプリのフォルダ", "この端末にあるアプリのソースの場所（絶対パス）", group="start"),
        question("bundle", "Bundle ID / パッケージ名", "例　com.example.timer。後から変更できません", group="start"))),
    ("release", "識別子の確認と最初の版", (
        question("bundle_confirm", "上のBundle ID / パッケージ名で確定しますか", IRREVERSIBLE, YES_NO),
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


def clean(key, value):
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
        if not BUNDLE.fullmatch(value) or len(value) > 155:
            raise ValueError("Bundle ID / パッケージ名は com.example.app のようにドットで区切ってください。")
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
    for key, value in answers.items():
        values[key] = clean(key, value)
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
    return [FIELDS[key]["title"] for key in REQUIRED if values.get(key, PENDING) == PENDING
            or key == "bundle_confirm" and values.get(key) != "yes"]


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


def your_tasks(values):
    """Work only the person can do on a store screen or account page, and what StoreGate does instead."""
    tasks = []
    platforms = platforms_of(values)
    if {"ios", "macos"} & set(platforms):
        if values.get("apple_account") == "none":
            tasks.append("Apple Developer Program に本人が加入する（公式画面。審査や本人確認の日数は未確認）")
        tasks.append("App Store Connect でアプリのレコードを本人が作成する（Bundle ID は後から変更不可）。APIキーを使う場合も本人が発行する")
    if "android" in platforms:
        if values.get("play_account") == "none":
            tasks.append("Play Console の開発者アカウントを本人が作成する（個人か組織かは作成時に決まる）")
        tasks.append("Play Console でアプリを本人が作成し、アプリIDと開発者IDを控える")
        if values.get("play_account") in ("personal", None, PENDING):
            tasks.append("個人アカウントの場合は、12人のテスターを集めてクローズドテストを開始する（待機表示を参照）")
    if values.get("public_ready") != "yes":
        tasks.append("サポートページとプライバシーポリシーを公開する（URLは掲載原稿に書く。ここには入力しない）")
    return tasks


def notes(values, number):
    result = []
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
    result = {"answers": values, "waits": waits(values), "your_tasks": your_tasks(values),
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
