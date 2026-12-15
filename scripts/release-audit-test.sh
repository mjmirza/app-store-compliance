#!/usr/bin/env bash
# Pins release-audit.py against counting deadline-checker lines as findings.
# A tiny app with one placeholder and no privacy policy must not report criticals.

set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

PASS=0
FAIL=0
ok()  { PASS=$((PASS+1)); printf 'PASS  %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf 'FAIL  %s\n' "$1"; }

FX="$(mktemp -d)"
trap 'rm -rf "$FX"' EXIT
mkdir -p "$FX/App"
printf '<plist><dict><key>NSCameraUsageDescription</key><string>camera</string></dict></plist>\n' > "$FX/App/Info.plist"
printf 'let s = "lorem ipsum"\n' > "$FX/App/A.swift"

BEFORE="$(git status --porcelain)"
OUT="$(python3 scripts/release-audit.py "$FX" 2>&1)"; RUN_RC=$?
RUN_OUT="$OUT"
AFTER="$(git status --porcelain)"
REPORT="$FX/RELEASE-READINESS-REPORT.md"

if [ -f "$REPORT" ]; then ok "report is written into the audited project"; else
  bad "report missing from the audited project (exit $RUN_RC)"; { printf '%s\n' "$OUT" | grep -E '^(FAIL|  ERROR|    [|] )'; printf '%s\n' "$OUT" | tail -n 15; } | sed 's/^/    | /'; fi
[ "$BEFORE" = "$AFTER" ] && ok "the playbook repository is left untouched" || bad "the audit changed files in this repository"

SUMMARY="$(printf '%s\n' "$OUT" | grep -E '^Summary: ' | tail -1)"
grep -q 'critical=0 ' <<<"$SUMMARY" && ok "no critical findings on a harmless app ($SUMMARY)" || bad "unexpected criticals ($SUMMARY)"

grep -q 'BOTH-PLACEHOLDER' "$REPORT" 2>/dev/null && ok "the real placeholder finding is still reported" || bad "placeholder finding lost"

TOTAL="$(echo "$SUMMARY" | grep -oE '[0-9]+' | awk '{t+=$1} END {print t+0}')"
IDS="$(grep -oE '^\| [A-Z]+(-[A-Z0-9.]+)+ \| (CRITICAL|HIGH|MEDIUM|LOW) \|' "$REPORT" 2>/dev/null | cut -d '|' -f2 | sort -u | wc -l | tr -d ' ')"
[ "${TOTAL:-x}" = "$IDS" ] && ok "every counted finding has a real hyphenated id ($TOTAL)" || bad "finding count $TOTAL does not match $IDS real ids"

# A target path that does not exist is an error, never a silent audit of this playbook.
OUT="$(python3 scripts/release-audit.py "$FX/no-such-app" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q "not a directory" <<<"$OUT" && ! grep -q "Starting Release Readiness" <<<"$OUT" && ok "a missing target path is rejected before any scan" || bad "a missing target path is rejected before any scan (rc=$RC)"

# The playbook's own tests run only with --self-check, and the reader is told how long before the wait.
grep -q "pass --self-check" <<<"$RUN_OUT" && ! grep -q "Checking the playbook itself" <<<"$RUN_OUT" && ok "an app audit does not run the playbook's own tests" || bad "an app audit does not run the playbook's own tests"
FIRST="$(sed -n '/^def self_check_playbook/,/^def main/p' scripts/release-audit.py)"
grep -q "about ten in a full checkout" <<<"$FIRST" && ok "the slow self-check step says how long it takes" || bad "the slow self-check step says how long it takes"

# A finding whose title contains "(mandatory " is a finding. Only deadline lines, which carry a date there, are skipped.
python3 - <<'PYT' && ok "only deadline lines are dropped from the finding list" || bad "only deadline lines are dropped from the finding list"
import importlib.util, sys
spec = importlib.util.spec_from_file_location("ra", "scripts/release-audit.py")
ra = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ra)
keep = "  [HIGH]     BOTH-PLACEHOLDER  Placeholder text (mandatory disclosure) found"
keep2 = "  [HIGH]     BOTH-SOME-RULE  A title that quotes a date (mandatory 2026-10-15)"
drop = [
    "[CRITICAL] OVERDUE 12 days. EU. Some Act (mandatory 2026-09-18)",
    "[HIGH] in 3 days. Apple. Thing (mandatory 2026-10-03)",
    "[HIGH] EU AI Act (mandatory 2025-02-02) absorbed into docs/EU.md",
]
fn = getattr(ra, "is_deadline_line", None)
sys.exit(0 if fn and not fn(keep) and not fn(keep2) and all(fn(d) for d in drop) else 1)
PYT

