#!/usr/bin/env bash
# App Store Compliance Guard. Native and cross-platform (Flutter, RN/Expo, Ionic/Capacitor).
# Standalone or PreToolUse Bash hook on a submit command. See docs/CROSS-PLATFORM-FRAMEWORKS.md.
# @event: PreToolUse
# @matcher: Bash
set -uo pipefail

HOOK_LOG="${HOME:-}/.claude/hooks/hook-log.sh"
# shellcheck disable=SC1090
[ -f "$HOOK_LOG" ] && source "$HOOK_LOG" 2>/dev/null || true
log_err() { if type hlog_error >/dev/null 2>&1; then hlog_error "app-store-compliance-guard" "$@"; else echo "app-store-compliance-guard: $*" >&2; fi; }

CRIT=0; HIGH=0; MED=0; ANY_IOS=0; ANY_MAC=0; ANY_AND=0; ANY_NATIVE=0; ANY_RN=0; ANY_WEB=0; ANY_NEEDS_NATIVE=0; NATIVE_HINT=""; UNCHECKED=""; EXPO_READ=0; CHECKS_INCOMPLETE=""
# grep on a pipe, read to the end. 0 when a line matches. Every yes or no question about piped text goes through here.
# With pipefail, a grep that stops at its first match (-q, and GNU grep writing to /dev/null) closes the pipe, the
# writer dies of SIGPIPE, and a match is read as no match: a long command passed the submit check that way.
# A here-string is no way out. bash 3.2 keeps it in a temp file, and where none can be made it also reads as no match.
sees() { local n; n="$(grep -c "$@")"; }
# Repository guards use their own payload. Global guards may use the shared
# skill only when its ownership registry names this exact installed guard.
resolve_helper() {
  local name="$1" candidate guard_dir guard_path guard_alias shared
  guard_dir="$(cd "$(dirname "$0")" 2>/dev/null && pwd -P)" || return 1
  guard_path="$guard_dir/$(basename "$0")"
  guard_alias="$(cd "$(dirname "$0")" 2>/dev/null && pwd -L)/$(basename "$0")"
  # ../../scripts here belongs to the application, not Launch Tower. Never borrow it
  # or a global install to cover up an incomplete repository hook installation.
  case "$guard_dir" in
    */.github/hooks) candidate="$guard_dir/launchtower/scripts/$name" ;;
    */agent-os/hooks) candidate="$guard_dir/../../scripts/$name" ;;
    */.claude/hooks) candidate="$guard_dir/../skills/app-store-compliance/scripts/$name" ;;
    *) candidate="" ;;
  esac
  if [ -n "$candidate" ]; then
    [ -f "$candidate" ] && { printf '%s\n' "$candidate"; return 0; }
    return 1
  fi
  for shared in "$guard_dir/../skills/app-store-compliance" "${HOME:-}/.agents/skills/app-store-compliance"; do
    if [ -f "$shared/.guards" ] && [ -f "$shared/scripts/$name" ] && \
      awk -F '\t' -v path="$guard_path" -v alias="$guard_alias" 'NF == 2 && ($2 == path || $2 == alias) { found=1 } END { exit !found }' "$shared/.guards"; then
      printf '%s\n' "$shared/scripts/$name"; return 0
    fi
  done
  return 1
}
mark_incomplete() { CHECKS_INCOMPLETE="${CHECKS_INCOMPLETE:+$CHECKS_INCOMPLETE; }$1"; }
FILELIST=""; SCAN_TMP=""
REPORT=""; REPORT_DEGRADED=0
cleanup() {
  local b="${FL_BASE:-$FILELIST}" s
  if [ -n "$b" ]; then
    for s in "" .apple .android; do rm -f "$b$s" "$b$s.blob" "$b$s.code" "$b$s.impl" 2>/dev/null; done
    rm -f "$b.manifest" "$b.list" 2>/dev/null; rm -rf "$b.pp" 2>/dev/null
  fi
  [ -n "$REPORT" ] && rm -f "$REPORT" 2>/dev/null
  [ -n "$SCAN_TMP" ] && rm -rf "$SCAN_TMP" 2>/dev/null; true
}
trap cleanup EXIT

# ----- resolve mode and project dir -----
DIR=""
STDIN_JSON=""
CMD=""
STANDALONE_TARGET=""
ARTIFACT_ANDROID_SDK=""
if [ "$#" -ge 1 ] && [ -d "$1" ]; then
  DIR="$1"                                   # standalone with explicit path
  shift
  # Options come in any order after the path. An unknown, repeated or valueless one stops the run before
  # anything is scanned, so a typo never yields a report that silently ignored what was asked.
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --platform)
        [ -z "$STANDALONE_TARGET" ] || { echo "app-store-compliance-guard: --platform was given twice. Nothing was scanned." >&2; exit 1; }
        case "${2:-}" in
          ios|android|macos) STANDALONE_TARGET="$2" ;;
          *) echo "Select ios, android or macos for --platform." >&2; exit 1 ;;
        esac
        shift 2 ;;
      --android-artifact-sdk)
        if [ -n "$ARTIFACT_ANDROID_SDK" ] || ! [[ "${2:-}" =~ ^[1-9][0-9]{0,2}$ ]]; then
          echo "Use --android-artifact-sdk with an Android standalone release audit and an integer API level." >&2
          exit 1
        fi
        ARTIFACT_ANDROID_SDK="$2"; shift 2 ;;
      *)
        echo "app-store-compliance-guard: unknown argument '$1'. Use <project dir> [--platform ios|android|macos] [--android-artifact-sdk N]. Nothing was scanned." >&2
        exit 1 ;;
    esac
  done
  if [ -n "$ARTIFACT_ANDROID_SDK" ] && [ "$STANDALONE_TARGET" != android ]; then
    echo "Use --android-artifact-sdk with an Android standalone release audit and an integer API level." >&2
    exit 1
  fi
elif [ "$#" -ge 1 ] && [ -z "$1" ]; then
  echo "app-store-compliance-guard: the project path is empty. Nothing was scanned." >&2; exit 1
elif [ "$#" -ge 1 ] && [ ! -d "$1" ]; then
  # An explicit path that is not a directory is a typo. Say so and exit 1, a path that was not read is never a pass.
  echo "app-store-compliance-guard: $1 is not a directory. Nothing was scanned." >&2; exit 1
elif [ ! -t 0 ]; then
  STDIN_JSON="$(cat 2>/dev/null || true)"    # hook mode, payload on stdin
  # An empty hook payload has no command to judge; falling back to scanning the working directory can take minutes.
  [ -z "$STDIN_JSON" ] && exit 0
fi
# Cursor beforeShellExecution reads a permission object on stdout, prose there is a schema error (cursor.com/docs/hooks).
IS_CURSOR=0; CURSOR_SENT=0; CURSOR_FD=0; CURSOR_IDS=""
printf '%s' "$STDIN_JSON" | tr -d '\n\r' | sees -E '"hook_event_name"[[:space:]]*:[[:space:]]*"beforeShellExecution"' && IS_CURSOR=1
cursor_reply() {  # $1 exit code about to be returned. Prints the permission JSON once, on the real stdout
  [ "$IS_CURSOR" -eq 1 ] && [ "$CURSOR_SENT" -eq 0 ] || return 0
  CURSOR_SENT=1
  if [ "$1" -eq 2 ]; then
    local why="with ${CRIT:-0} critical rejection risk(s)"
    [ "${CRIT:-0}" -eq 0 ] && why="because the scan did not finish"
    printf '{"permission":"deny","user_message":"App Store Compliance Guard blocked this submit %s.","agent_message":"Blocked by app-store-compliance-guard %s. Findings or incomplete coverage. %s Fix the findings or restore required checks using the report on stderr, then rerun."}\n' "$why" "$why" "${CURSOR_IDS:-none listed.}"
  else
    printf '{"permission":"allow"}\n'
  fi
}

