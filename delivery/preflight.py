"""Local release preparation checks and an optional read-only store probe."""
import json
import os
import plistlib
from pathlib import Path
import re
import shutil
import subprocess
import sys
from xml.parsers.expat import ExpatError

import apple_signing
import appleauth
import envnames
from builds import BUILD_FREE_BYTES, disk_for, memory_problem, run, running_build_problem, temporary_path
from intake import DEVICE_KEYS
from jdk import resolve_jdk

_REVIEW_CONTACT_ENV_KEYS = (
    "LAUNCHTOWER_REVIEW_CONTACT_FIRST_NAME",
    "LAUNCHTOWER_REVIEW_CONTACT_LAST_NAME",
    "LAUNCHTOWER_REVIEW_CONTACT_PHONE",
    "LAUNCHTOWER_REVIEW_CONTACT_EMAIL",
)


def __getattr__(name):
    if name in ("Apple", "Google", "StoreError", "REVIEW_CONTACT_ENV"):
        import stores
        for attr in ("Apple", "Google", "StoreError", "REVIEW_CONTACT_ENV"):
            globals()[attr] = getattr(stores, attr)
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def row(name, title, state, message):
    return {"name": name, "title": title, "state": state, "message": message}


# 道具の場所を指す環境変数の名前。出力先や設定・キャッシュの置き場所（XDG_CONFIG_HOME、GRADLE_USER_HOME など）は、
# 無ければ作られるので含めない。
TOOL_VARIABLE = re.compile(r"(?:\w+_)?(?:BIN|JAR|SDK|SDK_ROOT)|(?:JAVA|ANDROID|ANDROID_NDK|FLUTTER)_HOME"
                           r"|FLUTTER_ROOT|DEVELOPER_DIR|BUNDLETOOL")
INTERPRETERS = {"bash", "sh", "zsh", "python", "python3"}
TOOL_NEXT = ("道具を用意し直すか、プロファイルの build_command・preflight・java_home・bundletool の場所を直してください。"
             "SDKなどのダウンロードを伴う用意は、あなたの承認を得てから行います。Launch Towerは自動で取得しません。")


def command_paths(argv):
    """(label, value, kind) for the tools a registered command names. kind: program, script, tool (folder or file),
    or name (looked up on PATH). Placeholders and anything not clearly a tool are left out."""
    found = []
    assignment = re.compile(r"([A-Za-z_]\w*)=(.*)", re.S)
    program = None
    for index, value in enumerate(argv):
        if match := assignment.fullmatch(value):
            if TOOL_VARIABLE.fullmatch(match[1]) and os.path.isabs(match[2]):
                found.append((match[1], match[2], "tool"))
        elif value == "-jar" and index + 1 < len(argv):
            found.append(("-jar", argv[index + 1], "tool"))
        elif program is None and not value.startswith("-") and os.path.basename(value) != "env":
            program = index
    if program is None:
        return found
    name = argv[program]
    rest = argv[program + 1:]
    if "/" in name:
        found.append(("コマンド", name, "program"))
    elif not any(value.startswith("PATH=") for value in argv):
        found.append(("コマンド", name, "name"))
    if os.path.basename(name) == "op" and "--" in rest:
        return found + command_paths(rest[rest.index("--") + 1:])
    if os.path.basename(name) in INTERPRETERS and rest and not rest[0].startswith("-"):
        if "/" in rest[0] or rest[0].endswith((".sh", ".py")):
            found.append(("スクリプト", rest[0], "script"))
    return found


def missing_path(label, value, kind, repo, search):
    """One sentence about a tool that is not there, or None. Only what the file system shows is said."""
    if kind == "name":
        return None if value in ("java", "jarsigner", "keytool") or shutil.which(value, path=search) else \
            f"{label} の {value} が PATH に見つかりません。"
    path = Path(value)
    path = path if path.is_absolute() else Path(repo) / path
    if kind == "program" and path.is_file() and not os.access(path, os.X_OK):
        return f"{label} の {path} に実行権限がありません。"
    if path.exists():
        return None
    if path.parts[:2] == ("/", "Volumes") and len(path.parts) > 2 and not Path(*path.parts[:3]).is_mount():
        return f"{label} が指す {path} がありません。ボリューム {Path(*path.parts[:3])} が接続されていません。"
    message = f"{label} が指す {path} がありません。"
    if path.is_relative_to(repo):
        try:
            if run(["git", "check-ignore", "-q", "--", str(path)], repo).returncode == 0:
                message += "（Gitの管理対象外の場所なので、掃除やクローンし直しで消えます。）"
        except (OSError, subprocess.TimeoutExpired):
            pass
    return message