# The harmless app above has a high placeholder finding and no listing, so it is never cleared.
[ "$RUN_RC" -eq 2 ] && ! grep -q "CLEAR TO SUBMIT" <<<"$RUN_OUT" && grep -q 'Incomplete Checks' "$REPORT" && ok "a high finding blocks even when listing and manual checks are incomplete" || bad "a high finding blocks even when listing and manual checks are incomplete (rc=$RUN_RC)"

# The installed layout. scripts sit in skills/app-store-compliance and the guard sits in hooks, with no agent-os folder.
W="$(mktemp -d)"
SK="$W/c/skills/app-store-compliance"
mkdir -p "$SK" "$W/c/hooks"
cp -R data docs references templates scripts VERSION "$SK/"
cp agent-os/hooks/launchtower-guard.sh "$W/c/hooks/"
CL="$W/clean"; mkdir -p "$CL/en-US"
printf 'Lumina Studio' > "$CL/en-US/name.txt"
printf 'A focused editor with layers and presets.' > "$CL/en-US/description.txt"
printf '{"privacy_policy_url":"https://lumina.app/privacy","support_url":"https://lumina.app/support"}' > "$CL/m.json"
NOMETA="$W/nometa"; mkdir -p "$NOMETA"; printf 'let a = 1\n' > "$NOMETA/A.swift"
STUB_PASS="$W/pass.sh"; printf '#!/usr/bin/env bash\necho "app-store-compliance-guard. 0 critical risks"\nexit 0\n' > "$STUB_PASS"
STUB_NC="$W/nc.sh"; printf '#!/usr/bin/env bash\necho "NOT CHECKED. No iOS or Android project was found."\nexit 1\n' > "$STUB_NC"
STUB_HIGH="$W/high.sh"; printf '#!/usr/bin/env bash\necho "  [HIGH]     BOTH-PLACEHOLDER  Placeholder text found"\necho "      fix. Replace placeholder text"\nexit 0\n' > "$STUB_HIGH"
STUB_ERR="$W/err.sh"; printf '#!/usr/bin/env bash\necho "guard crashed" >&2\nexit 2\n' > "$STUB_ERR"

OUT="$(python3 "$SK/scripts/release-audit.py" "$CL" 2>&1)"
grep -qF "Guard. $W/c/hooks/launchtower-guard.sh" <<<"$OUT" && grep -q "Scanning your app" <<<"$OUT" && ! grep -q "guard tests failed" <<<"$OUT" && ok "the installed layout finds the installed guard and never needs its test file" || bad "the installed layout finds the installed guard and never needs its test file"

OUT="$(APP_STORE_GUARD_PATH="$STUB_PASS" python3 "$SK/scripts/release-audit.py" "$CL" 2>&1)"; RC=$?
[ "$RC" -eq 3 ] && grep -q "Overall Status: INCOMPLETE" <<<"$OUT" && ! grep -q 'PASSED\|CLEAR TO SUBMIT' "$CL/RELEASE-READINESS-REPORT.md" && grep -q 'NO_STATIC_FINDINGS | REVIEW_REQUIRED | 0' "$CL/RELEASE-READINESS-REPORT.md" && ok "complete clean scans leave manual review incomplete" || bad "complete clean scans leave manual review incomplete (rc=$RC)"

OUT="$(APP_STORE_GUARD_PATH="$STUB_HIGH" python3 "$SK/scripts/release-audit.py" "$CL" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && grep -q "Overall Status: BLOCKED" <<<"$OUT" && ! grep -q "CLEAR TO SUBMIT" <<<"$OUT" && ok "a single high finding blocks the release" || bad "a single high finding blocks the release (rc=$RC)"