# Read .tool_input.command as JSON (issue #610). The best installed parser decides. jq, else python3,
# else a backslash-aware regex. A payload the chosen parser rejects yields no command, so the guard stays silent.
tool_ok() { command -v "$1" >/dev/null 2>&1 && "$@" >/dev/null 2>&1; }   # present AND able to run
payload_command() {
  local out
  if tool_ok jq -n true; then
    out="$(printf '%s' "$STDIN_JSON" | jq -rs 'if length != 1 then empty else .[0] | if type != "object" then empty else (.tool_name? // .toolName? // (if (.tool_info.command_line? | type) == "string" then "shell" else "Bash" end)) as $t | if (($t | type) != "string") or ((["Bash","PowerShell","bash","powershell","run_shell_command","shell","Execute","launch-process","execute_bash","execute_cmd","runInTerminal","run_in_terminal","run_terminal_command","run_terminal_cmd","monitor","execute_pwsh"] | any(. == $t)) | not) then empty else ((.tool_input.command? | strings) // (.toolInput.command? | strings) // (.toolArgs? | if type == "string" then (try fromjson catch null) else . end | if type == "object" then (.command? | strings) else empty end) // (.tool_info.command_line? | strings) // (.command? | strings) // empty) end end end' 2>/dev/null)" && { printf '%s' "$out"; return 0; }
  fi
  if tool_ok python3 -c pass; then
    out="$(printf '%s' "$STDIN_JSON" | python3 -c '
import json, sys
try:
    d = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
except Exception:
    sys.exit(4)
c = None
SHELLS = ("Bash", "PowerShell", "bash", "powershell", "run_shell_command", "shell", "Execute", "launch-process", "execute_bash", "execute_cmd", "runInTerminal", "run_in_terminal", "run_terminal_command", "run_terminal_cmd", "monitor", "execute_pwsh")
info = d.get("tool_info") if isinstance(d, dict) else None
default = "shell" if isinstance(info, dict) and isinstance(info.get("command_line"), str) else "Bash"
t = d.get("tool_name", d.get("toolName", default)) if isinstance(d, dict) else None
if isinstance(d, dict) and isinstance(t, str) and t in SHELLS:
    ti = d.get("tool_input")
    if not isinstance(ti, dict) and isinstance(d.get("toolInput"), dict):
        ti = d["toolInput"]
    if not isinstance(ti, dict) and isinstance(info, dict) and isinstance(info.get("command_line"), str):
        ti = {"command": info["command_line"]}
    ta = d.get("toolArgs")
    if isinstance(ta, str):
        try:
            ta = json.loads(ta)
        except Exception:
            ta = None
    if isinstance(ti, dict) and isinstance(ti.get("command"), str):
        c = ti["command"]
    elif isinstance(ta, dict) and isinstance(ta.get("command"), str):
        c = ta["command"]
    elif isinstance(d.get("command"), str):
        c = d["command"]
sys.stdout.buffer.write((c or "").encode("utf-8"))' 2>/dev/null)"; rc=$?
    [ "$rc" -eq 0 ] && { printf '%s' "$out"; return 0; }
    [ "$rc" -eq 4 ] && return 0
  fi
  # No working tool. Prefer the command inside tool_input, then a Copilot toolArgs JSON string, then the first command key.
  local body ta tn
  # A named tool that is not a shell stays quiet here too, the same list jq and python3 use.
  tn="$(printf '%s' "$STDIN_JSON" | tr -d '\n\r' | grep -oE '"(tool_name|toolName)"[[:space:]]*:[[:space:]]*"[^"]*"' | head -1 | sed -E 's/.*:[[:space:]]*"//; s/"$//')"
  if [ -n "$tn" ] && [ "$(printf '%s' "$STDIN_JSON" | grep -oE '"(tool_name|toolName)"[[:space:]]*:' | wc -l | tr -d ' ')" -eq 1 ]; then
    case "$tn" in Bash|PowerShell|bash|powershell|run_shell_command|shell|Execute|launch-process|execute_bash|execute_cmd|runInTerminal|run_in_terminal|run_terminal_command|run_terminal_cmd|monitor|execute_pwsh) ;; *) return 0 ;; esac
  fi
  body="$(printf '%s' "$STDIN_JSON" | tr -d '\n\r' | grep -oE '"tool_input"[[:space:]]*:[[:space:]]*\{([^{}]|\{[^{}]*\})*"command"[[:space:]]*:[[:space:]]*"([^"\\]|\\.)*"' | head -1)"
  if [ -z "$body" ]; then
    ta="$(printf '%s' "$STDIN_JSON" | tr -d '\n\r' | grep -oE '"toolArgs"[[:space:]]*:[[:space:]]*"([^"\\]|\\.)*"' | head -1 | sed -E 's/^"toolArgs"[[:space:]]*:[[:space:]]*"//; s/"$//')"
    [ -n "$ta" ] && body="$(printf '%s' "$ta" | json_unescape | tr -d '\n\r' | grep -oE '"command"[[:space:]]*:[[:space:]]*"([^"\\]|\\.)*"' | head -1)"
  fi
  [ -z "$body" ] && body="$(printf '%s' "$STDIN_JSON" | tr -d '\n\r' | grep -oE '"command"[[:space:]]*:[[:space:]]*"([^"\\]|\\.)*"' | head -1)"
  [ -z "$body" ] && body="$(printf '%s' "$STDIN_JSON" | tr -d '\n\r' | grep -oE '"command_line"[[:space:]]*:[[:space:]]*"([^"\\]|\\.)*"' | head -1 | sed 's/"command_line"/"command"/')"
  [ -z "$body" ] && return 0
  printf '%s' "$body" | sed -E 's/.*"command"[[:space:]]*:[[:space:]]*"//; s/"$//' | json_unescape
}
# Decodes JSON string escapes on stdin (newline, tab, quote, ASCII \u), for the no-tools tier.
json_unescape() {
  awk 'BEGIN { hx="0123456789abcdef" }
      { n=split($0, part, /\\/); o=part[1]; lit=0
        for (i=2; i<=n; i++) { p=part[i]
          if (lit) { o=o p; lit=0; continue }
          if (p=="") { o=o "\\"; lit=1; continue }
          d=substr(p,1,1); rest=substr(p,2)
          if (d=="n") o=o "\n" rest; else if (d=="t") o=o "\t" rest; else if (d=="r") o=o "\r" rest
          else if (d=="\"") o=o "\"" rest; else if (d=="/") o=o "/" rest
          else if (d=="f") o=o sprintf("%c", 12) rest; else if (d=="b") o=o sprintf("%c", 8) rest
          else if (d=="u" && length(p)>=5) { h=tolower(substr(p,2,4)); v=0; ok=1
            for (j=1;j<=4;j++) { q=index(hx,substr(h,j,1)); if (q==0) {ok=0; break}; v=v*16+q-1 }
            if (ok && v>0 && v<128) o=o sprintf("%c", v) substr(p,6); else o=o "\\" p }
          else o=o "\\" p }
        printf "%s", o }'
}

# The working folder another harness reports in the payload (Codex, Gemini CLI, Cursor, Copilot CLI send cwd).
payload_cwd() {
  if tool_ok jq -n true; then
    printf '%s' "$STDIN_JSON" | jq -rs 'if length == 1 and (.[0] | type) == "object" then .[0] | ((.cwd? | strings) // (.tool_info.cwd? | strings) // (.working_dir? | strings) // (.tool_input.cwd? | strings) // (.workspace_roots[0]? | strings) // empty) else empty end' 2>/dev/null
    return 0
  fi
  if tool_ok python3 -c pass; then
    printf '%s' "$STDIN_JSON" | python3 -c '
import json, sys
try:
    d = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
except Exception:
    sys.exit(0)
c = None
if isinstance(d, dict):
    ti, info, roots = d.get("tool_input"), d.get("tool_info"), d.get("workspace_roots")
    for v in (d.get("cwd"), info.get("cwd") if isinstance(info, dict) else None, d.get("working_dir"),
              ti.get("cwd") if isinstance(ti, dict) else None, roots[0] if isinstance(roots, list) and roots else None):
        if isinstance(v, str) and v:
            c = v
            break
sys.stdout.write(c or "")' 2>/dev/null
  fi
}

if [ -n "$STDIN_JSON" ]; then
  # Only a shell tool call (Bash, run_shell_command, Grok run_terminal_command, and kin) carries a shell command. The jq and python3 tiers check the top-level tool_name.
  # The no-tools tier cannot tell a top-level key from a nested one, so it scans rather than skips.
  CMD="$(payload_command 2>/dev/null | tr -d '\000')"
  # Fold a backslash-newline continuation (odd trailing backslashes) into one space. Bare newlines stay,
  # and grep matches per line, so a trigger split across two commands is never invented.
  CMD="$(printf '%s' "$CMD" | tr -d '\r' | awk '
    { l=$0; if (cont) { sub(/^[ \t]*/, "", l); cont=0 }
      n=length(l); k=0; while (k<n && substr(l,n-k,1)=="\\") k++
      if (k%2==1) { acc=acc substr(l,1,n-1) " "; cont=1 } else { printf "%s%s\n", acc, l; acc="" } }
    END { if (cont) printf "%s\n", acc }' 2>/dev/null)"
  [ -z "$CMD" ] && exit 0
  # A commit, tag, note, or gh PR or issue message is text. Its quoted -m, --body, or --title value is blanked,
  # Only inside that git or gh segment, never a later command's, and never when the segment holds any substitution.
  IFS= read -r -d '' INERT_AWK <<'INERT'
BEGIN { sq=sprintf("%c", 39); dq="\""; bt=sprintf("%c", 96) }
function msgflag(w) { return w ~ /^(-[A-Za-z]*m|--message|-b|--body|-t|--title)$/ }
function blank(s,   o, i, n, c, w, prev, j, body) {
  o=""; w=""; prev=""; i=1; n=length(s)
  while (i <= n) { c=substr(s, i, 1)
    if (c == " " || c == "\t") { if (w != "") { prev=w; w="" }; o=o c; i++; continue }
    if (c == "\\") { o=o substr(s, i, 2); w=w substr(s, i, 2); i+=2; continue }
    if (c == sq || c == dq) {
      j=i+1; while (j <= n && substr(s, j, 1) != c) { if (c == dq && substr(s, j, 1) == "\\") j++; j++ }
      body=substr(s, i+1, j-i-1)
      if (j <= n && ((w == "" && msgflag(prev)) || (w ~ /=$/ && msgflag(substr(w, 1, length(w)-1)))) && (c == sq || (index(body, "$") == 0 && index(body, bt) == 0))) {
        o=o c c; w=w c c; i=j+1; continue }
      o=o substr(s, i, j-i+1); w=w substr(s, i, j-i+1); i=j+1; continue }
    o=o c; w=w c; i++ }
  return o }
function seg(s,   t) {
  if (index(s, "$(") || index(s, bt) || index(s, "<(") || index(s, ">(") || index(s, "=(")) return s
  t=s; sub(/^[ \t({!]+/, "", t)
  while (t ~ /^[A-Za-z_][A-Za-z0-9_]*=[^ \t]*[ \t]+/) sub(/^[A-Za-z_][A-Za-z0-9_]*=[^ \t]*[ \t]+/, "", t)
  if (t ~ /^git([ \t]+-C[ \t]+[^ \t]+)?[ \t]+(commit|tag|notes)([ \t]|$)/ || t ~ /^gh[ \t]+(pr|issue)[ \t]+(create|comment|edit)([ \t]|$)/) return blank(s)
  return s }
{ l=$0; n=length(l); cur=""; out=""; q=""; i=1
  while (i <= n) { c=substr(l, i, 1)
    if (q != "") { if (c == "\\" && q == dq) { cur=cur substr(l, i, 2); i+=2; continue }; if (c == q) q=""; cur=cur c; i++; continue }
    if (c == "\\") { cur=cur substr(l, i, 2); i+=2; continue }
    if (c == sq || c == dq) { q=c; cur=cur c; i++; continue }
    if (c == ";" || c == "|" || c == "&") { out=out seg(cur) c; cur=""; i++; continue }
    cur=cur c; i++ }
  raw[NR]=l; msk[NR]=out seg(cur); if (q != "") open=1 }
END { for (k=1; k<=NR; k++) print (open ? raw[k] : msk[k]) }
INERT
  # Match raw with quotes and letter escapes stripped. Only a single simple line led by an inert text command
  # (echo, grep, cat) has quoted spans blanked, and a heredoc body is blanked unless an interpreter consumes it.
  # Without a temp file bash 3.2 cannot read the program above, and the command is then matched as it stands.
  CMD_MATCH="$( { [ -n "${INERT_AWK:-}" ] && printf '%s\n' "$CMD" | awk "$INERT_AWK" 2>/dev/null || printf '%s' "$CMD"; } | awk 'BEGIN { sq=sprintf("%c", 39); dq="\""; bt=sprintf("%c", 96); hd=0 }
    { l=$0
      if (hd) { t=l; sub(/^\t+/, "", t); if (t == hd_end) { hd=0 } else if (!hd_keep) { l="" } ; print l; next }
      if (match(l, /<<-?[ \t]*[\047"]?[A-Za-z_][A-Za-z0-9_]*[\047"]?/) && substr(l, RSTART+2, 1) != "<") {
        tag=substr(l, RSTART, RLENGTH); sub(/^<<-?[ \t]*/, "", tag); gsub(/[\047"]/, "", tag); hd=1; hd_end=tag
        hd_keep = (l ~ /(^|[^A-Za-z0-9_\/-])((ba|z|da|k)?sh|eval|ssh|sudo|su|xargs|python[0-9.]*|node|ruby|perl|docker|kubectl|source)([^A-Za-z0-9_-]|$)/) }
      f=l; sub(/^[ \t]*/, "", f)
      while (f ~ /^[A-Za-z_][A-Za-z0-9_]*=[^ \t]*[ \t]+/) sub(/^[A-Za-z_][A-Za-z0-9_]*=[^ \t]*[ \t]+/, "", f)
      split(f, w, /[ \t]+/); c=w[1]
      simple = (index(l, "$(") == 0 && index(l, bt) == 0 && l !~ /[|;&<>]/)
      if (simple && c ~ /^(echo|printf|grep|egrep|fgrep|cat|head|tail|wc|sort|uniq|tee)$/) {
        gsub(sq "[^" sq "]*" sq, sq sq, l); gsub(dq "[^" dq "]*" dq, dq dq, l); sub(/(^|[ \t])#.*$/, "", l) }
      else { gsub(sq, "", l); gsub(dq, "", l) }
      print l }' 2>/dev/null | sed -E 's/\\([A-Za-z0-9])/\1/g')"
  # Only act on submission style commands. Otherwise stay silent.
  # Installing a package named like a submit tool (npm install bundletool) is not a submit.
  CMD_MATCH="$(printf '%s' "$CMD_MATCH" | sed -E 's/(npm|pnpm|yarn|bun|brew|pip3?|gem|cargo)[[:space:]]+(install|add|i|uninstall|remove)([[:space:]][^;&|$`]*)?//g')"
  # A Debug publish is a local build, never a store upload.
  CMD_MATCH="$(printf '%s' "$CMD_MATCH" | sed -E 's/dotnet[[:space:]]+publish[^;&|]*(-c|--configuration)[[:space:]=]+[Dd]ebug[^;&|]*//g')"
  # A debug build never reaches a store.
  CMD_MATCH="$(printf '%s' "$CMD_MATCH" | sed -E 's/flutter[[:space:]]+build[[:space:]]+[a-z]+([^;&|]*[[:space:]])?--debug([[:space:]][^;&|]*)?//g')"
  # fastlane global options sit before the action or lane (fastlane --env production deliver). Drop them.
  fl_norm() { printf '%s' "$1" | sed -E ':a
s/(fastlane)[[:space:]]+--env([[:space:]]+|=)[^-[:space:];&|][^[:space:];&|]*/\1/
ta
s/(fastlane)[[:space:]]+--?[A-Za-z][A-Za-z0-9_-]*/\1/
ta'; }
  CMD_MATCH="$(fl_norm "$CMD_MATCH")"
  SUBMIT_RE='fastlane[[:space:]]+(run[[:space:]]+)?(deliver|pilot|supply|submit|appstore|testflight|upload_to_app_store|upload_to_testflight|upload_to_play_store)([^A-Za-z0-9_]|$)|eas(-cli(@[^[:space:]]+)?)?([[:space:]]+--?[A-Za-z][A-Za-z0-9-]*([=[:space:]][^-[:space:]][^[:space:]]*)?)*[[:space:]]+(submit|build)|xcrun[[:space:]]+(altool|notarytool)|transporter|gradlew?([[:space:]]+-[^[:space:]]+)*[[:space:]]+(:?[A-Za-z0-9_-]+:)*(bundle|assemble)([[:space:]]|$)|gradlew?[^&|;]*(bundle[A-Za-z0-9]*Release|assemble[A-Za-z0-9]*Release|publishToPlay|publish[A-Za-z]*(Bundle|Apk|Apps)|promote[A-Za-z]*Artifact)|bundletool|xcodebuild[^&|;]*archive|flutter[[:space:]]+build[[:space:]]+(ipa|appbundle|apk|ios)|(npx[[:space:]]+)?(expo[[:space:]]+(run:ios|run:android|submit|upload:(ios|android)|build:(ios|android))|cap[[:space:]]+(sync|build|run|copy|open)|react-native[[:space:]]+run-(ios|android))|ionic[[:space:]]+capacitor[[:space:]]+(build|run)|cordova[[:space:]]+build([[:space:]]+--release)?|(^|[^A-Za-z0-9_])unity(-editor|\.exe)?[[:space:]][^;&|]*-buildtarget[[:space:]]+(ios|android)|dotnet[[:space:]]+publish[^;&|]*(-f|--framework)[[:space:]=]+net[0-9.]+-(ios|android)|tauri[[:space:]]+(ios|android)[[:space:]]+build|helm-asc[^;&|]*([[:space:]]builds?[[:space:]]+upload|--submit|[[:space:]]submissions?[[:space:]]+(create|submit)|[[:space:]]review-submissions?)|(^|[[:space:]/])asc[[:space:]]+(publish|builds?[[:space:]]+upload|submissions?[[:space:]]+(create|submit)|review-submissions?)|app-store-connect[[:space:]]+publish'
  UPLOAD_ACTION_RE='(^|[^A-Za-z0-9_])(upload_to_app_store|upload_to_testflight|upload_to_play_store|deliver|pilot|supply|appstore|testflight)([^A-Za-z0-9_]|$)'
  # A custom fastlane lane submits when a word in its name says so, when its Fastfile block calls an
  # upload action, or when the lane is a variable the guard cannot read (scanned, never assumed safe).
  fastlane_lane_submits() {
    local lane ff
    lane="$(printf '%s' "$1" | sed -nE 's/.*(^|[^A-Za-z0-9_.\/-])fastlane[[:space:]]+((ios|android|mac)[[:space:]]+)?([$`]|[A-Za-z_][A-Za-z0-9_]*).*/\4/p' | head -1)"
    [ -z "$lane" ] && return 1
    case "$lane" in '$'*|'`'*) return 0 ;; esac
    case "$lane" in *[!A-Za-z0-9_]*) return 1 ;; esac
    printf '%s' "$lane" | tr '_' '\n' | sees -ixE 'release|beta|ship|internal|deploy|production|prod|publish|submit|upload|appstore|playstore|testflight|distribute' && return 0
    while IFS= read -r ff; do
      [ -f "$ff" ] || continue
      awk -v n="$lane" '$0 ~ "lane[[:space:]]+:" n "([^A-Za-z0-9_]|$)" { on=1; next } on && /^[[:space:]]*(private_)?lane[[:space:]]+:/ { on=0 } on' "$ff" 2>/dev/null \
        | sees -E "$UPLOAD_ACTION_RE" && return 0
    done <<FASTFILES
$(find "$DIR" -maxdepth 3 -name Fastfile -not -path '*/node_modules/*' -not -path '*/.github/hooks/launchtower/*' -not -path '*/.github/hooks/storegate/*' 2>/dev/null | head -5)
FASTFILES
    return 1
  }
  submits() { set -- "$(fl_norm "$1")"; printf '%s' "$1" | sees -iE "$SUBMIT_RE" || printf '%s' "$1" | sees -E 'gradlew?[[:space:]]+\$' || fastlane_lane_submits "$1"; }
  # 0 when the segment cannot pass submits, judged without starting a process, so thousands of plain lines stay cheap.
  # The same SUBMIT_RE decides. Anything naming fastlane or a gradle variable goes to submits itself.
  plain_seg() {
    local rc
    case "$1" in *fastlane*|*gradle*'$'*) return 1 ;; esac
    shopt -s nocasematch; [[ "$1" =~ $SUBMIT_RE ]]; rc=$?; shopt -u nocasematch
    [ "$rc" -eq 1 ]   # 2 is a regex this bash cannot read, never a "no"
  }
  # What a package script or a make target runs, one level deep, so a wrapped submit is still seen.
  runner_body() {  # $1 one command segment
    local name esc sub pj seg w prev mf targets mfiles
    local opts='([[:space:]]+--?[A-Za-z][A-Za-z-]*([=[:space:]][^-[:space:]][^[:space:]]*)?)*'
    local pre='.*(^|[^A-Za-z0-9_./-])'
    name="$(printf '%s' "$1" | sed -nE "s/${pre}(npm|pnpm|bun)${opts}[[:space:]]+run(-script)?${opts}[[:space:]]+([A-Za-z0-9:_.][A-Za-z0-9:_.-]*).*/\8/p" | head -1)"
    [ -z "$name" ] && name="$(printf '%s' "$1" | sed -nE "s/${pre}yarn[[:space:]]+workspace[[:space:]]+[^[:space:]]+[[:space:]]+(run[[:space:]]+)?([A-Za-z0-9:_.-]+).*/\3/p" | head -1)"
    [ -z "$name" ] && name="$(printf '%s' "$1" | sed -nE "s/${pre}yarn[[:space:]]+workspaces[[:space:]]+foreach${opts}[[:space:]]+(run[[:space:]]+)?([A-Za-z0-9:_.-]+).*/\5/p" | head -1)"
    [ -z "$name" ] && name="$(printf '%s' "$1" | sed -nE "s/${pre}(turbo|lerna)${opts}[[:space:]]+run[[:space:]]+([A-Za-z0-9:_.-]+).*/\5/p" | head -1)"
    [ -z "$name" ] && name="$(printf '%s' "$1" | sed -nE "s/${pre}nx${opts}[[:space:]]+run(-many)?[[:space:]]+([A-Za-z0-9_.@\/-]+:)?([A-Za-z0-9_.][A-Za-z0-9_.-]*).*/\6/p" | head -1)"
    [ -z "$name" ] && name="$(printf '%s' "$1" | sed -nE "s/${pre}nx${opts}[[:space:]]+(run-many|affected)([[:space:]]+[^[:space:]]+)*[[:space:]]+(-t|--targets?)[=[:space:]]+([A-Za-z0-9_.-]+).*/\7/p" | head -1)"
    [ -z "$name" ] && name="$(printf '%s' "$1" | sed -nE "s/${pre}(pnpm|bun|turbo)${opts}[[:space:]]+([A-Za-z0-9:_.-]+).*/\5/p" | head -1)"
    [ -z "$name" ] && name="$(printf '%s' "$1" | sed -nE "s/${pre}nx${opts}[[:space:]]+([A-Za-z0-9:_.-]+).*/\4/p" | head -1)"
    case "$name" in run|run-many|affected|exec|install|i|add|x|dlx) name="" ;; esac
    [ -z "$name" ] && name="$(printf '%s' "$1" | sed -nE "s/${pre}yarn${opts}[[:space:]]+(run[[:space:]]+)?([A-Za-z0-9:_.-]+).*/\5/p" | head -1)"
    if [ -n "$name" ]; then
      local sel sub all files pick s2 base f d pat scoped one
      esc="$(printf '%s' "$name" | sed 's/\./\\./g')"
      # The package the runner names, or the folder it runs in. Unknown or none named means every package is read.
      local rseg="$1"
      sel="$(printf '%s\n' "$rseg" | grep -oE '(yarn[[:space:]]+workspace|(^|[[:space:]])(--filter|-F|--workspace|-w|--scope))[=[:space:]]+[^[:space:]]+' | sed -E 's/.*[=[:space:]]//')"
      [ -z "$sel" ] && sel="$(printf '%s' "$rseg" | sed -nE 's/.*nx[^;&|]*[[:space:]]run[[:space:]]+([A-Za-z0-9_.@\/-]+):.*/\1/p' | head -1)"
      sub="$(printf '%s' "$rseg" | sed -nE 's/.*[[:space:]](--dir|--prefix|--cwd|-C)[=[:space:]]+([^[:space:]]+).*/\2/p' | head -1)"
      case "$sub" in /*|*..*) sub="" ;; esac
      all=0; printf '%s' "$rseg" | sees -E '(^|[^A-Za-z0-9_./-])(turbo|lerna)[[:space:]]|(^|[^A-Za-z0-9_./-])nx[[:space:]]|[[:space:]](-r|--recursive|-ws|--workspaces|foreach)([[:space:]=]|$)' && all=1
      files="$(find "$DIR" -maxdepth 6 \( -type d \( -path '*/.github/hooks/launchtower' -o -path '*/.github/hooks/storegate' -o -name node_modules -o -name .git -o -name Pods -o -name build \) -prune \) -o \( -name package.json -o -name project.json \) -print 2>/dev/null | head -200)"
      if [ -n "$sub" ] && [ -f "$DIR/$sub/package.json" ]; then pick="$DIR/$sub/package.json"
      elif [ -n "$sel" ]; then
        pick=""
        while IFS= read -r s2; do
          [ -n "$s2" ] || continue
          # an exclusion such as '!@acme/docs' selects every other package, so every package is read
          case "$s2" in '!'*) pick="$files"; break ;; esac
          s2="${s2#./}"; s2="${s2#!}"; s2="${s2#^}"; s2="${s2#...}"; s2="${s2%...}"; s2="${s2#\{}"; s2="${s2%\}}"; s2="${s2%/}"; base="${s2##*/}"
          # bash 3.2 misreads a case pattern inside $( ), so the scope test sits out here.
          scoped=0; pat="(@[^/\"]+/)?$base"
          case "$s2" in @*/*) scoped=1; pat="$s2" ;; esac
          one="$(printf '%s\n' "$files" | while IFS= read -r f; do
            [ -n "$f" ] || continue; d="$(dirname "$f")"
            if [ "$scoped" -eq 0 ] && { [ "${d##*/}" = "$base" ] || [ "${d%/$s2}" != "$d" ]; }; then echo "$f"; continue; fi
            tr -d '\n' < "$f" 2>/dev/null | sees -E "\"name\"[[:space:]]*:[[:space:]]*\"$pat\"" && echo "$f"
          done)"
          if [ -z "$one" ]; then pick="$files"; break; fi
          pick="$pick
$one"
        done <<SELS
$sel
SELS
      elif [ "$all" -eq 1 ]; then pick="$files"
      else pick="$DIR/package.json"; fi
      pick="$(printf '%s\n%s' "$DIR/package.json" "$pick" | awk 'NF && !seen[$0]++')"
      printf '%s\n' "$pick" | while IFS= read -r pj; do
        [ -f "$pj" ] || continue
        tr -d '\n' < "$pj" 2>/dev/null | grep -oE "\"$esc\"[[:space:]]*:[[:space:]]*(\"([^\"\\\\]|\\\\.)*\"|\{([^{}]|\{([^{}]|\{[^{}]*\})*\})*)"
      done
    fi
    seg="$(printf '%s' "$1" | sed -nE 's/.*(^|[^A-Za-z0-9_.\/-])make[[:space:]]+([^;&|]*).*/\2/p' | head -1)"
    if [ -n "$seg" ]; then
      targets=""; mfiles="Makefile makefile GNUmakefile"; prev=""
      set -f
      for w in $seg; do
        if [ "$prev" = "-f" ]; then case "$w" in /*|*..*) ;; *) mfiles="$mfiles $w" ;; esac
        else case "$w" in -*|*=*) ;; *[!A-Za-z0-9_.-]*) ;; *) targets="$targets $w" ;; esac
        fi
        prev="$w"
      done
      for w in $targets; do
        for mf in $mfiles; do
          [ -f "$DIR/$mf" ] && awk -v t="$w" 'index($0, t ":") == 1 { on=1; next } on && /^[^\t#]/ { on=0 } on' "$DIR/$mf" 2>/dev/null
        done
      done
      set +f
    fi
  }
  wrapper_body() {  # every runner and make segment, so a later web build never masks an earlier submit
    local sg named='(^|[^A-Za-z0-9_./-])(npm|pnpm|bun|yarn|turbo|lerna|nx|make)[[:space:]]'
    runner_body "$CMD_MATCH"
    printf '%s\n' "$CMD_MATCH" | tr ';&|$()`' '\n\n\n\n\n\n\n' | while IFS= read -r sg; do
      [[ "$sg" =~ $named ]] && runner_body "$sg"   # every pattern in runner_body needs one of these words
    done
  }
  # Cheap exit for the everyday command. Nothing below runs unless a submit tool or a wrapper is named.
  if ! printf '%s' "$CMD_MATCH" | sees -iE "$SUBMIT_RE" \
    && ! printf '%s' "$CMD_MATCH" | sees -E '(^|[^A-Za-z0-9_./-])(fastlane|npm|pnpm|bun|yarn|make|turbo|nx|lerna)[[:space:]]|gradlew?[[:space:]]+\$'; then
    exit 0
  fi
  DIR="${CLAUDE_PROJECT_DIR:-}"
  if [ -z "$DIR" ]; then
    PCWD="$(payload_cwd 2>/dev/null)"
    if [ -n "$PCWD" ] && [ -d "$PCWD" ]; then DIR="$PCWD"
    elif [ -n "${GEMINI_PROJECT_DIR:-}" ] && [ -d "${GEMINI_PROJECT_DIR}" ]; then DIR="$GEMINI_PROJECT_DIR"
    elif [ -n "${AUGMENT_PROJECT_DIR:-}" ] && [ -d "${AUGMENT_PROJECT_DIR}" ]; then DIR="$AUGMENT_PROJECT_DIR"
    else DIR="$PWD"; fi
  fi
  # A leading "cd <dir> &&" scopes the scan to that app (an EAS monorepo submits from apps/<app>).
  # The target must resolve inside the project root, otherwise the root is scanned as before.
  FIRST="$(printf '%s' "$CMD" | head -1)"
  CD_COUNT="$(printf '%s' "$CMD" | grep -oE '(^|[;&|(][[:space:]]*)(cd|pushd|popd|source|\.)[[:space:]]' | wc -l | tr -d ' ')"
  if [ "$CD_COUNT" -eq 1 ] && printf '%s' "$FIRST" | sees -E '^[[:space:]]*cd[[:space:]]+[^&|;]+(&&|;)'; then
    TARGET="$(printf '%s' "$FIRST" | sed -E 's/^[[:space:]]*cd[[:space:]]+//; s/[[:space:]]*(&&|;).*$//; s/^"(.*)"$/\1/; s/^'"'"'(.*)'"'"'$/\1/')"
    TARGET="${TARGET//\$\{CLAUDE_PROJECT_DIR\}/$DIR}"; TARGET="${TARGET//\$CLAUDE_PROJECT_DIR/$DIR}"
    case "$TARGET" in /*) ;; '~'*) TARGET="${HOME:-}${TARGET#\~}" ;; *) TARGET="$DIR/$TARGET" ;; esac
    if [ -d "$TARGET" ]; then
      REAL_T="$(cd "$TARGET" 2>/dev/null && pwd -P)"; REAL_R="$(cd "$DIR" 2>/dev/null && pwd -P)"
      case "$REAL_T/" in "$REAL_R"/*) DIR="$REAL_T" ;; esac
    fi
  fi
  if ! submits "$CMD_MATCH"; then
    WRAPPED="$(wrapper_body | tr -d "\"'\\\\")"
    { [ -n "$WRAPPED" ] && submits "$WRAPPED"; } || exit 0
  fi
fi

# See docs/CROSS-PLATFORM-FRAMEWORKS.md: an Android-only command beats a committed ios/
# folder for the Apple-only checks below (standalone mode has no CMD, unaffected).
CMD_TARGET_ANDROID_ONLY=0
# An Android token must be the gradle task, the platform flag or the build verb itself, never a word inside another argument.
W_END='([[:space:]]|$)'
AND_TARGET_RE="(^|[[:space:]])flutter[[:space:]]+build[[:space:]]+(apk|appbundle)$W_END|(^|[[:space:]/])gradlew?([[:space:]]+[^[:space:]]+)*[[:space:]]+:?([A-Za-z0-9_.-]+:)*(assembleRelease|bundleRelease)$W_END|(^|[[:space:]])(run-android|run:android)$W_END|(^|[[:space:]])(-p|--platform)([[:space:]]+|=)android$W_END|capacitor[[:space:]]+android$W_END|(^|[[:space:]])-buildtarget[[:space:]]+android$W_END|(^|[[:space:]=])net[0-9.]+-android$W_END|tauri[[:space:]]+android$W_END"
# An Apple upload in a segment means that segment is never Android, whatever words its arguments carry.
IOS_TARGET_RE='\bios\b|\bipa\b|xcodebuild|altool|notarytool|transporter|fastlane[[:space:]]+(run[[:space:]]+)?(deliver|pilot|appstore|testflight|upload_to_app_store|upload_to_testflight)([^A-Za-z0-9_]|$)'
if [ -n "$CMD" ]; then
  # Each submitting segment is classified on its own. Android only means every submit in the command is Android.
  SEG_SUBMITS=0; SEG_ALL_AND=1
  # Beside an Android submit only a known harmless command keeps it Android only. Anything else may upload to Apple.
  SAFE_WORDS='(cd|pushd|popd|echo|printf|export|unset|set|true|false|:|test|sleep|ls|pwd|mkdir|rm|cp|mv|cat|touch|tee|grep|head|tail|wc|date|clear)'
  SAFE_SEG_RE="^$SAFE_WORDS\$"; SAFE_LINE_RE="^[ $(printf '\t')({!]*$SAFE_WORDS([ $(printf '\t')]|\$)"
  SUBST=0; printf '%s' "$CMD" | sees -E '\$\(|`|<\(|>\(|=\(' && SUBST=1
  while IFS= read -r SEG; do
    # One submit and one segment that is not Android settle it, nothing later changes the answer.
    [ "$SEG_ALL_AND" -eq 0 ] && [ "$SEG_SUBMITS" -gt 0 ] && break
    if plain_seg "$SEG"; then
      [ "$SEG_ALL_AND" -eq 0 ] && continue
      [ "$SUBST" -eq 0 ] && [[ "$SEG" =~ $SAFE_LINE_RE ]] && continue
    fi
    W1="$(printf '%s' "$SEG" | awk '{ sub(/^[ \t({!]+/, ""); while (match($0, /^[A-Za-z_][A-Za-z0-9_]*=[^ \t]*[ \t]+/)) $0 = substr($0, RLENGTH + 1); print $1 }')"
    [ -n "$W1" ] || continue
    if ! submits "$SEG"; then
      { [ "$SUBST" -eq 0 ] && printf '%s' "$W1" | sees -E "$SAFE_SEG_RE"; } || SEG_ALL_AND=0
      continue
    fi
    SEG_SUBMITS=$((SEG_SUBMITS+1))
    SEGN="$(fl_norm "$SEG")"
    { printf '%s' "$SEGN" | sees -iE "$AND_TARGET_RE" && ! printf '%s' "$SEGN" | sees -iE "$IOS_TARGET_RE"; } || SEG_ALL_AND=0
  done <<SEGS
$(printf '%s\n' "$CMD_MATCH" | tr ';&|' '\n\n\n')
SEGS
  if printf '%s' "$CMD" | sees -iE "$IOS_TARGET_RE"; then
    :   # an Apple word anywhere in the command keeps the Apple checks, as on main
  elif [ "$SEG_SUBMITS" -gt 0 ]; then
    [ "$SEG_ALL_AND" -eq 1 ] && CMD_TARGET_ANDROID_ONLY=1
  # A wrapped submit (npm run, make) names no tool in the command itself, so the whole command decides, as before.
  elif printf '%s' "$CMD" | sees -iE "$AND_TARGET_RE" && ! printf '%s' "$CMD" | sees -iE "$IOS_TARGET_RE"; then
    CMD_TARGET_ANDROID_ONLY=1
  fi
  # Each command in the line is read twice, quoted text kept and quoted text blanked, # comments dropped. A submit is found
  # in the kept text, its Android word only in the blanked text, and anything that is neither a submit nor harmless keeps Apple.
  if [ "$CMD_TARGET_ANDROID_ONLY" -eq 1 ]; then
    NQ_SEP="$(printf '\037')"
    CMD_PAIRS="$(printf '%s' "$CMD" | awk -v sq="'" -v sep="$NQ_SEP" '{ k=""; b=""; n=length($0); i=1
      while (i <= n) { c=substr($0, i, 1)
        if (c == "#" && (i == 1 || substr($0, i-1, 1) ~ /[ \t]/)) break
        if (c == sq || c == "\"") { j=i+1; while (j <= n && substr($0, j, 1) != c) { if (c == "\"" && substr($0, j, 1) == "\\") j++; j++ }
          k=k substr($0, i+1, j-i-1); b=b " "; i=j+1; continue }
        if (c == ";" || c == "&" || c == "|" || c == "(" || c == ")") { print k sep b; k=""; b=""; i++; continue }
        k=k c; b=b c; i++ }
      print k sep b }')"
    NQ_SUB=0; NQ_AND=1; NQ_WRAP=0; NQ_WRAP_AND=1
    while IFS="$NQ_SEP" read -r NQK NQB; do
      # Only the flag for this kind of submit is read below, so the loop ends once it is 0.
      if [ "$SEG_SUBMITS" -gt 0 ]; then [ "$NQ_AND" -eq 0 ] && break; else [ "$NQ_WRAP_AND" -eq 0 ] && break; fi
      [[ "$NQK" =~ $SAFE_LINE_RE ]] && plain_seg "$NQK" && continue
      NQW="$(printf '%s' "$NQK" | awk '{ sub(/^[ \t({!]+/, ""); while (match($0, /^[A-Za-z_][A-Za-z0-9_]*=[^ \t]*[ \t]+/)) $0 = substr($0, RLENGTH + 1); print $1 }')"
      [ -n "$NQW" ] || continue
      if submits "$NQK"; then
        NQ_SUB=$((NQ_SUB+1))
        printf '%s' "$NQB" | sees -iE "$AND_TARGET_RE" || NQ_AND=0
        # the outer arguments of bash -c, sh -c or eval never reach the quoted command, so they name no target
        printf '%s' "$NQB" | sees -E '(^|[[:space:]/])(bash|sh|zsh|dash|ksh|fish|eval)([[:space:]]|$)' && NQ_AND=0
        # a submit seen only inside quotes runs in another program (python -c, ruby -e), which never passes it the outer arguments
        submits "$NQB" || NQ_AND=0
      elif ! printf '%s' "$NQW" | sees -E "$SAFE_SEG_RE"; then
        NQ_AND=0; NQ_WRAP=$((NQ_WRAP+1))
        printf '%s' "$NQB" | sees -iE "$AND_TARGET_RE" || NQ_WRAP_AND=0
      fi
    done <<NQSEGS
$CMD_PAIRS
NQSEGS
    if [ "$SEG_SUBMITS" -gt 0 ]; then
      [ "$NQ_SUB" -gt 0 ] && [ "$NQ_AND" -eq 1 ] || CMD_TARGET_ANDROID_ONLY=0
    else
      # A wrapped submit is Android only when every command that is not harmless names Android itself, never an echo beside it.
      [ "$NQ_WRAP" -gt 0 ] && [ "$NQ_WRAP_AND" -eq 1 ] || CMD_TARGET_ANDROID_ONLY=0
    fi
  fi
fi
# Android only also needs the 1.0.0 rule, so the Apple checks are never off where 1.0.0 ran them.
if [ "$CMD_TARGET_ANDROID_ONLY" -eq 1 ] && ! { printf '%s' "$CMD" | sees -iE 'build[[:space:]]+(apk|appbundle)\b|assembleRelease|bundleRelease|run-android|run:android|--platform[[:space:]]+android\b|capacitor[[:space:]]+android\b|-buildtarget[[:space:]]+android|net[0-9.]+-android|tauri[[:space:]]+android\b' \
  && ! printf '%s' "$CMD" | sees -iE '\bios\b|\bipa\b|xcodebuild|altool|notarytool'; }; then
  CMD_TARGET_ANDROID_ONLY=0
fi
CMD_TARGET_IOS_ONLY=0
if [ -n "$CMD" ] && printf '%s' "$CMD" | sees -iE '(-p|--platform)[[:space:]=]+ios([^A-Za-z]|$)' \
  && ! printf '%s' "$CMD" | sees -iE 'android|(-p|--platform)[[:space:]=]+all'; then
  CMD_TARGET_IOS_ONLY=1
fi

[ -z "$DIR" ] && DIR="$PWD"
[ -d "$DIR" ] || { log_err "project dir not found. $DIR"; cursor_reply 2; exit 2; }
[ -L "${DIR%/}" ] && DIR="$(cd "$DIR" 2>/dev/null && pwd -P)"   # find never descends a symlinked start point (issue #612)

# A home folder or the filesystem root holds many unrelated things, this playbook included. A verdict there means nothing.
REAL_DIR="$(cd "$DIR" 2>/dev/null && pwd -P)"
if [ "$REAL_DIR" = / ] || { [ -n "${HOME:-}" ] && [ "$REAL_DIR" = "$(cd "$HOME" 2>/dev/null && pwd -P)" ]; }; then
  NOTE="NOT CHECKED. $DIR is a home or root folder, not an app folder, so nothing was scanned. Point the guard at the folder that holds your Xcode project or your Android app."
  if [ -n "$STDIN_JSON" ]; then echo "app-store-compliance-guard. $NOTE" >&2; cursor_reply 2; exit 2; fi
  echo "$NOTE"; exit 1
fi

# Every text file once, into one blob, so a hundred grep_has calls read one file instead of every file
# each (issue #612). The empty pattern keeps every line, -I drops binaries as before, the end marker proves a complete write.
BLOB_END="~~ascg~blob~end~$$~${RANDOM}~~"
uncommented_lines() {  # every text line of the file list, minus whole-line // comments (a line with */ or an interpolation stays)
  grep -Ev "$SRC_EXT_RE" "$FILELIST" | tr '\n' '\0' | xargs -0 grep -EIh -e '' 2>/dev/null
  grep -E "$SRC_EXT_RE" "$FILELIST" | tr '\n' '\0' | xargs -0 grep -EIh -e '' 2>/dev/null \
    | awk '!/^[ \t]*\/\// || /\*\/|\\\(|\$\{/'
}
SRC_EXT_RE='\.(swift|m|mm|h|kt|kts|java|js|jsx|ts|tsx|dart|cs|rs)$'
build_blob() {
  BLOB_OK=0
  : > "$FILELIST.blob" 2>/dev/null || return 0
  [ -s "$FILELIST" ] || { BLOB_OK=1; return 0; }
  uncommented_lines >> "$FILELIST.blob" 2>/dev/null
  printf '\n%s\n' "$BLOB_END" >> "$FILELIST.blob" 2>/dev/null
  [ "$(tail -n 1 "$FILELIST.blob" 2>/dev/null)" = "$BLOB_END" ] && BLOB_OK=1
}
grep_has() {  # 0 if regex found in any source file. Per-line regex, so the blob answers the same as a per-file grep
  [ -s "$FILELIST" ] || return 1
  if [ "${BLOB_OK:-0}" -eq 1 ]; then grep -Eqs -e "$1" "$FILELIST.blob" 2>/dev/null; return; fi
  local out
  out="$(tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIls -e "$1" 2>/dev/null | head -1)"
  [ -n "$out" ]
}

manifest_has() {  # 0 if regex found in any AndroidManifest.xml in the source list
  [ -s "$FILELIST" ] || return 1
  local out
  out="$(grep '/AndroidManifest\.xml$' "$FILELIST" | tr '\n' '\0' | xargs -0 grep -EIls -e "$1" 2>/dev/null | head -1)"
  [ -n "$out" ]
}

# Read concrete declarations. A removal marker never grants a permission, and
# declarations in another manifest still need a merged-release check.
android_permission_rows() {
  python3 - "$FILELIST" "$DIR" <<'PY'
import sys
from pathlib import Path
import re
from xml.parsers import expat

filelist, root = map(Path, sys.argv[1:])
android_name = 'http://schemas.android.com/apk/res/android name'
tools_node = 'http://schemas.android.com/tools node'
PERMS = ('uses-permission', 'uses-permission-sdk-23')
for line in filelist.read_text().splitlines():
    path = Path(line)
    # A Cordova or Ionic config.xml adds manifest entries through <config-file> and <edit-config>.
    cordova = path.name == 'config.xml'
    if path.name != 'AndroidManifest.xml' and not cordova:
        continue
    parents = []
    parser = expat.ParserCreate(namespace_separator=' ')

    def start(name, attrs):
        local = name.rsplit(' ', 1)[-1]
        if cordova:
            placed = any(p in ('config-file', 'edit-config') for p in parents)
        else:
            placed = parents == ['manifest']
        if (placed and local in PERMS and android_name in attrs
                and attrs.get(tools_node) not in ('remove', 'removeAll')):
            print(f'{attrs[android_name]}\t{path.relative_to(root)}:{parser.CurrentLineNumber}')
        parents.append(local)

    parser.StartElementHandler = start
    parser.EndElementHandler = lambda _: parents.pop()
    try:
        with path.open('rb') as manifest:
            parser.ParseFile(manifest)
    except expat.ExpatError:
        if not cordova:
            raise
        # A config.xml that never declares the android prefix is still read, comments removed, never skipped.
        text = re.sub(r'<!--.*?-->', lambda m: '\n' * m.group(0).count('\n'), path.read_text(errors='replace'), flags=re.S)
        for m in re.finditer(r'<uses-permission(?:-sdk-23)?\b[^>]*>', text):
            tag = m.group(0)
            if re.search(r'tools:node\s*=\s*["\'](remove|removeAll)["\']', tag):
                continue
            n = re.search(r'android:name\s*=\s*["\']([^"\']+)["\']', tag)
            if n:
                print(f'{n.group(1)}\t{path.relative_to(root)}:{text.count(chr(10), 0, m.start()) + 1}')
PY
}

android_permission_location() {
  if [ "$ANDROID_PERMISSIONS_PARSED" -eq 1 ]; then
    PERMISSION_PATTERN="^($1)$" awk -F '\t' '!found && $1 ~ ENVIRON["PERMISSION_PATTERN"] { print $2; found=1 }' \
      <<< "$ANDROID_PERMISSION_ROWS"
  else
    # Preserve the conservative manifest signal when the XML cannot be read.
    hit_file manifest "$1"
  fi
}

# Where a purpose string can live. Info.plist and its strings, build settings, XcodeGen, Expo config.
CONFIG_FILES_RE='(\.plist|\.pbxproj|\.xcproj|\.xcconfig|\.ya?ml|/project\.json|/config\.xml|/Project\.swift|/Tuist/.*\.swift|\.csproj|/app\.json|/app\.config\.[cm]?[jt]s)$'
config_has() {  # 0 if regex found in a config file, never in Swift or Kotlin source or a comment there
  [ -s "$FILELIST" ] || return 1
  local out
  out="$(grep -E "$CONFIG_FILES_RE" "$FILELIST" | tr '\n' '\0' | xargs -0 grep -EIls -e "$1" 2>/dev/null | head -1)"
  [ -n "$out" ]
}

# A purpose string is a value, not a word (issue A1). Each config file is read by its own format: a plist through
# plistlib (XML or binary), build settings and xcconfig with their comments removed, JSON as JSON, and YAML, Swift,
# JavaScript and XML with their comments removed. A key counts only when it is there with a non-empty value, so a key
# in a comment, INFOPLIST_KEY_X = "" or <string></string> is not a declaration. InfoPlist.strings never declares one.
# The same reader checks the cross-platform packages in data/guard-purpose-strings.json (issue A4). Rows:
#   K <key>                    declared with a value       E <key> <file:line>         present but empty
#   T read|unreadable          the package table           M <capability> <package> <keys> <file:line> <page>
purpose_table() {  # the package table that ships beside the guard's own scripts, or nothing
  local h
  h="$(resolve_helper validate-privacy-manifest.py 2>/dev/null)" || return 1
  h="$(dirname "$h")/../data/guard-purpose-strings.json"
  [ -f "$h" ] && printf '%s\n' "$h"
}
purpose_rows() {  # $1 native, or expo followed by the app config files
  local mode="$1"; shift
  CONFIG_FILES_RE="$CONFIG_FILES_RE" PURPOSE_TABLE="$(purpose_table || true)" python3 - "$mode" "$FILELIST" "$DIR" "$@" <<'PURPOSEPY'
import json
import os
import plistlib
import re
import sys
from pathlib import Path

mode, filelist, root = sys.argv[1:4]
root = Path(root)
CONFIG_RE = re.compile(os.environ.get('CONFIG_FILES_RE', r'$^'))
CAND = re.compile(r'(NS[A-Za-z0-9]*UsageDescription|ITSAppUsesNonExemptEncryption|[a-z][A-Za-z0-9]*Permission[A-Za-z0-9]*)')
KEY_RE = re.compile(r'(?<![A-Za-z0-9_])(?:INFOPLIST_KEY_)?(' + CAND.pattern + r')(?![A-Za-z0-9_])')
EMPTY_RE = re.compile(r'(""|\'\'|``|<string>\s*</string>|<string\s*/>|\.string\(\s*""\s*\)|(null|nil|undefined|~)(?![A-Za-z0-9_]))')
SHUT_STRING = re.compile(r'\s*(<string>\s*</string>|<string\s*/>)')
declared, empties = set(), []


def rel(path):
    try:
        return str(Path(path).relative_to(root))
    except ValueError:
        return str(path)


def line_of(text, index):
    return text.count('\n', 0, max(index, 0)) + 1


def note(key, filled, path, line):
    if not CAND.fullmatch(key):
        return
    if filled:
        declared.add(key)
    else:
        empties.append((key, f'{rel(path)}:{line}'))


def has_value(key, value):
    if value is None:
        return False
    if isinstance(value, bool):
        # An Expo plugin option set to false adds no purpose string. A plist boolean is a value.
        return value or 'Permission' not in key
    if isinstance(value, str):
        return value.strip() != ''
    if isinstance(value, (list, dict, bytes)):
        return len(value) > 0
    return True


def strip_c(text, quotes):
    """Drops // and /* */ comments outside strings, keeping every newline so line numbers hold."""
    out, i, n, q = [], 0, len(text), None
    while i < n:
        c = text[i]
        if q:
            out.append(c)
            if c == '\\' and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == q or (c == '\n' and q != '`'):
                q = None
            i += 1
            continue
        if c in quotes:
            q = c
        elif text.startswith('//', i):
            j = text.find('\n', i)
            i = n if j < 0 else j
            continue
        elif text.startswith('/*', i):
            j = text.find('*/', i + 2)
            j = n if j < 0 else j + 2
            out.append('\n' * text.count('\n', i, j))
            i = j
            continue
        out.append(c)
        i += 1
    return ''.join(out)


def strip_yaml(text):
    lines = []
    for line in text.split('\n'):
        q, cut = None, None
        for idx, ch in enumerate(line):
            if q:
                if ch == q:
                    q = None
                continue
            if ch in '"\'' and (idx == 0 or line[idx - 1] in ' \t:[{,-'):
                q = ch
            elif ch == '#' and (idx == 0 or line[idx - 1] in ' \t'):
                cut = idx
                break
        lines.append(line if cut is None else line[:cut])
    return '\n'.join(lines)


def strip_xml(text):
    return re.sub(r'<!--.*?-->', lambda m: '\n' * m.group(0).count('\n'), text, flags=re.S)


def indent(line):
    return len(line) - len(line.lstrip(' \t'))


def block_follows(text, start, end):
    """A YAML key with nothing after the colon holds a value only when an indented line follows."""
    line_start = text.rfind('\n', 0, start) + 1
    own = indent(text[line_start:text.find('\n', start) if text.find('\n', start) >= 0 else len(text)])
    pos = text.find('\n', end)
    while pos >= 0:
        nxt = text.find('\n', pos + 1)
        line = text[pos + 1: nxt if nxt >= 0 else len(text)]
        if line.strip():
            return indent(line) > own
        pos = nxt
    return False


def lenient(path, text, kind):
    """Formats read as text: the key counts unless an empty literal is its value."""
    for m in KEY_RE.finditer(text):
        j = m.end()
        if j < len(text) and text[j] in '"\'':
            j += 1
        rest = text[j:j + 2000]
        s = rest.lstrip(' \t')
        filled = True
        if s.startswith('</key>'):
            filled = not SHUT_STRING.match(s[6:])
        else:
            sep = re.match(r'(=>|:|=)', s)
            if sep:
                after = s[sep.end():]
                if kind == 'yaml':
                    first = after.split('\n', 1)[0].strip()
                    filled = block_follows(text, m.start(), j) if first == '' else not EMPTY_RE.match(first)
                else:
                    filled = not EMPTY_RE.match(after.lstrip())
            elif text[max(0, m.start() - 2):m.start()] in ('="', "='"):
                # An attribute value, such as the target of a Cordova <edit-config>: the element's body is the value.
                gt = s.find('>')
                if gt >= 0:
                    filled = s[gt - 1:gt] != '/' and not SHUT_STRING.match(s[gt + 1:])
        note(m.group(1), filled, path, line_of(text, m.start()))


def read_plist(path, raw):
    try:
        data = plistlib.loads(raw)
    except Exception:
        lenient(path, strip_xml(raw.decode('utf-8', 'replace')), 'xml')
        return
    if not isinstance(data, dict):
        return
    text = raw.decode('utf-8', 'replace')
    for key, value in data.items():
        if isinstance(key, str):
            note(key, has_value(key, value), path, line_of(text, text.find(f'<key>{key}</key>')))


PBX_RE = re.compile(r'(?<![A-Za-z0-9_])"?(?:INFOPLIST_KEY_)?([A-Za-z_][A-Za-z0-9_]*)(?:\[[^\]\n]*\])?"?[ \t]*=[ \t]*("(?:[^"\\\n]|\\.)*"|[^;\s]+)[ \t]*;')


def read_pbx(path, text):
    text = strip_c(text, '"')
    for m in PBX_RE.finditer(text):
        value = m.group(2)
        if value.startswith('"'):
            value = value[1:-1].replace('\\"', '"').strip().strip('"')
        note(m.group(1), value.strip() != '', path, line_of(text, m.start()))


XCPROJ_RE = re.compile(r'"(?:INFOPLIST_KEY_)?([A-Za-z_][A-Za-z0-9_]*)(?:\[[^\]\n]*\])?"[ \t]*:[ \t]*"((?:[^"\\\n]|\\.)*)"')


def read_xcproj(path, text):
    # Xcode 27's JSON project file. It has trailing commas, so it is read by line like the older notation.
    for m in XCPROJ_RE.finditer(strip_c(text, '"')):
        note(m.group(1), m.group(2).replace('\\"', '"').strip().strip('"') != '', path, line_of(text, m.start()))


def read_xcconfig(path, text):
    for number, line in enumerate(text.split('\n'), 1):
        line = line.split('//', 1)[0]
        m = re.match(r'\s*(?:INFOPLIST_KEY_)?([A-Za-z_][A-Za-z0-9_]*)(?:\[[^\]]*\])*\s*=\s*(.*)$', line)
        if m:
            value = m.group(2).strip().strip('"').strip("'").strip()
            note(m.group(1), value != '', path, number)


def read_json(path, text):
    try:
        data = json.loads(text.lstrip('﻿'))
    except Exception:
        lenient(path, strip_c(text, '"\''), 'js')
        return

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if isinstance(key, str):
                    note(key, has_value(key, value), path, line_of(text, text.find(f'"{key}"')))
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(data)


def read_config(path):
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return
    name = path.lower()
    if name.endswith('.plist'):
        read_plist(path, raw)
        return
    text = raw.decode('utf-8', 'replace')
    if name.endswith('.pbxproj'):
        read_pbx(path, text)
    elif name.endswith('.xcproj'):
        read_xcproj(path, text)
    elif name.endswith('.xcconfig'):
        read_xcconfig(path, text)
    elif name.endswith('.json'):
        read_json(path, text)
    elif name.endswith(('.yml', '.yaml')):
        lenient(path, strip_yaml(text), 'yaml')
    elif name.endswith('.swift'):
        lenient(path, strip_c(text, '"'), 'swift')
    elif name.endswith(('.xml', '.csproj')):
        lenient(path, strip_xml(text), 'xml')
    else:
        lenient(path, strip_c(text, '"\'`'), 'js')


listed = []
try:
    listed = [line for line in Path(filelist).read_text().splitlines() if line]
except OSError:
    pass
configs = sys.argv[4:] if mode == 'expo' else [p for p in listed if CONFIG_RE.search(p)]
for path in configs:
    read_config(path)
for key in sorted(declared):
    print(f'K\t{key}')
for key, where in empties:
    if key.startswith('NS'):
        print(f'E\t{key}\t{where}')

# The package table: a package the app depends on, whose page asks for a purpose string the config does not give.
table_path = os.environ.get('PURPOSE_TABLE', '')
if not table_path:
    sys.exit(0)
try:
    table = json.loads(Path(table_path).read_text(encoding='utf-8'))
except Exception:
    print('T\tunreadable')
    sys.exit(0)
print('T\tread')


def npm_deps():
    path = root / 'package.json'
    try:
        text = path.read_text(encoding='utf-8')
        deps = json.loads(text.lstrip('﻿')).get('dependencies') or {}
    except Exception:
        return {}
    return {name: f'package.json:{line_of(text, text.find(chr(34) + name + chr(34)))}' for name in deps if isinstance(name, str)}


def pub_deps():
    path = root / 'pubspec.yaml'
    try:
        lines = path.read_text(encoding='utf-8').split('\n')
    except Exception:
        return {}
    found, inside, base = {}, False, None
    for number, line in enumerate(lines, 1):
        bare = line.split('#', 1)[0].rstrip()
        if not bare:
            continue
        if not line[0].isspace():
            inside = re.match(r'dependencies\s*:', line) is not None
            base = None
            continue
        if inside:
            depth = indent(bare)
            if base is None:
                base = depth
            m = re.match(r'\s*([A-Za-z0-9_]+)\s*:', bare)
            if m and depth == base:
                found[m.group(1)] = f'pubspec.yaml:{number}'
    return found


code_cache = {}


def code_text(ecosystem):
    if ecosystem not in code_cache:
        exts = ('.dart',) if ecosystem == 'pub' else ('.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs')
        quotes = '"\'' if ecosystem == 'pub' else '"\'`'
        parts = []
        for path in listed:
            if path.endswith(exts):
                try:
                    parts.append(strip_c(Path(path).read_text(encoding='utf-8', errors='replace'), quotes))
                except OSError:
                    pass
        code_cache[ecosystem] = '\n'.join(parts)
    return code_cache[ecosystem]


checked = set(table.get('checked_capabilities') or [])
options = {}
for entry in table.get('packages') or []:
    for need in entry.get('requires') or []:
        options.setdefault(need.get('capability'), set()).update(need.get('expo_options') or [])


def satisfied(need):
    if any(key in declared for key in need.get('keys') or []):
        return True
    if mode == 'expo':
        # The plugin options of any package for the same capability count, so a renamed option such as
        # cameraPermissionText is still read as the camera purpose string it is.
        return any(d.startswith(o) for o in options.get(need.get('capability'), ()) for d in declared)
    return False


deps = {'npm': npm_deps(), 'pub': pub_deps() if mode == 'native' else {}}
for entry in table.get('packages') or []:
    if entry.get('status') != 'verified':
        continue
    where = deps.get(entry.get('ecosystem'), {}).get(entry.get('package'))
    if not where:
        continue
    for need in entry.get('requires') or []:
        if need.get('capability') not in checked:
            continue
        if need.get('page_says') == 'conditional':
            trigger = need.get('trigger')
            if not trigger or not re.search(trigger, code_text(entry['ecosystem']), re.M):
                continue
        if satisfied(need):
            continue
        print('\t'.join(('M', need['capability'], entry['package'], ' or '.join(need['keys']), where, entry.get('source_url', ''))))
PURPOSEPY
}
PURPOSE_SCOPE=""; PURPOSE_ROWS=""; PURPOSE_OK=0
purpose_load() {  # reads the config of the current scope once
  [ -n "$PURPOSE_SCOPE" ] && [ "$PURPOSE_SCOPE" = "$FILELIST" ] && return 0
  PURPOSE_SCOPE="$FILELIST"; PURPOSE_ROWS=""; PURPOSE_OK=0
  tool_ok python3 -c pass || return 0
  PURPOSE_ROWS="$(purpose_rows native 2>/dev/null)" && PURPOSE_OK=1
}
config_declares() {  # $1 key ERE, $2 "blob" to fall back to the whole source as before. 0 when a config gives it a value
  purpose_load
  if [ "$PURPOSE_OK" -eq 1 ]; then
    printf '%s\n' "$PURPOSE_ROWS" | awk -F '\t' -v re="^($1)$" '$1 == "K" && $2 ~ re { found=1 } END { exit !found }'
    return
  fi
  # Without Python the keys are matched as text, as before, so an empty or commented-out key may count. Say so.
  if { [ "${2:-}" = blob ] && grep_has "$1"; } || { [ "${2:-}" != blob ] && config_has "$1"; }; then
    case "$CHECKS_INCOMPLETE" in
      *"matched as text"*) ;;
      *) mark_incomplete "purpose strings and the encryption key were matched as text without Python 3, so an empty or commented-out key may have counted as declared" ;;
    esac
    return 0
  fi
  return 1
}
REPORTED_CAPS=""
cap_label() { case "$1" in photos) printf 'photo library' ;; *) printf '%s' "$1" ;; esac; }
package_purpose_findings() {  # $1 rows, $2 severity for camera and location, $3 native|expo
  # One finding per capability and purpose string: two packages that need the same key report it once, and a capability
  # the native checks already reported is not repeated.
  local kind cap pkg keys loc src sev label done_caps=" $REPORTED_CAPS " seen=" " now=""
  while IFS=$'\t' read -r kind cap pkg keys loc src; do
    [ "$kind" = M ] || continue
    case "$done_caps" in *" $cap "*) continue ;; esac
    case "$seen" in *" $cap:$keys "*) continue ;; esac
    seen="$seen$cap:$keys "; now="$now $cap"
    case "$cap" in camera|location) sev="$2" ;; *) sev=high ;; esac
    label="$(cap_label "$cap")"
    if [ "$3" = expo ]; then
      case "$cap" in
        camera) finding "$sev" "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Camera module in the Expo app with no camera purpose string in the app config ($pkg)" "Set ios.infoPlist.NSCameraUsageDescription, or the plugin cameraPermission option, to a specific reason. The generic plugin default is a common 5.1.1 rejection. $pkg's own page asks for it: $src" path "$loc" ;;
        location) finding "$sev" "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Location module in the Expo app with no location purpose string in the app config ($pkg)" "Set ios.infoPlist.NSLocationWhenInUseUsageDescription, or the plugin locationWhenInUsePermission option, to a specific reason. $pkg's own page asks for it: $src" path "$loc" ;;
        *) finding "$sev" "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Module needing the $label in the Expo app with no $label purpose string in the app config ($pkg)" "Set $keys under ios.infoPlist, or the plugin's own option, to a specific reason. $pkg's own page asks for it: $src" path "$loc" ;;
      esac
    else
      finding "$sev" "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "$pkg needs a $label purpose string ($keys) and the app declares none" "Add $keys to Info.plist with a specific reason. $pkg's own page asks for it: $src" path "$loc"
    fi
  done <<< "$1"
  REPORTED_CAPS="$REPORTED_CAPS$now"
}

