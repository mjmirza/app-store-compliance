#!/usr/bin/env bash
# Tests scripts/install.sh against a throwaway config directory. Never touches the real ~/.claude.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

PASS=0
FAIL=0
ok()  { PASS=$((PASS+1)); printf 'PASS  %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf 'FAIL  %s\n' "$1"; }

INSTALL="$PWD/scripts/install.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
fresh() { C="$WORK/c$RANDOM$RANDOM"; mkdir -p "$C"; }
run()   { CLAUDE_CONFIG_DIR="$C" bash "$INSTALL" "$@" 2>&1; }
hooks() { python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(sum("launchtower-guard.sh" in h.get("command","") for e in d.get("hooks",{}).get("PreToolUse",[]) for h in e.get("hooks",[])))' "$C/settings.json"; }

# 1 a fresh install lands every part and proves itself
fresh
OUT="$(run)"; RC=$?
[ "$RC" -eq 0 ] && ok "fresh install exits 0" || bad "fresh install exits 0 (rc=$RC)"
[ -x "$C/hooks/launchtower-guard.sh" ] && ok "guard is installed and executable" || bad "guard is installed and executable"
CANONICAL_GUARD="$(cd "$C/hooks" && pwd -P)/launchtower-guard.sh"
awk -F '\t' -v path="$CANONICAL_GUARD" 'NF == 2 && $1 == "claude" && $2 == path { found=1 } END { exit !found }' "$C/skills/app-store-compliance/.guards" \
  && ok "custom Claude install records the exact guard path in its nearby skill" || bad "custom Claude install records guard ownership"
for p in SKILL.md data/rejection-patterns.json data/regulatory-deadlines.json docs/APPLE.md references scripts/deadline-checker.py scripts/validate-privacy-manifest.py scripts/android-target-sdk.py templates .citation-allowlist; do
  [ -e "$C/skills/app-store-compliance/$p" ] || { bad "skill payload has $p"; continue; }
done
[ -e "$C/skills/app-store-compliance/.citation-allowlist" ] && ok "skill payload is complete, allowlist included" || bad "skill payload is complete, allowlist included"
[ -f "$C/commands/launchtower-audit.md" ] && ok "slash command is installed" || bad "slash command is installed"
[ "$(hooks)" = "1" ] && ok "hook is registered once in settings.json" || bad "hook is registered once in settings.json (got $(hooks))"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); e=[h for x in d["hooks"]["PreToolUse"] if x.get("matcher")=="Bash" for h in x["hooks"] if "launchtower-guard.sh" in h["command"]]; sys.exit(0 if e and e[0].get("timeout",0)>=120 and e[0].get("type")=="command" else 1)' "$C/settings.json" && ok "hook entry is a Bash PreToolUse command with a 120 second timeout" || bad "hook entry is a Bash PreToolUse command with a 120 second timeout"
grep -q "^Install verified\." <<<"$OUT" && ok "install ends with a verified line" || bad "install ends with a verified line"
grep -q "bash .*launchtower-guard.sh /path/to/your/app" <<<"$OUT" && ok "install prints the one command to run next" || bad "install prints the one command to run next"

# 2 running it again changes nothing and adds no second entry
BEFORE="$(cat "$C/settings.json")"
printf 'other-tool\t/private/other/guard.sh\n' >> "$C/skills/app-store-compliance/.guards"
run >/dev/null; RC=$?
[ "$RC" -eq 0 ] && [ "$(hooks)" = "1" ] && [ "$BEFORE" = "$(cat "$C/settings.json")" ] && ok "a second run is idempotent" || bad "a second run is idempotent (rc=$RC entries=$(hooks))"
[ "$(awk -F '\t' '$1 == "claude" { n++ } END { print n+0 }' "$C/skills/app-store-compliance/.guards")" = 1 ] \
  && grep -q '/private/other/guard.sh' "$C/skills/app-store-compliance/.guards" \
  && ok "a Claude reinstall keeps one ownership record and preserves other records" || bad "a Claude reinstall preserves ownership records"

# 3 existing settings survive, and a backup is written
fresh
printf '{"model":"opus","hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"bash ~/other.sh"}]}],"Stop":[{"hooks":[{"type":"command","command":"x"}]}]},"permissions":{"allow":["Read"]}}' > "$C/settings.json"
run >/dev/null
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); cmds=[h["command"] for e in d["hooks"]["PreToolUse"] for h in e["hooks"]]; sys.exit(0 if d["model"]=="opus" and d["permissions"]=={"allow":["Read"]} and "bash ~/other.sh" in cmds and len(d["hooks"]["Stop"])==1 else 1)' "$C/settings.json" && ok "existing keys and hooks are preserved" || bad "existing keys and hooks are preserved"
ls "$C"/settings.json.bak-* >/dev/null 2>&1 && ok "a backup of settings.json is kept" || bad "a backup of settings.json is kept"