OUT="$(APP_STORE_GUARD_PATH="$STUB_NC" python3 "$SK/scripts/release-audit.py" "$CL" 2>&1)"; RC=$?
[ "$RC" -ne 0 ] && ! grep -q "Overall Status: PASSED" <<<"$OUT" && ! grep -q "CLEAR TO SUBMIT" <<<"$OUT" && grep -q "NOT CHECKED" <<<"$OUT" && ok "a guard that did not check the app fails the gate" || bad "a guard that did not check the app fails the gate (rc=$RC)"

OUT="$(APP_STORE_GUARD_PATH="$STUB_ERR" python3 "$SK/scripts/release-audit.py" "$CL" 2>&1)"; RC=$?
[ "$RC" -ne 0 ] && ! grep -q "Overall Status: PASSED" <<<"$OUT" && grep -q "guard crashed" <<<"$OUT" && ok "a guard error fails the gate and keeps its diagnostics" || bad "a guard error fails the gate and keeps its diagnostics (rc=$RC)"

OUT="$(APP_STORE_GUARD_PATH="$STUB_PASS" python3 "$SK/scripts/release-audit.py" "$NOMETA" 2>&1)"; RC=$?
[ "$RC" -ne 0 ] && ! grep -q "Overall Status: PASSED" <<<"$OUT" && grep -q "Nothing was audited" <<<"$OUT" && ok "a listing that was not audited fails the gate" || bad "a listing that was not audited fails the gate (rc=$RC)"

OUT="$(APP_STORE_GUARD_PATH="$W/no-such-guard.sh" python3 scripts/release-audit.py "$CL" 2>&1)"; RC=$?
[ "$RC" -ne 0 ] && grep -q "guard not found" <<<"$OUT" && ! grep -q "Starting Release Readiness" <<<"$OUT" && ok "a missing guard is reported before any scan" || bad "a missing guard is reported before any scan (rc=$RC)"
# The calendar never stops an app audit. A clock set to 2027-01-10 and a deadline that passed with no
# absorbed_into fail validate.py in CI, but an app audit, with or without --self-check, still scans the app.
FAKE="$W/clock"; mkdir -p "$FAKE"
cat > "$FAKE/sitecustomize.py" <<'PYC'
import datetime as _dt


class _Date(_dt.date):
    @classmethod
    def today(cls):
        return cls(2027, 1, 10)


class _DateTime(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2027, 1, 10, 12, 0, tzinfo=tz)

    @classmethod
    def utcnow(cls):
        return cls(2027, 1, 10, 12, 0)

    @classmethod
    def today(cls):
        return cls(2027, 1, 10, 12, 0)


_dt.date, _dt.datetime = _Date, _DateTime
PYC
python3 - "$W/passed.json" <<'PYD'
import json, sys
entry = {"id": "TEST-PASSED", "jurisdiction": "Test", "law": "Test Act", "requirement": "Fixture",
         "effective_date": "2026-12-01", "grace_period": "none", "mandatory_date": "2026-12-01",
         "enforcement_date": "2026-12-01", "affected_repository_sections": "docs/APPLE.md", "priority": "high",
         "source_url": "https://example.org/act", "verified_on": "2026-11-30"}
