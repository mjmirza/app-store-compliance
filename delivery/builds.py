"""Run registered local build commands and inspect their actual output."""
import fcntl
import hashlib
import os
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple, Optional

import build_settings
from jdk import resolve_jdk


class Artifact(NamedTuple):
    bundle: str
    version: str
    build: str
    sdk: str
    sha256: str
    manifests: dict
    jdk: Optional[dict] = None


ROOT = Path(__file__).resolve().parents[1]
ANDROID_NS = "{http://schemas.android.com/apk/res/android}"


def run(argv, cwd=None, timeout=120, env=None, merge=False):
    """merge=True keeps stderr in stdout in the order written. A timeout carries what was printed until then."""
    with subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT if merge else subprocess.PIPE,
                          env=env, start_new_session=True) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            if isinstance(exc, subprocess.TimeoutExpired):
                try:
                    exc.output, exc.stderr = process.communicate(timeout=5)
                except (subprocess.TimeoutExpired, OSError, ValueError):
                    pass
            process.wait()
            raise
        return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)


_DIGEST_CACHE = {}
_DIGEST_CACHE_LIMIT = 2048


def digest(path, *, cached=True):
    key = None
    if cached:
        try:
            info = path.stat()
            key = (str(path), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            hit = _DIGEST_CACHE.get(key)
            if hit is not None:
                return hit
        except OSError:
            key = None
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    value = result.hexdigest()
    if key is not None:
        if len(_DIGEST_CACHE) >= _DIGEST_CACHE_LIMIT:
            _DIGEST_CACHE.clear()
        _DIGEST_CACHE[key] = value
    return value


def tree_digest(path):
    result = hashlib.sha256()
    for item in sorted(path.rglob("*")):
        name = item.relative_to(path).as_posix()
        if item.is_symlink():
            value = os.readlink(item)
        elif item.is_file():
            value = digest(item)
        else:
            continue
        result.update(repr((name, value)).encode())
    return result.hexdigest()


def git_source(repo):
    tree = run(["git", "rev-parse", "HEAD^{tree}"], repo)
    changes = run(["git", "--no-optional-locks", "status", "--porcelain=v1", "-z",
                   "--no-renames", "--untracked-files=all"], repo)
    if tree.returncode or changes.returncode:
        raise ValueError("Git管理下のソースを確認してください。")
    result = hashlib.sha256(tree.stdout)
    for entry in sorted(set(changes.stdout.split(b"\0")) - {b""}):
        path = repo / os.fsdecode(entry[3:])
        if path.is_symlink():
            value = os.readlink(path)
        elif path.is_file():
            value = digest(path)
        elif path.is_dir():
            value = tree_digest(path)
        else:
            value = "missing"
        result.update(repr((entry, value)).encode())
    return result.hexdigest()


# 申告（App Privacy、Data safety、年齢、輸出コンプライアンスなど）が変わりうるファイル：権限、用途説明、
# エンタイトルメント、Privacy Manifest、依存ライブラリの宣言とロックファイル、SDKの設定。人が確定した申告は、
# これらが変わったときだけ失効させる。README、コード、未追跡のメモが変わっても失効させない。
DECLARATION_NAMES = frozenset({
    "project.pbxproj", "project.xcproj", "Package.swift", "Package.resolved", "Podfile", "Podfile.lock", "Cartfile", "Cartfile.resolved",
    "InfoPlist.strings", "InfoPlist.xcstrings", "AndroidManifest.xml", "libs.versions.toml", "google-services.json",
    "pubspec.yaml", "pubspec.lock",
    "package.json", "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb",
    "app.json", "app.config.js", "app.config.ts", "config.xml",
})
DECLARATION_SUFFIXES = (".plist", ".entitlements", ".xcprivacy", ".xcconfig", ".gradle", ".gradle.kts", ".lockfile")
# ビルドで作られるフォルダと、依存の中身。依存の版はロックファイルで見る。
DECLARATION_SKIPPED = frozenset({"Pods", "build", ".build", "node_modules", ".dart_tool", ".symlinks", "DerivedData",
                                 "Carthage", ".gradle", "ephemeral"})
# project.pbxproj のうち、コードや画像のファイルを足し引きしただけの行。ビルド設定（INFOPLIST_KEY_*）、
# エンタイトルメント、パッケージ、フレームワーク、Privacy Manifestの行は残す。
PBXPROJ_FILE_LINE = re.compile(
    r"\s*\w+ /\* [^/*\n]+\.(?:swift|m|mm|h|hpp|c|cc|cpp|metal|storyboard|xib|xcassets|strings|stringsdict|xcstrings"
    r"|png|jpg|jpeg|heic|gif|svg|pdf|ttf|otf|mp3|m4a|wav|caf|mp4|mov|md|txt)(?: in \w+)? \*/"
    r"(?:,| = \{isa = PBX(?:BuildFile|FileReference); [^\n]*\};)\s*")


def declaration_file(name):
    parts = Path(name).parts
    if not parts or DECLARATION_SKIPPED & set(parts[:-1]):
        return False
    base = parts[-1]
    return (base in DECLARATION_NAMES or base.endswith(DECLARATION_SUFFIXES) or base.startswith("capacitor.config.")
            # Androidの res/xml（network_security_config など）。
            or len(parts) >= 3 and parts[-3] == "res" and re.fullmatch(r"xml(?:-[\w-]+)?", parts[-2]) is not None
            and base.endswith(".xml"))


def declaration_source(repo):
    """A digest of the files a store declaration can depend on (declaration_file), committed or not, untracked included.
    Ignored files are left out, as git_source leaves them out."""
    listed = run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], repo)
    if listed.returncode:
        raise ValueError("Git管理下のソースを確認してください。")
    result = hashlib.sha256()
    for name in sorted({os.fsdecode(entry) for entry in listed.stdout.split(b"\0") if entry}):
        if not declaration_file(name):
            continue
        path = Path(repo) / name
        if path.is_symlink():
            value = os.readlink(path)
        elif path.is_file() and path.name == "project.pbxproj":
            text = path.read_text(encoding="utf-8", errors="replace")
            kept = "\n".join(line for line in text.splitlines() if not PBXPROJ_FILE_LINE.fullmatch(line))
            value = hashlib.sha256(kept.encode()).hexdigest()
        elif path.is_file():
            value = digest(path)
        elif path.exists():
            continue
        else:
            value = "missing"
        result.update(repr((name, value)).encode())
    return result.hexdigest()