# Comments dropped line by line, with no string state, so a misread quote can never hide a later line.
# Only the implementation buffer is stripped. Triggers read every line raw, as in 1.0.0, so no comment rule can hide a call.
STRIP_AWK='BEGIN { sq=sprintf("%c", 39) }
    function opener(s, m,   i) { for (i=2; i<length(s); i++) if (substr(s, i, 2) == m && substr(s, i-1, 1) ~ /[ \t;{},)]/) return i; return 0 }
    { l=$0; if (index(l, "/") == 0 && index(l, "*") == 0) { print l; next }
      t=l; sub(/^[ \t]+/, "", t)
      if (substr(t, 1, 2) == "//") { print ""; next }
      if (substr(t, 1, 2) == "*/") { print substr(t, 3); next }
      if (t == "*" || substr(t, 1, 2) == "* " || substr(t, 1, 2) == "*\t") { print ""; next }
      if (substr(t, 1, 2) == "/*") { r=t; sub(/[ \t]+$/, "", r); j=index(substr(r, 3), "*/")
        if (j == 0 || j + 3 == length(r)) { print ""; next } }
      if (tc) {
        while (index(l, "/*") && (o=opener(l, "/*")) > 0 && (c=index(substr(l, o+2), "*/")) > 0) { pre=substr(l, 1, o-1); if (pre !~ /#"/) gsub(/\\./, "", pre); gsub(/(^|[=(,:&|!?{};+*%<>~^-]|return)[ \t]*\/[^\/]+\//, " ", pre); p2=pre
          nq=gsub(/[\"`]/, "", pre); ns=gsub(sq, "", p2); if (nq % 2 || ns % 2) break; l=substr(l, 1, o-1) " ; " substr(l, o+c+3) }
        if (index(l, "//") && (o=opener(l, "//")) > 0 && substr(l, o+2) !~ /<\/|\/>/) { pre=substr(l, 1, o-1); if (pre !~ /#"/) gsub(/\\./, "", pre); gsub(/(^|[=(,:&|!?{};+*%<>~^-]|return)[ \t]*\/[^\/]+\//, " ", pre); p2=pre; nq=gsub(/[\"`]/, "", pre); ns=gsub(sq, "", p2); if (nq % 2 == 0 && ns % 2 == 0) l=substr(l, 1, o-1) } }
      print l }'
build_code() {  # .code is the trigger buffer, .impl the buffer an implementation must appear in (no config or translation text)
  CODE_OK=0
  : > "$FILELIST.code" 2>/dev/null || return 0
  : > "$FILELIST.impl" 2>/dev/null || return 0
  { grep -E "$SRC_EXT_RE" "$FILELIST" | tr '\n' '\0' | xargs -0 awk -v tc=1 "$STRIP_AWK" 2>/dev/null
    grep -E '\.html$' "$FILELIST" | tr '\n' '\0' | xargs -0 awk 'function flush(   k) { if (nh) { for (k=1; k<=nh; k++) print hr[k]; nh=0 } }
      FNR == 1 { flush(); hc=0 } { l=$0; o=""
        while (l != "") { if (hc) { p=index(l, "-->"); if (p == 0) { l=""; break }; l=substr(l, p+3); hc=0; continue }
          p=index(l, "<!--"); if (p == 0) { o=o l; break }
          pre=substr(l, 1, p-1); if (o pre !~ /(^[ \t]*|>[ \t]*)$/) { o=o substr(l, 1, p+3); l=substr(l, p+4); continue }
          o=o pre; l=substr(l, p+4); hc=1 }
        if (hc) { nh++; ho[nh]=o; hr[nh]=$0; next }
        if (nh) { for (k=1; k<=nh; k++) print ho[k]; nh=0 }
        print o } END { flush() }' 2>/dev/null
    printf '\n%s\n' "$BLOB_END"; } >> "$FILELIST.impl" 2>/dev/null
  { uncommented_lines
    printf '\n%s\n' "$BLOB_END"; } >> "$FILELIST.code" 2>/dev/null
  [ "$(tail -n 1 "$FILELIST.code" 2>/dev/null)" = "$BLOB_END" ] && [ "$(tail -n 1 "$FILELIST.impl" 2>/dev/null)" = "$BLOB_END" ] && CODE_OK=1
}
code_has() {  # grep_has over every file read raw, as in 1.0.0. Falls back to grep_has without a buffer
  [ -s "$FILELIST" ] || return 1
  [ -n "${CODE_STATE:-}" ] || { build_code; CODE_STATE=1; }
  if [ "${CODE_OK:-0}" -eq 1 ]; then grep -Eqs -e "$1" "$FILELIST.code" 2>/dev/null; return; fi
  grep_has "$1"
}
impl_has() {  # comment-stripped source and HTML only. a .strings, plist or json mention never proves an implementation
  [ -s "$FILELIST" ] || return 1
  [ -n "${CODE_STATE:-}" ] || { build_code; CODE_STATE=1; }
  if [ "${CODE_OK:-0}" -eq 1 ]; then grep -Eqs -e "$1" "$FILELIST.impl" 2>/dev/null; return; fi
  grep_has "$1"
}

# The app's own privacy manifest. A copy under Pods, Carthage, node_modules, SwiftPM or Flutter symlinks is the SDK's,
# and one under a test folder (AppTests/Fixtures, test/fixtures) is a fixture: the same folders the source scan skips.
own_privacy_manifest() {
  find "$DIR" -mindepth 1 \( -type d \( -path '*/.github/hooks/launchtower' -o -path '*/.github/hooks/storegate' -o -name node_modules -o -name Pods -o -name Carthage -o -name .build -o -name checkouts \
    -o -name SourcePackages -o -name .symlinks -o -name vendor -o -name .pub-cache -o -name .dart_tool -o -name .toolchains -o -name .fvm -o -name DerivedData \
    -o -name build -o -name .git -o -name .local -o \( -name dist -not -path '*/src/dist' \) \
    -o -name '*Tests' -o -name androidTest -o -name __tests__ -o -name test -o -name tests -o -name integration_test \
    -o -name .venv -o -name venv -o -name site-packages \
    -o -path '*/.claude/worktrees' ${NESTED_PRUNE[@]+"${NESTED_PRUNE[@]}"} ${PLATFORM_PRUNE[@]+"${PLATFORM_PRUNE[@]}"} \) -prune \) -o -name 'PrivacyInfo.xcprivacy' -print 2>/dev/null \
    | sees .
}

# Tooling that never ships in the app: CI and editor settings, dev-server and bundler configs, end-to-end tests.
# A source file kept under .github (not a workflow) is still read.
not_shipped() {  # $1 path relative to the scanned folder
  case "/$1" in
    */.github/workflows/*|*/.github/actions/*|*/.github/*.yml|*/.github/*.yaml|*/.github/*.json) return 0 ;;
    */.vscode/*|*/.idea/*|*/.fleet/*|*/.devcontainer/*|*/.circleci/*|*/.gitlab/*|*/.buildkite/*|*/.husky/*) return 0 ;;
    */.gitlab-ci.yml|*/.travis.yml|*/.drone.yml|*/bitrise.yml|*/codemagic.yaml|*/codemagic.yml|*/azure-pipelines.yml|*/appveyor.yml) return 0 ;;
    */cloudbuild.yaml|*/cloudbuild.yml|*/buildspec.yml|*/docker-compose*.yml|*/docker-compose*.yaml|*/compose.yaml|*/compose.yml) return 0 ;;
    */metro.config.*|*/babel.config.*|*/jest.config.*|*/webpack.config.*|*/vite.config.*|*/vitest.config.*) return 0 ;;
    */playwright.config.*|*/cypress.config.*|*/karma.conf.*|*/proxy.conf.json|*/proxy.conf.js) return 0 ;;
    */e2e/*|*/cypress/*|*.test.[jt]s|*.test.[jt]sx|*.spec.[jt]s|*.spec.[jt]sx) return 0 ;;
  esac
  return 1
}

app_behavior_files() {
  local file rel
  while IFS= read -r file; do
    rel="$(rel_path "$file")"
    not_shipped "$rel" && continue
    # Local signing and store authentication templates describe tooling, not app behavior.
    case "$rel" in
      auth/*.example.json)
        if grep -Eq '"local_auth"[[:space:]]*:' "$file" &&
           grep -Eq '"secret_references"[[:space:]]*:' "$file" &&
           grep -Eq '"verification"[[:space:]]*:' "$file"; then
          continue
        fi ;;
    esac
    printf '%s\n' "$file"
  done < "$FILELIST"
}

# True only if a STRING LITERAL containing the regex appears in RELEASE-reachable source. For
# Swift, `#if DEBUG` / `#if !RELEASE` debug-only regions are stripped first, so a URL only a debug
# build compiles is not flagged. The string-literal requirement (the match must sit inside "...")
# skips comments and identifiers. This is what makes the backend check precise instead of matching
# a localhost mentioned in a comment or guarded behind DEBUG. Without it the check cries wolf.
release_string_has() {
  [ -s "$FILELIST" ] || return 1
  local f
  while IFS= read -r f; do
    case "$f" in
      *.swift)
        awk '
          /^[ \t]*#if/    { d++; if ($0 ~ /#if[ \t]+DEBUG/ || $0 ~ /#if[ \t]+!RELEASE/) { dbg=d; skip=1 } next }
          /^[ \t]*#else/  { if (skip && d==dbg) skip=0; next }
          /^[ \t]*#elseif/ { next }
          /^[ \t]*#endif/ { if (skip && d==dbg) { skip=0; dbg=0 } d--; next }
          !skip { print }
        ' "$f" 2>/dev/null ;;
      *) cat "$f" 2>/dev/null ;;
    esac
  done < <(app_behavior_files) \
    | LC_ALL=C sees -E "\"[^\"]*($1)[^\"]*\"" 2>/dev/null
  # sees, never grep -q: the still-writing awk/cat producer would get SIGPIPE (141) and pipefail would turn a match
  # into a miss. That made this check silently miss on the CI runner while passing on a fast local machine.
}

# A scanned file relative to the scanned folder. A preprocessed copy (preprocess_sources) reads as its original.
rel_path() {
  if [ -n "${PP_DIR:-}" ] && [ "${1#"$PP_DIR"/}" != "$1" ]; then printf '%s' "${1#"$PP_DIR"/}"; else printf '%s' "${1#"${DIR%/}"/}"; fi
}

# Objective-C and C code inside an #if that the package's own defines rule out is not compiled, so it is not in the
# binary and cannot use an API (Apple QA1937 holds the app responsible for what its libraries use, not for dead code).
# scripts/guard-context.py writes a copy with those lines blank, line numbers kept, and the list points at the copy.
# A condition it cannot decide stays live. Without the helper or Python every line is read as before.
preprocess_sources() {
  local helper map
  PP_DIR=""
  rm -rf "$FL_BASE.pp" 2>/dev/null
  [ -s "$FILELIST" ] && grep -Eq '\.(m|mm|h)$' "$FILELIST" || return 0
  helper="$(resolve_helper guard-context.py || true)"
  [ -n "$helper" ] && tool_ok python3 -c pass && mkdir -p "$FL_BASE.pp" 2>/dev/null || return 0
  map="$(python3 "$helper" preprocess "$FILELIST" "${DIR%/}" "$FL_BASE.pp" 2>/dev/null)" || return 0
  [ -n "$map" ] || return 0
  if awk -F '\t' 'NR == FNR { if (NF == 2) copy[$1] = $2; next } { print (($0 in copy) ? copy[$0] : $0) }' \
       - "$FILELIST" > "$FL_BASE.list" 2>/dev/null <<< "$map" && mv "$FL_BASE.list" "$FILELIST" 2>/dev/null; then
    PP_DIR="$FL_BASE.pp"
  fi
}

# Each platform block reads that platform's files and the shared ones (Dart, JS, JSON, YAML), never the other
# platform's: an Android rule once fired on a macOS plugin's Swift, an Apple rule on an Android plugin's Java.
# The first folder named for a platform decides (Flutter plugins keep ios, darwin, macos and android apart, Kotlin
# Multiplatform keeps iosMain, androidMain and commonMain apart), then the file type. linux and windows are neither.
scope_lists() {
  : > "$FL_BASE.apple" 2>/dev/null; : > "$FL_BASE.android" 2>/dev/null
  awk -v root="${DIR%/}/" -v pp="${PP_DIR:+$PP_DIR/}" -v out="$FL_BASE" '
    { rel = $0
      if (pp != "" && index(rel, pp) == 1) rel = substr(rel, length(pp) + 1)
      else if (index(rel, root) == 1) rel = substr(rel, length(root) + 1)
      n = split(rel, seg, "/"); k = ""
      for (i = 1; i < n && k == ""; i++) {
        s = seg[i]
        if (s == "android" || s == "androidMain") k = "android"
        else if (s == "ios" || s == "darwin" || s == "macos" || s == "iosMain" || s == "appleMain" || s == "macosMain" || s == "iosApp") k = "apple"
        else if (s == "linux" || s == "windows") k = "other"
        else if (s == "commonMain") k = "shared"
      }
      if (k == "") {
        f = seg[n]
        if (f ~ /\.(swift|m|mm|h|plist|pbxproj|xcproj|xcconfig|entitlements|xcprivacy)$/) k = "apple"
        else if (f ~ /\.(java|kt)$/ || f == "AndroidManifest.xml") k = "android"
        else k = "shared"
      }
      if (k == "apple" || k == "shared") print > (out ".apple")
      if (k == "android" || k == "shared") print > (out ".android")
    }' "$FL_BASE" 2>/dev/null
}
SCOPE=all; ALL_STATE=""
use_scope() {  # use_scope apple|android|all. Every grep_has, code_has, impl_has and hit_file then reads that list
  [ "$1" = "$SCOPE" ] && return 0
  [ "$SCOPE" = all ] && ALL_STATE="${BLOB_OK:-0}|${CODE_STATE:-}|${CODE_OK:-0}"
  SCOPE="$1"
  if [ "$1" = all ]; then
    local rest="${ALL_STATE#*|}"
    FILELIST="$FL_BASE"; BLOB_OK="${ALL_STATE%%|*}"; CODE_STATE="${rest%%|*}"; CODE_OK="${rest#*|}"
    return 0
  fi
  FILELIST="$FL_BASE.$1"; CODE_STATE=""; CODE_OK=0
  build_blob
}

# Prints the first file and line that match, relative to the scanned folder.
hit_file() {
  [ -s "$FILELIST" ] || return 0
  local f n
  case "$1" in
    manifest) f="$(grep '/AndroidManifest[.]xml$' "$FILELIST" | tr '\n' '\0' | xargs -0 grep -EIls -e "$2" 2>/dev/null | head -1)" ;;
    config) f="$(grep -E "$CONFIG_FILES_RE" "$FILELIST" | tr '\n' '\0' | xargs -0 grep -EIls -e "$2" 2>/dev/null | head -1)" ;;
    app_behavior) f="$(app_behavior_files | tr '\n' '\0' | xargs -0 grep -EIls -e "$2" 2>/dev/null | head -1)" ;;
    *) f="$(tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIls -e "$2" 2>/dev/null | head -1)" ;;
  esac
  [ -n "$f" ] || return 0
  n="$(grep -En -m1 -e "$2" "$f" 2>/dev/null | cut -d: -f1)"
  printf '%s%s' "$(rel_path "$f")" "${n:+:$n}"
}

# Pub shows a package's funding list on its package page. Keep other matching
# lines in that file and preserve the original line numbers for diagnostics.
donation_link_location() {
  local file match
  while IFS= read -r file; do
    case "$file" in
      */pubspec.yaml)
        match="$(awk '
          /^[^[:space:]#]/ && !/^-[[:space:]]/ { funding = /^funding[[:blank:]]*:/ }
          { print funding ? "" : $0 }
        ' "$file" 2>/dev/null | grep -En -m1 -e "$1")" ;;
      *)
        match="$(grep -En -m1 -e "$1" "$file" 2>/dev/null)" ;;
    esac
    if [ -n "$match" ]; then
      printf '%s:%s' "$(rel_path "$file")" "${match%%:*}"
      return
    fi
  done < <(tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIls -e "$1" 2>/dev/null)
}

# The first place in the sources that names personal data. In web code a bare `location` is the page's address
# (window.location) or a position on the screen, so there only the words of the geolocation APIs count.
personal_data_location() {
  local file words match
  while IFS= read -r file; do
    words='email|phoneNumber|userName|location|coordinates'
    case "$file" in
      *.js|*.mjs|*.cjs|*.jsx|*.ts|*.tsx|*.html|*.vue|*.svelte|*.json)
        words='email|phoneNumber|userName|coordinates|[Gg]eolocation|expo-location|getCurrentPosition|watchPosition|latitude' ;;
    esac
    match="$(grep -En -m1 -e "$words" "$file" 2>/dev/null)"
    if [ -n "$match" ]; then
      printf '%s:%s' "$(rel_path "$file")" "${match%%:*}"
      return
    fi
  done < <(tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIls -e 'email|phoneNumber|userName|[Ll]ocation|coordinates|getCurrentPosition|watchPosition|latitude' 2>/dev/null)
}

# A finding someone reviewed can be held until a date with a Fleet Sweep waiver (docs/FLEET-SWEEP.md). The ledger is
# named by LAUNCHTOWER_WAIVERS, the app by LAUNCHTOWER_WAIVER_APP (the project folder's name by default), and
# scripts/guard-context.py applies Fleet Sweep's own rules: every field filled in, at most 180 days, two waivers for
# one finding cancel out. A waiver matches the severity, id and file. line exactly, so a moved or changed finding
# is reported again. A held finding is listed, never counted, and never makes an incomplete scan complete.
WAIVER_ROWS=""; WAIVER_USED=""; F_WAIVED=()
# The earlier names STOREGATE_WAIVERS and STOREGATE_WAIVER_APP still work while LAUNCHTOWER_* is unset or empty.
load_waivers() {
  LAUNCHTOWER_WAIVERS="${LAUNCHTOWER_WAIVERS:-${STOREGATE_WAIVERS:-}}"
  LAUNCHTOWER_WAIVER_APP="${LAUNCHTOWER_WAIVER_APP:-${STOREGATE_WAIVER_APP:-}}"
  [ -n "${LAUNCHTOWER_WAIVERS:-}" ] || return 0
  local helper rows app="${LAUNCHTOWER_WAIVER_APP:-${PROJECT_ROOT##*/}}"
  helper="$(resolve_helper guard-context.py || true)"
  if [ -z "$helper" ] || ! tool_ok python3 -c pass; then
    echo "Waivers. $LAUNCHTOWER_WAIVERS was not read, scripts/guard-context.py or Python 3 is missing, so no finding is held."
    return 0
  fi
  rows="$(python3 "$helper" waivers "$LAUNCHTOWER_WAIVERS" "$app" 2>/dev/null)"
  WAIVER_ROWS="$(awk -F '\t' '$1 == "ok" && NF == 6' <<< "$rows")"
  echo "Waivers. $(grep -c . <<< "$WAIVER_ROWS") usable for app $app in $LAUNCHTOWER_WAIVERS"
  awk -F '\t' '$1 == "problem" { print "Waiver not applied. " $2 }' <<< "$rows"
}
waived() {  # waived severity id file. 0 and the hold recorded when a usable waiver names exactly this finding
  [ -n "$WAIVER_ROWS" ] || return 1
  local row
  row="$(W_SEV="$1" W_ID="$2" W_FILE="${3:--}" awk -F '\t' '$2 == ENVIRON["W_SEV"] && $3 == ENVIRON["W_ID"] && $4 == ENVIRON["W_FILE"] { print; exit }' <<< "$WAIVER_ROWS")"
  [ -n "$row" ] || return 1
  WAIVER_USED="$WAIVER_USED|$1"$'\t'"$2"$'\t'"${3:--}|"
  IFS=$'\t' read -r _ _ _ _ W_EXPIRES W_BY <<< "$row"
  F_WAIVED+=("  Waived. $1 $2 at ${3:-app level}, held until $W_EXPIRES, reviewed by $W_BY")
}
unused_waivers() {  # a waiver that matched nothing in this run
  [ -n "$WAIVER_ROWS" ] || return 0
  local _ sev id file
  while IFS=$'\t' read -r _ sev id file _ _; do
    case "$WAIVER_USED" in *"|$sev"$'\t'"$id"$'\t'"$file|"*) continue ;; esac
    echo "Waiver unused. $sev $id at $([ "$file" = - ] && echo 'app level' || echo "$file") was not reported in this run. Retire it once no platform reports it."
  done <<< "$WAIVER_ROWS"
}