# 4 a settings.json that is not valid JSON is never rewritten
fresh
printf '{ "model": "opus", broken' > "$C/settings.json"
OUT="$(run)"; RC=$?
[ "$(cat "$C/settings.json")" = '{ "model": "opus", broken' ] && ok "an unreadable settings.json is left untouched" || bad "an unreadable settings.json is left untouched"
grep -q '"PreToolUse"' <<<"$OUT" && [ "$RC" -eq 1 ] && ok "it prints the block to add by hand and exits 1" || bad "it prints the block to add by hand and exits 1 (rc=$RC)"

# 5 dry run writes nothing
fresh
OUT="$(run --dry-run)"; RC=$?
[ "$RC" -eq 0 ] && [ -z "$(ls -A "$C")" ] && grep -q "Dry run" <<<"$OUT" && ok "dry run writes nothing" || bad "dry run writes nothing (rc=$RC)"

# 6 doctor fails before an install and passes after
fresh
run doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "doctor fails when nothing is installed" || bad "doctor fails when nothing is installed (rc=$RC)"
run >/dev/null
OUT="$(run doctor)"; RC=$?
[ "$RC" -eq 0 ] && grep -q "^Install verified\." <<<"$OUT" && ok "doctor passes after an install" || bad "doctor passes after an install (rc=$RC)"
grep -q 'blocks the validator-only privacy manifest fixture' <<<"$OUT" && ok "doctor proves the manifest validator through the installed hook" || bad "doctor proves the manifest validator through the installed hook"
# A standalone installed guard must find its owned nearby payload without the install-time override.
FX="$WORK/owned-nearby-app"; mkdir -p "$FX"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$FX/Info.plist"
printf 'import Foundation\nlet privacyPolicy = "https://example.com/privacy"\n' > "$FX/App.swift"
printf '<plist><dict><key>NSPrivacyTracking</key><false/><key>NSPrivacyCollectedDataTypes</key><array/><key>NSPrivacyAccessedAPITypes</key><array/></dict></plist>' > "$FX/PrivacyInfo.xcprivacy"
OUT="$(env -u CLAUDE_CONFIG_DIR bash "$C/hooks/launchtower-guard.sh" "$FX" 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && grep -q 'APPLE-MANIFEST-API-TYPES-EMPTY' <<<"$OUT" \
  && ok "custom Claude guard finds its owned payload without CLAUDE_CONFIG_DIR" || bad "custom Claude guard finds its payload without the config override (rc=$RC)"
cp "$C/skills/app-store-compliance/.guards" "$WORK/claude-guards"
printf 'claude\t/another/config/hooks/launchtower-guard.sh\n' > "$C/skills/app-store-compliance/.guards"
OUT="$(env -u CLAUDE_CONFIG_DIR bash "$C/hooks/launchtower-guard.sh" "$FX" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q 'APPLE-MANIFEST-VALIDATOR-UNAVAILABLE' <<<"$OUT" && ! grep -q 'APPLE-MANIFEST-API-TYPES-EMPTY' <<<"$OUT" \
  && ok "custom Claude guard rejects a nearby payload owned by another guard" || bad "custom Claude guard rejects another guard's nearby payload (rc=$RC)"
mv "$WORK/claude-guards" "$C/skills/app-store-compliance/.guards"
mv "$C/skills/app-store-compliance/scripts/android-target-sdk.py" "$WORK/android-target-sdk.py"
run doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "doctor rejects a payload without the Android SDK helper" || bad "doctor rejects a payload without the Android SDK helper (rc=$RC)"
mv "$WORK/android-target-sdk.py" "$C/skills/app-store-compliance/scripts/android-target-sdk.py"
cp "$C/skills/app-store-compliance/scripts/validate-privacy-manifest.py" "$WORK/validate-privacy-manifest.py"
printf '#!/usr/bin/env python3\nraise SystemExit(0)\n' > "$C/skills/app-store-compliance/scripts/validate-privacy-manifest.py"
OUT="$(run doctor)"; RC=$?
[ "$RC" -eq 1 ] && grep -q 'did not block and report the validator-only' <<<"$OUT" \
  && ok "doctor rejects a manifest validator that silently skips findings" || bad "doctor rejects a no-op manifest validator (rc=$RC)"
mv "$WORK/validate-privacy-manifest.py" "$C/skills/app-store-compliance/scripts/validate-privacy-manifest.py"

# 7 doctor notices a guard that was edited or is stale
printf '\n# local edit\n' >> "$C/hooks/launchtower-guard.sh"
OUT="$(run doctor)"; RC=$?
grep -q "differs from this checkout" <<<"$OUT" && ok "doctor reports a guard that differs from the checkout" || bad "doctor reports a guard that differs from the checkout"

# 8 doctor catches a guard that no longer blocks
printf '#!/usr/bin/env bash\nexit 0\n' > "$C/hooks/launchtower-guard.sh"
run doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "doctor fails when the guard does not block a bad app" || bad "doctor fails when the guard does not block a bad app (rc=$RC)"

