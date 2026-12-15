#!/usr/bin/env bash
# Tests install.sh --tool for every supported tool other than Claude Code, in a throwaway HOME.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

PASS=0
FAIL=0
ok()  { PASS=$((PASS+1)); printf 'PASS  %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf 'FAIL  %s\n' "$1"; }

INSTALL="$PWD/scripts/install.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
fresh() { H="$WORK/h$RANDOM$RANDOM"; mkdir -p "$H"; }
run()   { env -u QWEN_HOME -u KIMI_CODE_HOME -u COPILOT_HOME -u CODEX_HOME -u XDG_CONFIG_HOME -u CLAUDE_CONFIG_DIR -u CLAUDE_PROJECT_DIR HOME="$H" bash "$INSTALL" "$@" 2>&1; }
cfg() {
  case "$1" in
    codex) echo "$H/.codex/hooks.json" ;;
    gemini) echo "$H/.gemini/settings.json" ;;
    opencode) echo "$H/.config/opencode/plugins/app-store-compliance.js" ;;
    cursor) echo "$H/.cursor/hooks.json" ;;
    copilot) echo "$H/.copilot/hooks/app-store-compliance.json" ;;
    grok) echo "$H/.grok/hooks/app-store-compliance.json" ;;
    qwen) echo "$H/.qwen/settings.json" ;;
    kimi) echo "$H/.kimi-code/config.toml" ;;
    kiro) echo "$H/.kiro/hooks/app-store-compliance.json" ;;
    droid) echo "$H/.factory/hooks.json" ;;
    auggie) echo "$H/.augment/settings.json" ;;
    windsurf) echo "$H/.codeium/windsurf/hooks.json" ;;
  esac
}
gdir() {  # where each tool's guard lands
  case "$1" in
    opencode) echo "$H/.config/opencode/hooks" ;; kimi) echo "$H/.kimi-code/hooks" ;; droid) echo "$H/.factory/hooks" ;;
    auggie) echo "$H/.augment/hooks" ;; windsurf) echo "$H/.codeium/windsurf/hooks" ;; *) echo "$H/.$1/hooks" ;;
  esac
}
skdir() {  # where each tool's skill lands. Kiro loads skills only from ~/.kiro/skills
  if [ "$1" = "kiro" ]; then echo "$H/.kiro/skills/app-store-compliance"; else echo "$H/.agents/skills/app-store-compliance"; fi
}
count() {  # how many hook entries point at the guard
  if [ "$1" = "kimi" ] || [ "$1" = "kiro" ]; then
    if [ -f "$(cfg "$1")" ]; then grep -c "launchtower-guard.sh" "$(cfg "$1")" 2>/dev/null || true; else echo 0; fi; return
  fi
  python3 - "$1" "$(cfg "$1")" <<'PY'
import json, sys
tool, path = sys.argv[1], sys.argv[2]
key = {"codex": "PreToolUse", "gemini": "BeforeTool", "cursor": "beforeShellExecution", "copilot": "preToolUse",
       "grok": "PreToolUse", "qwen": "PreToolUse", "droid": "PreToolUse", "auggie": "PreToolUse", "windsurf": "pre_run_command"}[tool]
try:
    d = json.load(open(path))
except Exception:
    print(0); sys.exit()
box = d if tool == "droid" else d.get("hooks", {})
groups = box.get(key, [])
n = 0
for g in groups:
    items = g.get("hooks", []) if tool in ("codex", "gemini", "grok", "qwen", "droid", "auggie") else [g]
    n += sum("launchtower-guard.sh" in str(h.get("command", h.get("bash", ""))) for h in items)
print(n)
PY
}

for t in codex gemini opencode cursor copilot grok qwen kimi kiro droid auggie windsurf; do
  # 1 a fresh install verifies itself end to end
  fresh
  OUT="$(run --tool "$t")"; RC=$?
  [ "$RC" -eq 0 ] && grep -q "^Install verified\." <<<"$OUT" && ok "$t fresh install verifies" || { bad "$t fresh install verifies (rc=$RC)"; echo "$OUT" | tail -15; }
  [ -x "$(gdir "$t")/launchtower-guard.sh" ] && ok "$t guard is installed and executable" || bad "$t guard is installed and executable"
  [ -f "$(skdir "$t")/SKILL.md" ] && [ -f "$(skdir "$t")/VERSION" ] && ok "$t shared skill and version installed" || bad "$t shared skill and version installed"
  if [ "$t" != "opencode" ]; then
    [ "$(count "$t")" = "1" ] && ok "$t hook registered once" || bad "$t hook registered once (got $(count "$t"))"
    BEFORE="$(cat "$(cfg "$t")")"; run --tool "$t" >/dev/null
    [ "$BEFORE" = "$(cat "$(cfg "$t")")" ] && [ "$(count "$t")" = "1" ] && ok "$t a second run is idempotent" || bad "$t a second run is idempotent"
  else
    grep -q 'tool.execute.before' "$(cfg "$t")" && ok "$t plugin written" || bad "$t plugin written"
    # OpenCode before 1.0 loads plugin/, current OpenCode loads plugins/. Both must carry it.
    cmp -s "$(cfg "$t")" "$H/.config/opencode/plugin/app-store-compliance.js" && ok "$t plugin also in the plugin/ folder older OpenCode reads" || bad "$t plugin also in the plugin/ folder older OpenCode reads"
    grep -q "the plugin stops a submit command" <<<"$OUT" && ok "$t plugin blocks a submit command in node" || bad "$t plugin blocks a submit command in node"
  fi
  # 2 doctor passes, and fails after uninstall
  OUT="$(run --tool "$t" doctor)"; RC=$?
  [ "$RC" -eq 0 ] && ok "$t doctor passes" || bad "$t doctor passes (rc=$RC)"
  run --tool "$t" uninstall >/dev/null
  [ ! -e "$(skdir "$t")" ] && ok "$t uninstall removes the shared skill when no tool is left" || bad "$t uninstall removes the shared skill when no tool is left"
  if [ "$t" = "opencode" ]; then
    [ ! -e "$(cfg "$t")" ] && [ ! -e "$H/.config/opencode/plugin/app-store-compliance.js" ] && ok "$t uninstall removes the plugin from both folders" || bad "$t uninstall removes the plugin from both folders"
  else
    [ "$(count "$t")" = "0" ] && ok "$t uninstall removes the hook entry" || bad "$t uninstall removes the hook entry"
  fi
  run --tool "$t" doctor >/dev/null; RC=$?
  [ "$RC" -eq 1 ] && ok "$t doctor fails when nothing is installed" || bad "$t doctor fails when nothing is installed (rc=$RC)"
done

# 2b vendor-specific shapes. Copilot carries its own entry and the one VS Code reads, Auggie counts milliseconds.
fresh; run --tool copilot >/dev/null; run --tool auggie >/dev/null; run --tool windsurf >/dev/null
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); a=d["hooks"]["preToolUse"][0]; b=d["hooks"]["PreToolUse"][0]; sys.exit(0 if d["version"]==1 and a["timeoutSec"]==120 and a["bash"].endswith("guard.sh'"'"'") and b["timeout"]==120 and b["command"]==a["bash"] else 1)' "$H/.copilot/hooks/app-store-compliance.json" \
  && ok "copilot file carries the Copilot entry and the VS Code entry" || bad "copilot file carries the Copilot entry and the VS Code entry"
python3 -c 'import json,sys; a=json.load(open(sys.argv[1]))["hooks"]["preToolUse"][0]; p=a.get("powershell",""); sys.exit(0 if p.startswith("$input | & bash ") and "launchtower-guard.sh" in p and p.rstrip().endswith("exit $LASTEXITCODE") else 1)' "$H/.copilot/hooks/app-store-compliance.json" \
  && ok "copilot also carries a Windows powershell handler that pipes the payload to the guard and keeps its exit code" || bad "copilot also carries a Windows powershell handler that pipes the payload to the guard and keeps its exit code"
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["hooks"]["preToolUse"][0].pop("powershell",None); json.dump(d,open(p,"w"))' "$H/.copilot/hooks/app-store-compliance.json"
run --tool copilot doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "copilot doctor fails when the Windows handler is missing" || bad "copilot doctor fails when the Windows handler is missing (rc=$RC)"
run --tool copilot >/dev/null
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); e=d["hooks"]["preToolUse"]; sys.exit(0 if len(e)==1 and e[0].get("powershell") else 1)' "$H/.copilot/hooks/app-store-compliance.json" \
  && ok "copilot install adds the missing Windows handler without a duplicate" || bad "copilot install adds the missing Windows handler without a duplicate"
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["hooks"]["preToolUse"][0]["powershell"]="Write-Output launchtower-guard.sh; exit $LASTEXITCODE"; json.dump(d,open(p,"w"))' "$H/.copilot/hooks/app-store-compliance.json"
run --tool copilot doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "copilot doctor fails when the Windows handler was edited" || bad "copilot doctor fails when the Windows handler was edited (rc=$RC)"
run --tool copilot >/dev/null
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); g=d["hooks"]["PreToolUse"][0]; sys.exit(0 if g["matcher"]=="launch-process" and g["hooks"][0]["timeout"]==120000 else 1)' "$H/.augment/settings.json" \
  && ok "auggie uses launch-process and a millisecond timeout" || bad "auggie uses launch-process and a millisecond timeout"
python3 -c 'import json,os,sys; c=json.load(open(sys.argv[1]))["hooks"]["PreToolUse"][0]["hooks"][0]["command"]; sys.exit(0 if c==sys.argv[2] and os.access(c,os.X_OK) and open(c).readline().startswith("#!") else 1)' "$H/.augment/settings.json" "$H/.augment/hooks/launchtower-guard.sh" \
  && ok "auggie registers the executable guard script path, as its docs require" || bad "auggie registers the executable guard script path, as its docs require"
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); h=d["hooks"]["PreToolUse"][0]["hooks"][0]; h["command"]="bash "+h["command"]; json.dump(d,open(p,"w"))' "$H/.augment/settings.json"
run --tool auggie doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "auggie doctor fails on a shell command string" || bad "auggie doctor fails on a shell command string (rc=$RC)"
run --tool auggie >/dev/null; run --tool auggie doctor >/dev/null; RC=$?
[ "$RC" -eq 0 ] && [ "$(count auggie)" = "1" ] && ok "auggie install replaces the shell string with the script path once" || bad "auggie install replaces the shell string with the script path once (rc=$RC entries=$(count auggie))"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); e=d["hooks"]["pre_run_command"][0]; sys.exit(0 if e["show_output"] is True else 1)' "$H/.codeium/windsurf/hooks.json" \
  && ok "windsurf shows the guard output to the user" || bad "windsurf shows the guard output to the user"

# 2b2 Grok runs its shell through run_terminal_command, run_terminal_cmd, bash and monitor, in a camelCase payload
fresh; run --tool grok >/dev/null
python3 -c 'import json,re,sys; m=json.load(open(sys.argv[1]))["hooks"]["PreToolUse"][0]["matcher"]; sys.exit(0 if m=="Bash|run_terminal_command|run_terminal_cmd|bash|monitor" and all(re.fullmatch(m,t) for t in ("run_terminal_command","run_terminal_cmd","bash","monitor")) else 1)' "$(cfg grok)" \
  && ok "grok matcher covers every Grok shell tool" || bad "grok matcher covers every Grok shell tool"
GLOG="$WORK/grok-payload$RANDOM.json"; GG="$(gdir grok)/launchtower-guard.sh"; cp "$GG" "$WORK/grok-guard.bak"
printf '#!/usr/bin/env bash\ncat > "%s"\ngrep -q deliver "%s" && exit 2\nexit 0\n' "$GLOG" "$GLOG" > "$GG"
run --tool grok doctor >/dev/null
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d.get("toolName")=="run_terminal_command" and d.get("hookEventName")=="PreToolUse" and "command" in d.get("toolInput",{}) else 1)' "$GLOG" 2>/dev/null \
  && ok "grok doctor feeds a run_terminal_command payload" || bad "grok doctor feeds a run_terminal_command payload"
cp "$WORK/grok-guard.bak" "$GG"
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["hooks"]["PreToolUse"][0]["matcher"]="Bash"; json.dump(d,open(p,"w"))' "$(cfg grok)"
run --tool grok doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "grok doctor fails on an old Bash-only matcher" || bad "grok doctor fails on an old Bash-only matcher (rc=$RC)"
run --tool grok >/dev/null; run --tool grok doctor >/dev/null; RC=$?
python3 -c 'import json,sys; g=json.load(open(sys.argv[1]))["hooks"]["PreToolUse"]; sys.exit(0 if [x["matcher"] for x in g]==["Bash|run_terminal_command|run_terminal_cmd|bash|monitor"] else 1)' "$(cfg grok)" && [ "$RC" -eq 0 ] && [ "$(count grok)" = "1" ] \
  && ok "grok install repairs a Bash-only matcher once and doctor then passes" || bad "grok install repairs a Bash-only matcher once and doctor then passes (rc=$RC entries=$(count grok))"

# 2b3 Kiro writes a standalone v1 hook file whose matcher covers every Kiro shell tool, keeping any other hook
fresh; mkdir -p "$H/.kiro/hooks"
printf '{\n  "version": "v1",\n  "hooks": [\n    {"name": "my-lint", "trigger": "PreToolUse", "matcher": "read", "action": {"type": "command", "command": "npm run lint"}}\n  ]\n}\n' > "$(cfg kiro)"
run --tool kiro >/dev/null
python3 -c 'import json,re,sys
d=json.load(open(sys.argv[1])); assert d["version"]=="v1"
names=[h["name"] for h in d["hooks"]]; assert "my-lint" in names, names
h=[x for x in d["hooks"] if x["name"]=="app-store-compliance"][0]
m=h["matcher"]
assert h["trigger"]=="PreToolUse" and h["action"]["type"]=="command" and h["timeout"]==120 and h["enabled"] is True
sys.exit(0 if all(re.fullmatch(m,t) for t in ("shell","execute_bash","execute_pwsh","execute_cmd")) else 1)' "$(cfg kiro)" \
  && ok "kiro writes a v1 hook whose matcher covers every Kiro shell tool and keeps the existing hook" || bad "kiro writes a v1 hook whose matcher covers every Kiro shell tool and keeps the existing hook"
