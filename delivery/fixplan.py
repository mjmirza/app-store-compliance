"""Read-only fix proposals for the guard findings that came up on every first Flutter delivery.

Nothing here edits a file. Each proposal names the file, why the guard complains, and the exact change to review.
Values that are a legal or account decision are marked for the owner and never filled in."""
from pathlib import Path
import re
import subprocess

MINIFY = re.compile(r"(isMinifyEnabled|minifyEnabled)[\s=]+true")
POLICY = re.compile(r"privacyPolicy|privacy-policy")
IGNORED = ("key.properties", "*.jks", "*.keystore")
SECRET_FILES = re.compile(r"(^|/)(key\.properties|[^/]+\.(jks|keystore|p8|p12))$")


def read(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def proposal(code, state, file, why, change="", owner=False):
    return {"code": code, "state": state, "file": file, "why": why, "change": change,
            "owner_decision": owner, "applied": False}


def tracked_secrets(repo):
    try:
        listed = subprocess.run(["git", "-C", str(repo), "ls-files"], capture_output=True, text=True, timeout=20, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return [line for line in listed.splitlines() if SECRET_FILES.search(line)]


def ignored_patterns(repo):
    seen = set()
    for path in (repo / ".gitignore", repo / "android" / ".gitignore"):
        for line in (read(path) or "").splitlines():
            seen.add(line.strip().lstrip("/"))
    return seen


def proposals(repo):
    repo = Path(repo)
    result = []
    plist = repo / "ios" / "Runner" / "Info.plist"
    text = read(plist)
    if text is None:
        result.append(proposal("APPLE-EXPORT-COMPLIANCE-MISSING", "not_checked", "ios/Runner/Info.plist",
                               "Info.plist が見つかりません。iOSを対象にしない場合は不要です。"))
    elif "ITSAppUsesNonExemptEncryption" in text:
        result.append(proposal("APPLE-EXPORT-COMPLIANCE-MISSING", "ok", "ios/Runner/Info.plist", "暗号化の申告キーは設定済みです。"))
    else:
        result.append(proposal(
            "APPLE-EXPORT-COMPLIANCE-MISSING", "needed", "ios/Runner/Info.plist",
            "未設定のままだとビルドが Missing Compliance で止まり、審査に進みません。",
            "<key>ITSAppUsesNonExemptEncryption</key>\n<false/>", owner=True))
        result[-1]["why"] += " false は「標準のHTTPS以外の独自暗号を使わない」場合の答えです。使うかどうかは本人が判断してください。"
    gradle = [path for name in ("build.gradle", "build.gradle.kts") if (path := repo / "android" / "app" / name).is_file()]
    if not gradle:
        result.append(proposal("ANDROID-R8-OPTIMIZATION-MISSING", "not_checked", "android/app/build.gradle(.kts)",
                               "アプリのGradle設定が見つかりません。Androidを対象にしない場合は不要です。"))
    elif any(MINIFY.search(read(path) or "") for path in gradle):
        result.append(proposal("ANDROID-R8-OPTIMIZATION-MISSING", "ok", gradle[0].relative_to(repo).as_posix(), "R8は有効です。"))
    else:
        kotlin = gradle[0].suffix == ".kts"
        change = ("release {\n    isMinifyEnabled = true\n    isShrinkResources = true\n}" if kotlin else
                  "release {\n    minifyEnabled true\n    shrinkResources true\n}")
        result.append(proposal("ANDROID-R8-OPTIMIZATION-MISSING", "needed", gradle[0].relative_to(repo).as_posix(),
                               "releaseビルドでR8が無効です。有効にすると実行時に壊れるコードが出ることがあるため、実機で起動と主要操作を確認してください。", change))
    sources = [read(path) or "" for path in (repo / "lib").rglob("*.dart")] if (repo / "lib").is_dir() else None
    if sources is None:
        result.append(proposal("GOOGLE-MISSING-PRIVACY-POLICY", "not_checked", "lib/", "lib/ が見つかりません。"))
    elif any(POLICY.search(source) for source in sources):
        result.append(proposal("GOOGLE-MISSING-PRIVACY-POLICY", "ok", "lib/", "アプリ内にプライバシーポリシーの参照があります。"))
    else:
        result.append(proposal(
            "GOOGLE-MISSING-PRIVACY-POLICY", "needed", "lib/",
            "アプリ内にプライバシーポリシーへの導線が見つかりません。ストアの掲載とアプリ内の両方に必要です。",
            "設定または情報画面に「プライバシーポリシー」の行を置き、公開済みのポリシーURLを url_launcher で開く。"
            "URLは公開後に本人が確定し、定数名は privacyPolicyUrl にする。", owner=True))
    secrets = tracked_secrets(repo)
    ignored = ignored_patterns(repo)
    missing = [pattern for pattern in IGNORED if pattern not in ignored]
    if secrets:
        result.append(proposal("SIGNING-SECRET-TRACKED", "needed", ", ".join(secrets),
                               "署名鍵または認証鍵がGitで追跡されています。履歴に残るため、リポジトリを公開・共有する前に本人が対処してください。",
                               "git rm --cached <ファイル>（中身は表示しません）。すでに共有済みなら鍵の再発行も検討してください。", owner=True))
    if missing:
        result.append(proposal("SIGNING-SECRET-NOT-IGNORED", "needed", "android/.gitignore",
                               "署名鍵の置き場が .gitignore に入っていません。誤ってコミットしないよう先に除外します。",
                               "\n".join(missing)))
    elif secrets is not None:
        result.append(proposal("SIGNING-SECRET-NOT-IGNORED", "ok", "android/.gitignore", "署名鍵の除外は設定済みです。"))
    result.append(proposal("GOOGLE-TARGET-API", "not_checked", "android/app/build.gradle(.kts)",
                           "FlutterのtargetSdkはソースから読めません。署名済みAABを作ると、Launch TowerがAABの値を照合します（API 36未満は拒否）。"))
    return result
