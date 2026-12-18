"""ソースの versionName（Gradle・plist・pubspec）を読み、登録した版と照合する。

読み取りだけで、何も書かない。見つからない・読めない場合は何も言わない（警告は食い違いを確認できたときだけ）。
"""
import re
from pathlib import Path

import xcproj

SKIP = {".git", "node_modules", "build", ".gradle", "Pods", ".dart_tool", ".toolchains", ".fvm", ".idea", "DerivedData", ".claude"}
GRADLE = re.compile(r"""(?m)\bversionName\s*(?:=\s*)?["']([^"'$\r\n]+)["']""")
PLIST = re.compile(r"<key>CFBundleShortVersionString</key>\s*<string>([^<]+)</string>")
MARKETING = re.compile(r"(?m)^\s*MARKETING_VERSION\s*=\s*([^;\s]+)\s*;")
PUBSPEC = re.compile(r"(?m)^version:\s*([^\s+#]+)")
LIMIT = 400_000


def _files(repo, names, depth=4):
    base = Path(repo)
    found = []
    for path in sorted(base.rglob("*")):
        relative = path.relative_to(base).parts
        if len(relative) > depth or SKIP & set(relative[:-1]):
            continue
        if path.name in names and path.is_file():
            found.append(path)
    return found


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return xcproj.text_of(Path(path), handle.read(LIMIT))
    except OSError:
        return ""


def source_versions(repo, platform):
    """{ファイルの相対パス: 版名} を返す。platform は 'android' または Apple 系。"""
    if not repo or not Path(repo).is_dir():
        return {}
    base = Path(repo)
    found = {}

    def add(path, version):
        if version and "$" not in version and "@" not in version:
            found[str(path.relative_to(base))] = version.strip()

    for path in _files(base, {"pubspec.yaml"}, 1):
        match = PUBSPEC.search(_read(path))
        if match:
            add(path, match.group(1))
    if platform == "android":
        for path in _files(base, {"build.gradle", "build.gradle.kts"}):
            match = GRADLE.search(_read(path))
            if match:
                add(path, match.group(1))
    else:
        for path in _files(base, {"Info.plist"}):
            match = PLIST.search(_read(path))
            if match:
                add(path, match.group(1))
        for path in _files(base, set(xcproj.PROJECT_FILES)):
            versions = set(MARKETING.findall(_read(path)))
            if len(versions) == 1:
                add(path, versions.pop())
    return found


def mismatch(repo, platform, version):
    """登録した版と食い違うソースの版名を、警告の文として返す（なければ空のリスト）。"""
    found = source_versions(repo, platform)
    differing = {path: value for path, value in found.items() if value != version}
    if not differing:
        return []
    where = "、".join(f"{path}: {value}" for path, value in differing.items())
    return [f"登録した版 {version} と、ソースの版名が食い違っています（{where}）。"
            "版名を直すか、登録する版を確認してください。成果物の登録まで気づかないと、誤った版のまま記録されます。"]
