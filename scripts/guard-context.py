#!/usr/bin/env python3
"""Context the guard cannot read with grep. Three subcommands, each optional for the guard.

preprocess <filelist> <root> <outdir>
    C-family sources (.m .mm .h .c .cc .cpp) whose #if regions are compiled out by a
    define the package itself sets (Package.swift cSettings, or a Podfile
    GCC_PREPROCESSOR_DEFINITIONS entry for plugin code outside the Podfile's folder).
    Each such file is copied to <outdir>/<path below root> with the dead lines blanked,
    so line numbers stay true, and "<original>\t<copy>" is printed. A condition the
    script cannot decide (an unknown macro, a comparison, __has_include) stays live.
    Code that is not compiled is not in the binary, so it cannot reference an API
    (Apple QA1937 asks about the APIs the app and its libraries use).

ledger <manifest>
    Prints "declared<TAB>profile<TAB>packaged resource" when a Launch Tower profile on this
    machine registers <manifest> in privacy_manifest_sources (removed at packaging,
    desktop/README.md), the manifest's NSPrivacyAccessedAPITypes is an empty array, and
    removing that key leaves no other validator finding. Read only. Prints nothing when
    there is no workspace, no profile or no such entry.

waivers <ledger.json> <app>
    Reads a Fleet Sweep Waiver Ledger (docs/FLEET-SWEEP.md) with Fleet Sweep's own
    checks and prints "ok<TAB>severity<TAB>finding_id<TAB>file<TAB>expires<TAB>reviewed_by"
    for each usable waiver of <app>, and "problem<TAB>text" for each one that is not.
"""
import datetime as dt
import importlib.util
import json
import os
import plistlib
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
C_FAMILY = (".m", ".mm", ".h", ".c", ".cc", ".cpp")
NAME = r"[A-Za-z_][A-Za-z0-9_]*"
DIRECTIVE = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif|elifdef|elifndef|else|endif)\b(.*)$")
REDEFINE = re.compile(rf"^\s*#\s*(define|undef)\s+({NAME})")
GUARDED_DEFAULT = re.compile(rf"^\s*#\s*(ifndef\s+({NAME})|if\s+!\s*defined\s*\(?\s*({NAME}))")


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ----- preprocess -----

def balanced(text, start):
    """The text inside the parentheses that open at text[start]."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return text[start + 1:i]
    return None


def package_defines(path):
    """C defines a Package.swift sets. A name set twice differently, or only under .when, is unknown."""
    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", " ", text)
    known, unknown = {}, set()
    for match in re.finditer(r"\.define\s*\(", text):
        before = text[:match.start()]
        swift = max(before.rfind("swiftSettings"), before.rfind("SwiftSetting"))
        c_side = max(before.rfind("cSettings"), before.rfind("cxxSettings"),
                     before.rfind("CSetting"), before.rfind("CXXSetting"))
        if swift > c_side:
            continue  # a Swift compilation condition, not a C macro
        inner = balanced(text, match.end() - 1)
        if inner is None:
            continue
        name = re.match(rf'\s*"({NAME})"', inner)
        if not name:
            continue
        name = name.group(1)
        to = re.search(r"\bto\s*:", inner)
        literal = re.match(r'\s*"(-?[0-9]+)"\s*(?:,|$)', inner[to.end():]) if to else None
        if ".when" in inner or (to and not literal):
            unknown.add(name)   # a condition, an environment value or a non-number
            continue
        number = int(literal.group(1)) if literal else 1
        if known.get(name, number) != number:
            unknown.add(name)
        known[name] = number
    return {k: v for k, v in known.items() if k not in unknown}, unknown


def podfile_defines(path):
    text = path.read_text(encoding="utf-8", errors="replace")
    text = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    if "GCC_PREPROCESSOR_DEFINITIONS" not in text:
        return {}, set()
    known, unknown = {}, set()
    for name, value in re.findall(rf"""['"]({NAME})=(-?[0-9]+)['"]""", text):
        if known.get(name, int(value)) != int(value):
            unknown.add(name)
        known[name] = int(value)
    return {k: v for k, v in known.items() if k not in unknown}, unknown


def redefined(files):
    """Names a source sets or clears outside an #ifndef default, so an outside define cannot be trusted."""
    names = set()
    for f in files:
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        guards = []
        for line in lines:
            g = GUARDED_DEFAULT.match(line)
            if g:
                guards.append(g.group(2) or g.group(3))
                continue
            d = DIRECTIVE.match(line)
            if d and d.group(1) in ("if", "ifdef"):
                guards.append(None)
                continue
            if d and d.group(1) == "endif":
                if guards:
                    guards.pop()
                continue
            m = REDEFINE.match(line)
            if m and (m.group(1) == "undef" or m.group(2) not in guards):
                names.add(m.group(2))
    return names