def build_tool_problems(target, repo):
    """Tools the registered build names that are not on this machine. Nothing is run except git check-ignore."""
    if target.get("build_method") == "ci":
        return []
    android = target.get("platform") == "android"
    named = [("java_home", target["java_home"], "tool")] if android and target.get("java_home") else []
    if android and target.get("bundletool"):
        named.append(("bundletool", target["bundletool"], "tool"))
    for key in ("preflight", "build_command"):
        if target.get(key):
            named += command_paths([value for value in target[key] if "{" not in value])
    search = os.environ.get("PATH", os.defpath)
    problems = (missing_path(*item, repo, search) for item in named)
    return list(dict.fromkeys(message for message in problems if message))


def build_readiness(target, release, repo, *, tools=True, host=True):
    """Rows about what would stop a local build right now. Empty when no local build is needed."""
    artifact = release.get("artifact")
    if target.get("build_method") == "ci" or artifact and Path(artifact).exists():
        return []
    rows = []
    if tools and (problems := build_tool_problems(target, repo)):
        rows.append({**row("build_tools", "ビルドの道具", "blocked",
                           "\n".join(problems) + "\n待っても直りません。次の一手: " + TOOL_NEXT),
                     "scope": "build_host", "owner": "owner", "resume_when": "道具を用意するか場所を直して再実行する。"})
    for problem in (memory_problem, running_build_problem) if host else ():
        try:
            stopped = problem()
        except (OSError, subprocess.TimeoutExpired):
            continue
        if stopped:
            name, title = (("build_memory", "メモリプレッシャー") if stopped.info["code"].startswith("memory")
                           else ("build_running", "実行中のビルド"))
            rows.append({**row(name, title, "blocked" if stopped.info["wait"] == "wait" else "not_checked", str(stopped)),
                         "scope": "build_host", "resume_when": stopped.info["next"]})
    return rows


def build_inputs(target, release, repo):
    method = target["build_method"]
    fields = []
    if not (release.get("artifact") or release.get("artifact_pattern")):
        fields.append("署名済み成果物の受け取り先（artifact または artifact_pattern）")
    if method == "flutter" and not target.get("build_command"):
        fields.append("承認済みのFlutterビルド手順（build_command）")
    wrapper = Path(repo) / "gradlew"
    if method == "gradle" and (not wrapper.is_file() or not os.access(wrapper, os.X_OK)):
        fields.append("実行できるGradle Wrapper（gradlew）")
    if method == "xcode":
        descriptions = {"project": "Xcodeプロジェクト", "scheme": "共有スキーム", "archive": "Archive出力先",
                        "export_options": "ExportOptions.plist", "export_path": "書き出し先"}
        fields.extend(title for key, title in descriptions.items() if not target.get(key))
        if target.get("project") and not Path(target["project"]).is_dir():
            fields.append("存在するXcodeプロジェクト")
        if target.get("workspace") and not Path(target["workspace"]).is_dir():
            fields.append("存在するXcodeワークスペース")
        if target.get("export_options"):
            try:
                options = plistlib.loads(Path(target["export_options"]).read_bytes())
                if not isinstance(options, dict):
                    raise ValueError()
                if options.get("teamID") and target.get("team_id") and options["teamID"] != target["team_id"]:
                    fields.append("ExportOptions.plistと配布チームの一致")
                if (target["platform"] == "ios" and options.get("signingStyle") == "manual"
                        and not options.get("provisioningProfiles", {}).get(target["bundle"])):
                    fields.append("対象Bundle ID用の配布プロビジョニングプロファイル")
            except (OSError, ValueError, TypeError, AttributeError, plistlib.InvalidFileException, ExpatError):
                fields.append("読み取れるExportOptions.plist")
        if not shutil.which("xcodebuild"):
            fields.append("実行できるxcodebuild")
    if problems := build_tool_problems(target, repo):
        fields.extend([*problems, TOOL_NEXT])
    if fields:
        return row("build_inputs", "ビルドと成果物", "blocked", "確認する項目\n" + "\n".join(fields))
    message = "CIの署名済み成果物を受け取る設定です。" if method == "ci" else "ビルド入力と成果物の受け取り先を確認しました。"
    return row("build_inputs", "ビルドと成果物", "pass", message)