KLOG="$WORK/kiro-payload$RANDOM.json"; KG="$(gdir kiro)/launchtower-guard.sh"; cp "$KG" "$WORK/kiro-guard.bak"
printf '#!/usr/bin/env bash\ncat > "%s"\ngrep -q deliver "%s" && exit 2\nexit 0\n' "$KLOG" "$KLOG" > "$KG"
run --tool kiro doctor >/dev/null
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d.get("hook_event_name")=="PreToolUse" and d.get("tool_name") in ("shell","execute_bash","execute_pwsh","execute_cmd") and "command" in d.get("tool_input",{}) else 1)' "$KLOG" 2>/dev/null \
  && ok "kiro doctor feeds a PreToolUse payload named for a Kiro shell tool" || bad "kiro doctor feeds a PreToolUse payload named for a Kiro shell tool"
cp "$WORK/kiro-guard.bak" "$KG"
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); [x for x in d["hooks"] if x["name"]=="app-store-compliance"][0]["matcher"]="^shell$"; json.dump(d,open(p,"w"))' "$(cfg kiro)"
run --tool kiro doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "kiro doctor fails on a matcher that misses a shell tool" || bad "kiro doctor fails on a matcher that misses a shell tool (rc=$RC)"
run --tool kiro >/dev/null; run --tool kiro doctor >/dev/null; RC=$?
[ "$RC" -eq 0 ] && [ "$(count kiro)" = "1" ] && ok "kiro install repairs a narrowed matcher once and doctor then passes" || bad "kiro install repairs a narrowed matcher once and doctor then passes (rc=$RC entries=$(count kiro))"

# 2b4 Kiro loads skills only from ~/.kiro/skills, so a Kiro install puts the skill there and nowhere else
fresh; run --tool kiro >/dev/null
[ -f "$H/.kiro/skills/app-store-compliance/SKILL.md" ] && [ ! -e "$H/.agents/skills/app-store-compliance" ] \
  && ok "kiro installs the skill into ~/.kiro/skills, where Kiro loads it" || bad "kiro installs the skill into ~/.kiro/skills, where Kiro loads it"

# 2b5 Kiro selectors and a disabled timeout are valid. Doctor passes on them and install keeps them and the person's fields
kiro_set() {  # $1 a python statement on h, our hook entry
  python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); h=[x for x in d["hooks"] if x["name"]=="app-store-compliance"][0]; exec(sys.argv[2]); json.dump(d,open(p,"w"))' "$(cfg kiro)" "$1"
}
kiro_get() {  # prints our entry's value for key $1 as JSON
  python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); h=[x for x in d["hooks"] if x["name"]=="app-store-compliance"][0]; print(json.dumps(h.get(sys.argv[2])))' "$(cfg kiro)" "$1"
}
for m in shell @builtin '*' 'execute_.*|shell' '?*' 'shell|execute_' 'execute_'; do  # Kiro matches a regex anywhere in the tool ID
  fresh; run --tool kiro >/dev/null
  kiro_set "h['matcher']='$m'; h['description']='mine'"
  run --tool kiro doctor >/dev/null; RC=$?
  [ "$RC" -eq 0 ] && ok "kiro doctor accepts the matcher $m" || bad "kiro doctor accepts the matcher $m (rc=$RC)"
  run --tool kiro >/dev/null
  [ "$(kiro_get matcher)" = "\"$m\"" ] && [ "$(kiro_get description)" = '"mine"' ] && [ "$(count kiro)" = "1" ] \
    && ok "kiro install keeps the matcher $m and the person's own fields" || bad "kiro install keeps the matcher $m and the person's own fields (matcher=$(kiro_get matcher))"
done
fresh; run --tool kiro >/dev/null
kiro_set "h['matcher']='read'"
run --tool kiro doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "kiro doctor fails on a matcher no shell tool ID contains" || bad "kiro doctor fails on a matcher no shell tool ID contains (rc=$RC)"
fresh; run --tool kiro >/dev/null
kiro_set "h['timeout']=0"
run --tool kiro doctor >/dev/null; RC=$?
[ "$RC" -eq 0 ] && ok "kiro doctor accepts timeout 0, which disables Kiro's timeout" || bad "kiro doctor accepts timeout 0, which disables Kiro's timeout (rc=$RC)"
run --tool kiro >/dev/null
[ "$(kiro_get timeout)" = "0" ] && ok "kiro install keeps timeout 0" || bad "kiro install keeps timeout 0 (got $(kiro_get timeout))"
# a broken entry of ours is repaired in place: only the fields that stop it change
kiro_set "h['timeout']=30; h['enabled']=False; h['matcher']='^read$'; h['description']='mine'"
run --tool kiro doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "kiro doctor fails on a short timeout, a disabled hook and a matcher that skips the shell" || bad "kiro doctor fails on a short timeout, a disabled hook and a matcher that skips the shell (rc=$RC)"
run --tool kiro >/dev/null; run --tool kiro doctor >/dev/null; RC=$?
[ "$RC" -eq 0 ] && [ "$(kiro_get timeout)" = "120" ] && [ "$(kiro_get enabled)" = "true" ] && [ "$(kiro_get description)" = '"mine"' ] && [ "$(count kiro)" = "1" ] \
  && ok "kiro install repairs a broken entry in place and keeps the person's fields" || bad "kiro install repairs a broken entry in place and keeps the person's fields (rc=$RC)"

# 2c Droid keeps using settings.json when its hooks live there, and never shadows them with a new hooks.json
fresh; mkdir -p "$H/.factory"
printf '{"model":"x","hooks":{"PostToolUse":[{"matcher":"Edit","hooks":[{"type":"command","command":"fmt"}]}]}}' > "$H/.factory/settings.json"
OUT="$(run --tool droid)"; RC=$?
[ "$RC" -eq 0 ] && [ ! -e "$H/.factory/hooks.json" ] && python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d["model"]=="x" and d["hooks"]["PostToolUse"] and d["hooks"]["PreToolUse"][0]["matcher"]=="Execute" else 1)' "$H/.factory/settings.json" \
  && ok "droid adds to settings.json when its hooks already live there" || bad "droid adds to settings.json when its hooks already live there (rc=$RC)"
run --tool droid uninstall >/dev/null
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if "PreToolUse" not in d["hooks"] and d["hooks"]["PostToolUse"] else 1)' "$H/.factory/settings.json" \
  && ok "droid uninstall keeps the other settings.json hooks" || bad "droid uninstall keeps the other settings.json hooks"

# 2d Kimi. A config holding a secret is appended to, never rewritten, and uninstall restores it exactly
fresh; mkdir -p "$H/.kimi-code"
printf 'default_model = "k2"\n\n[providers.moonshot]\n%s = "%s"\n' "api""_key" "fixture-not-a-secret" > "$H/.kimi-code/config.toml"
cp "$H/.kimi-code/config.toml" "$WORK/kimi-orig.toml"
OUT="$(run --tool kimi)"; RC=$?
[ "$RC" -eq 0 ] && grep -q '= "fixture-not-a-secret"' "$H/.kimi-code/config.toml" && python3 -c 'import sys,tomllib; d=tomllib.load(open(sys.argv[1],"rb")); h=d["hooks"][0]; sys.exit(0 if h["event"]=="PreToolUse" and h["matcher"]=="^Bash$" and h["timeout"]==120 else 1)' "$H/.kimi-code/config.toml" \
  && ok "kimi appends a valid hook block and keeps the existing settings" || bad "kimi appends a valid hook block and keeps the existing settings (rc=$RC)"
! grep -q "fixture-not-a-secret" <<<"$OUT" && ok "kimi install never prints the config contents" || bad "kimi install never prints the config contents"
run --tool kimi >/dev/null
[ "$(count kimi)" = "1" ] && ok "kimi a second run adds nothing" || bad "kimi a second run adds nothing"
run --tool kimi uninstall >/dev/null
cmp -s "$H/.kimi-code/config.toml" "$WORK/kimi-orig.toml" && ok "kimi uninstall restores the file exactly" || bad "kimi uninstall restores the file exactly"
for tail in "" "\n" "\n\n\n"; do
  fresh; mkdir -p "$H/.kimi-code"; printf "default_model = \"k2\"$tail" > "$H/.kimi-code/config.toml"; cp "$H/.kimi-code/config.toml" "$WORK/kimi-orig.toml"
  run --tool kimi >/dev/null; run --tool kimi uninstall >/dev/null
  cmp -s "$H/.kimi-code/config.toml" "$WORK/kimi-orig.toml" && ok "kimi uninstall keeps the original trailing newlines (${#tail} chars)" || bad "kimi uninstall keeps the original trailing newlines (${#tail} chars)"
done

# 2d2 KIMI_CODE_HOME moves Kimi's whole data folder, so the hook goes where Kimi reads it
fresh; mkdir -p "$H/kimi-custom"; printf 'default_model = "k2"\n' > "$H/kimi-custom/config.toml"
OUT="$(env -u QWEN_HOME -u CODEX_HOME -u XDG_CONFIG_HOME HOME="$H" KIMI_CODE_HOME="$H/kimi-custom" bash "$INSTALL" --tool kimi 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && grep -q "launchtower-guard.sh" "$H/kimi-custom/config.toml" && [ ! -e "$H/.kimi-code/config.toml" ] && ok "kimi follows KIMI_CODE_HOME" || bad "kimi follows KIMI_CODE_HOME (rc=$RC)"
OUT="$(env -u QWEN_HOME -u CODEX_HOME -u XDG_CONFIG_HOME HOME="$H" KIMI_CODE_HOME="$H/kimi-custom" bash "$INSTALL" --tool all 2>&1)"
grep -q "== kimi ==" <<<"$OUT" && ok "auto discovery finds Kimi under KIMI_CODE_HOME" || bad "auto discovery finds Kimi under KIMI_CODE_HOME"
# 2d3 an inline hooks array cannot take a [[hooks]] block, so the file is left as it was and the block is shown
fresh; mkdir -p "$H/.kimi-code"
printf 'hooks = [{event = "PreToolUse", matcher = "^Bash$", command = "bash /other/check.sh", timeout = 120}]\ndefault_model = "k2"\n' > "$H/.kimi-code/config.toml"
cp "$H/.kimi-code/config.toml" "$WORK/kimi-inline.toml"
OUT="$(run --tool kimi)"; RC=$?
[ "$RC" -ne 0 ] && cmp -s "$H/.kimi-code/config.toml" "$WORK/kimi-inline.toml" && grep -q "\[\[hooks\]\]" <<<"$OUT" && ok "kimi refuses an inline hooks array and changes nothing" || bad "kimi refuses an inline hooks array and changes nothing (rc=$RC)"

# 2d4 an async handler runs in the background and cannot block, so doctor fails and install repairs it
fresh; run --tool qwen >/dev/null
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); [h.__setitem__("async", True) for g in d["hooks"]["PreToolUse"] for h in g["hooks"] if "guard.sh" in h["command"]]; json.dump(d, open(p,"w"))' "$(cfg qwen)"
run --tool qwen doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "qwen doctor fails on an async guard handler" || bad "qwen doctor fails on an async guard handler (rc=$RC)"
run --tool qwen >/dev/null
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if all(not h.get("async") for g in d["hooks"]["PreToolUse"] for h in g["hooks"] if "guard.sh" in h["command"]) else 1)' "$(cfg qwen)" \
  && ok "qwen install repairs an async guard handler" || bad "qwen install repairs an async guard handler"
# Cursor runs a handler only when its type is command and its matcher takes the submit command, and needs a positive whole number version
for broken in 'h.__setitem__("matcher", "^git status$")' 'h.__setitem__("type", "prompt")'; do
  fresh; run --tool cursor >/dev/null
  python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); [exec(sys.argv[2], {"h": h}) for ev in d["hooks"].values() for h in ev if "guard" in json.dumps(h)]; json.dump(d, open(p,"w"))' "$(cfg cursor)" "$broken"
  run --tool cursor doctor >/dev/null; RC=$?
  [ "$RC" -eq 1 ] && ok "cursor doctor fails on a handler that never runs the guard. $broken" || bad "cursor doctor fails on a handler that never runs the guard. $broken (rc=$RC)"
  run --tool cursor >/dev/null; run --tool cursor doctor >/dev/null; RC=$?
  [ "$RC" -eq 0 ] && ok "cursor install repairs the handler. $broken" || bad "cursor install repairs the handler. $broken (rc=$RC)"
done
for v in 0 true; do
  fresh; run --tool cursor >/dev/null
  python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["version"]=json.loads(sys.argv[2]); json.dump(d, open(p,"w"))' "$(cfg cursor)" "$v"
  run --tool cursor doctor >/dev/null; RC=$?
  [ "$RC" -eq 1 ] && ok "cursor doctor fails on version $v" || bad "cursor doctor fails on version $v (rc=$RC)"
  run --tool cursor >/dev/null
  python3 -c 'import json,sys; v=json.load(open(sys.argv[1])).get("version"); sys.exit(0 if type(v) is int and v >= 1 else 1)' "$(cfg cursor)" \
    && ok "cursor install repairs version $v" || bad "cursor install repairs version $v"
done
# Copilot needs version to be the number 1, true is not 1, and a version repair is written even when the handlers are fine
fresh; mkdir -p "$(dirname "$(cfg copilot)")"; printf '{"version":true}\n' > "$(cfg copilot)"
run --tool copilot >/dev/null
python3 -c 'import json,sys; v=json.load(open(sys.argv[1])).get("version"); sys.exit(0 if type(v) is int and v == 1 else 1)' "$(cfg copilot)" \
  && ok "copilot install repairs a version of true" || bad "copilot install repairs a version of true"
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d.pop("version", None); json.dump(d, open(p,"w"))' "$(cfg copilot)"
run --tool copilot >/dev/null
python3 -c 'import json,sys; v=json.load(open(sys.argv[1])).get("version"); sys.exit(0 if type(v) is int and v == 1 else 1)' "$(cfg copilot)" \
  && ok "copilot reinstall writes back a missing version" || bad "copilot reinstall writes back a missing version"