class Expr:
    """Three-valued #if evaluation: True, False, or None when it cannot be decided here."""
    TOKEN = re.compile(rf"\s*(\|\||&&|!|\(|\)|{NAME}|[0-9]+[uUlL]*|\S)")

    def __init__(self, text, defines):
        text = re.sub(r"/\*.*?\*/", " ", text)
        text = text.split("//", 1)[0]
        self.tokens = [t for t in self.TOKEN.findall(text) if t]
        self.pos = 0
        self.defines = defines

    def value(self):
        try:
            v = self.or_()
        except ValueError:
            return None
        return v if self.pos == len(self.tokens) else None

    def peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self):
        tok = self.peek()
        if tok is None:
            raise ValueError("end")
        self.pos += 1
        return tok

    def or_(self):
        vals = [self.and_()]
        while self.peek() == "||":
            self.take()
            vals.append(self.and_())
        if len(vals) == 1:
            return vals[0]
        if any(v is True for v in vals):
            return True
        return False if all(v is False for v in vals) else None

    def and_(self):
        vals = [self.not_()]
        while self.peek() == "&&":
            self.take()
            vals.append(self.not_())
        if len(vals) == 1:
            return vals[0]
        if any(v is False for v in vals):
            return False
        return True if all(v is True for v in vals) else None

    def not_(self):
        if self.peek() == "!":
            self.take()
            v = self.not_()
            return None if v is None else not v
        return self.atom()

    def atom(self):
        tok = self.take()
        if tok == "(":
            v = self.or_()
            if self.take() != ")":
                raise ValueError("paren")
            return v
        if tok == "defined":
            paren = self.peek() == "("
            if paren:
                self.take()
            name = self.take()
            if paren and self.take() != ")":
                raise ValueError("paren")
            return True if name in self.defines else None
        if re.fullmatch(r"[0-9]+[uUlL]*", tok):
            return int(re.sub(r"[uUlL]+$", "", tok)) != 0
        if re.fullmatch(NAME, tok):
            if self.peek() == "(":
                raise ValueError("function-like macro")
            return self.defines[tok] != 0 if tok in self.defines else None
        raise ValueError(tok)


def dead_lines(lines, defines):
    """Indexes of lines inside a branch the defines rule out."""
    dead, stack = set(), []   # each frame: [branch live, taken (True/False/None)]
    i = 0
    while i < len(lines):
        line, start = lines[i], i
        while line.endswith("\\") and i + 1 < len(lines):
            i += 1
            line = line[:-1] + " " + lines[i]
        d = DIRECTIVE.match(line)
        if d:
            kind, rest = d.group(1), d.group(2)
            if kind in ("if", "ifdef", "ifndef"):
                if kind == "if":
                    v = Expr(rest, defines).value()
                else:
                    name = rest.strip().split()[0] if rest.strip() else ""
                    v = (True if name in defines else None) if kind == "ifdef" else (False if name in defines else None)
                stack.append([v is not False, v])
            elif stack and kind in ("elif", "elifdef", "elifndef"):
                frame = stack[-1]
                if frame[1] is True:
                    frame[0] = False
                elif frame[1] is None:
                    frame[0] = True
                else:
                    if kind == "elif":
                        v = Expr(rest, defines).value()
                    else:
                        name = rest.strip().split()[0] if rest.strip() else ""
                        v = (True if name in defines else None) if kind == "elifdef" else (False if name in defines else None)
                    frame[0], frame[1] = v is not False, v
            elif stack and kind == "else":
                frame = stack[-1]
                frame[0] = frame[1] is not True
                if frame[1] is False:
                    frame[1] = True
            elif stack and kind == "endif":
                stack.pop()
        elif any(not frame[0] for frame in stack):
            dead.update(range(start, i + 1))
        i += 1
    return dead


def preprocess(filelist, root, outdir):
    root = Path(root)
    entries = [Path(p) for p in Path(filelist).read_text(encoding="utf-8", errors="replace").splitlines() if p]
    sources = [p for p in entries if p.suffix in C_FAMILY]
    if not sources:
        return 0
    podfiles = []
    for pf in root.rglob("Podfile"):
        rel = pf.relative_to(root).parts
        if len(rel) <= 4 and not {"Pods", "node_modules", "build", ".git"} & set(rel):
            try:
                podfiles.append((pf.parent, *podfile_defines(pf)))
            except OSError:
                continue
    cache = {}
    for src in sources:
        try:
            text = src.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not re.search(r"^\s*#\s*if", text, re.M):
            continue
        package = None
        for parent in src.parents:
            if (parent / "Package.swift").is_file():
                package = parent
                break
            if parent == root or root not in parent.parents:
                break
        scope = package or src.parent
        if scope not in cache:
            defines, unknown = {}, set()
            for folder, known, unsure in podfiles:
                if folder != scope and folder not in scope.parents:
                    for k, v in known.items():
                        if defines.get(k, v) != v:
                            unknown.add(k)
                        defines[k] = v
                    unknown |= unsure
            if package:
                try:
                    known, unsure = package_defines(package / "Package.swift")
                except OSError:
                    known, unsure = {}, set()
                defines.update(known)   # the package's own setting wins for its own code
                unknown = (unknown - set(known)) | unsure
            if defines:
                family = [p for p in scope.rglob("*") if p.suffix in C_FAMILY and p.is_file()][:500]
                unknown |= redefined(family)
            cache[scope] = {k: v for k, v in defines.items() if k not in unknown}
        defines = cache[scope]
        lines = text.split("\n")
        dead = dead_lines(lines, defines)
        if not dead:
            continue
        try:
            rel = src.relative_to(root)
        except ValueError:
            continue
        copy = Path(outdir) / rel
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_text("\n".join("" if n in dead else l for n, l in enumerate(lines)), encoding="utf-8")
        print(f"{src}\t{copy}")
    return 0