def signing_inputs(target):
    if target["platform"] == "android":
        fingerprint = target.get("signer_sha256") or ""
        errors = []
        if not re.fullmatch(r"[A-Fa-f0-9]{64}", fingerprint.replace(":", "")):
            errors.append("Play Consoleのアップロード証明書のSHA-256を指定してください（signer_sha256）。")
        if not target.get("bundletool") or not Path(target["bundletool"]).is_file():
            errors.append("ローカルのbundletool JARを指定してください（bundletool）。")
        if errors:
            return row("signing_inputs", "アップロード署名", "blocked", "\n".join(errors))
        return row("signing_inputs", "アップロード署名", "pass",
                   "公開証明書の指紋とbundletoolを設定済み。AABの署名と指紋の一致は成果物で照合します。")
    if not target.get("team_id"):
        return row("signing_inputs", "配布署名", "blocked", "Appleの配布チームを指定してください（team_id）。")
    return row("signing_inputs", "配布署名", "pass",
               "配布チームを設定済み。配布証明書と対象アプリのプロファイルを確認し、署名は成果物で照合します。")


def local_checks(target, release, repo):
    android = target["platform"] == "android"
    store_id = target.get("store_id") or ""
    has_app = store_id == target["bundle"] if android else bool(re.fullmatch(r"[0-9]+", store_id))
    if has_app and (target.get("provider") or not android):
        registration = row("registration", "ストアのアプリ登録", "pending",
                           "管理画面で対象アプリを確認するか、APIで読み取り照会してください。")
    else:
        action = ("Play Consoleで対象アプリIDとアカウントを確認してください。" if android else
                  "App Store Connectで対象Bundle IDのアプリレコードを確認し、アプリIDを登録してください。")
        registration = row("registration", "ストアのアプリ登録", "blocked", action)
    checks = [registration, build_inputs(target, release, repo), signing_inputs(target)]
    if android:
        try:
            jdk = resolve_jdk(target)
            result = row("jdk", "AndroidのJDK", "pass",
                         f"{jdk.home}\nJava {jdk.version} · {jdk.architecture} · 選択元 {jdk.source}")
            if jdk.fallback:
                result["message"] += "\n" + jdk.fallback
        except ValueError as exc:
            result = row("jdk", "AndroidのJDK", "blocked", str(exc))
        checks.append(result)
    return checks


PLAY_KEY_ADVICE = (" Play Developer APIを使う場合は、Play Consoleで本人がサービスアカウントを招待し、権限を対象アプリと必要な操作に絞ってください。"
                   "鍵のJSONは1Passwordに置き、auth_env に登録した名前の環境変数へ `op run` で中身を渡します（ファイルの場所でも受け付けます）。"
                   "鍵は定期的に入れ替え、JSONの中身はチャットやリポジトリに貼らないでください。")