# Findings are held and printed by flush_findings, critical first (issue #842).
F_CRIT=(); F_HIGH=(); F_MED=(); FOUND_IDS=""; POOL_PASS=0
finding() {  # severity id title fix [src|manifest|config regex]. The optional pair names the file that triggered it.
  local t w=""
  case "$FOUND_IDS" in *"|$1:$2|"*) [ "$POOL_PASS" -eq 1 ] && return 0 ;; esac
  FOUND_IDS="$FOUND_IDS|$1:$2|"
  if [ "${5:-}" = path ]; then w="${6:-}"; else [ -n "${5:-}" ] && w="$(hit_file "$5" "${6:-}")"; fi
  waived "$1" "$2" "$w" && return 0
  case "$1" in
    critical) CRIT=$((CRIT+1)); t="  [CRITICAL] $2  $3" ;;
    high)     HIGH=$((HIGH+1)); t="  [HIGH]     $2  $3" ;;
    *)        MED=$((MED+1));   t="  [MEDIUM]   $2  $3" ;;
  esac
  [ -n "$w" ] && t="$t"$'\n'"      file. $w"
  t="$t"$'\n'"      fix. $4"
  case "$1" in critical) F_CRIT+=("$t") ;; high) F_HIGH+=("$t") ;; *) F_MED+=("$t") ;; esac
}
flush_findings() {
  local t
  for t in ${F_CRIT[@]+"${F_CRIT[@]}"} ${F_HIGH[@]+"${F_HIGH[@]}"} ${F_MED[@]+"${F_MED[@]}"} ${F_WAIVED[@]+"${F_WAIVED[@]}"}; do printf '%s\n' "$t"; done
  F_CRIT=(); F_HIGH=(); F_MED=(); F_WAIVED=()
}

# Cross-platform apps reach StoreKit and Play Billing through a plugin, so the native symbols never
# appear in their source. These are the plugins' own package names.
XPLAT_IAP='in_app_purchase|purchases_flutter|flutter_inapp_purchase|react-native-iap|react-native-purchases|expo-iap|cordova-plugin-purchase|@revenuecat/purchases-capacitor|UnityEngine\.Purchasing|com\.unity\.purchasing|Plugin\.InAppBilling|tauri-plugin-iap'

# Vendored trees never decide the platform, and the prune applies only below the project root, so a project
# that itself sits under a folder named build or test is still detected. Same SIGPIPE-safe grep as the source scan.
find_app() {  # find_app <maxdepth> <find name expression...>
  local depth="$1"; shift
  find "$DIR" -mindepth 1 -maxdepth "$depth" \
    \( -type d \( -path '*/.github/hooks/launchtower' -o -path '*/.github/hooks/storegate' -o -name node_modules -o -name Pods -o -name .git -o -name .build -o -name .local -o -name build -o \( -name dist -not -path '*/src/dist' \) \
      -o -name DerivedData -o -name vendor -o -name .dart_tool -o -name .toolchains -o -name .fvm -o -name Carthage -o -name .pub-cache \
      -o -path '*/.claude/worktrees' ${NESTED_PRUNE[@]+"${NESTED_PRUNE[@]}"} ${PLATFORM_PRUNE[@]+"${PLATFORM_PRUNE[@]}"} \) -prune \) \
    -o \( "$@" \) -print 2>/dev/null
}
# An agent's git worktree under .claude/worktrees is a copy of this same project, not another app. It is never
# scanned as its own app root or as part of this one, so a stale copy cannot add or hide findings.
NESTED_PRUNE=(); PLATFORM_PRUNE=()
find_tree() {  # find "$DIR" <expr>, the whole tree as before, minus the nested app roots when the root is itself an app
  find "$DIR" \( -type d \( -path '*/.github/hooks/launchtower' -o -path '*/.github/hooks/storegate' -o -path '*/.claude/worktrees' ${NESTED_PRUNE[@]+"${NESTED_PRUNE[@]}"} ${PLATFORM_PRUNE[@]+"${PLATFORM_PRUNE[@]}"} \) -prune \) -o "$@" 2>/dev/null
}
# The files the source scan reads, and the folders it never enters. Shared by the walk of the tree and the walk of a
# linked folder, so a link reads exactly what a real folder in its place would.
SRC_PRUNE=( -path '*/.github/hooks/launchtower' -o -path '*/.github/hooks/storegate' -o -name node_modules -o -name Pods -o -name .git -o -name .build -o -name .local -o -name build -o \( -name dist -not -path '*/src/dist' \)
  -o -name DerivedData -o -name vendor -o -name .dart_tool -o -name .toolchains -o -name .fvm -o -name Carthage
  -o -name '*Tests' -o -name androidTest -o -name __tests__ -o -name test -o -name tests
  -o -name integration_test -o -name .venv -o -name venv -o -name site-packages -o -name .pub-cache
  -o -path '*/.claude/worktrees' )
SRC_NAMES=( -name '*.swift' -o -name '*.m' -o -name '*.mm' -o -name '*.h' -o -name '*.kt' -o -name '*.java'
  -o -name '*.xml' -o -name '*.plist' -o -name '*.gradle' -o -name '*.kts'
  -o -name '*.json' -o -name '*.js' -o -name '*.jsx' -o -name '*.ts' -o -name '*.tsx'
  -o -name '*.dart' -o -name '*.xcconfig' -o -name '*.yaml' -o -name '*.yml'
  -o -name '*.pbxproj' -o -name '*.xcproj' -o -name '*.entitlements' -o -name '*.html' -o -name '*.xcprivacy'
  -o -name '*.cs' -o -name '*.rs' -o -name '*.csproj' -o -name '*.xaml' -o -name '*.toml' )
source_find() {  # $1 a folder, walked through it when it is a link (-H). Prints the files the scan reads
  find -H "$1" -mindepth 1 \( -type d \( "${SRC_PRUNE[@]}" ${NESTED_PRUNE[@]+"${NESTED_PRUNE[@]}"} ${PLATFORM_PRUNE[@]+"${PLATFORM_PRUNE[@]}"} \) -prune \) \
    -o -type f \( "${SRC_NAMES[@]}" \) -print
}
source_links() {  # $1 a folder. Prints the symbolic links in it, outside the folders the scan never enters
  find -H "$1" -mindepth 1 \( -type d \( "${SRC_PRUNE[@]}" ${NESTED_PRUNE[@]+"${NESTED_PRUNE[@]}"} ${PLATFORM_PRUNE[@]+"${PLATFORM_PRUNE[@]}"} \) -prune \) \
    -o -type l -print 2>/dev/null
}
# Linked sources (issue A3). find -type f passes over a symbolic link, so a linked Swift file or a shared folder linked
# into the app was never read while the run said complete. A linked file is now read through its link. A linked folder
# outside the tree is walked through its link like a real folder, each real folder once and nested links level by level,
# so a cycle ends. Skipped, as before: a link back into the tree (its files are read where they are), one to the tree's
# own parent, an app the scan takes as its own root (issue #657), a link named like a folder the scan never enters, and
# tool folders (Flutter .symlinks and ephemeral, SwiftPM checkouts, any hidden folder). A linked ios or android folder
# is not followed (see docs/CROSS-PLATFORM-FRAMEWORKS.md), and it, a broken link or one that cannot be opened makes the
# run incomplete instead of passing in silence.
add_linked_sources() {
  local root_real l t rel x q n=0 unread=0 nofollow=0 queue next seen
  root_real="$(cd "$DIR" 2>/dev/null && pwd -P)" || return 0
  local ROOT_REAL="$root_real"   # linked_app_dir measures "outside the tree" against the tree being scanned
  queue=("$DIR"); seen=()
  while [ "${#queue[@]}" -gt 0 ]; do
    next=()
    for q in "${queue[@]}"; do
      while IFS= read -r l; do
        rel="${l#"${DIR%/}"/}"
        case "/$rel/" in */.*/*|*/ephemeral/*|*/SourcePackages/*|*/checkouts/*) continue ;; esac
        n=$((n+1))
        if [ "$n" -gt 2000 ]; then mark_incomplete "more than 2000 links in the project; the rest were not followed"; return 0; fi
        if [ -d "$l" ]; then
          # A link named like a folder the scan never enters stays out, as that folder would (issue #657, 657-8)
          case "${l##*/}" in
            node_modules|Pods|.git|.build|.local|build|DerivedData|vendor|.dart_tool|.toolchains|.fvm|Carthage|androidTest|__tests__|test|tests|integration_test|.venv|venv|site-packages|.pub-cache|*Tests) continue ;;
            dist) case "/$rel" in */src/dist) ;; *) continue ;; esac ;;
            ios|android) nofollow=$((nofollow+1)); continue ;;
          esac
          t="$(cd "$l" 2>/dev/null && pwd -P)" || { unread=$((unread+1)); continue; }
          case "$t/" in "$root_real"/*) continue ;; esac
          case "$root_real/" in "$t"/*) continue ;; esac
          linked_app_dir "$l" && continue
          for x in ${seen[@]+"${seen[@]}"}; do [ "$x" = "$t" ] && continue 2; done
          seen+=("$t")
          source_find "$l" >> "$FILELIST" 2>/dev/null || unread=$((unread+1))
          next+=("$l")
        elif [ -f "$l" ]; then
          [ -r "$l" ] || { unread=$((unread+1)); continue; }
          find -H "$l" -maxdepth 0 -type f \( "${SRC_NAMES[@]}" \) -print >> "$FILELIST" 2>/dev/null
        else
          # A broken link counts when it could have been a source the scan reads: a source name, or no extension (a folder)
          case "${l##*/}" in
            *.*) [ -n "$(find "$l" -maxdepth 0 \( "${SRC_NAMES[@]}" \) -print 2>/dev/null)" ] && unread=$((unread+1)) ;;
            *) unread=$((unread+1)) ;;
          esac
        fi
      done < <(source_links "$q")
    done
    queue=(${next[@]+"${next[@]}"})
  done
  [ "$unread" -eq 0 ] || mark_incomplete "$unread linked file(s) or folder(s) in the project could not be read (a broken link or no permission)"
  [ "$nofollow" -eq 0 ] || mark_incomplete "$nofollow linked ios or android folder(s) were not followed; scan the folder the link points at on its own"
  return 0
}
# Every scan buffer lives in one private folder. When mktemp is missing or hands back a folder that cannot be
# written, a fresh folder under /tmp is made with mkdir, which fails when the name already exists, so a name
# someone else planted (a link, a file) is never written through. The old fixed /tmp/ascg.<pid> names are gone.
private_dir() {  # prints a new empty folder only this user can write, or fails
  local d n mk
  # A hook can run with a bare PATH, so mkdir is also looked for where every system keeps it
  mk="$(command -v mkdir 2>/dev/null)"; [ -n "$mk" ] || { [ -x /bin/mkdir ] && mk=/bin/mkdir; } || mk=/usr/bin/mkdir
  d="$(mktemp -d 2>/dev/null)" && [ -d "$d" ] && [ ! -L "$d" ] && [ -w "$d" ] && [ -O "$d" ] && { printf '%s\n' "$d"; return 0; }
  d="$(mktemp -d /tmp/ascg.XXXXXXXX 2>/dev/null)" && [ -d "$d" ] && [ ! -L "$d" ] && [ -w "$d" ] && [ -O "$d" ] && { printf '%s\n' "$d"; return 0; }
  for n in 1 2 3 4 5 6 7 8; do
    d="/tmp/ascg.$$.$RANDOM$RANDOM$n"
    if (umask 077 && "$mk" "$d") 2>/dev/null && [ ! -L "$d" ] && [ -O "$d" ] && [ -w "$d" ]; then printf '%s\n' "$d"; return 0; fi
  done
  return 1
}
SCAN_TMP="$(private_dir)" || SCAN_TMP=""
FILELIST=""; [ -n "$SCAN_TMP" ] && FILELIST="$SCAN_TMP/files"
FL_BASE="$FILELIST"   # the whole list. A platform block reads $FL_BASE.apple or $FL_BASE.android through use_scope
# No scan buffer means no scan. Say so rather than end CLEAR on an empty file list.
# A full disk still creates an empty file, so a byte is written and looked for before the buffer counts as usable.
if [ -z "$FILELIST" ] || ! (printf 'x\n') 2>/dev/null > "$FILELIST" || ! [ -s "$FILELIST" ] || ! : > "$FILELIST"; then
  NOTE="NOT CHECKED. The guard could not create its scan buffer in ${TMPDIR:-/tmp}, so nothing was scanned. Point TMPDIR at a writable folder and run it again."
  if [ -n "$STDIN_JSON" ]; then echo "app-store-compliance-guard. $NOTE" >&2; cursor_reply 2; exit 2; fi
  echo "$NOTE"; exit 1
fi
SCAN_ERROR=""

# ----- the scan of one tree (issue #612). Runs once per app root, or once on the project root -----
detect_frameworks() {  # sets the IS_<framework> flags for the tree under DIR
IS_FLUTTER=0; IS_RN=0; IS_IONIC=0
find_app 12 -name 'pubspec.yaml' | sees . && IS_FLUTTER=1
# Scan EVERY package.json within depth (not just the first), so a monorepo root's tooling
# package.json never shadows a real apps/mobile/package.json deeper in the tree.
while IFS= read -r pkg; do
  grep -qE '"react-native"|"expo"' "$pkg" 2>/dev/null && IS_RN=1
  grep -qE '"@capacitor/core"|"@capacitor/ios"|"@capacitor/android"|"@ionic/(angular|react|vue)"|"cordova-android"|"cordova-ios"' "$pkg" 2>/dev/null && IS_IONIC=1
done < <(find_app 12 -name 'package.json' | grep -vE '/(node_modules|ios/Pods)/')
find_app 12 -name 'capacitor.config.*' | sees . && IS_IONIC=1
# config.xml alone is ambiguous (Maven/NuGet/tooling also use that filename), so require the
# Cordova widget marker before it counts as a signal.
while IFS= read -r cfg; do
  grep -qE '<widget|xmlns:cdv' "$cfg" 2>/dev/null && IS_IONIC=1
done < <(find_app 12 -name 'config.xml')

# ----- Unity, .NET MAUI, Tauri mobile, Kotlin Multiplatform (issue #837) -----
IS_UNITY=0; IS_MAUI=0; IS_TAURI=0; IS_KMP=0
find_app 6 -name 'ProjectVersion.txt' -path '*/ProjectSettings/*' | sees . && IS_UNITY=1
while IFS= read -r cs; do
  grep -qE '<UseMaui>[[:space:]]*true|net[0-9.]+-(ios|android|maccatalyst)' "$cs" 2>/dev/null || continue
  IS_MAUI=1
  grep -qE 'net[0-9.]+-ios' "$cs" 2>/dev/null && IS_IOS=1
  grep -qE 'net[0-9.]+-android' "$cs" 2>/dev/null && IS_AND=1
done < <(find_app 6 -name '*.csproj')
find_app 6 -name 'tauri.conf.json' -o -name 'tauri.conf.json5' -o -name 'Tauri.toml' | sees . && IS_TAURI=1
while IFS= read -r g; do
  grep -qE 'kotlin\("multiplatform"\)|org\.jetbrains\.kotlin\.multiplatform|kotlinMultiplatform' "$g" 2>/dev/null && { IS_KMP=1; break; }
done < <(find_app 6 -name 'build.gradle.kts' -o -name 'build.gradle' -o -name 'libs.versions.toml')
}

scan_tree() {
use_scope all
PLATFORM_PRUNE=()
if [ -f "$DIR/pubspec.yaml" ]; then
  case "$STANDALONE_TARGET" in
    ios)     OTHER_NATIVE=(android macos linux windows web) ;;
    android) OTHER_NATIVE=(ios darwin macos linux windows web) ;;
    *)       OTHER_NATIVE=() ;;
  esac
  for OTHER_PLATFORM in ${OTHER_NATIVE[@]+"${OTHER_NATIVE[@]}"}; do
    # Flutter builds use the platform root and matching plugin implementation plus shared Dart.
    PLATFORM_PRUNE+=(-o -path "$DIR/$OTHER_PLATFORM" -o -path "$DIR/patches/*/$OTHER_PLATFORM")
  done
fi

# ----- build a source file list, excluding vendor dirs -----
# Directories are pruned by name, and only below the project root (-mindepth 1). The old full-path
# match also hit the folders ABOVE the root, so a project sitting under a folder named build was
# scanned as empty, and it still walked every excluded tree. Test code, Python virtualenvs, and
# bundled web output (dist) never ship in the binary, and a virtualenv's vendored JSON otherwise
# reads as app source. .xcprivacy is scanned because NSPrivacyCollectedDataTypes lives there.
FIND_ERR="${SCAN_TMP:+$SCAN_TMP/find.err}"; FIND_ERR="${FIND_ERR:-/dev/null}"
source_find "$DIR" > "$FILELIST" 2>"$FIND_ERR" || : 2>/dev/null >> "$FILELIST" || SCAN_ERROR="the file list could not be written to $FILELIST"
# A folder find could not open was never read. Say so rather than end complete (issue A3).
if [ "$FIND_ERR" != /dev/null ] && [ -s "$FIND_ERR" ]; then
  mark_incomplete "$(grep -c . "$FIND_ERR" | tr -d ' ') path(s) in the project could not be read (permission or I/O error)"
fi
add_linked_sources
preprocess_sources
scope_lists
build_blob
PURPOSE_SCOPE=""; REPORTED_CAPS=""
CODE_STATE=""
IS_MAC=0
# Mac source checks have their own scope; never label a macOS-only target as iOS.
local mac_helper mac_kind mac_rows mac_rc sev rule title fix location
mac_helper="$(resolve_helper macos-source-audit.py || true)"
if [[ "$STANDALONE_TARGET" == ios || "$STANDALONE_TARGET" == android ]]; then
  : # Explicitly scoped mobile scans retain the shared cross-platform sources.
elif [ -n "$mac_helper" ] && tool_ok python3 -c pass; then
  mac_kind="$(python3 "$mac_helper" "$DIR" --probe 2>/dev/null)"
  # A project with an iOS and a macOS target is read whole when the macOS release was named: the audit then covers more
  # than the Mac target ships, never less.
  local mac_scope=()
  if [ "$mac_kind" = mixed ] && [ "$STANDALONE_TARGET" = macos ]; then mac_kind=macos; mac_scope=(--named-macos); fi
  if [ "$mac_kind" = macos ]; then
    IS_MAC=1; IS_IOS=0; IS_AND=0; IS_WEB=0; NEEDS_NATIVE=0
    ANY_MAC=1; ANY_NATIVE=1
    mac_rows="$(python3 "$mac_helper" "$DIR" --guard-lines ${mac_scope[@]+"${mac_scope[@]}"} 2>/dev/null)"; mac_rc=$?
    [ "$mac_rc" -eq 0 ] || [ "$mac_rc" -eq 2 ] || mark_incomplete "Mac source audit did not complete"
    while IFS=$'\t' read -r sev rule title fix location; do
      case "$sev" in
        Platforms.*) echo "$sev" ;;
        INCOMPLETE) mark_incomplete "$rule" ;;
        critical|high|medium|low) [ "$location" = - ] && location=""; finding "$sev" "$rule" "$title" "$fix" path "$location" ;;
      esac
    done <<MACROWS
$mac_rows
MACROWS
    echo "Mac scope. SDK configuration, permission purpose strings, HTTP endpoints, privacy policy references and Privacy Manifest. Signing, runtime and store declarations require separate evidence."
    return
  elif [ "$mac_kind" = mixed ]; then
    ANY_MAC=1; mark_incomplete "mixed macOS and other targets require a separate Mac app source scope"
  fi