# 9 with no python3 and no jq the files still install and the settings block is printed
fresh
SHIM="$(mktemp -d)"
for b in bash cp rm mkdir chmod cat grep sed awk find xargs tr head tail mktemp printf wc sort uniq cut dirname basename date cmp mv ls env plutil xmllint; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$SHIM/$b"; done
OUT="$(PATH="$SHIM" CLAUDE_CONFIG_DIR="$C" bash "$INSTALL" 2>&1)"; RC=$?
[ -x "$C/hooks/launchtower-guard.sh" ] && [ ! -f "$C/settings.json" ] && grep -q '"PreToolUse"' <<<"$OUT" && [ "$RC" -eq 1 ] && ok "without python3 or jq the block is printed for a manual paste" || bad "without python3 or jq the block is printed for a manual paste (rc=$RC)"
rm -rf "$SHIM"

# 10 uninstall removes only what the installer added
fresh
printf '{"hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"bash ~/other.sh"}]}]}}' > "$C/settings.json"
run >/dev/null
run uninstall >/dev/null; RC=$?
[ "$RC" -eq 0 ] && [ ! -e "$C/hooks/launchtower-guard.sh" ] && [ ! -e "$C/skills/app-store-compliance" ] && [ "$(hooks)" = "0" ] && grep -q "other.sh" "$C/settings.json" && ok "uninstall removes the guard, skill and entry, and keeps other hooks" || bad "uninstall removes the guard, skill and entry, and keeps other hooks (rc=$RC)"

# 10b a settings.json that cannot be edited keeps every file, so the registered hook never points at a missing guard
fresh
run >/dev/null
printf '{"hooks": broken' > "$C/settings.json"
OUT="$(run uninstall)"; RC=$?
[ "$RC" -eq 1 ] && [ -x "$C/hooks/launchtower-guard.sh" ] && [ -e "$C/skills/app-store-compliance" ] && [ -f "$C/commands/launchtower-audit.md" ] && grep -q "nothing was removed" <<<"$OUT" && ok "an uneditable settings.json stops uninstall before any file is removed" || bad "an uneditable settings.json stops uninstall before any file is removed (rc=$RC)"

# A failed hook removal must leave its executable and payload available until the settings are fixed.
fresh
printf '{"hooks":{"PreToolUse":{}}}' > "$C/settings.json"
BEFORE="$(cat "$C/settings.json")"
mkdir -p "$C/hooks" "$C/commands" "$C/skills/app-store-compliance"
printf '#!/bin/bash\nexit 2\n' > "$C/hooks/launchtower-guard.sh"
chmod +x "$C/hooks/launchtower-guard.sh"
touch "$C/commands/launchtower-audit.md" "$C/skills/app-store-compliance/SKILL.md"
OUT="$(run uninstall)"; RC=$?
[ "$RC" -eq 1 ] && [ "$BEFORE" = "$(cat "$C/settings.json")" ] && [ -x "$C/hooks/launchtower-guard.sh" ] && [ -f "$C/commands/launchtower-audit.md" ] && [ -f "$C/skills/app-store-compliance/SKILL.md" ] && ! grep -q '^Removed' <<<"$OUT" \
  && ok "claude keeps its payload when uninstall cannot remove the hook" || bad "claude keeps its payload when uninstall cannot remove the hook (rc=$RC)"

# 11 an unknown subcommand is refused
fresh
run frobnicate >/dev/null; RC=$?
[ "$RC" -eq 2 ] && [ -z "$(ls -A "$C")" ] && ok "an unknown subcommand exits 2 and writes nothing" || bad "an unknown subcommand exits 2 and writes nothing (rc=$RC)"