def auth_checks(target, release):
    reference = target.get("auth_env")
    supplied = os.environ.get(reference, "").strip() if reference else ""
    authentication = row("authentication", "ストアAPIの認証参照", "pending",
                         "既存の管理画面で確認できます。APIを使う場合は auth_env を設定してください。")
    authentication["outcome"] = "reference_missing"
    if reference:
        authentication.update(outcome="credential_unavailable", message=
                              "認証参照は設定済みです。案件用認証ランナーを使うか、既存の管理画面で照合してください。")
        if supplied and not supplied.startswith("op://"):
            authentication.update(outcome="credential_present", message=
                                  "実行環境に認証情報があります。対象アプリを照会して読み取り権限を確認してください。")
            if release["platform"] == "android":
                from stores import play_credential_kind  # read only here: a plain call never loads the store clients
                kind, problem = play_credential_kind(supplied)
                if kind == "invalid":
                    authentication.update(state="blocked", outcome="unreadable", message=problem + PLAY_KEY_ADVICE)
                elif kind == "service_account":
                    authentication["message"] = (
                        "サービスアカウントJSONの形を確かめました（中身は表示しません）。Launch Towerが実行のたびにアクセストークンを作り、"
                        "メモリだけで使います（鍵はディスクに書かず、記録もしません）。対象アプリを照会して権限を確認してください。")
    elif release["platform"] == "android":
        authentication["message"] += PLAY_KEY_ADVICE
    if release["platform"] != "android" and authentication["outcome"] != "credential_present":
        if appleauth.env_credentials():
            authentication.update(outcome="credential_present", message=
                                  "環境変数にApp Store ConnectのAPIキーがあります。Launch Towerがメモリ上でトークンを発行します"
                                  "(鍵はディスクに書かず、外部へ送らず、記録もしません)。対象アプリを照会して読み取り権限を確認してください。")
        elif target.get("issuer_id") and appleauth.find_key(target.get("transporter_key_id")):
            authentication.update(outcome="credential_present", message=
                                  "App Store ConnectのAPIキーが見つかりました。Launch Towerが実行のたびにトークンを発行します"
                                  "(鍵は外部へ送らず、記録もしません)。対象アプリを照会して読み取り権限を確認してください。")
        else:
            authentication["message"] += (
                f" {appleauth.KEY_ID_ENV}・{appleauth.ISSUER_ENV}・{appleauth.KEY_CONTENT_ENV} を環境変数で渡す"
                f"(例 op run)か、APIキー(AuthKey_<キーID>.p8)を {appleauth.KEY_PATH_ENV} で指定すると、認証ランナーなしで実行できます。")
    result = [authentication]
    if release["platform"] != "android":
        transporter = all(target.get(key) for key in ("provider", "issuer_id", "transporter_key_id"))
        result.append({**row("transporter", "Transporterの参照", "pending",
                             "API入稿用の参照は設定済みです。初回利用許諾・サインインは公式画面で確認してください。"
                             if transporter else "API入稿用の参照が不足しています。Transporterの利用許諾、サインインと配信プロバイダを確認してください。"),
                       "outcome": "reference_present" if transporter else "reference_missing"})
        if release["track"] == "production":
            present = sum(bool(envnames.get(key).strip()) for key in _REVIEW_CONTACT_ENV_KEYS)
            result.append({**row("review_contact", "案件専用の審査連絡先", "pending",
                                 f"既存の案件専用 .env 等から渡された設定は {present}/4 項目です。公式画面で保存結果を照合してください。"),
                           "outcome": "reference_present" if present == 4 else "credential_unavailable"})
    return result


def build_outputs(target, release):
    outputs = [(title, target[key]) for key, title in (("archive", "Xcode Archive出力先"), ("export_path", "Xcode書き出し先"))
               if target.get(key)]
    path = release.get("artifact_pattern") or release.get("artifact")
    if path:
        folder = Path(path).parent
        for parent in reversed((folder, *folder.parents)):
            if any(char in parent.name for char in "*?["):
                folder = parent.parent
                break
        outputs.append(("成果物の出力先", folder))
    return outputs


def capacity_checks(workspace, repo, target, release):
    local_build = target["build_method"] != "ci"
    areas = [("案件の保存先", workspace, 256 * 1024**2, "workspace_write"),
             ("一時領域", temporary_path(), BUILD_FREE_BYTES if local_build else 256 * 1024**2,
              "build" if local_build else "temporary_write")]
    if local_build:
        areas += [("ソースの作業領域", repo, BUILD_FREE_BYTES, "build"),
                  *((title, path, BUILD_FREE_BYTES, "build") for title, path in build_outputs(target, release))]
    checks = []
    for number, (title, path, minimum, scope) in enumerate(areas):
        try:
            folder, free = disk_for(path)
            state = "pass" if free >= minimum else "blocked"
            message = f"{path}（測定先 {folder}）\n空き {free / 1024**3:.2f} GiB"
            if state == "blocked":
                message += f"。空き容量を {minimum / 1024**3:g} GiB 以上にするか、出力先を変更してください。"
        except (OSError, RuntimeError):
            state = "not_checked"
            message = f"{path} の空き容量を取得できません。パス・マウント・アクセス権を確認して再照会してください。"
        checks.append({**row(f"capacity_{number}", title, state, message), "scope": scope})
    return checks