# ----- ledger -----

def workspace():
    """delivery/workspace_location.py と同じ規則。環境変数、新しい保存先に記録があればそれ、旧保存先に記録があればそれ、どちらも無ければ新しい保存先。"""
    configured = os.environ.get("LAUNCHTOWER_WORKSPACE_DIR") or os.environ.get("STOREGATE_WORKSPACE_DIR")  # 旧名も読む
    if configured and configured.strip():
        return Path(configured)
    support = Path.home() / "Library/Application Support"
    new, old = support / "LaunchTower", support / "StoreGate"
    marks = ("delivery.sqlite3", "delivery-workspace.json", "onboarding-state.json", "list-order.json", ".migrated-from-storegate.json")
    for folder in (new, old):
        if folder.is_dir() and any((folder / name).exists() for name in marks):
            return folder
    return new


def ledger(manifest):
    db_path = workspace() / "delivery.sqlite3"
    if not db_path.is_file():
        return 0
    target = Path(manifest).resolve()
    try:
        db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
        rows = db.execute("select id, data from profiles").fetchall()
        db.close()
    except sqlite3.Error:
        return 0
    validator = load("privacy_validator", "validate-privacy-manifest.py")
    for profile_id, data in rows:
        try:
            profile = json.loads(data)
            repo = Path(profile["repo"]).resolve()
            mapping = profile.get("targets", {}).get("ios", {}).get("privacy_manifest_sources") or {}
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if not isinstance(mapping, dict) or repo not in target.parents:
            continue
        rel = target.relative_to(repo).as_posix()
        resource = mapping.get(rel)
        if not isinstance(resource, str):
            continue
        try:
            plist = plistlib.loads(target.read_bytes())
        except (OSError, ValueError, plistlib.InvalidFileException):
            continue
        if not isinstance(plist, dict) or plist.get("NSPrivacyAccessedAPITypes") != []:
            continue
        del plist["NSPrivacyAccessedAPITypes"]
        rest = []
        validator._validate(plist, str(target), rest)
        if not rest:
            print(f"declared\t{profile_id}\t{resource}")
            return 0
    return 0


# ----- waivers -----

def waivers(path, app):
    try:
        fleet = load("storegate_fleet", "fleet-sweep.py")
    except Exception:  # an incomplete payload. the waivers stay unread and every finding stays
        print("problem\tthe Fleet Sweep waiver rules could not be loaded, no waiver applied")
        return 0
    fake = os.environ.get("FLEET_SWEEP_TEST_TODAY")
    today = dt.date.fromisoformat(fake) if fake and os.environ.get("FLEET_SWEEP_TESTING") == "1" else dt.date.today()
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("waivers"), list):
            raise ValueError("the waiver ledger needs a waivers list")
    except (OSError, ValueError) as exc:
        print(f"problem\t{str(exc).splitlines()[0][:200]}, no waiver applied")
        return 0
    usable, seen = {}, {}
    for w in data["waivers"]:
        if not isinstance(w, dict) or w.get("app") != app:
            continue
        ok, problem = fleet.check_waiver(w, today)
        key = (w.get("finding_id"), w.get("severity"), w.get("file", ""))
        seen[key] = seen.get(key, 0) + 1
        if ok:
            usable[key] = w
        else:
            print(f"problem\t{w.get('finding_id', '?')}. {problem}")
    for key, count in seen.items():
        if count > 1:
            usable.pop(key, None)
            print(f"problem\t{key[0]}. {count} waivers name the same finding, none applied")
    clean = lambda s: str(s).replace("\t", " ").replace("\n", " ")
    for (finding, severity, file), w in usable.items():
        print("\t".join(["ok", severity, clean(finding), clean(file) or "-", w["expires"], clean(w["reviewed_by"])]))
    return 0


def main(argv):
    if len(argv) == 5 and argv[1] == "preprocess":
        return preprocess(*argv[2:])
    if len(argv) == 3 and argv[1] == "ledger":
        return ledger(argv[2])
    if len(argv) == 4 and argv[1] == "waivers":
        return waivers(argv[2], argv[3])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