# Gemini runs no hook when hooksConfig.enabled is false
fresh; run --tool gemini >/dev/null
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["hooksConfig"]={"enabled": False}; json.dump(d, open(p,"w"))' "$(cfg gemini)"
run --tool gemini doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "gemini doctor fails when hooksConfig.enabled is false" || bad "gemini doctor fails when hooksConfig.enabled is false (rc=$RC)"
# Copilot rejects a hooks file whose version is not 1, and runs a handler only for the tools its matcher names
fresh; mkdir -p "$(dirname "$(cfg copilot)")"; printf '{"version":0}\n' > "$(cfg copilot)"
run --tool copilot >/dev/null
python3 -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])).get("version") == 1 else 1)' "$(cfg copilot)" \
  && ok "copilot install repairs a bad version" || bad "copilot install repairs a bad version"
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["version"]=0; json.dump(d, open(p,"w"))' "$(cfg copilot)"
run --tool copilot doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "copilot doctor fails on a bad version" || bad "copilot doctor fails on a bad version (rc=$RC)"
fresh; run --tool copilot >/dev/null
python3 -c 'import json,sys
p=sys.argv[1]; d=json.load(open(p))
for ev in d.get("hooks", {}).values():
    for h in ev:
        if "guard" in json.dumps(h): h["matcher"] = "^view$"
json.dump(d, open(p,"w"))' "$(cfg copilot)"
run --tool copilot doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "copilot doctor fails on a handler whose matcher skips the shell" || bad "copilot doctor fails on a handler whose matcher skips the shell (rc=$RC)"
run --tool copilot >/dev/null
run --tool copilot doctor >/dev/null; RC=$?
[ "$RC" -eq 0 ] && ok "copilot install repairs a handler whose matcher skips the shell" || bad "copilot install repairs a handler whose matcher skips the shell (rc=$RC)"
# Kimi refuses a timeout over 600 and any key beyond event, matcher, command and timeout
for broken in 's/^timeout = 120$/timeout = 601/' 's/^timeout = 120$/timeout = 120\nasync = true/'; do
  fresh; run --tool kimi >/dev/null
  python3 -c 'import re,sys; p=sys.argv[1]; s=open(p).read(); a,b=sys.argv[2][2:-1].split("/"); open(p,"w").write(re.sub(a, b.replace(chr(92)+"n", chr(10)), s, flags=re.M))' "$(cfg kimi)" "$broken"
  run --tool kimi doctor >/dev/null; RC=$?
  [ "$RC" -eq 1 ] && ok "kimi doctor fails on a hook Kimi refuses. $broken" || bad "kimi doctor fails on a hook Kimi refuses. $broken (rc=$RC)"
  run --tool kimi >/dev/null
  python3 -c 'import sys,tomllib; d=tomllib.load(open(sys.argv[1],"rb")); hs=[h for h in d.get("hooks",[]) if "guard.sh" in h.get("command","")]; sys.exit(0 if hs and all(set(h) <= {"event","matcher","command","timeout"} and h["timeout"] == 120 for h in hs) else 1)' "$(cfg kimi)" \
    && ok "kimi install repairs the hook. $broken" || bad "kimi install repairs the hook. $broken"
done
# Qwen and Copilot run no hook at all when disableAllHooks is true, so doctor must say so
for t in qwen copilot; do
  fresh; run --tool $t >/dev/null
  python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["disableAllHooks"]=True; json.dump(d, open(p,"w"))' "$(cfg $t)"
  run --tool $t doctor >/dev/null; RC=$?
  [ "$RC" -eq 1 ] && ok "$t doctor fails when disableAllHooks is true" || bad "$t doctor fails when disableAllHooks is true (rc=$RC)"
done
# Qwen needs the type on every handler, and reads a timeout of 1000 or more as milliseconds
for broken in 'h.pop("type", None)' 'h.__setitem__("timeout", 1000)'; do
  fresh; run --tool qwen >/dev/null
  python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); [exec(sys.argv[2], {"h": h}) for g in d["hooks"]["PreToolUse"] for h in g["hooks"] if "guard.sh" in h["command"]]; json.dump(d, open(p,"w"))' "$(cfg qwen)" "$broken"
  run --tool qwen doctor >/dev/null; RC=$?
  [ "$RC" -eq 1 ] && ok "qwen doctor fails on a handler Qwen would not run in time. $broken" || bad "qwen doctor fails on a handler Qwen would not run in time. $broken (rc=$RC)"
  run --tool qwen >/dev/null
  python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); hs=[h for g in d["hooks"]["PreToolUse"] for h in g["hooks"] if "guard.sh" in h["command"]]; sys.exit(0 if hs and all(h.get("type") == "command" and 120 <= h.get("timeout", 0) < 1000 for h in hs) else 1)' "$(cfg qwen)" \
    && ok "qwen install repairs the handler. $broken" || bad "qwen install repairs the handler. $broken"
done
# 2d5 COPILOT_HOME moves Copilot's user hooks folder, so the hook goes where Copilot reads it
fresh; mkdir -p "$H/cop"
OUT="$(env -u QWEN_HOME -u KIMI_CODE_HOME -u CODEX_HOME -u XDG_CONFIG_HOME HOME="$H" COPILOT_HOME="$H/cop" bash "$INSTALL" --tool copilot 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && [ -f "$H/cop/hooks/app-store-compliance.json" ] && [ ! -e "$H/.copilot" ] && ok "copilot follows COPILOT_HOME" || bad "copilot follows COPILOT_HOME (rc=$RC)"
# 2d6 a CRLF [hooks] table and a quoted hooks key are refused too, and the file is left as it was
for body in '[hooks]\r\nx = 1\r\n' '"hooks" = []\n'; do
  fresh; mkdir -p "$H/.kimi-code"; printf "$body" > "$H/.kimi-code/config.toml"; cp "$H/.kimi-code/config.toml" "$WORK/kimi-k.toml"
  run --tool kimi >/dev/null; RC=$?
  [ "$RC" -ne 0 ] && cmp -s "$H/.kimi-code/config.toml" "$WORK/kimi-k.toml" && ok "kimi refuses an existing hooks key and changes nothing ($body)" || bad "kimi refuses an existing hooks key and changes nothing ($body) (rc=$RC)"
done

# 2d7 an escaped hooks key is refused even where Python has no TOML parser
NOTOML="$WORK/notoml"; mkdir -p "$NOTOML"; printf 'raise ImportError("no tomllib here")\n' > "$NOTOML/tomllib.py"
fresh; mkdir -p "$H/.kimi-code"; printf '"ho\\u006fks" = []\n' > "$H/.kimi-code/config.toml"; cp "$H/.kimi-code/config.toml" "$WORK/kimi-esc.toml"
PYTHONPATH="$NOTOML" run --tool kimi >/dev/null; RC=$?
[ "$RC" -ne 0 ] && cmp -s "$H/.kimi-code/config.toml" "$WORK/kimi-esc.toml" && ok "kimi refuses an escaped hooks key without a TOML parser" || bad "kimi refuses an escaped hooks key without a TOML parser (rc=$RC)"
# 2d8 repairing our marked block never turns a valid file invalid
fresh; mkdir -p "$H/.kimi-code"
printf 'hooks = []\n# >>> app-store-compliance guard >>>\n# old disabled hook\n# <<< app-store-compliance guard <<<\n' > "$H/.kimi-code/config.toml"
cp "$H/.kimi-code/config.toml" "$WORK/kimi-rep.toml"
run --tool kimi >/dev/null; RC=$?
[ "$RC" -ne 0 ] && cmp -s "$H/.kimi-code/config.toml" "$WORK/kimi-rep.toml" && ok "kimi refuses a block repair that would break the file" || bad "kimi refuses a block repair that would break the file (rc=$RC)"

# Partial or duplicate managed markers cannot identify a block to edit.
for markers in partial duplicate; do
  for mode in install doctor uninstall; do
    fresh; mkdir -p "$H/.kimi-code"
    printf 'default_model = "fixture"\n# >>> app-store-compliance guard >>>\n' > "$(cfg kimi)"
    if [ "$markers" = duplicate ]; then
      printf '# <<< app-store-compliance guard <<<\n# >>> app-store-compliance guard >>>\n# <<< app-store-compliance guard <<<\n' >> "$(cfg kimi)"
    fi
    cp "$(cfg kimi)" "$WORK/kimi-markers.toml"
    mkdir -p "$(gdir kimi)"
    touch "$(gdir kimi)/launchtower-guard.sh"
    OUT="$(run --tool kimi "$mode")"; RC=$?
    [ "$RC" -eq 1 ] && cmp -s "$(cfg kimi)" "$WORK/kimi-markers.toml" && [ -f "$(gdir kimi)/launchtower-guard.sh" ] && ! ls "$(cfg kimi)".bak-* >/dev/null 2>&1 && ! grep -q 'Traceback' <<<"$OUT" && grep -q 'ambiguous managed hook markers' <<<"$OUT" \
      && ok "kimi $mode preserves config with $markers markers without a traceback" || bad "kimi $mode preserves config with $markers markers (rc=$RC)"
  done
done

# Indented marker comments are still valid TOML, so the block is still ours.
fresh; mkdir -p "$H/.kimi-code"; printf 'default_model = "fixture"\n' > "$(cfg kimi)"
run --tool kimi >/dev/null
sed -i.tmp 's/^# \([<>]\{3\} app-store-compliance guard\)/  # \1/' "$(cfg kimi)" && rm -f "$(cfg kimi).tmp"
grep -q '^  # >>> app-store-compliance guard' "$(cfg kimi)" || bad "kimi indented-marker fixture was not built"
OUT="$(run --tool kimi)"; RC=$?
[ "$RC" -eq 0 ] && [ "$(grep -c 'launchtower-guard' "$(cfg kimi)")" -eq 1 ] && ok "kimi reinstall over indented markers keeps one hook" || bad "kimi reinstall over indented markers keeps one hook (rc=$RC)"
run --tool kimi uninstall >/dev/null; RC=$?
[ "$RC" -eq 0 ] && ! grep -q 'app-store-compliance' "$(cfg kimi)" && ok "kimi uninstall removes a block with indented markers" || bad "kimi uninstall removes a block with indented markers (rc=$RC)"

# A note after the closing marker is still valid TOML, so doctor and uninstall still find the block.
fresh; mkdir -p "$H/.kimi-code"; printf 'default_model = "fixture"\n' > "$(cfg kimi)"
run --tool kimi >/dev/null
sed -i.tmp 's/^# <<< app-store-compliance guard <<</& # keep this block/' "$(cfg kimi)" && rm -f "$(cfg kimi).tmp"
OUT="$(run --tool kimi)"; RC=$?
[ "$RC" -eq 0 ] && ! grep -q 'ambiguous' <<<"$OUT" && ok "kimi reinstall accepts a note after the closing marker" || bad "kimi reinstall accepts a note after the closing marker (rc=$RC)"
run --tool kimi uninstall >/dev/null; RC=$?
[ "$RC" -eq 0 ] && ! grep -q 'launchtower-guard' "$(cfg kimi)" && ok "kimi uninstall removes a block with a note after its marker" || bad "kimi uninstall removes a block with a note after its marker (rc=$RC)"

# 2d9 a Windows path in the Gemini audit command still gives valid TOML
python3 -c '
import sys, tomllib
sys.path.insert(0, "scripts")
import install_harness as h
b = chr(92)
h.shown = lambda p: "~" + b + ".gemini" + b + "hooks" + b + "launchtower-guard.sh"
t = tomllib.loads(h.command_text("gemini", "x"))
sys.exit(0 if (b + ".gemini" + b) in t["prompt"] else 1)
' 2>/dev/null && ok "gemini audit command stays valid TOML with a Windows path" || bad "gemini audit command stays valid TOML with a Windows path"

# 2e Copilot in the app repository (cloud agent, JetBrains, VS Code workspace)
fresh; APPR="$WORK/apprepo$RANDOM"; mkdir -p "$APPR"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$APPR/Info.plist"
printf 'import Foundation\nlet privacyPolicy = "https://example.com/privacy"\n' > "$APPR/App.swift"
BASELINE="$(env HOME="$H" bash agent-os/hooks/launchtower-guard.sh "$APPR" 2>&1 | grep -E '^  \[(CRITICAL|HIGH|MEDIUM)\]|^Summary\.|^Coverage\.|^Platforms\.')"
OUT="$(run --tool copilot-repo)"; RC=$?
[ "$RC" -eq 2 ] && grep -q "Pass --repo" <<<"$OUT" && ok "copilot-repo without --repo exits 2 and says what to pass" || bad "copilot-repo without --repo exits 2 (rc=$RC)"
OUT="$(run --tool copilot-repo --repo "$APPR")"; RC=$?
[ "$RC" -eq 0 ] && grep -q "^Install verified\." <<<"$OUT" && [ -x "$APPR/.github/hooks/launchtower-guard.sh" ] \
  && python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d["hooks"]["preToolUse"][0]["bash"]=="bash ./.github/hooks/launchtower-guard.sh" else 1)' "$APPR/.github/hooks/app-store-compliance.json" \
  && [ ! -e "$H/.agents" ] && ok "copilot-repo writes a relative hook into the repository and nothing in HOME" || { bad "copilot-repo writes a relative hook into the repository (rc=$RC)"; echo "$OUT" | tail -8; }
AFTER="$(env HOME="$H" bash "$APPR/.github/hooks/launchtower-guard.sh" "$APPR" 2>&1 | grep -E '^  \[(CRITICAL|HIGH|MEDIUM)\]|^Summary\.|^Coverage\.|^Platforms\.')"
[ -n "$BASELINE" ] && [ "$BASELINE" = "$AFTER" ] \
  && ok "copilot-repo payload does not change findings or coverage for its app" || bad "copilot-repo payload does not change the app scan"