elif grep -Eq 'SDKROOT"?[[:space:]]*[=:][[:space:]]*"?macosx|<key>LSMinimumSystemVersion</key>' "$FILELIST.blob" 2>/dev/null; then
  mark_incomplete "macOS source helper or Python 3 is missing"
  IS_IOS=0; IS_AND=0; IS_WEB=0; IS_MAC=1; ANY_MAC=1; ANY_NATIVE=1; NEEDS_NATIVE=0
  return
fi

# ----- platform detection -----
# Every find below pipes into sees, never `grep -q .`, so find is never cut off and "found" never turns into "missing".
IS_MAC=0; IS_IOS=0; IS_AND=0; IS_WEB=0  # depth 12, the reach of the manifest probe. depth 4 left packages/mobile/app/ios invisible (issue #612)
find_app 12 -name '*.xcodeproj' -o -name '*.xcworkspace' -o -name 'Package.swift' -o -name 'Podfile' | sees . && IS_IOS=1
find_app 12 -name 'Info.plist' | sees . && IS_IOS=1
find_app 12 -name 'AndroidManifest.xml' -o -name 'build.gradle' -o -name 'build.gradle.kts' | sees . && IS_AND=1
find_app 12 -name 'package.json' -o -name 'index.html' -o -name 'webpack.config.js' -o -name 'next.config.js' | sees . && IS_WEB=1

# ----- cross-platform framework detection -----
# IS_IOS/IS_AND above still fire on the built artifact. This adds framework-specific checks.
detect_frameworks
# The project root and a native app split off it keep every framework the pooled tree showed, as when it was one scan (#656).
for fw in ${INHERIT_FW:-}; do
  case "$fw" in flutter) IS_FLUTTER=1 ;; rn) IS_RN=1 ;; ionic) IS_IONIC=1 ;; unity) IS_UNITY=1 ;; maui) IS_MAUI=1 ;; tauri) IS_TAURI=1 ;; kmp) IS_KMP=1 ;; esac
done
# Unity holds no Xcode or Gradle project until export. The build target names the store, with none named both are scanned.
if [ "$IS_UNITY" -eq 1 ]; then
  case "$(printf '%s' "${CMD:-}" | grep -oiE -e '-buildtarget[[:space:]]+(ios|android)' | head -1 | tr '[:upper:]' '[:lower:]')" in
    *ios) IS_IOS=1 ;; *android) IS_AND=1 ;; *) IS_IOS=1; IS_AND=1 ;;
  esac
fi

case "$STANDALONE_TARGET" in
  ios) IS_AND=0; IS_WEB=0; CMD_TARGET_IOS_ONLY=1 ;;
  android) IS_IOS=0; IS_WEB=0; CMD_TARGET_ANDROID_ONLY=1 ;;
  macos) mark_incomplete "the selected source was not recognized as a standalone Mac app"; return ;;
esac

# The actual gate the framework checks below use: a committed ios/ folder AND the
# invoking command (when known) does not explicitly target Android-only.
IOS_TARGET_ACTIVE=0
[ "$IS_IOS" -eq 1 ] && [ "$CMD_TARGET_ANDROID_ONLY" -eq 0 ] && IOS_TARGET_ACTIVE=1

echo "Platforms. iOS=$IS_IOS Android=$IS_AND Web=$IS_WEB"
{ [ "$IS_IOS" -eq 1 ] || [ "$IS_AND" -eq 1 ]; } && ANY_NATIVE=1
[ "$IS_IOS" -eq 1 ] && ANY_IOS=1
[ "$IS_AND" -eq 1 ] && ANY_AND=1
[ "$IS_RN" -eq 1 ] && ANY_RN=1
# A framework app builds its native project later. Until that exists the store checks have nothing to read.
NEEDS_NATIVE=0
if [ "$IS_IOS" -eq 0 ] && [ "$IS_AND" -eq 0 ]; then
  [ "$IS_RN" -eq 1 ] && { NEEDS_NATIVE=1; NATIVE_HINT="npx expo prebuild"; }
  [ "$IS_IONIC" -eq 1 ] && { NEEDS_NATIVE=1; NATIVE_HINT="npx cap add ios or npx cap add android"; }
  [ "$IS_FLUTTER" -eq 1 ] && { NEEDS_NATIVE=1; NATIVE_HINT="flutter create --platforms ios,android ."; }
  [ "$IS_TAURI" -eq 1 ] && { NEEDS_NATIVE=1; NATIVE_HINT="cargo tauri ios init or cargo tauri android init"; }
fi
[ "$NEEDS_NATIVE" -eq 1 ] && ANY_NEEDS_NATIVE=1
[ "$IS_WEB" -eq 1 ] && ANY_WEB=1
echo "Frameworks. Flutter=$IS_FLUTTER ReactNative/Expo=$IS_RN Ionic/Capacitor/Cordova=$IS_IONIC Unity=$IS_UNITY MAUI=$IS_MAUI Tauri=$IS_TAURI KotlinMultiplatform=$IS_KMP"
[ "$IS_UNITY" -eq 1 ] && echo "Unity. No Xcode or Gradle project exists before export, so Info.plist and the Gradle settings were not read. Scan the exported project too."
[ "$IS_TAURI" -eq 1 ] && [ "$IS_IOS" -eq 0 ] && [ "$IS_AND" -eq 0 ] && echo "Tauri. No src-tauri/gen/apple or gen/android folder. Run cargo tauri ios init or cargo tauri android init before a mobile submit, then scan again."
[ "$CMD_TARGET_ANDROID_ONLY" -eq 1 ] && echo "Command targets Android only. Apple-only checks suppressed for this run."
echo ""

# ===== shared checks =====
# App Store Connect API 4.3 and 4.4 removed the old age-rating declaration endpoints. a pipeline that still calls them stops the release.
if grep_has 'appStoreVersions/[^ "]*/ageRatingDeclaration|relationships/ageRatingDeclaration'; then
  finding critical "APPLE-ASCAPI-AGERATING-ENDPOINT-REMOVED" "Pipeline calls a removed App Store Connect API age-rating endpoint" "Switch to the current age-rating declaration read and update endpoints (ASC API 4.4 release notes)." src 'appStoreVersions/[^ "]*/ageRatingDeclaration|relationships/ageRatingDeclaration'
fi
# Genuine placeholder CONTENT only. the bare word "placeholder" matches every SwiftUI
# `placeholder:` parameter and a "TODO"/"FIXME" matches normal dev comments, neither of which is a
# rejection cause, so match real placeholder markers a reviewer would actually see.
if grep_has 'lorem ipsum|example\.(com|org)|YOUR_[A-Z_]+_(KEY|HERE)|INSERT_[A-Z_]+_HERE|dummy (text|content|data)|(john|jane)@example|"Acme( Inc| Corp)?"'; then
  finding high "BOTH-PLACEHOLDER" "Placeholder content (lorem ipsum, example.com, dummy text) found in sources" "Replace placeholder text and assets with real content." src 'lorem ipsum|example\.(com|org)|YOUR_[A-Z_]+_(KEY|HERE)|INSERT_[A-Z_]+_HERE|dummy (text|content|data)|(john|jane)@example|"Acme( Inc| Corp)?"'
fi
# ROSCA and CA/NY/MA negative-option laws bind regardless of the vacated federal rule.
# Require prose around phone instructions so call.method, method declarations, and comments
# about cancelling a pending application call do not read as instructions to subscribers.
SUBSCRIPTION_CANCEL_RE='(^|[^A-Za-z])[Cc]all:?[[:blank:]]+[[:alnum:]()+ .-]{0,24}[Cc]ancel([^[:alnum:]_]|$)|[Cc]ancel([[:blank:]][[:alnum:] ]{1,24})?([,:][[:blank:]]+|[[:blank:]]+[Bb]y[[:blank:]]+)[Cc]all(ing)?([^[:alnum:]_]|$)|[Mm]ail.{0,25}[Cc]ancel|(^|[^A-Za-z])[Ww]rite[^A-Za-z].{0,24}[Cc]ancel|[Cc]ancel.{0,15}(in.person|by.phone|by.mail)'
if grep_has 'subscri(be|ption)|auto.renew|membership' && grep_has "$SUBSCRIPTION_CANCEL_RE"; then
  finding high "BOTH-SUBSCRIPTION-HARD-CANCEL" "Subscription cancellation appears to require a phone call, mail, or an in-person visit" "Provide a self-service cancellation path at least as easy as sign-up (FTC Section 5, ROSCA, and CA/NY/MA negative-option laws)." src "$SUBSCRIPTION_CANCEL_RE"
fi
# fastlane precheck derived metadata checks
if grep_has 'coming soon|coming-soon|will be available|in a future update|stay tuned'; then
  finding medium "APPLE-2.3-FUTURE-FUNCTIONALITY" "Future functionality language found (coming soon, beta)" "Describe only what the build does today (fastlane precheck future_functionality, Apple 2.3.1)." src 'coming soon|coming-soon|will be available|in a future update|stay tuned'
fi
if grep_has 'iOS bug|apple bug|broken on iOS'; then
  finding medium "APPLE-2.3-NEGATIVE-APPLE-SENTIMENT" "Negative Apple or iOS bug reference in copy" "Remove negative references to Apple and iOS bugs (fastlane precheck negative_apple_sentiment)." src 'iOS bug|apple bug|broken on iOS'
fi
# The rule is about random rewards that can be bought. A word in sample data or a fortune-style display, in an app with
# no purchase mechanism, is not a loot box, so the finding needs a billing or purchase symbol as well.
LOOTBOX_RE='loot ?box|gacha|mystery box|random reward'
if grep_has "$LOOTBOX_RE" && grep_has "StoreKit|SKProduct|Product\.purchase|BillingClient|com\.android\.billingclient|$XPLAT_IAP|Stripe|PayPal|braintree|razorpay"; then
  finding high "BOTH-LOOTBOX-ODDS" "Random reward mechanic present" "Disclose the odds for every random reward before purchase (Apple 3.1.1, Google gambling)." src "$LOOTBOX_RE"
fi

# ===== Flutter checks =====
# iOS-only Apple requirement, gated on IS_IOS so an Android-only build is never blocked for it.
if [ "$IS_FLUTTER" -eq 1 ]; then
  if [ "$IOS_TARGET_ACTIVE" -eq 1 ] && grep_has 'permission_handler|image_picker|geolocator|device_info_plus|package_info_plus|shared_preferences|sqflite|firebase_'; then
    if ! own_privacy_manifest; then
      finding critical "FLUTTER-PRIVACY-MANIFEST-MISSING" "Flutter plugins that touch required-reason APIs but no PrivacyInfo.xcprivacy anywhere in the project" "Add an app-level PrivacyInfo.xcprivacy AND confirm each Flutter plugin ships its own (permission_handler, image_picker, and most first-party plugins added theirs from Flutter 3.19+). A missing plugin-level manifest is invisible to Apple's aggregator unless the app manifest also declares that plugin's reason codes. This check only runs against an iOS target."
    fi
  fi
  # An Android-only target (--platform android, or a command such as flutter build appbundle) sets IS_IOS=0 itself
  # and never needs ios/, so only a scan that may ship to iOS is told the folder is missing.
  if [ "$IS_IOS" -eq 0 ] && [ "$CMD_TARGET_ANDROID_ONLY" -eq 0 ]; then
    finding medium "FLUTTER-NO-IOS-RUNNER-FOUND" "No ios/Runner target detected next to pubspec.yaml" "If this is an iOS submission, run flutter create . or confirm the ios/ platform folder exists. A pure Android build never needs one."
  fi
fi

# ===== React Native / Expo checks =====
# Both findings are Apple-specific (3.3.2/2.5.2 disclosure, iOS privacy manifest), IS_IOS-gated.
if [ "$IS_RN" -eq 1 ] && [ "$IOS_TARGET_ACTIVE" -eq 1 ]; then
  if grep_has 'react-native-code-push|CodePush\.|expo-updates|Updates\.checkForUpdate|react-native-ota-hot-update|@stallion-js|Stallion\.'; then
    if ! grep_has 'reviewNotes|App Review|bug.fix.only|bugfix.only'; then
      finding high "RN-OTA-UNDECLARED" "An over-the-air JS bundle updater (CodePush, Expo Updates, or similar) is present" "Disclose the OTA mechanism by name in App Review notes, restrict its use to bug fixes that do not change the app's purpose, UI, or add features beyond what was reviewed (Apple 3.3.2, 2.5.2)." src 'react-native-code-push|CodePush\.|expo-updates|Updates\.checkForUpdate|react-native-ota-hot-update|@stallion-js|Stallion\.'
    fi
  fi
  if grep_has 'Firebase|@react-native-firebase|expo-file-system|expo-application|AsyncStorage|@react-native-async-storage'; then
    if ! own_privacy_manifest; then
      finding critical "RN-PRIVACY-MANIFEST-MISSING" "React Native native modules that touch required-reason APIs but no PrivacyInfo.xcprivacy anywhere" "Add an app-level PrivacyInfo.xcprivacy. Native modules bundled transitively via JS deps (analytics, storage, device-info libraries) each need their own manifest aggregated in the final IPA; this is easy to miss because the dependency is JS-side." src 'Firebase|@react-native-firebase|expo-file-system|expo-application|AsyncStorage|@react-native-async-storage'
    fi
  fi
fi

# ===== Managed Expo app config, read when no ios or android folder exists yet =====
# EAS builds the native folders in the cloud, so the config is all there is to read. Native code stays NOT CHECKED.
if [ "$IS_RN" -eq 1 ] && [ "$NEEDS_NATIVE" -eq 1 ]; then
  EXPO_CFG=()
  for f in "$DIR/app.json" "$DIR/app.config.js" "$DIR/app.config.ts" "$DIR/app.config.mjs" "$DIR/app.config.cjs"; do
    if [ -f "$f" ]; then EXPO_CFG+=("$f"); fi
  done
  if [ "${#EXPO_CFG[@]}" -gt 0 ]; then
    EXPO_READ=1
    echo "Expo config. No ios or android folder, so only the app config was read for store checks."
    ex_cfg() { grep -Eqs -e "$1" "${EXPO_CFG[@]}"; }
    ex_dep() { grep -Eqs -e "$1" "$DIR/package.json" "${EXPO_CFG[@]}"; }
    if [ "$CMD_TARGET_ANDROID_ONLY" -eq 0 ]; then
      # The packages and their purpose strings come from data/guard-purpose-strings.json, read against the app config
      # as values. Without Python or the table, the camera and location modules are matched as text, as before.
      EXPO_ROWS=""
      if tool_ok python3 -c pass; then EXPO_ROWS="$(purpose_rows expo "${EXPO_CFG[@]}" 2>/dev/null)" || EXPO_ROWS=""; fi
      if printf '%s\n' "$EXPO_ROWS" | sees '^T	read$'; then
        package_purpose_findings "$EXPO_ROWS" high expo
      else
        if ex_dep '"(expo-camera|expo-image-picker|expo-barcode-scanner|react-native-vision-camera)"' && ! ex_cfg 'NSCameraUsageDescription|cameraPermission'; then
          finding high "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Camera module in the Expo app with no camera purpose string in the app config" "Set ios.infoPlist.NSCameraUsageDescription, or the plugin cameraPermission option, to a specific reason. The generic plugin default is a common 5.1.1 rejection."
        fi
        if ex_dep '"(expo-location|react-native-geolocation-service|@react-native-community/geolocation)"' && ! ex_cfg 'NSLocation[A-Za-z]*UsageDescription|location(WhenInUse|AlwaysAndWhenInUse|Always)Permission'; then
          finding high "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Location module in the Expo app with no location purpose string in the app config" "Set ios.infoPlist.NSLocationWhenInUseUsageDescription, or the plugin locationWhenInUsePermission option, to a specific reason."
        fi
      fi
      if ex_dep '"(@react-native-async-storage/async-storage|expo-file-system|expo-application|@react-native-firebase/[a-z-]+)"' && ! ex_cfg 'privacyManifests'; then
        finding medium "RN-PRIVACY-MANIFEST-MISSING" "Required-reason modules installed but the Expo app config sets no ios.privacyManifests" "Declare the accessed API categories and reasons under ios.privacyManifests, so the manifest EAS generates carries them."
      fi
    fi
    if [ "$CMD_TARGET_IOS_ONLY" -eq 0 ]; then
      # Only the permissions array counts. blockedPermissions removes a permission, it never adds one.
      EX_PERMS="$(cat "${EXPO_CFG[@]}" 2>/dev/null | tr -d '\n\r' | grep -oE "(^|[^A-Za-z])[\"']?permissions[\"']?[[:space:]]*:[[:space:]]*\\[[^]]*\\]")"
      # A JS or TS config may quote a key either way, or not at all.
      if printf '%s' "$EX_PERMS" | sees 'ACCESS_BACKGROUND_LOCATION' || ex_cfg "isAndroidBackgroundLocationEnabled[\"']?[[:space:]]*:[[:space:]]*true"; then
        finding critical "GOOGLE-PERM-BACKGROUND-LOCATION" "Background location requested in the Expo app config" "Justify with a core feature and prominent disclosure, or use foreground location."
      fi
      if printf '%s' "$EX_PERMS" | sees -E 'READ_SMS|SEND_SMS|RECEIVE_SMS|READ_CALL_LOG|WRITE_CALL_LOG'; then
        finding critical "GOOGLE-PERM-SMS-CALLLOG" "SMS or Call Log permission in the Expo app config" "Use the permissions declaration for an approved core use case, or drop it."
      fi
      if printf '%s' "$EX_PERMS" | sees 'MANAGE_EXTERNAL_STORAGE'; then
        finding critical "GOOGLE-PERM-ALL-FILES" "All files access in the Expo app config" "Use scoped storage. Request all files access only for a qualifying use case."
      fi
    fi
  fi
fi

# ===== Ionic / Capacitor / Cordova checks =====
# All three are Apple-side (4.2, UIWebView, iOS privacy manifest), IS_IOS-gated as above.
if [ "$IS_IONIC" -eq 1 ] && [ "$IOS_TARGET_ACTIVE" -eq 1 ]; then
  WRAPPER_COUNT="$( [ -s "$FILELIST" ] && tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIl -e 'WKWebView|loadRequest|Capacitor|Cordova' 2>/dev/null | wc -l | tr -d '[:space:]' || echo 0)"
  NATIVE_PLUGIN_COUNT="$( [ -s "$FILELIST" ] && tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIho -e '@capacitor/(push-notifications|status-bar|splash-screen|haptics|share|camera|local-notifications)|cordova-plugin-(statusbar|splashscreen|push)' 2>/dev/null | sort -u | wc -l | tr -d '[:space:]' || echo 0)"
  if [ "${WRAPPER_COUNT:-0}" -gt 0 ] && [ "${NATIVE_PLUGIN_COUNT:-0}" -lt 2 ]; then
    finding high "IONIC-4.2-THIN-WRAPPER" "WebView/Capacitor/Cordova present with fewer than 2 recognized native-feel plugins (status bar, splash screen, push, haptics)" "This is a heuristic proxy, not the actual Apple 4.2 test (features/content/UI beyond a repackaged website); review manually before treating it as a hard blocker. Add native Capacitor/Cordova plugins for status bar, splash transition, push, and haptics, or ship as an installable PWA to skip App Review entirely."
  fi
  if grep_has 'UIWebView'; then
    finding critical "IONIC-UIWEBVIEW-DEPRECATED" "Deprecated UIWebView symbol referenced (directly or via a stale plugin)" "Apple auto-rejects (ITMS-90809) any binary statically linking UIWebView. Update every Capacitor/Cordova plugin to a version using WKWebView; a stale plugin can pull this in even when app code never references it." src 'UIWebView'
  fi
  if grep_has '@capacitor/|Capacitor\.'; then
    if ! own_privacy_manifest; then
      finding high "IONIC-PRIVACY-MANIFEST-MISSING" "Capacitor/Cordova plugins present but no PrivacyInfo.xcprivacy" "Capacitor plugin manifest support is less standardized than Flutter's; verify each plugin wrapping a native SDK (camera, geolocation, ads) ships PrivacyInfo.xcprivacy, and add the app-level one." src '@capacitor/|Capacitor\.'
    fi
  fi
fi