WAITING = {
    "wait": "待てば直ることがあります。",
    "decision": "待っても直りません。人の判断か作業が必要です。",
    "unknown": "待てば直るかは分かりません。",
}


class BuildStopped(ValueError):
    """A build that did not start or did not finish, said so a person can act: cause, whether waiting helps,
    the next step, the end of the output and where the log is."""

    def __init__(self, code, cause, next_step, *, wait="unknown", details=(), excerpt=(), log=None):
        lines = [f"原因: {cause}", WAITING[wait], f"次の一手: {next_step}", *details]
        if excerpt:
            lines += ["出力の末尾:", *("  " + row for row in excerpt)]
        if log:
            lines.append(f"ログ: {log}")
        super().__init__("\n".join(lines))
        self.info = {"code": code, "cause": cause, "wait": wait, "next": next_step,
                     **({"excerpt": list(excerpt)} if excerpt else {}), **({"log": str(log)} if log else {})}


@contextmanager
def lock(path, busy=None):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise busy or ValueError("同じ操作が実行中です。状態を再表示してください。") from None
        yield
    finally:
        os.close(fd)


BUILD_FREE_BYTES = 10 * 1024**3


def temporary_path():
    return Path(os.environ.get("TMPDIR") or tempfile.gettempdir())


def disk_for(path):
    path = Path(path)
    if path.parts[:2] == ("/", "Volumes") and len(path.parts) >= 3:
        volume = Path(*path.parts[:3])
        if not volume.is_mount():
            raise FileNotFoundError(volume)
    for folder in (path, *path.parents):
        try:
            return folder, shutil.disk_usage(folder).free
        except (FileNotFoundError, NotADirectoryError):
            continue
    raise FileNotFoundError(path)


BUILD_PROCESSES = re.compile(
    rb"(?:^|/)(xcodebuild|swift-frontend|swift-build|ninja)(?:\s|$)|(GradleWrapperMain)|(flutter_tools\.snapshot).*\bbuild\b")
PRESSURE_LEVELS = {b"2": "注意", b"4": "危険"}
KEEP_OTHERS = "他のプロセスは止めません。"


def busiest_processes(count=5):
    """The names using the most resident memory, for reading only. Arguments are never read."""
    try:
        listed = run(["ps", "-axo", "rss=,comm="])
    except (OSError, subprocess.TimeoutExpired):
        return []
    totals = {}
    for line in listed.stdout.decode(errors="replace").splitlines() if not listed.returncode else ():
        size, _, name = line.strip().partition(" ")
        if size.isdigit() and name.strip():
            name = os.path.basename(name.strip())
            totals[name] = totals.get(name, 0) + int(size)
    return sorted(totals.items(), key=lambda item: -item[1])[:count]


