"""What a local release build needs, read from the app folder. Read-only, no network, no build tool is run.

Only what the project's own files settle is filled in. Anything that could be read two ways is returned in `open` with
what to decide, never guessed. Signing files and their contents are not read; of the certificates, only the names of the
valid signing identities are."""
from pathlib import Path
import plistlib
import re
import subprocess
import xml.etree.ElementTree as ElementTree
from xml.parsers.expat import ExpatError

import repo_hints
import xcproj
from repo_hints import read

APP_TYPE = "com.apple.product-type.application"
APPLIED = re.compile(r"(?m)^(?!\s*//)(?=.*(?:com\.android\.application|android\.application\b))(?!.*apply\s*\(?\s*false).*$")
FLAVORS = re.compile(r"(?m)^\s*(?:productFlavors|flavorDimensions)\b")
TASK = re.compile(r"(:[A-Za-z0-9_.:-]+)?:?bundle([A-Z][A-Za-z0-9]*)\Z")
TEAM = re.compile(r"[A-Z0-9]{10}\Z")
STORE_METHODS = ("app-store-connect", "app-store")
# What a person or an agent may settle by hand, per kind of target.
BY_HAND = {"android": ("gradle_task",), "apple": ("project", "workspace", "scheme", "export_options")}
# The same for every app of one developer account, so a new app takes them from the registered ones when those agree.
SHARED = {"android": ("bundletool", "provider", "auth_env"), "apple": ("provider", "auth_env", "issuer_id", "transporter_key_id")}
HOMEBREW = ("/opt/homebrew/opt/bundletool/libexec", "/usr/local/opt/bundletool/libexec")


TOKENS = re.compile(r'/\*.*?\*/|//[^\n]*|"((?:[^"\\]|\\.)*)"|([{}()=;,])|([^\s{}()=;,"]+)', re.S)


def objects(text):
    """{id: object} of a project.pbxproj, which is an old-style property list. Empty when it cannot be read."""
    tokens = [(match[2] or "", match[1] if match[1] is not None else match[3] or "") for match in TOKENS.finditer(text)
              if not match[0].startswith(("/*", "//"))]
    position = 0

    def take():
        nonlocal position
        position += 1
        return tokens[position - 1]

    def value():
        mark, word = take()
        if mark == "{":
            result = {}
            while tokens[position][0] != "}":
                key = take()[1]
                take()  # =
                result[key] = value()
                take()  # ;
            take()
            return result
        if mark == "(":
            result = []
            while tokens[position][0] != ")":
                result.append(value())
                if tokens[position][0] == ",":
                    take()
            take()
            return result
        return word

    try:
        found = value()
    except (IndexError, RecursionError):
        return {}
    rows = found.get("objects") if isinstance(found, dict) else None
    return {key: row for key, row in rows.items() if isinstance(row, dict)} if isinstance(rows, dict) else {}


def release_settings(rows, owner):
    """The build settings of the Release configuration that a target or the project names."""
    for key in rows.get(owner.get("buildConfigurationList"), {}).get("buildConfigurations", []):
        if rows.get(key, {}).get("name") == "Release":
            return rows[key].get("buildSettings", {})
    return {}


def schemes(project, target_name):
    """The shared schemes that archive this target, or None when the project shares none at all. xcodebuild then makes
    one per target by itself, with the target's name (checked with Xcode's `-list` on 2026-12-16)."""
    files = sorted((project / "xcshareddata/xcschemes").glob("*.xcscheme"))
    if not files:
        return None
    found = []
    for path in files:
        try:
            entries = ElementTree.fromstring(read(path)).iter("BuildActionEntry")
            names = {reference.get("BlueprintName") for entry in entries if entry.get("buildForArchiving") == "YES"
                     for reference in entry.iter("BuildableReference")}
        except ElementTree.ParseError:
            continue
        if target_name in names:
            found.append(path.stem)
    return [target_name] if target_name in found else found


def export_options(tree, team):
    """The one ExportOptions.plist in the folder that exports for the store, if there is exactly one."""
    found = []
    for folder in (tree.base, *tree.folders):
        for path in sorted(folder.glob("*ExportOptions*.plist")):
            if path.is_symlink():
                continue
            try:
                options = plistlib.loads(path.read_bytes())
            except (OSError, ValueError, ExpatError, plistlib.InvalidFileException):
                continue
            if isinstance(options, dict) and options.get("method") in STORE_METHODS and options.get("teamID", team) == team:
                found.append(path)
    return found[0] if len(found) == 1 else None