def device_inventory(target):
    platform = target["platform"]
    if platform == "macos":
        local = sys.platform == "darwin"
        return {**row("connected_devices", "接続端末", "pass" if local else "not_checked",
                      "このMacで操作を確認できます。署名済み成果物や別のMacでの動作は別途照合してください。"
                      if local else "Macで事前確認を開き直し、対象版で操作を確認してください。"),
                "outcome": "connected" if local else "unconfirmed"}
    android = platform == "android"
    argv = ["xcrun", "devicectl", "list", "devices", "--timeout", "5", "--json-output", "-"]
    try:
        # Query an already running local adb server so opening a case does not start one.
        if android:
            from adb_inventory import connected_devices
            connected, unreadable, virtual = connected_devices()
        else:
            result = run(argv, timeout=7)
            if result.returncode:
                raise ValueError()
            entries = json.loads(result.stdout)["result"]["devices"]
            if not isinstance(entries, list):
                raise ValueError()
            states = [item.get("connectionProperties", {}).get("tunnelState") for item in entries]
            connected = states.count("connected")
            unreadable = sum(state not in ("connected", "disconnected") for state in states)
            virtual = 0
    except (KeyError, TypeError, ValueError, AttributeError, OSError, subprocess.TimeoutExpired):
        return {**row("connected_devices", "接続端末", "not_checked",
                      "端末を照会できません。端末ツール、デバッグ許可、接続を確認してから再照会してください。"),
                "outcome": "unconfirmed"}
    if connected:
        state, outcome = "pass", "connected"
        message = f"照会できる実機 {connected} 台。対象版のインストールと操作は端末ごとに照合してください。"
    elif unreadable:
        state, outcome = "blocked", "unreadable"
        message = "接続先を検出しました。端末を解除し、信頼またはデバッグを許可してから再照会してください。"
    else:
        state, outcome = "pending", "disconnected"
        message = "読み取れる実機は現在接続されていません。実機で確認する場合は接続してください。"
    if unreadable:
        message += f" 読み取り不可の端末 {unreadable} 台。"
    if virtual:
        message += f" 接続中のエミュレータ {virtual} 台。"
    message += " シミュレータ・エミュレータでは画面と基本操作を確認できます。ストアからの入手と実機固有の操作は実機で確認します。"
    return {**row("connected_devices", "接続端末", state, message), "outcome": outcome}


def device_choices(report):
    rows = []
    for field in report["fields"]:
        if field["key"] not in DEVICE_KEYS:
            continue
        outcome = field["value"] or "unconfirmed"
        text = {"available": "使える実機あり。接続またはテスターの端末結果を照合してください。",
                "none": "端末なし。別の実機を確保するまで、その機種の実機QAは待機。画面・基本操作はシミュレータで確認できます。",
                "simulator": "シミュレータのみ。画面・基本操作を確認し、ストアからの入手と実機固有の操作は実機の確保後に確認します。",
                "na": "今回の端末計画では該当なし。登録済みの必須QAは引き続き確認します。"}
        rows.append({**row(field["key"], field["title"], "pending",
                           text.get(outcome, "使える実機は未確認です。開始時の確認リストで記録してください。")),
                     "outcome": outcome})
    return rows