# 12 an entry that names the guard but cannot fire for Bash does not count as registered
bash_entries() { python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(sum(1 for e in d["hooks"]["PreToolUse"] if e.get("matcher")=="Bash" for h in e["hooks"] if h.get("command","").startswith("bash ") and "#" not in h["command"] and h["command"].rstrip().rstrip(chr(39)).endswith("launchtower-guard.sh")))' "$C/settings.json"; }
fresh
printf '{"hooks":{"PreToolUse":[{"matcher":"Read","hooks":[{"type":"command","command":"bash ~/.claude/hooks/launchtower-guard.sh"}]},{"matcher":"Bash","hooks":[{"type":"command","command":"true # launchtower-guard.sh"}]}]}}' > "$C/settings.json"
run >/dev/null; RC=$?
[ "$RC" -eq 0 ] && [ "$(bash_entries)" = "1" ] && ok "a guard entry on the wrong matcher or behind a comment is not trusted, a working one is added" || bad "a guard entry on the wrong matcher or behind a comment is not trusted (rc=$RC)"

# 13 a config folder with a space still yields a hook command the shell can run, and it blocks
C="$WORK/claude config $RANDOM"; mkdir -p "$C"
OUT="$(run)"; RC=$?
HOOKCMD="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print([h["command"] for e in d["hooks"]["PreToolUse"] for h in e["hooks"]][0])' "$C/settings.json")"
FX="$(mktemp -d)"; mkdir -p "$FX/App"; printf '<plist><dict></dict></plist>' > "$FX/App/Info.plist"
printf 'class A { func signIn(){} func createAccount(){} }\nlet u="https://staging.example.com"\n' > "$FX/App/X.swift"
( cd "$FX" && printf '{"tool_name":"Bash","tool_input":{"command":"fastlane deliver"}}' | env -u CLAUDE_PROJECT_DIR bash -c "$HOOKCMD" >/dev/null 2>&1 ); HRC=$?
[ "$RC" -eq 0 ] && [ "$HRC" -eq 2 ] && ok "a config path with a space gives a runnable hook command that blocks" || bad "a config path with a space gives a runnable hook command that blocks (install rc=$RC hook rc=$HRC)"
rm -rf "$FX"

# 14 doctor runs the registered command itself, so an entry that cannot fire fails the check
fresh; run >/dev/null
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["hooks"]["PreToolUse"][0]["hooks"][0]["command"]="bash /no/such/launchtower-guard.sh"; json.dump(d,open(p,"w"))' "$C/settings.json"
run doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "doctor fails when the registered command cannot run" || bad "doctor fails when the registered command cannot run (rc=$RC)"
for patch in 'h["type"]="prompt"' 'h["timeout"]=1'; do
  fresh; run >/dev/null
  python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); h=d["hooks"]["PreToolUse"][0]["hooks"][0]; exec(sys.argv[2]); json.dump(d,open(p,"w"))' "$C/settings.json" "$patch"
  run doctor >/dev/null; RC=$?
  [ "$RC" -eq 1 ] && ok "doctor fails for a hook Claude would not run as intended. $patch" || bad "doctor fails for a hook Claude would not run as intended. $patch (rc=$RC)"
done

# 15 a settings.json with a repeated key is ambiguous and is never rewritten
fresh
printf '{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"x"}]}]},"hooks":{"PreToolUse":[]}}' > "$C/settings.json"; BEFORE="$(cat "$C/settings.json")"
OUT="$(run)"; RC=$?
[ "$BEFORE" = "$(cat "$C/settings.json")" ] && [ "$RC" -eq 1 ] && grep -q '"PreToolUse"' <<<"$OUT" && ok "a repeated key leaves settings.json untouched" || bad "a repeated key leaves settings.json untouched (rc=$RC)"

# 16 a read-only settings.json is respected
fresh
printf '{"model":"opus"}' > "$C/settings.json"; chmod 0444 "$C/settings.json"
run >/dev/null; RC=$?
[ "$(cat "$C/settings.json")" = '{"model":"opus"}' ] && [ "$RC" -eq 1 ] && ok "a read-only settings.json is left untouched" || bad "a read-only settings.json is left untouched (rc=$RC)"
chmod 0644 "$C/settings.json"

# 17 with jq and no python3 the hook is still merged, other keys kept, and a second run adds nothing
if command -v jq >/dev/null 2>&1; then
  fresh
  SHIM="$(mktemp -d)"
  for b in bash cp rm mkdir chmod cat grep sed awk find xargs tr head tail mktemp printf wc sort uniq cut dirname basename date cmp mv ls env plutil xmllint file od comm tee sleep expr touch jq; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$SHIM/$b"; done
  printf '{"model":"opus","hooks":{"Stop":[]}}' > "$C/settings.json"
  OUT="$(PATH="$SHIM" CLAUDE_CONFIG_DIR="$C" bash "$INSTALL" 2>&1)"; RC=$?
  PATH="$SHIM" CLAUDE_CONFIG_DIR="$C" bash "$INSTALL" >/dev/null 2>&1
  [ "$RC" -eq 0 ] && grep -q 'Installed, but not fully verified' <<<"$OUT" && ! grep -q '^Install verified' <<<"$OUT" \
    && grep -q 'Android target SDK resolution, privacy manifest validation and deadline checks' <<<"$OUT" \
    && [ "$(hooks)" = "1" ] && grep -q '"opus"' "$C/settings.json" && ok "with jq only the hook is merged once and its missing Python checks are explicit" || bad "with jq only the hook is merged once and reported as partly verified (rc=$RC entries=$(hooks))"
  # jq keeps only the last of two repeated keys, so a repeated key must stop the jq path too
  for body in '{"permissions":{"deny":["Bash(*)"]},"permissions":{"allow":["Bash(*)"]}}' '{"hooks":{"PreToolUse":[]},"a":{"b":1,"b":2}}'; do
    fresh; printf '%s' "$body" > "$C/settings.json"
    OUT="$(PATH="$SHIM" CLAUDE_CONFIG_DIR="$C" bash "$INSTALL" 2>&1)"; RC=$?
    [ "$RC" -eq 1 ] && [ "$(cat "$C/settings.json")" = "$body" ] && grep -q '"PreToolUse"' <<<"$OUT" && ok "with jq only a repeated key leaves settings.json untouched" || bad "with jq only a repeated key leaves settings.json untouched (rc=$RC)"
  done
  rm -rf "$SHIM"
fi

