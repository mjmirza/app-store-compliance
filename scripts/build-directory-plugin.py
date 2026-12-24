#!/usr/bin/env python3
"""Builds directory/app-store-compliance, the skills only plugin for the plugin directory.
Usage is python3 scripts/build-directory-plugin.py [--check] [--against DIR] [--out DIR]."""

import argparse
import filecmp
import json
import os
import posixpath
import re
import shutil
import sys
import tempfile

ROOT = os.environ.get(
    "DIRECTORY_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
TARGET = os.path.join("directory", "app-store-compliance")
SOURCE = "directory/source"
REPO_URL = "https://github.com/mjmirza/app-store-compliance"
BLOB = REPO_URL + "/blob/main/"
# The directory refuses a bare brand name, so the listing names its maker.
PLUGIN_NAME = "mjmirza-app-store-compliance"
DISPLAY_NAME = "Unofficial App Store Compliance by Mirza Iqbal"
TREE = REPO_URL + "/tree/main/"
RAW = "https://raw.githubusercontent.com/mjmirza/app-store-compliance/main/"
# The directory refuses over 500 KiB of text from orgs that are not Verified. Stay under it with margin.
TEXT_LIMIT = 480 * 1024
# Files bundled in full. Everything else from docs/ and data/ is fetched from main on demand.
CORE = {
    "data/rejection-patterns.json",
    "data/detection-recipes.json",
    "data/ruling-register.json",
    "docs/APPLE.md",
    "docs/GOOGLE-PLAY.md",
    "docs/PRE-SUBMISSION-CHECKLIST.md",
    "docs/MISTAKE-PATTERNS.md",
    "docs/PLUGIN-PRIVACY.md",
}

ALLOWED_EXT = {
    ".md",
    ".txt",
    ".json",
    ".yaml",
    ".yml",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico"}
FORBIDDEN_NAMES = {
    "agents.md",
    "claude.md",
    "package.json",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "pyproject.toml",
    "requirements.txt",
    "gemfile",
    "go.mod",
    "cargo.toml",
    "setup.py",
    "makefile",
}
FORBIDDEN_MANIFEST_KEYS = {
    "hooks",
    "mcpServers",
    "commands",
    "agents",
    "lspServers",
    "outputStyles",
}
CREDENTIAL_RE = re.compile(
    r"os\.environ|process\.env|getenv\s*\(|ENV\[|\$\{?[A-Z0-9_]*(?:API_KEY|TOKEN|SECRET|PASSWORD)\b"
)
# Docs about the guard scripts, which this build does not ship. Links to them point at GitHub.
SKIP_DOCS = {
    "docs/FAQ.md",
    "docs/PATTERN-CHANGES.md",
    "docs/WHAT-THE-SCAN-PROVES.md",
    "docs/index.md",
}
LINK_RE = re.compile(r"(\]\()([^)\s]+)((?:\s+\"[^\"]*\")?\))")
DESCRIPTION = (
    "Pre-submission App Store and Google Play compliance audit: reads the bundled "
    "rejection rules, walks the checklist, and produces a severity-ranked fix plan "
    "before you upload."
)


def version():
    with open(
        os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8"
    ) as f:
        return json.load(f)["version"]


# Active deadlines only, a few fields each, so the 90 day check never needs the full file.
DEADLINE_INDEX = "data/upcoming-deadlines.json"
INDEX_KEYS = (
    "id",
    "jurisdiction",
    "law",
    "effective_date",
    "mandatory_date",
    "day_announced",
    "enforcement_date",
    "priority",
    "source_url",
    "affected_repository_sections",
)
# Every path ever published for fetch. Append only, so installed copies never meet a 404.
PUBLISHED_FETCH_LIST = os.path.join("directory", "published-fetch-paths.txt")


def deadline_index():
    with open(
        os.path.join(ROOT, "data", "regulatory-deadlines.json"), encoding="utf-8"
    ) as f:
        doc = json.load(f)
    # Open deadlines, plus any marked absorbed whose date is still after the file's update date.
    out = [
        {k: r[k] for k in INDEX_KEYS if k in r}
        for r in doc["deadlines"]
        if not r.get("absorbed_into") or r.get("mandatory_date", "") > doc["updated"]
    ]
    return json.dumps(out, separators=(",", ":"), ensure_ascii=False) + "\n"


def remote_files():
    """Repo paths left out of the bundle and fetched from main on demand."""
    missing = sorted(p for p in CORE if not os.path.isfile(os.path.join(ROOT, p)))
    if missing:
        raise SystemExit("CORE files missing from the repo: " + ", ".join(missing))
    out = []
    for folder, ext in (("docs", ".md"), ("data", ".json")):
        for name in sorted(os.listdir(os.path.join(ROOT, folder))):
            rel = folder + "/" + name
            if name.endswith(ext) and rel not in SKIP_DOCS and rel not in CORE:
                out.append(rel)
    return out


def bundle_map():
    """Repo path to bundle path, for every file the directory build carries."""
    files = {
        "LICENSE": "LICENSE.txt",
        "NOTICE": "NOTICE.txt",
        "AGENTS.md": "docs/RELEASE-REVIEW-GUIDE.md",
        "assets/plugin-logo.png": ".claude-plugin/icon.png",
        "templates/REVIEW-NOTES-TEMPLATE.md": "templates/REVIEW-NOTES-TEMPLATE.md",
        "templates/app-review-readiness.json": "templates/app-review-readiness.json",
        SOURCE + "/README.md": "README.md",
        SOURCE
        + "/skills/app-store-compliance/SKILL.md": "skills/app-store-compliance/SKILL.md",
    }
    for folder, ext in (("docs", ".md"), ("data", ".json")):
        for name in sorted(os.listdir(os.path.join(ROOT, folder))):
            if folder + "/" + name in CORE:
                files[folder + "/" + name] = folder + "/" + name
    for base, dirs, names in os.walk(os.path.join(ROOT, "references")):
        dirs.sort()
        for name in sorted(names):
            if name.endswith(".md"):
                rel = os.path.relpath(os.path.join(base, name), ROOT).replace(
                    os.sep, "/"
                )
                files[rel] = rel
    return files


def rewrite_links(text, src, mapping):
    """Point each relative link at its bundle copy, or at GitHub when it is not bundled."""
    src_dir = posixpath.dirname(src)
    dest_dir = posixpath.dirname(mapping[src])

    def fix(m):
        target = m.group(2)
        if re.match(r"^(?:[a-z][a-z0-9+.-]*:|#|/)", target, re.I):
            return m.group(0)
        path, _, anchor = target.partition("#")
        repo_path = posixpath.normpath(posixpath.join(src_dir, path))
        if repo_path.startswith(".."):
            return m.group(0)
        if repo_path in mapping:
            new = posixpath.relpath(mapping[repo_path], dest_dir)
        elif repo_path in remote_files():
            new = BLOB + repo_path
        elif os.path.isdir(os.path.join(ROOT, repo_path)):
            new = TREE + repo_path
        elif os.path.splitext(repo_path)[1].lower() in IMAGE_EXT:
            new = RAW + repo_path
        else:
            new = BLOB + repo_path
        if anchor:
            new += "#" + anchor
        return m.group(1) + new + m.group(3)

    return LINK_RE.sub(fix, text)


def manifest():
    with open(
        os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8"
    ) as f:
        root = json.load(f)
    out = {"name": PLUGIN_NAME, "displayName": DISPLAY_NAME, "version": root["version"]}
    out["description"] = DESCRIPTION
    for key in ("author", "homepage", "repository", "license", "keywords"):
        out[key] = root[key]
    out["privacyPolicyUrl"] = BLOB + "docs/PLUGIN-PRIVACY.md"
    out["supportUrl"] = REPO_URL + "/issues"
    out["documentationUrl"] = REPO_URL + "#readme"
    out["icon"] = "./.claude-plugin/icon.png"
    out["skills"] = "./skills/"
    return json.dumps(out, indent=2, ensure_ascii=False) + "\n"


def remote_section():
    lines = [
        "",
        "## Files fetched on demand",
        "",
        "These files are not bundled, to keep the plugin small. When a step above names one, fetch it with WebFetch from the URL below. They are public documents in the project repository, read from its main branch, so they hold the latest rules. Nothing about the user or the app is sent. If a fetch fails or comes back cut short, say which file was missing and carry on with the bundled ones.",
        "",
    ]
    lines += [f"- `{p}` {RAW}{p}" for p in remote_files()]
    return "\n".join(lines) + "\n"


def build(out_dir):
    if os.path.exists(out_dir):
        shutil.rmtree(out_dir)
    mapping = bundle_map()
    for src, dest in sorted(mapping.items()):
        dest_path = os.path.join(out_dir, dest)
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        with open(os.path.join(ROOT, src), "rb") as f:
            data = f.read()
        if dest.endswith(".md"):
            data = rewrite_links(data.decode("utf-8"), src, mapping).encode("utf-8")
        if dest.endswith("SKILL.md"):
            data += remote_section().encode("utf-8")
        if dest.endswith(".json"):
            # Whitespace only. Same data, fewer bytes toward the text limit.
            data = (
                json.dumps(json.loads(data), separators=(",", ":"), ensure_ascii=False)
                + "\n"
            ).encode("utf-8")
        with open(dest_path, "wb") as f:
            f.write(data)
        os.chmod(dest_path, 0o644)
    index = os.path.join(out_dir, DEADLINE_INDEX)
    with open(index, "w", encoding="utf-8", newline="\n") as f:
        f.write(deadline_index())
    os.chmod(index, 0o644)
    os.makedirs(os.path.join(out_dir, ".claude-plugin"), exist_ok=True)
    plugin = os.path.join(out_dir, ".claude-plugin", "plugin.json")
    with open(plugin, "w", encoding="utf-8", newline="\n") as f:
        f.write(manifest())
    os.chmod(plugin, 0o644)


def audit(folder):
    """Every reason the folder would be refused, as a list of messages."""
    problems = []
    for base, dirs, names in os.walk(folder):
        dirs.sort()
        for name in sorted(names):
            path = os.path.join(base, name)
            rel = os.path.relpath(path, folder).replace(os.sep, "/")
            ext = os.path.splitext(name)[1].lower()
            if name.lower() in FORBIDDEN_NAMES:
                problems.append(f"{rel}: file name not allowed in the directory build")
            if ext not in ALLOWED_EXT:
                problems.append(f"{rel}: file type {ext or '(none)'} not allowed")
                continue
            if os.name != "nt" and os.stat(path).st_mode & 0o111:
                problems.append(f"{rel}: file is executable")
            with open(path, "rb") as f:
                data = f.read()
            if ext in IMAGE_EXT:
                continue
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                problems.append(f"{rel}: not UTF-8")
                continue
            for n, line in enumerate(text.splitlines(), 1):
                if line.startswith("#!"):
                    problems.append(f"{rel}:{n}: line starts with #!")
                if CREDENTIAL_RE.search(line):
                    problems.append(f"{rel}:{n}: reads like a credential lookup")
    text_bytes = 0
    for base, _, names in os.walk(folder):
        for name in names:
            if os.path.splitext(name)[1].lower() not in IMAGE_EXT:
                text_bytes += os.path.getsize(os.path.join(base, name))
    if text_bytes > TEXT_LIMIT:
        problems.append(
            f"text files total {text_bytes // 1024} KiB, over the {TEXT_LIMIT // 1024} KiB limit"
        )
    try:
        with open(
            os.path.join(folder, ".claude-plugin", "plugin.json"), encoding="utf-8"
        ) as f:
            data = json.load(f)
    except (OSError, ValueError):
        problems.append(".claude-plugin/plugin.json: missing or not valid JSON")
        return problems
    for key in sorted(FORBIDDEN_MANIFEST_KEYS & set(data)):
        problems.append(f".claude-plugin/plugin.json: key {key} not allowed")
    icon = data.get("icon", "")
    if not icon or not os.path.isfile(os.path.join(folder, icon)):
        problems.append(".claude-plugin/plugin.json: icon file missing")
    return problems


def differences(expected, actual):
    """Every path that differs between a fresh build and the committed folder."""
    if not os.path.isdir(actual):
        return [f"{actual}: folder missing"]

    def files(top):
        out = set()
        for base, _, names in os.walk(top):
            for name in names:
                out.add(
                    os.path.relpath(os.path.join(base, name), top).replace(os.sep, "/")
                )
        return out

    want, have = files(expected), files(actual)
    diffs = [f"{p}: missing from the committed folder" for p in sorted(want - have)]
    diffs += [f"{p}: not produced by the build" for p in sorted(have - want)]
    for p in sorted(want & have):
        if not filecmp.cmp(
            os.path.join(expected, p), os.path.join(actual, p), shallow=False
        ):
            diffs.append(f"{p}: content differs from a fresh build")
    return diffs


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument(
        "--check",
        action="store_true",
        help="compare with the committed folder and audit it",
    )
    p.add_argument("--against", help="folder to compare with in --check mode")
    p.add_argument("--out", help="build into this folder")
    args = p.parse_args(argv)
    committed = args.against or os.path.join(ROOT, TARGET)
    if args.check:
        with tempfile.TemporaryDirectory() as tmp:
            fresh = os.path.join(tmp, "build")
            build(fresh)
            issues = differences(fresh, committed)
        if os.path.isdir(committed):
            issues += audit(committed)
        if issues:
            print("directory build is not clean.")
            for line in issues:
                print("  " + line)
            print(
                "Run python3 scripts/build-directory-plugin.py and commit the result."
            )
            return 1
        print("directory build in sync and clean")
        return 0
    out = args.out or os.path.join(ROOT, TARGET)
    build(out)
    issues = audit(out)
    for line in issues:
        print("  " + line)
    if issues:
        return 1
    print("built " + out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
