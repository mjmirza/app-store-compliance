"""Read-only fix proposals for the guard findings that came up on every first delivery, for Flutter and for a plain Xcode project.

Nothing here edits a file. Each proposal names the file, why the guard complains, and the exact change to review.
Values that are a legal or account decision are marked for the owner and never filled in."""
import os
from pathlib import Path
import re
import subprocess

import repo_hints
import suggest
import xcproj

MINIFY = re.compile(r"(isMinifyEnabled|minifyEnabled)[\s=]+true")
POLICY = re.compile(r"[Pp]rivacy[_ -]?[Pp]olicy|PRIVACY_POLICY|https?://[^\"' )<>]*privacy|プライバシーポリシー")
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


def tracked(repo, secrets=None):
    if secrets is None:
        secrets = tracked_secrets(repo)
    if not secrets:
        return []
    return [proposal("SIGNING-SECRET-TRACKED", "needed", ", ".join(secrets),
                     "署名鍵または認証鍵がGitで追跡されています。履歴に残るため、リポジトリを公開・共有する前に本人が対処してください。",
                     "git rm --cached <ファイル>（中身は表示しません）。すでに共有済みなら鍵の再発行も検討してください。", owner=True)]


NATIVE_SOURCES = {".swift", ".m", ".mm", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".html", ".storyboard", ".xib"}
PLIST_FILE = re.compile(r'(?m)^\s*INFOPLIST_FILE\s*=\s*"?([^";]+)"?\s*;')
GENERATED = re.compile(r'(?m)^\s*GENERATE_INFOPLIST_FILE\s*=\s*"?YES"?\s*;')
COLLECTED = "NSPrivacyCollectedDataTypes"


def native_files(repo):
    """Source and privacy manifest files of an Xcode project, without tests, dependencies and other checkouts."""
    for folder, folders, names in os.walk(repo):
        folders[:] = sorted(name for name in folders if not suggest.skipped(name))
        for name in sorted(names):
            path = Path(folder) / name
            if path.suffix in NATIVE_SOURCES | {".xcprivacy"} and not path.is_symlink():
                yield path


def encryption_key(repo, tree):
    """Where an Xcode project says it, read for every configuration of the app's own targets."""
    settings = repo_hints.app_settings(tree)
    silent, plists = [], []
    for block, place in settings:
        if repo_hints.EXEMPT.search(block):
            continue
        named = PLIST_FILE.search(block)
        # The path is relative to the folder that holds the .xcodeproj.
        plist = (repo / place).parent.parent / named[1].strip() if named else None
        if plist and "ITSAppUsesNonExemptEncryption" in (read(plist) or ""):
            continue
        silent.append(place)
        if plist and not GENERATED.search(block):
            plists.append(Path(os.path.relpath(plist, repo)).as_posix())
    files = list(dict.fromkeys(place for _, place in settings))
    if not settings:
        return proposal("APPLE-EXPORT-COMPLIANCE-MISSING", "not_checked", ", ".join(tree.at(path) for path in tree.named(*xcproj.PROJECT_FILES)),
                        "アプリ本体のターゲットを1つに決められませんでした。Xcodeで本体のターゲットを確かめてください。")
    if not silent:
        return proposal("APPLE-EXPORT-COMPLIANCE-MISSING", "ok", ", ".join(files), "暗号化の申告キーは設定済みです。")
    if plists:
        file, change = ", ".join(dict.fromkeys(plists)), "<key>ITSAppUsesNonExemptEncryption</key>\n<false/>"
    else:
        file = ", ".join(dict.fromkeys(silent))
        change = ('"INFOPLIST_KEY_ITSAppUsesNonExemptEncryption": "NO",' if file.endswith(".xcproj") else
                  "INFOPLIST_KEY_ITSAppUsesNonExemptEncryption = NO;")
    return proposal("APPLE-EXPORT-COMPLIANCE-MISSING", "needed", file,
                    "未設定のままだとビルドが Missing Compliance で止まり、審査に進みません。アプリ本体のターゲットの、すべての構成とプラットフォームに入れます。"
                    " NO（false）は「標準のHTTPS以外の独自暗号を使わない」場合の答えです。使うかどうかは本人が判断してください。", change, owner=True)