json.dump({"deadlines": [entry]}, open(sys.argv[1], "w"))
PYD
DATED="env PYTHONPATH=$FAKE DEADLINES_FILE=$W/passed.json"
OUT="$($DATED python3 "$SK/scripts/validate.py" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q "2027\|passed 40 day" <<<"$OUT" && ok "CI's validate.py still fails on a passed deadline with no absorbed_into" || bad "CI's validate.py still fails on a passed deadline with no absorbed_into (rc=$RC)"
OUT="$($DATED APP_STORE_GUARD_PATH="$STUB_PASS" python3 "$SK/scripts/release-audit.py" "$CL" 2>&1)"; RC=$?
[ "$RC" -eq 3 ] && grep -q "Overall Status: INCOMPLETE" <<<"$OUT" && ok "on 2027-01-10 an app audit is not stopped by the playbook's dated checks" || bad "on 2027-01-10 an app audit is not stopped by the playbook's dated checks (rc=$RC)"
OUT="$($DATED APP_STORE_GUARD_PATH="$STUB_PASS" python3 "$SK/scripts/release-audit.py" "$CL" --self-check 2>&1)"; RC=$?
[ "$RC" -eq 3 ] && grep -q "Overall Status: INCOMPLETE" <<<"$OUT" && grep -q "maintenance warning" <<<"$OUT" && grep -q "TEST-PASSED" <<<"$OUT" && ok "on 2027-01-10 a self-check shows the dated check as a warning and goes on" || bad "on 2027-01-10 a self-check shows the dated check as a warning and goes on (rc=$RC)"

# --metadata points the listing audit at a pulled metadata folder instead of the app folder.
MD="$W/pulled"; mkdir -p "$MD/en-US"
printf 'Lumina Studio' > "$MD/en-US/name.txt"
printf 'A focused editor with layers and presets.' > "$MD/en-US/description.txt"
printf '{"privacy_policy_url":"https://lumina.app/privacy","support_url":"https://lumina.app/support"}' > "$MD/m.json"
OUT="$(APP_STORE_GUARD_PATH="$STUB_PASS" python3 "$SK/scripts/release-audit.py" "$NOMETA" --metadata "$MD" 2>&1)"; RC=$?
[ "$RC" -eq 3 ] && grep -q "Overall Status: INCOMPLETE" <<<"$OUT" && ! grep -q "CLEAR TO SUBMIT" <<<"$OUT" && grep -q 'Re-running scanners cannot complete manual review' "$NOMETA/RELEASE-READINESS-REPORT.md" && grep -q 'For a single app' "$NOMETA/RELEASE-READINESS-REPORT.md" && ok "a clean pulled listing still requires manual evidence with a single-app checklist route" || bad "a clean pulled listing still requires manual evidence with a single-app checklist route (rc=$RC)"

# The audit starts its Python children on the interpreter running it, never on the name python3.
APP_STORE_GUARD_PATH="$STUB_PASS" python3 - "$NOMETA" <<'PYT' && ok "the audit starts validate.py on sys.executable" || bad "the audit starts validate.py on sys.executable"
import importlib.util, sys
spec = importlib.util.spec_from_file_location("ra", "scripts/release-audit.py")
ra = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ra)
calls = []
ra.run_command = lambda args, cwd=None: (calls.append(list(args)), (1, "", "stub"))[1]
sys.argv = ["release-audit.py", sys.argv[1], "--self-check"]
ra.main()
sys.exit(0 if calls and calls[0][:2] == [sys.executable, "scripts/validate.py"] else 1)
PYT

# Where python3 is missing, the children find a shim that runs this interpreter.
NOPY="$(mktemp -d)"
NOPY_DIR="$NOPY" BASH_EXE="$(command -v bash)" python3 - <<'PYT' && ok "a missing python3 gets a shim that runs this interpreter" || bad "a missing python3 gets a shim that runs this interpreter"
import importlib.util, os, subprocess, sys
spec = importlib.util.spec_from_file_location("ra", "scripts/release-audit.py")
ra = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ra)
nopy = os.environ["NOPY_DIR"]
os.environ["PATH"] = nopy
env = ra.child_env()
shim_dir = env["PATH"].split(os.pathsep)[0]
fresh = os.path.basename(shim_dir).startswith("asc-python3-") and env["PATH"].endswith(os.pathsep + nopy)
out = subprocess.run([os.environ["BASH_EXE"], "-c", "python3 -c 'import sys; print(sys.executable)'"],
                     capture_output=True, text=True, env=env).stdout.strip()
sys.exit(0 if fresh and os.path.realpath(out) == os.path.realpath(sys.executable) else 1)
PYT