RP="$APPR/.github/hooks/launchtower"
for p in scripts/validate-privacy-manifest.py scripts/android-target-sdk.py scripts/deadline-checker.py data/regulatory-deadlines.json docs/PRE-SUBMISSION-CHECKLIST.md .launchtower-owned-files.json; do
  [ -f "$RP/$p" ] && ok "copilot-repo includes $p" || bad "copilot-repo includes $p"
done
OUT="$(run --tool copilot-repo --repo "$APPR" doctor)"; RC=$?
[ "$RC" -eq 0 ] && grep -q 'validator-only privacy manifest fixture' <<<"$OUT" \
  && ok "copilot-repo doctor proves the validator-only fixture through the registered hook" || bad "copilot-repo doctor proves the validator-only fixture (rc=$RC)"
for p in scripts/validate-privacy-manifest.py scripts/android-target-sdk.py data/regulatory-deadlines.json; do
  mv "$RP/$p" "$WORK/missing-payload"
  OUT="$(run --tool copilot-repo --repo "$APPR" doctor)"; RC=$?
  [ "$RC" -eq 1 ] && grep -q 'payload is incomplete' <<<"$OUT" \
    && ok "copilot-repo doctor rejects missing $p" || bad "copilot-repo doctor rejects missing $p (rc=$RC)"
  mv "$WORK/missing-payload" "$RP/$p"
done
mv "$RP" "$WORK/repo-payload"
run --tool copilot-repo --repo "$APPR" doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "copilot-repo doctor rejects a guard-only legacy install" || bad "copilot-repo doctor rejects a guard-only legacy install (rc=$RC)"
mv "$WORK/repo-payload" "$RP"
cp "$RP/scripts/validate-privacy-manifest.py" "$WORK/manifest-validator.py"
printf '#!/usr/bin/env python3\nraise SystemExit(0)\n' > "$RP/scripts/validate-privacy-manifest.py"
OUT="$(run --tool copilot-repo --repo "$APPR" doctor)"; RC=$?
[ "$RC" -eq 1 ] && grep -q 'did not block and report the validator-only' <<<"$OUT" \
  && ok "copilot-repo doctor detects a validator that silently skips the critical manifest" || bad "copilot-repo doctor detects a no-op validator (rc=$RC)"
mv "$WORK/manifest-validator.py" "$RP/scripts/validate-privacy-manifest.py"
# The checkout and both installed Copilot payload forms must find the same validator-only critical rule.
env HOME="$H" python3 - "$APPR" <<'PY'
import json, os, shutil, subprocess, sys
sys.dont_write_bytecode = True
sys.path.insert(0, "scripts")
import install_harness as h
app = h.sample_app()
try:
    checkout = subprocess.run(["bash", "agent-os/hooks/launchtower-guard.sh", app], capture_output=True, text=True)
    assert checkout.returncode == 2 and h.MANIFEST_FIXTURE_RULE in checkout.stdout + checkout.stderr
    config = json.load(open(os.path.join(sys.argv[1], ".github", "hooks", "app-store-compliance.json")))
    for event, style in h.events("copilot-repo"):
        entry = config["hooks"][event][0]
        line = entry.get("bash") or entry["command"]
        rc, out = h.run_hook(line, h.payload_for("copilot-repo", style, h.SUBMIT, app), sys.argv[1])
        assert rc == 2 and h.MANIFEST_FIXTURE_RULE in out, (event, rc, out)
finally:
    shutil.rmtree(app)
PY
[ "$?" -eq 0 ] && ok "copilot-repo and checkout agree on the manifest-only critical in both hook formats" || bad "copilot-repo and checkout agree on the manifest-only critical"
# Reinstall updates owned files while keeping user content and the unchanged hook config.
printf 'user payload note\n' > "$RP/scripts/user-note.txt"
printf '# local guard comment\n' >> "$APPR/.github/hooks/launchtower-guard.sh"
printf '# local validator edit\n' >> "$RP/scripts/validate-privacy-manifest.py"
python3 - "$RP" <<'PY'
import hashlib, json, os, sys
root = sys.argv[1]
p = os.path.join(root, ".launchtower-owned-files.json")
d = json.load(open(p))
for name in ("retired-helper.py", "retired-edited-helper.py"):
    content = b"# retired StoreGate helper\n"
    relative = "scripts/" + name
    d["files"][relative] = hashlib.sha256(content).hexdigest()
    with open(os.path.join(root, relative), "wb") as f:
        f.write(content + (b"# user edit\n" if "edited" in name else b""))
json.dump(d, open(p, "w"))
PY
BEFORE="$(cat "$APPR/.github/hooks/app-store-compliance.json")"
run --tool copilot-repo --repo "$APPR" >/dev/null; RC=$?
[ "$RC" -eq 0 ] && [ "$BEFORE" = "$(cat "$APPR/.github/hooks/app-store-compliance.json")" ] \
  && cmp -s "$RP/scripts/validate-privacy-manifest.py" scripts/validate-privacy-manifest.py \
  && cmp -s "$APPR/.github/hooks/launchtower-guard.sh" agent-os/hooks/launchtower-guard.sh \
  && [ "$(cat "$RP/scripts/user-note.txt")" = 'user payload note' ] \
  && [ ! -e "$RP/scripts/retired-helper.py" ] && grep -q 'user edit' "$RP/scripts/retired-edited-helper.py" \
  && ok "copilot-repo reinstall repairs its payload, keeps user files and adds no duplicate hook" || bad "copilot-repo reinstall repairs its payload safely (rc=$RC)"
VALIDATOR_BACKUP="$(grep -l '# local validator edit' "$RP"/scripts/validate-privacy-manifest.py.bak-* 2>/dev/null | head -1)"
GUARD_BACKUP="$(grep -l '# local guard comment' "$APPR"/.github/hooks/launchtower-guard.sh.bak-* 2>/dev/null | head -1)"
[ -n "$VALIDATOR_BACKUP" ] && [ -n "$GUARD_BACKUP" ] \
  && ok "copilot-repo reinstall backs up local edits before refreshing distributed files" || bad "copilot-repo reinstall preserves local guard and validator edits"
# Uninstall preserves other hook entries, their settings backups, untracked payload files and local edits.
python3 - "$APPR/.github/hooks/app-store-compliance.json" <<'PY'
import json, sys
p = sys.argv[1]
d = json.load(open(p))
d["user_setting"] = "kept"
d["hooks"]["preToolUse"].append({"type": "command", "bash": "echo user-hook"})
json.dump(d, open(p, "w"))
PY
printf '# user-modified reference\n' >> "$RP/docs/PRE-SUBMISSION-CHECKLIST.md"
run --tool copilot-repo --repo "$APPR" uninstall >/dev/null
[ ! -e "$APPR/.github/hooks/launchtower-guard.sh" ] && [ ! -e "$RP/scripts/validate-privacy-manifest.py" ] \
  && [ ! -e "$RP/.launchtower-owned-files.json" ] && [ -f "$RP/scripts/user-note.txt" ] \
  && [ -f "$VALIDATOR_BACKUP" ] && [ -f "$GUARD_BACKUP" ] \
  && grep -q 'user-modified reference' "$RP/docs/PRE-SUBMISSION-CHECKLIST.md" \
  && grep -q 'user-hook' "$APPR/.github/hooks/app-store-compliance.json" \
  && ls "$APPR/.github/hooks"/app-store-compliance.json.bak-* >/dev/null 2>&1 \
  && ok "copilot-repo uninstall removes owned payload and keeps user files, other hooks and backups" || bad "copilot-repo uninstall preserves user files and other hooks"
fresh; APPR="$WORK/legacy-apprepo$RANDOM"; mkdir -p "$APPR/.github/hooks/launchtower/scripts"
cp agent-os/hooks/launchtower-guard.sh "$APPR/.github/hooks/launchtower-guard.sh"
printf 'legacy user file\n' > "$APPR/.github/hooks/launchtower/scripts/custom.py"
printf '# user SDK helper\n' > "$APPR/.github/hooks/launchtower/scripts/android-target-sdk.py"
printf 'user bookkeeping note\n' > "$APPR/.github/hooks/launchtower/.launchtower-owned-files.json"
printf '{"version":1,"hooks":{"preToolUse":[{"type":"command","bash":"bash ./.github/hooks/launchtower-guard.sh"}]}}\n' > "$APPR/.github/hooks/app-store-compliance.json"
run --tool copilot-repo --repo "$APPR" >/dev/null; RC=$?
[ "$RC" -eq 0 ] && [ -f "$APPR/.github/hooks/launchtower/scripts/custom.py" ] \
  && grep -q '# user SDK helper' "$APPR"/.github/hooks/launchtower/scripts/android-target-sdk.py.bak-* \
  && grep -q 'user bookkeeping note' "$APPR"/.github/hooks/launchtower/.launchtower-owned-files.json.bak-* \
  && ok "copilot-repo upgrades a legacy guard-only install without replacing user directories" || bad "copilot-repo upgrades a legacy install (rc=$RC)"
run --tool copilot-repo --repo "$APPR" uninstall >/dev/null
[ ! -e "$APPR/.github/hooks/app-store-compliance.json" ] && [ ! -e "$APPR/.github/hooks/launchtower-guard.sh" ] \
  && [ "$(cat "$APPR/.github/hooks/launchtower/scripts/custom.py")" = 'legacy user file' ] \
  && ok "copilot-repo legacy uninstall keeps files it did not install" || bad "copilot-repo legacy uninstall keeps user files"
# A private payload symlink must never redirect install or uninstall into another directory.
fresh; APPR="$WORK/symlink-apprepo$RANDOM"; mkdir -p "$APPR/.github/hooks" "$WORK/user-payload"
printf 'private user contents\n' > "$WORK/user-payload/keep.txt"
ln -s "$WORK/user-payload" "$APPR/.github/hooks/launchtower"
OUT="$(run --tool copilot-repo --repo "$APPR")"; RC=$?
[ "$RC" -eq 1 ] && grep -q 'must not be a symlink' <<<"$OUT" \
  && [ "$(cat "$WORK/user-payload/keep.txt")" = 'private user contents' ] \
  && [ "$(find "$WORK/user-payload" -type f | wc -l | tr -d ' ')" = 1 ] \
  && [ ! -e "$APPR/.github/hooks/launchtower-guard.sh" ] \
  && ok "copilot-repo refuses a symlinked private payload without editing its target" || bad "copilot-repo refuses a symlinked payload (rc=$RC)"
run --tool copilot-repo --repo "$APPR" uninstall >/dev/null
[ -L "$APPR/.github/hooks/launchtower" ] && [ "$(cat "$WORK/user-payload/keep.txt")" = 'private user contents' ] \
  && ok "copilot-repo uninstall leaves a symlinked payload and its target intact" || bad "copilot-repo uninstall preserves a symlink target"

# 3 existing settings survive and get a backup (Gemini keeps ide and security, Codex keeps its other hooks)
fresh; mkdir -p "$H/.gemini" "$H/.codex"
printf '{"ide":{"enabled":true},"security":{"auth":{"selectedType":"oauth-personal"}}}' > "$H/.gemini/settings.json"
printf '{"hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"bash ~/other.sh"}]}]}}' > "$H/.codex/hooks.json"
run --tool gemini >/dev/null; run --tool codex >/dev/null
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); h=d["hooks"]["BeforeTool"][0]; sys.exit(0 if d["ide"]=={"enabled":True} and d["security"]["auth"]["selectedType"]=="oauth-personal" and d["tools"]["enableHooks"] is True and h["matcher"]=="run_shell_command" and h["hooks"][0]["timeout"]==120000 else 1)' "$H/.gemini/settings.json" \
  && ok "gemini keeps existing keys, enables hooks, uses a millisecond timeout" || bad "gemini keeps existing keys, enables hooks, uses a millisecond timeout"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); c=[h["command"] for g in d["hooks"]["PreToolUse"] for h in g["hooks"]]; sys.exit(0 if "bash ~/other.sh" in c and len(c)==2 else 1)' "$H/.codex/hooks.json" \
  && ok "codex keeps its existing hooks" || bad "codex keeps its existing hooks"
ls "$H"/.gemini/settings.json.bak-* >/dev/null 2>&1 && ls "$H"/.codex/hooks.json.bak-* >/dev/null 2>&1 && ok "a backup is kept for each edited config" || bad "a backup is kept for each edited config"
# 4 the shared skill stays while another tool still uses it
run --tool gemini uninstall >/dev/null
[ -f "$H/.agents/skills/app-store-compliance/SKILL.md" ] && ok "the shared skill stays while codex still uses it" || bad "the shared skill stays while codex still uses it"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d["ide"]=={"enabled":True} and "hooks" not in d else 1)' "$H/.gemini/settings.json" \
  && ok "gemini uninstall keeps every other key" || bad "gemini uninstall keeps every other key"
OUT="$(run --tool codex uninstall)"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); c=[h["command"] for g in d["hooks"]["PreToolUse"] for h in g["hooks"]]; sys.exit(0 if c==["bash ~/other.sh"] else 1)' "$H/.codex/hooks.json" \
  && ok "codex uninstall keeps the other hook" || bad "codex uninstall keeps the other hook"

# 4b removing the most recently installed tool keeps the skill for the earlier one, in both orders
for pair in "codex gemini" "gemini codex"; do
  set -- $pair; fresh; run --tool "$1" >/dev/null; run --tool "$2" >/dev/null; run --tool "$2" uninstall >/dev/null
  run --tool "$1" doctor >/dev/null; RC=$?
  [ -f "$H/.agents/skills/app-store-compliance/SKILL.md" ] && [ "$RC" -eq 0 ] && grep -qx "$1" "$H/.agents/skills/app-store-compliance/.installed-by" \
    && ok "uninstalling $2 after $1 keeps the shared skill and $1 doctor passes" || bad "uninstalling $2 after $1 keeps the shared skill and $1 doctor passes (rc=$RC)"
done