# 18 a hook for a guard of the same file name in another folder is somebody else's. It is not trusted and not removed.
fresh
python3 -c 'import json,sys; json.dump({"hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"bash /opt/other/launchtower-guard.sh"}]}]}}, sys.stdout)' > "$C/settings.json"
run >/dev/null; RC=$?
[ "$RC" -eq 0 ] && [ "$(hooks "$C/settings.json")" = "2" ] && ok "a same-named guard in another folder does not count as installed" || bad "a same-named guard in another folder does not count as installed (rc=$RC entries=$(hooks "$C/settings.json"))"
run uninstall >/dev/null
[ "$(hooks "$C/settings.json")" = "1" ] && grep -q "/opt/other/launchtower-guard.sh" "$C/settings.json" && ok "uninstall leaves the other folder's hook in place" || bad "uninstall leaves the other folder's hook in place (entries=$(hooks "$C/settings.json"))"

# 19 no HOME and no CLAUDE_CONFIG_DIR is a clear message, never a crash. HOME alone missing still works.
OUT="$(env -u HOME -u CLAUDE_CONFIG_DIR bash "$INSTALL" --dry-run 2>&1)"; RC=$?
[ "$RC" -ne 0 ] && grep -q 'HOME is not set' <<<"$OUT" && ! grep -q 'unbound variable' <<<"$OUT" && ok "an unset HOME is reported, not a crash" || bad "an unset HOME is reported, not a crash (rc=$RC)"
fresh
OUT="$(env -u HOME CLAUDE_CONFIG_DIR="$C" bash "$INSTALL" --dry-run 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && ! grep -q 'unbound variable' <<<"$OUT" && ok "a custom folder works with HOME unset" || bad "a custom folder works with HOME unset (rc=$RC)"
# 20 the default folder written with a braced HOME is still this folder's hook, so no second entry is added.
H="$WORK/home$RANDOM"; mkdir -p "$H/.claude"
C="$H/.claude"
python3 -c 'import json,sys; json.dump({"hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"bash \"${HOME}/.claude/hooks/launchtower-guard.sh\"","timeout":120}]}]}}, sys.stdout)' > "$H/.claude/settings.json"
env -u CLAUDE_CONFIG_DIR HOME="$H" bash "$INSTALL" >/dev/null 2>&1; RC=$?
[ "$RC" -eq 0 ] && [ "$(hooks)" = "1" ] && ok "a hook written with a braced HOME counts as installed" || bad "a hook written with a braced HOME counts as installed (rc=$RC entries=$(hooks))"

# 21 a hook that runs some other script and only passes this guard's path as an argument is not ours.
fresh
python3 - "$C" > "$C/settings.json" <<'PYT'
import json, sys
cmd = "bash %s/hooks/audit-wrapper.sh --guard %s/hooks/launchtower-guard.sh" % (sys.argv[1], sys.argv[1])
json.dump({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": cmd}]}]}}, sys.stdout)
PYT
run >/dev/null; RC=$?
[ "$RC" -eq 0 ] && [ "$(hooks)" = "2" ] && ok "a wrapper that only names the guard as an argument does not count as installed" || bad "a wrapper that only names the guard as an argument does not count as installed (rc=$RC entries=$(hooks))"
run uninstall >/dev/null
[ "$(hooks)" = "1" ] && grep -q "audit-wrapper.sh" "$C/settings.json" && ok "uninstall leaves the wrapper hook in place" || bad "uninstall leaves the wrapper hook in place (entries=$(hooks))"

# 22 only the exact command counts. A longer file name, or the path run without bash, is somebody else's hook.
for OTHER in "bash $WORK/x/hooks/launchtower-guard.sh.backdoor" "$WORK/x/hooks/launchtower-guard.sh"; do
  C="$WORK/x"; rm -rf "$C"; mkdir -p "$C"
  python3 -c 'import json,sys; json.dump({"hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":sys.argv[1]}]}]}}, sys.stdout)' "$OTHER" > "$C/settings.json"
  run >/dev/null; RC=$?
  [ "$RC" -eq 0 ] && [ "$(hooks)" = "2" ] && ok "a look-alike command is not taken for this guard (${OTHER##*/})" || bad "a look-alike command is not taken for this guard (${OTHER##*/}) (rc=$RC entries=$(hooks))"
  run uninstall >/dev/null
  [ "$(hooks)" = "1" ] && grep -qF "$OTHER" "$C/settings.json" && ok "uninstall leaves the look-alike in place (${OTHER##*/})" || bad "uninstall leaves the look-alike in place (${OTHER##*/}) (entries=$(hooks))"
done

# 23 a config folder with an apostrophe in its name installs once, verifies, and uninstalls.
C="$WORK/O'Reilly cfg"; mkdir -p "$C"
OUT="$(run)"; RC=$?
run >/dev/null
[ "$RC" -eq 0 ] && [ "$(hooks)" = "1" ] && ok "a folder with an apostrophe installs once and verifies" || bad "a folder with an apostrophe installs once and verifies (rc=$RC entries=$(hooks))"
run doctor >/dev/null; RC=$?
[ "$RC" -eq 0 ] && ok "doctor passes for a folder with an apostrophe" || bad "doctor passes for a folder with an apostrophe (rc=$RC)"
run uninstall >/dev/null
[ "$(hooks)" = "0" ] && ok "uninstall removes the hook for a folder with an apostrophe" || bad "uninstall removes the hook for a folder with an apostrophe (entries=$(hooks))"

# 24 the installed version is recorded and reported, so a user can tell what they run
fresh
run >/dev/null
V="$(cat VERSION 2>/dev/null)"
[ -n "$V" ] && [ "$(cat "$C/skills/app-store-compliance/VERSION" 2>/dev/null)" = "$V" ] && ok "install records the playbook version" || bad "install records the playbook version (repo=$V)"
OUT="$(run doctor)"; grep -q "^  ok    version $V" <<<"$OUT" && ok "doctor prints the installed version" || bad "doctor prints the installed version"
[ "$(run --version)" = "app-store-compliance $V" ] && ok "--version prints the checkout version" || bad "--version prints the checkout version"

# 25 on Windows (Git Bash, MSYS, Cygwin) the hook also covers PowerShell, and doctor proves a PowerShell call is blocked
fresh
OUT="$(ASC_UNAME=MINGW64_NT-10.0 run)"; RC=$?
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); m=[e["matcher"] for e in d["hooks"]["PreToolUse"]]; sys.exit(0 if m==["Bash|PowerShell"] else 1)' "$C/settings.json" && [ "$RC" -eq 0 ] && ok "Git Bash registers Bash|PowerShell" || bad "Git Bash registers Bash|PowerShell (rc=$RC)"
grep -q "blocks a submit command run through PowerShell" <<<"$OUT" && ok "doctor proves the PowerShell path on Windows" || bad "doctor proves the PowerShell path on Windows"
fresh; run >/dev/null
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); m=[e["matcher"] for e in d["hooks"]["PreToolUse"]]; sys.exit(0 if m==["Bash"] else 1)' "$C/settings.json" && ok "macOS and Linux keep the Bash matcher" || bad "macOS and Linux keep the Bash matcher"

