"""Recommended answers for `start`, read from the app folder. Read-only, no network, nothing is saved here.

Only what was found is recommended: finding nothing never becomes a "no" answer. Only the files named below are read,
never signing files or environment files, and symbolic links are not followed."""
import json
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ElementTree

import suggest
from suggest import suggestions

# 名前は小文字で照合する（Tests や Example も読まない）。
SKIP = suggest.SKIP
LIMIT = 1024 * 1024
DEPTH = 8
NAMES = {"pubspec.yaml", "AndroidManifest.xml", "build.gradle", "build.gradle.kts", "Info.plist", "project.pbxproj",
         "strings.xml"}
# Declarations answered with a list of codes: what was found is never the whole list, so the question is still asked
# with the finding filled in.
PARTIAL = ("data_types", "regulated")
PARTIAL_NOTE = "見つかった分だけです。ほかにもあれば足してください。"

APPLICATION_ID = re.compile(r"""(?m)^\s*applicationId\s*(?:=\s*)?["']([A-Za-z0-9_.]+)["']""")
VERSION_NAME = re.compile(r"""(?m)^\s*versionName\s*(?:=\s*)?["']([0-9.]+)["']""")
VERSION_CODE = re.compile(r"(?m)^\s*versionCode\s*(?:=\s*)?([0-9]+)\s*$")
PUBSPEC_VERSION = re.compile(r"(?m)^version:\s*([0-9.]+)(?:\+([0-9]+))?")
BUNDLE_ID = re.compile(r'(?m)^\s*PRODUCT_BUNDLE_IDENTIFIER\s*=\s*"?([A-Za-z0-9.-]+)"?\s*;')
MARKETING = re.compile(r'(?m)^\s*MARKETING_VERSION\s*=\s*"?([0-9.]+)"?\s*;')
PROJECT_VERSION = re.compile(r'(?m)^\s*CURRENT_PROJECT_VERSION\s*=\s*"?([0-9]+)"?\s*;')
DISPLAY_NAME = re.compile(r'(?m)^\s*INFOPLIST_KEY_CFBundleDisplayName\s*=\s*"?([^";]+)"?\s*;')
SDK = re.compile(r"(?m)^\s*(?:SDKROOT|SUPPORTED_PLATFORMS)\s*=\s*([^;]+);")
TEST_BUNDLE = re.compile(r"(?i)tests?$")


def read(path):
    try:
        if path.stat().st_size > LIMIT:
            return ""
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


class Folder:
    def __init__(self, repo):
        self.base = Path(repo)
        self.files, self.folders = [], []
        for folder, folders, names in os.walk(self.base):
            here = Path(folder)
            if folder.count(os.sep) - str(self.base).count(os.sep) >= DEPTH:
                folders[:] = []
            folders[:] = sorted(name for name in folders if not suggest.skipped(name))
            self.folders += [here / name for name in folders]
            self.files += [here / name for name in sorted(names)
                           if (name in NAMES or name.endswith((".xcstrings", ".arb"))) and not (here / name).is_symlink()]

    def named(self, *names):
        # 浅いファイルを先に見る。
        found = [path for path in self.files if path.name in names]
        return sorted(found, key=lambda path: (len(path.parts), path.as_posix()))

    def at(self, path):
        return path.relative_to(self.base).as_posix()


def one(found):
    """The single value every file agrees on, with the files that say it; nothing when they disagree."""
    if len({value for value, _ in found}) != 1:
        return None
    return found[0][0], list(dict.fromkeys(path for _, path in found))


def matches(tree, pattern, *names):
    return [(value.strip(), tree.at(path)) for path in tree.named(*names) for value in pattern.findall(read(path))]


def plist_value(text, key):
    match = re.search(rf"<key>{key}</key>\s*<string>([^<]*)</string>", text)
    value = match.group(1).strip() if match else ""
    return "" if "$" in value else value


def android_manifests(tree):
    return [path for path in tree.named("AndroidManifest.xml") if path.parent.name == "main"]


def platforms(tree):
    found = {}

    def add(platform, path):
        found.setdefault(platform, tree.at(path))

    for path in android_manifests(tree):
        add("android", path)
    for path in tree.named("project.pbxproj"):
        words = " ".join(SDK.findall(read(path)))
        if "iphoneos" in words:
            add("ios", path)
        if "macosx" in words:
            add("macos", path)
    for path in tree.named("Info.plist"):
        text = read(path)
        if "<key>LSRequiresIPhoneOS</key>" in text:
            add("ios", path)
        elif "<key>LSMinimumSystemVersion</key>" in text:
            add("macos", path)
    return found


def framework(tree, chosen):
    for path in tree.named("pubspec.yaml"):
        if re.search(r"(?m)^\s*sdk:\s*flutter\b", read(path)):
            return "flutter", [tree.at(path)]
    projects = tree.named("project.pbxproj")
    gradle = [path for path in tree.named("build.gradle", "build.gradle.kts")]
    apple = bool(set(chosen) - {"android"})
    if apple and projects and "android" not in chosen:
        return "xcode", [tree.at(projects[0])]
    if "android" in chosen and not apple and gradle:
        return "gradle", [tree.at(gradle[0])]
    return None


def unresolved(value):
    """A value that still names a build variable ($(PRODUCT_NAME), ${appLabel}, $FLUTTER_BUILD_NAME) is not the value."""
    return "$" in value