# 4c an entry that names the guard but would never dispatch is caught by doctor and repaired by install
fresh; run --tool codex >/dev/null
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["hooks"]["PreToolUse"][0]["matcher"]="Read"; json.dump(d,open(p,"w"))' "$(cfg codex)"
run --tool codex doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "codex doctor fails when the guard sits on the Read matcher" || bad "codex doctor fails when the guard sits on the Read matcher (rc=$RC)"
run --tool codex >/dev/null; run --tool codex doctor >/dev/null; RC=$?
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); g=[g for g in d["hooks"]["PreToolUse"] if any("guard.sh" in h["command"] for h in g["hooks"])]; sys.exit(0 if [x["matcher"] for x in g]==["Bash"] else 1)' "$(cfg codex)" && [ "$RC" -eq 0 ] \
  && ok "codex install moves the guard back onto Bash and doctor then passes" || bad "codex install moves the guard back onto Bash and doctor then passes (rc=$RC)"
fresh; run --tool gemini >/dev/null
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); h=d["hooks"]["BeforeTool"][0]["hooks"][0]; h["type"]="prompt"; h.pop("timeout"); json.dump(d,open(p,"w"))' "$(cfg gemini)"
run --tool gemini doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "gemini doctor fails on a wrong handler type and a missing timeout" || bad "gemini doctor fails on a wrong handler type and a missing timeout (rc=$RC)"
run --tool gemini >/dev/null; run --tool gemini doctor >/dev/null; RC=$?
[ "$RC" -eq 0 ] && [ "$(count gemini)" = "1" ] && ok "gemini install repairs the handler once" || bad "gemini install repairs the handler once (rc=$RC entries=$(count gemini))"
fresh; run --tool kimi >/dev/null
python3 -c 'import sys; p=sys.argv[1]; t=open(p).read(); i=t.index("command = "); j=t.index("\n",i); open(p,"w").write(t[:i]+"command = \"bash /no/such/launchtower-guard.sh\""+t[j:])' "$(cfg kimi)"
run --tool kimi doctor >/dev/null; RC=$?
[ "$RC" -eq 1 ] && ok "kimi doctor tests the command actually registered in config.toml" || bad "kimi doctor tests the command actually registered in config.toml (rc=$RC)"
run --tool kimi >/dev/null; run --tool kimi doctor >/dev/null; RC=$?
[ "$RC" -eq 0 ] && [ "$(count kimi)" = "1" ] && ok "kimi install rewrites a broken block once" || bad "kimi install rewrites a broken block once (rc=$RC entries=$(count kimi))"

# 5 a config that is not valid JSON, or repeats a key, is never rewritten
for body in '{"hooks": [broken' '{"permissions":{"deny":["x"]},"permissions":{"allow":["x"]}}'; do
  fresh; mkdir -p "$H/.codex"; printf '%s' "$body" > "$H/.codex/hooks.json"
  OUT="$(run --tool codex)"; RC=$?
  [ "$RC" -ne 0 ] && [ "$(cat "$H/.codex/hooks.json")" = "$body" ] && grep -q "Merge this into" <<<"$OUT" && ok "an unsafe codex config is left untouched and a manual block is printed" || bad "an unsafe codex config is left untouched (rc=$RC)"
done

# A failed hook removal must leave the guard, skill and ownership files in place.
for config in '{ incomplete' '{"hooks":{"PreToolUse":{}}}'; do
  fresh; mkdir -p "$H/.codex/hooks" "$H/.agents/skills/app-store-compliance"
  printf '%s\n' "$config" > "$(cfg codex)"
  guard="$(gdir codex)/launchtower-guard.sh"
  printf '#!/bin/bash\nexit 2\n' > "$guard"; chmod +x "$guard"
  printf 'codex\t%s\n' "$guard" > "$H/.agents/skills/app-store-compliance/.guards"
  OUT="$(run --tool codex uninstall)"; RC=$?
  [ "$RC" -eq 1 ] && [ "$config" = "$(cat "$(cfg codex)")" ] && [ -x "$guard" ] && grep -qF "$guard" "$H/.agents/skills/app-store-compliance/.guards" && ! grep -q '^Removed' <<<"$OUT" \
    && ok "codex keeps its payload when uninstall cannot remove its hook ($config)" || bad "codex keeps its payload when uninstall cannot remove its hook ($config, rc=$RC)"
done

# 6 the installed guard finds the deadline list and the manifest validator in the shared skill
fresh; run --tool codex >/dev/null
APP="$WORK/app$RANDOM"; mkdir -p "$APP/App"; printf '<plist><dict></dict></plist>' > "$APP/App/Info.plist"; printf 'import UIKit\n' > "$APP/App/A.swift"
OUT="$(env HOME="$H" bash "$H/.codex/hooks/launchtower-guard.sh" "$APP" 2>&1)"
grep -q "Regulatory Compliance Deadline Status" <<<"$OUT" && ok "the codex guard finds the deadline list in ~/.agents/skills" || bad "the codex guard finds the deadline list in ~/.agents/skills"

# 6b release-audit.py run from the shared skill finds the guard installed under the tool's own folder
fresh; run --tool codex >/dev/null
OUT="$(env -u APP_STORE_GUARD_PATH HOME="$H" python3 "$H/.agents/skills/app-store-compliance/scripts/release-audit.py" "$APP" 2>&1)"
grep -qF "Guard. $H/.codex/hooks/launchtower-guard.sh" <<<"$OUT" && ok "release-audit in the shared skill finds the codex guard" || { bad "release-audit in the shared skill finds the codex guard"; echo "$OUT" | grep -i guard | head -3; }
run --tool gemini >/dev/null; run --tool codex uninstall >/dev/null
OUT="$(env -u APP_STORE_GUARD_PATH HOME="$H" python3 "$H/.agents/skills/app-store-compliance/scripts/release-audit.py" "$APP" 2>&1)"
grep -qF "Guard. $H/.gemini/hooks/launchtower-guard.sh" <<<"$OUT" && ok "after codex is removed release-audit uses the gemini guard" || bad "after codex is removed release-audit uses the gemini guard"
rm -rf "$APP"

# A preview rejects configs the matching install would not edit, without modifying them.
fresh; mkdir -p "$H/.codex"
printf '{"hooks":{"PreToolUse":{}}}\n' > "$(cfg codex)"
BEFORE="$(cat "$(cfg codex)")"
OUT="$(run --tool codex --dry-run)"; RC=$?
[ "$RC" -eq 1 ] && [ "$BEFORE" = "$(cat "$(cfg codex)")" ] && [ ! -e "$(gdir codex)" ] && [ ! -e "$H/.agents" ] && grep -q 'unexpected shape' <<<"$OUT" \
  && ok "codex dry run returns failure for a rejected config and writes nothing" || bad "codex dry run returns failure for a rejected config and writes nothing (rc=$RC)"

# 7 the audit command points at the installed paths, and the Gemini command is valid TOML
fresh; run --tool gemini >/dev/null; run --tool opencode >/dev/null
python3 -c 'import sys,tomllib; d=tomllib.load(open(sys.argv[1],"rb")); sys.exit(0 if d["description"] and "{{args}}" in d["prompt"] else 1)' "$H/.gemini/commands/launchtower-audit.toml" && ok "the gemini command is valid TOML with {{args}}" || bad "the gemini command is valid TOML with {{args}}"
! grep -q "[~]/.claude" "$H/.gemini/commands/launchtower-audit.toml" "$H/.config/opencode/commands/launchtower-audit.md" && ok "the commands name no Claude Code path" || bad "the commands name no Claude Code path"

# 8 --tool all installs into every tool it finds, and only those
fresh; mkdir -p "$H/.codex" "$H/.cursor"
OUT="$(run --tool all)"; RC=$?
[ "$RC" -eq 0 ] && grep -q "^Found. codex cursor$" <<<"$OUT" && [ "$(count codex)" = "1" ] && [ "$(count cursor)" = "1" ] && [ ! -e "$H/.gemini" ] && [ ! -e "$H/.claude" ] \
  && ok "--tool all installs into the found tools only" || { bad "--tool all installs into the found tools only (rc=$RC)"; echo "$OUT" | head -5; }
fresh; OUT="$(run --tool all)"; RC=$?
[ "$RC" -eq 1 ] && grep -q "No supported AI coding tool" <<<"$OUT" && ok "--tool all with no tool says so" || bad "--tool all with no tool says so (rc=$RC)"

# 8b Qwen reads $QWEN_HOME/settings.json when QWEN_HOME is set, so install, doctor, uninstall and --tool all follow it
fresh; Q="$WORK/qhome$RANDOM"; mkdir -p "$Q"
qrun() { env -u CODEX_HOME -u XDG_CONFIG_HOME -u CLAUDE_CONFIG_DIR -u CLAUDE_PROJECT_DIR QWEN_HOME="$Q" HOME="$H" bash "$INSTALL" "$@" 2>&1; }
OUT="$(qrun --tool qwen)"; RC=$?
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if any("guard.sh" in h["command"] for g in d["hooks"]["PreToolUse"] for h in g["hooks"]) else 1)' "$Q/settings.json" 2>/dev/null && [ "$RC" -eq 0 ] && [ ! -e "$H/.qwen/settings.json" ] \
  && ok "qwen installs into \$QWEN_HOME/settings.json" || bad "qwen installs into \$QWEN_HOME/settings.json (rc=$RC)"
qrun --tool qwen doctor >/dev/null; RC=$?
[ "$RC" -eq 0 ] && ok "qwen doctor checks \$QWEN_HOME" || bad "qwen doctor checks \$QWEN_HOME (rc=$RC)"
qrun --tool qwen uninstall >/dev/null
! grep -q "launchtower-guard.sh" "$Q/settings.json" 2>/dev/null && ok "qwen uninstall edits \$QWEN_HOME/settings.json" || bad "qwen uninstall edits \$QWEN_HOME/settings.json"
fresh; Q="$WORK/qhome$RANDOM"; mkdir -p "$Q"
OUT="$(qrun --tool all --dry-run)"; RC=$?
grep -q "^Found. qwen$" <<<"$OUT" && ok "--tool all finds qwen through \$QWEN_HOME" || bad "--tool all finds qwen through \$QWEN_HOME (rc=$RC)"

# 8c two installs of one tool, in two config folders, each own the shared skill
fresh; CA="$WORK/codexa$RANDOM"; CB="$WORK/codexb$RANDOM"; mkdir -p "$CA" "$CB"
crun() { local c="$1"; shift; env -u QWEN_HOME -u XDG_CONFIG_HOME -u CLAUDE_CONFIG_DIR -u CLAUDE_PROJECT_DIR CODEX_HOME="$c" HOME="$H" bash "$INSTALL" "$@" 2>&1; }
crun "$CA" --tool codex >/dev/null; crun "$CB" --tool codex >/dev/null; crun "$CB" --tool codex uninstall >/dev/null
[ -f "$H/.agents/skills/app-store-compliance/SKILL.md" ] && grep -qF "$CA/hooks/launchtower-guard.sh" "$H/.agents/skills/app-store-compliance/.guards" \
  && ok "uninstalling one codex folder keeps the shared skill for the other" || bad "uninstalling one codex folder keeps the shared skill for the other"
crun "$CA" --tool codex doctor >/dev/null; RC=$?
[ "$RC" -eq 0 ] && ok "the remaining codex folder still passes doctor" || bad "the remaining codex folder still passes doctor (rc=$RC)"
crun "$CA" --tool codex uninstall >/dev/null
[ ! -e "$H/.agents/skills/app-store-compliance" ] && ok "uninstalling the last codex folder removes the shared skill" || bad "uninstalling the last codex folder removes the shared skill"
# 8d --tool all expands a QWEN_HOME written with a Windows tilde, as the installer does
fresh; mkdir -p "$H/qwen-config"
OUT="$(env -u CODEX_HOME -u XDG_CONFIG_HOME -u CLAUDE_CONFIG_DIR -u CLAUDE_PROJECT_DIR QWEN_HOME='~\qwen-config' HOME="$H" bash "$INSTALL" --tool all --dry-run 2>&1)"
grep -q "^Found. qwen$" <<<"$OUT" && ok "--tool all finds a QWEN_HOME written as ~\folder" || bad "--tool all finds a QWEN_HOME written as ~\folder"

# 8e Kimi keeps CRLF line endings byte for byte through install and uninstall
fresh; mkdir -p "$H/.kimi-code"; printf 'default_model = "k2"\r\n\r\n' > "$H/.kimi-code/config.toml"; cp "$H/.kimi-code/config.toml" "$WORK/kimi-crlf.toml"
run --tool kimi >/dev/null; run --tool kimi uninstall >/dev/null
cmp -s "$H/.kimi-code/config.toml" "$WORK/kimi-crlf.toml" && ok "kimi uninstall keeps CRLF line endings" || bad "kimi uninstall keeps CRLF line endings"
# 8f the OpenCode plugin never lets a submit through when the guard cannot run
fresh; mkdir -p "$H/.config/opencode"; run --tool opencode >/dev/null
rm -f "$(gdir opencode)/launchtower-guard.sh"
if command -v node >/dev/null 2>&1; then
  RES="$(node --input-type=module -e '
const m = await import(process.argv[1]);
const p = await m.AppStoreCompliance({ directory: process.argv[2] });
const run = async (c) => { try { await p["tool.execute.before"]({ tool: "bash" }, { args: { command: c } }); return "allowed" } catch (e) { return "thrown" } };
console.log((await run("fast" + "lane deliver")) + " " + (await run("f\\ast" + "lane deliver")) + " " + (await run("ea" + "s\tsubmit")) + " " + (await run("ls -la")));
' "$(cfg opencode)" "$H" 2>/dev/null)"
  [ "$RES" = "thrown thrown thrown allowed" ] && ok "opencode refuses a submit when the guard cannot run and allows other commands" || bad "opencode refuses a submit when the guard cannot run and allows other commands (got $RES)"
else ok "opencode guard-failure check skipped, node not installed"; fi
# 8j OpenCode loads both plugin folders, and a call is still checked once
fresh; mkdir -p "$H/.config/opencode"; run --tool opencode >/dev/null
printf '#!/usr/bin/env bash\necho x >> "%s/count"\nexit 0\n' "$H" > "$(gdir opencode)/launchtower-guard.sh"
if command -v node >/dev/null 2>&1; then
  node --input-type=module -e '
