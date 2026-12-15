#!/usr/bin/env python3
"""Install the guard, skill and audit command into every supported AI coding tool other than Claude Code.
Usage. install_harness.py <tool> [install|doctor|uninstall] [--dry-run] [--repo DIR]. Configs are merged, never replaced."""

import fnmatch
import hashlib
import json
import os
import ntpath
import re
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARD_NAME = "launchtower-guard.sh"
# The names this installer used before the product became Launch Tower (StoreGate). An install under them is replaced
# by an install under the new names, and uninstall removes either.
LEGACY_GUARD_NAME = "storegate-guard.sh"
LEGACY_COMMAND_STEM = "storegate-audit"
LEGACY_PAYLOAD_DIR = "storegate"
LEGACY_REPO_PAYLOAD_MANIFEST = ".storegate-owned-files.json"
PAYLOAD_DIRS = ("docs", "data", "references", "templates", "scripts")
REPO_PAYLOAD_MANIFEST = ".launchtower-owned-files.json"
MANIFEST_FIXTURE_RULE = "APPLE-MANIFEST-API-TYPES-EMPTY"
REQUIRED_PAYLOAD = (
    "SKILL.md",
    "VERSION",
    "data/rejection-patterns.json",
    "data/regulatory-deadlines.json",
    "docs/PRE-SUBMISSION-CHECKLIST.md",
    "scripts/deadline-checker.py",
    "scripts/validate-privacy-manifest.py",
    "scripts/android-target-sdk.py",
    "scripts/macos-source-audit.py",
    ".citation-allowlist",
)
SUBMIT = "fast" + "lane deliver"
PROBLEMS = []
UNVERIFIED = []
KIMI_BEGIN = "# >>> app-store-compliance guard >>>"
KIMI_END = "# <<< app-store-compliance guard <<<"
KIMI_SEP_FILE = ".app-store-compliance-kimi-sep"
OPENCODE_HEADER = (
    "// App Store Compliance Playbook guard for OpenCode. Runs the guard before every shell command\n"
    "// and stops the command when the guard exits 2. Installed by scripts/install_harness.py.\n"
)

# How each tool runs a hook before a shell command, from each vendor's hook reference.
# style nested. groups of {matcher, hooks:[...]} under the event. flat. a list of entries under the event.
SPECS = {
    "codex": {
        "name": "Codex CLI",
        "style": "nested",
        "event": "PreToolUse",
        "matcher": "Bash",
        "timeout": ("timeout", 120),
    },
    "gemini": {
        "name": "Gemini CLI",
        "style": "nested",
        "event": "BeforeTool",
        "matcher": "run_shell_command",
        "timeout": ("timeout", 120000),
    },
    "grok": {
        "name": "Grok",
        "style": "nested",
        "event": "PreToolUse",
        "matcher": "Bash|run_terminal_command|run_terminal_cmd|bash|monitor",
        # Grok Build's shell tools. A matcher must cover all of them, so an old Bash-only entry is repaired.
        "tools": ("run_terminal_command", "run_terminal_cmd", "bash", "monitor"),
        "timeout": ("timeout", 120),
    },
    "qwen": {
        "name": "Qwen Code",
        "style": "nested",
        "event": "PreToolUse",
        "matcher": "run_shell_command",
        "timeout": ("timeout", 120),
    },
    "droid": {
        "name": "Factory Droid",
        "style": "nested",
        "event": "PreToolUse",
        "matcher": "Execute",
        "timeout": ("timeout", 120),
    },
    "auggie": {
        "name": "Augment Auggie",
        "style": "nested",
        "event": "PreToolUse",
        "matcher": "launch-process",
        "timeout": ("timeout", 120000),
    },
    "cursor": {"name": "Cursor", "style": "flat", "event": "beforeShellExecution"},
    "copilot": {"name": "Copilot CLI and VS Code", "style": "copilot"},
    "copilot-repo": {"name": "Copilot cloud agent and JetBrains", "style": "copilot"},
    "windsurf": {"name": "Windsurf", "style": "flat", "event": "pre_run_command"},
    "kimi": {"name": "Kimi Code", "style": "toml"},
    "kiro": {"name": "Kiro", "style": "kiro"},
    "opencode": {"name": "OpenCode", "style": "plugin"},
}
TOOLS = tuple(SPECS)
AFTER = {
    "codex": "Open Codex and run /hooks once to approve the new hook. Codex runs no new or changed hook until you do.",
    "gemini": "Restart Gemini CLI so it loads the hook. Skills need Gemini CLI 0.24 or later, the hook works from 0.22.",
    "grok": "Start a new Grok session so it loads the hook.",
    "qwen": "Restart Qwen Code so it loads the hook.",
    "droid": "Start a new Droid session so it loads the hook.",
    "auggie": "Start a new Auggie session so it loads the hook.",
    "cursor": "Restart Cursor so it loads ~/.cursor/hooks.json.",
    "copilot": "Start a new Copilot CLI session, and reload VS Code, so they load the hook.",
    "copilot-repo": "Commit .github/hooks to your default branch. The Copilot cloud agent reads hooks only from there.",
    "windsurf": "Restart Windsurf so it loads the hook.",
    "kimi": "Restart Kimi Code so it loads the hook.",
    "kiro": "Start a new Kiro CLI session, or restart Kiro, so it loads the hook. Kiro reads a global hook from ~/.kiro/hooks/ only on CLI V3.",
    "opencode": "Restart OpenCode so it loads the plugin.",
}


def home():
    h = os.environ.get("HOME")
    if not h:
        sys.exit("HOME is not set, so there is no folder to install into.")
    return h


def qwen_dir():
    """Qwen Code's global folder. QWEN_HOME wins, with a leading tilde expanded, as Qwen's own Storage does."""
    v = os.environ.get("QWEN_HOME")
    if not v:
        return os.path.join(home(), ".qwen")
    if v == "~" or v.startswith("~/") or v.startswith("~\\"):
        v = os.path.join(home(), v[2:])
    return os.path.abspath(v)


def kimi_dir():
    """Kimi Code's data folder. KIMI_CODE_HOME wins, with a leading tilde expanded, as its docs describe."""
    v = os.environ.get("KIMI_CODE_HOME")
    if not v:
        return os.path.join(home(), ".kimi-code")
    if v == "~" or v.startswith("~/") or v.startswith("~\\"):
        v = os.path.join(home(), v[2:])
    return os.path.abspath(v)


def copilot_dir():
    """Copilot CLI's user folder. COPILOT_HOME wins, as the hooks reference describes."""
    v = os.environ.get("COPILOT_HOME")
    if not v:
        return os.path.join(home(), ".copilot")
    if v == "~" or v.startswith("~/") or v.startswith("~\\"):
        v = os.path.join(home(), v[2:])
    return os.path.abspath(v)


def skill_dir(tool=None):
    if tool == "kiro":
        # Kiro loads skills only from ~/.kiro/skills/ and .kiro/skills/, never ~/.agents/skills (kiro.dev/docs/skills)
        return os.path.join(home(), ".kiro", "skills", "app-store-compliance")
    return os.path.join(home(), ".agents", "skills", "app-store-compliance")


def layout(tool, repo_dir=None):
    """Where each tool keeps its hooks, its hook config and its commands, from each tool's own docs."""
    h = home()
    if tool == "copilot-repo":
        base = os.path.join(repo_dir or "", ".github")
        return {
            "hooks": os.path.join(base, "hooks"),
            "config": os.path.join(base, "hooks", "app-store-compliance.json"),
            "command": None,
            "wrap": True,
        }
    if tool == "opencode":
        base = os.path.join(
            os.environ.get("XDG_CONFIG_HOME") or os.path.join(h, ".config"), "opencode"
        )
        return {
            "hooks": os.path.join(base, "hooks"),
            "config": os.path.join(base, "plugins", "app-store-compliance.js"),
            "command": os.path.join(base, "commands", "launchtower-audit.md"),
            "wrap": True,
        }
    if tool == "droid":
        base = os.path.join(h, ".factory")
        hooks_json, settings = (
            os.path.join(base, "hooks.json"),
            os.path.join(base, "settings.json"),
        )
        # Droid reads settings.json hooks only while hooks.json is absent. Creating hooks.json would switch them off.
        uses_settings = not os.path.exists(hooks_json) and has_hooks_key(settings)
        return {
            "hooks": os.path.join(base, "hooks"),
            "config": settings if uses_settings else hooks_json,
            "command": None,
            "wrap": uses_settings,
        }
    bases = {
        "codex": os.environ.get("CODEX_HOME") or os.path.join(h, ".codex"),
        "gemini": os.path.join(h, ".gemini"),
        "grok": os.path.join(h, ".grok"),
        "qwen": qwen_dir(),
        "auggie": os.path.join(h, ".augment"),
        "cursor": os.path.join(h, ".cursor"),
        "copilot": copilot_dir(),
        "windsurf": os.path.join(h, ".codeium", "windsurf"),
        "kimi": kimi_dir(),
        "kiro": os.path.join(h, ".kiro"),
    }
    base = bases[tool]
    configs = {
        "codex": "hooks.json",
        "gemini": "settings.json",
        "grok": os.path.join("hooks", "app-store-compliance.json"),
        "qwen": "settings.json",
        "auggie": "settings.json",
        "cursor": "hooks.json",
        "copilot": os.path.join("hooks", "app-store-compliance.json"),
        "windsurf": "hooks.json",
        "kimi": "config.toml",
        "kiro": os.path.join("hooks", "app-store-compliance.json"),
    }
    command = (
        os.path.join(base, "commands", "launchtower-audit.toml")
        if tool == "gemini"
        else None
    )
    return {
        "hooks": os.path.join(base, "hooks"),
        "config": os.path.join(base, configs[tool]),
        "command": command,
        "wrap": True,
    }