# A privacy policy reference in the app: a policy URL, the words Privacy Policy in any common spelling, or the Japanese
# name. Shared by the Apple and Google Play checks so the two stores never disagree about the same source.
POLICY_RE='[Pp]rivacy[_ -]?[Pp]olicy|PRIVACY_POLICY|https?://[^"'"'"' )<>]*privacy|プライバシー(ポリシー|policy)'
# ===== iOS checks =====
# Gated like the framework checks, so an Android-only command never meets an Apple finding.
if [ "$IOS_TARGET_ACTIVE" -eq 1 ]; then
  use_scope apple
  if release_string_has 'localhost|127\.0\.0\.1|staging\.[a-z]|ngrok\.io'; then
    finding critical "APPLE-2.1-STAGING-BACKEND" "A release-build string points at localhost or a staging host" "Point the release build at the live production backend. A localhost/staging URL inside #if DEBUG or a comment is fine. this only flags strings the release build actually compiles." app_behavior 'localhost|127\.0\.0\.1|staging\.[a-z]|ngrok\.io'
  fi
  # Lower-camel names need a left boundary. CatalogInfo contains logIn but is not an account API.
  ACCOUNT_LOCATION="$(hit_file app_behavior '(^|[^[:alnum:]_])(signIn|logIn|createAccount|signUp)|SignIn|LogIn|CreateAccount|SignUp|LoginView|OAuth|FirebaseAuth')"
  if [ -n "$ACCOUNT_LOCATION" ] && ! impl_has 'deleteAccount|delete_account|account deletion|deleteUser'; then
    finding critical "APPLE-5.1.1-NO-ACCOUNT-DELETION" "Account creation found but no in app account deletion" "Add an in app account deletion flow (Apple 5.1.1(v))." path "$ACCOUNT_LOCATION"
  fi
  if code_has 'AVCaptureDevice|UIImagePickerController' && ! config_declares 'NSCameraUsageDescription'; then
    REPORTED_CAPS="$REPORTED_CAPS camera"; finding critical "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Camera used without NSCameraUsageDescription" "Add NSCameraUsageDescription with a specific reason." src 'AVCaptureDevice|UIImagePickerController'
  fi
  # An empty purpose string in any config format, read by the same parser. Without Python, the plists as before.
  purpose_load
  VAGUE_AT=""
  if [ "$PURPOSE_OK" -eq 1 ]; then
    VAGUE_AT="$(printf '%s\n' "$PURPOSE_ROWS" | awk -F '\t' '!done && $1 == "E" { print $3; done=1 }')"
  elif [ -s "$FILELIST" ] && grep -E '\.plist$' "$FILELIST" | tr '\n' '\0' | xargs -0 awk '
      /<key>NS[A-Za-z]*UsageDescription<\/key>/ { want=1; sub(/.*UsageDescription<\/key>/, "") }
      want && /[^ \t\r]/ { if ($0 ~ /^[ \t]*(<string>[ \t]*<\/string>|<string[ \t]*\/>)/) bad=1; want=0 }
      END { exit !bad }' 2>/dev/null; then
    VAGUE_AT="$(hit_file config 'UsageDescription')"
  fi
  if [ -n "$VAGUE_AT" ]; then
    finding high "APPLE-5.1.1-VAGUE-PURPOSE-STRING" "A usage description is empty" "Write what the data is used for in every NS...UsageDescription value. An empty value is not a declaration." path "$VAGUE_AT"
  fi
  if grep_has 'ImageSource\.camera|package:camera/' && ! config_declares 'NSCameraUsageDescription'; then
    REPORTED_CAPS="$REPORTED_CAPS camera"; finding critical "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Camera used through a Flutter plugin without NSCameraUsageDescription" "Add NSCameraUsageDescription with a specific reason to Info.plist." src 'ImageSource\.camera|package:camera/'
  fi
  if code_has 'CLLocationManager' && ! config_declares 'NSLocation[A-Za-z]*UsageDescription'; then
    REPORTED_CAPS="$REPORTED_CAPS location"; finding critical "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Location used without a location usage description" "Add the matching NSLocation usage description with a specific reason." src 'CLLocationManager'
  fi
  if code_has 'PHPhotoLibrary' && ! config_declares 'NSPhotoLibrary[A-Za-z]*UsageDescription'; then
    REPORTED_CAPS="$REPORTED_CAPS photos"; finding high "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Photos used without a photo library usage description" "Add NSPhotoLibraryUsageDescription with a specific reason." src 'PHPhotoLibrary'
  fi
  if code_has 'CNContactStore' && ! config_declares 'NSContactsUsageDescription'; then
    REPORTED_CAPS="$REPORTED_CAPS contacts"; finding high "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Contacts used without NSContactsUsageDescription" "Add NSContactsUsageDescription with a specific reason." src 'CNContactStore'
  fi
  # A Flutter, React Native or Capacitor package whose own page asks for a purpose string (issue A4). The package
  # table lists only pages that were read; a capability the native checks above already reported is not repeated.
  if [ "$IS_FLUTTER" -eq 1 ] || [ "$IS_RN" -eq 1 ] || [ "$IS_IONIC" -eq 1 ]; then
    purpose_load
    if [ "$PURPOSE_OK" -ne 1 ]; then
      mark_incomplete "the purpose strings the app's packages need were not checked without Python 3"
    elif ! printf '%s\n' "$PURPOSE_ROWS" | sees '^T	read$'; then
      mark_incomplete "the purpose strings the app's packages need were not checked, because data/guard-purpose-strings.json was not found or could not be read beside the guard"
    else
      package_purpose_findings "$PURPOSE_ROWS" critical native
    fi
  fi
  if grep_has 'FacebookLogin|GoogleSignIn|GIDSignIn|LoginWithFacebook'; then
    grep_has 'SignInWithApple|ASAuthorizationAppleIDProvider' || finding high "APPLE-4.8-SOCIAL-LOGIN-ONLY" "Third party social login without Sign in with Apple" "Add Sign in with Apple or an equal privacy preserving login (Apple 4.8)." src 'FacebookLogin|GoogleSignIn|GIDSignIn|LoginWithFacebook'
  fi
  # Hide My Email relay addresses now also come from private.icloud.com (Apple news 1ptvdtcm, corrected 24 Aug 2026).
  if grep_has 'privaterelay\.appleid\.com' && ! grep_has 'private\.icloud\.com'; then
    finding critical "APPLE-4.0-SIWA-RELAY-DOMAIN" "Sign in with Apple relay allowlist accepts only privaterelay.appleid.com" "Accept private.icloud.com as well, everywhere relay addresses are validated or allowlisted." src 'privaterelay\.appleid\.com'
  fi
  # Age assurance. a parent can withdraw consent, Apple then blocks launch. the app must handle RESCIND_CONSENT.
  if grep_has 'DeclaredAgeRange|AgeRangeService' && ! grep_has 'RESCIND_CONSENT|rescindConsent'; then
    finding high "APPLE-5.1.1-RESCIND-CONSENT-UNHANDLED" "Declared Age Range used without RESCIND_CONSENT handling" "Handle the RESCIND_CONSENT server notification, revoke the minor session and consent-scoped data, and build with the iOS 26.2 SDK or later." src 'DeclaredAgeRange|AgeRangeService'
  fi
  # The no-entitlement external purchase link is a US-storefront carve-out only. everywhere else it is still 3.1.1.
  if grep_has 'ExternalPurchaseLink|external-purchase-link|openExternalPurchaseLink' && ! grep_has 'Storefront|storefront|countryCode'; then
    finding high "APPLE-3.1.1-EXTERNAL-LINK-REGION-GATING" "External purchase link is not gated on the storefront" "Show the link only on the US storefront (or where you hold the entitlement). gate on Storefront.current or countryCode." src 'ExternalPurchaseLink|external-purchase-link|openExternalPurchaseLink'
  fi
  # On-Demand Resources are deprecated from the 27 OS family (WWDC26).
  if grep_has 'NSBundleResourceRequest|OnDemandResources|on-demand-resource'; then
    finding high "APPLE-ODR-DEPRECATED-27" "On-Demand Resources in use, deprecated starting iOS 27" "Migrate tagged resources to the Background Assets framework." src 'NSBundleResourceRequest|OnDemandResources|on-demand-resource'
  fi
  # A Podfile has no extension, so it is outside the source list. Read it directly.
  podfile_below_ios13() {
    [ -n "$(find "$DIR" -maxdepth 4 \( -type d \( -path '*/.github/hooks/launchtower' -o -path '*/.github/hooks/storegate' -o -name Pods -o -name node_modules \) -prune \) -o -name Podfile -type f -print 2>/dev/null \
      | head -5 | while IFS= read -r pf; do grep -Eq "^[[:space:]]*platform[[:space:]]+:ios,[[:space:]]*.(8|9|10|11|12)([.][0-9]+)*." "$pf" && echo hit; done)" ]
  }
  # App Store Connect refuses uploads that target below iOS 13 (Upcoming Requirements page).
  pbx_below_ios13() {  # reads the app target's build settings, never a framework's or a test bundle's
    [ -s "$FILELIST" ] || return 1
    local pf
    pf="$(grep -E '[.]xcodeproj/project[.](pbxproj|xcproj)$' "$FILELIST")"
    [ -n "$pf" ] || return 1
    # The target is read only through Python. Without it the check did not run, and the run must not say complete.
    if ! tool_ok python3 -c pass; then
      mark_incomplete "the iOS deployment target in project.pbxproj was not read, because Python 3 is not available"
      return 1
    fi
    printf '%s\n' "$pf" | tr '\n' '\0' | xargs -0 python3 -c "$(cat <<'PBXPY'
import re
import sys

BLOCK_RE = re.compile(
    r"isa = XCBuildConfiguration;.*?buildSettings = \{(.*?)\n\s*\};", re.S
)
DT_RE = re.compile(
    r"IPHONEOS_DEPLOYMENT_TARGET(?:\[[^\]]*\])?\s*=\s*\"?([0-9]+)(?:\.[0-9]+)*\"?\s*;"
)
DEPENDENCY_MARKERS = (
    "SKIP_INSTALL = YES",
    "DYLIB_INSTALL_NAME_BASE",
    "TEST_HOST",
    "BUNDLE_LOADER",
    "MACH_O_TYPE",
    "TEST_TARGET_NAME",
)


def below(settings):
    return [int(v) < 13 for v in DT_RE.findall(settings)]


# The JSON project file of Xcode 27, one build-settings object at a time, in the notation read above. bash 3.2 counts the
# quotes of this here-document, so a quote inside a pattern is written \x22.
TEXT = r"\x22(?:[^\x22\\]|\\.)*\x22"
JSON_BLOCK_RE = re.compile(r"\x22build-settings\x22\s*:\s*\{((?:[^{}\x22]|" + TEXT + r")*)\}")
JSON_ROW_RE = re.compile(r"\x22([A-Z][A-Za-z0-9_]*(?:\[[^\]]*\])?)\x22\s*:\s*\x22((?:[^\x22\\]|\\.)*)\x22")


def blocks(path, text):
    if path.endswith(".xcproj"):
        return ["\n".join(f"{k} = {v};" for k, v in JSON_ROW_RE.findall(b)) for b in JSON_BLOCK_RE.findall(text)]
    return BLOCK_RE.findall(text)


for path in sys.argv[1:]:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        continue
    app, project = [], []
    for settings in blocks(path, text):
        flags = below(settings)
        if not flags:
            continue
        if "PRODUCT_BUNDLE_IDENTIFIER" in settings or "PRODUCT_NAME" in settings:
            if not any(marker in settings for marker in DEPENDENCY_MARKERS):
                app.extend(flags)
        else:
            project.extend(flags)
    # An app target that sets its own floor decides. Otherwise the project-level value is inherited.
    if (app and any(app)) or (not app and any(project)):
        sys.exit(0)
sys.exit(1)
PBXPY
)" 2>/dev/null
  }
  xcconfig_below_ios13() {
    [ -s "$FILELIST" ] || return 1
    [ -n "$(grep '[.]xcconfig$' "$FILELIST" | grep -viE '(test|framework|pods)' | tr '\n' '\0' | xargs -0 grep -EIls -e 'IPHONEOS_DEPLOYMENT_TARGET(\[[^]]*\])?[[:space:]]*=[[:space:]]*"?(8|9|10|11|12)(\.[0-9]+)*"?[[:space:]]*(;|//|$)|platform[[:space:]]+:ios,[[:space:]]*.(8|9|10|11|12)(\.[0-9]+)*.' 2>/dev/null)" ]
  }
  if podfile_below_ios13 || pbx_below_ios13 || xcconfig_below_ios13; then
    finding high "APPLE-MIN-DEPLOYMENT-TARGET-IOS13" "iOS deployment target below iOS 13" "Raise the app target IPHONEOS_DEPLOYMENT_TARGET and the Podfile platform to 13.0 or later. A lower target on a dependency or test target alone is fine. App Store Connect refuses uploads that target an earlier iOS." src 'IPHONEOS_DEPLOYMENT_TARGET(\[[^]]*\])?[[:space:]]*=[[:space:]]*"?(8|9|10|11|12)(\.[0-9]+)*"?[[:space:]]*(;|//|$)|platform[[:space:]]+:ios,[[:space:]]*.(8|9|10|11|12)(\.[0-9]+)*.'
  fi
  # App Review runs on an IPv6-only NAT64 network (2.5.5). IPv4-only socket calls fail there.
  # C, C++ and Objective-C++ sit outside the shared source list, so read the app's own ones here.
  native_ipv4_only() {
    [ -n "$(find "$DIR" -maxdepth 8 \( -type d \( -path '*/.github/hooks/launchtower' -o -path '*/.github/hooks/storegate' -o -name Pods -o -name node_modules -o -name vendor -o -name Vendor -o -name ThirdParty -o -name third_party -o -name external -o -name External -o -name Carthage -o -name build -o -name .git \) -prune \) \
      -o -type f \( -name '*.c' -o -name '*.cpp' -o -name '*.cc' -o -name '*.mm' \) -print 2>/dev/null | head -2000 \
      | tr '\n' '\0' | xargs -0 grep -EIls -e '(^|[^A-Za-z0-9_])(inet_addr|inet_aton|gethostbyname)[[:space:]]*\(' 2>/dev/null)" ]
  }
  if native_ipv4_only || grep_has '(^|[^A-Za-z0-9_])(inet_addr|inet_aton|gethostbyname)[[:space:]]*\('; then
    finding medium "APPLE-2.5.5-IPV4-ONLY-NETWORKING" "IPv4-only socket API in use" "Replace inet_addr, inet_aton and gethostbyname with getaddrinfo or Network.framework, and test on an IPv6-only NAT64 network (Mac Internet Sharing, Create NAT64 Network)." src '(^|[^A-Za-z0-9_])(inet_addr|inet_aton|gethostbyname)[[:space:]]*\('
  fi
  # 5.1.3(ii). personal health information may not be stored in iCloud.
  if grep_has 'HKHealthStore' && grep_has 'NSUbiquitousKeyValueStore|CKContainer|CKDatabase|NSPersistentCloudKitContainer|cloudKitContainerOptions'; then
    finding medium "APPLE-5.1.3-HEALTH-DATA-ICLOUD" "HealthKit and iCloud storage in the same app" "Confirm no HealthKit or other health data is written to iCloud, CloudKit or iCloud key-value storage (5.1.3(ii)). Keep health data on device or in a compliant backend you control." src 'NSUbiquitousKeyValueStore|CKContainer|CKDatabase|NSPersistentCloudKitContainer|cloudKitContainerOptions'
  fi
  # Since September 2026 the social media capability question gates every submission (Apple news 0d2gpmml).
  if grep_has 'newsFeed|NewsFeed|followers|chatRoom|ChatRoom|DirectMessage|liveStream|LiveStream'; then
    finding medium "APPLE-2.3.6-SOCIAL-MEDIA-DECLARATION" "Social features detected, confirm the social media capability declaration in App Store Connect" "Answer the social media question before submitting. it sets a 13+ minimum and requires Declared Age Range for under-13 users." src 'newsFeed|NewsFeed|followers|chatRoom|ChatRoom|DirectMessage|liveStream|LiveStream'
  fi
  # Match the tracking SDKs by their own type names / imports, never the bare words "Adjust" or
  # "Branch", which collide with ordinary English ("Adjust times", a git branch) and false-flag a
  # tracking SDK that is not present.
  if grep_has 'AppsFlyerLib|import AppsFlyer|AdjustConfig|AdjustEvent|import Adjust[^A-Za-z]|BranchEvent|BranchUniversalObject|import Branch[^A-Za-z]|FBSDKCoreKit|FBSDKLogin|ASIdentifierManager|advertisingIdentifier'; then
    ATT_MISS=""
    config_declares 'NSUserTrackingUsageDescription|userTrackingPermission' || ATT_MISS="NSUserTrackingUsageDescription in Info.plist or the build settings"
    impl_has 'requestTrackingAuthorization|requestTrackingPermission' || ATT_MISS="${ATT_MISS:+$ATT_MISS and }the ATTrackingManager.requestTrackingAuthorization call"
    [ -z "$ATT_MISS" ] || finding high "APPLE-5.1.2-MISSING-ATT" "Tracking SDK without App Tracking Transparency, missing $ATT_MISS" "Call the ATT prompt and add NSUserTrackingUsageDescription, both are required (Apple 5.1.2)." src 'AppsFlyerLib|import AppsFlyer|AdjustConfig|AdjustEvent|import Adjust[^A-Za-z]|BranchEvent|BranchUniversalObject|import Branch[^A-Za-z]|FBSDKCoreKit|FBSDKLogin|ASIdentifierManager|advertisingIdentifier'
  fi
  if grep_has 'Stripe|PayPalCheckout|braintree|razorpay'; then
    grep_has "StoreKit|SKProduct|Product\.purchase|$XPLAT_IAP" || finding critical "APPLE-3.1.1-EXTERNAL-PAYMENT" "External payment SDK without StoreKit" "Route digital goods through in app purchase unless the app is a documented exempt category (Apple 3.1.1)." src 'Stripe|PayPalCheckout|braintree|razorpay'
  fi
  if grep_has 'api\.openai\.com|anthropic|generativelanguage|chat/completions'; then
    finding medium "APPLE-5.1.2-AI-NO-CONSENT-MODAL" "Third party AI integration detected" "If personal data is sent, show a consent modal naming the AI provider and data types (Apple 5.1.2)." src 'api\.openai\.com|anthropic|generativelanguage|chat/completions'
  fi
  # The same policy reference as Google Play: a policy URL, a "Privacy Policy" label (SwiftUI Link) or the Japanese name.
  if ! grep_has "$POLICY_RE"; then
    finding high "APPLE-5.1.1-MISSING-PRIVACY-POLICY" "No privacy policy reference found in sources" "Publish a privacy policy, link it in App Store Connect, and reach it from inside the app."
  fi
  if grep_has 'UserDefaults\.standard'; then
    if grep_has 'token|password|credential|secret|jwt' && ! grep_has 'Keychain|SecItemAdd|SecItemUpdate'; then
      finding high "BOTH-SECURE-STORAGE" "Plain UserDefaults storage is used for sensitive credentials" "Store access tokens and sensitive credentials in iOS Keychain instead." src 'token|password|credential|secret|jwt'
    fi
  fi
  # Provisioning tools may contain a plist template that the app never uses.
  if config_has 'CFBundleURLSchemes'; then
    if ! grep_has 'apple-app-site-association'; then
      finding high "BOTH-UNSAFE-DEEPLINK" "Custom URL deep link schemes declared without Universal Links configuration" "Configure Universal Links (iOS) using apple-app-site-association verification to prevent URL hijacking." config 'CFBundleURLSchemes'
    fi
  fi
  # Privacy manifest, the top modern Apple upload rejection since 2024
  if grep_has 'Firebase|Alamofire|UserDefaults|@AppStorage|systemUptime|FileManager\.default|ProcessInfo'; then
    if ! own_privacy_manifest; then
      finding critical "APPLE-PRIVACY-MANIFEST-MISSING" "Required reason APIs or SDKs present but no PrivacyInfo.xcprivacy" "Add a privacy manifest with approved reason codes and tracking domains, and confirm each SDK ships its signed manifest." src 'Firebase|Alamofire|UserDefaults|@AppStorage|systemUptime|FileManager\.default|ProcessInfo'
    fi
  fi

  # A manifest that exists can still be internally inconsistent. Apple validates
  # these keys at upload and rejects by email (ITMS-91xxx) after processing, so
  # the binary installs from TestFlight and is still barred from review.
  MANIFEST_VALIDATOR="$(resolve_helper validate-privacy-manifest.py || true)"
  CONTEXT_HELPER="$(resolve_helper guard-context.py || true)"
  if grep '/PrivacyInfo[.]xcprivacy$' "$FILELIST" | sees .; then
    if [ -n "$MANIFEST_VALIDATOR" ] && tool_ok python3 -c pass; then
      while IFS= read -r manifest; do
        [ -n "$manifest" ] || continue
        MANIFEST_RESULT="$(python3 "$MANIFEST_VALIDATOR" "$manifest" 2>/dev/null)"; MANIFEST_RC=$?
        if [ "$MANIFEST_RC" -gt 2 ] || { [ "$MANIFEST_RC" -ne 0 ] && [ -z "$MANIFEST_RESULT" ]; }; then
          mark_incomplete "privacy manifest validator failed for $manifest"
        fi
        while IFS="$(printf '\t')" read -r sev id msg; do
          if [ -z "$id" ] || [ -z "$msg" ]; then
            [ -n "$sev$id$msg" ] && mark_incomplete "invalid privacy validator output for $manifest"
            continue
          fi
          case "$sev" in critical|high|medium) ;; *) mark_incomplete "invalid privacy validator output for $manifest"; continue ;; esac
          # TN3181 rejects the empty array. A Launch Tower profile on this machine can register this file in
          # privacy_manifest_sources, the step that removes the key when the app is packaged. That is a
          # declaration, not proof, so the finding stays as a review item until a signed IPA shows it.
          LEDGER_ROW=""
          if [ "$id" = APPLE-MANIFEST-API-TYPES-EMPTY ] && [ -n "$CONTEXT_HELPER" ]; then
            LEDGER_ROW="$(python3 "$CONTEXT_HELPER" ledger "$manifest" 2>/dev/null | awk -F '\t' '$1 == "declared" && NF == 3 { print $2 "\t" $3; exit }')"
          fi
          if [ -n "$LEDGER_ROW" ]; then
            finding high "$id" "$msg Launch Tower profile ${LEDGER_ROW%%$'\t'*} declares this key removed at packaging (${LEDGER_ROW#*$'\t'}), not yet checked in a signed IPA." "Build the signed IPA and run python3 delivery/launchtower.py resume ${LEDGER_ROW%%$'\t'*} --prepare, which compares the packaged manifest with this file minus the empty key (TN3181). Reference. https://developer.apple.com/documentation/technotes/tn3181-debugging-invalid-privacy-manifest"
            continue
          fi
          finding "$sev" "$id" "$msg" "Correct the privacy manifest so its keys agree, then rebuild. Reference. https://developer.apple.com/documentation/bundleresources/privacy_manifest_files"
        done <<MANIFEST_RESULTS
$MANIFEST_RESULT
MANIFEST_RESULTS
      done < <(grep '/PrivacyInfo[.]xcprivacy$' "$FILELIST")
    else
      mark_incomplete "privacy manifest validator or working python3 unavailable"
      finding medium "APPLE-MANIFEST-VALIDATOR-UNAVAILABLE" "Privacy manifest internals were not validated because the bundled validator or working python3 is missing" "Install python3 and reinstall Launch Tower with its scripts payload, then run the guard again."
    fi
  fi
  [ "$IS_UNITY" -eq 1 ] || config_declares 'ITSAppUsesNonExemptEncryption' blob || finding high "APPLE-EXPORT-COMPLIANCE-MISSING" "ITSAppUsesNonExemptEncryption not set" "Set it in Info.plist or the build stalls in Missing Compliance and never reaches review."
  # Native StoreKit keeps the original restore list. A plugin's own restore call only counts for a plugin app.
  RESTORE_RE='restorePurchases|restoreCompletedTransactions|AppStore\.sync|Restore Purchases'
  grep_has 'SKProduct|Product\.purchase|StoreKit' || RESTORE_RE="$RESTORE_RE|RestorePurchases|restoreTransactions|RestoreTransactions|getAvailablePurchases|queryPastPurchases"
  if grep_has "SKProduct|Product\\.purchase|StoreKit|$XPLAT_IAP"; then
    grep_has "$RESTORE_RE" || finding high "APPLE-RESTORE-PURCHASES-MISSING" "In-app purchases without a Restore Purchases control" "Add a visible Restore Purchases control. Required for non consumables." src "SKProduct|Product\\.purchase|StoreKit|$XPLAT_IAP"
  fi
  if grep_has 'deleteAccount|delete account'; then
    grep_has 'mailto:|deactivate' && finding high "APPLE-ACCOUNT-DELETION-WEAK" "Account removal may be deactivate or mailto only" "Provide genuine in app deletion of the account and its data, not a deactivate or external form." src 'mailto:|deactivate'
  fi
  if grep_has 'fixed-odds|betting'; then
    finding critical "APPLE-GAMBLING-BRAZIL-LICENSE" "Fixed-odds or betting keyword detected in sources" "Provide a valid fixed-odds betting license from the Secretariat of Prizes and Bets (SPA) in App Review Info, set age rating to A18, and submit a new version to trigger verification (Apple policy May 8, 2026)." src 'fixed-odds|betting'
  fi
  if grep_has 'Image\('; then
    if ! grep_has 'accessibilityLabel|accessibilityIdentifier|accessibilityHidden|accessibilityElement'; then
      finding medium "APPLE-ACCESSIBILITY-VOICEOVER" "SwiftUI Image or UIKit component without VoiceOver accessibility attribute" "Provide an accessibilityLabel or use decorative initializers (Apple Design - Accessibility)." src 'Image\('
    fi
  fi
  if grep_has '\.system\(size:'; then
    finding medium "APPLE-ACCESSIBILITY-DYNAMICTYPE" "Hardcoded system font size detected" "Use relative SwiftUI font styles or preferredFont APIs to support Dynamic Type (Apple Design - Accessibility)." src '\.system\(size:'
  fi
  if grep_has 'withAnimation|UIView\.animate'; then
    if ! grep_has 'isReduceMotionEnabled|accessibilityReduceMotion'; then
      finding medium "APPLE-ACCESSIBILITY-REDUCEMOTION" "Animations implemented without checking Reduce Motion" "Respect the Reduce Motion accessibility setting before executing complex custom animations (Apple Design - Accessibility)." src 'withAnimation|UIView\.animate'
    fi
  fi
  if grep_has 'UIColor\(\s*red:'; then
    if ! grep_has 'isDarkerSystemColorsEnabled|darkerSystemColors'; then
      finding medium "APPLE-ACCESSIBILITY-COLORCONTRAST" "Raw RGB UIColor without system dynamic color or high contrast checks" "Utilize dynamic named asset colors or check isDarkerSystemColorsEnabled (Apple Design - Accessibility)." src 'UIColor\(\s*red:'
    fi
  fi
  # No haptics check. Apple's HIG asks to make haptics optional and not to overuse them, and names no tap or
  # button that needs one (Playing haptics, Accessibility, read 2026-12-10). scripts/accessibility-audit.py keeps
  # APPLE-ACCESSIBILITY-HAPTICS as a low advisory.
  if grep_has 'focusable'; then
    if ! grep_has 'FocusState|focused'; then
      finding medium "APPLE-ACCESSIBILITY-KEYBOARD" "Focusable controls declared without focus state tracking" "Support physical keyboards with FocusState tracking (Apple Design - Accessibility)." src 'focusable'
    fi
  fi
  finding medium "APPLE-2.3-AGE-RATING-2026" "Verify the 2026 age rating questionnaire" "Answer the updated age rating questions (13 plus, 16 plus, 18 plus) in App Store Connect."
  if ! grep_has 'NSPrivacyCollectedDataTypes|privacyNutritionLabels|privacy-nutrition-labels'; then
    PERSONAL_DATA="$(personal_data_location)"
    if [ -n "$PERSONAL_DATA" ]; then
      finding high "APPLE-PRIVACY-NUTRITION-LABELS" "Missing Privacy Nutrition Labels data type declarations" "Update the app privacy manifest (PrivacyInfo.xcprivacy) with NSPrivacyCollectedDataTypes (an empty array when the app collects nothing) and complete corresponding Nutrition Labels in App Store Connect." path "$PERSONAL_DATA"
    fi
  fi
  use_scope all
fi

# ===== Android checks =====
if [ "$IS_AND" -eq 1 ]; then
  use_scope android
  ANDROID_PERMISSIONS_PARSED=0
  if ANDROID_PERMISSION_ROWS="$(android_permission_rows 2>/dev/null)"; then
    ANDROID_PERMISSIONS_PARSED=1
  else
    mark_incomplete "Android permission declarations could not be parsed; inspect the merged release manifest"
  fi
  # Read from the parsed declarations, as all files access is, so a commented line or tools:node="remove" is no grant.
  BG_LOCATION_LOCATION="$(android_permission_location 'android[.]permission[.]ACCESS_BACKGROUND_LOCATION')"
  if [ -n "$BG_LOCATION_LOCATION" ]; then
    finding critical "GOOGLE-PERM-BACKGROUND-LOCATION" "Background location permission declared" "Justify with a core feature and prominent disclosure, or use foreground location." path "$BG_LOCATION_LOCATION"
  fi
  ALL_FILES_LOCATION="$(android_permission_location 'android[.]permission[.]MANAGE_EXTERNAL_STORAGE')"
  if [ -n "$ALL_FILES_LOCATION" ]; then
    finding critical "GOOGLE-PERM-ALL-FILES" "All files access declared" "Use scoped storage. Request all files access only for a qualifying use case." path "$ALL_FILES_LOCATION"
  fi
  SMS_LOCATION="$(android_permission_location 'android[.]permission[.](READ_SMS|SEND_SMS|RECEIVE_SMS|READ_CALL_LOG|WRITE_CALL_LOG)')"
  if [ -n "$SMS_LOCATION" ]; then
    finding critical "GOOGLE-PERM-SMS-CALLLOG" "SMS or Call Log permission declared" "Use the permissions declaration for an approved core use case, or drop it." path "$SMS_LOCATION"
  fi
  if grep_has 'BIND_ACCESSIBILITY_SERVICE|AccessibilityService'; then
    finding critical "GOOGLE-PERM-ACCESSIBILITY-MISUSE" "AccessibilityService present" "Use it only for genuine accessibility and declare the use, or remove it." src 'BIND_ACCESSIBILITY_SERVICE|AccessibilityService'
  fi
  if grep_has 'Stripe|PayPal|braintree|razorpay'; then
    grep_has "BillingClient|com\.android\.billingclient|$XPLAT_IAP" || finding critical "GOOGLE-PLAY-BILLING" "External payment without Play Billing" "Use Play Billing for in app digital goods." src 'Stripe|PayPal|braintree|razorpay'
  fi
  # Payments policy exception is literal. only a tax-exempt charity may take donations outside Play
  # billing (AnkiDroid, August 2026). A donate link to a funding platform is a Payments violation.
  DONATION_RE='opencollective\.com|ko-fi\.com|patreon\.com|buymeacoffee\.com|github\.com/sponsors|liberapay\.com|paypal\.com/donate'
  if grep_has "$DONATION_RE"; then
    DONATION_LOCATION="$(donation_link_location "$DONATION_RE")"
    if [ -n "$DONATION_LOCATION" ]; then
      finding high "GOOGLE-PAYMENTS-DONATION-LINK" "In-app donation link to a payment page outside Play billing" "Remove the donation entry point from the Play build or sell it through Play billing. Only a tax-exempt charity (501(c)(3)-class) may bypass Play billing, Google rejects 501(c)(6) and unincorporated projects (Payments policy)." path "$DONATION_LOCATION"
    fi
  fi
  # Since 3 August 2026 the developer bears chargeback costs. An app on Play billing that never
  # handles the refund-review notification loses every fraudulent dispute by default.
  # New apps and updates need Play Billing Library 8 or later since 31 August 2026 (deprecation ladder, extension to 1 November 2026).
  BILLING_MAJOR="$(grep -E '/build\.gradle(\.kts)?$' "$FILELIST" | tr '\n' '\0' | xargs -0 grep -hoE 'com\.android\.billingclient:billing(-ktx)?:[0-9]+' 2>/dev/null | grep -oE '[0-9]+$' | sort -n | tail -1)"
  if [ -n "$BILLING_MAJOR" ] && [ "$BILLING_MAJOR" -lt 8 ]; then
    finding critical "GOOGLE-PLAY-BILLING-V8-REQUIRED" "Play Billing Library $BILLING_MAJOR.x, new apps and updates need version 8 or later since 31 August 2026" "Upgrade com.android.billingclient:billing to 8.x, or request the Play Console extension available until 1 November 2026." src 'billingclient'
  fi
  if grep_has 'BillingClient|com\.android\.billingclient'; then
    grep_has 'PendingRefundReviewNotification|[Rr]eview[Rr]efund' || finding medium "GOOGLE-PLAY-CHARGEBACK-LIABILITY" "Play billing without chargeback dispute handling" "Handle PendingRefundReviewNotification and call the Review Refund API within 24 hours with the refund preference and usage evidence (Play Console Help answer 17068375)." src 'BillingClient|com\.android\.billingclient'
  fi
  # From 30 September 2026 regulated categories must publish from an organization account with a D-U-N-S number.
  if grep_has 'VpnService|HealthConnect|health\.connect|BankAccount|cryptocurrency'; then
    finding high "GOOGLE-ORG-REGISTRATION-REQUIRED" "Regulated-category signals (VPN, health, finance), organization account required from 30 Sep 2026" "Publish from an organization account with a D-U-N-S number matching the Dun and Bradstreet profile (Play Console Help 10788890)." src 'VpnService|HealthConnect|health\.connect|BankAccount|cryptocurrency'
  fi
  # Geofencing is no longer an approved foreground-service use case for API 37 targets (Play Console Help 16965181).
  if grep_has 'FOREGROUND_SERVICE_LOCATION' && grep_has '[Gg]eofenc'; then
    finding high "GOOGLE-FGS-GEOFENCE-REMOVED" "Foreground service used for geofencing" "Move to the Geofence API (GeofencingClient) and drop FOREGROUND_SERVICE_LOCATION if geofencing was its only use." src '[Gg]eofenc'
  fi
  # Random or anonymous chat is now in scope of Age-Restricted, Families, and Child Safety Standards (26 Aug 2026).
  if grep_has '[Rr]andom chat|[Aa]nonymous chat|chat with strangers|Omegle' && ! grep_has 'ageGate|minorBlock|csae'; then
    finding critical "GOOGLE-ANON-CHAT-MINOR-BLOCK" "Random or anonymous chat without minor blocking and child-safety standards" "Enable Play Console minor blocking, exclude children from the target audience, publish CSAE standards, add in-app reporting and a child-safety contact." src '[Rr]andom chat|[Aa]nonymous chat|chat with strangers|Omegle'
  fi
  # Generative image or video apps need NCII controls and a full-access test account (Android Developers Blog, 25 Aug 2026).
  if grep_has 'generateImage|imageGeneration|text-to-image|faceSwap|stable-diffusion' && ! grep_has '[Mm]oderation|safetyClassifier|contentFilter'; then
    finding high "GOOGLE-GENAI-NCII-CONTROLS" "Generative image or video feature without moderation controls" "Add input and output moderation for intimate and deepfake content, document tested safety prompts, and give the reviewer a full-access test account." src 'generateImage|imageGeneration|text-to-image|faceSwap|stable-diffusion'
  fi
  # From February 2027 release builds must be R8-optimized (25 percent minimum coverage, Play Console Help 17492799).
  R8_ON=0
  while IFS= read -r g; do
    grep -qE '(isMinifyEnabled|minifyEnabled)[[:space:]=]+true' "$g" 2>/dev/null && { R8_ON=1; break; }
  done < <(find_tree -type f \( -name '*.gradle' -o -name '*.kts' \) -print)
  if [ "$R8_ON" -eq 0 ] && [ "$IS_UNITY" -eq 0 ] && [ "$IS_MAUI" -eq 0 ]; then
    # Google applies it from 15 February 2027, and only to apps with more than 10 MB of DEX code (Play Console Help
    # 18852573, read 2026-12-12). The guard cannot see the DEX size, so this is medium and a reminder, not a blocker.
    finding medium "ANDROID-R8-OPTIMIZATION-MISSING" "No release build type with minifyEnabled true" "Check the DEX size in Play Console's app bundle explorer. If it is over 10 MB, enable R8 (isMinifyEnabled = true, isShrinkResources = true) in the release build type before 15 February 2027."
  fi
  # From April 2027 sign-in apps must restore sign-in state on a new device (Restore Credentials API).
  if grep_has 'signInWith|CredentialManager|FirebaseAuth|LoginActivity' && ! grep_has 'RestoreCredential'; then
    finding medium "ANDROID-RESTORE-CREDENTIALS-REQUIRED" "Sign-in present without Restore Credentials integration" "Create a restore credential on sign-in and restore it after device transfer (Play technical quality requirement, April 2027)." src 'signInWith|CredentialManager|FirebaseAuth|LoginActivity'
  fi
  if grep_has 'firebase-analytics|com\.google\.android\.gms\.ads|appsflyer|com\.adjust|com\.facebook'; then
    finding high "GOOGLE-DATASAFETY-MISMATCH" "Analytics or ad SDK present. Verify the Data Safety form" "Declare every collection and sharing accurately. Data Safety mismatch is the top Google rejection." src 'firebase-analytics|com\.google\.android\.gms\.ads|appsflyer|com\.adjust|com\.facebook'
  fi
  # An in-app policy is a link (a URL string, a WebView or an Intent opening it) or the text itself. Google asks for it
  # inside the app as well as on the listing (Play Console Help answer/10144311), so a listing URL alone does not clear this.
  if ! grep_has "$POLICY_RE"; then
    finding high "GOOGLE-MISSING-PRIVACY-POLICY" "No privacy policy inside the app" "Google requires the policy link or text inside the app as well as on the Play Console listing (Play Console Help answer 10144311). Add a screen, such as Settings or Help, that opens the policy URL or shows its text, then rebuild and upload a new release. Setting the URL on the listing alone does not fix this."
  fi
  # Application module/variant SDKs are checked individually. Comments, library
  # targets and a newer sibling can never conceal an old release target.
  TSDK=""; SDK_HELPER="$(resolve_helper android-target-sdk.py || true)"
  if [ -n "$ARTIFACT_ANDROID_SDK" ] && [ "${DIR%/}" = "$PROJECT_ROOT" ]; then
    TSDK="$ARTIFACT_ANDROID_SDK"
    if [ "$TSDK" -lt 36 ]; then
      finding critical "GOOGLE-TARGET-API" "The selected Android release artifact targets API $TSDK, below the API 36 phone app floor" "Build and verify the intended release with a supported target SDK."
    fi
  fi
  if [ -n "$SDK_HELPER" ] && tool_ok python3 -c pass; then
    SDK_RESULT="$(python3 "$SDK_HELPER" "$FILELIST" 2>/dev/null)"; SDK_RC=$?
    if [ "$SDK_RC" -ne 0 ] || [ -z "$SDK_RESULT" ]; then
      mark_incomplete "Android target SDK analysis failed"
    else
      while IFS="$(printf '\t')" read -r kind value detail; do
        # read collapses empty tab fields, so unknown reasons are in value.
        case "$kind" in
          resolved)
            case "$value" in ''|*[!0-9]*) mark_incomplete "invalid Android target SDK analysis output"; continue ;; esac
            if [ -z "$TSDK" ] || [ "$value" -gt "$TSDK" ]; then TSDK="$value"; fi
            if [ "$value" -lt 36 ]; then
              finding critical "GOOGLE-TARGET-API" "targetSdk is $value in $detail, below the API 36 floor Play enforces for new apps and updates since 31 August 2026" "Target API 36 or higher (Wear OS and Automotive 35, TV and XR 34), or request the Play Console extension available until 1 November 2026." src 'targetSdk'
            fi ;;
          unknown)
            # An artifact supplies the effective SDK only for its selected release.
            # Keep source warnings, including resolved lower SDKs in other variants.
            if [ -z "$ARTIFACT_ANDROID_SDK" ] || [ "${DIR%/}" != "$PROJECT_ROOT" ]; then
              mark_incomplete "Android target SDK unresolved: $value${detail:+ $detail}"
            fi
            finding medium "GOOGLE-TARGET-API-UNCHECKED" "Release target SDK was not statically verified: $value${detail:+ $detail}" "Inspect each application's resolved release variant or export its native configuration; expressions and convention plugins require explicit verification." ;;
          *) mark_incomplete "invalid Android target SDK analysis output" ;;
        esac
      done <<SDK_RESULTS