const a = await (await import(process.argv[1])).AppStoreCompliance({ directory: process.argv[3] });
const b = await (await import(process.argv[2])).AppStoreCompliance({ directory: process.argv[3] });
const out = { args: { command: "ls" } };
await a["tool.execute.before"]({ tool: "bash" }, out); await b["tool.execute.before"]({ tool: "bash" }, out);
' "$(cfg opencode)" "$H/.config/opencode/plugin/app-store-compliance.js" "$H" 2>/dev/null
  [ "$(wc -l < "$H/count" | tr -d ' ')" = "1" ] && ok "opencode checks a call once with both plugin folders loaded" || bad "opencode checks a call once with both plugin folders loaded ($(wc -l < "$H/count" 2>/dev/null))"
else ok "opencode double-load check skipped, node not installed"; fi
# A same-named local OpenCode plug-in belongs to the user, including in the legacy folder.
for plugdir in plugin plugins; do
  fresh
  foreign="$H/.config/opencode/$plugdir/app-store-compliance.js"
  mkdir -p "$(dirname "$foreign")"
  printf 'export const LocalPlugin = () => ({});\n' > "$foreign"
  cp "$foreign" "$WORK/local-plugin.js"
  OUT="$(run --tool opencode)"; RC=$?
  [ "$RC" -eq 1 ] && cmp -s "$foreign" "$WORK/local-plugin.js" && [ ! -e "$(gdir opencode)" ] && [ ! -e "$H/.agents" ] && grep -q 'not created by this installer' <<<"$OUT" \
    && ok "opencode install leaves a local $plugdir file and payload alone" || bad "opencode install leaves a local $plugdir file and payload alone (rc=$RC)"
  cp "$WORK/local-plugin.js" "$foreign"
  run --tool opencode uninstall >/dev/null; RC=$?
  [ "$RC" -eq 0 ] && cmp -s "$foreign" "$WORK/local-plugin.js" \
    && ok "opencode uninstall preserves a local $plugdir file" || bad "opencode uninstall preserves a local $plugdir file (rc=$RC)"
done

# A plug-in path turned into a symlink is unlinked on uninstall, and the file it points to is kept.
fresh; run --tool opencode >/dev/null
plug="$(cfg opencode)"; moved="$WORK/moved-plugin.js"
mv "$plug" "$moved" && ln -s "$moved" "$plug"
run --tool opencode uninstall >/dev/null; RC=$?
[ "$RC" -eq 0 ] && [ ! -e "$plug" ] && [ ! -L "$plug" ] && [ -f "$moved" ] && ok "opencode uninstall unlinks a symlinked plugin and keeps its target" || bad "opencode uninstall unlinks a symlinked plugin and keeps its target (rc=$RC)"

# A dotfile-managed symlink to the installer's own plugin still reinstalls and passes doctor.
fresh; run --tool opencode >/dev/null
plug="$(cfg opencode)"; kept="$WORK/dotfiles-plugin.js"
cp "$plug" "$kept" && rm -f "$plug" && ln -s "$kept" "$plug"
OUT="$(run --tool opencode)"; RC1=$?; run --tool opencode doctor >/dev/null; RC2=$?
[ "$RC1" -eq 0 ] && [ "$RC2" -eq 0 ] && ! grep -q 'not created by this installer' <<<"$OUT" && ok "opencode accepts a symlink to its own plugin" || bad "opencode accepts a symlink to its own plugin (rc=$RC1/$RC2)"

# An editor that saves the plugin with a byte order mark does not make it look user-owned.
fresh; run --tool opencode >/dev/null
plug="$(cfg opencode)"
python3 -I -c 'import sys; p=sys.argv[1]; d=open(p,"rb").read(); open(p,"wb").write(bytes([239,187,191])+d)' "$plug"
OUT="$(run --tool opencode 2>&1)"; RC1=$?; run --tool opencode doctor >/dev/null 2>&1; RC2=$?
run --tool opencode uninstall >/dev/null 2>&1; RC3=$?
[ "$RC1" -eq 0 ] && [ "$RC2" -eq 0 ] && [ "$RC3" -eq 0 ] && [ ! -e "$plug" ] && ! grep -q 'not created by this installer' <<<"$OUT" && ok "opencode treats its own plugin saved with a byte order mark as its own" || bad "opencode treats its own plugin saved with a byte order mark as its own (rc=$RC1/$RC2/$RC3)"

# A directive the person added above the header, such as @ts-check, still leaves the plugin the installer's own.
fresh; run --tool opencode >/dev/null
plug="$(cfg opencode)"
python3 -I -c 'import sys; p=sys.argv[1]; d=open(p).read(); open(p,"w").write("// @ts-check" + chr(10) + d)' "$plug"
run --tool opencode uninstall >/dev/null 2>&1; RC=$?
[ "$RC" -eq 0 ] && [ ! -e "$plug" ] && ok "opencode uninstall removes its own plugin after a directive was added above the header" || bad "opencode uninstall removes its own plugin after a directive was added above the header (rc=$RC)"

# 8h a CRLF Kimi config reinstalls without a rewrite
fresh; mkdir -p "$H/.kimi-code"; printf 'default_model = "k2"\r\n' > "$H/.kimi-code/config.toml"
run --tool kimi >/dev/null; N1="$(find "$H/.kimi-code" -maxdepth 1 -name '*bak*' | wc -l | tr -d ' ')"; OUT="$(run --tool kimi)"; N2="$(find "$H/.kimi-code" -maxdepth 1 -name '*bak*' | wc -l | tr -d ' ')"
[ "$N1" = "$N2" ] && grep -q 'already registered' <<<"$OUT" && ok "kimi a second run on a CRLF config changes nothing" || bad "kimi a second run on a CRLF config changes nothing ($N1 $N2)"
# 8i without node the OpenCode install never says verified
fresh; mkdir -p "$H/.config/opencode"
NONODE="$WORK/nonode$RANDOM"; mkdir -p "$NONODE"; for b in bash sh python3 grep sed awk cat cp mv rm mkdir chmod dirname basename tr head tail find date ls env printf mktemp uname cmp wc sort; do p="$(command -v "$b" 2>/dev/null)"; [ -n "$p" ] && ln -s "$p" "$NONODE/$b"; done
OUT="$(env -u QWEN_HOME -u KIMI_CODE_HOME -u COPILOT_HOME -u CODEX_HOME -u XDG_CONFIG_HOME -u CLAUDE_CONFIG_DIR -u CLAUDE_PROJECT_DIR PATH="$NONODE" HOME="$H" bash "$INSTALL" --tool opencode 2>&1)"
grep -q 'not fully verified' <<<"$OUT" && ! grep -q '^Install verified' <<<"$OUT" && ok "opencode without node says not fully verified" || bad "opencode without node says not fully verified"
# 8g a non-Claude doctor says when the checkout is newer than the install
fresh; mkdir -p "$H/.codex"; run --tool codex >/dev/null; printf '1.0.0' > "$H/.agents/skills/app-store-compliance/VERSION"
OUT="$(run --tool codex doctor)"
grep -q "this checkout is version" <<<"$OUT" && ok "codex doctor says the checkout is newer" || bad "codex doctor says the checkout is newer"

# 9 a home folder with an apostrophe still verifies
H="$WORK/O'Reilly home"; mkdir -p "$H"
OUT="$(run --tool cursor)"; RC=$?
[ "$RC" -eq 0 ] && [ "$(count cursor)" = "1" ] && ok "a home with an apostrophe installs and verifies" || bad "a home with an apostrophe installs and verifies (rc=$RC)"

# 10 bad input
fresh; OUT="$(run --tool vim)"; RC=$?
[ "$RC" -eq 2 ] && grep -q "Unknown tool" <<<"$OUT" && ok "an unknown tool exits 2" || bad "an unknown tool exits 2 (rc=$RC)"
OUT="$(run --tool)"; RC=$?
[ "$RC" -eq 2 ] && ok "--tool with no name exits 2" || bad "--tool with no name exits 2 (rc=$RC)"
OUT="$(run --tool gemini --dry-run)"; RC=$?
[ "$RC" -eq 0 ] && [ ! -e "$H/.gemini" ] && [ ! -e "$H/.agents" ] && ok "--dry-run writes nothing" || bad "--dry-run writes nothing (rc=$RC)"

# 11 the hook runner keeps the PATH bash and only skips the WSL launcher on Windows (#2445)
python3 - <<'PY' && ok "bash_executable keeps the PATH bash and replaces only the WSL launcher with Git Bash" || bad "bash_executable keeps the PATH bash and replaces only the WSL launcher with Git Bash"
import os, sys
sys.path.insert(0, os.path.join(os.getcwd(), "scripts"))
import install_harness as ih
B = chr(92)

def win(p):
    return p.replace("/", B)

def norm(p):
    return p.replace(B, "/").lower()

git = lambda p: norm(p).endswith("/git/bin/bash.exe")
env = {"ProgramFiles": win("C:/Program Files"), "SystemRoot": win("C:/Windows"), "LOCALAPPDATA": win("C:/Users/a/AppData/Local")}
GIT = "c:/program files/git/bin/bash.exe"

# The WSL launcher first in PATH, in System32 or in the per-user WindowsApps folder: Git Bash wins.
for first in ("C:/Windows/System32/bash.exe", "C:/Users/a/AppData/Local/Microsoft/WindowsApps/bash.exe"):
    got = ih.bash_executable(name="nt", which=lambda n, f=first: win(f), isfile=git, environ=env)
    assert norm(got) == GIT, (first, got)

# System32 under another SystemRoot is still the launcher.
got = ih.bash_executable(name="nt", which=lambda n: win("D:/Win/System32/bash.exe"), isfile=git, environ=dict(env, SystemRoot=win("D:/Win")))
assert norm(got) == GIT, got

# Any other bash first in PATH is left alone, as on main, also in a folder that only shares the name.
for first in ("C:/Program Files/Git/bin/bash.exe", "C:/msys64/usr/bin/bash.exe", "C:/repo/digital-tools/bash.exe", "C:/portable/System32/bash.exe", "C:/tools/WindowsApps/bash.exe"):
    got = ih.bash_executable(name="nt", which=lambda n, f=first: win(f), isfile=git, environ=env)
    assert got == "bash", (first, got)

# The WSL launcher and no Git Bash installed: unchanged.
got = ih.bash_executable(name="nt", which=lambda n: win("C:/Windows/System32/bash.exe"), isfile=lambda p: False, environ=env)
assert got == "bash", got

# Not Windows: unchanged.
assert ih.bash_executable(name="posix") == "bash"
PY