# An unset PATH falls back to os.defpath, which starts with "." on Windows. Neither branch may search the current folder.
NOPY_DIR="$NOPY" PYDIR="$(dirname "$(command -v python3)")" python3 - <<'PYT' && ok "an unset PATH never adds the current folder" || bad "an unset PATH never adds the current folder"
import importlib.util, os, sys
spec = importlib.util.spec_from_file_location("ra", "scripts/release-audit.py")
ra = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ra)
os.environ.pop("PATH", None)
ok = True
for found in (os.environ["PYDIR"], os.environ["NOPY_DIR"]):
    os.defpath = os.pathsep.join([".", "", found])
    parts = ra.child_env()["PATH"].split(os.pathsep)
    ok = ok and "." not in parts and "" not in parts and found in parts
sys.exit(0 if ok else 1)
PYT
rm -rf "$NOPY"

# On Windows the shim is always made, so a python3 found on PATH or in the current folder cannot replace it.
DECOY="$(mktemp -d)"; printf '#!/bin/sh\necho decoy\n' > "$DECOY/python3"; chmod +x "$DECOY/python3"
DECOY_DIR="$DECOY" BASH_EXE="$(command -v bash)" python3 - <<'PYT' && ok "on Windows the shim wins over another python3" || bad "on Windows the shim wins over another python3"
import importlib.util, os, subprocess, sys
spec = importlib.util.spec_from_file_location("ra", "scripts/release-audit.py")
ra = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ra)
os.environ["PATH"] = os.environ["DECOY_DIR"]
os.name = "nt"
env = ra.child_env()
os.name = "posix"
out = subprocess.run([os.environ["BASH_EXE"], "-c", "python3 -c 'import sys; print(sys.executable)'"],
                     capture_output=True, text=True, env=env).stdout.strip()
sys.exit(0 if os.path.realpath(out) == os.path.realpath(sys.executable) else 1)
PYT
rm -rf "$DECOY"

OUT="$(APP_STORE_GUARD_PATH="$STUB_PASS" python3 "$SK/scripts/release-audit.py" "$NOMETA" 2>&1)"; RC=$?
[ "$RC" -eq 3 ] && grep -q "Overall Status: INCOMPLETE" <<<"$OUT" && grep -q "Store listing not audited. Pull it with scripts/pull-metadata.sh, then pass --metadata <dir>." <<<"$OUT" && ok "no listing and no --metadata is INCOMPLETE with the command to run" || bad "no listing and no --metadata is INCOMPLETE with the command to run (rc=$RC)"

# A React Native app folder: package.json and node_modules look like name and description fields but are no listing.
RNAPP="$W/rnapp"; mkdir -p "$RNAPP/node_modules/pkg"
printf '{"name":"lumina","version":"1.0.0","description":"Photo editor","main":"index.js","dependencies":{}}' > "$RNAPP/package.json"
printf '{"name":"pkg","description":"x"}' > "$RNAPP/node_modules/pkg/listing.json"
printf 'export default 1\n' > "$RNAPP/App.tsx"
OUT="$(APP_STORE_GUARD_PATH="$STUB_PASS" python3 "$SK/scripts/release-audit.py" "$RNAPP" 2>&1)"; RC=$?
[ "$RC" -eq 3 ] && grep -q "Store listing not audited. Pull it with scripts/pull-metadata.sh, then pass --metadata <dir>." <<<"$OUT" && ok "an RN app folder gets the listing hint, not an audit of package.json" || bad "an RN app folder gets the listing hint, not an audit of package.json (rc=$RC)"

OUT="$(APP_STORE_GUARD_PATH="$STUB_PASS" python3 "$SK/scripts/release-audit.py" "$NOMETA" --metadata "$W/no-such-dir" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q "not a directory" <<<"$OUT" && ! grep -q "Starting Release Readiness" <<<"$OUT" && ok "a missing --metadata folder is rejected before any scan" || bad "a missing --metadata folder is rejected before any scan (rc=$RC)"