def has_hooks_key(path):
    try:
        with open(path, encoding="utf-8") as f:
            return isinstance(json.load(f).get("hooks"), dict)
    except Exception:
        return False


def shown(path):
    h = home()
    return "~" + path[len(h) :] if path.startswith(h + os.sep) else path


def hook_cmd(tool, guard):
    if tool == "copilot-repo":
        return (
            "bash ./.github/hooks/" + os.path.basename(guard)
        )  # the cloud agent runs it from the repository root
    if tool == "auggie":
        return guard  # Auggie runs a script path by its extension and shebang, never a shell string
    return "bash '" + guard.replace("'", "'\\''") + "'"


def ps_cmd(tool, guard):
    """The Windows handler Copilot runs in PowerShell. It pipes the payload to bash and keeps the guard's exit code."""
    target = "./.github/hooks/" + os.path.basename(guard) if tool == "copilot-repo" else guard
    if tool != "copilot-repo" and shutil.which("cygpath"):
        r = subprocess.run(["cygpath", "-m", guard], capture_output=True, text=True)
        target = r.stdout.strip() or guard
    return "$input | & bash '" + target.replace("'", "''") + "'; exit $LASTEXITCODE"


def ok(msg):
    print("  ok    " + msg)


def note(msg):
    print("  note  " + msg)


def fail(msg):
    print("  FAIL  " + msg)
    PROBLEMS.append(msg)


def load_json(path):
    """The parsed object, {} when the file is absent or empty, None when it is unsafe to rewrite."""
    if not os.path.exists(path):
        return {}

    def no_repeats(pairs):
        keys = [k for k, _ in pairs]
        if len(keys) != len(set(keys)):
            raise ValueError("repeated key")
        return dict(pairs)

    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        data = json.loads(text, object_pairs_hook=no_repeats) if text.strip() else {}
    except Exception:
        return None
    if not isinstance(data, dict) or not os.access(path, os.W_OK):
        return None
    return data


def write_atomic(path, text, newline=None):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    real = os.path.realpath(path)
    if os.path.exists(real):
        shutil.copy2(
            real,
            path + ".bak-" + time.strftime("%Y%m%d-%H%M%S") + "-" + str(os.getpid()),
        )
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(real) or folder, prefix=".asc-")
    with os.fdopen(fd, "w", encoding="utf-8", newline=newline) as f:
        f.write(text)
    if os.path.exists(real):
        shutil.copymode(real, tmp)
    os.replace(tmp, real)


def events(tool):
    """(event key, style) pairs this tool's file carries. Copilot carries its own form and the Claude form VS Code reads."""
    spec = SPECS[tool]
    if spec["style"] == "copilot":
        return [("preToolUse", "copilot"), ("PreToolUse", "vscode")]
    return [(spec["event"], spec["style"])]


def new_entry(tool, style, cmd):
    spec = SPECS[tool]
    if style == "nested":
        key, value = spec["timeout"]
        return {
            "matcher": spec["matcher"],
            "hooks": [{"type": "command", "command": cmd, key: value}],
        }
    if style == "copilot":
        return {
            "type": "command",
            "bash": cmd,
            "powershell": ps_cmd(tool, guard_of(cmd)),
            "timeoutSec": 120,
        }
    if style == "vscode":
        return {"type": "command", "command": cmd, "timeout": 120}
    if tool == "windsurf":
        return {"command": cmd, "show_output": True}
    return {"command": cmd, "timeout": 120}


def guard_of(cmd):
    """The guard path inside a bash command line this installer wrote."""
    if cmd.startswith("bash '") and cmd.endswith("'"):
        return cmd[6:-1].replace("'\\''", "'")
    return cmd[5:] if cmd.startswith("bash ") else cmd


def is_ours(item, cmd, guard):
    if not isinstance(item, dict):
        return False
    c = str(item.get("command", item.get("bash", ""))).strip()
    return c in (cmd, "bash " + guard, 'bash "' + guard + '"', "bash '" + guard + "'")


def ours_in(style, groups, cmd, guard):
    if style == "nested":
        return [
            h
            for g in groups
            for h in (g.get("hooks") if isinstance(g.get("hooks"), list) else [])
            if is_ours(h, cmd, guard)
        ]
    return [g for g in groups if is_ours(g, cmd, guard)]


def matcher_hits(m, name):
    if m in (None, "", "*"):
        return True
    try:
        return re.fullmatch(str(m), name) is not None
    except re.error:
        return False


def dispatches(tool, style, group, h):
    """True when the tool would run this handler for a shell call and give it time to finish."""
    spec = SPECS[tool]
    if style == "nested" and not all(
        matcher_hits(group.get("matcher"), t) for t in spec.get("tools", (spec["matcher"],))
    ):
        return False
    if style in ("nested", "copilot", "vscode") and h.get("type", "command") != "command":
        return False
    # Qwen requires the type, and reads a command timeout of 1000 or more as milliseconds
    if tool == "qwen" and h.get("type") != "command":
        return False
    if h.get("async") not in (None, False):
        return False
    if tool == "cursor" and (
        h.get("type", "command") != "command"
        or not all(matcher_hits(h.get("matcher"), c) for c in ("fastlane deliver", "eas submit --platform ios", "xcrun altool --upload-app"))
    ):
        return False
    shell_tools = {"copilot": ("bash", "powershell"), "vscode": ("runInTerminal", "run_in_terminal")}.get(style)
    if shell_tools and "matcher" in h and not all(matcher_hits(h.get("matcher"), t) for t in shell_tools):
        return False
    if tool == "windsurf":
        return True
    if tool == "auggie" and not (
        str(h.get("command", "")).endswith(".sh") and os.access(str(h.get("command", "")), os.X_OK)
    ):
        return False
    if style == "copilot":
        ps = h.get("powershell")
        if ps != ps_cmd(tool, guard_of(str(h.get("bash", "")))):
            return False
    key, want = {"nested": spec.get("timeout"), "copilot": ("timeoutSec", 120)}.get(
        style
    ) or ("timeout", 120)
    t = h.get(key)
    if not isinstance(t, (int, float)) or isinstance(t, bool):
        return False
    if tool == "qwen" and t >= 1000:
        t = t / 1000
    return t >= want


def live_in(tool, style, groups, cmd, guard):
    """Our handlers that would actually run, the ones doctor may certify."""
    if style == "nested":
        return [
            h
            for g in groups
            for h in (g.get("hooks") if isinstance(g.get("hooks"), list) else [])
            if is_ours(h, cmd, guard) and dispatches(tool, style, g, h)
        ]
    return [g for g in groups if is_ours(g, cmd, guard) and dispatches(tool, style, None, g)]


def without_ours(style, groups, cmd, guard):
    """The groups with every handler of ours removed, dropping a group only we filled."""
    if style != "nested":
        return [g for g in groups if not is_ours(g, cmd, guard)]
    kept = []
    for g in groups:
        hs = g.get("hooks") if isinstance(g.get("hooks"), list) else []
        mine = [h for h in hs if is_ours(h, cmd, guard)]
        if mine:
            g["hooks"] = [h for h in hs if not is_ours(h, cmd, guard)]
            if not g["hooks"]:
                continue
        kept.append(g)
    return kept


def container(lay, data):
    """The object that holds the event lists, created if missing. None when the shape is wrong."""
    if not lay["wrap"]:
        return data
    hooks = data.setdefault("hooks", {})
    return hooks if isinstance(hooks, dict) else None