def probe_store(target, release):
    mod = sys.modules[__name__]
    store_error = mod.StoreError
    source = "play_api" if target["platform"] == "android" else "app_store_connect_api"
    observations = {}
    try:
        if target["platform"] == "android":
            remote = mod.Google(target).status(release)
            message = "Play APIで対象アプリIDとトラックを照会できました。"
        else:
            adapter = mod.Apple(target)
            remote = adapter.status(release)
            try:
                territories = adapter.configured_territories()
                observations["apple_territories"] = territories if isinstance(territories, list) else "unknown"
            except (KeyError, TypeError, ValueError, AttributeError, OSError, subprocess.TimeoutExpired):
                observations["apple_territories"] = "unknown"
            if remote["state"] == "registration_required":
                return {**row("store_probe", "APIの読み取り結果", "pending",
                           "App Store ConnectのアプリとBundle IDを確認しました。対象版のレコードを管理画面で確認してください。"),
                        "source": source, "outcome": "version_missing", "remote": remote, **observations}
            message = "App Store Connectのアプリ、Bundle ID、対象版を照会できました。"
        return {**row("store_probe", "APIの読み取り結果", "pass", message), "outcome": "verified",
                "source": source, "remote": remote, **observations}
    except store_error as exc:
        messages = {
            401: "認証を確認できません。認証ランナーで認証を更新してください。",
            403: "対象アプリの読み取り権限、契約やアカウント状態を管理画面で確認してください。",
            404: "対象ID・版・トラックと、アプリを参照できるアカウントかを管理画面で確認してください。",
        }
        outcome = {401: "sign_in_required", 403: "access_required", 404: "target_unconfirmed"}.get(exc.status, "unconfirmed")
        return {**row("store_probe", "APIの読み取り結果", "blocked", messages.get(exc.status, str(exc))),
                "outcome": outcome, "source": source}
    except (KeyError, TypeError, ValueError, AttributeError, OSError, subprocess.TimeoutExpired):
        return {**row("store_probe", "APIの読み取り結果", "blocked", "ストア応答を確認できません。公式画面で対象を照合してください。"),
                "source": source, "outcome": "unconfirmed"}


def tool_row(name, title, state, message, *, found=None, next_step=""):
    """A doctor row: found says whether the tool is there, next_step what the person does when it is not."""
    result = row("tool_" + name, title, state, message)
    result.update(found=found, next=next_step)
    return result


def run_quiet(argv, timeout=10):
    """Exit status of a read-only query; its output is never kept, so a token cannot leak into a report."""
    try:
        return subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=timeout, check=False).returncode
    except (OSError, subprocess.TimeoutExpired):
        return None


def android_sdk_home():
    for name in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        value = os.environ.get(name, "").strip()
        if value and Path(value).expanduser().is_dir():
            return Path(value).expanduser()
    for path in (Path.home() / "Library/Android/sdk", Path.home() / "Android/Sdk"):
        if path.is_dir():
            return path