$SDK_RESULT
SDK_RESULTS
    fi
  else
    mark_incomplete "Android target SDK helper or working python3 unavailable"
    finding medium "GOOGLE-TARGET-API-UNCHECKED" "Release target SDK could not be checked without the bundled helper and working python3" "Install python3 and reinstall Launch Tower with its scripts payload, then run the guard again."
  fi
  # Android 17 (API 37) targets. contacts picker, location button scope, and local network permission (27 Jan 2027).
  if [ -n "$TSDK" ] && [ "$TSDK" -ge 37 ] 2>/dev/null; then
    if grep_has 'READ_CONTACTS' && ! grep_has 'ACTION_PICK|ContactPicker'; then
      finding high "GOOGLE-CONTACTS-PICKER-REQUIRED" "READ_CONTACTS on an API 37 target where the Contact Picker may suffice" "Use the Android Contact Picker for one-off selection and keep READ_CONTACTS only for a declared core use (Play Console Help 16909972)." src 'READ_CONTACTS'
    fi
    if grep_has 'ACCESS_FINE_LOCATION|ACCESS_COARSE_LOCATION' && ! grep_has 'onlyForLocationButton'; then
      finding high "GOOGLE-LOCATION-BUTTON-SCOPE" "Location requested on an API 37 target without the location button scope" "Scope one-shot location to the Android location button with the onlyForLocationButton manifest flag (Play Console Help 16909972)." src 'ACCESS_FINE_LOCATION|ACCESS_COARSE_LOCATION'
    fi
    if grep_has 'NsdManager|MulticastSocket|_tcp\.local|mDNS' && ! grep_has 'ACCESS_LOCAL_NETWORK'; then
      finding high "ANDROID-LOCAL-NETWORK-PERMISSION" "Local network discovery on an API 37 target without ACCESS_LOCAL_NETWORK" "Declare and request android.permission.ACCESS_LOCAL_NETWORK before any LAN discovery or connection (Android 17 behavior changes)." src 'NsdManager|MulticastSocket|_tcp\.local|mDNS'
    fi
  fi
  if grep_has 'DexClassLoader|PathClassLoader|loadDex'; then
    finding high "ANDROID-DYNAMIC-CODE-LOADING" "Dynamic code loading at runtime" "Ship all code in the package. Server changes are data, not executable code." src 'DexClassLoader|PathClassLoader|loadDex'
  fi
  if grep_has 'getSharedPreferences'; then
    if grep_has 'token|password|credential|secret|jwt' && ! grep_has 'EncryptedSharedPreferences|KeyStore|SQLCipher'; then
      finding high "BOTH-SECURE-STORAGE" "Plain SharedPreferences storage is used for sensitive credentials" "Store access tokens and sensitive credentials in Android EncryptedSharedPreferences / Keystore instead." src 'token|password|credential|secret|jwt'
    fi
  fi
  if grep_has 'allowBackup="true"'; then
    if ! grep_has 'dataExtractionRules|fullBackupContent|allowBackup="false"'; then
      finding high "ANDROID-INSECURE-BACKUP" "Android allowBackup is enabled without strict filters" "Disable backups using android:allowBackup=\"false\", or restrict backup folders using dataExtractionRules." src 'allowBackup="true"'
    fi
  fi
  # Package-visibility queries describe outgoing intents. Only an activity's
  # inbound VIEW filters register the app as a handler for a custom scheme.
  if grep_has 'android:scheme' && ! grep_has 'assetlinks.json'; then
    if tool_ok python3 -c pass; then
      link_path="$(python3 - "$FILELIST" <<'LINKPY'
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

ns = "{http://schemas.android.com/apk/res/android}"
bad_xml = False
for entry in Path(sys.argv[1]).read_text().splitlines():
    path = Path(entry)
    if path.name != "AndroidManifest.xml" or any(
        parent == "src" and source_set in {"debug", "androidTest", "test"}
        for parent, source_set in zip(path.parts, path.parts[1:])
    ):
        continue
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        bad_xml = True
        continue
    for component in root.findall("./application/*"):
        if component.tag not in {"activity", "activity-alias"} or component.get(ns + "exported") == "false":
            continue
        for intent in component.findall("intent-filter"):
            receives_view = any(action.get(ns + "name") == "android.intent.action.VIEW"
                                for action in intent.findall("action"))
            schemes = {data.get(ns + "scheme", "").lower() for data in intent.findall("data")}
            if receives_view and schemes - {"", "http", "https", "content", "file"}:
                print(path)
                sys.exit(0)
sys.exit(2 if bad_xml else 0)
LINKPY
)"
      link_code=$?
      if [ "$link_code" -ne 0 ]; then
        mark_incomplete "Android deep-link registration could not be checked"
      elif [ -n "$link_path" ]; then
        finding high "BOTH-UNSAFE-DEEPLINK" "Custom URL deep link schemes declared without App Links configuration" "Configure App Links (Android) using assetlinks.json verification to prevent URL hijacking." path "${link_path#"${DIR%/}/"}"
      fi
    else
      mark_incomplete "Android deep-link registration requires Python 3"
    fi
  fi
  # Play Console refuses a debuggable APK or app bundle.
  release_manifest_debuggable() {
    [ -s "$FILELIST" ] || return 1
    [ -n "$(grep '/AndroidManifest[.]xml$' "$FILELIST" | grep -vE '/src/(debug|androidTest|test)[^/]*/' | tr '\n' '\0' \
      | xargs -0 grep -EIls -e "android:debuggable[[:space:]]*=[[:space:]]*[\"']true[\"']" 2>/dev/null)" ]
  }
  if release_manifest_debuggable; then
    finding critical "ANDROID-DEBUGGABLE-RELEASE" "android:debuggable is true in the manifest" "Remove android:debuggable from the manifest and let the build type set it. Play Console rejects a debuggable APK or app bundle." manifest 'android:debuggable'
  fi
  # A specialUse foreground service needs its subtype property and a Play Console declaration.
  special_use_undeclared() {  # XML parse per service, so comments and other services never count
    [ -s "$FILELIST" ] || return 1
    command -v python3 >/dev/null 2>&1 || return 1
    local mf
    mf="$(grep '/AndroidManifest[.]xml$' "$FILELIST" | grep -vE '/src/(debug|androidTest|test)[^/]*/')"
    [ -n "$mf" ] || return 1
    printf '%s\n' "$mf" | tr '\n' '\0' | xargs -0 python3 -c "$(cat <<'FGSPY'
import sys
import xml.etree.ElementTree as ET

A = "{http://schemas.android.com/apk/res/android}"
SUBTYPE = "android.app.PROPERTY_SPECIAL_USE_FGS_SUBTYPE"
for path in sys.argv[1:]:
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        continue
    for svc in root.iter("service"):
        types = svc.get(A + "foregroundServiceType", "")
        if "specialUse" not in [t.strip() for t in types.split("|")]:
            continue
        if not any(p.get(A + "name") == SUBTYPE for p in svc.iter("property")):
            sys.exit(0)
sys.exit(1)
FGSPY
)" 2>/dev/null
  }
  if special_use_undeclared; then
    finding high "ANDROID-FGS-SPECIAL-USE-UNDECLARED" "specialUse foreground service without a subtype property" "Add a property named android.app.PROPERTY_SPECIAL_USE_FGS_SUBTYPE inside the service, and justify the use in the Play Console foreground service declaration." manifest 'android:foregroundServiceType=.*specialUse'
  fi
  # Play requires a 64-bit build of every native library that ships a 32-bit ABI.
  abi_missing_64() {  # comment-aware, brace-scoped, skips debug blocks, merges += statements per block
    [ -s "$FILELIST" ] || return 1
    command -v python3 >/dev/null 2>&1 || return 1
    local gf
    gf="$(grep -E '[.](gradle|kts)$' "$FILELIST")"
    [ -n "$gf" ] || return 1
    printf '%s\n' "$gf" | tr '\n' '\0' | xargs -0 python3 -c "$(cat <<'ABIPY'
import re
import sys

ABI_RE = re.compile(r"[\"'](armeabi-v7a|arm64-v8a|x86_64|x86)[\"']")
NAME_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*(\([^(){}]*\))?\s*$")


def strip_comments(src):
    out, i, n, quote = [], 0, len(src), None
    while i < n:
        c = src[i]
        if quote:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(src[i + 1])
                i += 2
                continue
            if c == quote or c == "\n":
                quote = None
            i += 1
            continue
        if c in "\"'":
            quote = c
            out.append(c)
            i += 1
        elif src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
        else:
            out.append(c)
            i += 1
    return "".join(out)


def statement_end(text, start):
    depth, i = 0, start
    while i < len(text):
        c = text[i]
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif c == "}" and depth <= 0:
            return i
        elif (
            c == "\n"
            and depth <= 0
            and not text[start:i].rstrip().endswith((",", "(", "+=", "="))
        ):
            return i
        i += 1
    return i


def groups(text):
    found, stack, i = {}, [], 0
    while i < len(text):
        c = text[i]
        if c == "{":
            m = NAME_RE.search(text[max(0, i - 80) : i])
            label = (m.group(0) if m else "").lower()
            stack.append(
                "debug" if "debug" in label else (" ".join(label.split()) or "?")
            )
        elif c == "}":
            if stack:
                stack.pop()
        elif text.startswith("abiFilters", i):
            end = statement_end(text, i)
            if "debug" not in stack:
                stmt = text[i:end]
                bucket = found.setdefault(tuple(stack), set())
                rest = stmt[len("abiFilters"):].lstrip()
                if rest.startswith(".clear"):
                    bucket.clear()
                elif rest.startswith(("-=", ".remove")):
                    bucket.difference_update(ABI_RE.findall(stmt))
                else:
                    bucket.update(ABI_RE.findall(stmt))
            i = end
            continue
        i += 1
    return found


for path in sys.argv[1:]:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = strip_comments(fh.read())
    except OSError:
        continue
    for abis in groups(text).values():
        if ("armeabi-v7a" in abis and "arm64-v8a" not in abis) or (
            "x86" in abis and "x86_64" not in abis
        ):
            sys.exit(0)
sys.exit(1)
ABIPY
)" 2>/dev/null
  }
  if abi_missing_64; then
    finding high "ANDROID-64BIT-ABI-MISSING" "abiFilters ship a 32-bit ABI without its 64-bit pair" "Add arm64-v8a, and x86_64 when x86 ships, to abiFilters. Google Play requires a 64-bit version of every native library." src 'abiFilters'
  fi
  if grep_has 'QUERY_ALL_PACKAGES'; then
    finding high "ANDROID-QUERY-ALL-PACKAGES" "QUERY_ALL_PACKAGES without a permitted use case" "Declare specific packages with a queries element, or qualify for a permitted use case." src 'QUERY_ALL_PACKAGES'
  fi
  if grep_has 'SYSTEM_ALERT_WINDOW|TYPE_APPLICATION_OVERLAY'; then
    finding high "ANDROID-OVERLAY-TAPJACKING" "System overlay permission present" "Remove overlay abuse. The overlay plus accessibility combination is a strong malware signal." src 'SYSTEM_ALERT_WINDOW|TYPE_APPLICATION_OVERLAY'
  fi
  # The Play Age Signals terms allow the signals only for age-appropriate content and experiences, and forbid ads,
  # marketing, profiling and analytics (developer.android.com/google/play/age-signals/overview, terms modified
  # October 2025, read 2026-12-10). The dependency alone is the permitted use, so only an ad or analytics SDK in
  # the same app raises it, and as a review item: being present together does not show the signals reach that SDK.
  AGE_SIGNALS_RE='com\.google\.android\.play:age-signals|AgeSignalsManager|AgeSignalsRequest'
  AD_ANALYTICS_RE='firebase-analytics|firebase_analytics|@react-native-firebase/analytics|com\.google\.android\.gms\.ads|play-services-ads|google_mobile_ads|react-native-google-mobile-ads|appsflyer|com\.adjust|adjust_sdk|react-native-adjust|com\.facebook|facebook_app_events|react-native-fbsdk|com\.amplitude|amplitude_flutter|@amplitude/|mixpanel|com\.segment\.analytics|@segment/analytics'
  if grep_has "$AGE_SIGNALS_RE" && grep_has "$AD_ANALYTICS_RE"; then
    finding high "GOOGLE-PLAY-AGE-SIGNALS-MISUSE" "Play Age Signals API in an app that also ships an ad or analytics SDK ($(hit_file src "$AD_ANALYTICS_RE"))" "Confirm the age signals reach only age-appropriate content and experiences and never the ad, marketing, profiling or analytics code. Play's terms forbid those uses and allow suspension of API access or app takedown." src "$AGE_SIGNALS_RE"
  fi
  if grep_has '<ImageView|<ImageButton'; then
    if ! grep_has 'contentDescription'; then
      finding medium "ANDROID-ACCESSIBILITY-TALKBACK" "XML ImageView or ImageButton missing contentDescription" "Add an android:contentDescription attribute (Google User Experience - Accessibility)." src '<ImageView|<ImageButton'
    fi
  fi
  if grep_has 'android:textSize=.*dp'; then
    finding medium "ANDROID-ACCESSIBILITY-FONTSCALING" "Text size defined in dp instead of sp" "Always define text size in sp to allow system font scaling to work correctly (Google User Experience - Accessibility)." src 'android:textSize=.*dp'
  fi
  if grep_has 'android:(textColor|background)=.*#'; then
    finding medium "ANDROID-ACCESSIBILITY-HIGHCONTRAST" "Hardcoded hex colors ignoring high contrast settings" "Use semantic theme references or color resources instead of hardcoded hex values (Google User Experience - Accessibility)." src 'android:(textColor|background)=.*#'
  fi
  if grep_has 'android:(layout_width|layout_height|minWidth|minHeight)=.*dp'; then
    if grep_has 'clickable|onClick'; then
      finding medium "ANDROID-ACCESSIBILITY-SCANNER" "Interactive controls with hardcoded dimensions" "Verify touch target sizes are at least 48dp (Google User Experience - Accessibility)." src 'clickable|onClick'
    fi
  fi
  finding medium "GOOGLE-12-TESTER-RULE" "Verify the closed testing requirement" "A new personal account needs 12 testers over 14 consecutive days before production."
  # Play only allows READ_MEDIA_IMAGES and READ_MEDIA_VIDEO on API 33+ when the system picker cannot serve the core
  # feature, and a Play Console declaration is required either way (Photo and Video Permissions policy).
  if manifest_has 'android\.permission\.READ_MEDIA_(IMAGES|VIDEO)'; then
    if ! grep_has 'PickVisualMedia|ACTION_PICK_IMAGES|PhotoPicker|photo_picker'; then
      finding high "GOOGLE-PHOTO-VIDEO-PERMISSIONS-DECLARATION" "READ_MEDIA_IMAGES or READ_MEDIA_VIDEO declared without the Android photo picker" "Use the Android photo picker for one-off selection. Keep broad access only for a core gallery-style feature and complete the Photo and Video Permissions declaration in Play Console." manifest 'android\.permission\.READ_MEDIA_(IMAGES|VIDEO)'
    fi
  fi
  # Declared permissions in AndroidManifest.xml, the surface Play enforces on (#542). English words matched prose,
  # and bare API symbols match imports, comments and vendored SDKs. READ_MEDIA_* has its own check above.
  DISCLOSURE_LOCATION="$(android_permission_location 'android[.]permission[.](READ_CONTACTS|WRITE_CONTACTS|READ_SMS|SEND_SMS|RECEIVE_SMS|READ_CALL_LOG|WRITE_CALL_LOG|GET_ACCOUNTS|MANAGE_EXTERNAL_STORAGE)')"
  if [ -n "$DISCLOSURE_LOCATION" ]; then
    if ! grep_has 'prominent disclosure|user consent|privacy consent|accept policy|[Pp]rominentDisclosure|[Dd]isclosureDialog|[Cc]onsentDialog|showDisclosure|requestConsent'; then
      finding critical "ANDROID-USER-DATA-DISCLOSURE" "Missing prominent disclosure for sensitive user data" "Provide a prominent in-app disclosure before collecting sensitive personal data, and obtain explicit user consent." path "$DISCLOSURE_LOCATION"
    fi
  fi
  # AD_ID as a whole token. A substring match read THREAD_IDENTIFIER in an iOS notification plugin as the ad ID.
  AD_ID_RE='com\.google\.android\.gms\.permission\.AD_ID|(^|[^A-Za-z0-9_])AD_ID([^A-Za-z0-9_]|$)|getAdvertisingIdInfo'
  if grep_has "$AD_ID_RE"; then
    if ! grep_has 'opt-out|reset AD_ID|advertisingIdConsent|delete AD_ID'; then
      finding high "ANDROID-ADVERTISING-ID" "Google Play Advertising ID usage without disclosure or opt-out" "Declare the AD_ID permission in AndroidManifest.xml and handle user opt-out or deletion requests in full compliance with Google Play policy." src "$AD_ID_RE"
    fi
  fi
  # Only a request counts. checkSelfPermission and shouldShowRequestPermissionRationale are the validation and the
  # rationale this rule asks for, so they never raise it. A request for POST_NOTIFICATIONS alone is not a sensitive
  # permission request either.
  RUNTIME_REQUEST_RE='requestPermissions[[:space:]]*\(|ActivityResultContracts\.RequestMultiplePermissions|ActivityResultContracts\.RequestPermission'
  SENSITIVE_RUNTIME_RE='permission\.(CAMERA|RECORD_AUDIO|ACCESS_(FINE|COARSE|BACKGROUND)_LOCATION|(READ|WRITE)_(CONTACTS|CALENDAR)|READ_SMS|SEND_SMS|READ_PHONE_STATE|READ_CALL_LOG|BODY_SENSORS|READ_EXTERNAL_STORAGE|READ_MEDIA_[A-Z_]+|ACTIVITY_RECOGNITION|BLUETOOTH_[A-Z]+|NEARBY_WIFI_DEVICES)'
  if grep_has "$RUNTIME_REQUEST_RE" && { ! grep_has 'POST_NOTIFICATIONS' || grep_has "$SENSITIVE_RUNTIME_RE"; }; then
    if ! grep_has 'permission explanation|showPermissionRationale|explainPermission|shouldShowRequestPermissionRationale|shouldShowRationale'; then
      finding high "ANDROID-RUNTIME-PERMISSIONS" "Sensitive runtime permissions requested without a rationale" "Show a clear rationale before requesting the permission (shouldShowRequestPermissionRationale), and handle denials gracefully." src "$RUNTIME_REQUEST_RE"
    fi
  fi
  if grep_has 'HealthConnectClient|com\.google\.android\.gms\.permission\.HealthConnect|READ_STEPS|READ_HEART_RATE'; then
    if ! grep_has 'healthConnectConsent|healthPrivacyPolicy|Health Connect'; then
      finding critical "ANDROID-HEALTH-PERMISSIONS" "Health or fitness data access without Health Connect declaration" "Declare Health Connect permissions, complete the console Health Connect form, and maintain a dedicated health privacy policy." src 'HealthConnectClient|com\.google\.android\.gms\.permission\.HealthConnect|READ_STEPS|READ_HEART_RATE'
    fi
  fi
  use_scope all
fi

# ===== Web checks =====
if [ "$IS_WEB" -eq 1 ]; then
  if grep_has 'processData|personalData|submitForm|registerWeb|webForm'; then
    if ! grep_has 'GDPR|opt-in|privacyConsent|deletePersonalData|exportData'; then
      finding critical "WEB-GDPR-COMPLIANCE" "Processing web personal data without GDPR compliance controls" "Integrate standard GDPR compliance gates including explicit opt-in for data processing and a mechanism for data deletion." src 'processData|personalData|submitForm|registerWeb|webForm'
    fi
  fi
  if grep_has 'document\.cookie|setCookie|cookieStore|js-cookie|cookieConsent'; then
    if ! grep_has 'cookieBanner|cookieConsentBanner|acceptCookies|cookiePreferences'; then
      finding critical "WEB-COOKIE-CONSENT" "Setting non-essential cookies without prior cookie consent" "Implement a compliant Cookie Consent banner that blocks non-essential cookies until the user gives explicit consent." src 'document\.cookie|setCookie|cookieStore|js-cookie|cookieConsent'
    fi
  fi
  if grep_has 'localStorage\.setItem|localStorage'; then
    if ! grep_has 'encryptedStorage|encryptToken|consentLocalStorage|clearLocalStorage'; then
      finding high "WEB-LOCAL-STORAGE" "Unencrypted sensitive personal data stored in localStorage" "Avoid storing plain sensitive personal info in localStorage, encrypt any stored tokens, and respect storage preferences." src 'localStorage\.setItem|localStorage'
    fi
  fi
  if grep_has 'sessionStorage\.setItem|sessionStorage'; then
    if ! grep_has 'encryptedSession|clearSessionStorage'; then
      finding high "WEB-SESSION-STORAGE" "Sensitive session details stored in sessionStorage without protection" "Limit and secure the data written to sessionStorage, apply encryption, and ensure data is deleted at session end." src 'sessionStorage\.setItem|sessionStorage'
    fi
  fi
  if grep_has 'indexedDB\.open|indexedDB|createObjectStore'; then
    if ! grep_has 'encryptDatabase|deleteDatabase|consentIndexedDB'; then
      finding high "WEB-INDEXEDDB" "Structured personal data stored in IndexedDB without security controls" "Use encrypted IndexedDB wrappers for structured sensitive records, check user consent, and clear databases upon logout." src 'indexedDB\.open|indexedDB|createObjectStore'
    fi
  fi
  if grep_has 'gtag|fbq|google-analytics|trackingPixel|analytics\.js|hotjar'; then
    if ! grep_has 'consentTracking|disableTracking|optOutTracking|trackingPreferences'; then
      finding high "WEB-TRACKING-TECHNOLOGIES" "Third-party tracking technologies loaded without consent" "Load third-party tracking scripts and pixels conditionally only after receiving explicit user cookie consent." src 'gtag|fbq|google-analytics|trackingPixel|analytics\.js|hotjar'
    fi
  fi
fi

}