def plugin_source(guard):
    return (
        OPENCODE_HEADER
        + 'import { spawnSync } from "node:child_process";\n'
        + 'import { existsSync } from "node:fs";\n\n'
        "const wslInitText = /WslRegisterDistribution|0x8007019e|wsl\\.dll|Windows Subsystem for Linux (has no installed distributions|optional component is not enabled|instance has terminated)|error: (0x80370102|WSL 2 requires an update to its kernel component)/i;\n"
        "const pathDirs = (s) => {\n"
        "  const out = []; let cur = \"\", quoted = false;\n"
        "  for (const ch of s) {\n"
        "    if (ch === '\"') quoted = !quoted;\n"
        "    else if (ch === \";\" && !quoted) { out.push(cur); cur = \"\"; }\n"
        "    else cur += ch;\n"
        "  }\n"
        "  out.push(cur);\n"
        "  return out;\n"
        "};\n"
        "const normFolder = (d) => {\n"
        "  // Windows rules, so a UNC //server/share root and a C: drive survive\n"
        "  const s = d.trim().replace(/\\\\/g, \"/\");\n"
        "  const unc = /^\\/\\/[^/]/.test(s);\n"
        "  const keep = unc ? 3 : 1;\n"
        "  const out = [];\n"
        "  for (const part of s.replace(/\\/+/g, \"/\").split(\"/\")) {\n"
        "    if (part === \".\" || (part === \"\" && out.length)) continue;\n"
        "    if (part === \"..\") { if (out.length > keep) out.pop(); } else out.push(part);\n"
        "  }\n"
        "  return (unc ? \"/\" : \"\") + out.join(\"/\");\n"
        "};\n"
        "const folderKey = (d) => normFolder(d).toLowerCase();\n"
        "const isGitBash = (dir) => {\n"
        "  // Git Bash by install shape, so a portable or custom Git root counts too\n"
        "  const raw = normFolder(dir);\n"
        "  const low = raw.toLowerCase();\n"
        "  let root, other;\n"
        "  if (low.endsWith(\"/usr/bin\")) { root = raw.slice(0, -8); other = \"/bin/bash.exe\"; }\n"
        "  else if (low.endsWith(\"/bin\")) { root = raw.slice(0, -4); other = \"/usr/bin/bash.exe\"; }\n"
        "  else return false;\n"
        "  return [other, \"/mingw64/bin/git.exe\", \"/cmd/git.exe\"].filter((t) => existsSync(root + t)).length >= 2;\n"
        "};\n"
        "const processCwd = () => { try { return process.cwd(); } catch { return \"\"; } };\n"
        "const bashCommand = (directory) => {\n"
        "  if (process.platform !== \"win32\") return \"bash\";\n"
        "  // Windows looks in the current folder before PATH, so a project bash.exe there is passed over\n"
        "  const shadows = [directory, processCwd()].filter((d) => d && existsSync(d + \"/bash.exe\") && !isGitBash(d)).map(folderKey);\n"
        "  const launchers = [folderKey((process.env.SystemRoot || process.env.windir || \"C:/Windows\") + \"/System32\")];\n"
        "  if (process.env.LOCALAPPDATA) launchers.push(folderKey(process.env.LOCALAPPDATA + \"/Microsoft/WindowsApps\"));\n"
        "  for (const raw of pathDirs(process.env.PATH || process.env.Path || \"\")) {\n"
        "    const d = raw.trim();\n"
        "    if (!d || shadows.includes(folderKey(d)) || !existsSync(d + \"/bash.exe\")) continue;\n"
        "    if (!launchers.includes(folderKey(d))) return shadows.length ? d + \"/bash.exe\" : \"bash\";\n"
        "    break;\n"
        "  }\n"
        "  const bases = [process.env.ProgramFiles, process.env[\"ProgramFiles(x86)\"]];\n"
        "  if (process.env.LOCALAPPDATA) bases.push(process.env.LOCALAPPDATA + \"/Programs\");\n"
        "  for (const b of bases) {\n"
        "    if (!b) continue;\n"
        "    for (const sub of [\"Git/bin\", \"Git/usr/bin\"]) {\n"
        "      const p = b + \"/\" + sub + \"/bash.exe\";\n"
        "      if (existsSync(p)) return p;\n"
        "    }\n"
        "  }\n"
        "  return \"bash\";\n"
        "};\n"
        "\n"

        "export const AppStoreCompliance = async ({ directory }) => ({\n"
        '  "tool.execute.before": async (input, output) => {\n'
        '    if (input.tool !== "bash") return;\n'
        "    const command = output && output.args ? output.args.command : undefined;\n"
        '    if (typeof command !== "string") return;\n'
        "    // OpenCode loads both plugin folders, so a call one copy already checked is skipped by the other.\n"
        "    const seen = (globalThis.__appStoreComplianceSeen ||= new WeakSet());\n"
        "    if (seen.has(output)) return;\n"
        "    seen.add(output);\n"
        '    const r = spawnSync(bashCommand(directory), [' + json.dumps(guard) + "], {\n"
        '      input: JSON.stringify({ tool_name: "Bash", tool_input: { command }, cwd: directory }),\n'
        '      encoding: "utf8", timeout: 120000, cwd: directory,\n'
        "    });\n"
        '    if (r.status === 2) throw new Error((r.stdout || "") + (r.stderr || "") || "Blocked by the App Store compliance guard.");\n'
        '    const wslInit = process.platform === \"win32\" && r.status === 1 && wslInitText.test(((r.stdout || "") + (r.stderr || "")).split(String.fromCharCode(0)).join(""));\n'
        "    if (r.error || wslInit || (r.status !== 0 && r.status !== 1)) {\n"
        '      const why = "The App Store compliance guard could not run (" + (r.error ? r.error.message : wslInit ? "the WSL launcher failed to start instead of running the guard" : "exit " + r.status) + "). Run install.sh --tool opencode doctor.";\n'
        '      if (/fastlane|eas |xcrun|altool|notarytool|transporter|gradle|bundletool|xcodebuild|flutter|expo|capacitor|cap |cordova|ionic|unity|dotnet|tauri|npm|pnpm|yarn|bun |make|turbo|nx |lerna/i.test(command.replace(/[\\\\\\x27"`]/g, "").replace(/\\s+/g, " "))) throw new Error(why);\n'
        '      console.error(why);\n'
        '    }\n'
        "  },\n"
        "});\n"
    )


def legacy_plugin(lay):
    """OpenCode before 1.0 loads plugin/, current OpenCode loads plugins/. The plugin goes in both."""
    return os.path.join(
        os.path.dirname(os.path.dirname(lay["config"])),
        "plugin",
        os.path.basename(lay["config"]),
    )


def owned_plugin(path):
    # A symlink counts when the file it points to is the installer's plugin.
    if not os.path.isfile(path):
        return False
    try:
        # utf-8-sig drops a byte order mark an editor may add. The header may sit below a line the
        # person added, such as a @ts-check directive, so it is looked for near the top, not at byte 0.
        with open(path, encoding="utf-8-sig") as f:
            return OPENCODE_HEADER in f.read(65536).replace("\r\n", "\n")
    except (OSError, UnicodeError):
        return False


def kimi_block(cmd):
    return (
        "\n".join(
            [
                KIMI_BEGIN,
                "[[hooks]]",
                'event = "PreToolUse"',
                'matcher = "^Bash$"',
                "command = " + json.dumps(cmd),
                "timeout = 120",
                KIMI_END,
            ]
        )
        + "\n"
    )


def kimi_bounds(text):
    """Offsets for a single complete managed block, or None when no markers exist."""
    begin, end = map(re.escape, (KIMI_BEGIN, KIMI_END))
    markers = list(re.finditer(r"^[ \t]*(" + begin + "|" + end + r")[^\r\n]*(?:\r?\n|$)", text, re.M))
    if not markers:
        return None
    if [m.group(1) for m in markers] != [KIMI_BEGIN, KIMI_END]:
        raise ValueError("incomplete or ambiguous managed hook markers")
    first, last = markers
    return first.start(), first.end(), last.start(), last.end()


def kimi_entry(text, bounds):
    """The [[hooks]] table inside our marked block, or {} when it does not parse."""
    _, start, end, _ = bounds
    content = text[start:end]
    try:
        import tomllib

        hooks = tomllib.loads(content).get("hooks")
        return hooks[0] if isinstance(hooks, list) and hooks and isinstance(hooks[0], dict) else {}
    except ImportError:
        out = {}
        for line in content.splitlines():
            k, eq, v = line.partition("=")
            if eq:
                try:
                    out[k.strip()] = json.loads(v.strip())
                except ValueError:
                    return {}
        return out
    except Exception:
        return {}


def kimi_live(h):
    """True when Kimi would run this handler before a shell command and give it time to finish."""
    if not h or h.get("event") != "PreToolUse" or not isinstance(h.get("command"), str):
        return False
    # Kimi accepts only these four keys and an integer timeout up to 600, and refuses the whole config otherwise
    if set(h) - {"event", "matcher", "command", "timeout"}:
        return False
    t = h.get("timeout")
    ok_time = isinstance(t, int) and not isinstance(t, bool) and 120 <= t <= 600
    return ok_time and matcher_hits(h.get("matcher"), "Bash")


def command_text(tool, guard):
    with open(
        os.path.join(REPO, "agent-os", "commands", "launchtower-audit.md"),
        encoding="utf-8",
    ) as f:
        md = f.read()
    md = md.replace("~/.claude/hooks/" + GUARD_NAME, shown(guard)).replace(
        "~/.claude/skills/app-store-compliance", shown(skill_dir(tool))
    )
    if tool == "opencode":
        return md
    head, _, body = md.partition("\n---\n")
    desc = head.split("description:", 1)[-1].strip()
    body = (
        body.replace('\\', '\\\\').replace('"""', "'''")
        + "\n\nThe target project is {{args}}. When it is empty, use the current folder.\n"
    )
    return "description = " + json.dumps(desc) + '\nprompt = """\n' + body + '"""\n'


def manual_block(tool, lay, cmd):
    if tool == "opencode":
        return plugin_source(cmd)
    if tool == "kimi":
        return (
            "\nAppend this to "
            + shown(lay["config"])
            + " yourself.\n\n"
            + kimi_block(cmd)
        )
    if tool == "kiro":
        return (
            "\nMerge this hook into the \"hooks\" list of "
            + shown(lay["config"])
            + " yourself.\n\n"
            + json.dumps(kiro_entry(cmd), indent=2)
            + "\n"
        )
    events_map = {ev: [new_entry(tool, st, cmd)] for ev, st in events(tool)}
    data = {"hooks": events_map} if lay["wrap"] else events_map
    if tool == "gemini":
        data["tools"] = {"enableHooks": True}
    if tool in ("cursor", "copilot", "copilot-repo"):
        data["version"] = 1
    return (
        "\nMerge this into "
        + shown(lay["config"])
        + " yourself.\n\n"
        + json.dumps(data, indent=2)
        + "\n"
    )