# An incomplete listing is not cleared by otherwise successful scans.
MISSING="$W/incomplete-listing"; mkdir -p "$MISSING/en-US"
printf '{"privacy_url":"https://lumina.app/privacy","support_url":"https://lumina.app/support"}' > "$MISSING/en-US/listing.json"
OUT="$(APP_STORE_GUARD_PATH="$STUB_PASS" python3 "$SK/scripts/release-audit.py" "$NOMETA" --metadata "$MISSING" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && grep -q "Overall Status: BLOCKED" <<<"$OUT" && grep -q 'BOTH-MISSING-REQUIRED-METADATA' "$NOMETA/RELEASE-READINESS-REPORT.md" && grep -q 'REVIEW_REQUIRED' "$NOMETA/RELEASE-READINESS-REPORT.md" && ok "URL-only listing blocks while manual checks remain visible" || bad "URL-only listing blocks while manual checks remain visible (rc=$RC)"

# Focused report regressions: no scanner suites or real project files are changed.
python3 - <<'PYR' && ok "status, scanner occurrences and Markdown retain incomplete checks and remediation" || bad "status, scanner occurrences and Markdown retain incomplete checks and remediation"
import contextlib
import importlib.util
import io
import pathlib
import subprocess
import tempfile

spec = importlib.util.spec_from_file_location("ra", "scripts/release-audit.py")
ra = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ra)
assert ra.decide_status([], []) == ("INCOMPLETE", 3)
assert ra.decide_status([{"severity": "medium"}], []) == ("INCOMPLETE", 3)
assert ra.decide_status([{"severity": "high"}], ["NOT CHECKED"]) == ("BLOCKED", 2)
assert ra.scan_problems("metadata audit", 0, "Scope. Partial field audit.", "")
assert ra.scan_problems("compliance guard", 0, "Coverage. incomplete ios=1", "")

output = """  [HIGH] BOTH-METADATA-DECORATION  (name, ja-JP)
      name is 31 chars | too long
      fix. Trim name to 30 characters
  [HIGH] BOTH-METADATA-DECORATION  (name, en-US)
      name is 31 chars | too long
      fix. Trim name to 30 characters
  [MEDIUM] BOTH-METADATA-DECORATION  (subtitle, en-US)
      subtitle contains an emoji
      fix. Remove emoji
  [HIGH] BOTH-PLACEHOLDER  Placeholder text (mandatory disclosure)
      file. App/A|B.swift:3
      fix. Replace <script> | content
        and re-run
  [HIGH] BOTH-PLACEHOLDER  Placeholder text (mandatory disclosure)
      file. App/C.swift:9
      fix. Replace content
"""
findings = ra.parse_findings(output + output)
assert len(findings) == 5, findings
assert [f["severity"] for f in findings] == ["high"] * 4 + ["medium"]
ja = next(f for f in findings if f["locale"] == "ja-JP")
assert ja["field"] == "name" and ja["message"] == "name is 31 chars | too long"
assert ja["fix"] == "Trim name to 30 characters"
file_finding = next(f for f in findings if f["file"] == "App/A|B.swift:3")
assert file_finding["title"] == "Placeholder text (mandatory disclosure)"
assert file_finding["fix"] == "Replace <script> | content\nand re-run"
assert ra.markdown_cell("a|b\\c\r\nd<script>") == "a\\|b\\\\c<br>d&lt;script&gt;"

# Exercise real metadata output too, including a multiline field value.
metadata = subprocess.run(
    ["python3", "scripts/metadata-audit.py", "--name", "x" * 31,
     "--subtitle", "y" * 31, "--privacy_url", "not|a\n\nurl",
     "--support_url", "https://journal.test/help"],
    capture_output=True, text=True,
)
# a high finding exits 2 without --release-check
assert metadata.returncode == 2, (metadata.returncode, metadata.stderr)
actual = ra.parse_findings(metadata.stdout)
assert {f["field"] for f in actual if f["id"] == "BOTH-METADATA-DECORATION"} == {"name", "subtitle"}
invalid = next(f for f in actual if f["id"] == "BOTH-INVALID-METADATA-URL")
assert invalid["message"].endswith("(not|a\n\nurl)") and invalid["fix"] == "Set privacy_url to a full https URL"