# ----- app roots (issue #612). A root is an Expo, React Native, Flutter, or Capacitor app, an Android project, or an
# Xcode project. A platform folder is part of the app above it. A library, a Pods tree, or a Heroku app.json never counts.
is_library() {  # $1 dir. a Flutter plugin, or a React Native module (peerDependencies and no app config)
  local f
  [ -f "$1/pubspec.yaml" ] && grep -qE '^[[:space:]]*plugin:' "$1/pubspec.yaml" 2>/dev/null && return 0
  if [ -f "$1/package.json" ] && grep -q '"peerDependencies"' "$1/package.json" 2>/dev/null; then
    [ -f "$1/app.json" ] && return 1
    for f in app.config.js app.config.ts app.config.mjs app.config.cjs; do [ -f "$1/$f" ] && return 1; done
    for f in "$1"/android/settings.gradle "$1"/android/settings.gradle.kts "$1"/ios/Podfile "$1"/ios/*.xcodeproj "$1"/ios/*.xcworkspace; do [ -e "$f" ] && return 1; done
    return 0
  fi
  return 1
}
has_framework_marker() {  # $1 dir. Expo or React Native CLI app.json, app.config.*, Flutter pubspec, Capacitor config, RN package.json
  local f
  is_library "$1" && return 1
  [ -f "$1/pubspec.yaml" ] && return 0
  for f in "$1"/capacitor.config.*; do [ -e "$f" ] && return 0; done
  for f in app.config.js app.config.ts app.config.mjs app.config.cjs; do [ -f "$1/$f" ] && return 0; done
  [ -f "$1/app.json" ] && grep -qE '"(expo|displayName)"' "$1/app.json" 2>/dev/null && return 0
  [ -f "$1/package.json" ] && grep -qE '"react-native"|"expo"' "$1/package.json" 2>/dev/null && return 0
  return 1
}
rn_dependency() {  # $1 package.json. react-native or expo under "dependencies", never a dev or peer dependency (issue #655)
  tr -d '\n\r' < "$1" 2>/dev/null | grep -oE '"dependencies"[[:space:]]*:[[:space:]]*\{[^}]*\}' | sees -E '"(react-native|expo)"[[:space:]]*:'
}
native_dir_has_project() {  # $1 an ios or android folder. 0 when a project marker sits within four levels
  find "$1" -maxdepth 4 \( -type d \( -path '*/.github/hooks/launchtower' -o -path '*/.github/hooks/storegate' -o -name Pods -o -name node_modules -o -name build \) -prune \) \
    -o \( -name 'Info.plist' -o -name '*.xcodeproj' -o -name 'AndroidManifest.xml' -o -name 'build.gradle' -o -name 'build.gradle.kts' \) -print 2>/dev/null \
    | sees .
}
linked_app_dir() {  # $1 a symlink below the root (issue #657). 0 when it points at an app directory outside the tree.
  # One level only. the target is read with plain find, which never follows a further link, so a cycle cannot loop.
  local t f
  case "${1##*/}" in ios|android) return 1 ;; esac   # a linked platform folder is not followed, see the documented limits
  case "${1##*/}" in node_modules|Pods|.git|build|dist|DerivedData|vendor|.dart_tool|.toolchains|.fvm|Carthage|.pub-cache) return 1 ;; esac   # same names find_app prunes
  [ -d "$1" ] || return 1
  t="$(cd "$1" 2>/dev/null && pwd -P)" || return 1
  case "$t/" in "$ROOT_REAL"/*) return 1 ;; esac   # back into the tree, or the tree itself
  case "$ROOT_REAL/" in "$t"/*) return 1 ;; esac   # the tree's own parent or an ancestor
  is_library "$t" && return 1
  dir_has_app_marker "$t"
}
dir_has_app_marker() {  # $1 dir. 0 when an app marker sits at its top level
  local t="$1" f
  for f in app.config.js app.config.ts app.config.mjs app.config.cjs; do [ -f "$t/$f" ] && return 0; done
  for f in "$t"/capacitor.config.* "$t"/*.xcodeproj "$t"/*.xcworkspace "$t"/settings.gradle "$t"/settings.gradle.kts; do [ -e "$f" ] && return 0; done
  [ -f "$t/app.json" ] && grep -qE '"(expo|displayName)"' "$t/app.json" 2>/dev/null && return 0
  [ -f "$t/pubspec.yaml" ] && { [ -d "$t/ios" ] || [ -d "$t/android" ] || [ -f "$t/lib/main.dart" ]; } && return 0
  [ -f "$t/package.json" ] && { [ -d "$t/ios" ] || [ -d "$t/android" ]; } && rn_dependency "$t/package.json" && return 0
  for f in "$t"/build.gradle "$t"/build.gradle.kts; do [ -f "$f" ] && grep -qE 'com\.android\.application|android\.application' "$f" 2>/dev/null && return 0; done
  for f in "$t"/ios "$t"/android; do [ -d "$f" ] && native_dir_has_project "$f" && return 0; done
  # Unity, .NET MAUI, Tauri, Cordova and Capacitor, the same signals scan_tree reads
  [ -f "$t/ProjectSettings/ProjectVersion.txt" ] && return 0
  for f in "$t"/*.csproj; do [ -f "$f" ] && grep -qE '<UseMaui>[[:space:]]*true|net[0-9.]+-(ios|android|maccatalyst)' "$f" 2>/dev/null && return 0; done
  for f in "$t"/tauri.conf.json "$t"/tauri.conf.json5 "$t"/Tauri.toml "$t"/src-tauri/tauri.conf.json "$t"/src-tauri/tauri.conf.json5 "$t"/src-tauri/Tauri.toml; do [ -f "$f" ] && return 0; done
  [ -f "$t/config.xml" ] && grep -qE '<widget|xmlns:cdv' "$t/config.xml" 2>/dev/null && return 0
  [ -f "$t/package.json" ] && grep -qE '"@capacitor/core"|"cordova-(ios|android)"' "$t/package.json" 2>/dev/null && return 0
  return 1
}
# Issue #656. Under a root framework app, a bare native project with its own Info.plist or AndroidManifest.xml is a
# second app, unless a root build file (settings.gradle, Podfile, a workspace) names its path. A native root is unchanged.
bare_native_apart() {  # $1 candidate dir below $DIR
  local rel="${1#"${DIR%/}"/}" folded f
  case "$rel" in ios|ios/*|android|android/*) return 1 ;; esac
  # A folder named exactly demo, example, sample, or playground (or plural) holds a repo demo, so it stays in the root scan.
  folded="$(tr '[:upper:]' '[:lower:]' <<< "$rel")"
  case "/$folded/" in
    */demo/*|*/demos/*|*/example/*|*/examples/*|*/sample/*|*/samples/*|*/playground/*|*/playgrounds/*) return 1 ;;
  esac
  find "$1" -maxdepth 4 \( -type d \( -path '*/.github/hooks/launchtower' -o -path '*/.github/hooks/storegate' -o -name Pods -o -name node_modules -o -name build \) -prune \) \
    -o \( -name 'Info.plist' -o -name 'AndroidManifest.xml' \) -print 2>/dev/null | sees . || return 1
  # Only a shippable app splits off. a library module or a local native module stays with the app that uses it.
  find "$1" -maxdepth 5 \( -type d \( -path '*/.github/hooks/launchtower' -o -path '*/.github/hooks/storegate' -o -name Pods -o -name node_modules -o -name build \) -prune \) -o -path '*.xcodeproj/project.pbxproj' -print 2>/dev/null \
    | while IFS= read -r f; do grep -q 'com\.apple\.product-type\.application' "$f" 2>/dev/null || ! grep -q 'com\.apple\.product-type\.' "$f" 2>/dev/null && echo "$f"; done | sees . \
    || find "$1" -maxdepth 4 \( -type d \( -path '*/.github/hooks/launchtower' -o -path '*/.github/hooks/storegate' -o -name node_modules -o -name build \) -prune \) -o \( -name 'build.gradle' -o -name 'build.gradle.kts' \) -print 2>/dev/null \
      | while IFS= read -r f; do grep -lE 'com\.android\.application|android\.application' "$f" 2>/dev/null; done | sees . || return 1
  # A native host that embeds the root framework (brownfield) shares its dependencies, so it stays in the root scan.
  grep -rlsE 'RCTBridge|RCTRootView|RCTSurfaceHostingProxyRootView|RCTSurfaceHostingView|RCTReactNativeFactory|RCTAppDelegate|import React$|import React_|ReactActivity|ReactNativeHost|ReactApplication|ReactInstanceManager|DefaultReactNativeHost|RCTDefaultReactNativeFactoryDelegate|ReactNativeDelegate|ExpoAppDelegate|ExpoReactNativeFactory|React-Core|react-native|CodePush|ExpoModulesCore|EXAppDelegate|FlutterEngine|FlutterViewController|Flutter/Flutter\.h|<React/|import Capacitor|Capacitor/Capacitor\.h|CAPBridgeViewController|Cordova/|import Cordova|CDVViewController|CDVPlugin|CDVAppDelegate|import Flutter' "$1" \
    --include='*.swift' --include='*.m' --include='*.mm' --include='*.h' --include='*.kt' --include='*.java' --include='*.gradle' --include='*.kts' --include='Podfile' --include='*.pbxproj' \
    --exclude-dir=Pods --exclude-dir=node_modules --exclude-dir=build 2>/dev/null | sees . && return 1
  # The root keeps the scan for a platform it has no folder of, or its checks for that platform would vanish.
  native_dir_has_project "$DIR/ios" || ! find "$1" -maxdepth 4 -name 'Info.plist' -not -path '*/Pods/*' -not -path '*/.github/hooks/launchtower/*' -not -path '*/.github/hooks/storegate/*' 2>/dev/null | sees . || return 1
  native_dir_has_project "$DIR/android" || ! find "$1" -maxdepth 4 -name 'AndroidManifest.xml' -not -path '*/build/*' -not -path '*/.github/hooks/launchtower/*' -not -path '*/.github/hooks/storegate/*' 2>/dev/null | sees . || return 1
  for f in "$DIR"/settings.gradle "$DIR"/settings.gradle.kts "$DIR"/android/settings.gradle "$DIR"/android/settings.gradle.kts \
    "$DIR"/Podfile "$DIR"/ios/Podfile "$DIR"/*.xcworkspace/contents.xcworkspacedata "$DIR"/ios/*.xcworkspace/contents.xcworkspacedata; do
    [ -f "$f" ] && grep -qF -e "$rel" "$f" 2>/dev/null && return 1
  done
  return 0
}
app_roots() {  # prints the roots, one per line, only when two or more distinct apps exist. the project root itself may be one of them
  local m d r k t x keep=() seen=() atroot=0 rootfw=0 ROOT_REAL
  ROOT_REAL="$(cd "$DIR" 2>/dev/null && pwd -P)" || ROOT_REAL="${DIR%/}"
  has_framework_marker "$DIR" && rootfw=1
  {
    find_app 12 -name 'app.json' -o -name 'app.config.js' -o -name 'app.config.ts' -o -name 'app.config.mjs' -o -name 'app.config.cjs' \
      -o -name 'pubspec.yaml' -o -name 'capacitor.config.*' -o -name 'settings.gradle' -o -name 'settings.gradle.kts' \
      -o -name '*.xcodeproj' -o -name '*.xcworkspace' -o -name 'build.gradle' -o -name 'build.gradle.kts' -o -name 'package.json' | while IFS= read -r m; do
        case "$m" in *.xcodeproj/*|*.xcworkspace/*) continue ;; esac
        case "/$m/" in *Tests/*|*/androidTest/*|*/__tests__/*|*/test/*|*/tests/*|*/integration_test/*) continue ;; esac
        d="$(dirname "$m")"
        case "$m" in
          */app.json) grep -qE '"(expo|displayName)"' "$m" 2>/dev/null || continue ;;
          */pubspec.yaml) { [ -d "$d/ios" ] || [ -d "$d/android" ] || [ -f "$d/lib/main.dart" ]; } && ! is_library "$d" || continue ;;
          */build.gradle|*/build.gradle.kts) grep -qE 'com\.android\.application|android\.application' "$m" 2>/dev/null || continue ;;
          */package.json) { [ -d "$d/ios" ] || [ -d "$d/android" ]; } && rn_dependency "$m" && ! is_library "$d" || continue ;;  # issue #655
        esac
        printf '%s\n' "$d"
      done
    find_app 12 \( -type d \( -name ios -o -name android \) \) -o -type l | while IFS= read -r d; do
      case "/$d/" in *Tests/*|*/androidTest/*|*/__tests__/*|*/test/*|*/tests/*|*/integration_test/*) continue ;; esac
      if [ -L "$d" ]; then linked_app_dir "$d" && printf '%s\n' "$d"; continue; fi
      native_dir_has_project "$d" && printf '%s\n' "$d"
    done
  } 2>/dev/null | while IFS= read -r r; do
    case "${r##*/}" in ios|android) is_library "$(dirname "$r")" && continue; has_framework_marker "$(dirname "$r")" && r="$(dirname "$r")" ;; esac
    printf '%s\n' "$r"
  done | sort -u | {
    while IFS= read -r r; do
      [ "${r%/}" = "${DIR%/}" ] && { atroot=1; continue; }
      # A linked app is never inside another root's scan, find does not descend it, so it is always its own root.
      if [ -L "${r%/}" ]; then
        t="$(cd "$r" 2>/dev/null && pwd -P)" || continue
        for x in ${seen[@]+"${seen[@]}"}; do [ "$x" = "$t" ] && continue 2; done   # two links to one app scan it once
        seen+=("$t")
      else
        for k in ${keep[@]+"${keep[@]}"}; do case "$r/" in "$k"/*) continue 2 ;; esac; done
        [ "$atroot" -eq 1 ] && ! has_framework_marker "$r" && ! { [ "$rootfw" -eq 1 ] && bare_native_apart "$r"; } && continue
      fi
      keep+=("$r")
    done
    if [ "$atroot" -eq 1 ]; then
      [ "${#keep[@]}" -ge 1 ] && printf '%s\n' "$DIR" "${keep[@]}"
    else
      local plain=0 links=()
      for k in ${keep[@]+"${keep[@]}"}; do if [ -L "${k%/}" ]; then links+=("$k"); else plain=$((plain+1)); fi; done
      if [ "$plain" -ge 2 ]; then printf '%s\n' "${keep[@]}"
      # Fewer than two plain apps scan as one tree, as before. A linked app sits beside that scan, never in place of it.
      elif [ "${#links[@]}" -ge 1 ]; then printf '%s\n' "$DIR" "${links[@]}"; fi
    fi
  }
}

# ----- report routing (issue #610). Hook mode buffers the report. A block goes to stderr, the only
# stream Claude Code shows on exit 2. A pass stays on stdout. Standalone mode prints straight to stdout.
emit_report() {  # $1 is the exit code about to be returned
  if [ -n "$REPORT" ]; then
    exec 1>&3 3>&-
    CURSOR_IDS="$(grep -oE '\[CRITICAL\] [A-Za-z0-9._-]+' "$REPORT" 2>/dev/null | sed 's/^\[CRITICAL\] //' | sort -u | tr '\n' ' ')"
    if [ "$1" -eq 2 ] || [ "$IS_CURSOR" -eq 1 ]; then cat "$REPORT" >&2; else cat "$REPORT"; fi
    rm -f "$REPORT" 2>/dev/null; REPORT=""
  elif [ "$CURSOR_FD" -eq 1 ]; then
    exec 1>&3 3>&-; CURSOR_FD=0
  fi
  cursor_reply "$1"
}
# A hook timeout sends TERM. Flush what was buffered to stderr so the partial report is not lost.
trap 'emit_report 2; exit 143' INT TERM HUP
if [ -n "$STDIN_JSON" ]; then
  # The report sits in the scan's private folder, so an unusable mktemp still gets it to stderr without a guessable name.
  REPORT=""; [ -n "$SCAN_TMP" ] && [ -d "$SCAN_TMP" ] && REPORT="$SCAN_TMP/report"
  if [ -n "$REPORT" ] && : >"$REPORT" 2>/dev/null; then exec 3>&1; exec >"$REPORT"; else REPORT=""; REPORT_DEGRADED=1; fi
  # Unbuffered, Cursor still needs a clean stdout, so the live report goes to stderr instead.
  if [ -z "$REPORT" ] && [ "$IS_CURSOR" -eq 1 ]; then exec 3>&1; exec 1>&2; CURSOR_FD=1; fi
fi

# The deadline list prints after the findings, and only for the stores this project ships to (issue #842).
print_deadlines() {
  local hd py="" c plats=""
  hd="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  for c in "$hd/../../scripts/deadline-checker.py" "$hd/../skills/app-store-compliance/scripts/deadline-checker.py" "${HOME:-}/.agents/skills/app-store-compliance/scripts/deadline-checker.py"; do
    if [ -f "$c" ]; then py="$c"; break; fi
  done
  [ -n "$py" ] || return 0
  echo ""
  if ! tool_ok python3 -c pass; then echo "Regulatory deadline list skipped. python3 not found."; return 0; fi
  [ "$ANY_IOS" -eq 1 ] && plats="ios"
  [ "$ANY_AND" -eq 1 ] && plats="${plats:+$plats,}android"
  if [ -n "$plats" ]; then python3 "$py" --brief --platforms "$plats"; else python3 "$py" --brief; fi
}

echo "== App Store Compliance Guard =="
echo "Project. $DIR"
PROJECT_ROOT="${DIR%/}"
load_waivers
if [ -n "$ARTIFACT_ANDROID_SDK" ]; then
  echo "Android release scope. The caller supplied API $ARTIFACT_ANDROID_SDK from the selected artifact. Static results for other targets are retained."
fi
ROOTS="$(app_roots)"
if [ -n "$ROOTS" ]; then
  echo "Apps. $(printf '%s\n' "$ROOTS" | grep -c .) app roots, each scanned on its own"
  echo ""
  POOL_FW=""; SPLIT_NATIVE=""
  if printf '%s\n' "$ROOTS" | sed 's:/$::' | sees -xF "$PROJECT_ROOT"; then
    NESTED_PRUNE=()
    while IFS= read -r OTHER; do
      [ -n "$OTHER" ] && [ "${OTHER%/}" != "$PROJECT_ROOT" ] || continue
      if ! has_framework_marker "$OTHER" && (DIR="$PROJECT_ROOT"; bare_native_apart "$OTHER"); then
        SPLIT_NATIVE="$SPLIT_NATIVE${OTHER%/}
"
      else
        NESTED_PRUNE+=(-o -path "$(printf '%s' "$OTHER" | sed 's/[][*?\\]/\\&/g')")
      fi
    done <<EOF3
$ROOTS
EOF3
    POOL_PRUNE=(-o -path '*/.claude/worktrees' ${NESTED_PRUNE[@]+"${NESTED_PRUNE[@]}"})
    if [ -n "$SPLIT_NATIVE" ]; then
      SAVE_DIR="$DIR"; SAVE_IOS="${IS_IOS:-0}"; SAVE_AND="${IS_AND:-0}"; DIR="$PROJECT_ROOT"; detect_frameworks; DIR="$SAVE_DIR"; IS_IOS="$SAVE_IOS"; IS_AND="$SAVE_AND"
      [ "$IS_FLUTTER" -eq 1 ] && POOL_FW="$POOL_FW flutter"; [ "$IS_RN" -eq 1 ] && POOL_FW="$POOL_FW rn"
      [ "$IS_IONIC" -eq 1 ] && POOL_FW="$POOL_FW ionic"; [ "$IS_UNITY" -eq 1 ] && POOL_FW="$POOL_FW unity"
      [ "$IS_MAUI" -eq 1 ] && POOL_FW="$POOL_FW maui"; [ "$IS_TAURI" -eq 1 ] && POOL_FW="$POOL_FW tauri"
      [ "$IS_KMP" -eq 1 ] && POOL_FW="$POOL_FW kmp"
    fi
  fi
  while IFS= read -r ROOT; do
    [ -n "$ROOT" ] || continue
    INHERIT_FW=""
    if [ -n "$POOL_FW" ] && { [ "${ROOT%/}" = "$PROJECT_ROOT" ] || printf '%s' "$SPLIT_NATIVE" | sees -xF "${ROOT%/}"; }; then
      INHERIT_FW="$POOL_FW"
    fi
    NESTED_PRUNE=()
    if [ "${ROOT%/}" = "$PROJECT_ROOT" ]; then
      while IFS= read -r OTHER; do [ "${OTHER%/}" != "$PROJECT_ROOT" ] && NESTED_PRUNE+=(-o -path "$(printf '%s' "$OTHER" | sed 's/[][*?\\]/\\&/g')"); done <<EOF2
$ROOTS
EOF2
    fi
    DIR="$ROOT"
    [ -L "${DIR%/}" ] && DIR="$(cd "$DIR" 2>/dev/null && pwd -P)"   # a linked app (issue #657) is walked through its target
    echo "App. $ROOT"
    scan_tree
    flush_findings
    # One scannable sibling must not speak for a root the store checks never ran on.
    # The project root scanned only beside a linked app, with no marker and nothing found, is not an app (#657).
    if [ "${ROOT%/}" = "$PROJECT_ROOT" ] && [ "${IS_MAC:-0}" -eq 0 ] && [ "$IS_IOS" -eq 0 ] && [ "$IS_AND" -eq 0 ] && [ "$IS_WEB" -eq 0 ] && [ "$NEEDS_NATIVE" -eq 0 ] && ! dir_has_app_marker "$PROJECT_ROOT"; then
      :
    elif [ "${IS_MAC:-0}" -eq 0 ] && [ "$IS_IOS" -eq 0 ] && [ "$IS_AND" -eq 0 ] && { [ "$IS_WEB" -eq 0 ] || [ "$NEEDS_NATIVE" -eq 1 ]; }; then
      UNCHECKED="${UNCHECKED:+$UNCHECKED, }${ROOT#"$PROJECT_ROOT"/}"
    fi
  done <<EOF
$ROOTS
EOF
  # A split native app and the root it left are also scanned as one, as in 1.0.0, so evidence that spans
  # both (a shared source file and the split app) still counts. Only findings not listed above are added.
  if [ -n "$SPLIT_NATIVE" ]; then
    NESTED_PRUNE=(${POOL_PRUNE[@]+"${POOL_PRUNE[@]}"}); INHERIT_FW=""; DIR="$PROJECT_ROOT"; POOL_PASS=1
    scan_tree >/dev/null
    POOL_PASS=0
    if [ "$(( ${#F_CRIT[@]} + ${#F_HIGH[@]} + ${#F_MED[@]} + ${#F_WAIVED[@]} ))" -gt 0 ]; then
      echo "App. $PROJECT_ROOT with its split native apps, scanned as one as in 1.0.0"
      flush_findings
    fi
  fi
else
  scan_tree
  flush_findings
fi
if [ "$ANY_MAC" -eq 1 ]; then echo "Mac coverage. static source checks ran; manual release evidence remains required."; fi
if [ "$ANY_MAC" -eq 1 ] && [ "$ANY_IOS" -eq 0 ] && [ "$ANY_AND" -eq 0 ]; then
  echo "Mac release requirements. Confirm region-specific rules in the Ruling Register and manual checklist."
else
  print_deadlines
fi

unused_waivers

# ===== summary and exit =====
echo ""
echo "Summary. critical=$CRIT high=$HIGH medium=$MED"
# Printed before every exit, so a blocked run still says whether every app root was scanned (Fleet Sweep reads it).
COV_WHY=""
[ -n "$SCAN_ERROR" ] && COV_WHY="scan error"
[ -n "$CHECKS_INCOMPLETE" ] && COV_WHY="${COV_WHY:+$COV_WHY; }$CHECKS_INCOMPLETE"
[ -n "$UNCHECKED" ] && COV_WHY="${COV_WHY:+$COV_WHY; }no native project in $UNCHECKED"
{ [ "$ANY_NATIVE" -eq 0 ] && { [ "$ANY_WEB" -eq 0 ] || [ "$ANY_NEEDS_NATIVE" -eq 1 ]; }; } && COV_WHY="${COV_WHY:+$COV_WHY; }no iOS or Android project found"
echo "Coverage. $([ -n "$COV_WHY" ] && echo incomplete || echo complete) ios=$ANY_IOS android=$ANY_AND web=$ANY_WEB$([ "$ANY_MAC" -eq 1 ] && echo " macos=1")${COV_WHY:+ reason=$COV_WHY}"
# Issue #658. A run killed by the hook timeout looks like a silent pass, so say how long this one took.
SLOW_SECS="${APP_STORE_GUARD_SLOW_SECS:-45}"
case "$SLOW_SECS" in ''|*[!0-9]*) SLOW_SECS=45 ;; esac
echo "Scan time. ${SECONDS}s"
[ "$SECONDS" -ge "$SLOW_SECS" ] && echo "Slow scan. This run is close to the Claude Code hook timeout of 60 seconds. Raise \"timeout\" on the hook entry in settings.json to at least 120."
echo "Reference. docs/ in the app-store-compliance repo, and data/rejection-patterns.json"

if [ "$CRIT" -gt 0 ]; then
  if [ "${APP_STORE_GUARD_OK:-0}" = "1" ] && [ -z "$COV_WHY" ] && [ -z "$ARTIFACT_ANDROID_SDK" ]; then
    echo "APP_STORE_GUARD_OK set. Critical findings present but the submission is allowed."
    log_err "override used with $CRIT critical findings"
    emit_report 0; exit 0
  fi
  echo ""
  if [ -n "$COV_WHY" ]; then
    echo "BLOCKED. $CRIT critical rejection risk(s) above. Fix them and complete the required checks before rerunning."
  elif [ -n "$ARTIFACT_ANDROID_SDK" ]; then
    echo "BLOCKED. $CRIT critical rejection risk(s) above. Fix the findings before continuing the release."
  else
    echo "BLOCKED. $CRIT critical rejection risk(s) above. Fix them, or set APP_STORE_GUARD_OK=1 to override."
  fi
  echo "Next. Fix each [CRITICAL] line using its fix. line, then run the same command again."
  [ "${REPORT_DEGRADED:-0}" = "1" ] && echo "BLOCKED. $CRIT critical rejection risk(s). Full report on stdout (no temp file available for buffering)." >&2
  emit_report 2; exit 2
fi
# A scan buffer that failed mid-run leaves the result unknown, never CLEAR.
if [ -n "$SCAN_ERROR" ] || [ -n "$CHECKS_INCOMPLETE" ]; then
  NOTE="NOT CHECKED. Required checks are incomplete: ${SCAN_ERROR:-}${SCAN_ERROR:+; }$CHECKS_INCOMPLETE."
  echo ""; echo "$NOTE"
  if [ -n "$STDIN_JSON" ]; then emit_report 2; echo "$NOTE" >&2; exit 2; fi
  exit 1
fi
# A verdict line every time. Exit 0 with nothing scanned reads as a pass, so it is named and, run by hand, exits 1.
if [ -n "$UNCHECKED" ] || { [ "$ANY_NATIVE" -eq 0 ] && { [ "$ANY_WEB" -eq 0 ] || [ "$ANY_NEEDS_NATIVE" -eq 1 ]; }; }; then
  NOTE="NOT CHECKED. No iOS or Android project was found in $DIR, so the store checks did not run."
  if [ -n "$UNCHECKED" ]; then
    NOTE="NOT CHECKED. No ios or android folder in $UNCHECKED, so the store checks did not run there. The other app roots had 0 critical risks."
    NEXT="Next. Create the native project in each folder named above (npx expo prebuild, npx cap add, flutter create, or cargo tauri ios init), then run the guard again."
  elif [ "$ANY_RN" -eq 1 ]; then NEXT="Next. This looks like an Expo or React Native app with no ios or android folder. Run npx expo prebuild, then run the guard again."
    [ "$EXPO_READ" -eq 1 ] && NOTE="NOT CHECKED. No ios or android folder in $DIR, so the native code checks did not run. Only the Expo app config was read."
  elif [ "$ANY_NEEDS_NATIVE" -eq 1 ]; then NEXT="Next. This app has no ios or android folder yet. Run $NATIVE_HINT, then run the guard again."
  else NEXT="Next. Point the guard at the folder that holds your Xcode project or your Android app folder."; fi
  echo ""; echo "$NOTE"; echo "$NEXT"
  if [ -n "$STDIN_JSON" ]; then emit_report 2; echo "$NOTE $NEXT" >&2; exit 2; fi
  exit 1
fi
echo ""
CHECKLIST="then walk docs/PRE-SUBMISSION-CHECKLIST.md for the account and listing checks a scan cannot see."
if [ "$HIGH" -gt 0 ]; then
  [ "$ANY_NATIVE" -eq 0 ] && echo "Web project only. No iOS or Android project was found here, so only the web checks ran."
  echo "REVIEW. 0 critical, but $HIGH high rejection risk(s) above. Do not submit until each is fixed or confirmed not to apply, $CHECKLIST"
elif [ "$ANY_NATIVE" -eq 0 ]; then
  echo "WEB ONLY. No iOS or Android project was found here, so no store check ran. Only the web checks ran, with 0 critical risks."
else
  echo "CLEAR. 0 critical or high risks in the code scan. Read any [MEDIUM] lines above, $CHECKLIST"
fi
emit_report 0; exit 0