def distribution_team():
    """The one team this Mac can sign a store build for, or None. Only the public names of the identities are listed."""
    try:
        listed = subprocess.run(["security", "find-identity", "-v", "-p", "codesigning"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    teams = set(re.findall(r'"(?:Apple|iPhone) Distribution: [^"\n]*\(([A-Z0-9]{10})\)"', listed.stdout))
    return teams.pop() if len(teams) == 1 else None


def fallback_team(others):
    """(team, where it was read) when the project names none: the registered Apple apps when they agree, then this Mac."""
    found = {item["team_id"]: name for name, item in others if item["platform"] != "android" and item.get("team_id")}
    if found:
        return (next(iter(found)), f"登録済みの「{next(iter(found.values()))}」と同じ") if len(found) == 1 else None
    team = distribution_team()
    return (team, "このMacにある配布用証明書（Apple Distribution）のチーム") if team else None


def names_team(repo):
    """Whether the project says which team signs it. When it does not, the archive is told on the command line."""
    tree = repo_hints.Folder(repo)
    configs = [path for folder in (tree.base, *tree.folders) for path in folder.glob("*.xcconfig")]
    return any(re.search(r'(?m)^\s*"?DEVELOPMENT_TEAM(?:\[[^\]]*\])?"?\s*=\s*"?[A-Z0-9$]', read(path))
               for path in (*tree.named(*xcproj.PROJECT_FILES), *configs))


def apple(repo, target, outputs, others=()):
    tree = repo_hints.Folder(repo)
    values, evidence, undecided, written = {}, {}, {}, {}
    candidates = []
    for path in tree.named(*xcproj.PROJECT_FILES):
        if path.parent.suffix != ".xcodeproj" or path.parent.name == "Pods.xcodeproj":
            continue
        rows = objects(read(path))
        shared_settings = next((release_settings(rows, row) for row in rows.values() if row.get("isa") == "PBXProject"), {})
        for row in rows.values():
            if row.get("isa") == "PBXNativeTarget" and row.get("productType") == APP_TYPE:
                candidates.append((path.parent, row.get("name", ""), {**shared_settings, **release_settings(rows, row)}))
    # An Xcode folder for the other platform (Flutter's ios/ and macos/) has the same bundle ID.
    sdk = "macosx" if target["platform"] == "macos" else "iphoneos"
    candidates = [item for item in candidates
                  if sdk in f"{item[2].get('SDKROOT', '')} {item[2].get('SUPPORTED_PLATFORMS', '')}"]
    named = ([item for item in candidates if item[2].get("PRODUCT_BUNDLE_IDENTIFIER") == target["bundle"]]
             or [item for item in candidates if item[1] == target.get("scheme")])
    chosen = named if len(named) == 1 else candidates if len(candidates) == 1 else []

    def put(key, value, source):
        values[key], evidence[key] = value, source

    if target["build_method"] == "xcode":
        put("archive", str(outputs / "App.xcarchive"), "Launch Towerの保存先")
        put("export_path", str(outputs / "export"), "Launch Towerの保存先")
    if not chosen:
        names = "、".join(f"{project.name} の {name}" for project, name, _ in candidates) or "見つかりません"
        if target["build_method"] == "xcode":
            undecided["scheme"] = f"Xcodeのアプリのターゲットを1つに決められません（{names}）。project、scheme、export_options を指定してください。"
        return values, evidence, undecided, written
    project, name, settings = chosen[0]
    where = tree.at(project)
    team = settings.get("DEVELOPMENT_TEAM", "")
    if TEAM.match(team):
        put("team_id", team, f"{where} の DEVELOPMENT_TEAM")
    else:
        team = target.get("team_id", "")
        if not team and (known := fallback_team(others)):
            team = known[0]
            put("team_id", *known)
        undecided["team_id"] = "配布チームをプロジェクトから読み取れません。store-ids で team_id を登録してから、もう一度実行してください。"
    if target["build_method"] != "xcode":
        return values, evidence, undecided, written
    put("project", str(project), where)
    workspaces = sorted(project.parent.glob("*.xcworkspace"))
    if len(workspaces) == 1:
        put("workspace", str(workspaces[0]), tree.at(workspaces[0]))
    elif workspaces:
        undecided["workspace"] = "xcworkspace が複数あります。ビルドに使うものを workspace に指定してください。"
    found = schemes(project, name)
    if found is None:
        put("scheme", name, f"{where} のターゲット名（共有スキームなし）")
    elif len(found) == 1:
        put("scheme", found[0], f"{where} の共有スキーム")
    else:
        undecided["scheme"] = (f"ターゲット {name} をArchiveする共有スキームを1つに決められません（{'、'.join(found) or 'なし'}）。"
                               "scheme を指定してください。")
    if options := export_options(tree, team):
        put("export_options", str(options), tree.at(options))
    elif settings.get("CODE_SIGN_STYLE") == "Manual":
        undecided["export_options"] = ("手動署名のプロジェクトです。配布用プロファイルの名前を書いた ExportOptions.plist を用意し、"
                                       "export_options に指定してください。")
    elif team:
        path = outputs / "ExportOptions.plist"
        put("export_options", str(path), "自動署名のストア用設定をLaunch Towerが作成")
        # The build number is the registered one, so Xcode must not raise it while exporting.
        written[path] = plistlib.dumps({"method": "app-store-connect", "destination": "export", "signingStyle": "automatic",
                                        "teamID": team, "manageAppVersionAndBuildNumber": False})
    return values, evidence, undecided, written


def android(repo, target):
    if target["build_method"] != "gradle":
        return {}, {}, {}, {}
    tree = repo_hints.Folder(repo)
    modules = {}
    for path in tree.named("build.gradle", "build.gradle.kts"):
        text = read(path)
        if path.parent != tree.base and APPLIED.search(text):
            modules[path] = text
    named = [path for path, text in modules.items() if target["bundle"] in repo_hints.APPLICATION_ID.findall(text)]
    chosen = named if len(named) == 1 else list(modules) if len(modules) == 1 else []
    undecided = {} if (tree.base / "gradlew").is_file() else {
        "gradlew": "アプリのフォルダの直下に gradlew がありません。Gradle Wrapperのあるフォルダを登録するか、ビルド方法を見直してください。"}
    if not chosen:
        undecided["gradle_task"] = "アプリのGradleモジュールを1つに決められません。gradle_task を指定してください（例 :app:bundleRelease）。"
        return {}, {}, undecided, {}
    path = chosen[0]
    module = ":" + ":".join(path.parent.relative_to(tree.base).parts)
    if FLAVORS.search(modules[path]):
        undecided["gradle_task"] = (f"{tree.at(path)} に製品の種類（productFlavors）があります。ストアに出すものを gradle_task に"
                                    f"指定してください（例 {module}:bundle<種類>Release）。")
        return {}, {}, undecided, {}
    return {"gradle_task": f"{module}:bundleRelease"}, {"gradle_task": tree.at(path)}, undecided, {}


def artifact_pattern(repo, target):
    """Where the registered build leaves the signed file, or None when that is not settled."""
    method = target["build_method"]
    if method == "xcode" and target.get("export_path"):
        return str(Path(target["export_path"]) / ("*.pkg" if target["platform"] == "macos" else "*.ipa"))
    match = TASK.match(target.get("gradle_task", "")) if method == "gradle" else None
    if not match:
        return None
    variant = match[2][0].lower() + match[2][1:]
    return str(Path(repo).joinpath(*filter(None, (match[1] or "").split(":")), "build/outputs/bundle", variant, "*.aab"))


def shared(target, others):
    """Account values and tools on which the registered apps of the same store agree. `others` is [(app name, target)]."""
    kind = "android" if target["platform"] == "android" else "apple"
    values, evidence = {}, {}
    for key in SHARED[kind]:
        found = {item[key]: name for name, item in others
                 if (item["platform"] == "android") == (kind == "android") and item.get(key)}
        if len(found) == 1:
            values[key], name = next(iter(found.items()))
            evidence[key] = f"登録済みの「{name}」と同じ"
    if kind == "android" and not Path(values.get("bundletool", "")).is_file():
        values.pop("bundletool", None)
        jars = [path for folder in HOMEBREW for path in sorted(Path(folder).glob("bundletool*.jar"))]
        if jars:
            values["bundletool"], evidence["bundletool"] = str(jars[0]), "Homebrewのbundletool"
    return values, evidence


def derive(repo, target, outputs, others=(), *, account=False):
    """{"values", "evidence", "open", "files"} for one target. `files` are to be written before the values are saved.
    A value already on the target is left as it is. `account` also takes the account's own values from the other apps."""
    if target["build_method"] == "ci" or not Path(repo).is_dir():
        return {"values": {}, "evidence": {}, "open": [], "files": {}}
    on_android = target["platform"] == "android"
    values, evidence, undecided, written = android(repo, target) if on_android else apple(repo, target, Path(outputs), others)
    common, sources = shared(target, others)
    for key, value in common.items():
        if account or key == "bundletool":
            values[key], evidence[key] = value, sources[key]
    if on_android:
        undecided["bundletool"] = "bundletool のJARが見つかりません。取得してよいかを本人に確かめ、場所を store-ids で登録してください。"
        undecided["signer_sha256"] = (
            "アップロード証明書のSHA-256が未登録です。Play Consoleのアプリの署名の画面で確かめます。初めての公開でまだ表示されない場合は、"
            "アプリの手順で署名したAABを `build-settings <アプリID> --certificate-of <AAB>` で読み、本人が自分の鍵だと確かめてから "
            "store-ids で登録してください。")
    fresh = {key: value for key, value in values.items() if not target.get(key)}
    settled = {**target, **fresh}
    return {"values": fresh, "evidence": {key: evidence[key] for key in fresh},
            "open": [text for key, text in undecided.items() if not settled.get(key)],
            "files": {path: data for path, data in written.items() if fresh.get("export_options") == str(path)}}