# 26 a Bash-only entry written by an older install on Windows is upgraded to Bash|PowerShell, and doctor checks the matcher
fresh; run >/dev/null
ASC_UNAME=MINGW64_NT-10.0 run doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "Windows doctor fails while the matcher covers only Bash" || bad "Windows doctor fails while the matcher covers only Bash (rc=$RC)"
OUT="$(ASC_UNAME=MINGW64_NT-10.0 run)"; RC=$?
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); m=[e["matcher"] for e in d["hooks"]["PreToolUse"]]; sys.exit(0 if m==["Bash|PowerShell"] else 1)' "$C/settings.json" && [ "$(hooks)" = "1" ] && [ "$RC" -eq 0 ] \
  && ok "a Windows reinstall upgrades the owned Bash matcher once" || bad "a Windows reinstall upgrades the owned Bash matcher once (rc=$RC entries=$(hooks))"
ASC_UNAME=MINGW64_NT-10.0 run doctor >/dev/null; RC=$?
[ "$RC" -eq 0 ] && ok "Windows doctor passes after the upgrade" || bad "Windows doctor passes after the upgrade (rc=$RC)"
if command -v jq >/dev/null 2>&1; then
  fresh; run >/dev/null
  SHIM="$(mktemp -d)"
  for b in bash cp rm mkdir chmod cat grep sed awk find xargs tr head tail mktemp printf wc sort uniq cut dirname basename date cmp mv ls env plutil xmllint file od comm tee sleep expr touch jq; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$SHIM/$b"; done
  OUT="$(ASC_UNAME=MINGW64_NT-10.0 PATH="$SHIM" CLAUDE_CONFIG_DIR="$C" bash "$INSTALL" 2>&1)"; RC=$?
  python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); m=[e["matcher"] for e in d["hooks"]["PreToolUse"]]; sys.exit(0 if m==["Bash|PowerShell"] else 1)' "$C/settings.json" && [ "$(hooks)" = "1" ] && [ "$RC" -eq 0 ] \
    && ok "with jq only a Windows reinstall upgrades the matcher once" || bad "with jq only a Windows reinstall upgrades the matcher once (rc=$RC entries=$(hooks))"
  # an old Bash-only entry is still removed by a jq-only Windows uninstall
  fresh; run >/dev/null
  ASC_UNAME=MINGW64_NT-10.0 PATH="$SHIM" CLAUDE_CONFIG_DIR="$C" bash "$INSTALL" uninstall >/dev/null 2>&1; RC=$?
  [ "$(hooks)" = "0" ] && [ "$RC" -eq 0 ] && ok "with jq only a Windows uninstall removes an old Bash-only entry" || bad "with jq only a Windows uninstall removes an old Bash-only entry (rc=$RC entries=$(hooks))"
  rm -rf "$SHIM"
fi