def register(tool, lay, guard, dry):
    cmd = hook_cmd(tool, guard)
    style = SPECS[tool]["style"]
    if style == "plugin":
        if dry:
            print(
                "  would write the OpenCode plugin "
                + shown(lay["config"])
                + " and "
                + shown(legacy_plugin(lay))
            )
            return True
        for path in (lay["config"], legacy_plugin(lay)):
            write_atomic(path, plugin_source(guard))
        ok(
            "plugin written to "
            + shown(lay["config"])
            + " and "
            + shown(legacy_plugin(lay))
        )
        return True
    if style == "toml":
        return register_kimi(lay, cmd, dry)
    if style == "kiro":
        return register_kiro(lay, cmd, dry)
    data = load_json(lay["config"])
    if data is None:
        fail(
            shown(lay["config"])
            + " is not valid JSON, repeats a key, is read-only, or has an unexpected shape. It was not changed."
        )
        print(manual_block(tool, lay, cmd))
        return False
    fixed = False
    if tool in ("cursor", "copilot", "copilot-repo") and "version" not in data:
        data["version"] = 1
        fixed = True
    if tool == "cursor" and not (type(data.get("version")) is int and data.get("version") >= 1):
        data["version"] = 1
        fixed = True
    # Copilot rejects the whole hooks file unless version is the number 1, and true is not 1
    if tool in ("copilot", "copilot-repo") and not (type(data.get("version")) is int and data.get("version") == 1):
        data["version"] = 1
        fixed = True
    if tool == "gemini" and not isinstance(data.setdefault("tools", {}), dict):
        fail(
            shown(lay["config"])
            + " has a tools key that is not an object. It was not changed."
        )
        print(manual_block(tool, lay, cmd))
        return False
    box = container(lay, data)
    changed = fixed
    old_guard = legacy_guard(lay)
    old_cmd = hook_cmd(tool, old_guard)
    for ev, st in events(tool):
        groups = box.setdefault(ev, []) if isinstance(box, dict) else None
        if not isinstance(groups, list) or not all(isinstance(g, dict) for g in groups):
            fail(
                shown(lay["config"])
                + " has hooks with an unexpected shape. It was not changed."
            )
            print(manual_block(tool, lay, cmd))
            return False
        if ours_in(st, groups, old_cmd, old_guard):
            # An entry under the old name is replaced by the new one in the same write, never left beside it.
            groups[:] = without_ours(st, groups, old_cmd, old_guard)
            changed = True
        if not live_in(tool, st, groups, cmd, guard):
            # An entry of ours that would never run is replaced, never left beside the new one.
            groups[:] = without_ours(st, groups, cmd, guard)
            groups.append(new_entry(tool, st, cmd))
            changed = True
    if tool == "gemini" and data["tools"].get("enableHooks") is not True:
        data["tools"]["enableHooks"] = (
            True  # Gemini CLI before 0.26 runs no hook without this
        )
        changed = True
    if not changed:
        ok("hook already registered in " + shown(lay["config"]))
        return True
    if dry:
        print(
            "  would add the hook entry to "
            + shown(lay["config"])
            + ", keeping every other key, with a backup"
        )
        return True
    write_atomic(lay["config"], json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    ok(
        "hook added to "
        + shown(lay["config"])
        + " (a backup sits next to it when the file already existed)"
    )
    return True


KIMI_KEY = r"""(?:hooks|"hooks"|'hooks')"""


def kimi_hooks_taken(text):
    """True when the file already defines hooks as a key or a table, which a [[hooks]] block cannot join."""
    t = text.replace("\r", "")
    return bool(
        re.search(r"^[ \t]*" + KIMI_KEY + r"[ \t]*[=.]", t, re.M)
        or re.search(r"^[ \t]*\[[ \t]*" + KIMI_KEY + r"[ \t]*[\].]", t, re.M)
        or re.search(r'^[ \t]*\[?[ \t]*"[^"\n]*\\[uU]', t, re.M)
    )


def toml_still_valid(before, after):
    """False when a file that parsed before no longer parses. True when no TOML parser is available."""
    try:
        import tomllib
    except ImportError:
        return True
    try:
        tomllib.loads(before)
    except Exception:
        return True
    try:
        tomllib.loads(after)
    except Exception:
        return False
    return True


def register_kimi(lay, cmd, dry):
    path = lay["config"]
    text = ""
    if os.path.exists(path):
        if not os.access(path, os.W_OK):
            fail(shown(path) + " is read-only. It was not changed.")
            print(manual_block("kimi", lay, cmd))
            return False
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
    nl = "\r\n" if "\r\n" in text else "\n"
    try:
        bounds = kimi_bounds(text)
    except ValueError:
        fail(shown(path) + " has incomplete or ambiguous managed hook markers. It was not changed.")
        return False
    if bounds is not None:
        h = kimi_entry(text, bounds)
        if kimi_live(h) and h.get("command") == cmd:
            ok("hook already registered in " + shown(path))
            return True
        if dry:
            print("  would rewrite the guard block in " + shown(path) + ", with a backup")
            return True
        start, _, _, end = bounds
        repaired = text[:start] + kimi_block(cmd).replace("\n", nl) + text[end:]
        if kimi_hooks_taken(text[:start] + text[end:]) or not toml_still_valid(text, repaired):
            fail(shown(path) + " defines hooks another way, so the guard block cannot be repaired. It was not changed.")
            print(manual_block("kimi", lay, cmd))
            return False
        write_atomic(path, repaired, newline="")
        ok("guard block repaired in " + shown(path) + " (a backup sits next to it)")
        return True
    if kimi_hooks_taken(text):
        fail(shown(path) + " defines hooks inline, so a [[hooks]] block cannot be added. It was not changed.")
        print(manual_block("kimi", lay, cmd))
        return False
    if dry:
        print(
            "  would append one [[hooks]] block to "
            + shown(path)
            + ", keeping everything else, with a backup"
        )
        return True
    sep = "" if not text or text.endswith(nl + nl) else (nl if text.endswith(nl) else nl + nl)
    if not toml_still_valid(text, text + sep + kimi_block(cmd).replace("\n", nl)):
        fail(shown(path) + " would not stay valid TOML with a [[hooks]] block. It was not changed.")
        print(manual_block("kimi", lay, cmd))
        return False
    write_atomic(path, text + sep + kimi_block(cmd).replace("\n", nl), newline="")
    os.makedirs(lay["hooks"], exist_ok=True)
    with open(os.path.join(lay["hooks"], KIMI_SEP_FILE), "w", encoding="utf-8") as f:
        f.write(json.dumps(sep))
    ok(
        "hook appended to "
        + shown(path)
        + " (a backup sits next to it when the file already existed)"
    )
    return True


# Kiro keeps a standalone hook file: {"version":"v1","hooks":[ {name,trigger,matcher,action:{type,command},...} ]}.
# The hooks value is a flat list of self-describing entries, not the event-keyed map the other JSON tools use,
# so Kiro gets its own register/unregister/check, as Kimi (TOML) and OpenCode (plugin) do.
# Kiro's shell tool IDs. A matcher must reach all of them, so a narrower one is replaced. Kiro CLI 3.6.1 on macOS sends
# execute_bash; execute_pwsh and execute_cmd are the Windows ones (kiro.dev/docs/hooks). shell is a category, not an ID.
KIRO_TOOLS = ("execute_bash", "execute_pwsh", "execute_cmd")
KIRO_MATCHER = "^(shell|execute_bash|execute_pwsh|execute_cmd)$"


def kiro_entry(cmd):
    return {
        "name": "app-store-compliance",
        "trigger": "PreToolUse",
        "matcher": KIRO_MATCHER,
        "action": {"type": "command", "command": cmd},
        "timeout": 120,
        "enabled": True,
    }


def kiro_is_ours(h, cmd, guard):
    if not isinstance(h, dict):
        return False
    a = h.get("action")
    c = str(a.get("command", "")).strip() if isinstance(a, dict) else ""
    return c in (cmd, "bash " + guard, 'bash "' + guard + '"', "bash '" + guard + "'")


# Kiro selectors that cover every built-in shell tool: the shell category and all built-in tools (kiro.dev/docs/hooks/types)
KIRO_SHELL_SELECTORS = ("shell", "@builtin")


def kiro_hits(m, tool_id):
    """Kiro's own rule. No matcher means every tool, a regex may match anywhere in the ID, and * ? are wildcards."""
    if m is None or m in ("", "*"):
        return True
    if not isinstance(m, str):
        return False
    try:
        if re.search(m, tool_id):
            return True
    except re.error:
        pass
    return fnmatch.fnmatchcase(tool_id, m)


def kiro_matcher_ok(m):
    """True when Kiro would run this matcher for every shell tool."""
    return m in KIRO_SHELL_SELECTORS or all(kiro_hits(m, t) for t in KIRO_TOOLS)


def kiro_timeout_ok(t):
    # 0 disables Kiro's timeout. A missing one defaults to 60s, too short for the guard, so ours sets 120.
    return isinstance(t, (int, float)) and not isinstance(t, bool) and (t == 0 or t >= 120)


def kiro_live(h):
    """True when Kiro would run this hook before a shell command and give it time to finish."""
    if not isinstance(h, dict) or h.get("trigger") != "PreToolUse" or h.get("enabled") is False:
        return False
    a = h.get("action")
    if not isinstance(a, dict) or a.get("type") != "command" or not isinstance(a.get("command"), str):
        return False
    return kiro_matcher_ok(h.get("matcher")) and kiro_timeout_ok(h.get("timeout"))


def kiro_repair(h, cmd):
    """Makes our entry runnable in place, changing only the fields that stop it and keeping every other one."""
    h["trigger"] = "PreToolUse"
    a = h.get("action") if isinstance(h.get("action"), dict) else {}
    a.update({"type": "command", "command": cmd})
    h["action"] = a
    if h.get("enabled") is False:
        h["enabled"] = True
    if not kiro_matcher_ok(h.get("matcher")):
        h["matcher"] = KIRO_MATCHER
    if not kiro_timeout_ok(h.get("timeout")):
        h["timeout"] = 120


def register_kiro(lay, cmd, dry):
    guard = guard_of(cmd)
    data = load_json(lay["config"])
    if data is None:
        fail(
            shown(lay["config"])
            + " is not valid JSON, repeats a key, is read-only, or has an unexpected shape. It was not changed."
        )
        print(manual_block("kiro", lay, cmd))
        return False
    changed = False
    if data.get("version") != "v1":
        data["version"] = "v1"  # Kiro reads the versioned standalone schema
        changed = True
    hooks = data.setdefault("hooks", [])
    if not isinstance(hooks, list) or not all(isinstance(h, dict) for h in hooks):
        fail(shown(lay["config"]) + " has a hooks value with an unexpected shape. It was not changed.")
        print(manual_block("kiro", lay, cmd))
        return False
    old_guard = legacy_guard(lay)
    old_cmd = hook_cmd("kiro", old_guard)
    if any(kiro_is_ours(h, old_cmd, old_guard) for h in hooks):
        hooks[:] = [h for h in hooks if not kiro_is_ours(h, old_cmd, old_guard)]
        changed = True
    ours = [h for h in hooks if kiro_is_ours(h, cmd, guard)]
    if not any(kiro_live(h) for h in ours):
        if ours:
            # Repair the first entry of ours in place so the person's own fields survive, and drop any duplicate.
            kiro_repair(ours[0], cmd)
            hooks[:] = [h for h in hooks if h is ours[0] or not kiro_is_ours(h, cmd, guard)]
        else:
            hooks.append(kiro_entry(cmd))
        changed = True
    if not changed:
        ok("hook already registered in " + shown(lay["config"]))
        return True
    if dry:
        print(
            "  would write the standalone hook file "
            + shown(lay["config"])
            + ", keeping every other key, with a backup"
        )
        return True
    write_atomic(lay["config"], json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    ok(
        "hook added to "
        + shown(lay["config"])
        + " (a backup sits next to it when the file already existed)"
    )
    return True


def unregister_kiro(lay, guard):
    cmd = hook_cmd("kiro", guard)
    data = load_json(lay["config"])
    if data is None:
        return False
    hooks = data.get("hooks")
    if not isinstance(hooks, list):
        return True
    kept = [h for h in hooks if not (isinstance(h, dict) and kiro_is_ours(h, cmd, guard))]
    if len(kept) == len(hooks):
        return True
    if not kept and set(data) <= {"version", "hooks"}:
        os.remove(lay["config"])
        return True
    data["hooks"] = kept
    write_atomic(lay["config"], json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return True


def check_kiro(lay, guard, app):
    cmd = hook_cmd("kiro", guard)
    data = load_json(lay["config"]) or {}
    if data.get("version") != "v1":
        fail("version is not \"v1\" in " + shown(lay["config"]) + ", so Kiro rejects the standalone hook file")
    hooks = data.get("hooks") if isinstance(data.get("hooks"), list) else []
    ours = [h for h in hooks if isinstance(h, dict) and kiro_is_ours(h, cmd, guard)]
    live = [h for h in ours if kiro_live(h)]
    if not live:
        if ours:
            fail(
                "the hook in " + shown(lay["config"])
                + " names the guard but would never run it. Check its trigger, matcher, action and timeout, or run install again"
            )
        else:
            fail("no PreToolUse hook entry for the guard in " + shown(lay["config"]))
        return
    ok("hook registered in " + shown(lay["config"]))
    prove(live[0]["action"]["command"], "kiro", "kiro", app, app)


def unregister(tool, lay, guard):
    cmd = hook_cmd(tool, guard)
    style = SPECS[tool]["style"]
    if style == "plugin":
        for path in (lay["config"], legacy_plugin(lay)):
            # A symlink is removed as before. Removing a link never deletes the file it points to.
            if owned_plugin(path) or os.path.islink(path):
                os.remove(path)
        return True
    if style == "kiro":
        return unregister_kiro(lay, guard)
    if not os.path.exists(lay["config"]):
        return True
    if style == "toml":
        with open(lay["config"], encoding="utf-8", newline="") as f:
            text = f.read()
        try:
            bounds = kimi_bounds(text)
        except ValueError:
            fail(shown(lay["config"]) + " has incomplete or ambiguous managed hook markers. Installed files were kept.")
            raise SystemExit(1)
        if bounds is None:
            return True
        start, _, _, end = bounds
        before, after = text[:start], text[end:]
        sep_file = os.path.join(lay["hooks"], KIMI_SEP_FILE)
        try:
            with open(sep_file, encoding="utf-8") as f:
                sep = json.loads(f.read() or '""')
        except (OSError, ValueError):
            sep = ""
        sep = "\n" * sep if isinstance(sep, int) else (sep if isinstance(sep, str) else "")
        # Drop only the newlines the install added in front of a block it appended at the end.
        if sep and not after and before.endswith(sep):
            before = before[: -len(sep)]
        write_atomic(lay["config"], before + after, newline="")
        if os.path.exists(sep_file):
            os.remove(sep_file)
        return True
    data = load_json(lay["config"])
    if data is None:
        return False
    box = data.get("hooks") if lay["wrap"] else data
    if not isinstance(box, dict):
        return lay["wrap"] and "hooks" not in data
    changed = False
    for ev, st in events(tool):
        if ev not in box:
            continue
        groups = box[ev]
        if not isinstance(groups, list) or not all(isinstance(g, dict) for g in groups):
            return False
        if st == "nested" and any(not isinstance(g.get("hooks", []), list) for g in groups):
            return False
        if not ours_in(st, groups, cmd, guard):
            continue
        kept = without_ours(st, groups, cmd, guard)
        if kept:
            box[ev] = kept
        else:
            box.pop(ev)
        changed = True
    if not changed:
        return True
    if lay["wrap"] and not box:
        data.pop("hooks")
    if tool in ("copilot", "copilot-repo", "grok") and set(data) <= {"version"}:
        os.remove(lay["config"])
        return True
    write_atomic(lay["config"], json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return True


def read_owners(tool):
    try:
        with open(os.path.join(skill_dir(tool), ".installed-by"), encoding="utf-8") as f:
            return {line.strip() for line in f if line.strip() in TOOLS}
    except OSError:
        return set()


def write_owners(tool, owners):
    """Replaces .installed-by in one step, so a reader never sees it empty or half written."""
    sk = skill_dir(tool)
    fd, tmp = tempfile.mkstemp(dir=sk, prefix=".asc-owners-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(sorted(owners)) + "\n")
    os.replace(tmp, os.path.join(sk, ".installed-by"))


def read_guards(tool):
    """Every installed guard path and its tool, so two folders of one tool each own the skill."""
    out = {}
    try:
        with open(os.path.join(skill_dir(tool), ".guards"), encoding="utf-8") as f:
            for line in f:
                t, tab, path = line.rstrip("\n").partition("\t")
                if tab and t in TOOLS and path:
                    out[path] = t
    except OSError:
        pass
    return out


def write_guards(tool, guards):
    sk = skill_dir(tool)
    fd, tmp = tempfile.mkstemp(dir=sk, prefix=".asc-guards-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("".join(guards[g] + "\t" + g + "\n" for g in sorted(guards)))
    os.replace(tmp, os.path.join(sk, ".guards"))


def repo_payload_dir(lay):
    return os.path.join(lay["hooks"], "launchtower")


def payload_path(root, relative):
    """Only paths inside this payload can be owned or removed, including through symlinks."""
    if os.path.islink(root) or not isinstance(relative, str) or "\\" in relative:
        return None
    parts = relative.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    if parts[0] not in PAYLOAD_DIRS and relative not in ("SKILL.md", "VERSION", ".citation-allowlist"):
        return None
    path = root
    for part in parts:
        path = os.path.join(path, part)
        if os.path.islink(path):
            return None
    if os.path.commonpath((os.path.realpath(root), os.path.realpath(path))) != os.path.realpath(root):
        return None
    return path


def file_digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def read_repo_payload(root, manifest_name=REPO_PAYLOAD_MANIFEST):
    if os.path.islink(root) or os.path.islink(os.path.join(root, manifest_name)):
        return None
    try:
        with open(os.path.join(root, manifest_name), encoding="utf-8") as f:
            manifest = json.load(f)
        files = manifest["files"]
        if manifest.get("format") != 1 or not isinstance(files, dict) or not files:
            return None
        if any(not payload_path(root, p) or not isinstance(d, str) or not re.fullmatch(r"[0-9a-f]{64}", d)
               for p, d in files.items()):
            return None
        return files
    except (OSError, ValueError, KeyError, TypeError):
        return None


def remove_owned_payload(root, files):
    """Keep untracked files and local edits, and prune only parents of removed files."""
    for relative, digest in files.items():
        path = payload_path(root, relative)
        if not path or not os.path.isfile(path) or os.path.islink(path):
            continue
        if file_digest(path) != digest:
            note("keeping locally changed payload file " + shown(path))
            continue
        os.remove(path)
        parent = os.path.dirname(path)
        while parent != root:
            try:
                os.rmdir(parent)
            except OSError:
                break
            parent = os.path.dirname(parent)


def save_local_file(target):
    fd, backup = tempfile.mkstemp(dir=os.path.dirname(target), prefix=os.path.basename(target) + ".bak-")
    os.close(fd)
    shutil.copy2(target, backup)
    note("local file saved at " + shown(backup))


def copy_preserving_local(source, target, owned_digest=None):
    """Back up a collision or local edit before refreshing a distributed file."""
    if os.path.exists(target):
        current = file_digest(target)
        if current != file_digest(source) and current != owned_digest:
            save_local_file(target)
    shutil.copy2(source, target)


def copy_repo_payload(lay):
    """Merge the private repository payload without replacing the user's directories."""
    root = repo_payload_dir(lay)
    if os.path.islink(root):
        raise ValueError("private repository payload directory must not be a symlink: " + root)
    manifest_path = os.path.join(root, REPO_PAYLOAD_MANIFEST)
    if os.path.islink(manifest_path):
        raise ValueError("repository payload ownership manifest must not be a symlink: " + manifest_path)
    previous = read_repo_payload(root)
    if previous is None and os.path.exists(manifest_path):
        save_local_file(manifest_path)
    previous = previous or {}
    sources = {"SKILL.md": os.path.join(REPO, "agent-os", "skill", "SKILL.md")}
    for name in ("VERSION", ".citation-allowlist"):
        sources[name] = os.path.join(REPO, name)
    for directory in PAYLOAD_DIRS:
        for folder, dirs, names in os.walk(os.path.join(REPO, directory)):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in names:
                source = os.path.join(folder, name)
                sources[os.path.relpath(source, REPO).replace(os.sep, "/")] = source
    files = {}
    for relative, source in sources.items():
        target = payload_path(root, relative)
        if not target or os.path.islink(target):
            raise ValueError("repository payload path is not a private file: " + relative)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        copy_preserving_local(source, target, previous.get(relative))
        files[relative] = file_digest(target)
    remove_owned_payload(root, {p: d for p, d in previous.items() if p not in files})
    # This is ownership bookkeeping, so a new install does not accumulate bookkeeping backups.
    fd, tmp = tempfile.mkstemp(dir=root, prefix=".asc-payload-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"format": 1, "files": files}, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, manifest_path)


def copy_payload(tool, lay, guard):
    if tool != "copilot-repo":
        sk = skill_dir(tool)
        os.makedirs(sk, exist_ok=True)
        shutil.copy2(
            os.path.join(REPO, "agent-os", "skill", "SKILL.md"),
            os.path.join(sk, "SKILL.md"),
        )
        shutil.copy2(
            os.path.join(REPO, ".citation-allowlist"),
            os.path.join(sk, ".citation-allowlist"),
        )
        if os.path.exists(os.path.join(REPO, "VERSION")):
            shutil.copy2(os.path.join(REPO, "VERSION"), os.path.join(sk, "VERSION"))
        for d in PAYLOAD_DIRS:
            shutil.rmtree(os.path.join(sk, d), ignore_errors=True)
            shutil.copytree(
                os.path.join(REPO, d),
                os.path.join(sk, d),
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        write_owners(tool, read_owners(tool) | {tool})
        write_guards(tool, dict(read_guards(tool), **{guard: tool}))
    else:
        copy_repo_payload(lay)
    os.makedirs(lay["hooks"], exist_ok=True)
    source = os.path.join(REPO, "agent-os", "hooks", GUARD_NAME)
    if tool == "copilot-repo":
        if os.path.islink(guard):
            raise ValueError("repository guard must not be a symlink: " + guard)
        copy_preserving_local(source, guard)
    else:
        shutil.copy2(source, guard)
    os.chmod(guard, 0o755)
    if lay["command"]:
        os.makedirs(os.path.dirname(lay["command"]), exist_ok=True)
        with open(lay["command"], "w", encoding="utf-8") as f:
            f.write(command_text(tool, guard))
    ok("guard and private repository payload copied" if tool == "copilot-repo" else "guard, skill and command copied")


def payload_for(tool, style, command, cwd):
    """The exact JSON each tool sends its hook, from each vendor's hook reference."""
    if tool == "gemini":
        return {
            "hook_event_name": "BeforeTool",
            "tool_name": "run_shell_command",
            "tool_input": {"command": command},
            "cwd": cwd,
        }
    if tool == "qwen":
        return {
            "hook_event_name": "PreToolUse",
            "tool_name": "run_shell_command",
            "tool_input": {"command": command},
            "cwd": cwd,
        }
    if tool == "grok":
        return {
            "hookEventName": "PreToolUse",
            "toolName": "run_terminal_command",
            "toolInput": {"command": command},
            "cwd": cwd,
        }
    if tool == "droid":
        return {
            "hook_event_name": "PreToolUse",
            "tool_name": "Execute",
            "tool_input": {"command": command},
            "cwd": cwd,
        }
    if tool == "auggie":
        return {
            "hook_event_name": "PreToolUse",
            "tool_name": "launch-process",
            "tool_input": {"command": command},
            "workspace_roots": [cwd],
        }
    if tool == "cursor":
        return {
            "hook_event_name": "beforeShellExecution",
            "command": command,
            "cwd": cwd,
        }
    if tool == "windsurf":
        return {
            "agent_action_name": "pre_run_command",
            "tool_info": {"command_line": command, "cwd": cwd},
        }
    if style == "copilot":
        return {
            "toolName": "bash",
            "toolArgs": json.dumps({"command": command}),
            "cwd": cwd,
        }
    if style == "vscode":
        return {
            "hook_event_name": "PreToolUse",
            "tool_name": "runInTerminal",
            "tool_input": {"command": command},
            "cwd": cwd,
        }
    if tool == "kimi":
        return {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
    if tool == "kiro":
        return {
            "hook_event_name": "PreToolUse",
            "tool_name": "execute_bash",
            "tool_input": {"command": command},
            "cwd": cwd,
        }
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": cwd,
    }


def sample_app():
    """Only the manifest validator can find a critical risk in this app."""
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "App"))
    with open(os.path.join(d, "App", "Info.plist"), "w") as f:
        f.write("<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>")
    with open(os.path.join(d, "App", "X.swift"), "w") as f:
        f.write(
            'import Foundation\nlet privacyPolicy = "https://example.com/privacy"\n'
        )
    with open(os.path.join(d, "App", "PrivacyInfo.xcprivacy"), "w") as f:
        f.write("<plist><dict><key>NSPrivacyTracking</key><false/>"
                "<key>NSPrivacyCollectedDataTypes</key><array/>"
                "<key>NSPrivacyAccessedAPITypes</key><array/></dict></plist>")
    return d


BACKSLASH = chr(92)

WSL_INIT_FAILURE = re.compile(
    r"WslRegisterDistribution|0x8007019e|wsl\.dll|Windows Subsystem for Linux "
    r"(has no installed distributions|optional component is not enabled|instance has terminated)"
    r"|error: (0x80370102|WSL 2 requires an update to its kernel component)",
    re.I,
)


def _wsl_init_failed(out):
    # wsl.exe can print UTF-16, which reads as text with a NUL after each letter
    return bool(WSL_INIT_FAILURE.search(out.replace(chr(0), "")))


def _norm_folder(path):
    # one spelling per folder, so C:/repo/. and C:/repo compare equal
    # Windows rules, so a UNC //server/share root and a C: drive survive
    return ntpath.normpath(path.strip()).replace("\\", "/").rstrip("/")


def _folder_key(path):
    return _norm_folder(path).lower()


def _is_wsl_launcher(path, environ):
    """True only for the WSL launcher's own folders, the Windows System32 folder and
    the per-user WindowsApps folder, never another folder that shares their name."""
    folder = _folder_key(path).rsplit("/", 1)[0]
    root = environ.get("SystemRoot") or environ.get("windir") or "C:\\Windows"
    launchers = {_folder_key(root + "/System32")}
    local = environ.get("LOCALAPPDATA")
    if local:
        launchers.add(_folder_key(local + "/Microsoft/WindowsApps"))
    return folder in launchers


def _on_windows():
    return os.name == "nt"


def _path_dirs(value):
    out, cur, quoted = [], "", False
    for ch in value:
        if ch == '"':
            quoted = not quoted
        elif ch == ";" and not quoted:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [d.strip() for d in out if d.strip()]


def _is_git_bash_dir(folder, isfile):
    # Git Bash by install shape, so a portable or custom Git root counts too
    raw = _norm_folder(folder)
    low = raw.lower()
    if low.endswith("/usr/bin"):
        root, other = raw[: -len("/usr/bin")], "/bin/bash.exe"
    elif low.endswith("/bin"):
        root, other = raw[: -len("/bin")], "/usr/bin/bash.exe"
    else:
        return False
    # two markers, so one planted git.exe does not pass a project bash.exe
    return sum(isfile(root + t) for t in (other, "/mingw64/bin/git.exe", "/cmd/git.exe")) >= 2


def _process_cwd():
    try:
        return os.getcwd()
    except OSError:
        return None


def bash_executable(which=None, isfile=None, environ=None, name=None, cwds=None, hook_cwd=None):
    """On Windows, another bash in place of the WSL launcher or a non Git Bash current-folder
    bash.exe when one is available, else plain "bash" as before (#2445, #2457)."""
    if (name if name is not None else os.name) != "nt":
        return "bash"
    which = shutil.which if which is None else which
    isfile = os.path.isfile if isfile is None else isfile
    environ = os.environ if environ is None else environ
    cwds = [_process_cwd(), hook_cwd] if cwds is None else cwds
    shadows = {
        _folder_key(c)
        for c in cwds
        if c and isfile(os.path.join(c, "bash.exe")) and not _is_git_bash_dir(c, isfile)
    }
    found = which("bash")
    if found and not shadows and not _is_wsl_launcher(found, environ):
        return "bash"
    if shadows:
        for d in _path_dirs(environ.get("PATH") or environ.get("Path") or ""):
            if _folder_key(d) in shadows:
                continue
            p = os.path.join(d, "bash.exe")
            if isfile(p):
                if _is_wsl_launcher(p, environ):
                    break
                return p
    candidates = []
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        base = environ.get(var)
        if base:
            candidates.append(os.path.join(base, "Git", "bin", "bash.exe"))
            candidates.append(os.path.join(base, "Git", "usr", "bin", "bash.exe"))
    local = environ.get("LOCALAPPDATA")
    if local:
        candidates.append(os.path.join(local, "Programs", "Git", "bin", "bash.exe"))
    for c in candidates:
        if isfile(c):
            return c
    return "bash"


def run_hook(cmd_line, payload, cwd, tool=None):
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("CLAUDE_PROJECT_DIR", "GEMINI_PROJECT_DIR", "AUGMENT_PROJECT_DIR")
    }
    argv = [cmd_line] if tool == "auggie" else [bash_executable(hook_cwd=cwd), "-c", cmd_line]
    try:
        r = subprocess.run(
            argv, input=json.dumps(payload), capture_output=True, text=True,
            cwd=cwd, env=env, timeout=180,
        )
    except OSError as e:
        return 126, str(e)
    out = (r.stdout + r.stderr).strip()
    if r.returncode == 1 and _on_windows() and _wsl_init_failed(out):
        # the WSL launcher failing to start is an interpreter failure (126),
        # not a guard that let the command through with exit 1 (#2445)
        return 126, out
    return r.returncode, out


def run_plugin(plugin, command, cwd):
    """Loads the OpenCode plugin in node and calls its hook the way OpenCode does. None when node is absent."""
    if not shutil.which("node"):
        return None
    js = (
        "const m = await import(process.argv[1]);"
        "const h = await m.AppStoreCompliance({ directory: process.argv[3] });"
        'try { await h["tool.execute.before"]({ tool: "bash" }, { args: { command: process.argv[2] } }); process.exit(0); }'
        "catch (e) { console.error(e.message); process.exit(2); }"
    )
    r = subprocess.run(
        ["node", "--input-type=module", "-e", js, "file://" + plugin, command, cwd],
        capture_output=True,
        text=True,
        timeout=180,
    )
    return r.returncode, (r.stdout + r.stderr).strip()


def verify(tool, lay, guard, repo_dir):
    print("\nChecking the " + SPECS[tool]["name"] + " install.")
    if os.path.isfile(guard):
        ok("guard present at " + shown(guard))
    else:
        fail("guard missing at " + shown(guard))
    sk = repo_payload_dir(lay) if tool == "copilot-repo" else skill_dir(tool)
    if tool == "copilot-repo":
        files = read_repo_payload(sk)
        if files is None:
            fail("private repository payload ownership manifest is missing or invalid at " + shown(sk))
        else:
            missing = [p for p in REQUIRED_PAYLOAD if p not in files]
            missing.extend(p for p in files if not os.path.isfile(os.path.join(sk, p)))
            changed = [p for p, digest in files.items() if os.path.isfile(os.path.join(sk, p))
                       and file_digest(os.path.join(sk, p)) != digest]
            if missing or changed:
                fail("private repository payload is incomplete or changed: " + " ".join(sorted(set(missing + changed))))
            else:
                ok("private repository payload complete at " + shown(sk))
    else:
        missing = [p for p in REQUIRED_PAYLOAD if not os.path.exists(os.path.join(sk, p))]
        if missing:
            fail("skill payload is missing " + " ".join(missing))
        else:
            ok("skill payload complete at " + shown(sk))
        if os.path.isfile(os.path.join(sk, "VERSION")):
            with open(os.path.join(sk, "VERSION")) as f:
                inst = f.read().strip()
            ok("version " + inst)
            repo_v = os.path.join(REPO, "VERSION")
            if os.path.isfile(repo_v):
                with open(repo_v) as f:
                    cur = f.read().strip()
                if cur and cur != inst:
                    note("this checkout is version " + cur + ". Run install.sh --tool " + tool + " again to update.")
    if lay["command"]:
        if os.path.isfile(lay["command"]):
            ok("audit command at " + shown(lay["command"]))
        else:
            fail("audit command missing at " + shown(lay["command"]))
    if legacy_leftovers(tool, lay):
        note(
            "an install under the old StoreGate names is still here. Run install.sh --tool " + tool
            + (" --repo " + repo_dir if repo_dir else "") + " again to replace it"
        )
    app = sample_app()
    try:
        style = SPECS[tool]["style"]
        if style == "plugin":
            check_plugin(lay, app)
        elif style == "toml":
            check_kimi(lay, guard, app)
        elif style == "kiro":
            check_kiro(lay, guard, app)
        else:
            check_hooks(tool, lay, guard, app, repo_dir)
    finally:
        shutil.rmtree(app, ignore_errors=True)
    print("")
    if PROBLEMS:
        extra = " --repo " + repo_dir if repo_dir else ""
        print(
            str(len(PROBLEMS))
            + " problem(s) above. Fix them, then run. bash "
            + os.path.join(REPO, "scripts", "install.sh")
            + " --tool "
            + tool
            + extra
            + " doctor"
        )
        return 1
    if UNVERIFIED:
        print("Installed, but not fully verified. " + "; ".join(UNVERIFIED) + ". Install node and run doctor to verify.")
    else:
        print("Install verified.")
    if tool != "copilot-repo":
        print("Check your app now.   bash " + shown(guard) + ' "/path/to/your/app"')
    print(AFTER[tool])
    return 0


def check_plugin(lay, app):
    for path in (lay["config"], legacy_plugin(lay)):
        if not os.path.isfile(path):
            fail("plugin missing at " + shown(path))
            return
        if not owned_plugin(path):
            fail("plugin at " + shown(path) + " was not created by this installer")
            return
    result = run_plugin(lay["config"], SUBMIT, app)
    if result is None:
        note(
            "node not found, so the plugin was not exercised here. OpenCode runs it with its own runtime."
        )
        UNVERIFIED.append("the OpenCode plugin was not exercised (node not found)")
        return
    rc, out = result
    if rc == 2 and MANIFEST_FIXTURE_RULE in out:
        ok("the plugin stops a submit command")
    else:
        fail("the plugin did not report the validator-only fixture (exit " + str(rc) + ")")
    if run_plugin(lay["config"], "ls -la", app)[0] == 0:
        ok("the plugin lets an ordinary command through")
    else:
        fail("the plugin stopped an ordinary command")


def check_kimi(lay, guard, app):
    try:
        with open(lay["config"], encoding="utf-8") as f:
            text = f.read()
    except OSError:
        text = ""
    try:
        bounds = kimi_bounds(text)
    except ValueError:
        fail(shown(lay["config"]) + " has incomplete or ambiguous managed hook markers")
        return
    if bounds is None:
        fail("no hook block for the guard in " + shown(lay["config"]))
        return
    try:
        import tomllib

        tomllib.loads(text)
        ok(
            "hook registered in "
            + shown(lay["config"])
            + ", and the file still parses as TOML"
        )
    except ImportError:
        ok("hook registered in " + shown(lay["config"]))
    except Exception:
        fail(shown(lay["config"]) + " no longer parses as TOML")
        return
    h = kimi_entry(text, bounds)
    if not kimi_live(h):
        fail(
            "the guard block in "
            + shown(lay["config"])
            + " would not run before a shell command. Check its event, matcher and timeout, or run install again"
        )
        return
    prove(h["command"], "kimi", "toml", app, app)


def check_hooks(tool, lay, guard, app, repo_dir):
    cmd = hook_cmd(tool, guard)
    data = load_json(lay["config"]) or {}
    box = data.get("hooks") if lay["wrap"] else data
    box = box if isinstance(box, dict) else {}
    found_any = False
    for ev, st in events(tool):
        groups = box.get(ev)
        found = live_in(tool, st, groups, cmd, guard) if isinstance(groups, list) else []
        if not found:
            if isinstance(groups, list) and ours_in(st, groups, cmd, guard):
                fail(
                    "the " + ev + " entry in " + shown(lay["config"])
                    + " names the guard but would never run it. Check its matcher, type and timeout, or run install again"
                )
            else:
                fail("no " + ev + " hook entry for the guard in " + shown(lay["config"]))
            continue
        found_any = True
        line = found[0].get("command") or found[0].get("bash")
        prove(line, tool, st, app, repo_dir or "/")
        if st == "copilot":
            prove_ps(found[0]["powershell"], tool, app, repo_dir or "/")
    if found_any:
        ok("hook registered in " + shown(lay["config"]))
    if tool in ("copilot", "copilot-repo") and not (type(data.get("version")) is int and data.get("version") == 1):
        fail("version is not 1 in " + shown(lay["config"]) + ", so Copilot rejects the whole hooks file")
    if tool == "cursor" and not (type(data.get("version")) is int and data.get("version") >= 1):
        fail("version is not a positive whole number in " + shown(lay["config"]) + ", so Cursor rejects the hooks file")
    hc = data.get("hooksConfig")
    if tool == "gemini" and isinstance(hc, dict) and hc.get("enabled") is False:
        fail("hooksConfig.enabled is false in " + shown(lay["config"]) + ", so Gemini CLI runs no hook, the guard included")
    if tool in ("qwen", "copilot", "copilot-repo") and data.get("disableAllHooks") is True:
        fail("disableAllHooks is true in " + shown(lay["config"]) + ", so the tool runs no hook, the guard included")
    if tool == "gemini" and (data.get("tools") or {}).get("enableHooks") is not True:
        fail(
            "tools.enableHooks is not true in "
            + shown(lay["config"])
            + ", so Gemini CLI before 0.26 runs no hook"
        )


def prove(line, tool, style, app, run_dir):
    """Feeds a submit command and an ordinary one to the registered command, in the tool's own payload shape."""
    label = {"vscode": " for VS Code", "copilot": " for Copilot"}.get(style, "")
    rc, out = run_hook(line, payload_for(tool, style, SUBMIT, app), run_dir, tool)
    if rc == 2 and MANIFEST_FIXTURE_RULE in out:
        ok(
            "the registered command blocks a submit command in this tool's own payload shape"
            + label + " (validator-only privacy manifest fixture)"
        )
    else:
        fail(
            "the registered command did not block and report the validator-only privacy manifest fixture"
            + label
            + " (exit "
            + str(rc)
            + ", expected 2)"
            + (": " + out if out else "")
        )
    rc, out = run_hook(line, payload_for(tool, style, "ls -la", app), run_dir, tool)
    if rc == 0 and not out:
        ok("the registered command stays silent on an ordinary command" + label)
    else:
        fail(
            "the registered command reacted to an ordinary command"
            + label
            + " (exit "
            + str(rc)
            + ")"
            + (": " + out if out else "")
        )


def prove_ps(line, tool, app, run_dir):
    """Runs the Windows handler in PowerShell when one is installed here, as Copilot does on Windows."""
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if not shell:
        ok("the Windows powershell handler is registered (PowerShell is not installed here to run it)")
        return
    r = subprocess.run(
        [shell, "-NoProfile", "-NonInteractive", "-Command", line],
        input=json.dumps(payload_for(tool, "copilot", SUBMIT, app)),
        capture_output=True, text=True, cwd=run_dir, timeout=180,
    )
    if r.returncode == 2 and MANIFEST_FIXTURE_RULE in r.stdout + r.stderr:
        ok("the Windows powershell handler blocks a submit command")
    else:
        fail(
            "the Windows powershell handler did not block a submit command (exit "
            + str(r.returncode)
            + ")"
            + (": " + (r.stdout + r.stderr).strip() if (r.stdout + r.stderr).strip() else "")
        )


def legacy_guard(lay):
    return os.path.join(lay["hooks"], LEGACY_GUARD_NAME)


def legacy_command(lay):
    """The audit command an install under the old name wrote, or None for a tool without one."""
    if not lay["command"]:
        return None
    return os.path.join(os.path.dirname(lay["command"]), LEGACY_COMMAND_STEM + os.path.splitext(lay["command"])[1])


def legacy_payload_dir(lay):
    return os.path.join(lay["hooks"], LEGACY_PAYLOAD_DIR)


def legacy_leftovers(tool, lay):
    paths = [legacy_guard(lay), legacy_command(lay)]
    if tool == "copilot-repo":
        paths.append(legacy_payload_dir(lay))
    return any(p and os.path.lexists(p) for p in paths)


def mentions(path, name):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return name in f.read()
    except OSError:
        return False


def is_audit_command(path):
    """True when the file is the audit command this installer wrote, not one a person put at that name."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return "enterprise pre submission compliance audit" in f.read(4096)
    except OSError:
        return False


def unregister_legacy(tool, lay):
    """Takes the old-name hook entry out of the tool's config. A plugin or a marked TOML block is rewritten whole, not listed."""
    if SPECS[tool]["style"] in ("plugin", "toml"):
        return True
    return unregister(tool, lay, legacy_guard(lay))


def retire_old_payload(lay):
    """Removes the repository payload an install under the old name wrote, keeping every file the person changed."""
    root = legacy_payload_dir(lay)
    if not os.path.lexists(root):
        return
    files = read_repo_payload(root, LEGACY_REPO_PAYLOAD_MANIFEST)
    if files is None:
        note("keeping the old repository payload " + shown(root) + " because its ownership manifest is missing or invalid")
        return
    remove_owned_payload(root, files)
    manifest = os.path.join(root, LEGACY_REPO_PAYLOAD_MANIFEST)
    if os.path.isfile(manifest) and not os.path.islink(manifest):
        os.remove(manifest)
    try:
        os.rmdir(root)
    except OSError:
        pass
    if os.path.lexists(root):
        note("kept the files you changed in the old repository payload " + shown(root))
    else:
        ok("old repository payload " + shown(root) + " removed")


def retire_legacy(tool, lay):
    """Clears what an install under the old names left. Call it only after the hook was registered under the new names,
    so a failed config edit leaves the old hook and the file it runs in place."""
    old_guard = legacy_guard(lay)
    if os.path.lexists(old_guard):
        if mentions(lay["config"], LEGACY_GUARD_NAME):
            # An entry this installer does not own (a wrapper script, say) still names the old file. Removing the file
            # would switch that hook off without a word, so it stays until the entry points at the new name.
            note(
                shown(lay["config"]) + " still names " + LEGACY_GUARD_NAME
                + " in an entry this installer does not own, so the old guard file was kept. Point that entry at "
                + GUARD_NAME + ", then install again."
            )
        else:
            os.remove(old_guard)
            ok("old guard " + shown(old_guard) + " removed")
            if tool != "copilot-repo":
                guards = read_guards(tool)
                if guards.pop(old_guard, None) is not None:
                    write_guards(tool, guards)
    old_command = legacy_command(lay)
    if old_command and os.path.isfile(old_command) and is_audit_command(old_command):
        os.remove(old_command)
        ok("old audit command " + shown(old_command) + " removed")
    if tool == "copilot-repo":
        retire_old_payload(lay)


def uninstall(tool, lay, guard, dry):
    if dry:
        print(
            "Dry run. Would remove the guard, the command and the hook entry for "
            + SPECS[tool]["name"]
            + "."
        )
        return 0
    if not unregister(tool, lay, guard) or not unregister_legacy(tool, lay):
        print(
            "Could not edit "
            + shown(lay["config"])
            + ". Installed files were kept so any existing hook can still run."
        )
        return 1
    for p in (guard, lay["command"], legacy_guard(lay), legacy_command(lay)):
        if p and os.path.exists(p):
            os.remove(p)
    if tool == "copilot-repo":
        retire_old_payload(lay)
        root = repo_payload_dir(lay)
        files = read_repo_payload(root)
        if files is not None:
            remove_owned_payload(root, files)
            os.remove(os.path.join(root, REPO_PAYLOAD_MANIFEST))
            try:
                os.rmdir(root)
            except OSError:
                pass
        elif os.path.exists(root):
            note("keeping repository payload files because their ownership manifest is missing or invalid")
        print("Removed the guard, owned payload files and the hook from the repository.")
    else:
        guards = read_guards(tool)
        guards.pop(guard, None)
        guards.pop(legacy_guard(lay), None)
        owners = (read_owners(tool) - {tool}) | set(guards.values())
        if owners:
            write_owners(tool, owners)
            write_guards(tool, guards)
            print(
                "Removed the "
                + SPECS[tool]["name"]
                + " guard and hook. The shared skill stays for "
                + ", ".join(sorted(owners))
                + "."
            )
        else:
            shutil.rmtree(skill_dir(tool), ignore_errors=True)
            print(
                "Removed the "
                + SPECS[tool]["name"]
                + " guard, hook and the shared skill."
            )
    return 0


def main(argv):
    dry = "--dry-run" in argv
    args = [a for a in argv if a != "--dry-run"]
    repo_dir = None
    if "--repo" in args:
        i = args.index("--repo")
        if i + 1 >= len(args):
            print("--repo needs a folder.", file=sys.stderr)
            return 2
        repo_dir = os.path.abspath(args[i + 1])
        del args[i : i + 2]
    if not args or args[0] not in TOOLS:
        print(
            "Usage. install_harness.py <"
            + "|".join(TOOLS)
            + "> [install|doctor|uninstall] [--dry-run] [--repo DIR]",
            file=sys.stderr,
        )
        return 2
    tool = args[0]
    mode = args[1] if len(args) > 1 else "install"
    if mode not in ("install", "doctor", "uninstall"):
        print("Unknown mode. " + mode, file=sys.stderr)
        return 2
    if tool == "copilot-repo" and (not repo_dir or not os.path.isdir(repo_dir)):
        print(
            "copilot-repo installs into your app's repository. Pass --repo with that folder.",
            file=sys.stderr,
        )
        return 2
    lay = layout(tool, repo_dir)
    guard = os.path.join(lay["hooks"], GUARD_NAME)
    if mode == "doctor":
        return verify(tool, lay, guard, repo_dir)
    if mode == "uninstall":
        return uninstall(tool, lay, guard, dry)
    if tool == "opencode":
        for path in (lay["config"], legacy_plugin(lay)):
            if os.path.lexists(path) and not owned_plugin(path):
                fail("plugin at " + shown(path) + " was not created by this installer. Move it before installing.")
                return 1
    if dry:
        print("Dry run. Nothing is written.")
        print("  would copy the guard to " + shown(guard))
        if tool != "copilot-repo":
            print("  would copy the skill to " + shown(skill_dir(tool)))
        else:
            print("  would copy the private repository payload to " + shown(repo_payload_dir(lay)))
        if lay["command"]:
            print("  would write the audit command to " + shown(lay["command"]))
        if legacy_leftovers(tool, lay):
            print("  would replace the install under the old StoreGate names (" + LEGACY_GUARD_NAME + ", " + LEGACY_COMMAND_STEM + " and their hook entry)")
        return 0 if register(tool, lay, guard, True) else 1
    print("Installing the App Store Compliance Playbook for " + SPECS[tool]["name"])
    try:
        copy_payload(tool, lay, guard)
    except (OSError, ValueError) as exc:
        fail("could not copy the install payload: " + str(exc))
        return 1
    if not register(tool, lay, guard, False):
        verify(tool, lay, guard, repo_dir)
        return 1
    retire_legacy(tool, lay)
    return verify(tool, lay, guard, repo_dir)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