def native(repo, tree):
    """Proposals for an Xcode project that is not a Flutter app."""
    result = [encryption_key(repo, tree)]
    policy = manifest = declared = None
    for path in native_files(repo):
        text = read(path) or ""
        if path.suffix == ".xcprivacy":
            manifest = manifest or path
            declared = declared or (path if COLLECTED in text else None)
        elif not policy and POLICY.search(text):
            policy = path
    if policy:
        result.append(proposal("APPLE-5.1.1-MISSING-PRIVACY-POLICY", "ok", tree.at(policy), "アプリ内にプライバシーポリシーの参照があります。"))
    else:
        result.append(proposal(
            "APPLE-5.1.1-MISSING-PRIVACY-POLICY", "needed", "",
            "アプリ内にプライバシーポリシーへの導線が見つかりません。Appleは掲載欄のURLに加えて、アプリの中からも開けることを求めます。",
            "設定または情報画面に「プライバシーポリシー」のボタンを置き、公開済みのポリシーURLを開く。URLは本人が確定する。", owner=True))
    if declared:
        result.append(proposal("APPLE-PRIVACY-NUTRITION-LABELS", "ok", tree.at(declared), "集めるデータの宣言があります。App Store Connectの申告と同じか確かめてください。"))
    else:
        result.append(proposal(
            "APPLE-PRIVACY-NUTRITION-LABELS", "needed", tree.at(manifest) if manifest else "PrivacyInfo.xcprivacy",
            "集めるデータの宣言が、プライバシーマニフェストに見つかりません。App Store Connectのプライバシー申告とそろえます。"
            "何も集めないなら空の配列です。集めるかどうかは本人が判断してください。"
            + ("" if manifest else "ファイルを新しく作り、アプリ本体のターゲットのリソースに加えます。"),
            f"<key>{COLLECTED}</key>\n<array/>", owner=True))
    return result


def proposals(repo):
    repo = Path(repo)
    result = []
    tree = repo_hints.Folder(repo)
    xcode = not (repo / "pubspec.yaml").is_file() and not (repo / "ios" / "Runner").is_dir() and bool(tree.named(*xcproj.PROJECT_FILES))
    if xcode:
        result = native(repo, tree)
        if not (repo / "android").is_dir():
            return [*result, *tracked(repo)]
    plist = repo / "ios" / "Runner" / "Info.plist"
    text = read(plist)
    if xcode:
        pass
    elif text is None:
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
            "アプリ内にプライバシーポリシーへの導線が見つかりません。Googleはアプリの中にもリンクか本文を求めるため、掲載欄のURLだけでは直りません。追加したらビルドを作り直して、新しいリリースを上げる必要があります。",
            "設定または情報画面に「プライバシーポリシー」の行を置き、公開済みのポリシーURLを url_launcher で開く。"
            "URLは公開後に本人が確定し、定数名は privacyPolicyUrl にする。", owner=True))
    secrets = tracked_secrets(repo)
    ignored = ignored_patterns(repo)
    missing = [pattern for pattern in IGNORED if pattern not in ignored]
    result += tracked(repo, secrets)
    if missing:
        result.append(proposal("SIGNING-SECRET-NOT-IGNORED", "needed", "android/.gitignore",
                               "署名鍵の置き場が .gitignore に入っていません。誤ってコミットしないよう先に除外します。",
                               "\n".join(missing)))
    elif secrets is not None:
        result.append(proposal("SIGNING-SECRET-NOT-IGNORED", "ok", "android/.gitignore", "署名鍵の除外は設定済みです。"))
    result.append(proposal("GOOGLE-TARGET-API", "not_checked", "android/app/build.gradle(.kts)",
                           "FlutterのtargetSdkはソースから読めません。署名済みAABを作ると、Launch TowerがAABの値を照合します（API 36未満は拒否）。"))
    return result