with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
    assert ra.compile_report(directory, findings, ["guard crashed | retry"], {}, {}) == 2
    report = pathlib.Path(directory, "RELEASE-READINESS-REPORT.md").read_text()
    assert "Overall Compliance Status: BLOCKED" in report and "Incomplete Checks" in report
    assert "guard crashed \\| retry" in report
    assert "name is 31 chars \\| too long | Trim name to 30 characters | name | ja-JP" in report
    assert "App/A\\|B.swift:3" in report
    assert "Replace &lt;script&gt; \\| content<br>and re-run" in report
    assert "PASSED" not in report and "CLEAR TO SUBMIT" not in report
    assert ra.compile_report(directory, [], [], {}, {}) == 3
    report = pathlib.Path(directory, "RELEASE-READINESS-REPORT.md").read_text()
    assert report.count("| NO_STATIC_FINDINGS | REVIEW_REQUIRED | 0 |") == len(ra.REQUIRED_AREAS)
    for area in ra.REQUIRED_AREAS:
        section, action = ra.MANUAL_CHECKS[area]
        assert section in report and action in report
    assert "For a single app" in report and "Fleet Sweep is an optional record" in report
    assert "Re-running scanners cannot complete manual review" in report
PYR

rm -rf "$W"

# A file that calls ImageCreator and also shows the sheet is still an affected file.
IC="$(mktemp -d)"; mkdir -p "$IC/App"
printf 'import ImagePlayground\nfunc a() async throws { _ = try await ImageCreator() }\nlet v = ImagePlaygroundViewController()\n' > "$IC/App/A.swift"
printf 'import ImagePlayground\nlet v = ImagePlaygroundViewController()\n' > "$IC/App/Sheet.swift"
R="$(IC="$IC" python3 - <<'PYT'
import importlib.util, json, os
spec = importlib.util.spec_from_file_location("ra", "scripts/release-audit.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
raw = json.load(open("data/rejection-patterns.json"))
pats = raw["patterns"] if isinstance(raw, dict) else raw
pid = "APPLE-IMAGEPLAYGROUND-IMAGECREATOR-DISCONTINUED"
one = {p["id"]: p for p in pats if p["id"] == pid}
print(sorted(m.find_affected_files(os.environ["IC"], one).get(pid, [])))
PYT
)"
[ "$R" = "['App/A.swift']" ] && ok "an ImageCreator call next to the sheet is listed, a sheet-only file is not" || bad "an ImageCreator call next to the sheet is listed, a sheet-only file is not (got $R)"
rm -rf "$IC"

# A longer name, a doc mention, a comment or a string is not a call. Objective-C++ source is scanned.
IC="$(mktemp -d)"; mkdir -p "$IC/App"
printf 'import ImagePlayground\nlet r = LegacyImageCreator()\n' > "$IC/App/Legacy.swift"
printf 'Replace ImageCreator() with the sheet.\n' > "$IC/App/NOTES.md"
printf 'import ImagePlayground\n// let c = ImageCreator()\nlet s = "ImageCreator()"\n/* ImageCreator.x */\n' > "$IC/App/Commented.swift"
printf 'import ImagePlayground\nlet c = ImagePlayground.ImageCreator()\n' > "$IC/App/Qual.swift"
printf 'auto c = ImageCreator();\n' > "$IC/App/Bridge.mm"
R="$(IC="$IC" python3 - <<'PYT'
import importlib.util, json, os
spec = importlib.util.spec_from_file_location("ra", "scripts/release-audit.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
with open("data/rejection-patterns.json") as fh:
    raw = json.load(fh)
pats = raw["patterns"] if isinstance(raw, dict) else raw
pid = "APPLE-IMAGEPLAYGROUND-IMAGECREATOR-DISCONTINUED"
one = {p["id"]: p for p in pats if p["id"] == pid}
print(sorted(m.find_affected_files(os.environ["IC"], one).get(pid, [])))
PYT
)"
[ "$R" = "['App/Bridge.mm', 'App/Qual.swift']" ] && ok "LegacyImageCreator(, a .md mention, a comment and a string are not listed" || bad "LegacyImageCreator(, a .md mention, a comment and a string are not listed (got $R)"
rm -rf "$IC"

python3 scripts/test-release-audit-area.py && ok "area status reflects coverage" || bad "area status reflects coverage"

echo "release-audit-test: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