def memory_problem():
    """Why a build should not start because of memory, or None."""
    if not (shutil.which("sysctl") and os.uname().sysname == "Darwin"):
        return None
    pressure = run(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"])
    level = pressure.stdout.strip()
    if not pressure.returncode and level == b"1":
        return None
    if pressure.returncode or level not in PRESSURE_LEVELS:
        return BuildStopped("memory_unknown", "Macのメモリプレッシャーを読み取れません（不明）。ビルドは始めていません。",
                            "アクティビティモニタのメモリで状態を確認してから、再実行してください。")
    busiest = busiest_processes()
    return BuildStopped(
        "memory_pressure",
        f"Macのメモリプレッシャーが「{PRESSURE_LEVELS[level]}」（レベル{level.decode()}）です。ビルドは始めていません。",
        "重い作業の終了を待ってから再実行してください。" + KEEP_OTHERS, wait="wait",
        details=(["参考: メモリを多く使っている順（判断の材料です）",
                  *(f"  {name} {size / 1024**2:.1f} GiB" for name, size in busiest)] if busiest else ()))


def running_build_problem():
    """Why a build should not start because another one is running, or None."""
    processes = run(["ps", "-axo", "comm=,args="])
    if processes.returncode:
        return BuildStopped("builds_unknown", "実行中のビルドを確認できませんでした（不明）。ビルドは始めていません。",
                            "他のビルドが動いていないことを確認してから、再実行してください。")
    names = {"GradleWrapperMain": "Gradle", "flutter_tools.snapshot": "Flutter"}
    found = set()
    for line in processes.stdout.splitlines():
        match = None if b"GradleDaemon" in line else BUILD_PROCESSES.search(line)
        if match:
            text = next(group for group in match.groups() if group).decode()
            found.add(names.get(text, text))
    if not found:
        return None
    return BuildStopped("build_running", f"別の実行中のビルドがあります（{'、'.join(sorted(found))}）。ビルドは始めていません。",
                        "そのビルドが終わってから再実行してください。" + KEEP_OTHERS, wait="wait")


def wait_for_host(seconds, step=15, waiting=None):
    """Wait while another build runs or memory is short, up to `seconds`. Nothing is stopped and nothing is decided here:
    `build_host` checks again and says why when it is still busy. `waiting` is called once, when there is a wait."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        stopped = memory_problem() or running_build_problem()
        if stopped is None or stopped.info["wait"] != "wait":
            return
        if waiting:
            waiting()
            waiting = None
        time.sleep(min(step, max(0, end - time.monotonic())))


@contextmanager
def build_host(repo, outputs=()):
    scratch = temporary_path()
    if disk_for(scratch)[1] < BUILD_FREE_BYTES:
        raise ValueError("ビルド用の一時ディレクトリがあるボリュームの空き容量が10 GiBを下回っています。")
    path = scratch / f"storegate-build-{os.getuid()}.lock"
    busy = BuildStopped("build_running", "Launch Towerの別のビルドが実行中です。ビルドは始めていません。",
                        "そのビルドが終わってから再実行してください。", wait="wait")
    with lock(path, busy):
        if disk_for(repo)[1] < BUILD_FREE_BYTES:
            raise ValueError("ビルド先の空き容量が10 GiBを下回っています。")
        for title, output in outputs:
            if disk_for(output)[1] < BUILD_FREE_BYTES:
                raise ValueError(f"{title}の空き容量が10 GiBを下回っています。出力先を確認してください。")
        for problem in (memory_problem, running_build_problem):
            if stopped := problem():
                raise stopped
        yield


def checked(argv, cwd=None, timeout=120):
    result = run(argv, cwd, timeout)
    if result.returncode:
        raise ValueError(f"{Path(argv[0]).name} が終了コード {result.returncode} を返しました。")
    return result.stdout + result.stderr


def build_commands(profile, target):
    repo = Path(profile["repo"])
    kind = target["build_method"]
    if kind == "flutter":
        if not target.get("build_command"):
            raise ValueError("アプリで承認済みのFlutterビルド手順を登録してください。")
        return [target["build_command"]]
    if kind == "xcode":
        team = target.get("team_id")
        signing = [f"DEVELOPMENT_TEAM={team}"] if team and repo.is_dir() and not build_settings.names_team(repo) else []
        return [
            ["xcodebuild", *(["-workspace", target["workspace"]] if target.get("workspace") else ["-project", target["project"]]),
             "-scheme", target["scheme"],
             "-configuration", "Release", "-destination", "generic/platform=" + ("macOS" if target["platform"] == "macos" else "iOS"),
             "-archivePath", target["archive"], *signing, "archive"],
            ["xcodebuild", "-exportArchive", "-archivePath", target["archive"],
             "-exportOptionsPlist", target["export_options"], "-exportPath", target["export_path"]],
        ]
    if kind == "gradle":
        return [[str(repo / "gradlew"), target.get("gradle_task", ":app:bundleRelease")]]
    raise ValueError("CI成果物のパスを登録してください。")


def android_identity(data):
    try:
        manifest = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError("署名済みAABのベースマニフェストを解釈できません。") from exc
    application = manifest.find("application")
    sdk = manifest.find("uses-sdk")
    level = sdk.get(ANDROID_NS + "targetSdkVersion", "") if sdk is not None else ""
    if manifest.tag != "manifest" or application is None or not re.fullmatch(r"[0-9]{1,3}", level):
        raise ValueError("AABのアプリ設定と対象SDKを読み取れません。")
    if application.get(ANDROID_NS + "debuggable", "false") != "false":
        raise ValueError("AABでデバッグが有効です。配布用ビルドを選択してください。")
    if int(level) < 36:
        raise ValueError(f"AABの対象SDKは {level} です。Google Play向け電話アプリはAPI 36以上が必要です。")
    return manifest.get("package"), manifest.get(ANDROID_NS + "versionName"), manifest.get(ANDROID_NS + "versionCode"), level


def manifest_digest(data):
    return hashlib.sha256(plistlib.dumps(data, sort_keys=True)).hexdigest()


def packaged_privacy_manifests(app):
    paths = sorted(app.rglob("PrivacyInfo.xcprivacy"))
    if not paths:
        return {}
    root = app.resolve()
    if any(not path.is_file() or not path.resolve().is_relative_to(root) for path in paths):
        raise ValueError("アプリ外を参照するか読めないPrivacy Manifestがあります。")
    result = run([sys.executable, str(ROOT / "scripts/validate-privacy-manifest.py"), *map(str, paths)])
    if result.returncode:
        failures = result.stdout.decode(errors="replace").replace(str(app) + "/", "").strip()
        raise ValueError("成果物に含まれるPrivacy Manifestを確認してください。\n" + failures)
    return {path.relative_to(app).as_posix(): manifest_digest(plistlib.loads(path.read_bytes())) for path in paths}


def verified_digest(path, before):
    after = digest(path, cached=False)
    if after != before:
        raise ValueError("検査中に成果物が変更されました。対象版を照合し直してください。")
    return after


def jdk_checked(jdk, tool, args):
    try:
        return checked([jdk.tool(tool), *args])
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        detail = str(exc) if isinstance(exc, ValueError) else f"{tool} を実行できません。"
        raise ValueError(f"{detail}\n使用したJDKは {jdk.home}（Java {jdk.version}、{jdk.architecture}）です。"
                         "ツールと署名の設定を確認してください。別のJDKを使う場合は java_home を指定してください。") from None


def aab_certificates(path, jdk):
    """The SHA-256 of each certificate a fully signed AAB carries. Public information: no key or password is read."""
    verified = jdk_checked(jdk, "jarsigner", ["-J-Duser.language=en", "-verify", str(path)]).lower()
    if b"jar verified." not in verified or b"unsigned entries" in verified:
        raise ValueError("AABの署名をすべてのエントリで確認できません。")
    cert = jdk_checked(jdk, "keytool", ["-J-Duser.language=en", "-printcert", "-jarfile", str(path)])
    return {value.decode().replace(":", "").lower() for value in re.findall(rb"SHA256:\s*([A-Fa-f0-9:]+)", cert)}


def file_identity(path, target, jdk=None):
    """The identity of a signed artifact, read from the artifact itself. `jdk` is the JDK resolve_jdk would choose for
    the target, when the caller has already resolved it."""
    if not path.exists():
        raise ValueError("署名済み成果物を登録するかビルドしてください。")
    if target["platform"] == "android":
        if path.suffix != ".aab":
            raise ValueError("Release AABを選択してください。")
        before = digest(path)
        expected = target.get("signer_sha256", "").replace(":", "").lower()
        with zipfile.ZipFile(path) as bundle:
            if "base/manifest/AndroidManifest.xml" not in bundle.namelist():
                raise ValueError("AABのベースマニフェストがありません。")
            if not any(name.startswith(("base/dex/", "base/lib/")) for name in bundle.namelist()):
                raise ValueError("AABのベースモジュールに実行コードがありません。")
            required = target.get("required_entries", [])
            if any(entry not in bundle.namelist() for entry in required):
                raise ValueError("AABに必要な同梱ファイルがありません。")
        jdk = jdk or resolve_jdk(target)
        actual = aab_certificates(path, jdk)
        if not expected or actual != {expected}:
            raise ValueError("AABのアップロード証明書が登録済みの指紋と一致しません。")
        tool = target.get("bundletool")
        if not tool:
            raise ValueError("マニフェスト検査用のbundletool JARを登録してください。")
        manifest = jdk_checked(jdk, "java", ["-jar", tool, "dump", "manifest", "--bundle=" + str(path), "--module=base"])
        return Artifact(*android_identity(manifest), verified_digest(path, before), {}, jdk.details())

    if path.is_file() and path.suffix in (".ipa", ".pkg"):
        before = digest(path)
        # An archive alone does not prove the identity of a separately supplied export.
        with tempfile.TemporaryDirectory(prefix="storegate-export-") as temporary:
            folder = Path(temporary)
            if path.suffix == ".ipa" and target["platform"] == "ios":
                checked(["ditto", "-x", "-k", str(path), str(folder)])
                apps = list((folder / "Payload").glob("*.app"))
            elif path.suffix == ".pkg" and target["platform"] == "macos":
                installer = checked(["pkgutil", "--check-signature", str(path)]).decode(errors="replace")
                team = target.get("team_id", "")
                if not team or not re.search(r"(?:3rd Party Mac Developer Installer|Mac Installer Distribution):[^\n]*\(" + re.escape(team) + r"\)", installer):
                    raise ValueError("PKGの配信チームを照合できません。")
                expanded = folder / "package"
                checked(["pkgutil", "--expand-full", str(path), str(expanded)])
                apps = [app for app in expanded.rglob("*.app") if not any(parent.suffix == ".app" for parent in app.parents)]
            else:
                raise ValueError("プラットフォームに対応する提出形式を選択してください。")
            if len(apps) != 1:
                raise ValueError("書き出し内のアプリを一意に特定できません。")
            artifact = apple_app(apps[0], target, before)
            verified_digest(path, before)
            return artifact
    if path.suffix != ".xcarchive":
        raise ValueError("Xcodeアーカイブかストア用の書き出しを選択してください。")
    apps = list((path / "Products/Applications").glob("*.app"))
    if len(apps) != 1:
        raise ValueError("アーカイブ内のアプリを一意に特定できません。")
    return apple_app(apps[0], target, tree_digest(path))


def apple_app(app, target, sha256):
    plist = app / ("Contents/Info.plist" if target["platform"] == "macos" else "Info.plist")
    values = plistlib.loads(plist.read_bytes())
    checked(["codesign", "--verify", "--deep", "--strict", str(app)])
    signature = checked(["codesign", "-dv", "--verbose=4", str(app)]).decode(errors="replace")
    line = signature.splitlines()
    if (not target.get("team_id") or f"TeamIdentifier={target['team_id']}" not in line
            or not any(item.startswith(("Authority=Apple Distribution:", "Authority=iPhone Distribution:",
                                        "Authority=3rd Party Mac Developer Application:")) for item in line)):
        raise ValueError("Appleの配布用署名とチームを照合できません。")
    if target["platform"] == "macos":
        entitlements = plistlib.loads(run(["codesign", "-d", "--entitlements", "-", str(app)]).stdout)
        if entitlements.get("com.apple.security.app-sandbox") is not True:
            raise ValueError("署名済みApp Sandboxの設定を確認してください。")
    sdk = values.get("DTSDKName")
    expected_sdk = "macosx" if target["platform"] == "macos" else "iphoneos"
    if not isinstance(sdk, str) or not sdk.startswith(expected_sdk):
        raise ValueError("対象プラットフォームのSDKを成果物から確認できません。")
    if any(not (app / entry).resolve().is_relative_to(app.resolve()) or not (app / entry).is_file()
           for entry in target.get("required_entries", [])):
        raise ValueError("アプリに必要な同梱ファイルがありません。")
    return Artifact(values.get("CFBundleIdentifier"), values.get("CFBundleShortVersionString"),
                    values.get("CFBundleVersion"), sdk, sha256, packaged_privacy_manifests(app))