def app_name(tree):
    for path in tree.named("Info.plist"):
        value = plist_value(read(path), "CFBundleDisplayName")
        if value and not unresolved(value):
            return value, [tree.at(path)]
    found = one(matches(tree, DISPLAY_NAME, "project.pbxproj"))
    if found and not unresolved(found[0]):
        return found
    for path in android_manifests(tree):
        match = re.search(r'<application\b[^>]*?android:label="([^"]+)"', read(path), flags=re.S)
        if not match:
            continue
        label = match.group(1)
        if unresolved(label):
            continue
        if not label.startswith("@"):
            return label, [tree.at(path)]
        key = label.removeprefix("@string/")
        strings = path.parent / "res" / "values" / "strings.xml"
        if strings in tree.files:
            text = re.search(rf'<string\s+name="{re.escape(key)}"[^>]*>([^<]+)</string>', read(strings))
            if text:
                return text.group(1).strip().replace("\\'", "'"), [tree.at(strings)]
    return None


def apple_bundle(tree):
    found = [(value, path) for value, path in matches(tree, BUNDLE_ID, "project.pbxproj") if not TEST_BUNDLE.search(value)]
    values = {value for value, _ in found}
    # 拡張機能のIDは本体のIDの下につくので、本体だけを残す。
    main = [(value, path) for value, path in found if not any(value.startswith(other + ".") for other in values)]
    if not main:
        for path in tree.named("Info.plist"):
            value = plist_value(read(path), "CFBundleIdentifier")
            if value:
                main.append((value, tree.at(path)))
    return one(main)


def version_and_build(tree, chosen):
    for path in tree.named("pubspec.yaml"):
        match = PUBSPEC_VERSION.search(read(path))
        if match:
            where = [tree.at(path)]
            return (match.group(1), where), (match.group(2), where) if match.group(2) else None
    version, build = [], []
    if set(chosen) - {"android"}:
        version += matches(tree, MARKETING, "project.pbxproj")
        build += matches(tree, PROJECT_VERSION, "project.pbxproj")
        for path in tree.named("Info.plist"):
            text = read(path)
            for found, key in ((version, "CFBundleShortVersionString"), (build, "CFBundleVersion")):
                value = plist_value(text, key)
                if value:
                    found.append((value, tree.at(path)))
    if "android" in chosen:
        version += matches(tree, VERSION_NAME, "build.gradle", "build.gradle.kts")
        build += matches(tree, VERSION_CODE, "build.gradle", "build.gradle.kts")
    return one(version), one(build)


def languages(tree):
    """Language codes the app's resources are prepared in, as written there, with one place each."""
    found = {}

    def add(code, path):
        if code and code != "Base":
            found.setdefault(code.replace("_", "-"), tree.at(path))

    for path in tree.folders:
        if path.suffix == ".lproj":
            add(path.stem, path)
        elif path.parent.name == "res":
            match = re.fullmatch(r"values-([a-z]{2,3})(?:-r([A-Z]{2}))?", path.name)
            if match:
                add("-".join(filter(None, match.groups())), path)
    for path in tree.files:
        if path.suffix == ".arb":
            match = re.search(r"(?:^|_)([a-z]{2})(?:_([A-Z]{2}))?$", path.stem)
            if match:
                add("-".join(filter(None, match.groups())), path)
        elif path.suffix == ".xcstrings":
            try:
                data = json.loads(read(path))
                add(data.get("sourceLanguage"), path)
                for entry in data.get("strings", {}).values():
                    for code in entry.get("localizations", {}):
                        add(code, path)
            except (ValueError, AttributeError):
                continue
    for path in tree.named("Info.plist"):
        block = re.search(r"<key>CFBundleLocalizations</key>\s*<array>(.*?)</array>", read(path), flags=re.S)
        for code in re.findall(r"<string>([^<]+)</string>", block.group(1)) if block else []:
            add(code, path)
    return found


def find(repo):
    """{question key: {"value", "evidence", "partial"}} for what the folder shows. The caller validates each value."""
    if not Path(repo).is_dir():
        return {}
    tree = Folder(repo)
    result = {}

    def put(key, value, evidence, partial=False):
        if value and not (isinstance(value, str) and unresolved(value)):
            result[key] = {"value": value, "evidence": evidence, "partial": partial}

    stores = platforms(tree)
    chosen = sorted(stores)
    put("platforms", ",".join(chosen), list(stores.values()))
    if not chosen:
        return result
    put("app_source", "existing", ["アプリのソースがあるフォルダを選んだため"])
    apple = bool(set(chosen) - {"android"})
    for key, found in (("framework", framework(tree, chosen)), ("name", app_name(tree))):
        if found:
            put(key, *found)
    bundle = apple_bundle(tree) if apple else None
    package = one(matches(tree, APPLICATION_ID, "build.gradle", "build.gradle.kts")) if "android" in chosen else None
    if apple and bundle:
        put("bundle", *bundle)
        put("sku", bundle[0], bundle[1])
        if package:
            put("package_name", "same" if package[0] == bundle[0] else package[0], package[1])
    elif not apple and package:
        put("bundle", *package)
    for key, found in zip(("version", "build"), version_and_build(tree, chosen)):
        if found:
            put(key, *found)
    codes = languages(tree)
    ordered = sorted(codes, key=lambda code: (not code.startswith("ja"), not code.startswith("en"), code))
    put("locales", ",".join(ordered), [codes[code] for code in ordered])
    for language, default in (("ja", "ja"), ("en", "en-US")):
        match = next((code for code in ordered if code.split("-")[0] == language), None)
        if match:
            put("default_language", default, [codes[match]])
            break
    for row in suggestions(repo):
        put(row["key"], row["value"], row["evidence"], row["key"] in PARTIAL)
    return result