# an async guard runs in the background and cannot block, so doctor fails and install repairs it, with python3 and with jq only
mkasync() { python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); [h.__setitem__("async", True) for e in d["hooks"]["PreToolUse"] for h in e["hooks"] if "guard.sh" in h["command"]]; json.dump(d, open(p,"w"))' "$C/settings.json"; }
noasync() { python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if all(not h.get("async") for e in d["hooks"]["PreToolUse"] for h in e["hooks"] if "guard.sh" in h["command"]) else 1)' "$C/settings.json"; }
fresh; run >/dev/null; mkasync
run doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "doctor fails on an async guard hook" || bad "doctor fails on an async guard hook (rc=$RC)"
run >/dev/null; noasync && [ "$(hooks)" = "1" ] && ok "install repairs an async guard hook" || bad "install repairs an async guard hook"
if command -v jq >/dev/null 2>&1; then
  fresh; run >/dev/null; mkasync
  JQS="$(mktemp -d)"
  for b in bash cp rm mkdir chmod cat grep sed awk find xargs tr head tail mktemp printf wc sort uniq cut dirname basename date cmp mv ls env jq plutil xmllint; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$JQS/$b"; done
  PATH="$JQS" CLAUDE_CONFIG_DIR="$C" bash "$INSTALL" doctor >/dev/null 2>&1; RC=$?
  [ "$RC" -eq 1 ] && ok "jq-only doctor fails on an async guard hook" || bad "jq-only doctor fails on an async guard hook (rc=$RC)"
  PATH="$JQS" CLAUDE_CONFIG_DIR="$C" bash "$INSTALL" >/dev/null 2>&1
  noasync && [ "$(hooks)" = "1" ] && ok "jq-only install repairs an async guard hook" || bad "jq-only install repairs an async guard hook"
  rm -rf "$JQS"
fi

# a jq-only install repairs an owned hook whose timeout is too short or whose type is not a command
if command -v jq >/dev/null 2>&1; then
  for fix in 'h["timeout"]=1' 'h["type"]="prompt"'; do
    fresh; run >/dev/null
    python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p))
for e in d["hooks"]["PreToolUse"]:
    for h in e["hooks"]:
        if "guard.sh" in h["command"]: '"$fix"'
json.dump(d, open(p,"w"))' "$C/settings.json"
    JQS="$(mktemp -d)"
    for b in bash cp rm mkdir chmod cat grep sed awk find xargs tr head tail mktemp printf wc sort uniq cut dirname basename date cmp mv ls env jq plutil xmllint; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$JQS/$b"; done
    PATH="$JQS" CLAUDE_CONFIG_DIR="$C" bash "$INSTALL" >/dev/null 2>&1
    python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); hs=[h for e in d["hooks"]["PreToolUse"] for h in e["hooks"] if "guard.sh" in h["command"]]; sys.exit(0 if len(hs)==1 and hs[0].get("type","command")=="command" and hs[0].get("timeout",600)>=120 else 1)' "$C/settings.json" \
      && ok "jq-only install repairs an owned hook ($fix)" || bad "jq-only install repairs an owned hook ($fix)"
    rm -rf "$JQS"
  done
fi

