"""Xcode 27's JSON project file (`project.xcproj`), given to the readers in the older `project.pbxproj` notation.

Read-only. The file is JSON with trailing commas. Only what the readers here use is carried over: the project, its
targets and their build settings. A setting with a condition on the configuration (`KEY[config=Release]`) goes to that
configuration only; other conditions keep their name, as in a project.pbxproj."""
import json
import re

PROJECT_FILES = ("project.pbxproj", "project.xcproj")
PIECES = re.compile(r'"(?:[^"\\]|\\.)*"|//[^\n]*|/\*.*?\*/|,(?=(?:\s|//[^\n]*|/\*.*?\*/)*[}\]])', re.S)
CONFIG = re.compile(r"\[config=([^\]]+)\]")
PRODUCT = "com.apple.product-type."


def load(text):
    """The project as a dict, or {} when it cannot be read."""
    try:
        found = json.loads(PIECES.sub(lambda match: match[0] if match[0].startswith('"') else "", text))
    except (ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


def quoted(value):
    return value if re.fullmatch(r"[A-Za-z0-9_./]+", value) else '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def settings_for(settings, configuration):
    plain, conditional = {}, {}
    for key, value in (settings if isinstance(settings, dict) else {}).items():
        match = CONFIG.search(key)
        if match and match[1] != configuration:
            continue
        (conditional if match else plain)[CONFIG.sub("", key)] = value
    return {**plain, **conditional}


def lines_of(settings):
    for key, value in settings.items():
        if isinstance(value, list):
            yield f"\t\t\t\t{quoted(key)} = ("
            yield from (f"\t\t\t\t\t{quoted(str(item))}," for item in value)
            yield "\t\t\t\t);"
        elif isinstance(value, (str, int, float)):
            yield f"\t\t\t\t{quoted(key)} = {quoted(str(value))};"


def as_pbxproj(text):
    """The same project in project.pbxproj notation, or "" when it cannot be read."""
    project = load(text)
    targets = [row for row in project.get("targets", []) if isinstance(row, dict)] if isinstance(project.get("targets"), list) else []
    if not targets:
        return ""
    names = [name for name in project.get("configurations", []) if isinstance(name, str)] or ["Debug", "Release"]
    rows = ["// !$*UTF8*$!", "{", "\tobjects = {"]

    def add(identifier, *body):
        rows.extend([f"\t\t{identifier} = {{", *body, "\t\t};"])

    def configurations(prefix, settings):
        for number, name in enumerate(names):
            add(f"{prefix}C{number}", "\t\t\tisa = XCBuildConfiguration;", "\t\t\tbuildSettings = {",
                *lines_of(settings_for(settings, name)), "\t\t\t};", f"\t\t\tname = {quoted(name)};")
        add(f"{prefix}L", "\t\t\tisa = XCConfigurationList;", "\t\t\tbuildConfigurations = (",
            *(f"\t\t\t\t{prefix}C{number}," for number in range(len(names))), "\t\t\t);")

    add("P", "\t\t\tisa = PBXProject;", "\t\t\tbuildConfigurationList = PL;")
    configurations("P", project.get("build-settings"))
    for number, target in enumerate(targets):
        kind = str(target.get("product-type", ""))
        kind = kind if not kind or kind.startswith("com.") else PRODUCT + kind
        add(f"T{number}", "\t\t\tisa = PBXNativeTarget;", f"\t\t\tbuildConfigurationList = T{number}L;",
            f"\t\t\tname = {quoted(str(target.get('name', '')))};", f"\t\t\tproductType = {quoted(kind)};")
        configurations(f"T{number}", target.get("build-settings"))
    return "\n".join([*rows, "\t};", "}", ""])


def text_of(path, text):
    """`text` of a project file in the notation the readers know."""
    return as_pbxproj(text) if path.name == "project.xcproj" else text
