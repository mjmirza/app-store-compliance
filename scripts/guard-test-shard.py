#!/usr/bin/env python3
"""Split the guard test suite into N parts that can run at the same time.

Every part keeps the functions and one-time settings above it, then runs its own range of checks.
Usage. python3 scripts/guard-test-shard.py N FOLDER   (the suite reads the guard from its own folder)
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

SUITE = Path(__file__).resolve().parent.parent / "agent-os/hooks/app-store-compliance-guard-test.sh"
FUNC = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\(\) *[{(]")
ASSIGN = re.compile(r"^(?:export )?[A-Za-z_][A-Za-z0-9_]*=")
# A setting that builds an app or runs the guard belongs to one group of checks and is not shared.
WORK = re.compile(r"\$\((?:mk_|run|bash|env|cd|printf|PATH=)|GUARD\"|^(?:OUT|RC|D)=|[$][{]?D\b|[$]!|(?:^|[;&|(])\s*(?:rm|mv|kill)\b|ok \"")


def parses(lines):
    text = "".join(lines).encode("utf-8")
    run = subprocess.run([shutil.which("bash") or "bash", "-n"], input=text, capture_output=True)
    return run.returncode == 0 and b"here-document" not in run.stderr


def simple(line):
    """One plain line that needs no help from bash to know it is complete."""
    words = line.split()
    return (
        not re.search(r"<<|[{(\\]$", line.rstrip())
        and words[0] not in {"if", "for", "while", "case", "until", "{", "("}
        and words[-1] not in {"do", "then", "in", "&&", "||", "|"}
        and line.count("'") % 2 == 0
        and line.count('"') % 2 == 0
        and line.count("(") == line.count(")")
    )


def statements(lines):
    """Top level pieces of the suite, in order. A piece ends where bash can parse it on its own."""
    out, cur = [], []
    for i, line in enumerate(lines):
        cur.append(line)
        following = lines[i + 1] if i + 1 < len(lines) else ""
        # An indented line, a closing word or a continued line never starts a new piece.
        if re.match(r"[\s})]|(?:done|fi|esac|else|elif|then|do)\b|&&|\|\|", following) and following.strip():
            continue
        if line.rstrip("\n").endswith("\\"):
            continue
        if len(cur) == 1 and (not line.strip() or line.startswith("#") or simple(line)) or parses(cur):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def main():
    n, folder = int(sys.argv[1]), Path(sys.argv[2])
    pieces = statements(SUITE.read_text(encoding="utf-8").splitlines(keepends=True))
    end = next(i for i, p in enumerate(pieces) if p[0].startswith('echo "app-store-compliance-guard-test:'))
    start = next(i for i, p in enumerate(pieces) if any('ok "' in x for x in p) and not FUNC.match(p[0]))
    case = re.compile(r"\s*\w+_case ")
    weight = [0 if FUNC.match(p[0]) else sum(x.count('ok "') + bool(case.match(x)) for x in p) for p in pieces]
    checks = [p[0].split("(")[0] for p in pieces if FUNC.match(p[0]) and any('ok "' in x for x in p)]
    runs_check = re.compile(r"\b(?:" + "|".join(checks) + r")\b")
    # A part may only begin at a comment that follows the removal of the app folder, so no group of checks is cut in two.
    total, seen, part, owner, removed = sum(weight[start:end]), 0, 1, [], False
    for i, piece in enumerate(pieces):
        if start <= i < end:
            if part < n and seen >= total * part / n and piece[0].startswith("#") and removed:
                part += 1
            seen += weight[i]
            if piece[0].strip() and not piece[0].startswith("#"):
                removed = piece[0].startswith('rm -rf "$D"')
        owner.append(part)
    if part != n:
        sys.exit(f"the suite splits into {part} parts, not {n}")
    for k in range(1, n + 1):
        out = []
        for i, piece in enumerate(pieces):
            shared = FUNC.match(piece[0]) or (ASSIGN.match(piece[0]) and not WORK.search("".join(piece)) and not runs_check.search("".join(piece)))
            if i < start or i >= end or owner[i] == k:
                out += piece
            elif shared:  # it may name a folder that only another part makes
                out += ["set +u\n", *piece, "set -u\n"]
        if not parses(out):
            sys.exit(f"part {k} does not parse")
        (folder / f"guard-test-part-{k}.sh").write_bytes("".join(out).encode("utf-8"))
    print(f"{n} parts written to {folder}")


if __name__ == "__main__":
    main()
