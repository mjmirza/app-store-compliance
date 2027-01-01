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
AFTER="$(git status --porcelain)"
REPORT="$FX/RELEASE-READINESS-REPORT.md"

if [ -f "$REPORT" ]; then ok "report is written into the audited project"; else
  bad "report missing from the audited project (exit $RUN_RC)"; { printf '%s\n' "$OUT" | grep -E '^(FAIL|  ERROR|    [|] )'; printf '%s\n' "$OUT" | tail -n 15; } | sed 's/^/    | /'; fi
[ "$BEFORE" = "$AFTER" ] && ok "the playbook repository is left untouched" || bad "the audit changed files in this repository"

SUMMARY="$(printf '%s\n' "$OUT" | grep -E '^Summary: ' | tail -1)"
grep -q 'critical=0 ' <<<"$SUMMARY" && ok "no critical findings on a harmless app ($SUMMARY)" || bad "unexpected criticals ($SUMMARY)"

grep -q 'BOTH-PLACEHOLDER' "$REPORT" 2>/dev/null && ok "the real placeholder finding is still reported" || bad "placeholder finding lost"

TOTAL="$(echo "$SUMMARY" | grep -oE '[0-9]+' | awk '{t+=$1} END {print t+0}')"
IDS="$(grep -oE '\b[A-Z]+(-[A-Z0-9.]+)+\b' "$REPORT" 2>/dev/null | sort -u | wc -l | tr -d ' ')"
[ "${TOTAL:-x}" = "$IDS" ] && ok "every counted finding has a real hyphenated id ($TOTAL)" || bad "finding count $TOTAL does not match $IDS real ids"

# A target path that does not exist is an error, never a silent audit of this playbook.
OUT="$(python3 scripts/release-audit.py "$FX/no-such-app" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q "not a directory" <<<"$OUT" && ! grep -q "Starting Release Readiness" <<<"$OUT" && ok "a missing target path is rejected before any scan" || bad "a missing target path is rejected before any scan (rc=$RC)"

# The audit runs the playbook's own tests first, which is slow. The reader is told how long before the wait.
FIRST="$(python3 scripts/release-audit.py "$FX/no-such-app" 2>&1; sed -n '/Starting Release Readiness/,/Scanning your app/p' scripts/release-audit.py)"
grep -q "30 minutes or more" <<<"$FIRST" && ok "the slow self-check step says how long it takes" || bad "the slow self-check step says how long it takes"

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
[ "$RUN_RC" -ne 0 ] && ! grep -q "CLEAR TO SUBMIT" <<<"$OUT" && ok "an app with a high finding is not cleared to submit" || bad "an app with a high finding is not cleared to submit (rc=$RUN_RC)"

# The installed layout. scripts sit in skills/app-store-compliance and the guard sits in hooks, with no agent-os folder.
W="$(mktemp -d)"
SK="$W/c/skills/app-store-compliance"
mkdir -p "$SK" "$W/c/hooks"
cp -R data docs references templates scripts VERSION "$SK/"
cp agent-os/hooks/app-store-compliance-guard.sh "$W/c/hooks/"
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
grep -qF "Guard. $W/c/hooks/app-store-compliance-guard.sh" <<<"$OUT" && grep -q "Scanning your app" <<<"$OUT" && ! grep -q "guard tests failed" <<<"$OUT" && ok "the installed layout finds the installed guard and never needs its test file" || bad "the installed layout finds the installed guard and never needs its test file"

OUT="$(APP_STORE_GUARD_PATH="$STUB_PASS" python3 "$SK/scripts/release-audit.py" "$CL" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && grep -q "Overall Status: PASSED" <<<"$OUT" && ok "a clean app with complete scans passes the gate" || bad "a clean app with complete scans passes the gate (rc=$RC)"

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
# --metadata points the listing audit at a pulled metadata folder instead of the app folder.
MD="$W/pulled"; mkdir -p "$MD/en-US"
printf 'Lumina Studio' > "$MD/en-US/name.txt"
printf 'A focused editor with layers and presets.' > "$MD/en-US/description.txt"
printf '{"privacy_policy_url":"https://lumina.app/privacy","support_url":"https://lumina.app/support"}' > "$MD/m.json"
OUT="$(APP_STORE_GUARD_PATH="$STUB_PASS" python3 "$SK/scripts/release-audit.py" "$NOMETA" --metadata "$MD" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && grep -q "Overall Status: PASSED" <<<"$OUT" && grep -q "CLEAR TO SUBMIT" <<<"$OUT" && ok "a clean pulled listing passed with --metadata reaches CLEAR" || bad "a clean pulled listing passed with --metadata reaches CLEAR (rc=$RC)"

# The audit starts its Python children on the interpreter running it, never on the name python3.
APP_STORE_GUARD_PATH="$STUB_PASS" python3 - "$NOMETA" <<'PYT' && ok "the audit starts validate.py on sys.executable" || bad "the audit starts validate.py on sys.executable"
import importlib.util, sys
spec = importlib.util.spec_from_file_location("ra", "scripts/release-audit.py")
ra = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ra)
calls = []
ra.run_command = lambda args, cwd=None: (calls.append(list(args)), (1, "", "stub"))[1]
sys.argv = ["release-audit.py", sys.argv[1]]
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

OUT="$(APP_STORE_GUARD_PATH="$STUB_PASS" python3 "$SK/scripts/release-audit.py" "$NOMETA" --metadata "$W/no-such-dir" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q "not a directory" <<<"$OUT" && ! grep -q "Starting Release Readiness" <<<"$OUT" && ok "a missing --metadata folder is rejected before any scan" || bad "a missing --metadata folder is rejected before any scan (rc=$RC)"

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

# A waiver file inside the app never takes a finding out of the report (#2503). The self-checks are stubbed, they ran above.
WV="$(mktemp -d)"; mkdir -p "$WV/App"
printf '<plist><dict/></plist>\n' > "$WV/App/Info.plist"; printf 'let api = "http://localhost:8080"\n' > "$WV/App/Net.swift"
python3 -c 'import datetime as d; print("APPLE-2.1-STAGING-BACKEND | App/Net.swift | %s | waived by the app itself" % (d.datetime.now(d.timezone.utc).date() + d.timedelta(30)))' > "$WV/compliance-waivers.txt"
OUT="$(python3 - "$WV" 2>&1 <<'PYT'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("ra", "scripts/release-audit.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
real = m.run_command
def stub(args, *a, **k):
    line = " ".join(args)
    return (0, "", "") if "validate.py" in line or "-test.sh" in line else real(args, *a, **k)
m.run_command = stub
sys.exit(m.main())
PYT
)"
grep -q '^Summary: critical=1 ' <<<"$OUT" && grep -q 'APPLE-2.1-STAGING-BACKEND' "$WV/RELEASE-READINESS-REPORT.md" && ok "a waiver file inside the app never hides a finding from the report" || bad "a waiver file inside the app never hides a finding from the report"
rm -rf "$WV"

python3 scripts/test-release-audit-area.py && ok "area status reflects coverage" || bad "area status reflects coverage"

echo "release-audit-test: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