# 18 an install made under the old StoreGate names is replaced by one under the Launch Tower names
# oldify turns a fresh install into what the old installer left behind: the old file names, the old hook entry and registry line
oldify() {
  local d="$1"
  mv "$d/hooks/launchtower-guard.sh" "$d/hooks/storegate-guard.sh"
  mv "$d/commands/launchtower-audit.md" "$d/commands/storegate-audit.md"
  sed -i.orig 's#launchtower-guard\.sh#storegate-guard.sh#g' "$d/settings.json" "$d/skills/app-store-compliance/.guards"
  rm -f "$d/settings.json.orig" "$d/skills/app-store-compliance/.guards.orig"
}
old_entries() { python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(sum("storegate-guard.sh" in h.get("command","") for e in d.get("hooks",{}).get("PreToolUse",[]) for h in e.get("hooks",[])))' "$C/settings.json"; }
new_entries() { hooks; }
fresh; run >/dev/null; oldify "$C"
python3 - "$C" <<'PYT'
import json, sys
p = sys.argv[1] + "/settings.json"
d = json.load(open(p))
d["model"] = "opus"
d["hooks"]["PreToolUse"].insert(0, {"matcher": "Read", "hooks": [{"type": "command", "command": "bash /opt/other/keep.sh"}]})
json.dump(d, open(p, "w"))
PYT
[ "$(old_entries)" = "1" ] && [ -f "$C/hooks/storegate-guard.sh" ] || bad "setup for the old-name migration has the old entry and file"
OUT="$(run)"; RC=$?
[ "$RC" -eq 0 ] && [ "$(new_entries)" = "1" ] && [ "$(old_entries)" = "0" ] && [ -x "$C/hooks/launchtower-guard.sh" ] \
  && [ ! -e "$C/hooks/storegate-guard.sh" ] && [ ! -e "$C/commands/storegate-audit.md" ] && [ -f "$C/commands/launchtower-audit.md" ] \
  && grep -q '"opus"' "$C/settings.json" && grep -q 'keep.sh' "$C/settings.json" \
  && ! grep -q 'storegate' "$C/skills/app-store-compliance/.guards" \
  && ok "an install under the old names is replaced: one new entry, no old file, no old registry line, other keys kept" \
  || bad "an install under the old names is replaced (rc=$RC new=$(new_entries) old=$(old_entries))"
OUT2="$(run)"; RC2=$?
[ "$RC2" -eq 0 ] && [ "$(new_entries)" = "1" ] && ok "a second install after the migration adds nothing" || bad "a second install after the migration adds nothing (rc=$RC2 entries=$(new_entries))"

# 18b a hook the person wrote around the old file name keeps the old file, so it is not switched off in silence
fresh; run >/dev/null; oldify "$C"
python3 - "$C" <<'PYT'
import json, sys
c = sys.argv[1]
p = c + "/settings.json"
d = json.load(open(p))
d["hooks"]["PreToolUse"].append({"matcher": "Bash", "hooks": [{"type": "command", "command": "bash %s/hooks/audit-wrapper.sh --guard %s/hooks/storegate-guard.sh" % (c, c)}]})
json.dump(d, open(p, "w"))
PYT
OUT="$(run)"; RC=$?
[ "$RC" -eq 0 ] && [ "$(new_entries)" = "1" ] && [ -f "$C/hooks/storegate-guard.sh" ] && grep -q 'audit-wrapper.sh' "$C/settings.json" \
  && grep -q 'still names storegate-guard.sh' <<<"$OUT" \
  && ok "an entry written around the old file name keeps the old guard file and says so" \
  || bad "an entry written around the old file name keeps the old guard file and says so (rc=$RC)"

# 18c when settings.json cannot be edited, the old hook and the file it runs stay as they were
fresh; run >/dev/null; oldify "$C"
printf '{"hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"bash %s/hooks/storegate-guard.sh"}]}]},"a":{"b":1,"b":2}}' "$C" > "$C/settings.json"
BEFORE="$(cat "$C/settings.json")"
OUT="$(run)"; RC=$?
[ "$RC" -eq 1 ] && [ "$BEFORE" = "$(cat "$C/settings.json")" ] && [ -f "$C/hooks/storegate-guard.sh" ] && [ -f "$C/commands/storegate-audit.md" ] \
  && ok "settings.json that cannot be edited leaves the old guard file and command in place" \
  || bad "settings.json that cannot be edited leaves the old guard file and command in place (rc=$RC)"

# 18d uninstall clears an install that still has the old names
fresh; run >/dev/null; oldify "$C"
OUT="$(run uninstall)"; RC=$?
[ "$RC" -eq 0 ] && [ ! -e "$C/hooks/storegate-guard.sh" ] && [ ! -e "$C/commands/storegate-audit.md" ] && [ ! -e "$C/skills/app-store-compliance" ] \
  && [ "$(old_entries)" = "0" ] && ok "uninstall removes an install made under the old names" || bad "uninstall removes an install made under the old names (rc=$RC old=$(old_entries))"

# 18e doctor points at an old install that is still there
fresh; run >/dev/null; oldify "$C"
OUT="$(run doctor)"
grep -q 'old StoreGate names is still here' <<<"$OUT" && ok "doctor says an old-name install is still there" || bad "doctor says an old-name install is still there"

# 18f with jq and no python3 the old entry is replaced in one write as well
if command -v jq >/dev/null 2>&1; then
  fresh; run >/dev/null; oldify "$C"
  SHIM="$(mktemp -d)"
  for b in bash cp rm mkdir chmod cat grep sed awk find xargs tr head tail mktemp printf wc sort uniq cut dirname basename date cmp mv ls env plutil xmllint file od comm tee sleep expr touch jq; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$SHIM/$b"; done
  OUT="$(PATH="$SHIM" CLAUDE_CONFIG_DIR="$C" bash "$INSTALL" 2>&1)"; RC=$?
  [ "$RC" -eq 0 ] && [ "$(new_entries)" = "1" ] && [ "$(old_entries)" = "0" ] && [ ! -e "$C/hooks/storegate-guard.sh" ] && [ ! -e "$C/commands/storegate-audit.md" ] \
    && ok "with jq only an install under the old names is replaced as well" || bad "with jq only an install under the old names is replaced (rc=$RC new=$(new_entries) old=$(old_entries))"
  # and jq-only uninstall clears it
  fresh; run >/dev/null; oldify "$C"
  OUT="$(PATH="$SHIM" CLAUDE_CONFIG_DIR="$C" bash "$INSTALL" uninstall 2>&1)"; RC=$?
  [ "$RC" -eq 0 ] && [ "$(old_entries)" = "0" ] && [ ! -e "$C/hooks/storegate-guard.sh" ] && ok "with jq only uninstall removes an old-name install" || bad "with jq only uninstall removes an old-name install (rc=$RC)"
  rm -rf "$SHIM"
fi

echo ""
echo "install-test: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