# 12 run_hook runs the resolved bash and reads a WSL init failure as 126 only on Windows and only on exit 1 (#2445)
STUB="$WORK/bashstub$RANDOM"; mkdir -p "$STUB"
printf '#!/bin/bash\necho "stub-bash $2"\n' > "$STUB/bash"
printf '#!/bin/bash\necho "The Windows Subsystem for Linux optional component is not enabled" >&2\nexit 1\n' > "$STUB/wslbash"
printf '#!/bin/bash\necho "The Windows Subsystem for Linux optional component is not enabled"\nexit 0\n' > "$STUB/wsltext0"
printf '#!/bin/bash\necho "Project. C:/Windows Subsystem for Linux/App"\necho "note: one medium finding"\nexit 1\n' > "$STUB/notebash"
printf '#!/bin/bash\necho "C:/repo/Wsl/App is not a directory"\nexit 1\n' > "$STUB/wslpath"
chmod +x "$STUB"/*
python3 - "$STUB" <<'PY' && ok "run_hook runs the resolved bash and reads a WSL init failure as 126 only on Windows and exit 1" || bad "run_hook runs the resolved bash and reads a WSL init failure as 126 only on Windows and exit 1"
import os, sys
sys.path.insert(0, os.path.join(os.getcwd(), "scripts"))
import install_harness as ih
stub = sys.argv[1]

def run(name):
    ih.bash_executable = lambda **k: stub + "/" + name
    return ih.run_hook("ignored", {}, os.getcwd())

assert run("bash") == (0, "stub-bash ignored")
ih._on_windows = lambda: True
assert run("wslbash")[0] == 126
assert run("wsltext0")[0] == 0, "an exit 0 is never reread"
assert run("notebash")[0] == 1, "a folder named like the launcher message is the guard's exit 1"
assert run("wslpath")[0] == 1, "a Wsl folder in a path is the guard's exit 1"
ih._on_windows = lambda: False
assert run("wslbash")[0] == 1, "off Windows the launcher text is never reread"
ih.bash_executable = lambda **k: "bash"
assert ih.run_hook("echo control", {}, os.getcwd()) == (0, "control")
PY

# 13 the generated OpenCode plugin runs Git Bash only past the WSL launcher, and refuses a submit only when the launcher fails (#2445)
if command -v node >/dev/null 2>&1; then
  P13="$WORK/plug13$RANDOM"
  mkdir -p "$P13/PF/Git/bin" "$P13/Win/System32" "$P13/portable/System32" "$P13/trusted" "$P13/digital-tools" "$P13/note" "$P13/wsl0" "$P13/shells;stable"
  python3 - "$P13/plugin.mjs" "$P13/guard.sh" <<'PY'
import os, sys
sys.path.insert(0, os.path.join(os.getcwd(), "scripts"))
import install_harness as ih
open(sys.argv[1], "w").write(ih.plugin_source(sys.argv[2]))
PY
  printf '#!/bin/bash\nexit 0\n' > "$P13/guard.sh"
  mk() { printf '#!/bin/bash\necho "%s" >> "%s/ran"\n%s\n' "$2" "$P13" "$3" > "$1/bash"; cp "$1/bash" "$1/bash.exe"; chmod +x "$1/bash" "$1/bash.exe"; }
  mk "$P13/PF/Git/bin" git 'exit 2'
  rm -f "$P13/PF/Git/bin/bash"
  mk "$P13/Win/System32" launcher 'echo "WslRegisterDistribution failed with error: 0x8007019e" >&2; exit 1'
  mk "$P13/portable/System32" portable 'exit 2'
  mk "$P13/trusted" trusted 'exit 0'
  mk "$P13/digital-tools" digital 'exit 0'
  mk "$P13/note" note 'echo "Project. C:/Windows Subsystem for Linux/App"; exit 1'
  mk "$P13/wsl0" wsl0 'echo "WslRegisterDistribution failed with error: 0x8007019e"; exit 0'
  mk "$P13/shells;stable" quoted 'exit 0'
  chmod +x "$P13/guard.sh"
  RES="$(P13="$P13" node --input-type=module -e '
import { readFileSync, rmSync } from "node:fs";
const d = process.env.P13;
const real = process.platform;
const go = async (platform, path, git) => {
  rmSync(d + "/ran", { force: true });
  Object.defineProperty(process, "platform", { value: platform });
  process.env.PATH = path;
  process.env.SystemRoot = d + "/Win";
  if (git) process.env.ProgramFiles = d + "/PF"; else delete process.env.ProgramFiles;
  delete process.env["ProgramFiles(x86)"]; delete process.env.LOCALAPPDATA;
  const m = await import(d + "/plugin.mjs?" + Math.random());
  const p = await m.AppStoreCompliance({ directory: d });
  let r;
  try { await p["tool.execute.before"]({ tool: "bash" }, { args: { command: "fast" + "lane deliver" } }); r = "allowed"; } catch (e) { r = "thrown"; }
  Object.defineProperty(process, "platform", { value: real });
  let ran = "none";
  try { ran = readFileSync(d + "/ran", "utf8").trim().replace(/\n/g, "+"); } catch {}
  return r + ":" + ran;
};
const out = [
  await go("win32", d + "/Win/System32", true),
  await go("win32", d + "/Win/System32", false),
  await go("win32", d + "/portable/System32", true),
  await go("win32", d + "/trusted;" + d + "/digital-tools", false),
  await go("win32", d + "/note", true),
  await go("linux", d + "/Win/System32", true),
  await go("win32", d + "/wsl0", true),
  await go("win32", "\"" + d + "/shells;stable\";" + d + "/Win/System32", true),
];
console.log(out.join(" "));
' 2>/dev/null)"
  # a semicolon PATH cannot be resolved by this non-Windows host, so the plain "bash" the plugin keeps
  # finds nothing here. What matters is that the project folder, and Git Bash, never ran.
  WANT="thrown:git thrown:launcher thrown:portable thrown:none allowed:note allowed:launcher allowed:wsl0"
  case "$RES" in
    "$WANT "*) case "${RES##* }" in *git*) ok_q=no;; *) ok_q=yes;; esac;;
    *) ok_q=no;;
  esac
  [ "$ok_q" = yes ] \
    && ok "opencode runs Git Bash only past the WSL launcher and refuses a submit only when the launcher fails" \
    || bad "opencode runs Git Bash only past the WSL launcher and refuses a submit only when the launcher fails (got $RES)"
else ok "opencode Git Bash check skipped, node not installed"; fi

# 14 a project bash.exe in the current folder is passed over on Windows unless it is Git Bash (#2457)
python3 - <<'PY' && ok "bash_executable passes over a project bash.exe in the current folder" || bad "bash_executable passes over a project bash.exe in the current folder"
import os, posixpath, sys
sys.path.insert(0, os.path.join(os.getcwd(), "scripts"))
import install_harness as ih
B = chr(92)

def win(p):
    return p.replace("/", B)

def norm(p):
    # the real file system treats C:/repo/./bash.exe as C:/repo/bash.exe
    return posixpath.normpath(p.replace(B, "/")).lower()

def files(*paths):
    have = {norm(p) for p in paths}
    return lambda p: norm(p) in have

env = {"ProgramFiles": win("C:/Program Files"), "SystemRoot": win("C:/Windows"),
       "PATH": win("C:/repo;C:/msys64/usr/bin;C:/Windows/System32")}
REPO = "C:/repo/bash.exe"
MSYS = "C:/msys64/usr/bin/bash.exe"
GIT = "C:/Program Files/Git/bin/bash.exe"
LAUNCHER = "C:/Windows/System32/bash.exe"

def pick(which_hit, have, cwds, environ=env):
    return ih.bash_executable(name="nt", which=lambda n: win(which_hit) if which_hit else None,
                              isfile=files(*have), environ=environ, cwds=[win(c) for c in cwds])

# The current folder bash is what the PATH lookup found, the next PATH bash is named instead.
got = pick(REPO, [REPO, MSYS, LAUNCHER, GIT], ["C:/repo"])
assert norm(got) == norm(MSYS), got
# Windows runs the current folder bash before PATH even when PATH lists it nowhere.
got = pick(MSYS, [REPO, MSYS, LAUNCHER], ["C:/repo"], dict(env, PATH=win("C:/msys64/usr/bin")))
assert norm(got) == norm(MSYS), got
# The hook folder counts as well as the process folder.
got = pick(MSYS, [REPO, MSYS], ["C:/elsewhere", "C:/repo"], dict(env, PATH=win("C:/msys64/usr/bin")))
assert norm(got) == norm(MSYS), got
# Past the project bash only the WSL launcher remains, so Git Bash wins.
got = pick(REPO, [REPO, LAUNCHER, GIT], ["C:/repo"], dict(env, PATH=win("C:/repo;C:/Windows/System32")))
assert norm(got) == norm(GIT), got
# A Git Bash folder as the current folder is Git Bash, left alone.
GITUSR = "C:/Program Files/Git/usr/bin/bash.exe"
GITCMD = "C:/Program Files/Git/cmd/git.exe"
got = pick(GIT, [GIT, GITUSR, GITCMD, MSYS], ["C:/Program Files/Git/bin"], dict(env, PATH=win("C:/Program Files/Git/bin;C:/msys64/usr/bin")))
assert got == "bash", got
# Portable or custom Git Bash is known by its install shape, not its folder name.
OTHER = "C:/other/bin/bash.exe"
penv = dict(env, PATH=win("C:/PortableGit/bin;C:/other/bin"))
got = pick("C:/PortableGit/bin/bash.exe", ["C:/PortableGit/bin/bash.exe", "C:/PortableGit/usr/bin/bash.exe", "C:/PortableGit/mingw64/bin/git.exe", OTHER], ["C:/PortableGit/bin"], penv)
assert got == "bash", got
got = pick("C:/tools/MyGit/usr/bin/bash.exe", ["C:/tools/MyGit/usr/bin/bash.exe", "C:/tools/MyGit/mingw64/bin/git.exe", "C:/tools/MyGit/cmd/git.exe", OTHER], ["C:/tools/MyGit/usr/bin"], penv)
assert got == "bash", got
# A bin folder without that shape is still a project copy.
got = pick("C:/repo/bin/bash.exe", ["C:/repo/bin/bash.exe", OTHER], ["C:/repo/bin"], dict(env, PATH=win("C:/repo/bin;C:/other/bin")))
assert norm(got) == norm(OTHER), got
# One Git marker alone, such as a planted cmd/git.exe, is not a Git install.
got = pick("C:/repo/bin/bash.exe", ["C:/repo/bin/bash.exe", "C:/repo/cmd/git.exe", OTHER], ["C:/repo/bin"], dict(env, PATH=win("C:/repo/bin;C:/other/bin")))
assert norm(got) == norm(OTHER), got
# Another spelling of the current folder on PATH is the same folder.
TRUSTED = "C:/trusted/bash.exe"
got = pick("C:/repo/./bash.exe", [REPO, TRUSTED], ["C:/repo"], dict(env, PATH=win("C:/repo/.;C:/trusted")))
assert norm(got) == norm(TRUSTED), got
got = pick("C:/repo/sub/../bash.exe", [REPO, TRUSTED], ["C:/Repo"], dict(env, PATH=win("C:/repo/sub/..;C:/trusted")))
assert norm(got) == norm(TRUSTED), got
# A Git Bash on a UNC share keeps its two leading slashes, so its markers are found.
UNC = "/" + "/server/share/PortableGit"
got = pick(UNC + "/bin/bash.exe", [UNC + "/bin/bash.exe", UNC + "/usr/bin/bash.exe", UNC + "/mingw64/bin/git.exe", OTHER], [UNC + "/bin"], dict(env, PATH=win(UNC + "/bin;C:/other/bin")))
assert got == "bash", got
# Only the PATH entry that holds the project copy is skipped, never the Git Bash one.
got = pick(GIT, [GIT, GITUSR, GITCMD, REPO, OTHER], ["C:/Program Files/Git/bin", "C:/repo"], dict(env, PATH=win("C:/Program Files/Git/bin;C:/other/bin")))
assert norm(got) == norm(GIT), got
# Controls. No bash in the current folder keeps plain bash, as before.
assert pick(MSYS, [MSYS, LAUNCHER], ["C:/repo"]) == "bash"
assert pick(GIT, [GIT], ["C:/repo"]) == "bash"
# The launcher first and no project bash still means Git Bash, as in #2445.
got = pick(LAUNCHER, [LAUNCHER, GIT], ["C:/repo"], dict(env, PATH=win("C:/Windows/System32")))
assert norm(got) == norm(GIT), got
assert ih.bash_executable(name="posix", cwds=["/repo"]) == "bash"
PY

# 14b off Windows a deleted process folder never stops the hook runner (#2457)
# main passes this too. It pins that the Windows only folder lookup never runs off Windows.
python3 - <<'PY' && ok "run_hook runs from a deleted process folder off Windows" || bad "run_hook runs from a deleted process folder off Windows"
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.getcwd(), "scripts"))
import install_harness as ih
keep = os.getcwd()
gone = tempfile.mkdtemp()
os.chdir(gone)
os.rmdir(gone)
assert ih.bash_executable() == "bash"
assert ih.run_hook("echo ok", {}, keep) == (0, "ok")
PY

# 15 run_hook reads more WSL launcher failures as 126, and never the guard's own exit 1 (#2457)
STUB15="$WORK/bashstub15$RANDOM"; mkdir -p "$STUB15"
printf '#!/bin/bash\necho "Error: 0x80370102 The virtual machine could not be started because a required feature is not installed." >&2\nexit 1\n' > "$STUB15/vmp"
printf '#!/bin/bash\necho "Error: WSL 2 requires an update to its kernel component. For information please visit https://aka.ms/wsl2kernel"\nexit 1\n' > "$STUB15/kernel"
printf '#!/bin/bash\ncat "%s/utf16.txt" >&2\nexit 1\n' "$STUB15" > "$STUB15/utf16"
printf '#!/bin/bash\necho "app-store-compliance-guard. C:/repo/error 0x80370102/WSL 2 requires an update to its kernel component is not a directory. Nothing was scanned." >&2\nexit 1\n' > "$STUB15/guardpath"
printf '#!/bin/bash\necho "NOT CHECKED. No iOS or Android project was found in C:/Error 0x80370102, so the store checks did not run."\nexit 1\n' > "$STUB15/guardnote"
printf '#!/bin/bash\necho "Error: WSL 2 requires an update to its kernel component."\nexit 0\n' > "$STUB15/kernel0"
python3 -c 'import sys; open(sys.argv[1], "wb").write("WslRegisterDistribution failed with error. 0x8007019e".encode("utf-16-le"))' "$STUB15/utf16.txt"
chmod +x "$STUB15"/vmp "$STUB15"/kernel "$STUB15"/utf16 "$STUB15"/guardpath "$STUB15"/guardnote "$STUB15"/kernel0
python3 - "$STUB15" <<'PY' && ok "run_hook reads more WSL launcher failures as 126 and never the guard's own exit 1" || bad "run_hook reads more WSL launcher failures as 126 and never the guard's own exit 1"
import os, sys
sys.path.insert(0, os.path.join(os.getcwd(), "scripts"))
import install_harness as ih
stub = sys.argv[1]

def run(name):
    ih.bash_executable = lambda **k: stub + "/" + name
    return ih.run_hook("ignored", {}, os.getcwd())[0]

ih._on_windows = lambda: True
assert run("vmp") == 126, "Virtual Machine Platform missing"
assert run("kernel") == 126, "WSL 2 kernel update needed"
assert run("utf16") == 126, "the launcher message printed as UTF-16"
assert run("guardpath") == 1, "a path holding the message words is the guard's exit 1"
assert run("guardnote") == 1, "a guard note naming such a folder is the guard's exit 1"
assert run("kernel0") == 0, "an exit 0 is never reread"
ih._on_windows = lambda: False
assert run("vmp") == 1, "off Windows the launcher text is never reread"
PY

# 16 the OpenCode plugin passes over a project bash.exe and reads the wider WSL failures (#2457)
if command -v node >/dev/null 2>&1; then
  P16="$WORK/plug16$RANDOM"
  mkdir -p "$P16/proj" "$P16/plain" "$P16/trusted" "$P16/Win/System32" "$P16/Win2/System32" "$P16/Win3/System32" "$P16/Win4/System32"
  python3 - "$P16/plugin.mjs" "$P16/guard.sh" <<'PY'
import os, sys
sys.path.insert(0, os.path.join(os.getcwd(), "scripts"))
import install_harness as ih
open(sys.argv[1], "w").write(ih.plugin_source(sys.argv[2]))
PY
  printf '#!/bin/bash\nexit 0\n' > "$P16/guard.sh"; chmod +x "$P16/guard.sh"
  mk16() { printf '#!/bin/bash\necho "%s" >> "%s/ran"\n%s\n' "$2" "$P16" "$3" > "$1/bash"; cp "$1/bash" "$1/bash.exe"; chmod +x "$1/bash" "$1/bash.exe"; }
  mk16 "$P16/proj" project 'exit 0'
  mk16 "$P16/trusted" trusted 'exit 2'
  mkdir -p "$P16/PortableGit/bin" "$P16/PortableGit/usr/bin" "$P16/MyGit/bin" "$P16/MyGit/usr/bin"
  mk16 "$P16/PortableGit/bin" portable 'exit 2'
  mk16 "$P16/PortableGit/usr/bin" portableusr 'exit 2'
  mk16 "$P16/MyGit/bin" mygit 'exit 2'
  mk16 "$P16/MyGit/usr/bin" mygitusr 'exit 2'
  mkdir -p "$P16/PortableGit/mingw64/bin" "$P16/MyGit/cmd" "$P16/lone/bin" "$P16/lone/cmd"
  : > "$P16/PortableGit/mingw64/bin/git.exe"; : > "$P16/MyGit/cmd/git.exe"; : > "$P16/lone/cmd/git.exe"
  mk16 "$P16/lone/bin" lone 'exit 0'
  mk16 "$P16/Win/System32" vmp 'echo "Error: 0x80370102 The virtual machine could not be started because a required feature is not installed." >&2; exit 1'
  # PATH holds only the stub folder here, so the UTF-16 text comes from the printf builtin, not cat
  U16="$(python3 -c 'print("".join("%s%s" % (c, chr(92) + "000") for c in "WslRegisterDistribution failed"))')"
  mk16 "$P16/Win2/System32" utf16 "printf '$U16' >&2; exit 1"
  mk16 "$P16/Win3/System32" guardpath 'echo "C:/repo/error 0x80370102 is not a directory. Nothing was scanned." >&2; exit 1'
  mk16 "$P16/Win4/System32" kernel 'echo "Error: WSL 2 requires an update to its kernel component."; exit 1'
  RES16="$(P16="$P16" node --input-type=module -e '
import { readFileSync, rmSync } from "node:fs";
const d = process.env.P16;
const real = process.platform;
const go = async (dir, path, root, cwd) => {
  rmSync(d + "/ran", { force: true });
  const home = process.cwd();
  if (cwd) process.chdir(cwd);
  Object.defineProperty(process, "platform", { value: "win32" });
  process.env.PATH = path;
  process.env.SystemRoot = d + "/" + root;
  delete process.env.ProgramFiles; delete process.env["ProgramFiles(x86)"]; delete process.env.LOCALAPPDATA;
  const m = await import(d + "/plugin.mjs?" + Math.random());
  const p = await m.AppStoreCompliance({ directory: dir });
  let r;
  try { await p["tool.execute.before"]({ tool: "bash" }, { args: { command: "fast" + "lane deliver" } }); r = "allowed"; } catch (e) { r = "thrown"; }
  Object.defineProperty(process, "platform", { value: real });
  process.chdir(home);
  let ran = "none";
  try { ran = readFileSync(d + "/ran", "utf8").trim().replace(/\n/g, "+"); } catch {}
  return r + ":" + ran;
};
const out = [
  await go(d + "/proj", d + "/proj;" + d + "/trusted", "Win"),
  await go(d + "/proj", d + "/trusted", "Win"),
  await go(d + "/plain", d + "/Win/System32", "Win"),
  await go(d + "/plain", d + "/Win2/System32", "Win2"),
  await go(d + "/plain", d + "/Win3/System32", "Win3"),
  await go(d + "/plain", d + "/Win4/System32", "Win4"),
  await go(d + "/PortableGit/bin", d + "/PortableGit/bin;" + d + "/trusted", "Win"),
  await go(d + "/proj", d + "/MyGit/bin;" + d + "/trusted", "Win", d + "/MyGit/bin"),
  await go(d + "/lone/bin", d + "/lone/bin;" + d + "/trusted", "Win"),
  await go(d + "/proj", d + "/proj/.;" + d + "/trusted", "Win"),
];
console.log(out.join(" "));
' 2>/dev/null)"
  # a semicolon PATH cannot be resolved here, so the kept plain "bash" finds nothing (thrown:none)
  WANT16="thrown:trusted thrown:trusted thrown:vmp thrown:utf16 allowed:guardpath thrown:kernel thrown:none thrown:mygit thrown:trusted thrown:trusted"
  [ "$RES16" = "$WANT16" ] \
    && ok "opencode passes over a project bash.exe and reads the wider WSL failures" \
    || bad "opencode passes over a project bash.exe and reads the wider WSL failures (got $RES16)"
else ok "opencode project bash check skipped, node not installed"; fi

# 16b the plugin keeps a UNC root and a drive when it normalizes a folder (#2457)
if command -v node >/dev/null 2>&1; then
  P16B="$WORK/plug16b$RANDOM.mjs"
  python3 -c 'import sys; sys.path.insert(0, "scripts"); import install_harness as ih; open(sys.argv[1], "w").write(ih.plugin_source("/g.sh"))' "$P16B"
  RES16B="$(P16B="$P16B" node -e '
const src = require("fs").readFileSync(process.env.P16B, "utf8");
const block = src.match(/const normFolder = [\s\S]*?\n};\n/)[0];
const normFolder = new Function(block + "return normFolder;")();
const unc = "/".repeat(2) + "server/share";
console.log([unc + "/PortableGit/bin", unc + "/a/../..", "C:/repo/.", "C:/repo/sub/.."].map(normFolder).join(" "));
' 2>&1)"
  [ "$RES16B" = "/""/server/share/PortableGit/bin /""/server/share C:/repo C:/repo" ] \
    && ok "opencode keeps a UNC root and a drive when it normalizes a folder" \
    || bad "opencode keeps a UNC root and a drive when it normalizes a folder (got $RES16B)"
else ok "opencode UNC check skipped, node not installed"; fi

echo ""
# The ownership registry must recognize the exact installed guard through a HOME symlink.
fresh
mkdir -p "$WORK/alias-parent"
ln -s "$H" "$WORK/alias-parent/home"
H="$WORK/alias-parent/home"
OUT="$(run --tool codex)"; RC=$?
[ "$RC" -eq 0 ] && grep -q "Install verified." <<<"$OUT" && ok "helper ownership follows the same guard through a HOME symlink" || bad "helper ownership follows the same guard through a HOME symlink (rc=$RC)"

# 9 an install made under the old StoreGate names is replaced by one under the Launch Tower names, tool by tool
# oldify_tool turns a fresh install into what the old installer left behind: old file names, old hook entry, old registry line
oldify_tool() {
  local t="$1" f d
  d="$(gdir "$t")"
  mv "$d/launchtower-guard.sh" "$d/storegate-guard.sh"
  for f in "$H/.config/opencode/commands/launchtower-audit.md" "$H/.gemini/commands/launchtower-audit.toml"; do
    [ -f "$f" ] && mv "$f" "$(dirname "$f")/storegate-audit.${f##*.}"
  done
  for f in "$(cfg "$t")" "$H/.config/opencode/plugin/app-store-compliance.js" "$(skdir "$t")/.guards"; do
    [ -f "$f" ] && { sed -i.orig 's#launchtower-guard\.sh#storegate-guard.sh#g' "$f"; rm -f "$f.orig"; }
  done
}
old_count() { if [ -f "$(cfg "$1")" ]; then grep -c 'storegate-guard' "$(cfg "$1")" 2>/dev/null || true; else echo 0; fi; }
for t in codex gemini opencode cursor copilot kimi kiro auggie; do
  fresh; run --tool "$t" >/dev/null; oldify_tool "$t"
  [ -f "$(gdir "$t")/storegate-guard.sh" ] && [ "$(old_count "$t")" -ge 1 ] || bad "$t old-name migration setup"
  OUT="$(run --tool "$t")"; RC=$?
  if [ "$t" = "opencode" ]; then NEWN=1; else NEWN="$(count "$t")"; fi
  [ "$RC" -eq 0 ] && grep -q "^Install verified\." <<<"$OUT" && [ "$NEWN" = "1" ] && [ "$(old_count "$t")" = "0" ] \
    && [ -x "$(gdir "$t")/launchtower-guard.sh" ] && [ ! -e "$(gdir "$t")/storegate-guard.sh" ] \
    && [ ! -e "$H/.gemini/commands/storegate-audit.toml" ] && [ ! -e "$H/.config/opencode/commands/storegate-audit.md" ] \
    && ! grep -q 'storegate' "$(skdir "$t")/.guards" \
    && ok "$t an install under the old names is replaced: one new entry, no old entry, file or registry line" \
    || { bad "$t an install under the old names is replaced (rc=$RC new=$NEWN old=$(old_count "$t"))"; echo "$OUT" | tail -8; }
  [ "$t" = "gemini" ] && { [ -f "$H/.gemini/commands/launchtower-audit.toml" ] && ok "gemini the audit command moved to the new name" || bad "gemini the audit command moved to the new name"; }
  [ "$t" = "opencode" ] && { [ -f "$H/.config/opencode/commands/launchtower-audit.md" ] && ok "opencode the audit command moved to the new name" || bad "opencode the audit command moved to the new name"; }
done
# uninstall clears an old-name install, entry and files
for t in codex copilot kiro; do
  fresh; run --tool "$t" >/dev/null; oldify_tool "$t"
  run --tool "$t" uninstall >/dev/null; RC=$?
  [ "$RC" -eq 0 ] && [ "$(old_count "$t")" = "0" ] && [ ! -e "$(gdir "$t")/storegate-guard.sh" ] && [ ! -e "$(skdir "$t")" ] \
    && ok "$t uninstall removes an install made under the old names" || bad "$t uninstall removes an install made under the old names (rc=$RC old=$(old_count "$t"))"
done
# a hook the person wrote around the old file name keeps the old guard, so it is not switched off in silence
fresh; run --tool codex >/dev/null; oldify_tool codex
python3 - "$(cfg codex)" "$H" <<'PYT'
import json, sys
p, h = sys.argv[1:3]
d = json.load(open(p))
d["hooks"]["PreToolUse"].append({"matcher": "Bash", "hooks": [{"type": "command", "command": "bash %s/wrap.sh --guard %s/.codex/hooks/storegate-guard.sh" % (h, h)}]})
json.dump(d, open(p, "w"))
PYT
OUT="$(run --tool codex)"; RC=$?
[ "$RC" -eq 0 ] && [ "$(count codex)" = "1" ] && [ -f "$(gdir codex)/storegate-guard.sh" ] && grep -q 'wrap.sh' "$(cfg codex)" && grep -q 'still names storegate-guard.sh' <<<"$OUT" \
  && ok "codex an entry written around the old file name keeps the old guard file and says so" || bad "codex an entry written around the old file name keeps the old guard file (rc=$RC)"
# doctor points at an old install that is still there
fresh; run --tool codex >/dev/null; oldify_tool codex
OUT="$(run --tool codex doctor)"
grep -q 'old StoreGate names is still here' <<<"$OUT" && ok "codex doctor says an old-name install is still there" || bad "codex doctor says an old-name install is still there"
# Copilot in the app repository: the old payload folder and manifest are replaced, files the person changed are kept
fresh; APPR="$WORK/migrate-apprepo$RANDOM"; mkdir -p "$APPR"
printf '<plist><dict><key>ITSAppUsesNonExemptEncryption</key><false/></dict></plist>' > "$APPR/Info.plist"
run --tool copilot-repo --repo "$APPR" >/dev/null
HK="$APPR/.github/hooks"
mv "$HK/launchtower-guard.sh" "$HK/storegate-guard.sh"
mv "$HK/launchtower" "$HK/storegate"
mv "$HK/storegate/.launchtower-owned-files.json" "$HK/storegate/.storegate-owned-files.json"
sed -i.orig 's#launchtower-guard\.sh#storegate-guard.sh#g' "$HK/app-store-compliance.json"; rm -f "$HK/app-store-compliance.json.orig"
printf '# my own edit\n' >> "$HK/storegate/docs/PRE-SUBMISSION-CHECKLIST.md"
printf 'my note\n' > "$HK/storegate/scripts/my-note.txt"
OUT="$(run --tool copilot-repo --repo "$APPR")"; RC=$?
[ "$RC" -eq 0 ] && grep -q "^Install verified\." <<<"$OUT" && [ -x "$HK/launchtower-guard.sh" ] && [ ! -e "$HK/storegate-guard.sh" ] \
  && [ -f "$HK/launchtower/.launchtower-owned-files.json" ] && [ ! -e "$HK/storegate/.storegate-owned-files.json" ] \
  && [ ! -e "$HK/storegate/data" ] && [ ! -e "$HK/storegate/scripts/validate-privacy-manifest.py" ] \
  && grep -q 'my own edit' "$HK/storegate/docs/PRE-SUBMISSION-CHECKLIST.md" && [ "$(cat "$HK/storegate/scripts/my-note.txt")" = 'my note' ] \
  && python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); e=d["hooks"]["preToolUse"]; sys.exit(0 if len(e)==1 and e[0]["bash"]=="bash ./.github/hooks/launchtower-guard.sh" else 1)' "$HK/app-store-compliance.json" \
  && ok "copilot-repo replaces an old-name install, removes owned old payload files and keeps the ones the person changed" \
  || { bad "copilot-repo replaces an old-name install (rc=$RC)"; echo "$OUT" | tail -10; }
run --tool copilot-repo --repo "$APPR" uninstall >/dev/null
[ ! -e "$HK/launchtower-guard.sh" ] && [ ! -e "$HK/launchtower" ] && [ -f "$HK/storegate/scripts/my-note.txt" ] \
  && ok "copilot-repo uninstall after the migration leaves the person's own files" || bad "copilot-repo uninstall after the migration leaves the person's own files"
# an old payload without a readable manifest is never deleted
fresh; APPR="$WORK/migrate2-apprepo$RANDOM"; mkdir -p "$APPR"
run --tool copilot-repo --repo "$APPR" >/dev/null
HK="$APPR/.github/hooks"
mv "$HK/launchtower-guard.sh" "$HK/storegate-guard.sh"; mv "$HK/launchtower" "$HK/storegate"; rm -f "$HK/storegate/.launchtower-owned-files.json"
sed -i.orig 's#launchtower-guard\.sh#storegate-guard.sh#g' "$HK/app-store-compliance.json"; rm -f "$HK/app-store-compliance.json.orig"
OUT="$(run --tool copilot-repo --repo "$APPR")"; RC=$?
[ "$RC" -eq 0 ] && [ -f "$HK/storegate/scripts/validate-privacy-manifest.py" ] && grep -q 'ownership manifest is missing or invalid' <<<"$OUT" && [ -x "$HK/launchtower-guard.sh" ] \
  && ok "copilot-repo keeps an old payload folder whose manifest is missing and says so" || bad "copilot-repo keeps an old payload folder whose manifest is missing (rc=$RC)"

echo "install-harness-test: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