def tool_checks(platforms, target=None, targets=None, repo=None):
    """Read-only diagnosis of the tools and credentials a delivery needs on THIS machine.
    Nothing is installed, started or written. Secret values are only tested for presence, never read into a row."""
    platforms = set(platforms)
    mac = sys.platform == "darwin"
    targets = targets or {}
    target = target or {}
    where = "Mac" if mac else "Linux（クラウド環境などMacではない場所）" if sys.platform.startswith("linux") else sys.platform
    checks = [tool_row("where", "この診断を実行した場所", "pass", where, found=True)]
    methods = {item.get("build_method") for item in (*targets.values(), target) if item}
    if "flutter" in methods or not methods:
        path = shutil.which("flutter")
        checks.append(tool_row(
            "flutter", "Flutter", "pass" if path else "blocked" if "flutter" in methods else "pending",
            path or "flutterコマンドが見つかりません。", found=bool(path),
            next_step="" if path else "公式手順でFlutter SDKを入れ、PATHに追加してください（例 git clone -b stable https://github.com/flutter/flutter.git。初回は数分かかります）。Launch Towerは自動で入れません。"))
    if platforms & {"ios", "macos"}:
        path = shutil.which("xcodebuild") if mac else None
        if path:
            checks.append(tool_row("xcode", "Xcode", "pass", path, found=True))
        elif mac:
            checks.append(tool_row("xcode", "Xcode", "blocked", "xcodebuildが見つかりません。", found=False,
                                   next_step="App StoreからXcodeを入れ、一度起動して使用許諾に同意してください。"))
        else:
            checks.append(tool_row("xcode", "Xcode", "blocked", "このマシンはMacではないため、iOS/macOSのビルドと署名はできません。",
                                   found=False, next_step="Macを接続してください（Claude Codeの「Macを接続」、またはMacで直接実行）。"))
        for item in apple_signing.checks(platforms, target.get("team_id"), ask_apple=False):
            ready = item["state"] == "ok"
            checks.append(tool_row(item["name"] + "_certificate", item["title"], "pass" if ready else "blocked" if item["state"] == "missing" else "pending",
                                   "このMacにあります。" if ready else
                                   ("このMacにありません。" if item["state"] == "missing" else "このMacの証明書を読み取れません。") + item["what"],
                                   found=ready, next_step="" if ready else item["next"]))
        credentials = bool(appleauth.env_credentials() or appleauth.find_key(target.get("transporter_key_id")))
        checks.append(tool_row(
            "apple_key", "App Store Connect APIキー", "pass" if credentials else "pending",
            "キーまたは環境変数を検出しました（中身は読みません）。" if credentials else "APIキーは見つかりません。管理画面だけで進める場合は不要です。",
            found=credentials, next_step="" if credentials else
            f"App Store Connectで本人がAPIキーを発行し、AuthKey_<キーID>.p8 を {appleauth.KEY_PATH_ENV} で指定してください。鍵はチャットやリポジトリに貼らないでください。"))
    if "android" in platforms:
        try:
            jdk = resolve_jdk(target)
            checks.append(tool_row("jdk", "JDK", "pass", f"Java {jdk.version}（{jdk.home}）", found=True))
        except ValueError as exc:
            checks.append(tool_row("jdk", "JDK", "blocked", str(exc), found=False,
                                   next_step="JDK 17以上を入れ、JAVA_HOME か java_home で指定してください。"))
        sdk = android_sdk_home()
        checks.append(tool_row(
            "android_sdk", "Android SDK", "pass" if sdk else "blocked", str(sdk) if sdk else "Android SDKが見つかりません。",
            found=bool(sdk), next_step="" if sdk else "Android Studioまたはcommand-line toolsで入れ、ANDROID_HOME を設定してください。"))
        bundletool = target.get("bundletool")
        found = bool(bundletool and Path(bundletool).is_file()) or bool(shutil.which("bundletool"))
        checks.append(tool_row("bundletool", "bundletool", "pass" if found else "blocked",
                               "見つかりました。" if found else "bundletoolが見つかりません。", found=found,
                               next_step="" if found else "bundletoolのJARを取得し、プロファイルの bundletool に指定してください。"))
        reference = target.get("auth_env")
        value = os.environ.get(reference, "").strip() if reference else ""
        supplied = bool(value and not value.startswith("op://"))
        from stores import play_credential_kind
        kind, problem = play_credential_kind(value) if supplied else ("", "")
        checks.append(tool_row(
            "play_credential", "Google Playの認証参照", "blocked" if kind == "invalid" else "pass" if supplied else "pending",
            problem if kind == "invalid" else
            "サービスアカウントJSONの形を確かめました（中身は表示しません）。" if kind == "service_account" else
            "認証参照の環境変数があります（中身は読みません）。" if supplied else "認証参照がありません。管理画面だけで進める場合は不要です。",
            found=supplied and kind != "invalid", next_step="" if supplied and kind != "invalid" else PLAY_KEY_ADVICE.strip()))
    if repo and target.get("build_method") not in (None, "ci"):
        problems = build_tool_problems(target, repo)
        checks.append(tool_row(
            "build_paths", "登録したビルドの道具", "blocked" if problems else "pass",
            "\n".join(problems) if problems else "登録したビルドコマンドが指す道具がそろっています。",
            found=not problems, next_step=TOOL_NEXT if problems else ""))
    github = shutil.which("gh")
    if not github:
        checks.append(tool_row("gh", "GitHub CLI（gh）", "pending", "ghが見つかりません。ソースの受け渡しやサポートページ公開に使います。",
                               found=False, next_step="GitHub CLIを入れて gh auth login を本人が実行してください。"))
    else:
        # `gh auth status` asks GitHub, so doctor reads only whether a sign-in file or a token variable exists (never
        # its contents). The network check is `pages-connect --check`.
        config = Path(os.environ.get("GH_CONFIG_DIR") or Path.home() / ".config" / "gh")
        hint = (config / "hosts.yml").is_file() or bool(os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"))
        checks.append(tool_row(
            "gh", "GitHub CLI（gh）", "pass" if hint else "pending",
            ("サインインの手がかり（設定ファイルかトークンの環境変数）があります。ネットワークには出ていないので、実際の状態は "
             "`pages-connect --check` で確かめます。" if hint else
             "サインインの手がかりが見つかりません（キーチェーンに保存されている場合もあります）。"),
            found=True, next_step="" if hint else "本人が gh auth login を実行してください。状態は `pages-connect --check` で確かめられます。"))
    return checks
