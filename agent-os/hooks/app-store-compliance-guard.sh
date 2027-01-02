#!/usr/bin/env bash
# App Store Compliance Guard. Native and cross-platform (Flutter, RN/Expo, Ionic/Capacitor).
# Standalone or PreToolUse Bash hook on a submit command. See docs/CROSS-PLATFORM-FRAMEWORKS.md.
# @event: PreToolUse
# @matcher: Bash
set -uo pipefail
# Reads all its input. grep -q stops early, and under pipefail its producer's SIGPIPE turns a match into a miss.
grep_q() { grep "$@" >/dev/null; }

HOOK_LOG="${HOME:-}/.claude/hooks/hook-log.sh"
# shellcheck disable=SC1090
[ -f "$HOOK_LOG" ] && source "$HOOK_LOG" 2>/dev/null || true
log_err() { if type hlog_error >/dev/null 2>&1; then hlog_error "app-store-compliance-guard" "$@"; else echo "app-store-compliance-guard: $*" >&2; fi; }

CRIT=0; HIGH=0; MED=0; ANY_IOS=0; ANY_AND=0; ANY_NATIVE=0; ANY_RN=0; ANY_WEB=0; ANY_NEEDS_NATIVE=0; NATIVE_HINT=""; UNCHECKED=""; EXPO_READ=0
FILELIST=""
REPORT=""; REPORT_DEGRADED=0; ASCG_DIR=""
# The private folder goes at exit. When none could be made, the buffer files main used are removed instead.
ascg_rmtree() { case "$1" in */ascg.*) [ -d "$1" ] && [ ! -L "$1" ] && rm -rf "$1" >/dev/null 2>&1 ;; esac; return 0; }
cleanup() { if [ -n "$ASCG_DIR" ]; then ascg_rmtree "$ASCG_DIR"; else [ -n "$FILELIST" ] && rm -f "$FILELIST" "$FILELIST.conf" "$FILELIST.blob" "$FILELIST.manifest" "$FILELIST.code" "$FILELIST.impl" "$FILELIST.ship" "$FILELIST.js" "$FILELIST.jscfg" "$FILELIST.login" "$FILELIST.siwa" "$FILELIST.cand" 2>/dev/null; [ -n "$REPORT" ] && rm -f "$REPORT" 2>/dev/null; fi; true; }
trap cleanup EXIT

# ----- resolve mode and project dir -----
DIR=""
STDIN_JSON=""
CMD=""
if [ "$#" -ge 1 ] && [ -d "$1" ]; then
  DIR="$1"                                   # standalone with explicit path
elif [ "$#" -ge 1 ] && [ ! -d "$1" ]; then
  # An explicit path that is not a directory is a typo. Say so and exit 1, a path that was not read is never a pass.
  echo "app-store-compliance-guard: $1 is not a directory. Nothing was scanned." >&2; exit 1
elif [ ! -t 0 ]; then
  STDIN_JSON="$(cat 2>/dev/null || true)"    # hook mode, payload on stdin
  # A JSON parser refuses a payload with one byte that is not UTF-8, so only those bytes are dropped. Real characters stay.
  case "$(printf '%s' "$STDIN_JSON" | LC_ALL=C tr -d '\000-\177' | head -c 1 | wc -c | tr -d ' ')" in
    0) ;;
    *) STDIN_JSON="$(printf '%s' "$STDIN_JSON" | LC_ALL=C sed -E $'s/([\302-\337][\200-\277]|\340[\240-\277][\200-\277]|[\341-\354\356\357][\200-\277][\200-\277]|\355[\200-\237][\200-\277]|\360[\220-\277][\200-\277][\200-\277]|[\361-\363][\200-\277][\200-\277][\200-\277]|\364[\200-\217][\200-\277][\200-\277])|[\200-\377]/\\1/g')" ;;
  esac
  # An empty hook payload has no command to judge; falling back to scanning the working directory can take minutes.
  [ -z "$STDIN_JSON" ] && exit 0
fi
# Cursor beforeShellExecution reads a permission object on stdout, prose there is a schema error (cursor.com/docs/hooks).
IS_CURSOR=0; CURSOR_SENT=0; CURSOR_FD=0; CURSOR_IDS=""
printf '%s' "$STDIN_JSON" | tr -d '\n\r' | grep -E '"hook_event_name"[[:space:]]*:[[:space:]]*"beforeShellExecution"' >/dev/null && IS_CURSOR=1
# Google Antigravity PreToolUse reads a decision object on stdout. antigravity_read sets this once it knows the payload.
IS_ANTIGRAVITY=0; AGY_CWD=""
# Antigravity ignores a hook that exits non-zero, so its deny only counts on exit 0 (antigravity.google/docs/hooks).
deny_exit() { [ "$IS_ANTIGRAVITY" -eq 1 ] && exit 0; exit "$1"; }  # $1 the exit code every other tool gets
cursor_reply() {  # $1 exit code about to be returned. Prints the permission or decision JSON once, on the real stdout
  { [ "$IS_CURSOR" -eq 1 ] || [ "$IS_ANTIGRAVITY" -eq 1 ]; } && [ "$CURSOR_SENT" -eq 0 ] || return 0
  # A signal between the flag and the print would end the run with no reply, which reads as allow.
  trap '' INT TERM HUP
  CURSOR_SENT=1
  if [ "$1" -eq 2 ]; then
    local why="with ${CRIT:-0} critical rejection risk(s)"
    [ "${CRIT:-0}" -eq 0 ] && why="because the scan did not finish"
    if [ "$IS_ANTIGRAVITY" -eq 1 ]; then
      printf '{"decision":"deny","reason":"App Store Compliance Guard blocked this submit %s. Critical findings. %s Fix each one using the report on stderr, or set APP_STORE_GUARD_OK=1 to override."}\n' "$why" "${CURSOR_IDS:-none listed.}"
      return 0
    fi
    printf '{"permission":"deny","user_message":"App Store Compliance Guard blocked this submit %s.","agent_message":"Blocked by app-store-compliance-guard %s. Critical findings. %s Fix each one using the report on stderr, or set APP_STORE_GUARD_OK=1 to override."}\n' "$why" "$why" "${CURSOR_IDS:-none listed.}"
  elif [ "$IS_ANTIGRAVITY" -eq 1 ]; then
    printf '{"decision":"allow"}\n'
  else
    printf '{"permission":"allow"}\n'
  fi
}

# Windows only. Many Python installs there bring python or py and no python3, and a Microsoft Store placeholder named python3
# runs nothing. The first Python 3 that starts answers to python3. Looking for one never installs one.
case "${OSTYPE:-}" in msys*|cygwin*)
  export PYTHON_MANAGER_AUTOMATIC_INSTALL=false; unset PYLAUNCHER_ALLOW_INSTALL PYLAUNCHER_ALWAYS_INSTALL; ASCG_PY=""
  if ! python3 -I -c pass </dev/null >/dev/null 2>&1; then
    while IFS= read -r p; do
      "$p" -I -c 'import sys; sys.exit(sys.version_info[0] != 3)' </dev/null >/dev/null 2>&1 && { ASCG_PY="$p"; break; }
    done < <(type -aP python3 python py)
    [ -z "$ASCG_PY" ] || python3() { "$ASCG_PY" "$@"; }
  fi ;;
esac

# Read .tool_input.command as JSON (issue #610). The best installed parser decides. jq, else python3,
# else a backslash-aware regex. A payload the chosen parser rejects yields no command, so the guard stays silent.
tool_ok() { command -v "$1" >/dev/null 2>&1 && "$@" >/dev/null 2>&1; }   # present AND able to run
payload_command() {
  local out
  if tool_ok jq -n true; then
    out="$(printf '%s' "$STDIN_JSON" | jq -rs 'if length != 1 then empty else .[0] | if type != "object" then empty else (.tool_name? // .toolName? // (if (.tool_info.command_line? | type) == "string" then "shell" else "Bash" end)) as $t | if (($t | type) != "string") or ((["Bash","PowerShell","bash","powershell","run_shell_command","shell","Execute","launch-process","execute_bash","execute_cmd","runInTerminal","run_in_terminal","run_terminal_command","run_terminal_cmd","monitor","execute_pwsh"] | any(. == $t)) | not) then empty else ((.tool_input.command? | strings) // (.toolInput.command? | strings) // (.toolArgs? | if type == "string" then (try fromjson catch null) else . end | if type == "object" then (.command? | strings) else empty end) // (.tool_info.command_line? | strings) // (.command? | strings) // empty) end end end' 2>/dev/null)" && { printf '%s' "$out"; return 0; }
  fi
  if tool_ok python3 -I -c pass; then
    out="$(printf '%s' "$STDIN_JSON" | python3 -I -c '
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
    printf '%s' "$STDIN_JSON" | jq -rs 'if length == 1 and (.[0] | type) == "object" then .[0] | ((.cwd? | strings) // (.tool_info.cwd? | strings) // (.working_dir? | strings) // (.tool_input.cwd? | strings) // (.workspace_roots[0]? | strings) // empty) else empty end' 2>/dev/null | LC_ALL=C tr -d '\r'   # jq on Windows ends lines with CRLF
    return 0
  fi
  if tool_ok python3 -I -c pass; then
    printf '%s' "$STDIN_JSON" | python3 -I -c '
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
sys.stdout.buffer.write((c or "").encode("utf-8", "replace"))' 2>/dev/null
  fi
}

# Google Antigravity's toolCall payload. Sets IS_ANTIGRAVITY, CMD and AGY_CWD, or returns 1 when any other tool's key is
# present, so a stray toolCall never turns another tool's exit 2 into 0. A missing hookEventName or tool name still scans.
antigravity_read() {
  local out="" flat tc rest str obj name dir v nl='
'
  # Bytes, not characters, since tr stops at a byte that is not valid UTF-8.
  printf '%s' "$STDIN_JSON" | LC_ALL=C tr -d '\n\r' | LC_ALL=C grep -E '"toolCall"[[:space:]]*:[[:space:]]*\{' >/dev/null || return 1
  # Both parsers print + then cwd and each workspacePaths entry on its own line, an empty line, the command and a closing dot,
  # or - for any other shape. A folder name that holds a newline is left out.
  if tool_ok jq -n true; then
    out="$(printf '%s' "$STDIN_JSON" | jq -rs 'if length == 1 and (.[0] | type) == "object" then .[0] | . as $d
      | if (try .toolCall.args.CommandLine catch null | type) == "string"
          and (["tool_name","toolName","tool_info","hook_event_name","tool_input","toolInput","toolArgs","agent_action_name","command"] | map(select(. as $k | $d | has($k))) | length) == 0
        then "+" + ([.cwd, (.workspacePaths | if type == "array" then .[] else empty end)] | map(select(type == "string" and . != "" and (contains("\n") | not)) + "\n") | add // "") + "\n"
          + (if (.toolCall.name // "run_command") == "run_command" then .toolCall.args.CommandLine else "" end) + "."
        else "-" end else "-" end' 2>/dev/null | LC_ALL=C tr -d '\r')" || out=""
  fi
  if [ -z "$out" ] && tool_ok python3 -I -c pass; then
    out="$(printf '%s' "$STDIN_JSON" | python3 -I -c '
import json, sys
try:
    d = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
except Exception:
    d = None
OTHER = ("tool_name", "toolName", "tool_info", "hook_event_name", "tool_input", "toolInput", "toolArgs", "agent_action_name", "command")
tc = d.get("toolCall") if isinstance(d, dict) else None
args = tc.get("args") if isinstance(tc, dict) else None
line = args.get("CommandLine") if isinstance(args, dict) else None
res = "-"
if isinstance(line, str) and not any(k in d for k in OTHER):
    paths, name = d.get("workspacePaths"), tc.get("name")
    dirs = [d.get("cwd")] + (paths if isinstance(paths, list) else [])
    folders = "".join(v + "\n" for v in dirs if isinstance(v, str) and v and "\n" not in v)
    shell = name is None or name is False or name == "run_command"
    res = "+" + folders + "\n" + (line if shell else "") + "."
sys.stdout.buffer.write(res.encode("utf-8", "replace"))' 2>/dev/null)" || out=""
  fi
  if [ -z "$out" ]; then
    # No working tool. Cut the toolCall object out, so its keys and the top-level keys are told apart.
    flat="$(printf '%s' "$STDIN_JSON" | tr -d '\n\r')"
    str='"([^"\\]|\\.)*"'; obj='\{([^{}"]|'"$str"'|\{([^{}"]|'"$str"')*\})*\}'
    # A nested object inside args needs one more level than obj holds.
    obj='\{([^{}"]|'"$str"'|'"$obj"')*\}'
    tc="$(printf '%s' "$flat" | grep -oE '"toolCall"[[:space:]]*:[[:space:]]*'"$obj" | head -1)"
    rest="$(printf '%s' "$flat" | sed -E 's/"toolCall"[[:space:]]*:[[:space:]]*'"$obj"'//')"
    [ -n "$tc" ] || tc="$flat"
    printf '%s' "$rest" | grep -E '"(tool_name|toolName|tool_info|hook_event_name|tool_input|toolInput|toolArgs|agent_action_name|command)"[[:space:]]*:' >/dev/null && return 1
    out="$(printf '%s' "$tc" | grep -oE '"CommandLine"[[:space:]]*:[[:space:]]*'"$str" | head -1 | sed -E 's/^"CommandLine"[[:space:]]*:[[:space:]]*"//; s/"$//' | json_unescape)"
    [ -n "$out" ] || return 1
    name="$(printf '%s' "$tc" | sed -E 's/"args"[[:space:]]*:[[:space:]]*'"$obj"'//' | grep -oE '"name"[[:space:]]*:[[:space:]]*"[^"]*"' | head -1 | sed -E 's/.*:[[:space:]]*"//; s/"$//')"
    [ -z "$name" ] || [ "$name" = "run_command" ] || out=""
    # A pipe, since a here-document needs a temp file that a sandbox can refuse.
    dir="$({
      printf '%s' "$rest" | grep -oE '"cwd"[[:space:]]*:[[:space:]]*'"$str" | head -1 | sed -E 's/^"cwd"[[:space:]]*:[[:space:]]*//'
      printf '%s' "$rest" | grep -oE '"workspacePaths"[[:space:]]*:[[:space:]]*\[([^]"]|'"$str"')*\]' | head -1 | sed -E 's/^"workspacePaths"[[:space:]]*:[[:space:]]*//' | grep -oE "$str"
    } | while IFS= read -r v; do
      v="${v#\"}"; v="$(printf '%s' "${v%\"}" | json_unescape)"
      case "$v" in (''|*"$nl"*) ;; (*) printf '%s\n' "$v" ;; esac
    done)"
    [ -z "$dir" ] || dir="$dir$nl"
    out="+$dir$nl$out."
  fi
  [ "${out#+}" != "$out" ] || return 1
  out="${out#+}"; out="${out%.}"
  IS_ANTIGRAVITY=1; AGY_CWD=""
  # The first real folder wins, so a real cwd always does and a cwd that is not a folder falls back to the workspace.
  while case "$out" in *"$nl"*) ;; *) false ;; esac; do   # no line left ends the loop, whatever the parser printed
    v="${out%%"$nl"*}"; out="${out#*"$nl"}"; [ -n "$v" ] || break
    [ -z "$AGY_CWD" ] && [ -d "$v" ] && AGY_CWD="$v"
  done
  CMD="$out"
}

if [ -n "$STDIN_JSON" ]; then
  # Only a shell tool call (Bash, run_shell_command, Grok run_terminal_command, and kin) carries a shell command. The jq and python3 tiers check the top-level tool_name.
  # The no-tools tier cannot tell a top-level key from a nested one, so it scans rather than skips.
  antigravity_read || CMD="$(payload_command 2>/dev/null | tr -d '\000')"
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
  cmd_text() { { printf '%s\n' "$1" | awk "$INERT_AWK" 2>/dev/null || printf '%s' "$1"; } | awk 'BEGIN { sq=sprintf("%c", 39); dq="\""; bt=sprintf("%c", 96); hd=0 }
    { l=$0
      if (hd) { t=l; sub(/^\t+/, "", t); if (t == hd_end) { hd=0 } else if (!hd_keep) { l="" } ; print l; next }
      if (match(l, /<<-?[ \t]*[\047"]?[A-Za-z_][A-Za-z0-9_]*[\047"]?/) && substr(l, RSTART+2, 1) != "<") {
        tag=substr(l, RSTART, RLENGTH); sub(/^<<-?[ \t]*/, "", tag); gsub(/[\047"]/, "", tag); hd=1; hd_end=tag
        hd_keep = (l ~ /(^|[^A-Za-z0-9_\/-])((ba|z|da|k)?sh|eval|ssh|sudo|su|xargs|python[0-9.]*|node|ruby|perl|docker|kubectl|source)([^A-Za-z0-9_-]|$)/) }
      f=l; sub(/^[ \t]*/, "", f)
      while (f ~ /^[A-Za-z_][A-Za-z0-9_]*=[^ \t]*[ \t]+/) sub(/^[A-Za-z_][A-Za-z0-9_]*=[^ \t]*[ \t]+/, "", f)
      split(f, w, /[ \t]+/); c=w[1]
      simple = (index(l, "$(") == 0 && index(l, bt) == 0 && l !~ /[|;&<>]/)
      if (simple && (c ~ /^(echo|printf|grep|egrep|fgrep|cat|head|tail|wc|sort|uniq|tee)$/ || (index(l, "(") == 0 && tolower(c) ~ /^(write-host|write-output|select-string|get-content)$/))) {
        gsub(sq "[^" sq "]*" sq, sq sq, l); gsub(dq "[^" dq "]*" dq, dq dq, l); sub(/(^|[ \t])#.*$/, "", l) }
      else { gsub(sq, "", l); gsub(dq, "", l) }
      print l }' 2>/dev/null | sed -E 's/\\([A-Za-z0-9])/\1/g'; }
  CMD_MATCH="$(cmd_text "$CMD")"
  # The same command in its plain spelling is read as well, so this can only add a match. On Windows a tool is often a .cmd,
  # .bat or .exe file, a tool may be started by its path, and PowerShell continues a line with a backtick.
  IFS= read -r -d '' PLAIN_AWK <<'PLAIN'
BEGIN {
  sq = sprintf("%c", 39); dq = "\""; bs = sprintf("%c", 92)
  n = split("fastlane eas eas-cli npx npm pnpm yarn bun bunx turbo nx lerna make expo cap react-native ionic cordova flutter dotnet tauri helm-asc asc", a, " ")
  for (i = 1; i <= n; i++) tool[a[i]]
  n = split("exec /c sudo time env call nohup caffeinate arch if then else do while until !", a, " ")
  for (i = 1; i <= n; i++) opens[a[i]] = i
  n = split("@capacitor/cli=cap @expo/cli=expo expo-cli=expo @react-native-community/cli=react-native @tauri-apps/cli=tauri @ionic/cli=ionic", a, " ")
  for (i = 1; i <= n; i++) { split(a[i], p, "="); pkg[p[1]] = p[2] }
}
# One word, as its tool name when it is one. first says that a command starts here. Only there is a bare path dropped, so a
# folder named fastlane stays a folder. Quotes inside quotes are followed four deep, so odd input cannot run for minutes.
function plain(w, first, d,   b, q, k, ext) {
  q = substr(w, 1, 1); b = w
  if ((q == sq || q == dq) && length(w) > 1 && substr(w, length(w)) == q) b = substr(w, 2, length(w) - 2); else q = ""
  k = b; if (match(k, /.@[^@\/]*$/)) k = substr(k, 1, RSTART)
  if (k in pkg) return pkg[k]
  if (k != b && (k in tool)) return k
  k = b; while (match(k, /[\/\\]/)) k = substr(k, RSTART + 1)
  ext = (tolower(k) ~ /[.](bat|cmd|exe|ps1)$/)
  if (ext) { k = tolower(k); sub(/[.][a-z0-9]+$/, "", k) }
  if ((k in tool) && (ext || (first && k != b))) return k
  if (q != "" && d < 4 && index(b, " ")) return q line(b, d + 1) q
  return w
}
function line(s, d,   o, w, c, i, n, q, first) {
  o = ""; w = ""; q = ""; first = 1; n = length(s)
  for (i = 1; i <= n + 1; i++) {
    c = (i > n) ? " " : substr(s, i, 1)
    if (q != "" && i <= n) { w = w c; if (c == q) q = ""; continue }
    if (c == sq || c == dq) { q = c; w = w c; continue }
    if (c == bs && substr(s, i + 1, 1) == " ") { w = w c " "; i++; continue }
    if (c !~ /[ \t;&|(){}]/) { w = w c; continue }
    if (w != "") {
      o = o plain(w, first, d)
      if ((tolower(w) in opens) && (first || opens[tolower(w)] < 3)) first = 1
      else if (w !~ /^([A-Za-z_][A-Za-z0-9_]*=|-)/) first = 0
      w = ""
    }
    if (c != " " && c != "\t") first = 1
    if (i <= n) o = o c
  }
  return o
}
{ held = held $0
  if (held ~ /[ \t]`$/) { held = substr(held, 1, length(held) - 1); next }
  print line(held); held = "" }
END { if (held != "") print line(held) }
PLAIN
  CMD_PLAIN="$(printf '%s\n' "$CMD" | LC_ALL=C awk "$PLAIN_AWK" 2>/dev/null)"
  [ -z "$CMD_PLAIN" ] || [ "$CMD_PLAIN" = "$CMD" ] || CMD_MATCH="$CMD_MATCH
$(cmd_text "$CMD_PLAIN")"
  # Only act on submission style commands. Otherwise stay silent.
  # Installing a package named like a submit tool (npm install bundletool) is not a submit.
  CMD_MATCH="$(printf '%s' "$CMD_MATCH" | sed -E 's/(npm|pnpm|yarn|bun|brew|pip3?|gem|cargo)[[:space:]]+(install|add|i|uninstall|remove)([[:space:]][^;&|$`]*)?//g')"
  # A Debug publish is a local build, never a store upload.
  CMD_MATCH="$(printf '%s' "$CMD_MATCH" | sed -E 's/dotnet[[:space:]]+publish[^;&|]*(-c|--configuration)[[:space:]=]+[Dd]ebug[^;&|]*//g')"
  # fastlane global options sit before the action or lane (fastlane --env production deliver). Drop them.
  fl_norm() { printf '%s' "$1" | sed -E ':a
s/(fastlane)[[:space:]]+--env([[:space:]]+|=)[^-[:space:];&|][^[:space:];&|]*/\1/
ta
s/(fastlane)[[:space:]]+--?[A-Za-z][A-Za-z0-9_-]*/\1/
ta'; }
  CMD_MATCH="$(fl_norm "$CMD_MATCH")"
  SUBMIT_RE='fastlane[[:space:]]+(run[[:space:]]+)?(deliver|pilot|supply|submit|appstore|testflight|upload_to_app_store|upload_to_testflight|upload_to_play_store)([^A-Za-z0-9_]|$)|eas(-cli)?(@[^[:space:]]+)?([[:space:]]+--?[A-Za-z][A-Za-z0-9-]*([=[:space:]][^-[:space:]][^[:space:]]*)?)*[[:space:]]+(submit|build)|xcrun[[:space:]]+(altool|notarytool)|transporter|gradlew?[^&|;]*(bundleRelease|assembleRelease|publish[A-Za-z]*(Bundle|Apk|Apps)|promote[A-Za-z]*Artifact)|bundletool|xcodebuild[^&|;]*archive|flutter[[:space:]]+build[[:space:]]+(ipa|appbundle|apk|ios)|(npx|bunx|dlx|(npm|pnpm|bun)[[:space:]]+(exec|x))([[:space:]]+--([A-Za-z-]+(=[^[:space:]]+)?)?|[[:space:]]+-[A-Za-z]+)*[[:space:]]+testflight(@[^[:space:]]+)?([[:space:]]|$)|(npx[[:space:]]+)?(expo(@[^[:space:]]+)?[[:space:]]+(prebuild|run:ios|run:android|submit|upload:(ios|android)|build:(ios|android))|cap[[:space:]]+(sync|build|run|copy|open)|react-native(@[^[:space:]]+)?[[:space:]]+run-(ios|android))|ionic[[:space:]]+capacitor[[:space:]]+(build|run)|cordova[[:space:]]+build([[:space:]]+--release)?|(^|[^A-Za-z0-9_])unity(-editor|\.exe)?[[:space:]][^;&|]*-buildtarget[[:space:]]+(ios|android)|dotnet[[:space:]]+publish[^;&|]*(-f|--framework)[[:space:]=]+net[0-9.]+-(ios|android)|tauri[[:space:]]+(ios|android)[[:space:]]+build|helm-asc[^;&|]*([[:space:]]builds?[[:space:]]+upload|--submit|[[:space:]]submissions?[[:space:]]+(create|submit)|[[:space:]]review-submissions?)|(^|[[:space:]/])asc[[:space:]]+(builds?[[:space:]]+upload|submissions?[[:space:]]+(create|submit)|review-submissions?)|app-store-connect[[:space:]]+publish'
  UPLOAD_ACTION_RE='(^|[^A-Za-z0-9_])(upload_to_app_store|upload_to_testflight|upload_to_play_store|deliver|pilot|supply|appstore|testflight)([^A-Za-z0-9_]|$)'
  # A custom fastlane lane submits when a word in its name says so, when its Fastfile block calls an
  # upload action, or when the lane is a variable the guard cannot read (scanned, never assumed safe).
  fastlane_lane_submits() {  # every lane the command starts, not only the first
    local one
    while IFS= read -r one; do
      [ -z "$one" ] || ! lane_submits "$one" || return 0
    done <<LANES
$(printf '%s\n' "$1" | tr ';&|' '\n\n\n' | grep fastlane | awk '!seen[$0]++')
LANES
    return 1
  }
  lane_submits() {
    local lane ff
    lane="$(printf '%s' "$1" | sed -nE 's/.*(^|[^A-Za-z0-9_.\/-])fastlane[[:space:]]+((ios|android|mac)[[:space:]]+)?([$`]|[A-Za-z_][A-Za-z0-9_]*).*/\4/p' | head -1)"
    [ -z "$lane" ] && return 1
    case "$lane" in '$'*|'`'*) return 0 ;; esac
    case "$lane" in *[!A-Za-z0-9_]*) return 1 ;; esac
    printf '%s' "$lane" | tr '_' '\n' | grep -ixE 'release|beta|deploy|production|prod|publish|submit|upload|appstore|playstore|testflight|distribute' >/dev/null && return 0
    while IFS= read -r ff; do
      [ -f "$ff" ] || continue
      awk -v n="$lane" '$0 ~ "lane[[:space:]]+:" n "([^A-Za-z0-9_]|$)" { on=1; next } on && /^[[:space:]]*(private_)?lane[[:space:]]+:/ { on=0 } on' "$ff" 2>/dev/null \
        | grep -E "$UPLOAD_ACTION_RE" >/dev/null && return 0
    done <<FASTFILES
$(find "$DIR" -maxdepth 3 -name Fastfile -not -path '*/node_modules/*' 2>/dev/null | head -5)
FASTFILES
    return 1
  }
  submits() { set -- "$(fl_norm "$1")"; printf '%s' "$1" | grep_q -iE "$SUBMIT_RE" || printf '%s' "$1" | grep_q -E 'gradlew?[[:space:]]+\$' || fastlane_lane_submits "$1"; }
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
      all=0; printf '%s' "$rseg" | grep_q -E '(^|[^A-Za-z0-9_./-])(turbo|lerna)[[:space:]]|(^|[^A-Za-z0-9_./-])nx[[:space:]]|[[:space:]](-r|--recursive|-ws|--workspaces|foreach)([[:space:]=]|$)' && all=1
      files="$(find "$DIR" -maxdepth 6 \( -type d \( -name node_modules -o -name .git -o -name Pods -o -name build \) -prune \) -o \( -name package.json -o -name project.json \) -print 2>/dev/null | head -200)"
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
            tr -d '\n' < "$f" 2>/dev/null | grep -E "\"name\"[[:space:]]*:[[:space:]]*\"$pat\"" >/dev/null && echo "$f"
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
    local sg
    runner_body "$CMD_MATCH"
    printf '%s\n' "$CMD_MATCH" | tr ';&|$()`' '\n\n\n\n\n\n\n' \
      | grep -E 'npm|bun|yarn|turbo|lerna|nx|make' | awk '!seen[$0]++' | while IFS= read -r sg; do   # only a runner has a body
      [ -n "$sg" ] && runner_body "$sg"
    done
  }
  # Cheap exit for the everyday command. Nothing below runs unless a submit tool or a wrapper is named.
  if ! printf '%s' "$CMD_MATCH" | grep_q -iE "$SUBMIT_RE" \
    && ! printf '%s' "$CMD_MATCH" | grep_q -E '(^|[^A-Za-z0-9_./-])(fastlane|npm|pnpm|bun|yarn|make|turbo|nx|lerna)[[:space:]]|gradlew?[[:space:]]+\$'; then
    exit 0
  fi
  DIR="${CLAUDE_PROJECT_DIR:-}"
  if [ -z "$DIR" ]; then
    if [ "$IS_ANTIGRAVITY" -eq 1 ]; then PCWD="$AGY_CWD"; else PCWD="$(payload_cwd 2>/dev/null)"; fi
    if [ -n "$PCWD" ] && [ -d "$PCWD" ]; then DIR="$PCWD"
    elif [ -n "${GEMINI_PROJECT_DIR:-}" ] && [ -d "${GEMINI_PROJECT_DIR}" ]; then DIR="$GEMINI_PROJECT_DIR"
    elif [ -n "${AUGMENT_PROJECT_DIR:-}" ] && [ -d "${AUGMENT_PROJECT_DIR}" ]; then DIR="$AUGMENT_PROJECT_DIR"
    else DIR="$PWD"; fi
  fi
  # A leading "cd <dir> &&" scopes the scan to that app (an EAS monorepo submits from apps/<app>).
  # The target must resolve inside the project root, otherwise the root is scanned as before.
  FIRST="$(printf '%s' "$CMD" | head -1)"
  CD_COUNT="$(printf '%s' "$CMD" | grep -oE '(^|[;&|(][[:space:]]*)(cd|pushd|popd|source|\.)[[:space:]]' | wc -l | tr -d ' ')"
  if [ "$CD_COUNT" -eq 1 ] && printf '%s' "$FIRST" | grep_q -E '^[[:space:]]*cd[[:space:]]+[^&|;]+(&&|;)'; then
    TARGET="$(printf '%s' "$FIRST" | sed -E 's/^[[:space:]]*cd[[:space:]]+//; s/[[:space:]]*(&&|;).*$//; s/^"(.*)"$/\1/; s/^'"'"'(.*)'"'"'$/\1/')"
    TARGET="${TARGET//\$\{CLAUDE_PROJECT_DIR\}/$DIR}"; TARGET="${TARGET//\$CLAUDE_PROJECT_DIR/$DIR}"
    case "$TARGET" in /*|[A-Za-z]:[/\\]*) ;; '~'*) TARGET="${HOME:-}${TARGET#\~}" ;; *) TARGET="$DIR/$TARGET" ;; esac
    if [ -d "$TARGET" ]; then
      REAL_T="$(cd "$TARGET" 2>/dev/null && pwd -P)"; REAL_R="$(cd "$DIR" 2>/dev/null && pwd -P)"
      case "$REAL_T/" in "$REAL_R"/*) DIR="$REAL_T" ;; esac
    fi
  fi
  if ! submits "$CMD_MATCH"; then
    WRAPPED="$(wrapper_body)"
    WRAPPED="$({ printf '%s\n' "$WRAPPED"; printf '%s\n' "$WRAPPED" | sed -E 's/^("[^"]*"[[:space:]]*:)/\1 /' | LC_ALL=C awk "$PLAIN_AWK" 2>/dev/null; } | tr -d "\"'\\\\")"
    { [ -n "$WRAPPED" ] && submits "$WRAPPED"; } || exit 0
  fi
fi

# See docs/CROSS-PLATFORM-FRAMEWORKS.md: an Android-only command beats a committed ios/
# folder for the Apple-only checks below (standalone mode has no CMD, unaffected).
CMD_TARGET_ANDROID_ONLY=0
# Each distinct segment below costs a few processes. Past this many the Apple checks simply stay on, so a very long
# command cannot run into the hook timeout, which would let the submit through unchecked.
SEG_MAX=300
case "${OSTYPE:-}" in msys*|cygwin*) SEG_MAX=60 ;; esac   # a process start is far slower on Windows
# An Android token must be the gradle task, the platform flag or the build verb itself, never a word inside another argument.
W_END='([[:space:]]|$)'
AND_TARGET_RE="(^|[[:space:]])flutter[[:space:]]+build[[:space:]]+(apk|appbundle)$W_END|(^|[[:space:]/\\])[.]?gradlew?([.]bat)?([[:space:]]+[^[:space:]]+)*[[:space:]]+:?([A-Za-z0-9_.-]+:)*(assembleRelease|bundleRelease)$W_END|(^|[[:space:]])(run-android|run:android)$W_END|(^|[[:space:]])(-p|--platform)([[:space:]]+|=)android$W_END|capacitor[[:space:]]+android$W_END|(^|[[:space:]])-buildtarget[[:space:]]+android$W_END|(^|[[:space:]=])net[0-9.]+-android$W_END|tauri[[:space:]]+android$W_END"
# An Apple upload in a segment means that segment is never Android, whatever words its arguments carry.
IOS_TARGET_RE='\bios\b|\bipa\b|xcodebuild|altool|notarytool|transporter|fastlane[[:space:]]+(run[[:space:]]+)?(deliver|pilot|appstore|testflight|upload_to_app_store|upload_to_testflight)([^A-Za-z0-9_]|$)'
if [ -n "$CMD" ]; then
  # Each submitting segment is classified on its own. Android only means every submit in the command is Android.
  SEG_SUBMITS=0; SEG_ALL_AND=1
  # Beside an Android submit only a known harmless command keeps it Android only. Anything else may upload to Apple.
  SAFE_SEG_RE='^(cd|pushd|popd|echo|printf|export|unset|set|true|false|:|test|sleep|ls|pwd|mkdir|rm|cp|mv|cat|touch|tee|grep|head|tail|wc|date|clear)$'
  SUBST=0; printf '%s' "$CMD" | grep_q -E '\$\(|`|<\(|>\(|=\(' && SUBST=1
  SEG_N=0
  while IFS= read -r SEG; do
    # One segment that is not Android beside a submit already settles it.
    [ "$SEG_ALL_AND" -eq 0 ] && [ "$SEG_SUBMITS" -gt 0 ] && break
    SEG_N=$((SEG_N+1)); [ "$SEG_N" -le "$SEG_MAX" ] || { SEG_SUBMITS=1; SEG_ALL_AND=0; break; }
    W1="$(printf '%s' "$SEG" | awk '{ sub(/^[ \t({!]+/, ""); while (match($0, /^[A-Za-z_][A-Za-z0-9_]*=[^ \t]*[ \t]+/)) $0 = substr($0, RLENGTH + 1); print $1 }')"
    [ -n "$W1" ] || continue
    if ! submits "$SEG"; then
      { [ "$SUBST" -eq 0 ] && printf '%s' "$W1" | grep_q -E "$SAFE_SEG_RE"; } || SEG_ALL_AND=0
      continue
    fi
    SEG_SUBMITS=$((SEG_SUBMITS+1))
    SEGN="$(fl_norm "$SEG")"
    { printf '%s' "$SEGN" | grep_q -iE "$AND_TARGET_RE" && ! printf '%s' "$SEGN" | grep_q -iE "$IOS_TARGET_RE"; } || SEG_ALL_AND=0
  done <<SEGS
$(printf '%s' "$CMD" | grep_q -iE "$IOS_TARGET_RE" || printf '%s\n' "$CMD_MATCH" | tr ';&|' '\n\n\n' | awk 'NF && !seen[$0]++')
SEGS
  if printf '%s' "$CMD" | grep_q -iE "$IOS_TARGET_RE"; then
    :   # an Apple word anywhere in the command keeps the Apple checks, as on main
  elif [ "$SEG_SUBMITS" -gt 0 ]; then
    [ "$SEG_ALL_AND" -eq 1 ] && CMD_TARGET_ANDROID_ONLY=1
  # A wrapped submit (npm run, make) names no tool in the command itself, so the whole command decides, as before.
  elif printf '%s' "$CMD" | grep_q -iE "$AND_TARGET_RE" && ! printf '%s' "$CMD" | grep_q -iE "$IOS_TARGET_RE"; then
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
      print k sep b }' | awk '!seen[$0]++')"
    NQ_SUB=0; NQ_AND=1; NQ_WRAP=0; NQ_WRAP_AND=1
    [ "$(printf '%s\n' "$CMD_PAIRS" | wc -l)" -le "$SEG_MAX" ] || { CMD_PAIRS=""; NQ_AND=0; NQ_WRAP_AND=0; }
    while IFS="$NQ_SEP" read -r NQK NQB; do
      NQW="$(printf '%s' "$NQK" | awk '{ sub(/^[ \t({!]+/, ""); while (match($0, /^[A-Za-z_][A-Za-z0-9_]*=[^ \t]*[ \t]+/)) $0 = substr($0, RLENGTH + 1); print $1 }')"
      [ -n "$NQW" ] || continue
      if submits "$NQK"; then
        NQ_SUB=$((NQ_SUB+1))
        printf '%s' "$NQB" | grep_q -iE "$AND_TARGET_RE" || NQ_AND=0
        # the outer arguments of bash -c, sh -c or eval never reach the quoted command, so they name no target
        printf '%s' "$NQB" | grep_q -E '(^|[[:space:]/])(bash|sh|zsh|dash|ksh|fish|eval)([[:space:]]|$)' && NQ_AND=0
        # a submit seen only inside quotes runs in another program (python -c, ruby -e), which never passes it the outer arguments
        submits "$NQB" || NQ_AND=0
      elif ! printf '%s' "$NQW" | grep_q -E "$SAFE_SEG_RE"; then
        NQ_AND=0; NQ_WRAP=$((NQ_WRAP+1))
        printf '%s' "$NQB" | grep_q -iE "$AND_TARGET_RE" || NQ_WRAP_AND=0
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
if [ "$CMD_TARGET_ANDROID_ONLY" -eq 1 ] && ! { printf '%s' "$CMD" | grep_q -iE 'build[[:space:]]+(apk|appbundle)\b|assembleRelease|bundleRelease|run-android|run:android|--platform[[:space:]]+android\b|capacitor[[:space:]]+android\b|-buildtarget[[:space:]]+android|net[0-9.]+-android|tauri[[:space:]]+android\b' \
  && ! printf '%s' "$CMD" | grep_q -iE '\bios\b|\bipa\b|xcodebuild|altool|notarytool'; }; then
  CMD_TARGET_ANDROID_ONLY=0
fi
CMD_TARGET_IOS_ONLY=0
if [ -n "$CMD" ] && printf '%s' "$CMD" | grep_q -iE '(-p|--platform)[[:space:]=]+ios([^A-Za-z]|$)' \
  && ! printf '%s' "$CMD" | grep_q -iE 'android|(-p|--platform)[[:space:]=]+all'; then
  CMD_TARGET_IOS_ONLY=1
fi

[ -z "$DIR" ] && DIR="$PWD"
[ -d "$DIR" ] || { log_err "project dir not found. $DIR"; cursor_reply 0; exit 0; }

# Windows only. A C: path becomes the /c/ spelling that every check compares, and a trailing slash stays.
case "${OSTYPE:-}" in msys*|cygwin*)
  _d="$(cd "$DIR" 2>/dev/null && builtin pwd)" && case "$DIR" in */) DIR="${_d%/}/" ;; *) DIR="$_d" ;; esac ;;
esac

[ -L "${DIR%/}" ] && DIR="$(cd "$DIR" 2>/dev/null && pwd -P)"   # find never descends a symlinked start point (issue #612)

# Every text file once, into one blob, so a hundred grep_has calls read one file instead of every file
# each (issue #612). The empty pattern keeps every line, -I drops binaries as before, the end marker proves a complete write.
BLOB_END="~~ascg~blob~end~$$~${RANDOM}~~"
build_blob() {
  BLOB_OK=0
  : > "$FILELIST.blob" 2>/dev/null || return 0
  [ -s "$FILELIST" ] || { BLOB_OK=1; return 0; }
  tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIh -e '' >> "$FILELIST.blob" 2>/dev/null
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

# Prints the first file:line that matches $1, or nothing. With $2 = manifest only AndroidManifest.xml counts.
# A <uses-permission> with tools:node="remove" strips a permission that an SDK merges in, so the merged manifest
# declares none. A removal scoped with tools:selector strips one library only, so the others still merge it in.
permission_at() {
  local re="$1" hits f n
  grep_has "$re" || return 0
  hits="$(tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIls -e "$re" 2>/dev/null)"
  [ "${2:-}" = "manifest" ] && hits="$(grep '/AndroidManifest[.]xml$' <<< "$hits")"
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    case "$f" in */AndroidManifest.xml)  # one element per line, so a tools:node on the next line is read
      [ -n "$(tr '\n\r\t' '   ' < "$f" | tr '<' '\n' | grep -E -e "$re" | grep -Ev "tools:node[[:space:]]*=[[:space:]]*[\"']remove[\"']" ; tr '\n\r\t' '   ' < "$f" | tr '<' '\n' | grep -E -e "$re" | grep -E 'tools:selector')" ] || continue ;;
    esac
    n="$(grep -En -m1 -e "$re" "$f" 2>/dev/null | cut -d: -f1)"
    printf '%s%s' "$(rel_of "$f")" "${n:+:$n}"
    return 0
  done <<< "$hits"
}

# braintree as on main, except right after @, the npm helper scope (sanitize-url), which is not the payment SDK.
BRAINTREE_SDK='(^|[^@])braintree'
# Stripe, StripeSDK or Stripe.apiKey, not a UI word such as Stripes or StripedRow.
STRIPE_SDK='Stripe([^a-z]|$)'

# Lockfiles stay in the source list, since a native module pulled in by a JS dependency may be named only there.
# The funding or resolved URL of a dependency is not app code, so the checks that read one as app code skip them (#2431).
LOCK_RE='/(package-lock[.]json|npm-shrinkwrap[.]json|pnpm-lock[.]yaml)$'
nolock_has() {  # grep_has over the source list without lockfiles. Tests the output, never the pipeline exit status
  # Fast path. no match in any file means no match outside the lockfiles either, so both paths agree.
  grep_has "$1" || return 1
  [ -n "$(grep -Ev "$LOCK_RE" "$FILELIST" | tr '\n' '\0' | xargs -0 grep -EIl -e "$1" 2>/dev/null | head -n 1)" ]
}

# cap sync copies the web build into the native project. This prints the first line of such a file that matches once the
# CapacitorCookies web plugin and Firebase's read of its own cookie are cut out. Any other shape stays in (#2506).
CAP_COOKIE_PY='import re, sys
with open(sys.argv[1], encoding="utf-8", errors="surrogateescape", newline="") as fh:
    s = fh.read()
pat = re.compile(sys.argv[2])
# Each method with a pattern it always holds and the number of matches in it.
METHODS = (("getCookies", "CAP_COOKIE", 1), ("setCookie", r"document\.cookie\s*=\s*`\$\{[\w$]+\}=\$\{", 2), ("deleteCookie", r"document\.cookie\s*=\s*`\$\{[\w$]+\.key\}=; Max-Age=0`", 1), ("clearCookies", r"document\.cookie\s*=\s*[\w$]+\.replace\(/\^ \+/,\s*[^)]*\)\.replace\(/=\.\*/,\s*`=;expires=", 2), ("clearAllCookies", r"\.clearCookies\(\)", 0))
SKIP = re.compile(r"\x22(?:\\.|[^\x22\\\n])*\x22|\x27(?:\\.|[^\x27\\\n])*\x27|//[^\n]*|/\*.*?\*/|(?<=\()/(?:\\.|[^/\\\n])+/", re.S)

def close(i):  # the index after the brace that closes the one before i. An open quote or a slash that is no comment or (/regex/ gives up
    stack = ["{"]
    while stack:
        c = s[i]
        if stack[-1] == "`":
            if c == "\\":
                i += 1
            elif c == "`":
                stack.pop()
            elif s.startswith("${", i):
                stack.append("{")
                i += 1
        else:
            m = SKIP.match(s, i)
            if m:
                i = m.end()
                continue
            if c in "/\x22\x27":
                raise ValueError
            if c in "{`":
                stack.append(c)
            elif c == "}":
                stack.pop()
        i += 1
    return i

def plugin_end(i):  # the end of the five methods that start at i, or None
    for name, mark, hits in METHODS:
        m = re.compile(r"\s*(?:async\s+)?" + name + r"\s*\(\s*[\w$]*\s*\)\s*\{").match(s, i)
        if not m:
            return None
        start, i = i, close(m.end())
        if not re.search(mark, s[start:i]) or len(pat.findall(s, start, i)) != hits:
            return None
    return i if re.compile(r"\s*\}").match(s, i) else None

cuts = [m.span() for m in re.finditer(r"document\.cookie\.match\(/__FIREBASE_DEFAULTS__=\(\[\^;\]\+\)/\)", s)]
for m in re.finditer(r"(?:async\s+)?getCookies\s*\(", s):
    if re.search(r"\bclass\b[^{}]*\{\s*$", s[max(0, m.start() - 300):m.start()]):
        try:
            end = plugin_end(m.start())
        except (IndexError, ValueError):
            end = None
        if end:
            cuts.append((m.start(), end))
        else:
            break
t = list(s)   # one copy of the file, not one per cut
for a, b in cuts:
    t[a:b] = re.sub(r"[^\n]", " ", s[a:b])
s = "".join(t)
m = pat.search(s)
print(s.count("\n", 0, m.start()) + 1 if m else "-")'
web_cookie_at() {  # prints the first file:line that matches $1, lockfiles and the framework code of a synced web build aside
  local f n root
  grep_has "$1" || return 0
  root="$(cd "$DIR" 2>/dev/null && pwd -P)"
  grep -Ev "$LOCK_RE" "$FILELIST" | tr '\n' '\0' | xargs -0 grep -EIl -e "$1" 2>/dev/null | while IFS= read -r f; do
    n=""
    case "$root/${f#"${DIR%/}"/}" in
      */ios/App/App/public/*|*/android/app/src/main/assets/public/*)
        # "-" says nothing is left. No python3, an unreadable file or any other answer gives the plain result below.
        if n="$(python3 -I -c "$CAP_COOKIE_PY" "$f" "$1" </dev/null 2>/dev/null)"; then :; else n=""; fi
        [ "$n" = - ] && continue
        case "$n" in *[!0-9]*) n="" ;; esac ;;
    esac
    [ -n "$n" ] || n="$(grep -En -m1 -e "$1" "$f" 2>/dev/null | cut -d: -f1)"
    printf '%s%s' "$(rel_of "$f")" "${n:+:$n}"
    break
  done
}

APPLE_SRC_RE='[.](swift|m|mm|h)$'
apple_has() {  # 0 if regex found in a Swift or Objective-C source. Compose, Flutter and JS share names like Image( and Button
  [ -s "$FILELIST" ] || return 1
  local out
  out="$(grep -E "$APPLE_SRC_RE" "$FILELIST" | tr '\n' '\0' | xargs -0 grep -EIls -e "$1" 2>/dev/null | head -1)"
  [ -n "$out" ]
}

# ImageCreator() and ImageCreator. in Swift or Objective-C, after comments and strings are skipped.
# A mention in a comment or a string is not a call. The sheet APIs are a different type, so they never match.
# Sets IMAGECREATOR_HIT to file:line. Test directories are already out of the file list.
apple_imagecreator_hit() {
  IMAGECREATOR_HIT=""
  [ -s "$FILELIST" ] || return 1
  command -v python3 >/dev/null 2>&1 || return 1
  local out
  # The list goes in on stdin, so one process sees every file and a declaration in any of them counts.
  out="$(grep -E "$APPLE_SRC_RE" "$FILELIST" | python3 -I -c "$(cat <<'ICPY'
import re
import sys

def use_at(text, i, end):
    name = "ImageCreator"
    if not text.startswith(name, i):
        return False
    if i and (text[i - 1].isalnum() or text[i - 1] == "_"):
        return False
    k = i + len(name)
    if k < end and (text[k].isalnum() or text[k] == "_"):
        return False
    # A type the app declares under this name is the app own type, not the Image Playground one.
    global DECLARED
    b = i - 1
    while b >= 0:
        if text[b] == chr(10):
            ls = text.rfind(chr(10), 0, b) + 1
            c = text.find("//", ls, b)
            b = (c if c >= 0 else b) - 1
        elif text[b].isspace():
            b -= 1
        elif text[b] == "/" and b and text[b - 1] == "*" and text.rfind("/*", 0, b - 1) >= 0:
            b = text.rfind("/*", 0, b - 1) - 1
        else:
            break
    w = b
    while w >= 0 and (text[w].isalnum() or text[w] == "_"):
        w -= 1
    t2 = k
    while t2 < end and text[t2].isspace():
        t2 += 1
    # A type from another module, as in RenderingKit::ImageCreator.
    if i >= 2 and text[i - 2:i] == "::" and not text[:i - 2].endswith("ImagePlayground"):
        return False
    # A constrained type parameter, as in <ImageCreator: P>, <T, ImageCreator: P> or where ImageCreator: P.
    generic = decl_generic(text, b) or t2 < end and text[t2] == ":" and not text.startswith("::", t2) and b >= 0 and (text[b] in ("<", ",") or text[w + 1:b + 1] == "where")
    # A C typedef names its alias last, as in typedef Renderer ImageCreator;
    st = max(text.rfind(";", 0, i), text.rfind(chr(123), 0, i), text.rfind(chr(125), 0, i)) + 1
    typedef = t2 < end and text[t2] in (";", ",") and "typedef" in text[st:i].split()
    if not typedef and t2 < end and text[t2] in (";", ",") and b >= 0 and text[b] == chr(125):
        # An anonymous body, as in typedef struct { int width; } ImageCreator;
        m = open_of(text, b)
        st = max(text.rfind(";", 0, m), text.rfind(chr(123), 0, m), text.rfind(chr(125), 0, m)) + 1 if m > 0 else m
        typedef = m > 0 and "typedef" in text[st:m].split()
    if text[w + 1:b + 1] == "typealias" and t2 < end and text[t2] == "=":
        rhs = text[t2 + 1:end].lstrip()
        q = len("ImagePlayground.ImageCreator")
        if rhs.startswith("ImagePlayground.ImageCreator") and not (rhs[q:q + 1].isalnum() or rhs[q:q + 1] == "_"):
            # An alias back to the Image Playground type is not an app type of the same name.
            return False
    if generic or typedef or text[w + 1:b + 1] in DECL_WORDS:
        # A text scan cannot follow Swift lookup through nesting, extensions or subclasses, so any
        # app type of this name silences unqualified calls. Missing one is never worse than main.
        DECLARED = True
        return False
    t = k
    while t < end and text[t] in " \t":
        t += 1
    if t < end and text[t] in "?!":
        t2 = t + 1
        while t2 < end and text[t2] in " \t":
            t2 += 1
        if t2 < end and text[t2] in "(.":
            return True
    if t < end and text[t] in "(.":
        return True
    b = i - 1
    while b >= 0 and text[b] in " \t":
        b -= 1
    if b >= 0 and text[b] == "[":
        if t < end and (text[t].isalnum() or text[t] == "_"):
            return True
    return False

NEST = False
CUR = ""
DECLARED = False
HITS = []
SKIP = dict()
IMPORTS = set()
EXPORTED = []
QUIET = set()
CODE = dict()

def decl_generic(text, b):
    # True when the name opens or follows a comma in a generic parameter list, as in func f<T, ImageCreator>.
    if b < 0 or text[b] not in ("<", ","):
        return False
    depth = 0
    j = b if text[b] == "<" else b - 1
    while j >= 0:
        c = text[j]
        if c in "{};":
            return False
        if c == ">" and not (j and text[j - 1] == "-"):
            depth += 1
        elif c == "<":
            if depth == 0:
                break
            depth -= 1
        j -= 1
    if j < 0:
        return False
    head = text[max(0, j - 200):j].split()
    if head and head[-1] in ("init", "subscript"):
        return True
    return len(head) >= 2 and head[-2] in ("func", "struct", "class", "enum", "actor", "typealias", "protocol")

def no_comments(text):
    # Blank out comments and string contents with spaces, keeping every offset and line break.
    out = list(text)
    i, n, depth = 0, len(text), 0
    while i < n:
        if text.startswith("/*", i):
            depth += 1
            out[i] = out[i + 1] = " "
            i += 2
        elif depth and text.startswith("*/", i):
            depth -= 1
            out[i] = out[i + 1] = " "
            i += 2
        elif depth:
            if text[i] != chr(10):
                out[i] = " "
            i += 1
        elif text.startswith("//", i):
            e = text.find(chr(10), i)
            e = n if e < 0 else e
            for j in range(i, e):
                out[j] = " "
            i = e
        elif text[i] == "/" and text[i + 1:i + 2] not in ("", " ", "=", chr(10)) and (text[:i].rstrip()[-1:] in ("=", "(", ",", ":", "[", chr(123), "!", "&", "|", "?", ";") or text[:i].rstrip().endswith("return")):
            # A bare regex literal /.../ can hold braces.
            j = i + 1
            while j < n and text[j] != "/" and text[j] != chr(10):
                j += 2 if text[j] == chr(92) else 1
            if j < n and text[j] == "/":
                for m in range(i + 1, j):
                    out[m] = " "
                i = j + 1
            else:
                i += 1
        elif text[i] == "#" and text[i:].lstrip("#").startswith("/"):
            # A Swift regex literal #/.../# can hold braces and quotes.
            h = len(text[i:]) - len(text[i:].lstrip("#"))
            close = "/" + "#" * h
            e = text.find(close, i + h + 1)
            e = n if e < 0 else e
            for m in range(i + h + 1, e):
                if text[m] != chr(10):
                    out[m] = " "
            i = e + len(close)
        elif text[i] == "#" and text[i:].lstrip("#").startswith(chr(34)):
            h = len(text[i:]) - len(text[i:].lstrip("#"))
            q = chr(34) * 3 if text.startswith(chr(34) * 3, i + h) else chr(34)
            close = q + "#" * h
            j = i + h + len(q)
            e = text.find(close, j)
            e = n if e < 0 else e
            for m in range(j, e):
                if text[m] != chr(10):
                    out[m] = " "
            i = e + len(close)
        elif text[i] == chr(34):
            q = chr(34) * 3 if text.startswith(chr(34) * 3, i) else chr(34)
            j = i + len(q)
            while j < n and not text.startswith(q, j) and (len(q) == 3 or text[j] != chr(10)):
                if text[j] == chr(92):
                    if text[j] != chr(10):
                        out[j] = " "
                    j += 1
                if j < n and text[j] != chr(10):
                    out[j] = " "
                j += 1
            i = j + len(q)
        else:
            i += 1
    return "".join(out)

def gates_27(code, keys=("#unavailable(",)):
    # Code under #unavailable(iOS N), or in the else of #available(iOS N), runs only below N.
    # It never reaches 27 when every listed version N is 27.0 or lower.
    for key in keys:
        k = code.find(key)
        while k >= 0:
            e = code.find(")", k)
            vers = []
            for part in code[k + len(key):e if e > 0 else len(code)].replace(",", " ").split():
                nums = part.split(".")
                if nums[0].isdigit():
                    vers.append((int(nums[0]), int(nums[1]) if len(nums) > 1 and nums[1].isdigit() else 0))
            # 27.1 still lets 27.0 through, so the whole version must be 27.0 or lower.
            if vers and max(vers) <= (27, 0):
                return True
            k = code.find(key, k + 1)
    return False

def open_of(code, j):
    # The offset of the brace that the closing brace at j matches, or -1.
    level = 0
    while j >= 0:
        if code[j] == chr(125):
            level += 1
        elif code[j] == chr(123):
            level -= 1
            if level == 0:
                return j
        j -= 1
    return -1

def head_of(code, k, pos=False):
    # The condition before the brace at k. Scans back past parentheses, which hold any closure,
    # and across a line break only when the condition continues on the next line.
    depth = 0
    j = k - 1
    while j >= 0:
        c = code[j]
        if c == ")":
            depth += 1
        elif c == "(":
            depth -= 1
        elif depth <= 0 and c == chr(125) and not code[j + 1:k].strip():
            # A trailing closure right before the brace can belong to the condition, as in
            # if #unavailable(iOS 27), items.contains { $0 > 0 } { ... }.
            m = open_of(code, j)
            hm = head_of(code, m) if m > 0 and (code[:m].rstrip()[-1:].isalnum() or code[:m].rstrip()[-1:] in (")", "_")) else ""
            if hm.split(" ")[0] in ("if", "guard", "while") or hm.startswith("else if"):
                j = m - 1
                continue
            break
        elif depth <= 0 and c in (chr(123), chr(125), ";"):
            break
        elif depth <= 0 and c == chr(10):
            prev = code[code.rfind(chr(10), 0, j) + 1:j].rstrip()
            cur = code[j + 1:k].strip()
            # A blank line, including one that held a comment, does not end the condition.
            ends_kw = prev.split()[-1:] in (["guard"], ["if"], ["while"])
            if cur and prev.strip() and not ends_kw and not prev.endswith((",", "&&", "||", "(", "=")) and not cur.startswith((",", "&&", "||", ")", "else")):
                break
        j -= 1
    if pos:
        return j + 1
    h = " ".join(code[j + 1:k].split())
    for key in ("#available", "#unavailable"):
        h = h.replace(key + " (", key + "(")
    return h

def outer(h):
    # The condition with every parenthesised group removed except the version list of an availability check.
    out = []
    i = 0
    while i < len(h):
        if h[i] == "(" and not "".join(out).rstrip().endswith(("#available", "#unavailable")):
            depth = 0
            while i < len(h):
                depth += {"(": 1, ")": -1}.get(h[i], 0)
                i += 1
                if depth == 0:
                    break
            continue
        out.append(h[i])
        i += 1
    return "".join(out)

def alone(h, key, joins):
    # True when no other clause is joined to the availability check by joins.
    k = h.find(key)
    e = h.find(")", k)
    rest = h[:k] + h[e + 1:] if k >= 0 and e > 0 else h
    return not any(j in rest for j in joins)

def first_word(s):
    # The leading keyword of a statement, so return(nil) and if(x) read as return and if.
    m = re.match(r"\s*([A-Za-z_]+)", s)
    return m.group(1) if m else ""

def last_stmt(body, raw=False):
    # The last top-level statement of a block, split on semicolons and line breaks outside brackets.
    depth = 0
    cur = ""
    last = ""
    for i, c in enumerate(body):
        if c in "([" + chr(123):
            depth += 1
        elif c in ")]" + chr(125):
            depth -= 1
        nxt = body[i + 1:].lstrip(" " + chr(9))
        prev = cur.rstrip()
        if depth == 0 and c == chr(10) and prev and (cur.count(chr(34) * 3) % 2 == 1 or (nxt.startswith(".") and not nxt.startswith("..")) or nxt.startswith(chr(123)) or nxt.startswith(("? ", ": ", "?? ", "&& ", "|| ", "+ ", "- ", "* ", "/ ", "== ", "!= ", "< ", "> ", "<= ", ">= ")) or first_word(nxt) in ("else", "catch") or prev.split()[-1] in ("try", "try?", "try!", "await", "return", "throw") or prev[-1] in "=+-*/&|<>?:,"):
            # A line that starts with a member access, or sits inside a multiline string, continues the statement above.
            cur += " "
        elif depth == 0 and c in (";", chr(10)):
            if cur.strip():
                last = cur
            cur = ""
        else:
            cur += c
    out = cur if cur.strip() else last
    # raw keeps the line breaks, which a nested switch needs to find its case labels.
    return out.strip() if raw else " ".join(out.split())

def is_case_label(code, k):
    # A switch label, not .default, an enum case, or the pattern in if case and guard case.
    if k > 0 and (code[k - 1].isalnum() or code[k - 1] == "_"):
        return False
    before = code[:k].rstrip()
    line = code[:k].rsplit(chr(10), 1)[-1]
    if before.endswith("@unknown"):
        # @unknown default: is a switch label too.
        before = before[:-8].rstrip()
        line = line.rstrip()[:-8]
    if before.endswith((".", ",", "(", "[")) or (before.split() or [""])[-1] in ("if", "guard", "while", "for", "else", "enum", "indirect"):
        return False
    if line.strip() and not before.endswith((chr(123), chr(125), ";")):
        # A label starts a statement, so default: inside a call is an argument label.
        return False
    if code.startswith("case ", k):
        return True
    rest = code[k + 7:]
    return code.startswith("default", k) and rest.lstrip().startswith(":") and not (rest[:1].isalnum() or rest[:1] == "_")

def obsoleted_27(code, k):
    # True when the declaration that opens the brace at k is obsoleted at iOS 27 or earlier.
    seg = code[:k]
    # The declaration starts after the last brace or semicolon outside parentheses,
    # so a default closure in the parameter list does not cut it short.
    cut, level = -1, 0
    for i in range(len(seg) - 1, -1, -1):
        c = seg[i]
        if c == ")":
            level += 1
        elif c == "(":
            level -= 1
        elif level <= 0 and c in (chr(123), chr(125), ";"):
            cut = i
            break
    lines = seg[cut + 1:].split(chr(10))
    # Only the attributes of this declaration count: its own line and the attribute lines right above it.
    decl = len(lines) - 1
    while decl > 0 and not lines[decl].strip():
        decl -= 1
    # A signature can wrap, so start from the line that holds the declaration keyword.
    # Only a keyword outside parentheses counts, so a let inside a default closure is skipped.
    text = chr(10).join(lines)
    level, depth = 0, []
    for c in text:
        depth.append(level)
        level += {"(": 1, ")": -1}.get(c, 0)
    hits = [m.start(2) for m in re.finditer(r"(^|[^A-Za-z0-9_.])(func|init|subscript|var|let|struct|class|enum|actor|extension|protocol|typealias)([^A-Za-z0-9_]|$)", text) if depth[m.start(2)] == 0]
    if hits:
        decl = text.count(chr(10), 0, hits[-1])
    # Walk back over the attributes stacked on this declaration, each @name or @name(...), even across lines.
    head = chr(10).join(lines[:decl])
    keep = len(head)
    while True:
        t = head[:keep].rstrip()
        if t.endswith(")"):
            o = t.rfind("(")
            level = 0
            for o in range(len(t) - 1, -1, -1):
                level += {")": 1, "(": -1}.get(t[o], 0)
                if level == 0:
                    break
            m = re.search(r"@[A-Za-z_][A-Za-z0-9_.]*[ ]*$", t[:o])
        else:
            m = re.search(r"@[A-Za-z_][A-Za-z0-9_.]*$", t)
        if not m:
            break
        keep = m.start()
    seg = head[keep:] + chr(10) + chr(10).join(lines[decl:])
    for m in re.finditer(r"@available[ ]*[(]([^)]*)[)]", seg):
        args = [a.strip() for a in m.group(1).split(",")]
        if not args or args[0] not in ("iOS", "iPadOS", "iOSApplicationExtension", "macOS", "macCatalyst", "visionOS", "*"):
            continue
        for a in args[1:]:
            if a == "unavailable":
                # Unavailable on macOS, macCatalyst or visionOS still compiles the body for iOS.
                if args[0] in ("iOS", "iPadOS", "iOSApplicationExtension", "*"):
                    return True
                continue
            if a.startswith("obsoleted") and args[0] in ("iOS", "iPadOS", "iOSApplicationExtension"):
                v = a.split(":", 1)[-1].strip().split(".")
                if v[0].isdigit() and (int(v[0]), int(v[1]) if len(v) > 1 and v[1].isdigit() else 0) <= (27, 0):
                    return True
    return False

def body_exits(body):
    # True when a block always leaves the function. A trailing #if ... #endif exits
    # when it has an #else and every compiled branch exits.
    lines = [l for l in body.split(chr(10)) if l.strip()]
    if lines and lines[-1].strip().startswith("#endif"):
        depth, branches, cur, i = 0, [], [], len(lines) - 2
        has_else = False
        while i >= 0:
            t = lines[i].strip()
            if t.startswith("#endif"):
                depth += 1
            elif t.startswith("#if") and depth > 0:
                depth -= 1
            elif depth == 0 and (t.startswith("#else") or t.startswith("#elseif") or t.startswith("#if")):
                has_else = has_else or t.startswith("#else") and not t.startswith("#elseif")
                branches.append(chr(10).join(reversed(cur)))
                cur = []
                if t.startswith("#if"):
                    break
                i -= 1
                continue
            cur.append(lines[i])
            i -= 1
        return has_else and bool(branches) and all(body_exits(b) for b in branches)
    return stmt_exits(last_stmt(body, True))

def stmt_exits(stmt):
    # True when a statement always leaves the function: return, throw, continue,
    # or an if chain that ends in else and whose every branch does.
    first = first_word(stmt)
    if first in ("return", "throw", "continue"):
        return True
    if first == "switch":
        # A nested switch exits when every one of its cases does.
        o = stmt.find(chr(123))
        c = stmt.rfind(chr(125))
        return o > 0 and c > o and not stmt[c + 1:].strip() and switch_exits(stmt[o + 1:c])
    if first not in ("if", "do"):
        return False
    blocks, gaps, level, start, prev, paren = [], [], 0, -1, 0, 0
    for i, c in enumerate(stmt):
        if level == 0 and c in "([":
            paren += 1
        elif level == 0 and c in ")]":
            paren -= 1
        elif paren > 0:
            # A closure inside the condition, as in if xs.contains(where: { $0 > 0 }) { ... }.
            continue
        elif c == chr(123):
            if level == 0:
                gaps.append(stmt[prev:i])
                start = i
            level += 1
        elif c == chr(125):
            level -= 1
            if level == 0:
                blocks.append(stmt[start + 1:i])
                prev = i + 1
    tail = stmt[prev:].strip()
    if not blocks or tail:
        return False
    # Two blocks with nothing between them mean the first was a trailing closure in the condition.
    i = 1
    while i < len(blocks):
        if not gaps[i].strip():
            del blocks[i - 1]
            del gaps[i]
        else:
            i += 1
    if first == "do":
        # A do and its catches, each of which must exit.
        if gaps[0].strip() != "do" or not all(g.strip().startswith("catch") for g in gaps[1:]):
            return False
    elif gaps[-1].strip() != "else":
        return False
    return all(body_exits(b) for b in blocks)

def switch_exits(body):
    # True when every case of a switch body ends with return, throw, continue or break out.
    starts = []
    level = 0
    for i, c in enumerate(body):
        if c in "([" + chr(123):
            level += 1
        elif c in ")]" + chr(125):
            level -= 1
        elif level == 0 and c in "cd" and is_case_label(" " + body, i + 1):
            starts.append(i)
    if not starts:
        return False
    nxt = True
    for n in range(len(starts) - 1, -1, -1):
        a = starts[n]
        part = body[a:starts[n + 1] if n + 1 < len(starts) else len(body)]
        colon, lvl = -1, 0
        for ci, ch in enumerate(part):
            if ch in "([":
                lvl += 1
            elif ch in ")]":
                lvl -= 1
            elif ch == ":" and lvl == 0:
                # The label ends at the first colon outside the parentheses of an associated value.
                colon = ci
                break
        rest = part[colon + 1:] if colon >= 0 else ""
        last = last_stmt(rest, True)
        # fallthrough runs the next case, so it exits when that case does.
        here = body_exits(rest) or (first_word(last) == "fallthrough" and n + 1 < len(starts) and nxt)
        if not here:
            return False
        nxt = here
    return True

def split_top(h):
    # The comma-separated clauses of a condition, ignoring commas inside parentheses.
    parts, cur, depth = [], "", 0
    for c in h:
        depth += {"(": 1, ")": -1}.get(c, 0)
        if c == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += c
    return parts + [cur]

def else_below_27(code, k):
    # True when the else if holding k follows a branch whose whole condition is #available(iOS 27),
    # so its condition is only evaluated below 27.
    def start(at):
        q = head_of(code, at, True)
        while q < at and code[q].isspace():
            q += 1
        return q if code.startswith("else", q) else -1
    # The else that begins this condition, never one inside a closure in it.
    p = start(k)
    while p > 0:
        b = code.rfind(chr(125), 0, p)
        if b < 0 or code[b + 1:p].strip():
            return False
        m = open_of(code, b)
        if m <= 0:
            return False
        ph = outer(head_of(code, m))
        cond = ph[len("else if"):] if ph.startswith("else if") else ph[len("if"):] if ph.split(" ")[0] == "if" else None
        if cond is None:
            return False
        parts = split_top(cond)
        if len(parts) == 1 and gates_27(parts[0], ("#available(",)):
            return True
        if not ph.startswith("else if"):
            return False
        p = start(m)
    return False

def cond_gated(code, k):
    # True when k sits in a condition after a clause such as #unavailable(iOS 27), which
    # short-circuits, so the rest of the condition never runs on 27.
    h = outer(head_of(code, k))
    if not (h.split(" ")[0] in ("if", "guard", "while") or h.startswith("else if")):
        return False
    if h.startswith("else if") and else_below_27(code, k):
        return True
    parts, cur, depth = [], "", 0
    for c in h:
        depth += {"(": 1, ")": -1}.get(c, 0)
        if c == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += c
    return any(gates_27(p) for p in parts)

def gated_at(code, stop):
    # True when the block holding offset stop only runs below version 27.
    k = min(stop, len(code))
    return gated_many(code, [k])[k]

def gated_many(code, stops):
    # gated_at for every offset in stops, in one pass over the file.
    # One frame per open block: runs below 27, starts a lone #available chain, is a guard #unavailable.
    stack = []
    open_at = []
    # Chain state is kept per nesting depth, so a block nested in a branch cannot reset its chain.
    chain_at = dict()
    exits_at = dict()
    top = False
    want = sorted(set(min(x, len(code)) for x in stops))
    res = dict()
    wi = 0
    for k in range((want[-1] if want else 0) + 1):
        while wi < len(want) and want[wi] == k:
            res[k] = top or any(f[0] for f in stack) or obsoleted_27(code, k) or cond_gated(code, k)
            wi += 1
        if k >= len(code) or wi >= len(want):
            break
        c = code[k]
        if c == chr(123):
            d = len(stack)
            chain = chain_at.get(d, False)
            chain_exits = exits_at.get(d, False)
            open_at.append(k)
            h = outer(head_of(code, k))
            if h.split(" ")[0] in ("case", "default", "@unknown") and ":" in h:
                # The commas of a case label are not clauses of the if that follows it.
                h = h.split(":", 1)[1].strip()
            words = h.split()
            first = words[0] if words else ""
            # An else runs whenever any comma clause fails, so only a lone #available check counts.
            avail = gates_27(h, ("#available(",)) and alone(h, "#available(", (",",))
            unavail = gates_27(h)
            if first == "else" and "if" in words:
                # An else if branch runs only when every earlier condition failed.
                stack.append([chain or unavail, chain or avail, False, k if avail else -1, "elif", chain or unavail, -1])
            elif first == "else":
                stack.append([chain or unavail, chain, False, -1, "else", chain or unavail, -1])
            elif "guard" in words:
                stack.append([avail, False, unavail, -1, "guard", avail, -1])
            elif obsoleted_27(code, k):
                # @available(iOS, obsoleted: 27) on the declaration keeps its body off iOS 27.
                stack.append([True, False, False, -1, "other", True, -1])
            else:
                # A case label or a statement label can sit before the if.
                stack.append([unavail, avail, False, k if avail else -1, "if" if "if" in words else ("do" if first == "do" else ("switch" if first == "switch" else ("catch" if first == "catch" else "other"))), unavail, -1])
        elif stack and c in "cd" and is_case_label(code, k):
            # A case label starts a new path, so an early exit in an earlier case does not gate it.
            stack[-1][0] = stack[-1][5]
        elif c == chr(125) and stack:
            done = stack.pop()
            d = len(stack)
            chain_at[d] = done[1]
            chain_exits = exits_at.get(d, False)
            body = code[open_at[-1] + 1:k]
            # A block exits when its last statement does, or when it ends with an if and else that both exit.
            ends_out = first_word(last_stmt(body)) in ("return", "throw", "continue", "break") or body_exits(body) or (done[6] >= 0 and not code[done[6] + 1:k].strip(" ;" + chr(9) + chr(10)))
            exits = done[4] in ("if", "elif") and ends_out
            if done[4] == "else" and ends_out and chain_exits and stack:
                stack[-1][6] = k
            open_at.pop()
            all_before = chain_exits
            exits_at[d] = exits and (done[4] == "if" or chain_exits)
            # if #available(iOS 27) { ...; return } leaves only versions below 27 for the code after it,
            # and so does an else if one, when every earlier branch of the chain exits too.
            if done[3] >= 0 and exits and (done[4] == "if" or all_before):
                if stack:
                    stack[-1][0] = True
                else:
                    top = True
            if done[4] == "do" and done[0] and not done[5] and not code[k + 1:].lstrip().startswith("catch"):
                # A do block whose body returned on 27 leaves only versions below 27 after it.
                if stack:
                    stack[-1][0] = True
                else:
                    top = True
            if done[2]:
                # Code after guard #unavailable(iOS 27) else { return } runs only below 27.
                if stack:
                    stack[-1][0] = True
                else:
                    top = True
    # A declaration without a body, such as a typealias, carries its @available on the same statement.
    return res

def imports_ip(text):
    # import ImagePlayground in any form, with attributes, an access level or a declaration kind.
    how = ""
    # One line can hold several imports, as in import SwiftUI; import ImagePlayground.
    for line in (seg for row in text.split(chr(10)) for seg in row.split(";")):
        words = [w for w in line.split() if not w.startswith("@") and w not in ("public", "internal", "package", "private", "fileprivate")]
        if len(words) < 2 or words[0] != "import":
            continue
        m = words[2] if words[1] in ("typealias", "struct", "class", "enum", "protocol", "let", "var", "func") and len(words) > 2 else words[1]
        m = m.rstrip(";")
        if m.endswith(".ImageCreator") and not m.startswith("ImagePlayground."):
            # import struct Graphics.ImageCreator brings in a type of that name for this file only.
            return "other"
        if m == "ImagePlayground" or m.startswith("ImagePlayground."):
            # @_exported makes the module visible in every file of the app.
            if "@_exported" in line.split():
                how = "exported"
            elif not how:
                how = "file"
    return how

def cond_value(cond):
    # The value of an #if condition in a Release build for an Apple platform.
    # T true, F false, P platform check (kept, later branches still possible), U unknown.
    toks = []
    c = cond.split("//")[0].strip()
    i = 0
    while i < len(c):
        ch = c[i]
        if ch.isspace():
            i += 1
        elif c.startswith("&&", i) or c.startswith("||", i):
            toks.append(c[i:i + 2])
            i += 2
        elif ch in "!()":
            toks.append(ch)
            i += 1
        else:
            j = i
            while j < len(c) and (c[j].isalnum() or c[j] in "_."):
                j += 1
            if j == i:
                return "U"
            name = c[i:j]
            if j < len(c) and c[j] == "(":
                e = c.find(")", j)
                if e < 0:
                    return "U"
                toks.append((name, c[j + 1:e].replace(" ", "")))
                i = e + 1
            else:
                toks.append((name, None))
                i = j
    pos = [0]

    def atom(t):
        name, arg = t
        if arg is None:
            return "F" if name == "DEBUG" else ("T" if name == "true" else "F" if name == "false" else "U")
        if name in ("os", "canImport", "arch", "targetEnvironment", "hasFeature", "hasAttribute"):
            return "P"
        if name in ("compiler", "swift") and arg.startswith((">=", "<")):
            op = ">=" if arg.startswith(">=") else "<"
            ver = arg[len(op):].split(".")
            try:
                v = (int(ver[0]), int(ver[1]) if len(ver) > 1 else 0)
            except ValueError:
                return "U"
            # ImageCreator needs Swift 6.1 or later, so any toolchain that builds it is at least 6.1.
            if v <= (6, 1):
                return "T" if op == ">=" else "F"
        return "U"

    def unary():
        if pos[0] >= len(toks):
            return "U"
        t = toks[pos[0]]
        pos[0] += 1
        if t == "!":
            v = unary()
            return {"T": "F", "F": "T"}.get(v, v)
        if t == "(":
            v = disj()
            if pos[0] < len(toks) and toks[pos[0]] == ")":
                pos[0] += 1
                return v
            return "U"
        if isinstance(t, tuple):
            return atom(t)
        return "U"

    def conj():
        vals = [unary()]
        while pos[0] < len(toks) and toks[pos[0]] == "&&":
            pos[0] += 1
            vals.append(unary())
        if "F" in vals:
            return "F"
        if "U" in vals:
            return "U"
        return "P" if "P" in vals else "T"

    def disj():
        vals = [conj()]
        while pos[0] < len(toks) and toks[pos[0]] == "||":
            pos[0] += 1
            vals.append(conj())
        if "T" in vals:
            return "T"
        if "U" in vals:
            return "U"
        return "P" if "P" in vals else "F"

    v = disj()
    return v if pos[0] == len(toks) else "U"

def cond_lines(text):
    # Lines a Release build does not compile. A branch whose flag cannot be
    # evaluated, such as a custom PRO flag, counts as compiled and is reported.
    out = set()
    stack = []
    for n, raw in enumerate(text.split(chr(10)), 1):
        s = raw.strip()
        if s.startswith("#elseif"):
            if stack:
                stack[-1]["branches"].append((n, cond_value(s[7:])))
        elif s.startswith("#else"):
            if stack:
                stack[-1]["branches"].append((n, "T"))
        elif s.startswith("#if"):
            stack.append({"start": n, "branches": [(n, cond_value(s[3:]))]})
        elif s.startswith("#endif"):
            if stack:
                chain = stack.pop()
                br = chain["branches"]
                live = True
                for idx, (bn, v) in enumerate(br):
                    end_n = br[idx + 1][0] if idx + 1 < len(br) else n
                    if not live or v == "F":
                        out.update(range(bn, end_n + 1))
                    if v == "T":
                        live = False
                out.add(n)
    return out
DECL_WORDS = ("struct", "class", "enum", "actor", "typealias", "protocol", "associatedtype", "interface", "implementation", "using")

def block_end(text, i, end):
    # Swift block comments nest, Objective-C ones do not. Returns where the comment closes, or -1.
    if not NEST:
        return text.find("*/", i + 2, end)
    depth = 0
    while i < end:
        if text.startswith("/*", i):
            depth += 1
            i += 2
        elif text.startswith("*/", i):
            depth -= 1
            if depth == 0:
                return i
            i += 2
        else:
            i += 1
    return -1

def walk(text, i, end, line, stop_paren):
    depth = 0
    while i < end:
        ch = text[i]
        if ch == "\n":
            line += 1
            i += 1
            continue
        if stop_paren and ch == ")" and depth == 0:
            return 0, i, line
        if text.startswith("//", i):
            nl = text.find("\n", i, end)
            if nl < 0:
                return 0, end, line
            i = nl
            continue
        if text.startswith("/*", i):
            close = block_end(text, i, end)
            if close < 0:
                line += text.count("\n", i, end)
                return 0, end, line
            line += text.count("\n", i, close + 2)
            i = close + 2
            continue
        h = 0
        j = i
        while j < end and text[j] == "#":
            h += 1
            j += 1
        if h and j < end and text[j] == '"':
            got, i, line = skip_delim(text, j, end, line, h, text.startswith('"""', j))
            if got:
                return got, i, line
            continue
        if h and j < end and text[j] == "/":
            # An extended regex literal #/.../# holds pattern text, never a call.
            close = text.find("/" + "#" * h, j + 1, end)
            stop_at = end if close < 0 else close + 1 + h
            line += text.count(chr(10), i, stop_at)
            i = stop_at
            continue
        if ch == "/" and text[i + 1:i + 2] not in ("", " ", "=", chr(10), "/", "*") and (text[:i].rstrip()[-1:] in ("=", "(", ",", ":", "[", chr(123), "!", "&", "|", "?", ";") or text[:i].rstrip().endswith("return")):
            # A bare regex literal /.../ on one line.
            r = i + 1
            while r < end and text[r] not in ("/", chr(10)):
                r += 2 if text[r] == chr(92) else 1
            if r < end and text[r] == "/":
                i = r + 1
                continue
        if ch == "@" and i + 1 < end and text[i + 1] == '"':
            got, i, line = skip_delim(text, i + 1, end, line, 0, False, True)
            if got:
                return got, i, line
            continue
        if text.startswith('"""', i):
            got, i, line = skip_delim(text, i, end, line, 0, True)
            if got:
                return got, i, line
            continue
        if ch == '"':
            got, i, line = skip_delim(text, i, end, line, 0, False)
            if got:
                return got, i, line
            continue
        if ch == "'":
            i = skip_char(text, i, end)
            continue
        if use_at(text, i, end):
            b = i - 1
            while b >= 0 and text[b] in (" ", chr(9)):
                b -= 1
            qual = False
            if b >= 0 and text[b] == ".":
                a = b - 1
                while a >= 0 and text[a] in (" ", chr(9)):
                    a -= 1
                mod = "ImagePlayground"
                s0 = a + 1 - len(mod)
                qual = s0 >= 0 and text[s0:a + 1] == mod and not (s0 and (text[s0 - 1].isalnum() or text[s0 - 1] == "_"))
            # Under any other namespace, Foo.ImageCreator is the app own type.
            if qual or not (b >= 0 and text[b] == "."):
                HITS.append((CUR, line, qual, i))
            i += len("ImageCreator")
            continue
        if ch == "(":
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
        i += 1
    return 0, i, line

def skip_char(text, i, end):
    j = i + 1
    if j < end and text[j] == "\\":
        j += 2
    elif j < end and text[j] != "'":
        j += 1
    if j < end and text[j] == "'":
        return j + 1
    return i + 1

def skip_delim(text, i, end, line, h, triple, objc=False):
    closer = '"""' if triple else '"'
    i += len(closer)
    while i < end:
        if text[i] == "\n":
            line += 1
            i += 1
            continue
        if text[i] == "\\" and text.startswith("#" * h, i + 1):
            j = i + 1 + h
            if not objc and j < end and text[j] == "(":
                got, i, line = walk(text, j + 1, end, line, True)
                if got:
                    return got, i, line
                if i < end and text[i] == ")":
                    i += 1
                continue
            i = j + (1 if j < end else 0)
            continue
        if text.startswith(closer, i) and text.startswith("#" * h, i + len(closer)):
            return 0, i + len(closer) + h, line
        i += 1
    return 0, i, line

for path in sys.stdin.read().split(chr(10)):
    if not path:
        continue
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read().lstrip(chr(0xFEFF))
    except OSError:
        continue
    NEST = path.endswith(".swift")
    CUR = path
    walk(text, 0, len(text), 1, False)
    if NEST:
        SKIP[path] = cond_lines(text)
        code = no_comments(text)
        how = imports_ip(code)
        CODE[path] = code
        if how == "other":
            QUIET.add(path)
            how = "file"
        if how:
            IMPORTS.add(path)
        if how == "exported":
            EXPORTED.append(path)
# A typealias to the Apple type, as in typealias Gen = ImageCreator, makes Gen another name for it.
ALIAS_HIT = set()
for src, scode in list(CODE.items()):
    for am in re.finditer(r"(?<![A-Za-z0-9_.])typealias\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(ImagePlayground\s*\.\s*)?ImageCreator(?![A-Za-z0-9_.<])", scode):
        name, aq = am.group(1), bool(am.group(2))
        if name == "ImageCreator" or not (src in IMPORTS or EXPORTED) or (not aq and src in QUIET):
            continue
        use = re.compile(r"(?<![A-Za-z0-9_.])" + re.escape(name) + r"\s*[?!]?[ \t]*[" + chr(40) + ".]")
        for p, pcode in CODE.items():
            for um in use.finditer(pcode):
                HITS.append((p, pcode.count(chr(10), 0, um.start()) + 1, aq, um.start()))
                ALIAS_HIT.add((p, um.start()))
# With an app type of that name, only a call qualified as ImagePlayground.ImageCreator is the Apple one.
# ImageCreator is Swift-only, so only a Swift file that imports ImagePlayground can name it.
# Only the first ungated hit is printed, so stop there, and run the costly gated_at check last.
live = [h for h in HITS if ((h[0], h[3]) in ALIAS_HIT or (h[2] or h[0] not in QUIET) and (h[0] in IMPORTS or (EXPORTED and h[0].endswith(".swift")))) and (h[2] or not DECLARED) and h[1] not in SKIP.get(h[0], ())]
GATED = dict()
for h in live:
    if h[0] not in GATED:
        code = CODE.get(h[0], "")
        GATED[h[0]] = gated_many(code, [x[3] for x in live if x[0] == h[0]])
pick = next((h for h in live if not GATED[h[0]][min(h[3], len(CODE.get(h[0], "")))]), None)
if pick:
    sys.stdout.write("%s:%s" % (pick[0], pick[1]) + chr(10))
ICPY
)" 2>/dev/null)" || true
  [ -n "$out" ] || return 1
  IMAGECREATOR_HIT="${out%%$'\n'*}"
  IMAGECREATOR_HIT="${IMAGECREATOR_HIT#"${DIR%/}"/}"
  return 0
}

# Where a purpose string can live. Info.plist and its strings, build settings, XcodeGen, Expo config.
CONFIG_FILES_RE='(\.plist|\.pbxproj|\.xcconfig|\.ya?ml|/project\.json|/config\.xml|/Project\.swift|/Tuist/.*\.swift|\.csproj|/app\.json|/app\.config\.[cm]?[jt]s)$'
# 0 if a config file holds a purpose string that shows the user something. A key in a comment or set to "" does not.
# Any other spelling counts, and never Swift or Kotlin source. $1 must match within one key name.
IFS= read -r -d '' PURPOSE_AWK <<'PURPOSE' || :
function done_file(   a, b, o) {
  if (t == "") return
  o=""
  while ((a=index(t, "<!--")) > 0) { o=o substr(t, 1, a-1); t=substr(t, a+4); b=index(t, "-->"); if (!b) { t=""; break }; t=substr(t, b+3) }
  t=o t; gsub(X, "", t); gsub(E, "", t); if (t ~ re) hit=1
  t="" }
# A quote right after the empty pair means the value was not empty, as in """ or a doubled '' in a YAML string.
BEGIN { re=ENVIRON["ASCG_RE"]; X="<key>[ \t\n]*(" re ")[ \t\n]*</key>[ \t\n]*(<string>[ \t\n]*</string>|<string[ \t\n]*/>)"
  E="(" re ")[\"\047]?[ \t]*[:=][ \t]*(\"[ \t]*\"|\047[ \t]*\047)[ \t]*([^\"\047 \t]|$)" }
FNR == 1 { done_file() }
{ l=$0; sub(/\r$/, "", l) }
# Only XML spans lines. Joining a large project.pbxproj would take minutes in macOS awk.
FILENAME ~ /[.](plist|xml|csproj)$/ { t=t l "\n"; next }
FILENAME ~ /[.]ya?ml$/ && l ~ /^[ \t]*#/ { next }
FILENAME ~ /[.](xcconfig|swift|[cm]?[jt]s)$/ && l ~ /^[ \t]*[\/][\/]/ { next }
FILENAME ~ /[.]xcconfig$/ && l ~ ("(" re ")[^=]*=[ \t]*$") { next }
l ~ re { gsub(E, "", l); if (l ~ re) hit=1 }
END { done_file(); if (hit) print "yes" }
PURPOSE
purpose_has() {
  [ -s "$FILELIST" ] || return 1
  local out
  # Only the files that name the key are read whole. The test is on the output, since xargs may run several batches.
  out="$(grep -E "$CONFIG_FILES_RE" "$FILELIST" | tr '\n' '\0' | xargs -0 grep -EIls -e "$1" 2>/dev/null | sed 's|^[^/]|./&|' | tr '\n' '\0' \
    | ASCG_RE="$1" LC_ALL=C xargs -0 bash -c '[ "$#" -eq 0 ] || exec awk "$0" "$@"' "$PURPOSE_AWK" 2>/dev/null)"
  [ -n "$out" ]
}

SRC_EXT_RE='\.(swift|m|mm|h|kt|kts|java|js|jsx|ts|tsx|dart|cs|rs)$'
# Comments dropped line by line, with no string state, so a misread quote can never hide a later line.
# Only the implementation buffer is stripped. Triggers read every line raw, as in 1.0.0, so no comment rule can hide a call.
STRIP_AWK='BEGIN { sq=sprintf("%c", 39) }
    function opener(s, m,   i, b, r) { b=0; r=s; while ((i=index(r, m)) > 0) { i+=b; if (i > 1 && substr(s, i-1, 1) ~ /[ \t;{},)]/) return i; b=i; r=substr(s, i+1) }; return 0 }
    FNR == 1 { blk=0 }
    { l=$0; if (index(l, "/") == 0 && index(l, "*") == 0) { blk=0; print l; next }
      t=l; sub(/^[ \t]+/, "", t)
      if (substr(t, 1, 2) == "//") { print ""; next }
      if (substr(t, 1, 2) == "*/") { blk=0; print substr(t, 3); next }
      # With gate=1 a leading * is comment text only in the unbroken run of lines right under a line that
      # opens /*. Any other line ends the run, so a /* misread in a string or regex hides no code (#2421).
      if ((!gate || blk) && (t == "*" || substr(t, 1, 2) == "* " || substr(t, 1, 2) == "*\t")) { if (index(t, "*/")) blk=0; print ""; next }
      if (substr(t, 1, 2) == "/*") { r=t; sub(/[ \t]+$/, "", r); j=index(substr(r, 3), "*/")
        if (j == 0) { blk=1; print ""; next }
        if (j + 3 == length(r)) { print ""; next } }
      blk=0
      if (tc) {
        while (index(l, "/*") && (o=opener(l, "/*")) > 0 && (c=index(substr(l, o+2), "*/")) > 0) { pre=substr(l, 1, o-1); if (pre !~ /#"/) gsub(/\\./, "", pre); gsub(/(^|[=(,:&|!?{};+*%<>~^-]|return)[ \t]*\/[^\/]+\//, " ", pre); p2=pre
          nq=gsub(/[\"`]/, "", pre); ns=gsub(sq, "", p2); if (nq % 2 || ns % 2) break; l=substr(l, 1, o-1) " ; " substr(l, o+c+3) }
        if (index(l, "//") && (o=opener(l, "//")) > 0 && substr(l, o+2) !~ /<\/|\/>/) { pre=substr(l, 1, o-1); if (pre !~ /#"/) gsub(/\\./, "", pre); gsub(/(^|[=(,:&|!?{};+*%<>~^-]|return)[ \t]*\/[^\/]+\//, " ", pre); p2=pre; nq=gsub(/[\"`]/, "", pre); ns=gsub(sq, "", p2); if (nq % 2 == 0 && ns % 2 == 0) l=substr(l, 1, o-1) } }
      print l }'
build_code() {  # .code is the trigger buffer, .impl the buffer an implementation must appear in (no config or translation text)
  CODE_OK=0
  : > "$FILELIST.code" 2>/dev/null || return 0
  : > "$FILELIST.impl" 2>/dev/null || return 0
  { grep -E "$SRC_EXT_RE" "$FILELIST" | tr '\n' '\0' | LC_ALL=C xargs -0 awk -v tc=1 "$STRIP_AWK" 2>/dev/null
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
  { tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIh -e '' 2>/dev/null
    printf '\n%s\n' "$BLOB_END"; } >> "$FILELIST.code" 2>/dev/null
  [ "$(tail -n 1 "$FILELIST.code" 2>/dev/null)" = "$BLOB_END" ] && [ "$(tail -n 1 "$FILELIST.impl" 2>/dev/null)" = "$BLOB_END" ] && CODE_OK=1
}
code_has() {  # grep_has over every file read raw, as in 1.0.0. Falls back to grep_has without a buffer
  [ -s "$FILELIST" ] || return 1
  [ -n "${CODE_STATE:-}" ] || { build_code; CODE_STATE=1; }
  if [ "${CODE_OK:-0}" -eq 1 ]; then grep -Eqs -e "$1" "$FILELIST.code" 2>/dev/null; return; fi
  grep_has "$1"
}
# Deletion flow names (#2495), read by the 5.1.1 check. The weak-deletion check uses them only when no older name is present.
DEL_FLOW_RE='[Dd]elete_?([Mm]y_?)?[Aa]ccount|[Aa]ccount[ _-]?[Dd]eletion|[Dd]elete_?[Uu]ser'
impl_has() {  # comment-stripped source and HTML only. a .strings, plist or json mention never proves an implementation
  [ -s "$FILELIST" ] || return 1
  [ -n "${CODE_STATE:-}" ] || { build_code; CODE_STATE=1; }
  if [ "${CODE_OK:-0}" -eq 1 ]; then grep -Eqs -e "$1" "$FILELIST.impl" 2>/dev/null; return; fi
  grep_has "$1"
}

# The app's own privacy manifest. A copy under Pods, Carthage, node_modules, SwiftPM or Flutter symlinks is the SDK's,
# and one in a test folder belongs to the test bundle.
own_privacy_manifest() {
  local m t rest
  while IFS= read -r m; do
    [ -n "$m" ] || continue
    rest="${m#"$DIR"}"
    case "$rest" in *Tests/*) ;; *) return 0 ;; esac
    # DrivingTests can be an app. It is one when it holds source of its own and none of that is test code.
    t="$DIR${rest%Tests/*}Tests"
    # The output is tested, not the pipe, because a reader that stops early fails the pipe.
    [ -n "$(find "$t" -mindepth 1 -type d -name '*Tests' -prune -o -type f \( -name '*.swift' -o -name '*.m' \) -print 2>/dev/null | head -n 1)" ] || continue
    [ -n "$(find "$t" -mindepth 1 -type d -name '*Tests' -prune -o -type f \( -name '*.swift' -o -name '*.m' \) -print 2>/dev/null | tr '\n' '\0' \
      | xargs -0 grep -lE 'import +(XCTest|Testing|Quick|Nimble)|<XCTest/' /dev/null 2>/dev/null)" ] || return 0
  done <<MANIFESTS
$(find "$DIR" -mindepth 1 \( -type d \( -name node_modules -o -name Pods -o -name Carthage -o -name .build -o -name checkouts \
    -o -name SourcePackages -o -name .symlinks -o -name vendor -o -name .pub-cache -o -name .dart_tool -o -name DerivedData \
    -o -name androidTest -o -name __tests__ -o -name test -o -name tests -o -name integration_test \
    -o -name build -o -name .git "${OUTPUT_PRUNE[@]}" ${NESTED_PRUNE[@]+"${NESTED_PRUNE[@]}"} \) -prune \) -o -name 'PrivacyInfo.xcprivacy' -print 2>/dev/null | own_source)
MANIFESTS
  return 1
}

# True only if a STRING LITERAL containing the regex appears in RELEASE-reachable source. For
# Swift, `#if DEBUG` / `#if !RELEASE` debug-only regions are stripped first, so a URL only a debug
# build compiles is not flagged. The string-literal requirement (the match must sit inside "...")
# skips comments and identifiers. This is what makes the backend check precise instead of matching
# a localhost mentioned in a comment or guarded behind DEBUG. Without it the check cries wolf.
ship_has() {  # grep_has over the files that ship. Test files are left out when nothing imports them
  [ "${SHIPLIST:-$FILELIST}" = "$FILELIST" ] && { grep_has "$1"; return; }
  [ -s "$SHIPLIST" ] || return 1
  # Test the output, not the exit code. xargs splits a long list into batches, and one batch
  # with no match would otherwise make the whole pipeline fail under pipefail.
  [ -n "$(tr '\n' '\0' < "$SHIPLIST" | xargs -0 grep -EIl -e "$1" 2>/dev/null | head -n 1)" ]
}
# JS and TS strings in every quote style (#2402), read by a trusted @babel/parser (see js_parser). It reads single
# quotes, template literals, JSX, TypeScript and Flow as a compiler does, so comments, JSX text, regex literals,
# import paths and type-only code are never read as strings. Prints "file<TAB>line<TAB>dq" for each file it read,
# where line is the first match in any quote style and dq the first double-quoted one ("-" if none),
# and "file<TAB>?" for a file it could not parse, which then falls back to the double-quoted grep.
JS_STR_EXT_RE='\.(js|jsx|ts|tsx|mjs|cjs)$'
# Test files, test folders, stories, test setup, msw mocks and root dev scripts never ship. The new quote styles do not count in
# them, so only today's double-quoted strings can fire there, as before (#2402).
JS_NOSHIP_RE='(^|/|[.])(test|spec)[.][cm]?[jt]sx?$|[.]e2e[.][cm]?[jt]sx?$|(^|/)(__tests__|__mocks__|__fixtures__|test|tests|e2e|detox|cypress|playwright|[.]storybook|[.]rnstorybook)/|(^|/)ReactotronConfig[.][cm]?[jt]sx?$|(^|/)mocks/|^scripts/|(^|/)(apps|packages)/[^/]+/scripts/|[.]stories[.]([cm]?[jt]sx?|mdx)$|(^|/)(setupTests|setupJest|(jest|vitest)[.]setup)[.][cm]?[jt]sx?$'
# Test, lint and style tool configs never ship either, but only at the scan root or a package root (#2423).
JS_TOOLCFG_RE='^((playwright|jest|vitest|cypress|detox|karma|wdio|eslint|prettier|tailwind|postcss|stylelint|commitlint)[.]config|proxy[.]conf|webpack[.](dev|development|local)([.]config)?|webpack[.]config[.](dev|development|local))[.][cm]?[jt]s$'
# A jest, vitest, karma or wdio config is a test tool wherever it lives.
JS_TESTCFG_RE='^((jest|vitest|karma|wdio)[.]conf(ig)?)[.][cm]?[jt]s$'
# Build configs can put values in the bundle, so they are read in full except devServer, proxy and Vite dev settings.
JS_BUILDCFG_RE='^(next|vue|nuxt|svelte|astro|vite|webpack|rollup|babel|metro|craco)[.]config[.][cm]?[jt]s$'
js_root_cfg() {  # $1 file, $2 name regex. True when the name matches and it sits at the scan root or a package root
  local b="${1##*/}" d="${1%/*}"
  [[ "$b" =~ $2 ]] || return 1
  [ "$d" = "${DIR%/}" ] || [ -f "$d/package.json" ] || [ -f "$d/project.json" ]
}
js_dev_only() {  # $1 file. Test configs anywhere, src/setupProxy and src/proxy.conf, and dev-only Angular environments
  local b="${1##*/}" d="${1%/*}"
  [[ "$b" =~ $JS_TESTCFG_RE ]] && return 0
  if [[ "$b" =~ ^(setupProxy|proxy[.]conf)[.][cm]?[jt]s$ ]] && [ "${d##*/}" = src ]; then
    d="${d%/*}"; [ "$d" = "${DIR%/}" ] || [ -f "$d/package.json" ]; return
  fi
  [ "${d##*/}" = environments ] || return 1
  [[ "$b" =~ ^environment[.](development|dev|local)[.][cm]?[jt]s$ ]] && return 0
  # The base environment.ts is dev-only when a build config swaps it for environment.prod.ts in production.
  [[ "$b" =~ ^environment[.][cm]?[jt]s$ ]] && ng_env_base_dev
}
ng_env_base_dev() {  # true when an angular.json or project.json replaces environment.ts with environment.prod.ts
  if [ -z "${NG_ENV_BASE_DEV:-}" ]; then
    NG_ENV_BASE_DEV=0
    # Test the output, not the exit code, since xargs fails a batch with no match under pipefail.
    if [ -n "$(find "$DIR" -maxdepth 5 \( -type d \( -name node_modules -o -name Pods -o -name .git \) -prune \) -o \( -name angular.json -o -name project.json \) -print 2>/dev/null \
      | tr '\n' '\0' | xargs -0 grep -El -e 'environment[.]prod(uction)?[.]ts' 2>/dev/null | head -n 1)" ]; then NG_ENV_BASE_DEV=1; fi
  fi
  [ "$NG_ENV_BASE_DEV" = 1 ]
}
# shellcheck disable=SC2016
JS_STRINGS_JS='const fs = require("fs");
const [parserPath, pattern, cfgList] = process.argv.slice(1);
const { parse } = require(parserPath);
const re = new RegExp(pattern);
// Build configs at a package root keep the double-quoted grep, so a dev setting in one reads exactly as before.
// Only the server and preview options of a Vite config are left out, see devServerOnly.
const CFG = new Set(cfgList ? fs.readFileSync(cfgList, "utf8").split("\n").filter(Boolean) : []);
// A localhost that is no backend. a dev-only branch or a hostname check holding only a localhost,
// or a Capacitor or Ionic app origin with nothing else that matches.
const LOCAL = /localhost|127[.]0[.]0[.]1/gi;
const localOnly = (t) => { LOCAL.lastIndex = 0; return !re.test(t.replace(LOCAL, "")); };
const APP_ORIGIN = /^(capacitor|ionic):\/\/localhost/i;
const appOrigin = (t) => APP_ORIGIN.test(t) && !re.test(t.replace(APP_ORIGIN, ""));
const hostnameRef = (a) => !!a && ((a.type === "Identifier" && a.name === "hostname") || (a.type === "MemberExpression" && !a.computed && a.property.type === "Identifier" && a.property.name === "hostname"));
const envMember = (a) => !!a && a.type === "MemberExpression" && !a.computed && a.property.name === "NODE_ENV" && a.object.type === "MemberExpression" && !a.object.computed && a.object.property.name === "env" && a.object.object.type === "Identifier" && a.object.object.name === "process" && !PROCESS_BOUND;
// import.meta.env, the Vite build flags.
const metaEnv = (a) => !!a && a.type === "MemberExpression" && !a.computed && a.property.name === "env" && a.object.type === "MetaProperty";
const modeMember = (a) => envMember(a);
// Names a file binds once to a dev test, as in const isDev = __DEV__.
const DEV_ALIAS = new Map();
let DEV_BOUND = false, PROCESS_BOUND = false, REQUIRE_BOUND = false, DEFINE_BOUND = false, INCLUDES_DEFINED = false, REGEXP_BOUND = false;
// 1 when the test is true only in a dev build, -1 when it is false only there, else 0.
const devTest = (t) => {
  if (!t) return 0;
  if (t.type === "Identifier") return t.name === "__DEV__" ? (DEV_BOUND ? 0 : 1) : (DEV_ALIAS.get(t.name) || 0);
  if (t.type === "MemberExpression" && !t.computed && metaEnv(t.object)) return t.property.name === "DEV" ? 1 : t.property.name === "PROD" ? -1 : 0;
  if (t.type === "UnaryExpression" && t.operator === "!") return -devTest(t.argument);
  // a && b is true only in dev when either side is, a || b only when both are.
  if (t.type === "LogicalExpression" && t.operator === "&&") return (devTest(t.left) > 0 || devTest(t.right) > 0) ? 1 : 0;
  if (t.type === "LogicalExpression" && t.operator === "||") return (devTest(t.left) > 0 && devTest(t.right) > 0) ? 1 : 0;
  if (t.type === "BinaryExpression" && /^[!=]={1,2}$/.test(t.operator)) {
    const bl = t.right.type === "BooleanLiteral" ? t.right : t.left.type === "BooleanLiteral" ? t.left : null;
    if (bl) { const b = devTest(bl === t.right ? t.left : t.right); const r = bl.value ? b : -b; return t.operator[0] === "!" ? -r : r; }
    const v = modeMember(t.left) ? plainText(t.right) : modeMember(t.right) ? plainText(t.left) : null;
    const d = v === "development" ? 1 : v === "production" ? -1 : 0;
    return t.operator[0] === "!" ? -d : d;
  }
  return 0;
};
const LOCALOK = 2, PATTERN = 16;
const attrValue = (v) => v && v.type === "JSXExpressionContainer" ? v.expression : v;
const hostLooking = (t) => URL_LIKE.test(t) || t.includes("://") || /localhost|127[.]0[.]0[.]1|ngrok[.]io/i.test(t) || /staging[.][a-z0-9-]+[.][a-z]/i.test(t);
const prose = (t) => /\s/.test(t.trim()) && !URL_LIKE.test(t.trim()) && !/[\x22\x27\x60{};]/.test(t);
const TEXT_ATTR = /^(accessibility(Label|Hint)|aria-(label|description)|title|placeholder|alt)$/;
// Only a literal host is exempt in a hostname check, never an expression that could itself call a backend.
const litOnly = (o) => !!o && (o.type === "StringLiteral" || (o.type === "TemplateLiteral" && o.expressions.length === 0) || (o.type === "ArrayExpression" && o.elements.length > 0 && o.elements.every(litOnly)));
const TS_CODE = /^TS(AsExpression|SatisfiesExpression|NonNullExpression|TypeAssertion|InstantiationExpression|ParameterProperty|EnumDeclaration|EnumBody|EnumMember|ExportAssignment|ModuleDeclaration|ModuleBlock|ImportEqualsDeclaration|ExternalModuleReference)$/;
const FLOW_TYPE = new Set(["TypeAlias", "OpaqueType", "InterfaceDeclaration", "TypeAnnotation", "TypeParameterDeclaration", "TypeParameterInstantiation", "DeclareModule", "DeclareModuleExports", "DeclareVariable", "DeclareFunction", "DeclareClass", "DeclareTypeAlias", "DeclareOpaqueType", "DeclareInterface", "DeclareExportDeclaration", "DeclareExportAllDeclaration"]);
const SKIP_KEYS = new Set(["loc", "start", "end", "extra", "range", "comments", "leadingComments", "trailingComments", "innerComments", "tokens"]);
// The text of a string literal or of a template literal with no ${...}, else null.
const plainText = (a) => !a ? null : a.type === "StringLiteral" ? a.value : (a.type === "TemplateLiteral" && a.expressions.length === 0) ? (a.quasis[0].value.cooked ?? a.quasis[0].value.raw) : null;
// A URL: a scheme (http:, ws:) or a leading //host.
const URL_LIKE = /^([a-z][a-z0-9+.-]*:|\/\/)/i;
// The fixed text of a template literal or a + concatenation, pieces joined in order.
const staticText = (a) => !a ? "" : a.type === "StringLiteral" ? a.value : a.type === "TemplateLiteral" ? a.quasis.map((q) => q.value.cooked ?? q.value.raw).join("") : (a.type === "BinaryExpression" && a.operator === "+") ? staticText(a.left) + staticText(a.right) : "";
// A path built around a URL, like `https://${host}/w.js` or "//" + host: what sits inside it is a host, not a module path.
const builtUrl = (n) => (n.type === "TemplateLiteral" || (n.type === "BinaryExpression" && n.operator === "+")) && (URL_LIKE.test(staticText(n)) || staticText(n).includes("://"));
// The keys of a module path node whose values are still that path: the pieces of a template or a + concatenation,
// the branches of a ?: or a fallback, and the items of an AMD require([...]) list. A string inside anything else,
// a nested call, object or array, is read as before (#2423 review).
const PATH_KEYS = { ConditionalExpression: ["consequent", "alternate"], LogicalExpression: ["left", "right"], TSExternalModuleReference: ["expression"] };
// The leading piece of a template or a + concatenation, __dirname read as /. Only . or / there is visibly a file path.
const DIR_VARS = new Set(["__dirname", "__filename"]);
const lead = (a) => !a ? null : a.type === "StringLiteral" ? a.value : (a.type === "Identifier" && DIR_VARS.has(a.name)) ? "/" : a.type === "TemplateLiteral" ? (((a.quasis[0].value.cooked ?? a.quasis[0].value.raw) === "" && a.expressions.length) ? lead(a.expressions[0]) : (a.quasis[0].value.cooked ?? a.quasis[0].value.raw)) : (a.type === "BinaryExpression" && a.operator === "+") ? lead(a.left) : null;
// A template or + path whose fixed text is /dir/file.js with no scheme or host, and with no host string in its
// dynamic parts, like a dir variable then /a.js. A URL built from a scheme and a host string is not (#2423 review).
const SRC_EXT = /[.](js|cjs|mjs|ts|tsx|jsx|json)$/;
const tail = (a) => !a ? null : a.type === "StringLiteral" ? a.value : a.type === "TemplateLiteral" ? (a.quasis[a.quasis.length - 1].value.cooked ?? a.quasis[a.quasis.length - 1].value.raw) : (a.type === "BinaryExpression" && a.operator === "+") ? tail(a.right) : null;
const strTexts = (n, acc = []) => { if (Array.isArray(n)) { for (const c of n) strTexts(c, acc); return acc; } if (!n || typeof n.type !== "string") return acc; if (n.type === "StringLiteral") acc.push(n.value); else if (n.type === "TemplateElement") acc.push(n.value.cooked ?? n.value.raw); for (const k of Object.keys(n)) if (!SKIP_KEYS.has(k)) strTexts(n[k], acc); return acc; };
const dynTexts = (a) => a.type === "StringLiteral" ? [] : a.type === "TemplateLiteral" ? strTexts(a.expressions) : (a.type === "BinaryExpression" && a.operator === "+") ? dynTexts(a.left).concat(dynTexts(a.right)) : strTexts(a);
const hostish = (t) => URL_LIKE.test(t) || t.includes("://") || (re.test(t) && !SRC_EXT.test(t));
const fixedDir = (t) => /^\/[^\/]/.test(t) && !/https?:/i.test(t) && !t.split("/").slice(0, -1).some((seg) => re.test(seg));
const endsAsFile = (a) => (a.type === "TemplateLiteral" || (a.type === "BinaryExpression" && a.operator === "+")) && SRC_EXT.test(tail(a) ?? "") && fixedDir(staticText(a)) && !dynTexts(a).some(hostish);
const fileLike = (n, cont) => cont.has(n) || (n.type === "TemplateLiteral" && n.expressions.length === 0) || /^[.\/]/.test(lead(n) ?? "") || endsAsFile(n);
// Calls whose first argument is a module or file path. new URL(p, import.meta.url), import.meta.glob and resolve,
// require.context, and the jest and vi module mocks. It counts only when it is relative or module-looking.
const isMeta = (o) => !!o && o.type === "MetaProperty" && o.meta.name === "import" && o.property.name === "meta";
const isId = (name) => (o) => !!o && o.type === "Identifier" && o.name === name;
const member = (c, obj, names) => !!c && c.type === "MemberExpression" && !c.computed && c.property.type === "Identifier" && names.test(c.property.name) && obj(c.object);
const pathCall = (n) => n.type === "NewExpression" ? (isId("URL")(n.callee) && n.arguments.length > 1 && member(n.arguments[1], isMeta, /^url$/)) : n.type === "CallExpression" && (member(n.callee, isMeta, /^(glob|globEager|resolve)$/) || member(n.callee, isId("require"), /^context$/) || member(n.callee, isId("jest"), /^(mock|doMock|unmock|requireActual|requireMock|createMockFromModule)$/) || member(n.callee, isId("vi"), /^(mock|doMock|unmock|importActual|importMock)$/));
const modText = (t) => !URL_LIKE.test(t) && !t.includes("://") && (/^[.]{0,2}\//.test(t) || (/^@?[\w-]+(\/[\w.@-]+)*$/.test(t) && !re.test(t)) || (/^[\w.@-]+(\/[\w.@-]+)*$/.test(t) && SRC_EXT.test(t)));
const modLike = (a) => !!a && (a.type === "ArrayExpression" ? a.elements.length > 0 && a.elements.every(modLike) : plainText(a) !== null ? modText(plainText(a)) : (/^[.\/]/.test(lead(a) ?? "") || endsAsFile(a)));
// path.join(), path.resolve() and their posix and win32 forms take file path pieces (#2423 review).
const PATH_FNS = new Set(["join", "resolve"]);
const joinsPath = (n) => n.type === "CallExpression" && n.callee.type === "MemberExpression" && !n.callee.computed && PATH_FNS.has(n.callee.property.name) && (n.callee.object.type === "Identifier" ? n.callee.object.name === "path" : n.callee.object.type === "MemberExpression" && !n.callee.object.computed && /^(posix|win32)$/.test(n.callee.object.property.name) && n.callee.object.object.type === "Identifier" && n.callee.object.object.name === "path");
const pathKeys = (n, amd, cont) => n.type === "BinaryExpression" ? (n.operator === "+" && fileLike(n, cont) ? ["left", "right"] : []) : n.type === "TemplateLiteral" ? (fileLike(n, cont) ? ["quasis", "expressions"] : []) : n.type === "ArrayExpression" ? (amd.has(n) ? ["elements"] : []) : joinsPath(n) ? ["arguments"] : (PATH_KEYS[n.type] || []);
// Keys whose values continue a file path already seen, so their own first piece need not start with . or /.
const contKey = (n, k) => k === "arguments" || ((n.type === "TemplateLiteral" || n.type === "BinaryExpression") && k !== "quasis");
const typeOnly = (n) => (n.type.startsWith("TS") && !TS_CODE.test(n.type)) || FLOW_TYPE.has(n.type) || n.declare === true || n.importKind === "type" || n.exportKind === "type" || (n.type === "TSModuleDeclaration" && n.declare);
function firstHits(ast) {
  let best = null, dq = null;
  const stack = [ast.program];
  // Bits a node passes to its children. LOCALOK in a dev-only branch.
  const bits = new WeakMap();
  // Nodes inside a module path: the first argument of require(), import() or require.resolve(), and the source
  // of a static import or export. A string there is a piece of a module path unless it is a URL (#2423 review).
  const inPath = new WeakSet(), amd = new WeakSet(), cont = new WeakSet();
  let nb = 0, extra = null;
  const push = (v, path, more) => { if (v && typeof v === "object") { if (path) { inPath.add(v); if (more) cont.add(v); } const b = nb | (extra ? extra(v) : 0); if (b) bits.set(v, (bits.get(v) | 0) | b); } stack.push(v); };
  const mark = (v, b) => { if (v && typeof v === "object") bits.set(v, (bits.get(v) | 0) | b); };
  while (stack.length) {
    const n = stack.pop();
    nb = (n && typeof n === "object") ? (bits.get(n) | 0) : 0; extra = null;
    if (Array.isArray(n)) { for (const c of n) push(c, inPath.has(n), cont.has(n)); continue; }
    // A declare field emits nothing, but its decorators still run.
    if (n && typeof n.type === "string" && typeOnly(n)) { if (Array.isArray(n.decorators)) push(n.decorators, false); continue; }
    if (!n || typeof n.type !== "string") continue;
    let text = null;
    if (n.type === "StringLiteral") text = n.value;
    else if (n.type === "TemplateElement") text = n.value.cooked == null ? n.value.raw : n.value.cooked;
    // Both sides of a hostname check.
    if ((n.type === "NewExpression" || n.type === "CallExpression") && n.callee.type === "Identifier" && n.callee.name === "RegExp" && !REGEXP_BOUND && litOnly(n.arguments[0])) mark(n.arguments[0], PATTERN);
    if (n.type === "CallExpression" && n.callee.type === "MemberExpression" && !n.callee.computed && /^replace(All)?$/.test(n.callee.property.name || "") && n.arguments.length === 2 && litOnly(n.arguments[0])) mark(n.arguments[0], PATTERN);
    if (n.type === "BinaryExpression" && /^[!=]={1,2}$/.test(n.operator) && (hostnameRef(n.left) || hostnameRef(n.right))) { if (litOnly(n.left)) mark(n.left, LOCALOK); if (litOnly(n.right)) mark(n.right, LOCALOK); }
    if (n.type === "CallExpression" && n.callee.type === "MemberExpression" && !n.callee.computed && n.callee.property.name === "includes" && !INCLUDES_DEFINED && hostnameRef(n.callee.object) && n.callee.object.type === "MemberExpression" && litOnly(n.arguments[0])) mark(n.arguments[0], LOCALOK);
    if (n.type === "ConditionalExpression" || n.type === "IfStatement") { const d = devTest(n.test); if (d) mark(d > 0 ? n.consequent : n.alternate, LOCALOK); }
    if (n.type === "LogicalExpression") { const d = devTest(n.left); if ((n.operator === "&&" && d > 0) || (n.operator === "||" && d < 0)) mark(n.right, LOCALOK); }
    const quiet = text !== null && (((nb & LOCALOK) && localOnly(text)) || appOrigin(text));
    // In a dev-only branch a string counts only when double-quoted, the way main reads it.
    const dqLit = n.type === "StringLiteral" && n.extra && String(n.extra.raw).startsWith("\"");
    if (text !== null && !quiet && (!(nb & (LOCALOK | PATTERN)) || dqLit) && (dqLit || (!prose(text) && hostLooking(text))) && re.test(text) && (!inPath.has(n) || URL_LIKE.test(text.replace(/^[^!]*!/, "")))) {
      if (best === null || n.start < best.start) best = n;
      if (n.type === "StringLiteral" && n.extra && String(n.extra.raw).startsWith("\"") && (dq === null || n.start < dq.start)) dq = n;
    }
    // Module paths: require(), import(), require.resolve() and require["resolve"]. No other require member:
    // RequireJS require.config() takes an options object that can hold a real backend URL.
    const c = n.type === "CallExpression" ? n.callee : null;
    const resolvesPath = !!c && c.type === "MemberExpression" && c.object.type === "Identifier" && c.object.name === "require" && (c.computed ? plainText(c.property) === "resolve" : c.property.type === "Identifier" && c.property.name === "resolve");
    const loadsModule = !!c && (c.type === "Import" || (!REQUIRE_BOUND && ((c.type === "Identifier" && c.name === "require") || resolvesPath)));
    const takesPath = !loadsModule && pathCall(n) && modLike(n.arguments[0]);
    // AMD define([deps], f) and define("id", [deps], f) name modules. A string is the id only when more arguments follow.
    const defines = !DEFINE_BOUND && !!c && c.type === "Identifier" && c.name === "define";
    for (const k of Object.keys(n)) {
      if (SKIP_KEYS.has(k) || k === "directives") continue;
      if (n.type === "JSXAttribute" && k === "value" && n.name.type === "JSXIdentifier" && TEXT_ATTR.test(n.name.name) && plainText(attrValue(n.value)) !== null && prose(plainText(attrValue(n.value)))) continue;
      if ((n.type === "JSXElement" || n.type === "JSXFragment") && k === "children") { for (const ch of n.children) if (!(ch && ch.type === "JSXExpressionContainer" && plainText(ch.expression) !== null && prose(plainText(ch.expression)))) push(ch, false); continue; }
      if (takesPath && k === "arguments") { if (n.arguments[0].type === "ArrayExpression") amd.add(n.arguments[0]); n.arguments.forEach((a, i) => push(a, i === 0)); continue; }
      if (defines && k === "arguments") {
        n.arguments.forEach((a, i) => { const p = !!a && (a.type === "ArrayExpression" ? i < 2 : a.type === "StringLiteral" && i === 0 && n.arguments.length > 1); if (p && a.type === "ArrayExpression") amd.add(a); push(a, p); });
        continue;
      }
      if (loadsModule && k === "arguments") {
        const a0 = n.arguments[0];
        if (a0 && a0.type === "ArrayExpression" && c.type === "Identifier") amd.add(a0);
        n.arguments.forEach((a, i) => push(a, i === 0));
        continue;
      }
      const along = inPath.has(n) && !builtUrl(n) && pathKeys(n, amd, cont).includes(k);
      push(n[k], along || (k === "source" && /^(Import|Export)/.test(n.type)) || (k === "moduleReference" && n.type === "TSImportEqualsDeclaration"), along && contKey(n, k));
    }
  }
  return [best, dq];
}
// Collects const names bound to a dev test. A name bound more than once in the file, by a declaration or a
// parameter, is not trusted.
function devAliases(ast) {
  DEV_ALIAS.clear(); const count = new Map(), cand = new Map(), st = [ast]; let incl = false;
  const keyName = (k) => k && (k.type === "Identifier" ? k.name : k.type === "StringLiteral" ? k.value : null);
  const top = new Set(ast.program.body.map((b) => /^Export(Named|Default)Declaration$/.test(b.type) && b.declaration ? b.declaration : b));
  // Every name a pattern binds, destructured and defaulted ones included.
  const bind = (p) => {
    if (!p || typeof p !== "object") return;
    if (p.type === "Identifier") { count.set(p.name, (count.get(p.name) || 0) + 1); return; }
    if (p.type === "ObjectPattern") { for (const q of p.properties) bind(q.type === "RestElement" ? q.argument : q.value); return; }
    if (p.type === "ArrayPattern") { for (const q of p.elements) bind(q); return; }
    if (p.type === "AssignmentPattern") { bind(p.left); return; }
    if (p.type === "RestElement") { bind(p.argument); return; }
    if (p.type === "TSParameterProperty") bind(p.parameter);
  };
  while (st.length) {
    const n = st.pop();
    if (!n || typeof n !== "object") continue;
    if (Array.isArray(n)) { for (const c of n) st.push(c); continue; }
    if (n.type === "VariableDeclaration") for (const d of n.declarations) { bind(d.id); if (n.kind === "const" && top.has(n) && d.id.type === "Identifier" && d.init) cand.set(d.id.name, d.init); }
    if (Array.isArray(n.params)) n.params.forEach(bind);
    if ((/Function|Class/.test(n.type) || /^TS(Enum|Module|ImportEquals)Declaration$/.test(n.type)) && n.id) bind(n.id);
    if (n.type === "CatchClause") bind(n.param);
    if (/^(Object(Property|Method)|Class(Method|Property|PrivateMethod)|TSPropertySignature|TSMethodSignature)$/.test(n.type) && !n.computed && keyName(n.key) === "includes") incl = true;
    if (n.type === "AssignmentExpression" && n.left.type === "MemberExpression" && !n.left.computed && keyName(n.left.property) === "includes") incl = true;
    if (/^Import(Default|Namespace)?Specifier$/.test(n.type)) bind(n.local);
    for (const k of Object.keys(n)) if (!SKIP_KEYS.has(k)) st.push(n[k]);
  }
  DEV_BOUND = (count.get("__DEV__") || 0) > 0; PROCESS_BOUND = (count.get("process") || 0) > 0;
  REQUIRE_BOUND = (count.get("require") || 0) > 0; DEFINE_BOUND = (count.get("define") || 0) > 0; INCLUDES_DEFINED = incl; REGEXP_BOUND = (count.get("RegExp") || 0) > 0;
  for (const [k, init] of cand) { const v = devTest(init); if (v && count.get(k) === 1) DEV_ALIAS.set(k, v); }
}
// The server and preview options of a Vite config set up the dev server and never reach the release build (#2505).
// True when no host is left once those options of the exported config are blanked. Any doubt is false, and the grep decides.
const devServerOnly = (code, plugins) => {
  const is = (n, t) => !!n && n.type === t;
  const mutates = (n) => Array.isArray(n) ? n.some(mutates) : !!n && typeof n.type === "string" && (/^(Assignment|Update)Expression$/.test(n.type) || Object.keys(n).some((k) => !SKIP_KEYS.has(k) && mutates(n[k])));
  try {
    const ast = parse(code, { sourceType: "unambiguous", plugins });
    const cut = [];
    for (const st of ast.program.body) {
      const e = is(st, "ExpressionStatement") && is(st.expression, "AssignmentExpression") ? st.expression : null;
      let n = is(st, "ExportDefaultDeclaration") ? st.declaration : e && code.slice(e.left.start, e.left.end) === "module.exports" ? e.right : null;
      if (is(n, "CallExpression") && n.callee.name === "defineConfig") {
        n = n.arguments[0];
        if (n && /Function/.test(n.type)) n = is(n.body, "BlockStatement") ? (n.body.body.find((b) => is(b, "ReturnStatement")) || {}).argument : n.body;
      }
      if (is(n, "ObjectExpression")) cut.push(...n.properties.filter((p) => !p.computed && p.key && /^(server|preview)$/.test(p.key.name || p.key.value)));
    }
    if (!cut.length || cut.some(mutates)) return false;
    // The grep path drops comments too.
    const left = code.split("");
    for (const p of cut.concat(ast.comments)) for (let i = p.start; i < p.end; i++) if (left[i] !== "\n") left[i] = " ";
    const rest = left.join("");
    // Any other mention keeps the grep, whatever its quotes. So does a second server, preview or module.exports, which can carry the value into the build.
    return !re.test(rest) && !/\b(server|preview)\b/.test(rest) && rest.split("module.exports").length < 3;
  } catch (e) { return false; }
};
const out = [];
for (const f of fs.readFileSync(0, "utf8").split("\n")) {
  if (!f) continue;
  let code;
  const vite = CFG.has(f) && /(^|[/])vite[.]config[.][^/]*$/.test(f);
  try { if ((CFG.has(f) && !vite) || fs.statSync(f).size > 4194304) { out.push(f + "\t?"); continue; } code = fs.readFileSync(f, "utf8"); } catch (e) { out.push(f + "\t?"); continue; }
  const ts = /\.(ts|tsx|mts|cts)$/.test(f);
  const plugins = ts ? (/\.tsx$/.test(f) ? ["typescript", "jsx"] : ["typescript"]) : ["jsx", "flow"];
  if (vite) { out.push(f + (devServerOnly(code, plugins) ? "\t-\t-" : "\t?")); continue; }
  let ast;
  try { ast = parse(code, { sourceType: "unambiguous", errorRecovery: false, allowReturnOutsideFunction: true, allowImportExportEverywhere: true, allowAwaitOutsideFunction: true, allowUndeclaredExports: true, plugins: plugins.concat(["decorators-legacy"]) }); }
  catch (e) { out.push(f + "\t?"); continue; }
  devAliases(ast);
  const [hit, dq] = firstHits(ast);
  out.push(f + "\t" + (hit ? hit.loc.start.line : "-") + "\t" + (dq ? dq.loc.start.line : "-"));
}
process.stdout.write(out.join("\n") + (out.length ? "\n" : ""));'
# The scanned app never supplies the parser, since loading it would run its code. BABEL_PARSER_DIR or the global
# npm root is used, and APP_STORE_GUARD_TRUST_PROJECT_BABEL=1 opts in to the copy inside the scanned app.
JS_PARSER_JS='const fs = require("fs"), path = require("path");
const [mode, where, ...dirs] = process.argv.slice(1);
let p = "";
try {
  if (mode === "project") p = require.resolve("@babel/parser", { paths: [where] });
  else if (JSON.parse(fs.readFileSync(path.join(where, "package.json"), "utf8")).name === "@babel/parser") p = require.resolve(path.resolve(where));
  if (p && mode !== "project") { const real = fs.realpathSync(p); for (const d of dirs.join("\n").split("\n").filter(Boolean)) { let rd; try { rd = fs.realpathSync(d); } catch (e) { continue; } if (real === rd || real.startsWith(rd + path.sep)) p = ""; } }
} catch (e) { p = ""; }
process.stdout.write(p);'
js_parser() {  # prints the path of a trusted @babel/parser, or nothing
  local p="" g d r
  d="$(cd "$DIR" 2>/dev/null && pwd -P)" || return 0
  # A parser in the scanned tree or in any app of the scan (a linked app can sit outside it) is the project's.
  r="$(cd "${PROJECT_ROOT:-$DIR}" 2>/dev/null && pwd -P)" || r="$d"
  r="$r
${ALL_APP_ROOTS:-}"
  if [ "${APP_STORE_GUARD_TRUST_PROJECT_BABEL:-0}" = 1 ]; then
    p="$(cd / && node -e "$JS_PARSER_JS" project "$d" "$d" 2>/dev/null)"
  fi
  if [ -z "$p" ] && [ -n "${BABEL_PARSER_DIR:-}" ] && [ -d "$BABEL_PARSER_DIR" ]; then
    g="$(cd "$BABEL_PARSER_DIR" && pwd -P)" && p="$(cd / && node -e "$JS_PARSER_JS" trusted "$g" "$r" "$d" 2>/dev/null)"
  fi
  if [ -z "$p" ] && command -v npm >/dev/null 2>&1; then
    # npm turns on Node's compile cache, which would leave node-compile-cache in $TMPDIR after the scan.
    g="$(cd / && NODE_DISABLE_COMPILE_CACHE=1 npm root -g --logs-max=0 2>/dev/null)"
    case "$g" in [A-Za-z]:*) g="$(cygpath -u "$g" 2>/dev/null)" ;; esac   # npm on Windows prints a C: path
    [ -n "$g" ] && [ -d "$g/@babel/parser" ] && p="$(cd / && node -e "$JS_PARSER_JS" trusted "$g/@babel/parser" "$r" "$d" 2>/dev/null)"
  fi
  printf '%s' "$p"
}
js_strings() {  # $1 regex. Writes $FILELIST.js and returns 0 when Node and @babel/parser read the shipped JS and TS files
  : > "$FILELIST.js" 2>/dev/null || return 1
  local parser=""
  command -v node >/dev/null 2>&1 && parser="$(js_parser)"
  if [ -z "$parser" ]; then
    # Say so in the report when JS or TS files were read for double quotes only. Not a finding.
    grep -Eq "$JS_STR_EXT_RE" "${SHIPLIST:-$FILELIST}" 2>/dev/null && JS_STR_NOPARSER=1
    return 1
  fi
  local f
  : > "$FILELIST.jscfg" 2>/dev/null || return 1
  while IFS= read -r f; do js_root_cfg "$f" "$JS_BUILDCFG_RE" && printf '%s\n' "$f"; done < <(grep -E "$JS_STR_EXT_RE" "${SHIPLIST:-$FILELIST}") > "$FILELIST.jscfg"
  grep -E "$JS_STR_EXT_RE" "${SHIPLIST:-$FILELIST}" | node -e "$JS_STRINGS_JS" "$parser" "$1" "$FILELIST.jscfg" > "$FILELIST.js" 2>/dev/null
}
# React Native inlines __DEV__ and strips the blocks it guards from the minified build.
# Blank those regions, and the dev side of a __DEV__ ternary, before the quote search.
# The whole region is blanked, so the skip does not depend on which quotes the host uses.
# A region is blanked only when its braces or its colon match. A condition that is not
# exactly __DEV__ or !__DEV__, a body with no braces, or a block that does not close,
# is left as it was, and the host still fires (issue #2425).
DEV_AWK='# Blank React Native __DEV__ regions. One output line per input line.
# A region is blanked only when its braces or ternary colon match.
# Anything ambiguous is left unchanged, so a later search still fires.
# Characters live in C, split once, because substr on the whole text is linear per call in BSD awk.
function ch(i) { return (i >= 1 && i <= N) ? C[i] : "" }
function span(a, b,    k, t) { t = ""; for (k = a; k <= b; k++) t = t C[k]; return t }
function ws(c) { return c == " " || c == "\t" || c == "\n" || c == "\r" }
function idch(c) { return c ~ /[A-Za-z0-9_$]/ }
function skip_ws(i,    c) {
  while (i <= N) { c = ch(i); if (!ws(c)) break; i++ }
  return i
}
function read_id(i,    j) {
  j = i
  while (j <= N && idch(ch(j))) j++
  ID = span(i, j - 1)
  return j
}
function expr_kw(id) {
  return id == "return" || id == "throw" || id == "case" || id == "delete" || id == "void" || id == "typeof" || id == "in" || id == "of" || id == "instanceof" || id == "new" || id == "yield" || id == "await" || id == "else" || id == "do"
}
function stmt_kw(id) {
  return id == "const" || id == "let" || id == "var" || id == "function" || id == "class" || id == "import" || id == "export" || id == "return" || id == "if" || id == "for" || id == "while" || id == "do" || id == "switch" || id == "try" || id == "throw" || id == "break" || id == "continue" || id == "debugger"
}
# Indent of the line that starts at p, or -1 for a blank line.
function indent_at(p,    n, c) {
  n = 0
  while (p <= N) { c = ch(p); if (c == " " || c == "\t") { n++; p++ } else break }
  return (p > N || ch(p) == "\n" || ch(p) == "\r") ? -1 : n
}
# A misread quote or regex can carry a region past its real end, so a region is blanked only when its
# lines sit inside the opening line and a multi-line block closes at that same indent.
function region_ok(a, b,    ind, k, n, close_ls) {
  # A ternary region is measured from the line where its __DEV__ condition starts.
  ind = indent_at(LS[BASE > 0 ? BASE : a])
  if (ind < 0) ind = 0
  close_ls = (ch(b + 1) == "}") ? LS[b + 1] : 0
  for (k = a; k <= b; k++) {
    if (ch(k) != "\n") continue
    n = indent_at(k + 1)
    if (n < 0) continue
    # The closing brace sits at the opening indent and starts its line. Every other line is deeper.
    if (k + 1 == close_ls) { if (n != ind || close_ls + ind != b + 1) return 0 }
    else if (n <= ind) return 0
  }
  return 1
}
function blank(a, b,    k, c) {
  if (no_skip || a > b) return
  if (!region_ok(a, b)) return
  for (k = a; k <= b; k++) { c = ch(k); if (c != "\n" && c != "\r") drop[k] = 1 }
}
function continues(i,    j, c) {
  j = i
  while (j <= N && ws(ch(j))) j++
  if (j > N) return 0
  c = ch(j)
  if (c ~ /[.+\/*%&|?:<>=([]/) return 1
  if (c == "-") return 1
  return 0
}
function try_regex(i,    j, c, cls) {
  regex_brace = 0
  j = i + 1
  cls = 0
  while (j <= N) {
    c = ch(j)
    if (c == "\n") return 0
    if (c == "\\") { j += 2; continue }
    if (!cls && c == "[") { cls = 1; j++; continue }
    if (cls && c == "]") { cls = 0; j++; continue }
    if (!cls && (c == "{" || c == "}")) regex_brace = 1
    if (!cls && c == "/") {
      j++
      while (j <= N && ch(j) ~ /[A-Za-z]/) j++
      return j
    }
    j++
  }
  return 0
}
function depths_at_alt() { return paren == alt_paren && brace == alt_brace && bracket == alt_brack }
function stop_alt(before) { BASE = alt_base; blank(alt_from, before); BASE = 0; alt_on = 0 }
function alt_primary() { if (alt_on && depths_at_alt()) alt_done = 1 }
function alt_op() { if (alt_on && depths_at_alt()) alt_done = 0 }
function confuse() { no_skip = 1; skip_on = 0; tern_on = 0; alt_on = 0; arm_skip = 0; arm_else = 0 }
function add_cond(s) { if (in_cond) cond_buf = cond_buf s }
# A __DEV__ ternary is blanked only when __DEV__, with at most one !, is the whole condition. The token
# before it must start an expression, so a || b, a nested ternary, or !!__DEV__ is left for the search.
function starts_expr(i,    q, c, e, w) {
  q = i - 1; BANGS = 0
  while (q >= 1) { c = ch(q); if (ws(c)) { q--; continue } if (c == "!") { BANGS++; q--; continue } break }
  if (q < 1) return 1
  c = ch(q)
  # An object key, a label, or the else side of another ternary all start a fresh expression after the colon.
  if (index("(,[{;:", c) > 0) return 1
  if (c == ">") return ch(q - 1) == "="
  if (c == "=") return index("=!<>+-*/%&|^", ch(q - 1)) == 0
  if (idch(c)) {
    e = q
    while (q >= 1 && idch(ch(q))) q--
    w = span(q + 1, e)
    return w == "return" || w == "yield" || w == "await" || w == "throw" || w == "case"
  }
  return 0
}

{
  if (NR > 1) S = S "\n"
  S = S $0
}
END {
  N = split(S, C, "")
  # Start of the line each character sits on, so a region check never rescans a long line.
  ls_cur = 1
  for (k = 1; k <= N; k++) { LS[k] = ls_cur; if (C[k] == "\n") ls_cur = k + 1 }
  LS[N + 1] = ls_cur
  mode = "code"; line_start = 1; expr_end = 0
  i = 1
  while (i <= N) {
    c = ch(i)
    if (mode == "dq" || mode == "sq") {
      if (c == "\\") { i += 2; continue }
      if (c == "\n") { mode = "code"; i++; continue }
      if ((mode == "dq" && c == "\"") || (mode == "sq" && c == sq)) { mode = "code"; expr_end = 1; bang = 0; alt_primary(); i++; continue }
      i++
      continue
    }
    if (mode == "tm") {
      if (c == "\\") { i += 2; continue }
      if (c == "`") { mode = "code"; expr_end = 1; bang = 0; alt_primary(); i++; continue }
      if (c == "$" && ch(i + 1) == "{") { tm_n++; tm_at[tm_n] = brace; brace++; mode = "code"; expr_end = 0; bang = 0; i += 2; continue }
      i++
      continue
    }
    if (ws(c)) {
      if (alt_on && c == "\n" && depths_at_alt() && alt_done && !continues(i + 1)) stop_alt(i - 1)
      if (c == "\n") line_start = 1
      i++
      continue
    }
    if (want_else) {
      want_else = 0
      if (idch(c) && (i == 1 || !idch(ch(i - 1)))) {
        j = read_id(i)
        if (ID == "else") {
          k = skip_ws(j)
          if (ch(k) == "{") { arm_skip = 1; i = k; line_start = 0; continue }
          i = j
          line_start = 0
          continue
        }
      }
    }
    if ((arm_skip || arm_else) && c != "{") { arm_skip = 0; arm_else = 0 }
    if (tern_on && c == "?" && paren == tern_paren && brace == tern_brace && bracket == tern_brack && ch(i + 1) != "." && ch(i + 1) != "?") {
      tern_nest++
      expr_end = 0; bang = 0; line_start = 0
      i++
      continue
    }
    if (tern_on && c == ":" && paren == tern_paren && brace == tern_brace && bracket == tern_brack) {
      tern_nest--
      if (tern_nest == 0) {
        if (!tern_not) { BASE = tern_at; blank(tern_from, i - 1); BASE = 0 }
        else { alt_on = 1; alt_base = tern_at; alt_done = 0; alt_from = i + 1; alt_paren = tern_paren; alt_brace = tern_brace; alt_brack = tern_brack }
        tern_on = 0
      }
      expr_end = 0; bang = 0; line_start = 0
      i++
      continue
    }
    if (alt_on && depths_at_alt() && (c == ";" || c == ",")) { stop_alt(i - 1) }
    if (c == "\"") { mode = "dq"; line_start = 0; i++; continue }
    if (c == sq) { mode = "sq"; line_start = 0; i++; continue }
    if (c == "`") { mode = "tm"; line_start = 0; i++; continue }
    if (c == "/") {
      if (expr_end && ch(i + 1) == "=") { add_cond("/="); expr_end = 0; bang = 0; line_start = 0; i += 2; continue }
      if (!expr_end && ch(i + 1) != "=") {
        j = try_regex(i)
        if (j > 0) { expr_end = 1; bang = 0; line_start = 0; alt_primary(); i = j; continue }
        if (regex_brace) confuse()
      }
      add_cond("/")
      alt_op()
      expr_end = 0; bang = 0; line_start = 0
      i++
      continue
    }
    if (c == "{") {
      if (arm_skip && !no_skip && !skip_on && !tern_on && !alt_on) {
        arm_skip = 0
        skip_on = 1; skip_from = i + 1; skip_base = brace
      } else if (arm_else && !no_skip && !skip_on) {
        arm_else = 0
        else_n++; else_at[else_n] = brace
      } else { arm_skip = 0; arm_else = 0 }
      brace++; expr_end = 0; bang = 0; line_start = 0
      i++
      continue
    }
    if (c == "}") {
      if (tm_n > 0 && brace - 1 == tm_at[tm_n]) { tm_n--; brace--; mode = "tm"; line_start = 0; i++; continue }
      if (skip_on && brace - 1 == skip_base) {
        if (!no_skip) blank(skip_from, i - 1)
        skip_on = 0
        brace--; expr_end = 1; bang = 0; line_start = 0
        i++
        continue
      }
      if (else_n > 0 && brace - 1 == else_at[else_n]) {
        else_n--; brace--; want_else = 1; expr_end = 1; bang = 0; line_start = 0
        i++
        continue
      }
      if (alt_on && brace == alt_brace) stop_alt(i - 1)
      brace--
      if (brace < 0) { brace = 0; confuse() }
      expr_end = 1; bang = 0; line_start = 0
      alt_primary()
      i++
      continue
    }
    if (c == "(") {
      add_cond("")
      alt_op()
      paren++; expr_end = 0; bang = 0; line_start = 0
      i++
      continue
    }
    if (c == ")") {
      if (alt_on && paren == alt_paren) stop_alt(i - 1)
      if (in_cond && paren - 1 == cond_paren && tm_n == 0) {
        in_cond = 0
        paren--
        if (!no_skip && !skip_on && !tern_on && !alt_on) {
          if (cond_buf == "__DEV__") arm_skip = 1
          else if (cond_buf == "!__DEV__") arm_else = 1
        }
        expr_end = 0; bang = 0; line_start = 0
        i++
        continue
      }
      paren--
      if (paren < 0) { paren = 0; confuse() }
      expr_end = 1; bang = 0; line_start = 0
      if (alt_on && paren == alt_paren && brace == alt_brace && bracket == alt_brack) alt_done = 1
      i++
      continue
    }
    if (c == "[") { add_cond("["); bracket++; expr_end = 0; bang = 0; line_start = 0; i++; continue }
    if (c == "]") {
      if (alt_on && bracket == alt_brack && paren == alt_paren && brace == alt_brace) stop_alt(i - 1)
      add_cond("]")
      bracket--; expr_end = 1; bang = 0; line_start = 0
      alt_primary()
      i++
      continue
    }
    if (c == "!") { add_cond("!"); alt_op(); bang = 1; expr_end = 0; line_start = 0; i++; continue }
    if (idch(c) && (i == 1 || !idch(ch(i - 1)))) {
      j = read_id(i)
      if (line_start && alt_on && !depths_at_alt() && stmt_kw(ID)) { alt_on = 0 }
      if (after_dot) {
        after_dot = 0
        add_cond(ID)
        i = j; expr_end = 1; bang = 0; line_start = 0
        alt_primary()
        continue
      }
      if (in_cond) { add_cond(ID); i = j; bang = 0; line_start = 0; continue }
      handled = 0
      if (ID == "if" && !no_skip && !skip_on && !tern_on && !alt_on && !in_cond) {
        k = skip_ws(j)
        if (ch(k) == "(") {
          in_cond = 1; cond_buf = ""; cond_paren = paren
          paren++; i = k + 1; expr_end = 0; bang = 0; line_start = 0
          handled = 1
        }
      }
      if (!handled && ID == "__DEV__" && !no_skip && !skip_on && !tern_on && !alt_on) {
        k = skip_ws(j)
        if (ch(k) == "?" && ch(k + 1) != "." && ch(k + 1) != "?" && starts_expr(i) && BANGS <= 1) {
          tern_on = 1; tern_not = BANGS; tern_nest = 1; tern_from = k + 1; tern_at = i
          tern_paren = paren; tern_brace = brace; tern_brack = bracket
          i = k + 1; expr_end = 0; bang = 0; line_start = 0
          handled = 1
        }
      }
      if (!handled) {
        i = j
        expr_end = expr_kw(ID) ? 0 : 1
        bang = 0; line_start = 0
        if (!expr_kw(ID)) alt_primary()
      }
      continue
    }
    if (c == ".") {
      add_cond(".")
      alt_op()
      if (ch(i + 1) ~ /[0-9]/) {
        i++
        while (i <= N && ch(i) ~ /[0-9A-Fa-fxXoObB._]/) i++
        expr_end = 1
        alt_primary()
      } else { after_dot = 1; expr_end = 0; i++ }
      bang = 0; line_start = 0
      continue
    }
    if (c ~ /[0-9]/) {
      while (i <= N && ch(i) ~ /[0-9A-Fa-fxXoObB._]/) i++
      if (i <= N && (ch(i) == "+" || ch(i) == "-") && ch(i - 1) ~ /[eE]/) { i++; while (i <= N && ch(i) ~ /[0-9]/) i++ }
      add_cond("0")
      expr_end = 1; bang = 0; line_start = 0
      alt_primary()
      continue
    }
    add_cond(c)
    alt_op()
    expr_end = 0; bang = 0; line_start = 0
    i++
  }
  if (alt_on && depths_at_alt()) { BASE = alt_base; blank(alt_from, N); BASE = 0 }
  line = ""
  for (k = 1; k <= N; k++) {
    c = ch(k)
    if (c == "\n") { print line; line = "" }
    else if (drop[k]) line = line " "
    else line = line c
  }
  if (N > 0) print line
}
BEGIN { sq = sprintf("%c", 39) }'
strip_dev_regions() { LC_ALL=C awk "$DEV_AWK"; }
# Prints the shipped files release_string_has has to read, in list order. That loop starts several programs per file, which
# took minutes on Windows, so one search leaves out the files whose raw text has no match. The cleaning there never joins
# two parts of a line, so $1 must match plain text with no space, quote or anchor. $2 is 1 when Babel read the JS files.
# Fails when any step fails, and the caller then reads every file.
release_candidates() {
  local list="${SHIPLIST:-$FILELIST}" rows=/dev/null nul more
  [ "$2" -eq 1 ] && rows="$FILELIST.js"
  # The loop drops NUL bytes, which can join two parts of a word, so a source file that holds one is always read. A NUL that
  # ends the file joins nothing. The counts come back in list order, and a missing one means reading every file.
  nul="$({ grep -E "$SRC_EXT_RE" "$list" || [ $? -eq 1 ]; } | tr '\n' '\0' | xargs -0 cat -- 2>/dev/null | LC_ALL=C tr -dc '\0' | wc -c)" || return 1
  more=""
  [ "$nul" -eq 0 ] || more="$({ grep -E "$SRC_EXT_RE" "$list" | tr '\n' '\0' | LC_ALL=C xargs -0 bash -c 'grep -ahzc -e "" -- "$@"; [ $? -le 1 ]' grep 2>/dev/null && echo = && grep -E "$SRC_EXT_RE" "$list"; } \
    | awk '!on && $0 == "=" { on = 1; next } !on { c[++n] = $0; next } { f[++m] = $0 } END { if (!m || n != m) exit 1; for (i = 1; i <= m; i++) if (c[i] > 1) { print f[i]; k++ } if (!k) exit 1 }')" || return 1
  # grep exits 1 when a batch has no match and 2 when it could not read a file. Only the second is a failure.
  { tr '\n' '\0' < "$list" | LC_ALL=C xargs -0 bash -c 'grep -alE -e "$0" -- "$@"; [ $? -le 1 ]' "$1" 2>/dev/null && printf '%s\n' "$more"; } | ASCG_JS="$JS_STR_EXT_RE" awk '
    p == 1 { hit[$0]; next }
    # A row is file, first match, first double-quoted match. A file Babel could not parse has "?" and is searched as text.
    p == 2 { n = split($0, a, "\t"); if (n == 3) { if (a[2] == "-" && a[3] == "-") none[a[1]]; else hit[a[1]] } next }
    ($0 in none) && $0 ~ ENVIRON["ASCG_JS"] { next }
    ($0 in hit) || index($0, "\t")' p=1 - p=2 "$rows" p=3 "$list" 2>/dev/null
}
# RELEASE_HIT is set to the file and line of the string that matched, for the finding to name (issue #2397).
# A UTF-16 file starts with a byte order mark, or has a 1 byte beside nearly every character of its first line.
UTF16_AWK='NR == 1 { a = $0; n = gsub(/\001/, "", a); u = ($0 ~ /^(\377\376|\376\377)/ || (length($0) > 16 && n * 5 > length($0) * 2)) }
u { gsub(/\001/, ""); if (NR == 1) sub(/^(\377\376|\376\377)/, "") }
'
rel_of() {  # $1 a file of the scan. Prints its path below the project, also when $1 is the UTF-8 copy of a UTF-16 file
  local r="${1#"${DIR%/}"/}"
  [ -z "${U8_DIR:-}" ] || r="${r#"$U8_DIR"/}"
  printf '%s' "$r"
}
unity_editor_only() {  # $1 a C# file. 0 when Unity leaves it out of the player. The nearest asmdef decides, and without one an Editor folder does
  local d a
  d="${DIR%/}/$(rel_of "$1")"; d="${d%/*}"
  while :; do
    for a in "$d"/*.asmdef; do
      [ -f "$a" ] || continue
      tr -d '[:space:]' < "$a" 2>/dev/null | grep -E '"includePlatforms":\["Editor"\]' >/dev/null; return
    done
    for a in "$d"/*.asmref; do [ ! -f "$a" ] || return 1; done  # part of an assembly elsewhere, so it is read
    case "$d" in */Assets|"${DIR%/}"|"") break ;; */*) d="${d%/*}" ;; *) break ;; esac
  done
  case "$1" in */Assets/Editor/*|*/Assets/*/Editor/*) return 0 ;; esac
  return 1
}
release_string_has() {
  RELEASE_HIT=""
  [ -s "$FILELIST" ] || return 1
  local f m src js=0 r devsrc in_n out_n files
  js_strings "$1" && js=1
  files="$FILELIST.cand"
  { release_candidates "$1" "$js" > "$files"; } 2>/dev/null || files="${SHIPLIST:-$FILELIST}"
  while IFS= read -r f; do
    # A Tauri build script, permission list and desktop or dev settings are not in the phone app.
    case "$f" in */src-tauri/build.rs|*/src-tauri/capabilities/*|*/tauri.dev.conf.json*|*/tauri.windows.conf.json*|*/tauri.linux.conf.json*|*/Tauri.dev.toml|*/Tauri.windows.toml|*/Tauri.linux.toml) continue ;;
      */Editor/*.cs) [ "${IS_UNITY:-0}" -eq 1 ] && unity_editor_only "$f" && continue ;; esac
    # A JS or TS file Babel read is decided by its strings alone. One it could not parse takes the path below.
    if [ "$js" -eq 1 ] && [[ "$f" =~ $JS_STR_EXT_RE ]]; then
      if [[ "${f#"${DIR%/}"/}" =~ $JS_NOSHIP_RE ]] || js_root_cfg "$f" "$JS_TOOLCFG_RE" || js_dev_only "$f"; then r=3; else r=2; fi
      # The path goes through ENVIRON, since awk -v would turn a backslash in a file name into an escape.
      r="$(ASCG_F="$f" awk -v c="$r" 'BEGIN { f = ENVIRON["ASCG_F"] "\t"; n = length(f) } substr($0, 1, n) == f { split(substr($0, n + 1), a, "\t"); print (a[1] == "?") ? "?" : a[c - 1]; exit }' "$FILELIST.js" 2>/dev/null)"
      # A file with no row was never read by Babel, so it takes the double-quoted grep below.
      if [ "$r" = "-" ]; then continue; fi
      if [ -z "$r" ]; then r="?"; fi
      if [ "$r" != "?" ]; then RELEASE_HIT="$(rel_of "$f"):$r"; return 0; fi
    fi
    # Source comments go first (issue #2413). STRIP_AWK keeps one line per line and, with gate=1, only blanks
    # a line that itself looks like a comment, so a /* in a string or regex never hides later lines (#2421).
    # awk on a Mac stops at a NUL, so each one becomes a 1 byte and goes after the comments, or a NUL in a regex such as /NUL*$/
    # would become the start of one. A UTF-16 file loses them first. It runs in the C locale, and the raw file is read if awk still fails, so no byte can hide a file.
    src=""
    if [[ "$f" =~ $SRC_EXT_RE ]]; then src="$(LC_ALL=C tr '\0' '\001' < "$f" 2>/dev/null | LC_ALL=C awk -v tc=1 -v gate=1 "$UTF16_AWK$STRIP_AWK" 2>/dev/null | LC_ALL=C tr -d '\001')" || src="$(cat "$f" 2>/dev/null)"; fi
    # Removed lines print empty, so a line number counts the lines of a DEBUG block too.
    case "$f" in
      # The dev server reads these settings, a csp is an allow list and no backend, and name.localhost without a port is how Tauri serves the app's own files.
      */tauri.conf.json|*/tauri.*.conf.json|*/tauri*.conf.json5|*/Tauri.toml|*/Tauri.*.toml)
        m="$(LC_ALL=C sed -E -e "/=[[:space:]]*'[^']*'/s/'/\"/g" -e '/"?(csp|devCsp|beforeDevCommand)"?[[:space:]]*:[[:space:]]*[{][^}]*$/,/[}]/s/"[^"]*"//g' \
          -e 's/"?(csp|devCsp|beforeDevCommand)"?[[:space:]]*:[[:space:]]*[{][^{}]*[}]//g' \
          -e 's/"?(csp|devCsp|devUrl|devPath|dev-url|dev-path|beforeDevCommand|before-dev-command)"?[[:space:]]*[:=][[:space:]]*"[^"]*"//g' \
          -e 's#https?://[A-Za-z0-9-]+[.]localhost([^:A-Za-z0-9.-]|$)#\1#g' "$f" 2>/dev/null | LC_ALL=C grep -aEn "\"[^\"]*($1)[^\"]*\"" 2>/dev/null)" ;;
      *.swift)
        devsrc="$(printf '%s\n' "$src" | LC_ALL=C awk '
          # Only the bare operand of == or != is a comparison, never of a longer operator such as <==.
          # Swift-SMTP connects to hostname. Its domainName fallback identifies the client.
          # Keep greeting local to the argument line. An unfinished example in a comment
          # must never suppress an unrelated host fallback on a later line.
          function destinations(s,    out, pre, t, greeting) {
            if (!smtp && !index(s, "SMTP") && !index(s, "\"localhost\"")) return s
            # Avoid repeated copies of a generated line. Keep the original scan if uncertain.
            if (length(s) > 16384) { smtp=0; return s }
            while (match(s, /"([^"\\]|\\.)*"|[][(){},]|[[:alpha:]_][[:alnum:]_]*[ \t]*:/)) {
              pre=substr(s,1,RSTART-1); t=substr(s,RSTART,RLENGTH); s=substr(s,RSTART+RLENGTH)
              if (index(pre, "*/")) smtp=0
              if (!smtp && t == "(" && pre ~ /(^|[^[:alnum:]_])SMTP([.]init)?[ \t]*$/) {
                smtp=1; host=greeting=0
              } else if (smtp && (t == "(" || t == "{" || t == "[")) smtp++
              else if (smtp && (t == ")" || t == "}" || t == "]")) smtp--
              else if (smtp == 1 && t == ",") greeting=0
              else if (smtp == 1 && t ~ /^hostname[ \t]*:$/) host=1
              else if (smtp == 1 && host && pre ~ /^[ \t]*$/ && t ~ /^domainName[ \t]*:$/) greeting=1
              if (t == "\"localhost\"" && (pre ~ /(^|[^-+*\/%<>=!&|^~?.])[!=]=[ \t]*$/ || s ~ /^[ \t]*[!=]=([^-+*\/%<>=!&|^~?.]|$)/ ||
                  (smtp == 1 && greeting && pre ~ /[?][?][ \t]*$/ && s ~ /^[ \t\r]*([,)]|$)/))) t="\"\""
              out=out pre t
            }
            return out s
          }
          /^[ \t]*#if/    { d++; if ($0 ~ /#if[ \t]+DEBUG/ || $0 ~ /#if[ \t]+!RELEASE/) { dbg=d; skip=1 } print ""; next }
          /^[ \t]*#else/  { if (skip && d==dbg) skip=0; print ""; next }
          /^[ \t]*#elseif/ { print ""; next }
          /^[ \t]*#endif/ { if (skip && d==dbg) { skip=0; dbg=0 } d--; print ""; next }
          skip { print ""; next }
          { print destinations($0) }
        ' 2>/dev/null)" || devsrc="$src"   # an awk that fails must not silence the file
        # A pipe, since bash 3.2 needs a temp file outside TMPDIR for a here-string and would read nothing in a sandbox.
        m="$(printf '%s\n' "$devsrc" | LC_ALL=C grep -aEn "\"[^\"]*($1)[^\"]*\"" 2>/dev/null)" ;;
      *.rs)
        # Code under cfg(test) or cfg(debug_assertions) is not in a release build, and bind opens a port on the phone itself.
        m="$(printf '%s\n' "$src" | LC_ALL=C awk '
          # Every line stays a line. A block whose end is not found is put back, so a brace this cannot count hides nothing.
          function braces(s,  o, c) {
            gsub(/"([^"\\]|\\.)*"/, "", s); gsub(/\047[][(){}]\047/, "", s)
            p += gsub(/[(]/, "", s) + gsub(/[[]/, "", s) - gsub(/[)]/, "", s) - gsub(/[]]/, "", s)
            o = gsub(/[{]/, "", s); c = gsub(/[}]/, "", s); seen += o; return o - c
          }
          function pad(n,  x) { if (n < 1) return ""; x = sprintf("%" n "s", ""); gsub(/ /, "_", x); return x }
          function strs(s) {  # strings out, same length
            gsub(/\047[^\047\\]\047/, "___", s)
            while (match(s, /"([^"\\]|\\.)*"/)) s = substr(s, 1, RSTART - 1) pad(RLENGTH) substr(s, RSTART + RLENGTH)
            return s
          }
          function masked(s) {  # strings and round brackets out, same length, and @@ for an outer "or". A long line stays as it is, to keep this fast
            if (length(s) > 1024) return s
            s = strs(s); gsub(/cfg!\(debug_assertions\)/, "cfg!<debug_assertions>", s)
            while (match(s, /\([^()]*\)/)) s = substr(s, 1, RSTART - 1) " " pad(RLENGTH - 2) " " substr(s, RSTART + RLENGTH)
            gsub(/[|][|]/, "@@", s); return s
          }
          function past(s,  m, a, n, i, at) {  # what follows the attributes in front of an item. open counts brackets left open by earlier lines
            m = length(s) > 1024 ? s : strs(s)
            while (1) {
              if (!open) { if (!match(m, /^[ \t]*#!?[[]/)) return s; open = 1; s = substr(s, RLENGTH + 1); m = substr(m, RLENGTH + 1) }
              n = split(m, a, "]"); at = 0
              for (i = 1; i <= n && open; i++) { at += length(a[i]) + 1; open += gsub(/[[]/, "", a[i]); if (i < n) open-- }
              if (open) return ""
              if (++many > 64) return s
              s = substr(s, at + 1); m = substr(m, at + 1)
            }
          }
          { sub(/\r$/, ""); raw[NR] = $0 }
          !skip {
            gsub(/bind\([ \t]*[(]?[ \t]*"((tcp|udp|wss?|https?):\/\/)?(localhost|[0-9.]+|[[][0-9A-Fa-f:]*[]])?(:[^"\/]*)?(\/[^"]*)?"|connect\([ \t]*[(][ \t]*"127[.]0[.]0[.]1"/, "");
            # A longer line is left whole, since this search takes the square of its length. A finding in it stays.
            if (length($0) > 1024) { if (length($0) <= 4096 && index($0, "cfg!(debug_assertions)")) gsub(/(^|[^A-Za-z0-9_])if[ \t]+([^|{]*&&[ \t]*)?cfg!\(debug_assertions\)[ \t]*[{][^{}]*[}]/, "") }
            else if (/cfg!\(debug_assertions\)/) {
              t = masked($0)
              while (match(t, /(^|[^A-Za-z0-9_])if[ \t]+([^@{]*&&[ \t]*)?cfg!<debug_assertions>[ \t]*[{][^{}]*[}]/)) {
                $0 = substr($0, 1, RSTART - 1) substr($0, RSTART + RLENGTH); t = substr(t, 1, RSTART - 1) substr(t, RSTART + RLENGTH)
              }
            }
            if (/^[ \t]*#\[cfg\((test|debug_assertions|desktop|not\(mobile\))\)\]/) { skip = NR; d = seen = p = open = many = 0; cond = ""; item = -1; sub(/^[ \t]*#\[cfg\([a-z_()]+\)\]/, "") }
            else {
              # A condition can run over several lines. It is judged once its block opens.
              if (cond != "" || /(^|[^A-Za-z0-9_])if([^A-Za-z0-9_]|$)/) {
                cond = masked(cond " " $0)
                if (cond ~ /(^|[^A-Za-z0-9_])if[ \t]+([^@|{]*&&[ \t]*)?cfg![<(]debug_assertions[>)][ \t]*[{][ \t]*$/ ||
                    (length(cond) <= 1024 && cond ~ /(^|[^A-Za-z0-9_])if[ \t]+([^@{]*&&[ \t]*)?cfg!<debug_assertions>[ \t]*[{][ \t]*$/)) { skip = NR; d = seen = item = 1; p = rows = 0; cond = out[NR] = ""; next }
                if (++rows > 20 || length(cond) > 1024 || cond !~ /(^|[^A-Za-z0-9_])if([ \t][^{;]*)?$/) { cond = ""; rows = 0 }
              }
              out[NR] = $0; next
            }
          }
          {
            out[NR] = ""
            if (item < 0) $0 = past($0)
            if (/^[ \t]*$/) next
            # A function, type or block ends at its own brace or semicolon, never at a comma.
            if (item < 0) item = /^[ \t]*(pub([ \t]*\([^)]*\))?[ \t]+)?((const|async|unsafe|default)[ \t]+)*(extern[ \t]+("[^"]*"[ \t]+)?)?(fn|impl|struct|enum|trait|mod|type|union|static|const|use|let)([^A-Za-z0-9_:]|$)/
            if (/^[ \t]*[}]/ && d == 1) { d = 0; if (/[}][ \t]*else/) out[NR] = $0 } else d += braces($0)
            # A field, a match arm or an argument ends at a comma outside every bracket, or at the bracket that closes its list.
            if (d < 0 || p < 0) { out[NR] = $0; skip = 0 }
            else if (d == 0 && (seen || /;[ \t]*$/ || (p == 0 && !item && /,[ \t]*$/))) skip = 0
          }
          END { for (i = 1; i <= NR; i++) print (skip && i >= skip) ? raw[i] : out[i] }' 2>/dev/null | LC_ALL=C grep -aEn "\"[^\"]*($1)[^\"]*\"" 2>/dev/null)" ;;
      *.js|*.jsx|*.ts|*.tsx)
        # Blank __DEV__ regions before the quote search (issue #2425). Same line count, or the
        # original text is kept and the host still fires.
        # A file over 512 KB is usually generated, so it is searched as it is, like main does.
        case "$src" in
          *__DEV__*)
            if [ "${#src}" -le 524288 ]; then
              devsrc="$(printf '%s\n' "$src" | strip_dev_regions 2>/dev/null)" || devsrc=""
              in_n="$(printf '%s\n' "$src" | wc -l | tr -d '[:space:]')"
              out_n="$(printf '%s\n' "$devsrc" | wc -l | tr -d '[:space:]')"
              [ -n "$devsrc" ] && [ "$in_n" = "$out_n" ] && src="$devsrc"
            fi
            ;;
        esac
        m="$(LC_ALL=C grep -aEn "\"[^\"]*($1)[^\"]*\"" <<< "$src" 2>/dev/null)" ;;
      *)
        if [[ "$f" =~ $SRC_EXT_RE ]]; then
          m="$(LC_ALL=C grep -aEn "\"[^\"]*($1)[^\"]*\"" <<< "$src" 2>/dev/null)"
        else
          m="$(LC_ALL=C grep -aEn "\"[^\"]*($1)[^\"]*\"" "$f" 2>/dev/null)"
        fi ;;
    esac
    # NOTE. no `grep -q` or `-m 1`. Either one stops reading early, the awk producer gets SIGPIPE,
    # and pipefail reports a miss though grep matched (timing-dependent, seen on the CI runner).
    # Plain grep drains its input. Only the captured output is read, never the exit status.
    if [ -n "$m" ]; then RELEASE_HIT="$(rel_of "$f"):${m%%:*}"; return 0; fi
  done < "$files"
  return 1
}

# Prints the first file and line that match, relative to the scanned folder. $1 is src, ship, nolock, manifest or apple.
# ship reads SHIPLIST, so a check that leaves test files out never names one (issue #2397).
hit_file() {
  [ -s "$FILELIST" ] || return 0
  local f n
  if [ "$1" = "manifest" ]; then
    f="$(grep '/AndroidManifest[.]xml$' "$FILELIST" | tr '\n' '\0' | xargs -0 grep -EIls -e "$2" 2>/dev/null | head -1)"
  elif [ "$1" = "ship" ]; then
    f="$(tr '\n' '\0' < "${SHIPLIST:-$FILELIST}" | xargs -0 grep -EIls -e "$2" 2>/dev/null | head -1)"
  elif [ "$1" = "nolock" ]; then
    f="$(grep -Ev "$LOCK_RE" "$FILELIST" | tr '\n' '\0' | xargs -0 grep -EIls -e "$2" 2>/dev/null | head -1)"
  elif [ "$1" = "apple" ]; then
    f="$(grep -E "$APPLE_SRC_RE" "$FILELIST" | tr '\n' '\0' | xargs -0 grep -EIls -e "$2" 2>/dev/null | head -1)"
  else
    f="$(tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIls -e "$2" 2>/dev/null | head -1)"
  fi
  [ -n "$f" ] || return 0
  n="$(grep -En -m1 -e "$2" "$f" 2>/dev/null | cut -d: -f1)"
  printf '%s%s' "$(rel_of "$f")" "${n:+:$n}"
}

# Findings are held and printed by flush_findings, critical first (issue #842).
F_CRIT=(); F_HIGH=(); F_MED=(); F_WAIVED=(); FOUND_IDS=""; POOL_PASS=0; SHARED_PASS=0; LOCAL_HIT=""; F_NOTE=(); WAIVED=0
# compliance-waivers.txt in the scanned folder lets one reviewed false positive, in one file, step aside until a date (#2503).
# Only the critical rules listed here can be waived. Each one is rechecked in the other files with what its trigger reads.
WAIVABLE=' APPLE-2.1-STAGING-BACKEND APPLE-3.1.1-EXTERNAL-PAYMENT APPLE-4.0-SIWA-RELAY-DOMAIN APPLE-5.1.1-MISSING-USAGE-DESCRIPTION APPLE-5.1.1-NO-ACCOUNT-DELETION APPLE-ASCAPI-AGERATING-ENDPOINT-REMOVED APPLE-GAMBLING-BRAZIL-LICENSE APPLE-PRIVACY-MANIFEST-MISSING RN-PRIVACY-MANIFEST-MISSING IONIC-UIWEBVIEW-DEPRECATED ANDROID-HEALTH-PERMISSIONS ANDROID-USER-DATA-DISCLOSURE GOOGLE-ANON-CHAT-MINOR-BLOCK GOOGLE-PERM-ACCESSIBILITY-MISUSE GOOGLE-PERM-ALL-FILES GOOGLE-PERM-BACKGROUND-LOCATION GOOGLE-PERM-SMS-CALLLOG GOOGLE-PLAY-AGE-SIGNALS-MISUSE GOOGLE-PLAY-BILLING WEB-COOKIE-CONSENT WEB-GDPR-COMPLIANCE '
WAIVE_FILE="${DIR%/}/compliance-waivers.txt"; WAIVE_APP=""; WAIVERS=""; WAIVE_NOTES=""; WAIVE_USED=" "; WAIVE_HOOK=0; WAIVED_TEXT=""
case "${APP_STORE_GUARD_NO_WAIVERS:-0}" in 0) ;; *) WAIVE_FILE="" ;; esac
if [ -z "$WAIVE_FILE" ] || { [ ! -e "$WAIVE_FILE" ] && [ ! -L "$WAIVE_FILE" ]; }; then :
elif [ -n "$STDIN_JSON" ] && [ "${APP_STORE_GUARD_WAIVERS:-0}" != "1" ]; then WAIVE_HOOK=1   # an agent can write the file, not the hook's environment
elif [ -L "$WAIVE_FILE" ]; then WAIVE_NOTES="is a symbolic link, so it was not read. Use a regular file"
elif [ ! -f "$WAIVE_FILE" ]; then WAIVE_NOTES="is not a regular file, so it was not read"
elif [ ! -r "$WAIVE_FILE" ]; then WAIVE_NOTES="cannot be read, so it waives nothing. Check its permissions"
else
  # Control, C1, zero width, bidi and line separator characters become spaces, so a reason prints as the plain text it is.
  WAIVE_READ="$(head -c 65536 "$WAIVE_FILE" | LC_ALL=C tr '\000-\011\013-\037\177' ' ' \
    | LC_ALL=C sed -E $'s/\302[\200-\237]|\342\200[\213-\217\250-\256]|\342\201[\240-\257]|\330\234|\357\273\277/ /g; s/(^|[ -~])[\200-\277]+/\\1 /g' \
    | LC_ALL=C awk -F'|' -v today="$(date -u +%Y-%m-%d)" -v ok="$WAIVABLE" '
    function trim(x) { sub(/^ +/, "", x); sub(/ +$/, "", x); return x }
    function day(x,  p, y, m) { split(x, p, "-"); y = p[1] + 0; m = p[2] + 0; if (m < 3) { y--; m += 12 }
      return 365 * y + int(y / 4) - int(y / 100) + int(y / 400) + int((153 * (m - 3) + 2) / 5) + p[3] }
    function dated(x,  p, n) { if (x !~ /^[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]$/) return 0; split(x, p, "-")
      n = (p[2] == "02") ? ((p[1] % 4 == 0 && (p[1] % 100 != 0 || p[1] % 400 == 0)) ? 29 : 28) : (p[2] ~ /^(04|06|09|11)$/ ? 30 : 31)
      return p[2] + 0 >= 1 && p[2] + 0 <= 12 && p[3] + 0 >= 1 && p[3] + 0 <= n }
    function bad(why) { print "BAD|line " NR " was ignored, " why }
    /^ *(#|$)/ { next }
    length($0) > 4096 { bad("it is longer than 4096 characters"); next }
    NF < 4 { bad("it needs ID | file | YYYY-MM-DD | reason"); next }
    { id = trim($1); file = trim($2); till = trim($3); why = $4; for (k = 5; k <= NF; k++) why = why "|" $k; why = trim(why) }
    id !~ /^[A-Z0-9][A-Za-z0-9._-]+$/ { bad("the finding ID is not one the guard prints"); next }
    !index(ok, " " id " ") { bad(id " cannot be waived"); next }
    file == "" || file == "-" { bad("it names no file, and a finding without a file cannot be waived"); next }
    !dated(till) { bad("the expiry is not a YYYY-MM-DD date"); next }
    day(till) < day(today) { bad("it expired on " till); next }
    day(till) - day(today) > 180 { bad("the expiry is more than 180 days out"); next }
    length(why) < 10 { bad("the reason is missing or too short to review"); next }
    (id "|" file) in had { bad("it repeats line " had[id "|" file]); next }
    { had[id "|" file] = NR; print "OK|" id "|" file "|" till "|" NR "|" why }')"
  WAIVERS=$'\n'"$(printf '%s\n' "$WAIVE_READ" | sed -n 's/^OK|//p')"$'\n'
  WAIVE_NOTES="$(printf '%s\n' "$WAIVE_READ" | sed -n 's/^BAD|//p')"
  [ "$(head -c 65537 "$WAIVE_FILE" | wc -c)" -le 65536 ] || WAIVE_NOTES="$WAIVE_NOTES"$'\n'"is over 64 KB, so nothing past that point was read"
fi
waiver_for() {  # $1 id, $2 location. Sets WAIVE_HIT to the date, line number and reason of the waiver for that id in that file
  local p="$2" nl=$'\n'
  [[ "$p" =~ ^(.*):[0-9]+$ ]] && p="${BASH_REMATCH[1]}"
  p="${p#/}"
  case "$p" in ''|*'|'*) return 1 ;; esac
  case "$WAIVERS" in *"$nl$1|$WAIVE_APP$p|"*) ;; *) return 1 ;; esac
  WAIVE_HIT="${WAIVERS#*"$nl$1|$WAIVE_APP$p|"}"; WAIVE_HIT="${WAIVE_HIT%%"$nl"*}"
}
waive_recheck() {  # $1 kind, $2 regex, $3 list of the files left. Prints the next location, or ? when it cannot tell
  local h
  case "$1" in
    release) (SHIPLIST="$3"; release_string_has "$2" && printf '%s' "$RELEASE_HIT") ;;
    perm) (FILELIST="$3"; BLOB_OK=0; permission_at "$2") ;;
    perm-manifest) (FILELIST="$3"; BLOB_OK=0; permission_at "$2" manifest) ;;
    cookie) (FILELIST="$3"; BLOB_OK=0; web_cookie_at "$2") ;;
    src) (FILELIST="$3"; h="$(hit_file src "$2")"   # the trigger itself has the last word, on a fresh buffer
      if [ -z "$h" ] && build_blob && grep_has "$2"; then h='?'; fi; printf '%s' "$h") ;;
    *) printf '?' ;;
  esac
}
waive_walk() {  # $1 id, $2 title, $3 location, $4 kind, $5 regex. 0 when a waiver covers every place, else WAIVE_LEFT still fires
  local w="$3" f n t nr base list="$FILELIST" new=() used="$WAIVE_USED"
  WAIVE_LEFT="$3"; waiver_for "$1" "$w" || return 1
  [ "$4" != release ] || list="${SHIPLIST:-$FILELIST}"
  base="$(mktemp "${ASCG_DIR:-${TMPDIR:-/tmp}}/ascg-waive.XXXXXX")" || w='?'
  while waiver_for "$1" "$w"; do
    f="$w"; n=""; [[ "$w" =~ ^(.*):([0-9]+)$ ]] && { f="${BASH_REMATCH[1]}"; n="${BASH_REMATCH[2]}"; }
    if [ -n "$U8_DIR" ] && [ -f "$U8_DIR/$f" ]; then f="$U8_DIR/$f"; else f="${DIR%/}/$f"; fi
    t="${WAIVE_HIT#*|}"; nr="${t%%|*}"
    n="$({ printf '%s\n' "$n"; LC_ALL=C grep -anE -e "$5" "$f" | cut -d: -f1; } | sort -nu | awk 'NF { if (++n <= 20) printf "%s%s", (n > 1 ? ", " : ""), $0 } END { if (n > 20) printf " and %d more", n - 20 }')"
    t="  [WAIVED]   $1  $2"$'\n'"      file. $w"$'\n'"      lines. $n"$'\n'"      waived until ${WAIVE_HIT%%|*}. ${t#*|}"
    case "$POOL_PASS$WAIVED_TEXT" in 1*"$t"*) ;; *) new+=("$t") ;; esac   # the pooled pass lists nothing twice
    used="$used$nr "
    # The release check stops at the first match, so only files after this one are new. Any failure lets the finding fire.
    ASCG_F="$f" LC_ALL=C awk -v rel="$4" '$0 == ENVIRON["ASCG_F"] { on = 1; next } rel != "release" || on { print } END { exit !on }' "$list" > "$base.new" \
      && mv -f "$base.new" "$base" && list="$base" && w="$(waive_recheck "$4" "$5" "$base"; :)" || w='?'
  done
  [ -z "$base" ] || rm -f "$base" "$base.new" "$base.blob"
  WAIVE_USED="$used"
  if [ "$w" = '?' ]; then WAIVE_NOTES="$WAIVE_NOTES"$'\n'"was not applied to $1, because the other files could not be rechecked"; return 1; fi
  for t in ${new[@]+"${new[@]}"}; do F_WAIVED+=("$t"); WAIVED=$((WAIVED+1)); WAIVED_TEXT="$WAIVED_TEXT$t"$'\n'; done
  WAIVE_LEFT="$w"; [ -z "$w" ]
}
# The optional pair names the file that triggered it. A waivable rule that uses at adds its regex and kind (release|perm|perm-manifest|cookie).
finding() {  # severity id title fix [src|ship|nolock|manifest|apple regex | at file:line [regex kind]]
  local t w=""
  case "$FOUND_IDS" in *"|$1:$2|"*) [ "$POOL_PASS" -eq 1 ] && return 0 ;; esac
  case "${5:-}" in at) w="${6:-}" ;; ?*) w="$(hit_file "$5" "${6:-}")" ;; esac
  [ -z "$U8_DIR" ] || w="${w#"$U8_DIR"/}"
  if [ "$SHARED_PASS" -eq 1 ] && [ "$2" != APPLE-2.1-STAGING-BACKEND ]; then
    [ "$1" != critical ] || F_NOTE+=("  shared. $2  $3${w:+. $w}")
    return 0
  fi
  if [ "$1" = critical ] && [ -n "$WAIVERS" ]; then
    if [ "${5:-}" = at ]; then waive_walk "$2" "$3" "$w" "${8:-}" "${7:-}"; else waive_walk "$2" "$3" "$w" "${5:-}" "${6:-}"; fi && return 0
    w="$WAIVE_LEFT"
  fi
  FOUND_IDS="$FOUND_IDS|$1:$2|"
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
# Build output and tool caches never ship, so app discovery and the source list both skip them (#2431).
# dist-dev keeps a real src/dist-dev source folder, the same exception dist has.
set_output_prune() {  # rebuilt whenever DIR changes. The scanned folder itself is always read, even when named like a cache
  local e
  DIR_NAME="$(cd "$DIR" 2>/dev/null && pwd -P)"; DIR_NAME="${DIR_NAME##*/}"
  e="$(printf '%s' "${DIR%/}" | sed 's/[][*?\\]/\\&/g')"
  OUTPUT_PRUNE=(-o \( \( -name grafana-data -o -name graphify-out -o -name .superpowers -o -name .toolchains -o -name .fvm -o -name .next -o \( -name dist-dev -not -path '*/src/dist-dev' \) \) \
    -not -path "$e" -not -path "$e/" \))
  [ "$DIR_NAME" = src ] && OUTPUT_PRUNE=(-o \( \( -name grafana-data -o -name graphify-out -o -name .superpowers -o -name .toolchains -o -name .fvm -o -name .next \
    -o \( -name dist-dev -not -path '*/src/dist-dev' -not -path "$e/dist-dev" \) \) -not -path "$e" -not -path "$e/" \))
  return 0
}
set_output_prune
output_path() {  # 0 if any folder in a path from find is a pruned build or cache folder, a symlink to one included
  local rest="${1#"$DIR"}" part prev
  prev="$DIR_NAME"
  while [ -n "$rest" ]; do
    rest="${rest#/}"; part="${rest%%/*}"; [ "$part" = "$rest" ] && rest="" || rest="${rest#*/}"
    case "$part" in grafana-data|graphify-out|.superpowers|.toolchains|.fvm|.next) return 0 ;; dist-dev) [ "$prev" = src ] || return 0 ;; esac
    prev="$part"
  done
  return 1
}
find_app() {  # find_app <maxdepth> <find name expression...>
  local depth="$1"; shift
  find "$DIR" -mindepth 1 -maxdepth "$depth" \
    \( -type d \( -name node_modules -o -name Pods -o -name .git -o -name build -o \( -name dist -not -path '*/src/dist' \) \
      -o -name DerivedData -o -name vendor -o -name .dart_tool -o -name Carthage -o -name .pub-cache \
      "${OUTPUT_PRUNE[@]}" ${NESTED_PRUNE[@]+"${NESTED_PRUNE[@]}"} \) -prune \) \
    -o \( "$@" \) -print 2>/dev/null
}
NESTED_PRUNE=()
find_tree() {  # find "$DIR" <expr>, the whole tree as before, minus the nested app roots when the root is itself an app
  if [ "${#NESTED_PRUNE[@]}" -eq 0 ]; then find "$DIR" \( -type d \( -name '' "${OUTPUT_PRUNE[@]}" \) -prune \) -o "$@" 2>/dev/null
  else find "$DIR" \( -type d \( -name '' "${OUTPUT_PRUNE[@]}" "${NESTED_PRUNE[@]}" \) -prune \) -o "$@" 2>/dev/null; fi
}
# A hook lets an unchecked submit through by default. APP_STORE_GUARD_BLOCK_UNCHECKED=1 stops it instead.
block_unchecked() {
  [ "${APP_STORE_GUARD_BLOCK_UNCHECKED:-0}" = "1" ] || return 0
  if declare -F emit_report >/dev/null; then
    echo "BLOCKED. Nothing was checked, and APP_STORE_GUARD_BLOCK_UNCHECKED=1 is set."; emit_report 2
  else cursor_reply 2; fi
  echo "$1 Blocked because APP_STORE_GUARD_BLOCK_UNCHECKED=1." >&2; deny_exit 2
}
# A private folder holds the file list, its siblings and the report, so no buffer sits at a guessable name in a shared folder.
# Tried in order. TMPDIR, the macOS per-user folder a bare mktemp uses, then /tmp. A path with a newline or carriage return is never used.
ASCG_TMP="${TMPDIR:-}"; case "$ASCG_TMP" in *$'\n'*|*$'\r'*) ASCG_TMP="" ;; esac; ASCG_TMP="${ASCG_TMP%/}"
ASCG_SYSTMP="$(/usr/bin/getconf DARWIN_USER_TEMP_DIR 2>/dev/null)"; case "$ASCG_SYSTMP" in *$'\n'*|*$'\r'*) ASCG_SYSTMP="" ;; esac; ASCG_SYSTMP="${ASCG_SYSTMP%/}"
ASCG_TRIED=""; for _d in ${ASCG_TMP:+"$ASCG_TMP"} ${ASCG_SYSTMP:+"$ASCG_SYSTMP"} /tmp; do
  case " or $ASCG_TRIED or " in *" or $_d or "*) ;; *) ASCG_TRIED="${ASCG_TRIED:+$ASCG_TRIED or }$_d" ;; esac
done
# A probe as long as the longest buffer name (ascg-report.out) proves every buffer fits. Anything already at that name, a FIFO or link included, is refused unopened.
ascg_dir_ok() { [ -n "$1" ] && [ -d "$1" ] && [ ! -L "$1" ] && [ -O "$1" ] && { chmod 700 "$1" >/dev/null 2>&1; [ -w "$1" ]; } && [ ! -e "$1/ascg-probe.test" ] && [ ! -L "$1/ascg-probe.test" ] && ( set -C; : > "$1/ascg-probe.test" ) >/dev/null 2>&1 && { rm -f "$1/ascg-probe.test" >/dev/null 2>&1; true; }; }
# Sets ASCG_DIR and prints nothing. Globbing is switched on for the duration, and no safety check relies on a glob.
ascg_mkdir() {
  local d p pre out a b g=0
  ASCG_DIR=""
  case $- in *f*) g=1; set +f ;; esac
  for d in ${ASCG_TMP:+"$ASCG_TMP"} ${ASCG_SYSTMP:+"$ASCG_SYSTMP"} /tmp; do
    pre="$(find -H "$d" -mindepth 1 -maxdepth 1 -name 'ascg.*' -print 2>/dev/null)" || continue
    p="$(mktemp -d "$d/ascg.XXXXXX" 2>/dev/null)" || continue
    # Only a new, empty, direct child named ascg.* of the folder asked for is ours. Anything else is left untouched.
    case "$p" in *$'\n'*|*$'\r'*) continue ;; "$d"/ascg.?*) ;; */ascg.?*)
      # GNU mktemp can spell a long path differently. The same physical parent is the same folder, so use the spelling asked for.
      a="$(cd -P -- "${p%/*}" 2>/dev/null && pwd -P)"; b="$(cd -P -- "$d" 2>/dev/null && pwd -P)"
      [ -n "$a" ] && [ "$a" = "$b" ] || continue; p="$d/${p##*/}" ;; *) continue ;; esac
    case "${p#"$d"/ascg.}" in */*) continue ;; esac
    case $'\n'"$pre"$'\n' in *$'\n'"$p"$'\n'*) continue ;; esac
    out="$(find -H "$p" -mindepth 1 -maxdepth 1 -print 2>/dev/null)" || continue
    [ -z "$out" ] || continue
    if ascg_dir_ok "$p"; then ASCG_DIR="$p"; break; fi
    [ ! -L "$p" ] && rmdir "$p" >/dev/null 2>&1
  done
  # No usable mktemp. mkdir makes a new folder or fails, so a planted name is never opened.
  if [ -z "$ASCG_DIR" ]; then
    for d in ${ASCG_TMP:+"$ASCG_TMP"} ${ASCG_SYSTMP:+"$ASCG_SYSTMP"} /tmp; do
      for _ in 1 2 3 4 5; do
        p="$d/ascg.$RANDOM$RANDOM.$$.d"
        ( umask 077; mkdir "$p" ) >/dev/null 2>&1 || continue
        if ascg_dir_ok "$p"; then ASCG_DIR="$p"; break 2; fi
        [ ! -L "$p" ] && rmdir "$p" >/dev/null 2>&1
      done
    done
  fi
  [ "$g" = 1 ] && set -f
  [ -n "$ASCG_DIR" ]
}
ASCG_LEGACY=0
if ascg_mkdir >/dev/null 2>&1; then
  FILELIST="$ASCG_DIR/list"
else
  # No private folder could be made. Make the buffer exactly as main did, so the scan runs wherever it ran before.
  ASCG_DIR=""; ASCG_LEGACY=1
  FILELIST="$(mktemp 2>/dev/null)" || FILELIST=""
  { [ -n "$FILELIST" ] && : > "$FILELIST" 2>/dev/null; } || FILELIST="/tmp/ascg.$$"
fi
# No scan buffer means no scan. Say so rather than end CLEAR on an empty file list.
if [ -z "$FILELIST" ] || ! : > "$FILELIST" 2>/dev/null; then
  ASCG_WHY="Point TMPDIR at a writable folder and run it again."; command -v mktemp >/dev/null 2>&1 || ASCG_WHY="mktemp is not on PATH, so restore it or point TMPDIR at a writable folder, and run it again."
  NOTE="NOT CHECKED. The guard could not create its scan buffer in $ASCG_TRIED, so nothing was scanned. $ASCG_WHY"
  if [ -n "$STDIN_JSON" ]; then block_unchecked "$NOTE"; echo "app-store-compliance-guard. $NOTE" >&2; cursor_reply 0; exit 0; fi
  echo "$NOTE"; exit 1
fi
SCAN_ERROR=""

# ----- Windows only -----
# Git Bash hands work to a Windows Python and a Windows Node. Windows caps a command line near 32000 characters, neither
# program knows a /c/ or /tmp path, and Python prints CRLF in the system code page. Two small starters first on PATH run
# each program from a file, with the paths and the output it gets on every other system.
win_starters() {
  local d py nd
  builtin pwd -W >/dev/null 2>&1 || return 0   # Cygwin has no -W and brings its own Python
  # Only a real Windows program needs a starter. Any other one already knows these paths.
  py="${ASCG_PY:-$(type -P python3)}"; nd="$(type -P node)"
  [ -n "$py" ] && { "$py" -c 'import sys; sys.exit(sys.platform != "win32")' </dev/null >/dev/null 2>&1 || py=""; }
  [ -n "$nd" ] && { "$nd" -e 'process.exit(process.platform === "win32" ? 0 : 1)' </dev/null >/dev/null 2>&1 || nd=""; }
  [ -n "$py$nd" ] || return 0
  [ -n "$ASCG_DIR" ] || { SCAN_ERROR="no private folder could be made in $ASCG_TRIED"; return 0; }
  d="$ASCG_DIR/bin"
  mkdir "$d" 2>/dev/null || { SCAN_ERROR="the folder $d could not be made"; return 0; }
  ASC_W_BIN="$(cd "$d" && builtin pwd -W)"; ASC_W_TMP="$(cd /tmp && builtin pwd -W)"; ASC_W_ROOT="$(cd / && builtin pwd -W)"
  ASC_W_ROOT="${ASC_W_ROOT%/}"; ASC_W_TMP="${ASC_W_TMP%/}"
  export ASC_W_BIN ASC_W_TMP ASC_W_ROOT
  cat > "$d/head_py" <<'WINPY'
def _asc_win():
    import builtins, io, os, posixpath, re, subprocess, sys
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(newline=chr(10))
    env, back = os.environ, chr(92)
    tmp, root = env["ASC_W_TMP"], env["ASC_W_ROOT"]
    spots = [(tmp, "/tmp"), (os.path.realpath(tmp).replace(back, "/"), "/tmp"), (root, "")]
    real_open, os_open, readlink, getcwd, run = open, os.open, os.readlink, os.getcwd, subprocess.run

    def win(p):
        if isinstance(p, bytes):
            return os.fsencode(win(os.fsdecode(p)))
        if not isinstance(p, str) or p[:1] != "/" or p[:2] == "//":
            return p
        if p == "/dev/null":
            return "nul"
        if p == "/tmp" or p[:5] == "/tmp/":
            return tmp + p[4:]
        if re.match("/[A-Za-z](/|$)", p):
            return p[1] + ":" + (p[2:] or "/")
        return root + p

    def posix(p):
        p = p.replace(back, "/")
        p = p[4:] if p[:4] == "//?/" else p
        for w, x in spots:
            if (p + "/").lower().startswith(w.lower() + "/"):
                return x + p[len(w):] or "/"
        return "/" + p[0].lower() + p[2:] if re.match("[A-Za-z]:", p) else p

    def first(fn):
        return lambda *a, **k: fn(*((win(a[0]),) + a[1:] if a else a), **k)

    def node(cmd, *a, **k):
        if isinstance(cmd, list) and cmd[0] == "node":
            cmd = [root + "/usr/bin/bash.exe", env["ASC_W_BIN"] + "/node"] + cmd[1:]
        return run(cmd, *a, **k)

    for name in ("stat", "lstat", "listdir", "scandir", "access"):
        setattr(os, name, first(getattr(os, name)))
    os.open = lambda p, flags, *a, **k: os_open(win(p), flags | os.O_BINARY, *a, **k)
    os.readlink = lambda p: posix(readlink(win(p)))
    if env.get("ASC_W_FD3"):
        fd = os_open(env["ASC_W_FD3"], os.O_RDONLY | os.O_BINARY)
        if fd != 3:
            os.dup2(fd, 3)
            os.close(fd)
    os.getcwd = lambda: posix(getcwd())
    builtins.open = io.open = first(real_open)
    subprocess.run = node
    os.sep, os.path = "/", posixpath
    sys.modules["os.path"] = posixpath
    for key in env:
        if key.startswith(("RC_", "DL_", "ASC_DEL")) and re.match("[A-Za-z]:/", env[key]):
            env[key] = posix(env[key])


_asc_win()
del _asc_win
WINPY
  cat > "$d/head_js" <<'WINJS'
process.argv.splice(1, 1);
(function (require) {
WINJS
  cat > "$d/tail_js" <<'WINJS'

})((() => {
  const real = require, fs = real("fs"), path = real("path"), env = process.env;
  const tmp = env.ASC_W_TMP, root = env.ASC_W_ROOT, long = fs.realpathSync.native(tmp).split(path.sep).join("/");
  const win = (p) => typeof p !== "string" || p[0] !== "/" || p[1] === "/" ? p : p === "/tmp" || p.startsWith("/tmp/") ? tmp + p.slice(4)
    : /^[/][A-Za-z]([/]|$)/.test(p) ? p[1] + ":" + (p.slice(2) || "/") : root + p;
  const posix = (p) => {
    p = p.split(path.sep).join("/");
    for (const [w, x] of [[tmp, "/tmp"], [long, "/tmp"], [root, ""]]) if ((p + "/").toLowerCase().startsWith(w.toLowerCase() + "/")) return x + p.slice(w.length) || "/";
    return /^[A-Za-z]:/.test(p) ? "/" + p[0].toLowerCase() + p.slice(2) : p;
  };
  const files = Object.assign({}, fs);
  for (const k of ["readFileSync", "statSync", "lstatSync", "existsSync", "readdirSync"]) files[k] = (p, ...a) => fs[k](win(p), ...a);
  files.realpathSync = (p) => posix(fs.realpathSync(win(p)));
  const load = (n) => n === "fs" ? files : n === "path" ? path.posix : real(win(n));
  load.resolve = (n, o) => posix(real.resolve(win(n), o && o.paths ? { paths: o.paths.map(win) } : o));
  return load;
})());
WINJS
  if [ -n "$py" ]; then
    { printf '#!%s\nreal=%q\n' "$BASH" "$py"; cat <<'WINSH'
export MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*' MSYS2_ENV_CONV_EXCL='*'
opt=(-X utf8); [ "${1:-}" = -I ] && { opt+=(-I); shift; }
case "${1:-}" in
  -c) code="$2"; shift 2 ;;
  -) code="$(cat)"; shift ;;
  *) unset MSYS_NO_PATHCONV MSYS2_ARG_CONV_EXCL MSYS2_ENV_CONV_EXCL
     set -o pipefail; "$real" "${opt[@]}" "$@" | tr -d '\r'; exit ;;
esac
[ "$code" = pass ] && exec "$real" -c pass
f="p$$.$RANDOM"
{ cat "${0%/*}/head_py"; printf '%s\n' "$code"; } > "${0%/*}/$f" || exit 1
# A Windows program is handed only channels 0 to 2, so the file list on channel 3 goes through a file.
[ -n "${RC_STRICT:-}" ] && { cat <&3 > "${0%/*}/$f.3"; } 2>/dev/null && export ASC_W_FD3="$ASC_W_BIN/$f.3"
exec "$real" "${opt[@]}" "$ASC_W_BIN/$f" "$@"
WINSH
    } > "$d/python3"
  fi
  if [ -n "$nd" ]; then
    { printf '#!%s\nreal=%q\n' "$BASH" "$nd"; cat <<'WINSH'
[ "${1:-}" = -e ] || exec "$real" "$@"
export MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*' MSYS2_ENV_CONV_EXCL='*'
f="n$$.$RANDOM.cjs"
{ cat "${0%/*}/head_js"; printf '%s\n' "$2"; cat "${0%/*}/tail_js"; } > "${0%/*}/$f" || exit 1
shift 2; exec "$real" "$ASC_W_BIN/$f" "$@"
WINSH
    } > "$d/node"
  fi
  chmod 700 "$d"/python3 "$d"/node 2>/dev/null
  PATH="$d:$PATH"; hash -r; unset -f python3
  # A starter that does not run would leave its checks silent, so the scan says it could not run.
  [ -z "$py" ] || [ "$(python3 -I -c 'print("asc")' </dev/null 2>/dev/null)" = asc ] || SCAN_ERROR="Python could not be started from $d"
  [ -z "$nd" ] || [ "$(node -e 'process.stdout.write("asc")' </dev/null 2>/dev/null)" = asc ] || SCAN_ERROR="Node could not be started from $d"
}
case "${OSTYPE:-}" in msys*|cygwin*)
  win_starters
  # A Python found under another name that needs no starter still has to answer xargs, which cannot see a shell function.
  if [ -n "$ASCG_PY" ] && [ -n "$ASCG_DIR" ] && [ ! -e "$ASCG_DIR/bin/python3" ]; then
    unset -f python3
    if "$ASCG_PY" -c 'import sys; sys.exit(sys.platform == "win32")' </dev/null >/dev/null 2>&1; then
      mkdir -p "$ASCG_DIR/bin" && printf '#!%s\nexec %q "$@"\n' "$BASH" "$ASCG_PY" > "$ASCG_DIR/bin/python3" && chmod 700 "$ASCG_DIR/bin/python3" && PATH="$ASCG_DIR/bin:$PATH"
      hash -r
    fi
  fi ;;
esac

# Terms of Use evidence for an auto-renewable subscription (Schedule 2 section 3.8(b)).
# Files are read whole, so a literal or JSX text that spans lines counts. Comments never count.
IFS= read -r -d '' TERMS_PY <<'TERMSPY' || :
import sys, re, json

NL, Q2, Q1, BT, BS = chr(10), chr(34), chr(39), chr(96), chr(92)
SQ_EXT = (
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".mjs",
    ".cjs",
    ".dart",
    ".kt",
    ".kts",
    ".java",
    ".cs",
)
JSX_EXT = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
PHRASE = (
    r"terms\s+(of\s+(use|service)|(&|&amp;|and)\s+conditions)|(?<![a-z])eula(?![a-z])|stdeula|end[- ]user\s+licen[cs]e"
    r"|nutzungsbedingungen|gesch.{1,2}ftsbedingungen|t.{1,2}rminos\s+(de\s+(uso|servicio)|y\s+condiciones)"
    r"|termos\s+(de\s+(uso|servi)|e\s+condi)|termini\s+(di\s+(utilizzo|uso|servizio)|e\s+condizioni)|condizioni\s+d.{1,3}uso"
    r"|conditions\s+(d.{1,3}utilisation|g.{1,2}n.{1,2}rales)|(?<![a-z])(cgu|cgv)(?![a-z])|gebruiksvoorwaarden|algemene\s+voorwaarden"
    r"|kullan.{1,2}m\s+ko.{1,2}ullar|利用規約|使用条款|服务条款|服務條款|用户协议|이용약관"
    r"|условия\s+(использования|пользования|обслуживания)|пользовательское\s+соглашение"
)
PHRASE_RE = re.compile(PHRASE, re.I)
# Localized terms words, escaped so this heredoc stays ASCII.
LOCAL = (
    r"regulamin|warunki|anv\u00e4ndarvillkor|villkor|ketentuan|syarat|conditions|t\u00e9rminos|condiciones"
    r"|termini|condizioni|voorwaarden|\u6761\u6b3e|\u0634\u0631\u0648\u0637|\u0443\u0441\u043b\u043e\u0432\u0438\u044f"
)
ITEM = (
    PHRASE
    + r"|subscription\s+terms|usage\s+terms|licen[cs]e\s+agreement|legal\s+(info|information|notice|notices)"
    r"|legal|terms|tos|agb|rechtliches|t\s*(&|&amp;)\s*cs?|" + LOCAL
)
PRIV = r"privacy(\s+(policy|notice))?|datenschutz\S*|cookie\s+policy"
SEP = r"(\s*(&amp;|&|·|•|\||/|,|\+|(?<![a-z])(and|und|et|y)(?![a-z]))\s*|\s+)"
ANY = "(" + ITEM + "|" + PRIV + ")"
WHOLE_RE = re.compile(r"^\W*" + ANY + "(" + SEP + ANY + r")*\W*$", re.I)
ITEM_RE = re.compile(r"(?<![a-z])(" + ITEM + r")(?![a-z])", re.I)
SEG_RE = re.compile(
    r"terms|^(tou|tos|eula|stdeula|legal|agb|cgu|cgv|user[-_]agreement)(?![a-z])", re.I
)
SALE_RE = re.compile(r"terms[-_]?of[-_]?sale", re.I)
DOC_EXT = ("html", "htm", "php", "aspx", "asp", "jsp", "pdf", "md", "txt")
UI_RE = re.compile(
    r"((?<![A-Za-z0-9_])(Link|Button|Text|Label|NavigationLink|TextButton|Tab)\s*\(\s*([A-Za-z_]+\s*[:=]\s*)?"
    r"|(?<![A-Za-z0-9_])href\s*[=:]\s*\{?\s*)$"
)
BARE_RE = re.compile(r"(?<![A-Za-z])(Terms|TERMS|Legal|LEGAL|EULA|ToS|TOS|AGB|Rechtliches|T\s*(&|&amp;)\s*Cs?)(?![A-Za-z])")
WORD_RE = re.compile(
    r"(?<![a-z])(terms|legal|eula|tos|tou|agb|rechtliches|t\s*(&|&amp;)\s*cs?|" + LOCAL + r")(?![a-z])", re.I
)
PAREN = BS + chr(40)
PROP_RE = re.compile(
    r"(\.(text|title|attributedText|placeholder)\s*=\s*|(?<![A-Za-z0-9_])set(Title|Text)\s*" + PAREN + r"\s*)$"
)
ASSIGN_RE = re.compile(r"(?<![A-Za-z0-9_.])([A-Za-z_][A-Za-z0-9_]*)\s*(:\s*[A-Za-z_?]+\s*)?=\s*$")
UI_CALL = (
    r"(?<![A-Za-z0-9_])(Link|Button|Text|Label|NavigationLink|TextButton|Tab)\s*" + PAREN + r"\s*([A-Za-z_]+\s*[:=]\s*)?"
)
# An identifier argument named for the terms, passed to a UI, link or URL call.
ARG_CALL_RE = re.compile(
    r"(?<![A-Za-z0-9_])(Link|Button|Text|Label|NavigationLink|TextButton|Tab|openURL|openUrl|open|launchUrl"
    r"|launchURL|launch|URL|NSURL|WebView|SFSafariViewController|SafariView|parse)\s*" + PAREN + r"([^()]{0,240})"
)
ARG_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*\s*:\s*)?([A-Za-z_][A-Za-z0-9_.]*)[!]?\s*$")
ARG_TOKENS = ("terms", "tos", "tou", "eula", "legal", "agb", "license", "licence")
TRIGGER_RE = re.compile(
    r"subscriptionPeriod|\.autoRenewable|getSubscriptions\(|requestSubscription\("
)
KEY_TOKENS = ("terms", "tos", "eula", "legal", "agb")
NEXT_RE = re.compile("[/" + Q2 + Q1 + BT + "]")


def norm(s):
    return " ".join(s.split())


def seg_terms(seg):
    seg = seg.lower()
    stem, dot, ext = seg.rpartition(".")
    if dot and stem:
        if ext not in DOC_EXT:
            return False
        seg = stem
    return bool(SEG_RE.search(seg)) and not SALE_RE.search(seg)


def host_terms(s):
    m = re.match(r"^https?://([^/#:]+)", s, re.I)
    labels = re.split(r"[.-]", m.group(1).lower()) if m else []
    return any("terms" in g or "legal" in g or g == "tos" for g in labels)


def is_url_terms(s):
    s = s.strip()
    if not re.match(r"^(https?://\S+|/\S*)$", s):
        return False
    if host_terms(s):
        return True
    path = re.split("[?#]", re.sub(r"^https?://[^/]+", "", s), maxsplit=1)[0]
    return any(seg_terms(g) for g in path.split("/") if g)


def md_links(body):
    out, i = [], 0
    while True:
        j = body.find(chr(93) + chr(40), i)
        if j < 0:
            return out
        k = body.rfind(chr(91), 0, j)
        e = body.find(chr(41), j + 2)
        if k >= 0 and e > j:
            out.append((body[k + 1 : j], body[j + 2 : e].strip()))
        i = j + 2


def md_hit(body):
    for label, url in md_links(body):
        if PHRASE_RE.search(label) or is_label(label) or BARE_RE.search(label) or ui_word(label) or is_url_terms(url):
            return True
    return False


def shown_var(code, name):
    n = re.escape(name)
    pats = (
        UI_CALL + n + r"(?![A-Za-z0-9_])",
        r"\.(text|title|attributedText|placeholder)\s*=\s*" + n + r"(?![A-Za-z0-9_])",
        r"(?<![A-Za-z0-9_])set(Title|Text)\s*" + PAREN + r"\s*" + n + r"(?![A-Za-z0-9_])",
        r">\s*\{\s*" + n + r"\s*\}",
    )
    return any(re.search(x, code) for x in pats)


def ui_word(s):
    s = norm(s)
    return bool(WORD_RE.search(s)) and len(s.split()) <= 4


def arg_hit(code):
    for m in ARG_CALL_RE.finditer(code):
        for a in m.group(2).split(","):
            g = ARG_RE.match(a)
            if g and any(t in ARG_TOKENS for t in key_tokens(g.group(2))):
                return True
    return False


def is_label(s):
    s = norm(s)
    return bool(s) and bool(WHOLE_RE.match(s)) and bool(ITEM_RE.search(s))


def scan(text, ext):
    out, lits, i, n, pos = [], [], 0, len(text), 0
    sq, bt = ext in SQ_EXT, ext in JSX_EXT
    while i < n:
        c = text[i]
        if c == "/" and text[i + 1 : i + 2] == "/" and (i == 0 or text[i - 1] != ":"):
            j = text.find(NL, i)
            i = n if j < 0 else j
            continue
        if c == "/" and text[i + 1 : i + 2] == "*":
            j = text.find("*/", i + 2)
            end = n if j < 0 else j + 2
            k = NL * text.count(NL, i, end)
            out.append(k)
            pos += len(k)
            i = end
            continue
        if c == Q2 or (c == Q1 and sq) or (c == BT and bt):
            tri = c != BT and text[i : i + 3] == c * 3
            close = c * 3 if tri else c
            multi = tri or c == BT
            j, buf = i + len(close), []
            while j < n and not text.startswith(close, j):
                if text[j] == NL and not multi:
                    break
                if text[j] == BS:
                    buf.append(text[j + 1 : j + 2])
                    j += 2
                    continue
                buf.append(text[j])
                j += 1
            if j >= n or not text.startswith(close, j):
                out.append(c)
                pos += 1
                i += 1
                continue
            body = "".join(buf)
            lits.append((body, pos))
            mark = chr(1) + str(len(lits) - 1) + chr(2) + NL * body.count(NL)
            out.append(mark)
            pos += len(mark)
            i = j + len(close)
            continue
        m = NEXT_RE.search(text, i + 1)
        j = n if m is None else m.start()
        out.append(text[i:j])
        pos += j - i
        i = j
    return "".join(out), lits


def jsx_texts(code, lits):
    def sub(m):
        return lits[int(m.group(1))][0]

    code = re.sub(r"\{\s*" + chr(1) + r"(\d+)" + chr(2) + r"\s*\}", sub, code)
    code = re.sub(chr(1) + r"\d+" + chr(2), " ", code)
    return [norm(t) for t in re.findall(r">([^<>{}]+)<", code)]


def read(path):
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return ""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    return data.decode("utf-8", "replace")


def source_hit(path):
    low = path.lower()
    text = read(path)
    if low.endswith(".html") or low.endswith(".htm"):
        text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
        for t in re.findall(r">([^<>]+)<", text):
            if PHRASE_RE.search(t) or is_label(t):
                return True
        for t in re.findall(r"<a\s[^>]*>([^<>]+)</a>", text, re.I):
            if BARE_RE.search(t) or ui_word(t):
                return True
        for u in re.findall(
            r"href\s*=\s*[" + Q2 + Q1 + r"]([^" + Q2 + Q1 + r"]+)", text, re.I
        ):
            if is_url_terms(u):
                return True
        return False
    ext = "." + low.rsplit(".", 1)[-1]
    code, lits = scan(text, ext)
    for body, pos in lits:
        if is_label(body) or is_url_terms(body) or md_hit(body):
            return True
        before = code[max(0, pos - 80) : pos]
        shown = PHRASE_RE.search(body) or BARE_RE.search(body) or ui_word(body)
        if (UI_RE.search(before) or PROP_RE.search(before)) and shown:
            return True
        if not PHRASE_RE.search(body):
            continue
        m = ASSIGN_RE.search(before)
        if m and shown_var(code, m.group(1)):
            return True
    if arg_hit(code):
        return True
    if ext in JSX_EXT:
        for t in jsx_texts(code, lits):
            if PHRASE_RE.search(t) or is_label(t) or BARE_RE.search(t) or ui_word(t):
                return True
    return False


def key_tokens(key):
    return [t.lower() for t in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", key)]


def value_counts(key, val):
    val = norm(val)
    if not val:
        return False
    if is_label(val) or is_url_terms(val):
        return True
    if PHRASE_RE.search(val) or md_hit(val):
        return True
    if any(t in KEY_TOKENS for t in key_tokens(key)) and (
        PHRASE_RE.search(val) or ITEM_RE.search(val)
    ):
        return True
    return False


def flatten(obj, pre, acc):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and not k.startswith("@"):
                flatten(v, pre + "." + k if pre else k, acc)
    elif isinstance(obj, list):
        for v in obj:
            flatten(v, pre, acc)
    elif isinstance(obj, str):
        acc.append((pre, obj))


def strings_pairs(path):
    text = read(path)
    low = path.lower()
    pairs = []
    if low.endswith(".strings"):
        text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
        lit = Q2 + r"((?:[^" + Q2 + BS + BS + r"]|" + BS + BS + r".)*)" + Q2
        for k, v in re.findall(lit + r"\s*=\s*" + lit + r"\s*;", text):
            pairs.append((k, v))
    elif low.endswith(".xml"):
        pat = (
            r"<string\s+name\s*=\s*"
            + Q2
            + r"([^"
            + Q2
            + r"]*)"
            + Q2
            + r"[^>]*>(.*?)</string>"
        )
        for k, v in re.findall(pat, text, re.S):
            pairs.append((k, re.sub(r"<[^>]*>|<!\[CDATA\[|\]\]>", " ", v)))
    else:
        try:
            data = json.loads(text)
        except ValueError:
            return pairs
        if (
            low.endswith(".xcstrings")
            and isinstance(data, dict)
            and isinstance(data.get("strings"), dict)
        ):
            for k, entry in data["strings"].items():
                pairs.append((k, k))
                acc = []
                flatten(entry, "", acc)
                pairs.extend((k, v) for p, v in acc if p.endswith("value"))
        else:
            flatten(data, "", pairs)
    return pairs


def main():
    mode = sys.argv[1]
    src, strs = [], []
    cur = src
    for line in sys.stdin.read().split(NL):
        if line == "--strings--":
            cur = strs
            continue
        if line:
            cur.append(line)
    if mode == "trigger":
        for p in src:
            ext = "." + p.lower().rsplit(".", 1)[-1]
            if ext in (".html", ".htm"):
                continue
            code, _ = scan(read(p), ext)
            m = TRIGGER_RE.search(code)
            if m:
                print(p + ":" + str(code.count(NL, 0, m.start()) + 1))
                return 0
        return 1
    for p in src:
        if source_hit(p):
            return 0
    for p in strs:
        for k, v in strings_pairs(p):
            if value_counts(k, v):
                return 0
    return 1


sys.exit(main())
TERMSPY
terms_inputs() {  # source files, then a marker, then the strings files the app ships
  grep -E "$SRC_EXT_RE|[.]html?$" "$FILELIST"
  printf '%s\n' '--strings--'
  find_app 12 \( -name '*.strings' -o -name '*.xcstrings' -o -name '*.arb' -o -name 'strings.xml' -o -name '*.json' \) -type f \
    | grep -E '[.](strings|xcstrings|arb)$|/res/values[^/]*/strings[.]xml$|/(locales?|i18n|l10n|lang|langs|languages|translations|messages)/([^/]+/)?[^/]+[.]json$|/[a-z][a-z]([-_][A-Za-z]+)?[.]json$'
  return 0  # no strings file is not a failure under pipefail
}
# Prints the file and line of a subscription call in code, never in a comment or a string. Silent without python3.
subscription_hit() {
  [ -s "$FILELIST" ] && command -v python3 >/dev/null 2>&1 || return 1
  local h
  h="$(grep -E "$SRC_EXT_RE" "$FILELIST" | python3 -I -c "$TERMS_PY" trigger 2>/dev/null | head -n 1)"
  [ -n "$h" ] || return 1
  printf '%s' "${h#"${DIR%/}"/}"
}
RC_UI_IMPORT_RE='import[[:space:]]+RevenueCatUI|@import[[:space:]]+RevenueCatUI|react-native-purchases-ui|purchases_ui_flutter|@revenuecat/purchases-capacitor-ui'
# A paywall member on any name, for a file that reaches RevenueCatUI through an aliased barrel import.
RC_INDIRECT_RE='(^|[^A-Za-z0-9_])(presentPaywall|presentPaywallIfNeeded|Paywall|PaywallFooterContainerView|OriginalTemplatePaywallFooterContainerView|PaywallView|PaywallFooterView|OriginalTemplatePaywallFooterView)([^A-Za-z0-9_]|$)'
RC_PAYWALL_RE='(^|[^A-Za-z0-9_])(PaywallView|PaywallViewController|PaywallFooterView|PaywallFooterViewController|RCPaywallViewController|RCPaywallFooterViewController|presentPaywall|presentPaywallIfNeeded|paywallFooter|originalTemplatePaywallFooter)([^A-Za-z0-9_]|$)|RevenueCatUI[.]Paywall([^A-Za-z0-9_]|$)|<Paywall([[:space:]/>]|$)'
# A RevenueCatUI paywall shows the dashboard terms links if its file, an @_exported module, a JS barrel one level away
# (.js .jsx .ts .tsx, or a strictly read .mjs .mts, issue #2434) or a Dart part's library imports RevenueCatUI.
IFS= read -r -d '' RC_INDIRECT_PY <<'RCPY' || :
import json
import os
import re
import stat
import sys

# argv[1] the scan's file list. stdin the paywall files with no RevenueCat UI import of their own.
# Prints 1 when one of them reaches RevenueCatUI one level away. Anything not understood gives no clearance.
JS_UI = {
    "react-native-purchases-ui": "default",
    "@revenuecat/purchases-capacitor-ui": "RevenueCatUI",
}
JS_MEMBERS = {
    "presentPaywall",
    "presentPaywallIfNeeded",
    "Paywall",
    "PaywallFooterContainerView",
    "OriginalTemplatePaywallFooterContainerView",
}
DART_UI = "package:purchases_ui_flutter/"
DART_OBJ_MEMBERS = {"presentPaywall", "presentPaywallIfNeeded"}
DART_WIDGETS = {"PaywallView", "PaywallFooterView", "OriginalTemplatePaywallFooterView"}
DART_KW = {"return", "await", "new", "const", "else", "case", "yield", "throw", "in", "is", "as", "show", "hide", "import", "export", "part", "of", "if", "while", "for", "switch", "assert", "final", "var", "late"}
JS_EXT = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")
STMT_START = {"import", "export", "const", "let", "var", "function", "class", "async", "if", "for", "while", "return", "type", "interface", "enum", "declare"}
JS_SRC_EXT = [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"]
PLATFORM_PRE = [".ios", ".native", ""]
MAX = 2_000_000
# Marks a file the lexer could not read cleanly. Such a file never clears the finding.
BAD = ("bad", None, False)
ID = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
NUM = re.compile(r"[0-9][0-9A-Za-z_.]*")
RE_AFTER_P = set("(,=:[!&|?{};+-*%<>~^/")
# A TypeScript generic arrow in a .tsx file, <T,> or <T extends X>, is not a JSX element.
TS_GENERIC = re.compile(r"<(?:[ \t\r\n]|/\*(?:[^*]|\*(?!/))*\*/)*[A-Za-z_$][A-Za-z0-9_$]*(?:[ \t\r\n]|/\*(?:[^*]|\*(?!/))*\*/)*(,|=[^=>]|extends[^A-Za-z0-9_$])|<(?:[ \t\r\n]|/\*(?:[^*]|\*(?!/))*\*/)*const\s")
RE_AFTER_KW = {
    "default",
    "continue",
    "break",
    "debugger",
    "return",
    "typeof",
    "instanceof",
    "in",
    "of",
    "new",
    "delete",
    "void",
    "throw",
    "case",
    "do",
    "else",
    "yield",
    "await",
}


def read(p):
    try:
        with open(p, "rb") as fh:
            b = fh.read(MAX + 1)
    except OSError:
        return None
    return None if len(b) > MAX else b.decode("utf-8", "replace")


JS_ESC = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v"}
LINE_END = ("\r\n", "\n", "\r", "\u2028", "\u2029")
# JS allows any number of leading zeros in \u{...}, so \u{0000052} is R.
HEX_ESC = re.compile(r"x([0-9A-Fa-f]{2})|u([0-9A-Fa-f]{4})|u\{0*([0-9A-Fa-f]{1,6})\}")


def js_unescape(raw):
    # The value JS gives a string body, or None for an escape it rejects.
    out, j, n = [], 0, len(raw)
    while j < n:
        if raw[j] != "\\":
            out.append(raw[j])
            j += 1
            continue
        cont = next((t for t in LINE_END if raw.startswith(t, j + 1)), None)
        m = HEX_ESC.match(raw, j + 1)
        nxt = raw[j + 1 : j + 2]
        if cont:
            j += 1 + len(cont)
        elif m:
            cp = int(next(g for g in m.groups() if g), 16)
            if cp > 0x10FFFF:
                return None
            out.append(chr(cp))
            j = m.end()
        elif not nxt or nxt in "xu" or (nxt.isdigit() and not (nxt == "0" and not raw[j + 2 : j + 3].isdigit())):
            return None
        else:
            out.append("\0" if nxt == "0" else JS_ESC.get(nxt, nxt))
            j += 2
    return "".join(out)


def skip_quote(s, i, q):
    # Main's value, which drops each escape, and the decoded value when there was an escape.
    n = len(s)
    j, buf = i + 1, []
    while j < n and s[j] != q:
        if s[j] == "\\":
            j += 2
            continue
        buf.append(s[j])
        j += 1
    raw = s[i + 1 : min(j, n)]
    return j + 1, "".join(buf), (js_unescape(raw) if "\\" in raw else None)


def skip_template(s, i, jsx=False):
    # s[i] is a backtick. Returns the index after its closing backtick.
    n, j = len(s), i + 1
    while j < n:
        if s[j] == "\\":
            j += 2
        elif s[j] == "`":
            return j + 1
        elif s.startswith("${", j):
            # The interpolation is code: lex it with the full lexer, which stops at its closing brace.
            r = js_tokens(s, jsx, j + 2, True)
            if not isinstance(r, int):
                return n + 1
            j = r
        else:
            j += 1
    return n + 1


def jsx_start(toks):
    # A < that opens a JSX element: where an expression can begin.
    p = toks[-1] if toks else None
    if p is None or (p[0] == "id" and p[1] in ("return", "yield", "await", "default", "case", "else")):
        return True
    if p[0] != "p":
        return False
    if p[1] == ">":
        return len(toks) > 1 and toks[-2][:2] == ("p", "=")
    return p[1] in "(,=:[!&|?{};+-*%~^"


def js_tokens(s, jsx=False, i0=0, interp=False):
    # interp: lex from i0 to the unmatched } that closes a template interpolation, and return its end.
    toks, i, n, nl = [], i0, len(s), True
    parens, ctrl = [], set()
    # JSX stack: ["tag", braces, closing], ["kids"] (text, skipped) or ["expr", braces].
    jx, depth = [], 0
    while i < n:
        if jx and jx[-1][0] == "kids":
            j = i
            while j < n and s[j] not in "<{":
                j += 1
            nl = nl or "\n" in s[i:j]
            i = j
            if i >= n:
                break
            start, nl = nl, False
            if s[i] == "{":
                jx.append(["expr", 0])
                toks.append(("p", "{", start))
                depth += 1
                i += 1
            elif s.startswith("</", i):
                jx.append(["tag", 0, True])
                toks += [("p", "<", start, "jsx"), ("p", "/", False)]
                i += 2
            else:
                jx.append(["tag", 0, False])
                toks.append(("p", "<", start, "jsx"))
                i += 1
            continue
        c = s[i]
        if c == "\n":
            nl = True
            i += 1
            continue
        if c in " \t\r\f\v":
            i += 1
            continue
        if s.startswith("//", i):
            j = s.find("\n", i)
            i = n if j < 0 else j
            continue
        if s.startswith("/*", i):
            j = s.find("*/", i + 2)
            if j < 0:
                return toks + [BAD]
            nl = nl or "\n" in s[i:j]
            i = j + 2
            continue
        start = nl
        nl = False
        if c in "'\"":
            if jx and jx[-1][0] == "tag" and jx[-1][1] == 0:
                j = s.find(c, i + 1)
                i, v, dec = (n + 1, "", None) if j < 0 else (j + 1, s[i + 1 : j], None)
            else:
                i, v, dec = skip_quote(s, i, c)
                if "\n" in v:
                    return toks + [BAD]
            if i > n:
                return toks + [BAD]
            toks.append(("str", v, start) if dec is None else ("str", v, start, ("dec", dec)))
            continue
        if c == "`":
            toks.append(("tpl", None, start))
            i = skip_template(s, i, jsx)
            if i > n:
                return toks + [BAD]
            continue
        intag = bool(jx) and jx[-1][0] == "tag" and jx[-1][1] == 0
        if intag and c == "<":
            d2, j = 0, i
            while j < n:
                d2 += 1 if s[j] == "<" else -1 if s[j] == ">" else 0
                j += 1
                if d2 == 0:
                    break
            if d2:
                return toks + [BAD]
            i = j
            continue
        if c == "/" and intag:
            toks.append(("p", "/", start))
            i += 1
            continue
        if c == "/":
            p = toks[-1] if toks else None
            postfix = (
                len(toks) > 2
                and p[0] == "p"
                and p[1] in "+-"
                and toks[-2][:2] == p[:2]
                and len(p) > 3
                and (toks[-3][0] in ("id", "num") or toks[-3][:2] in (("p", ")"), ("p", "]")))
            )
            nonnull = (
                len(toks) > 1
                and p[:2] == ("p", "!")
                and not p[2]
                and (toks[-2][0] in ("id", "num") or toks[-2][:2] in (("p", ")"), ("p", "]")))
                and not (toks[-2][0] == "id" and toks[-2][1] in RE_AFTER_KW)
                and len(toks) - 2 not in ctrl
            )
            if not postfix and not nonnull and (
                p is None
                or (p[0] == "p" and p[1] in RE_AFTER_P)
                or (p[0] == "id" and p[1] in RE_AFTER_KW and not (len(toks) > 1 and toks[-2][:2] == ("p", ".")))
                or (p[0] == "id" and not p[2] and len(toks) > 1 and toks[-2][:2] in (("id", "break"), ("id", "continue")))
                or (p == ("p", ")", p[2]) and len(toks) - 1 in ctrl)
            ):
                j, cls = i + 1, False
                while j < n and s[j] != "\n":
                    if s[j] == "\\":
                        j += 2
                        continue
                    if s[j] == "[":
                        cls = True
                    elif s[j] == "]":
                        cls = False
                    elif s[j] == "/" and not cls:
                        break
                    j += 1
                if j >= n or s[j] != "/":
                    return toks + [BAD]
                i = j + 1
                while i < n and s[i].isalpha():
                    i += 1
                toks.append(("re", None, start))
                continue
        m = ID.match(s, i)
        if m:
            toks.append(("id", m.group(), start))
            i = m.end()
            continue
        m = NUM.match(s, i)
        if m:
            toks.append(("num", m.group(), start))
            i = m.end()
            continue
        if jx and jx[-1][0] in ("tag", "expr") and c in "{}":
            top = jx[-1]
            if c == "{":
                top[1] += 1
            elif top[1] > 0:
                top[1] -= 1
            elif top[0] == "expr":
                jx.pop()
        elif intag and c == ">":
            selfclose = bool(toks) and toks[-1][:2] == ("p", "/")
            top = jx.pop()
            if top[2]:
                if jx and jx[-1][0] == "kids":
                    jx.pop()
            elif not selfclose:
                jx.append(["kids"])
        elif jsx and c == "<" and not intag and i + 1 < n and (s[i + 1].isalpha() or s[i + 1] in "_$>") and jsx_start(toks) and not TS_GENERIC.match(s, i):
            jx.append(["tag", 0, False])
            toks.append(("p", "<", start, "jsx"))
            i += 1
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth < 0 and interp and c == "}":
                return i + 1
            if depth < 0:
                return toks + [BAD]
        if c == "(":
            ctl = bool(toks) and toks[-1][0] == "id" and toks[-1][1] in ("if", "while", "for", "with") and not member_dot(toks, len(toks) - 1)
            ctl = ctl or (len(toks) > 1 and toks[-1][:2] == ("id", "await") and toks[-2][:2] == ("id", "for"))
            parens.append(ctl)
        elif c == ")" and parens and parens.pop():
            ctrl.add(len(toks))
        if c == "\\" or s.startswith("<!--", i) or (c == "(" and toks and toks[-1][:2] == ("id", "with") and not (len(toks) > 1 and toks[-2][:2] == ("p", "."))):
            return toks + [BAD]
        if c in "+-" and i and s[i - 1] == c:
            toks.append(("p", c, start, "adj"))
        else:
            toks.append(("p", c, start))
        i += 1
    return toks + [BAD] if jx or depth else toks


def is_(t, kind, val=None):
    return t is not None and t[0] == kind and (val is None or t[1] == val)


def at(toks, k):
    return toks[k] if 0 <= k < len(toks) else None


def stmt_start(toks, k):
    if k == 0 or toks[k][2]:
        return True
    p = toks[k - 1]
    return p[0] == "p" and p[1] in (";", "}")


def name_list(toks, k):
    # After "{": (imported, local, is_type) items up to "}". Returns (items, index after "}") or (None, k).
    items = []
    while True:
        t = at(toks, k)
        if t is None:
            return None, k
        if is_(t, "p", "}"):
            return items, k + 1
        typ = False
        if (
            is_(t, "id", "type")
            and at(toks, k + 1)
            and at(toks, k + 1)[0] in ("id", "str")
            and not is_(at(toks, k + 1), "id", "as")
        ):
            typ = True
            k += 1
            t = at(toks, k)
        if t is None or t[0] not in ("id", "str"):
            return None, k
        orig = t[1]
        loc = orig
        k += 1
        if (
            is_(at(toks, k), "id", "as")
            and at(toks, k + 1)
            and at(toks, k + 1)[0] in ("id", "str")
        ):
            loc = at(toks, k + 1)[1]
            k += 2
        items.append((orig, loc, typ))
        if is_(at(toks, k), "p", ","):
            k += 1


def parse_imports(toks):
    # Returns [(spec, kind, imported, local, (start, end))]. kind is default, named, ns.
    out = []
    own_require = any(
        is_(t, "id", "require")
        and (not is_(at(toks, k + 1), "p", "(") or k and (is_(toks[k - 1], "id", "function") or is_(toks[k - 1], "p", "*")))
        for k, t in enumerate(toks)
    )
    for k, t in enumerate(toks):
        if not is_(t, "id", "import") or not stmt_start(toks, k):
            continue
        j = k + 1
        if is_(at(toks, j), "p", "(") or is_(at(toks, j), "p", "."):
            continue
        if is_(at(toks, j), "id", "type") and not is_(at(toks, j + 1), "p", ","):
            nx = at(toks, j + 1)
            if nx and (
                nx[0] == "id"
                and nx[1] != "from"
                or is_(nx, "p", "{")
                or is_(nx, "p", "*")
            ):
                continue
        binds = []
        if is_(at(toks, j), "id") and at(toks, j)[1] != "from":
            name = at(toks, j)[1]
            if (
                is_(at(toks, j + 1), "p", "=")
                and is_(at(toks, j + 2), "id", "require")
                and is_(at(toks, j + 3), "p", "(")
                and is_(at(toks, j + 4), "str")
                and is_(at(toks, j + 5), "p", ")")
                and not chained(at(toks, j + 6))
                and not own_require
            ):
                out.append((at(toks, j + 4)[1], "ns", None, name, (k, j + 6)))
                continue
            binds.append(("default", "default", name))
            j += 1
            if is_(at(toks, j), "p", ","):
                j += 1
        if (
            is_(at(toks, j), "p", "*")
            and is_(at(toks, j + 1), "id", "as")
            and is_(at(toks, j + 2), "id")
        ):
            binds.append(("ns", None, at(toks, j + 2)[1]))
            j += 3
        elif is_(at(toks, j), "p", "{"):
            items, j = name_list(toks, j + 1)
            if items is None:
                continue
            binds += [("named", o, l) for o, l, typ in items if not typ]
        if is_(at(toks, j), "id", "from") and is_(at(toks, j + 1), "str"):
            for kind, imp, loc in binds:
                out.append((at(toks, j + 1)[1], kind, imp, loc, (k, j + 2)))
    for k, t in enumerate(toks):
        if not (is_(t, "id", "const") or is_(t, "id", "let") or is_(t, "id", "var")):
            continue
        j = k + 1
        if is_(at(toks, j), "id"):
            name, j = at(toks, j)[1], j + 1
            pat = None
        elif is_(at(toks, j), "p", "{"):
            pat, e = [], j + 1
            while at(toks, e) and not is_(at(toks, e), "p", "}"):
                if is_(at(toks, e), "id"):
                    o = at(toks, e)[1]
                    loc = o
                    if is_(at(toks, e + 1), "p", ":") and is_(at(toks, e + 2), "id"):
                        loc = at(toks, e + 2)[1]
                        e += 2
                    pat.append((o, loc))
                    e += 1
                elif is_(at(toks, e), "p", ","):
                    e += 1
                else:
                    pat = None
                    break
            if pat is None or not at(toks, e):
                continue
            j = e + 1
        else:
            continue
        if (
            is_(at(toks, j), "p", "=")
            and is_(at(toks, j + 1), "id", "require")
            and is_(at(toks, j + 2), "p", "(")
            and is_(at(toks, j + 3), "str")
            and is_(at(toks, j + 4), "p", ")")
            and not chained(at(toks, j + 5))
            and not own_require
        ):
            spec, rng = at(toks, j + 3)[1], (k, j + 5)
            if pat is None:
                out.append((spec, "ns", None, name, rng))
            else:
                out += [(spec, "named", o, loc, rng) for o, loc in pat]
    return out


def is_ui(t):
    return t is not None and t[0] == "str" and len(t) == 3 and t[1] in JS_UI


def stmt_end(toks, k):
    # Index after a statement ending at k, or None when another token runs on, the same line after a ; included.
    t = at(toks, k)
    if t is None:
        return k
    if is_(t, "p", ";"):
        t = at(toks, k + 1)
        return k + 1 if t is None or t[2] else None
    return k if t[2] else None


def allowlisted(toks):
    # A barrel main never follows clears only when every statement re-exports the UI package.
    binds, exported, k = set(), set(), 0
    while k < len(toks):
        t, t1 = toks[k], at(toks, k + 1)
        end = None
        if is_(t, "p", ";"):
            end = k + 1
        elif is_(t, "id", "import") and is_(t1, "p", "*"):
            if is_(at(toks, k + 2), "id", "as") and is_(at(toks, k + 3), "id") and is_(at(toks, k + 4), "id", "from") and is_ui(at(toks, k + 5)):
                binds.add(at(toks, k + 3)[1])
                end = stmt_end(toks, k + 6)
        elif is_(t, "id", "import") and is_(t1, "p", "{"):
            items, e = name_list(toks, k + 2)
            if items is not None and is_(at(toks, e), "id", "from") and is_ui(at(toks, e + 1)):
                binds |= {loc for _, loc, typ in items if not typ}
                end = stmt_end(toks, e + 2)
        elif is_(t, "id", "export") and is_(t1, "p", "*"):
            if is_(at(toks, k + 2), "id", "from") and is_ui(at(toks, k + 3)):
                end = stmt_end(toks, k + 4)
        elif is_(t, "id", "export") and is_(t1, "p", "{"):
            items, e = name_list(toks, k + 2)
            if items is not None and not any(typ for _, _, typ in items):
                names = [alias for _, alias, _ in items]
                if len(set(names)) == len(names) and not exported & set(names):
                    exported |= set(names)
                    if is_(at(toks, e), "id", "from"):
                        end = stmt_end(toks, e + 2) if is_ui(at(toks, e + 1)) else None
                    elif all(o in binds for o, _, _ in items):
                        end = stmt_end(toks, e)
        if end is None:
            return False
        k = end
    return True


def shadow_escaped(toks):
    # An exported name (after as, or the bare name) written with an escape that decodes to the UI object shadows it.
    rnp = any(t[0] == "str" and t[1] == "react-native-purchases-ui" for t in toks)
    for k, t in enumerate(toks):
        if not (is_(t, "id", "export") and stmt_start(toks, k)):
            continue
        names, groups = [], []
        if is_(at(toks, k + 1), "p", "{"):
            e, group = k + 2, []
            while at(toks, e) is not None and not is_(at(toks, e), "p", "}"):
                if is_(at(toks, e), "p", ","):
                    groups.append(group)
                    group = []
                else:
                    group.append(at(toks, e))
                e += 1
            groups.append(group)
            src = at(toks, e + 2) if is_(at(toks, e + 1), "id", "from") else None
            real = JS_UI[src[1]] if is_ui(src) else None
            for g in groups:
                # export { RevenueCatUI as "RevenueCat\u0055I" } from the UI package re-exports the real object.
                if real and len(g) == 3 and is_(g[0], "id", real) and is_(g[1], "id", "as"):
                    continue
                names.append(g[-1] if g else None)
        elif is_(at(toks, k + 1), "p", "*") and is_(at(toks, k + 2), "id", "as"):
            names = [at(toks, k + 3)]
        for x in names:
            if x is not None and x[0] == "str" and len(x) > 3:
                d = x[3][1]
                if d == "RevenueCatUI" or (d == "default" and rnp):
                    return True
    return False


def barrel_provides(toks, strict=False):
    # Exported name -> "obj" (the RevenueCatUI object) or ("ns", {name: "obj"}).
    imports, own, seen = {}, {}, {}
    if (strict and not allowlisted(toks)) or shadow_escaped(toks):
        return None
    entries = parse_imports(toks)
    for _, _, _, loc, _ in entries:
        seen[loc] = seen.get(loc, 0) + 1
    for spec, kind, imp, loc, rng in entries:
        own[loc] = rng
        if seen[loc] > 1:
            continue
        if spec in JS_UI:
            if kind == "ns":
                imports[loc] = ("ns", {JS_UI[spec]: "obj"})
            elif (kind == "default" and JS_UI[spec] == "default") or (
                kind == "named" and imp == JS_UI[spec]
            ):
                imports[loc] = "obj"
    exlist = set()
    for k, t in enumerate(toks):
        if is_(t, "id", "export") and stmt_start(toks, k):
            if is_(at(toks, k + 1), "p", "{"):
                e = k + 2
                while at(toks, e) and not is_(at(toks, e), "p", "}"):
                    exlist.add(e)
                    e += 1
            elif is_(at(toks, k + 1), "id", "default"):
                exlist.add(k + 2)

    def clean(o):
        # Bound once, and used only in its import, an export list, or as o.member.
        a, e = own.get(o, (0, 0))
        for k, t in enumerate(toks):
            if t[0] == "id" and t[1] == o and not (a <= k < e) and k not in exlist and not member_dot(toks, k):
                if not is_(at(toks, k + 1), "p", ".") or not member_use(toks, k):
                    return False
        return True

    star, explicit, provides = set(), set(), {}
    for k, t in enumerate(toks):
        if not is_(t, "id", "export") or not stmt_start(toks, k):
            continue
        j = k + 1
        if is_(at(toks, j), "id", "type") and (
            is_(at(toks, j + 1), "p", "{") or is_(at(toks, j + 1), "p", "*")
        ):
            continue
        if is_(at(toks, j), "p", "*"):
            if (
                is_(at(toks, j + 1), "id", "as")
                and at(toks, j + 2)
                and at(toks, j + 2)[0] in ("id", "str")
            ):
                nm = at(toks, j + 2)[1]
                explicit.add(nm)
                if (
                    is_(at(toks, j + 3), "id", "from")
                    and is_(at(toks, j + 4), "str")
                    and at(toks, j + 4)[1] in JS_UI
                ):
                    provides[nm] = ("ns", {JS_UI[at(toks, j + 4)[1]]: "obj"})
            elif is_(at(toks, j + 1), "id", "from") and is_(at(toks, j + 2), "str"):
                star.add(at(toks, j + 2)[1])
            continue
        if is_(at(toks, j), "p", "{"):
            items, e = name_list(toks, j + 1)
            if items is None:
                continue
            spec = (
                at(toks, e + 1)[1]
                if is_(at(toks, e), "id", "from") and is_(at(toks, e + 1), "str")
                else None
            )
            for o, alias, typ in items:
                if typ:
                    continue
                explicit.add(alias)
                if spec is not None:
                    if spec in JS_UI and o == JS_UI[spec]:
                        provides[alias] = "obj"
                elif o in imports and clean(o):
                    provides[alias] = imports[o]
            continue
        if is_(at(toks, j), "id", "default"):
            explicit.add("default")
            nx = at(toks, j + 2)
            if (
                is_(at(toks, j + 1), "id")
                and at(toks, j + 1)[1] in imports
                and clean(at(toks, j + 1)[1])
                and (nx is None or is_(nx, "p", ";") or (nx[2] and nx[0] == "id" and nx[1] not in ("in", "instanceof", "as", "satisfies", "of")))
            ):
                provides["default"] = imports[at(toks, j + 1)[1]]
            continue
        e = j
        while is_(at(toks, e), "id") and at(toks, e)[1] in (
            "declare",
            "async",
            "abstract",
            "const",
            "let",
            "var",
            "function",
            "class",
            "enum",
            "namespace",
            "module",
            "import",
        ):
            e += 1
        if is_(at(toks, e), "p", "*"):
            e += 1
        if e > j and any(at(toks, x)[1] in ("const", "let", "var") for x in range(j, e)):
            # Each declarator name, and every name in a destructuring pattern, shadows a star export.
            depth, x, head = 0, e, True
            while at(toks, x):
                t2 = at(toks, x)
                cont = is_(at(toks, x - 1), "p", ",") or is_(at(toks, x - 1), "p", "=")
                if x > e and depth == 0 and (is_(t2, "p", ";") or (t2[2] and not cont and t2[0] == "id" and t2[1] in STMT_START)):
                    break
                if head and t2[0] == "id":
                    explicit.add(t2[1])
                    head = False
                elif head and t2[0] == "p" and t2[1] in "{[":
                    d2, x = 1, x + 1
                    while at(toks, x) and d2:
                        if at(toks, x)[0] == "p" and at(toks, x)[1] in "{[":
                            d2 += 1
                        elif at(toks, x)[0] == "p" and at(toks, x)[1] in "}]":
                            d2 -= 1
                        elif at(toks, x)[0] == "id" and not is_(at(toks, x + 1), "p", ":"):
                            explicit.add(at(toks, x)[1])
                        x += 1
                    head = False
                    continue
                if t2[0] == "p" and t2[1] in "([{":
                    depth += 1
                elif t2[0] == "p" and t2[1] in ")]}":
                    depth -= 1
                elif depth == 0 and is_(t2, "p", ","):
                    head = True
                x += 1
        elif e > j and is_(at(toks, e), "id"):
            explicit.add(at(toks, e)[1])
        elif e > j and (is_(at(toks, e), "p", "{") or is_(at(toks, e), "p", "[")):
            close = "}" if at(toks, e)[1] == "{" else "]"
            e += 1
            while at(toks, e) and not is_(at(toks, e), "p", close):
                if is_(at(toks, e), "id"):
                    explicit.add(at(toks, e)[1])
                e += 1
    for spec in star:
        if spec in JS_UI and JS_UI[spec] != "default" and JS_UI[spec] not in explicit:
            provides[JS_UI[spec]] = "obj"
    return provides


def resolve_js(dirn, spec):
    # The platform variant and the plain file both, since which one ships depends on the bundler.
    if not spec.startswith("."):
        return []
    b = os.path.normpath(os.path.join(dirn, spec))
    if os.path.isfile(b):
        return [b]
    bases = [b]
    for jsx in (".js", ".jsx", ".mjs", ".cjs"):
        if b.endswith(jsx):
            bases.append(b[: -len(jsx)])
    mode = os.environ.get("RC_JS_PLATFORM", "")
    own_pkg = os.path.isfile(os.path.join(b, "package.json"))
    # Strict: a same-named folder may be what the bundler picks, so read both, and give up on one with a package.json.
    strict = os.environ.get("RC_STRICT") == "1"
    if strict and own_pkg:
        return []
    every = []
    for group in (bases, [] if own_pkg else [os.path.join(b, "index")]):
        picks = []
        for ext in JS_SRC_EXT:
            files = [x + pre + ext for x in group for pre in PLATFORM_PRE if os.path.isfile(x + pre + ext)]
            if not files:
                continue
            if mode == "rn":
                picks.append(files[0])
            elif mode == "web":
                picks += [f for f in files if not f[: -len(ext)].endswith((".ios", ".native"))]
            else:
                picks += files
        if picks and not strict:
            return picks
        every += picks
    return every


TOK_CACHE, PROV_CACHE = {}, {}


def toks_of(path):
    real = os.path.realpath(path)
    if real not in TOK_CACHE:
        src = read(path)
        t = None if src is None else js_tokens(src, path.endswith((".jsx", ".tsx", ".js", ".mjs", ".cjs")))
        TOK_CACHE[real] = None if t is None or (t and t[-1] is BAD) else t
    return TOK_CACHE[real]


def provides_of(path):
    real = os.path.realpath(path)
    if real not in PROV_CACHE:
        # Strict only when main would follow no barrel: the UI import is only in an .mjs or .mts file.
        strict = os.environ.get("RC_STRICT") == "1"
        src = read(path) if strict else ""
        # A lone CR, U+2028 or U+2029 ends a // comment the lexer reads to LF. NBSP and non-ASCII split names.
        bad = src is None or not src.isascii() or "\r" in src.replace("\r\n", "")
        t = None if bad else toks_of(path)
        prov = PROV_CACHE[real] = None if t is None else barrel_provides(t, strict)
        if prov and not strict:
            PROV_CACHE[real] = {n: v for n, v in prov.items() if v != "obj" or not star_faked(path, n)}
    return PROV_CACHE[real]


def common(provs):
    # Names every variant provides the same way.
    if not provs or any(x is None for x in provs):
        return {}
    out = {}
    for k, v in provs[0].items():
        if all(q.get(k) == v for q in provs[1:]):
            out[k] = v
    return out


def chained(t):
    # A token after require(...) that selects or calls into the module instead of binding it.
    return t is not None and t[:2] in (("p", "."), ("p", "["), ("p", "("), ("p", "?"))


def member_dot(toks, k):
    # toks[k] follows a member dot, not the third dot of a ... spread or rest.
    return is_(at(toks, k - 1), "p", ".") and not (is_(at(toks, k - 2), "p", ".") and is_(at(toks, k - 3), "p", "."))


def jsx_lt(t):
    return t is not None and len(t) > 3 and t[3] == "jsx"


def member_use(toks, k):
    # toks[k] starts name.member...; True when the path is called or is a JSX tag name.
    m = k + 1
    while is_(at(toks, m), "p", ".") and is_(at(toks, m + 1), "id"):
        m += 2
    if is_(at(toks, m), "p", "("):
        return True
    return jsx_lt(at(toks, k - 1)) or (is_(at(toks, k - 1), "p", "/") and jsx_lt(at(toks, k - 2)))


def obj_used(toks, k, k0):
    # toks[k] ends the binding path that starts at k0: a paywall member called, or opened as JSX.
    return (
        is_(at(toks, k + 1), "p", ".")
        and is_(at(toks, k + 2), "id")
        and at(toks, k + 2)[1] in JS_MEMBERS
        and (is_(at(toks, k + 3), "p", "(") or jsx_lt(at(toks, k0 - 1)))
    )


def js_covered(f):
    toks = toks_of(f)
    if toks is None:
        return False
    if os.environ.get("RC_STRICT") == "1" and any(t[0] == "str" and len(t) > 3 for t in toks):
        # A newly followed barrel is never reached through an escaped specifier, which main reads lossily.
        return False
    binds, own = {}, {}
    dirn = os.path.dirname(f)
    for spec, kind, imp, loc, rng in parse_imports(toks):
        res = resolve_js(dirn, spec)
        if not res or any(os.path.realpath(r) == os.path.realpath(f) for r in res):
            continue
        prov = common([provides_of(r) for r in res])
        if kind == "ns":
            binds[loc], own[loc] = ("ns", prov), rng
        elif imp in prov:
            binds[loc], own[loc] = prov[imp], rng
    # A bound name used other than as name.member, including in another import or require, may be a
    # parameter, a local or a value: no clearance.
    for k, t in enumerate(toks):
        if t[0] != "id" or t[1] not in binds or member_dot(toks, k):
            continue
        a, e = own[t[1]]
        if a <= k < e:
            continue
        if not is_(at(toks, k + 1), "p", ".") or not member_use(toks, k):
            binds.pop(t[1])
    if not binds:
        return False
    for k, t in enumerate(toks):
        if (
            t[0] != "id"
            or t[1] not in binds
            or member_dot(toks, k)
        ):
            continue
        v = binds[t[1]]
        if v == "obj":
            if obj_used(toks, k, k):
                return True
            continue
        m = k
        while (
            isinstance(v, tuple)
            and is_(at(toks, m + 1), "p", ".")
            and is_(at(toks, m + 2), "id")
        ):
            v = v[1].get(at(toks, m + 2)[1])
            m += 2
        if v == "obj" and obj_used(toks, m, k):
            return True
    return False


def dart_skip_interp(s, j):
    # s[j] follows "${". Returns the index after the closing brace, or len(s) + 1.
    n, depth = len(s), 1
    while j < n:
        c = s[j]
        if s.startswith("//", j):
            k = s.find("\n", j)
            j = n if k < 0 else k
        elif s.startswith("/*", j):
            j = dart_skip_comment(s, j)
        elif c in "'\"" or (c == "r" and j + 1 < n and s[j + 1] in "'\""):
            j = dart_skip_string(s, j)[0]
        else:
            depth += 1 if c == "{" else -1 if c == "}" else 0
            j += 1
            if depth == 0:
                return j
    return n + 1


def dart_skip_comment(s, j):
    n, depth, j = len(s), 1, j + 2
    while j < n and depth:
        if s.startswith("/*", j):
            depth += 1
            j += 2
        elif s.startswith("*/", j):
            depth -= 1
            j += 2
        else:
            j += 1
    return j if depth == 0 else n + 1


def dart_skip_string(s, i):
    # Returns (index after the string, its text or None when it interpolates). len(s) + 1 when unterminated.
    n = len(s)
    raw = s[i] == "r"
    q0 = i + 1 if raw else i
    q = s[q0]
    triple = s.startswith(q * 3, q0)
    j = q0 + (3 if triple else 1)
    buf, plain = [], True
    while j < n:
        if not raw and s[j] == "\\":
            j += 2
            plain = False
            continue
        if triple and s.startswith(q * 3, j):
            return j + 3, "".join(buf) if plain else None
        if not triple and s[j] == q:
            return j + 1, "".join(buf) if plain else None
        if not triple and s[j] == "\n":
            return n + 1, None
        if not raw and s.startswith("${", j):
            plain = False
            j = dart_skip_interp(s, j + 2)
            continue
        if not raw and s[j] == "$":
            plain = False
        buf.append(s[j])
        j += 1
    return n + 1, None


def dart_tokens(s):
    toks, i, n, depth = [], 0, len(s), 0
    while i < n:
        c = s[i]
        if c in " \t\r\n\f\v":
            i += 1
            continue
        if s.startswith("//", i):
            j = s.find("\n", i)
            i = n if j < 0 else j
            continue
        if s.startswith("/*", i):
            i = dart_skip_comment(s, i)
            if i > n:
                return toks + [BAD]
            continue
        if c in "'\"" or (c == "r" and i + 1 < n and s[i + 1] in "'\""):
            i, v = dart_skip_string(s, i)
            if i > n:
                return toks + [BAD]
            toks.append(("str", v))
            continue
        m = ID.match(s, i)
        if m:
            toks.append(("id", m.group()))
            i = m.end()
            continue
        m = NUM.match(s, i)
        if m:
            toks.append(("num", m.group()))
            i = m.end()
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth < 0:
                return toks + [BAD]
        toks.append(("p", c))
        i += 1
    return toks + [BAD] if depth else toks


def dart_directives(toks):
    # imports [(uri, prefix, show, hide)], parts [uri], part_of (uri or None), declared names.
    imports, parts, part_of, names = [], [], None, set()
    k, n = 0, len(toks)
    match, stack = {}, []
    for q, w in enumerate(toks):
        if w[0] == "p" and w[1] in "([{":
            stack.append(q)
        elif w[0] == "p" and w[1] in ")]}" and stack:
            match[stack.pop()] = q
    for q, r in match.items():
        # A parameter list, of a function, a closure or a catch clause, declares its names.
        if toks[q] != ("p", "(") or (q and toks[q - 1][:2] in (("id", "if"), ("id", "while"), ("id", "for"), ("id", "switch"))):
            continue
        after = toks[r + 1 : r + 3]
        if after[:1] in ([("p", "{")], [("id", "async")], [("id", "sync")], [("p", ":")]) or after == [("p", "="), ("p", ">")]:
            for x in range(q + 1, r):
                if toks[x][0] == "id" and toks[x - 1] != ("p", ".") and toks[x + 1] in (("p", ","), ("p", ")"), ("p", "="), ("p", "]"), ("p", "}"), ("p", ":")):
                    names.add(toks[x][1])
    while k < n:
        t = toks[k]
        prev = toks[k - 1] if k else None
        if t[0] == "id" and not (prev and prev == ("p", ".")):
            if (
                t[1] in ("import", "export")
                and k + 1 < n
                and toks[k + 1][0] == "str"
                and toks[k + 1][1]
            ):
                uri, j, prefix, show, hide = toks[k + 1][1], k + 2, None, None, set()
                while j < n and toks[j] != ("p", ";"):
                    w = toks[j]
                    if w == ("id", "if"):
                        uri = ""
                    if w == ("id", "as") and j + 1 < n and toks[j + 1][0] == "id":
                        prefix = toks[j + 1][1]
                        j += 2
                        continue
                    if w in (("id", "show"), ("id", "hide")):
                        names_ = set()
                        j += 1
                        while (
                            j < n
                            and toks[j][0] == "id"
                            and toks[j][1] not in ("show", "hide", "as")
                        ):
                            names_.add(toks[j][1])
                            j += 1
                            if j < n and toks[j] == ("p", ","):
                                j += 1
                        if w[1] == "show":
                            show = names_ if show is None else show & names_
                        else:
                            hide |= names_
                        continue
                    j += 1
                if t[1] == "import":
                    imports.append((uri, prefix, show, hide))
                k = j + 1
                continue
            if t[1] == "part" and k + 1 < n:
                if toks[k + 1] == ("id", "of"):
                    part_of = (
                        toks[k + 2][1] if k + 2 < n and toks[k + 2][0] == "str" else ""
                    )
                elif toks[k + 1][0] == "str" and toks[k + 1][1]:
                    parts.append(toks[k + 1][1])
            if (
                t[1] in ("class", "mixin", "enum", "typedef", "extension")
                and k + 1 < n
                and toks[k + 1][0] == "id"
            ):
                nm = (
                    toks[k + 2][1]
                    if toks[k + 1][1] == "type" and k + 2 < n and toks[k + 2][0] == "id"
                    else toks[k + 1][1]
                )
                names.add(nm)
                if t[1] == "enum":
                    # Each enum value is a constant in scope inside the enum.
                    q = k + 1
                    while q < n and toks[q] != ("p", "{"):
                        q += 1
                    if q in match:
                        r, x = match[q], q + 1
                        while x < r and toks[x] != ("p", ";"):
                            if toks[x][0] == "id" and toks[x - 1] in (("p", "{"), ("p", ",")):
                                names.add(toks[x][1])
                            x = match[x] + 1 if x in match else x + 1
            nxt = toks[k + 1] if k + 1 < n else None
            g = k + 1
            if nxt is not None and nxt[0] == "id" and k + 2 < n and toks[k + 2] == ("p", "("):
                g = k + 2
            if t[1] in ("final", "var") and g < n and toks[g][0] == "p" and toks[g][1] in "([{" and g in match:
                for w in toks[g + 1 : match[g]]:
                    if w[0] == "id":
                        names.add(w[1])
            q = k + 1
            if nxt == ("p", "<"):
                d2 = 0
                while q < n:
                    w = toks[q]
                    if not (w[0] == "id" or w in (("p", "<"), ("p", ">"), ("p", ","), ("p", "."), ("p", "?"))):
                        break
                    d2 += 1 if w == ("p", "<") else -1 if w == ("p", ">") else 0
                    q += 1
                    if d2 == 0:
                        break
            if q < n and toks[q] == ("p", "(") and q in match and t[1] not in DART_KW:
                after = toks[match[q] + 1 : match[q] + 3]
                if after[:1] in ([("p", "{")], [("id", "async")], [("id", "sync")], [("p", ":")]) or after == [("p", "="), ("p", ">")]:
                    names.add(t[1])
            typed = prev is not None and (prev in (("p", ">"), ("p", "?"), ("p", ")")) or (prev[0] == "id" and prev[1] not in DART_KW))
            nn = toks[k + 2] if k + 2 < n else None
            arrow = prev == ("p", ">") and k > 1 and toks[k - 2] == ("p", "=")
            if nxt in (("p", "("), ("p", "="), ("p", "{")) and not arrow and prev is not None and (
                prev in (("id", "get"), ("id", "set"), ("p", ">")) or (prev[0] == "id" and prev[1] not in DART_KW)
            ):
                names.add(t[1])
            if nxt == ("p", "=") and nn not in (("p", "="), ("p", ">")):
                names.add(t[1])
            elif prev == ("p", ",") and nxt == ("p", ";"):
                names.add(t[1])
            elif nxt in (("p", ";"), ("p", ","), ("p", ")"), ("p", "}"), ("p", "]"), ("id", "in")) and (typed or prev in (("id", "final"), ("id", "var"), ("id", "const"), ("id", "late"))):
                names.add(t[1])
        k += 1
    return imports, parts, part_of, names


def dart_used(toks, prefix, allowed):
    for k, t in enumerate(toks):
        if t[0] != "id":
            continue
        if prefix is not None:
            if (
                t[1] != prefix
                or toks[k - 1 : k] == [("p", ".")]
                or not (is_(at(toks, k + 1), "p", ".") and is_(at(toks, k + 2), "id"))
            ):
                continue
            k, t = k + 2, toks[k + 2]
        elif toks[k - 1 : k] == [("p", ".")]:
            continue
        if t[1] not in allowed:
            continue
        if t[1] == "RevenueCatUI":
            if (
                is_(at(toks, k + 1), "p", ".")
                and is_(at(toks, k + 2), "id")
                and at(toks, k + 2)[1] in DART_OBJ_MEMBERS
                and is_(at(toks, k + 3), "p", "(")
            ):
                return True
        elif is_(at(toks, k + 1), "p", "("):
            return True
    return False


DART_CACHE, LIB_CACHE = {}, {}


def dart_path(base, uri):
    # The file a part or part of URI names, relative to the file base.
    if not uri.startswith("package:"):
        return os.path.join(os.path.dirname(base), uri)
    name, _, rest = uri[len("package:") :].partition("/")
    d = os.path.dirname(os.path.abspath(base))
    while True:
        spec = os.path.join(d, "pubspec.yaml")
        if os.path.isfile(spec):
            src = read(spec) or ""
            m = re.search(r"(?m)^name:[ \t]*['\"]?([A-Za-z0-9_]+)", src)
            return os.path.join(d, "lib", rest) if m and m.group(1) == name else ""
        up = os.path.dirname(d)
        if up == d:
            return ""
        d = up


def dart_info(p):
    # Directives of one Dart file, read and tokenized once per run. None when unreadable.
    if p not in DART_CACHE:
        src = read(p)
        t = None if src is None else dart_tokens(src)
        DART_CACHE[p] = None if t is None or (t and t[-1] is BAD) else dart_directives(t)
    return DART_CACHE[p]


def dart_libs(dart_files):
    # Part real path -> [(library, imports, shadow)], built once per run.
    key = tuple(dart_files)
    if key not in LIB_CACHE:
        index = {}
        for lib in dart_files:
            info = dart_info(lib)
            if info is None or not info[1]:
                continue
            imports, parts, _, lnames = info
            part_paths = [x for x in (dart_path(lib, q) for q in parts) if x]
            # Every part shares the library scope, so a name any of them declares shadows the import.
            shadow = set(lnames)
            unknown = False
            for pp in part_paths:
                pi = dart_info(pp) if os.path.isfile(pp) else None
                if pi is not None:
                    shadow |= pi[3]
                elif os.path.isfile(pp):
                    unknown = True
            if unknown:
                continue
            for pp in part_paths:
                index.setdefault(os.path.realpath(pp), []).append((lib, imports, shadow))
        LIB_CACHE[key] = index
    return LIB_CACHE[key]


def dart_covered(f, dart_files):
    s = read(f)
    if s is None:
        return False
    ftoks = dart_tokens(s)
    if ftoks and ftoks[-1] is BAD:
        return False
    part_of = dart_directives(ftoks)[2]
    if part_of is None:
        return False
    real = os.path.realpath(f)
    for lib, imports, shadow in dart_libs(dart_files).get(real, []):
        if os.path.realpath(lib) == real:
            continue
        if (
            part_of
            and os.path.splitext(part_of)[1] == ".dart"
            and os.path.realpath(dart_path(f, part_of) or f)
            != os.path.realpath(lib)
        ):
            continue
        for uri, prefix, show, hide in imports:
            if not uri.startswith(DART_UI):
                continue
            allowed = ({"RevenueCatUI"} | DART_WIDGETS) - hide
            if show is not None:
                allowed &= show
            if prefix is None:
                allowed -= shadow
            elif prefix in shadow:
                continue
            if allowed and dart_used(ftoks, prefix, allowed):
                return True
    return False


OCC_NAMES = {"RevenueCatUI"} | JS_MEMBERS
OCC_RISKY = re.compile(
    r"\beval\s*\(|\bnew\s+Function\b|\bFunction\s*\(|\bPlugins\s*\[|\bReflect\s*\.|\bObject\s*\.\s*assign\b"
    r"|defineProperty|setPrototypeOf|__proto__|\bnew\s+Proxy\b"
    # The Function constructor reached as x.constructor.constructor, with dots, ?. or bracketed names.
    r"|constructor['\"`]?\s*\]?\s*(?:\?\s*\.\s*(?:\[\s*['\"`])?|\.|\[\s*['\"`])\s*constructor\b"
)
# Files that may reach the UI object: they name it, its package, a relative path, or load a module at run time.
RAW_TRIGGER = re.compile(
    r"RevenueCatUI|presentPaywall|react-native-purchases-ui|@revenuecat/purchases-capacitor-ui"
    r"|['\"`]\.{1,2}/|\b(?:import|require)\s*\("
)
# Characters that end a comment or join words differently for JS than for a plain text reader.
RAW_ODD = re.compile("[" + chr(0xFEFF) + chr(0xA0) + chr(0x2028) + chr(0x2029) + "]|\r(?!\n)|" + chr(92) + chr(92) + "u")
ID_CH = "A-Za-z0-9_$"
RAW_WORD = re.compile("[" + ID_CH + "]+")
RAW_IMPORT = re.compile(
    r"^[ \t]*import[ \t]+((?:type[ \t]+)?["
    + ID_CH
    + r"\s{},*]*?)[ \t]*\bfrom[ \t]*(['\"])([^'\"\n]*)\2"
    r"|^[ \t]*import[ \t]*(['\"])([^'\"\n]*)\4",
    re.M,
)
RAW_EXPORT_FROM = re.compile(
    r"^[ \t]*export[ \t]+(?:type[ \t]+)?(?:\*(?:[ \t]+as[ \t]+["
    + ID_CH
    + r"]+)?|\{["
    + ID_CH
    + r"\s,]*\})[ \t]*from[ \t]*(['\"])[^'\"\n]*\1",
    re.M,
)
RAW_DYNAMIC = re.compile(r"\b(?:import|require)\s*\(\s*(?:(['\"])([^'\"\n]*)\1)?")
# Any static specifier, however the statement is laid out. One outside a statement read above keeps the finding.
RAW_FROM = re.compile(r"\b(?:from|import)\s*(['\"])([^'\"\n]*)\1")
MEMBER_CALL = re.compile(
    r"\.(" + "|".join(sorted(JS_MEMBERS, key=len, reverse=True)) + r")[ \t]*\("
)


# Set by main in strict mode. Declared packages, and the names a specifier may use to reach a barrel.
RAW_DEPS, RAW_BARRELS = set(), set()


def raw_local_spec(spec):
    # A path alias (tsconfig paths or baseUrl, package.json imports, a bundler alias) may reach a barrel,
    # so only a declared package that does not name a barrel is read as a package.
    if spec is None or spec.startswith((".", "/")) or spec in JS_UI:
        return True
    if spec.startswith("node:"):
        return False
    parts = spec.split("/")
    pkg = "/".join(parts[:2]) if spec.startswith("@") else parts[0]
    last = re.sub(r"\.(?:mjs|mts|js|jsx|ts|tsx)$", "", parts[-1])
    return pkg not in RAW_DEPS or last in RAW_BARRELS or parts[-1] in RAW_BARRELS


def raw_deps(paths):
    # Packages declared by any package.json outside a node_modules folder. One that cannot be read adds none.
    out = set()
    for x in paths:
        if os.path.basename(x) != "package.json" or "node_modules" in x.split(os.sep):
            continue
        try:
            data = json.loads(read_reg(x) or b"")
        except (OSError, ValueError, RecursionError):
            continue
        for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
            if isinstance(data, dict) and isinstance(data.get(key), dict):
                out |= set(data[key])
    return out


def raw_word(s, i, j):
    # The whole ASCII identifier run around s[i:j].
    while i > 0 and re.match("[" + ID_CH + "]", s[i - 1]):
        i -= 1
    while j < len(s) and re.match("[" + ID_CH + "]", s[j]):
        j += 1
    return i, j


def raw_direct_call(s, i, j):
    # s[i:j] is a whole name: <identifier>.<member>( or the identifier RevenueCatUI before .<member>(.
    w = s[i:j]
    if (
        w in JS_MEMBERS
        and i >= 2
        and s[i - 1] == "."
        and re.match("[" + ID_CH + "]", s[i - 2])
    ):
        return re.match(r"[ \t]*\(", s[j:]) is not None
    return w == "RevenueCatUI" and MEMBER_CALL.match(s, j) is not None


def raw_next(s, j):
    # The next non-space character after j, or "".
    m = re.compile(r"\s*").match(s, j)
    return s[m.end() : m.end() + 1]


def raw_binding_ok(s, i, j):
    # An imported name may only be called, used as a JSX tag, or called as B.x( or B.x.y(.
    if i and s[i - 1] == ".":
        return True
    if s[max(0, i - 2) : i] == "</" or (i and s[i - 1] == "<"):
        return True
    if re.match(r"[ \t]*\(", s[j:]):
        return True
    m = re.compile(r"(?:\.[" + ID_CH + r"]+){1,2}[ \t]*\(").match(s, j)
    return m is not None


def raw_text_bad(s):
    # Raw text, no lexing, so a gap in reading JS syntax can only keep the finding.
    if OCC_RISKY.search(s):
        return True
    local_from = [m for m in RAW_FROM.finditer(s) if raw_local_spec(m.group(2))]
    if not RAW_TRIGGER.search(s) and not local_from:
        return False
    if RAW_ODD.search(s):
        return True
    spans, binds = [], set()
    for m in RAW_IMPORT.finditer(s):
        spans.append(m.span())
        spec = m.group(3) if m.group(3) is not None else m.group(5)
        if m.group(1) is not None and raw_local_spec(spec):
            for part in re.split(r"[{},]", m.group(1)):
                ids = [
                    x
                    for x in re.findall("[" + ID_CH + "]+", part)
                    if x not in ("type", "as", "from")
                ]
                if ids:
                    binds.add(ids[-1])
    spans += [m.span() for m in RAW_EXPORT_FROM.finditer(s)]

    def inside(i):
        return any(a <= i < b for a, b in spans)

    for m in RAW_DYNAMIC.finditer(s):
        if not inside(m.start()) and raw_local_spec(m.group(2)):
            return True
    if any(not inside(m.start()) for m in local_from):
        return True
    for name in OCC_NAMES:
        for m in re.finditer(re.escape(name), s):
            i, j = raw_word(s, m.start(), m.end())
            if not inside(i) and not raw_direct_call(s, i, j):
                return True
    # One pass over every whole identifier, not one regex per bound name.
    for m in RAW_WORD.finditer(s) if binds else ():
        if m.group() in binds and not inside(m.start()) and not raw_binding_ok(s, m.start(), m.end()):
            return True
    return False


BIN_TRIGGERS = [b"RevenueCatUI", b"presentPaywall", b"./", b"import(", b"require(", b"\\u"] + [x.encode() for x in JS_UI]
# Every literal that OCC_RISKY, RAW_TRIGGER or BIN_TRIGGERS needs. A file holding none of them is never bad.
OCC_QUICK = BIN_TRIGGERS + [
    b"eval", b"Function", b"constructor", b"Plugins", b"Reflect", b"Object", b"defineProperty", b"setPrototypeOf", b"__proto__", b"Proxy",
    b"import", b"require",
]
# The strict scan reads every file, so a tree past this budget keeps the finding instead of being read.
STRICT_MAX_FILES, STRICT_MAX_BYTES = 20000, 40_000_000


def read_reg(path, cap=STRICT_MAX_BYTES):
    # A regular file's bytes up to cap, else None. O_NONBLOCK so a FIFO never blocks the open.
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        fh, fd = os.fdopen(fd, "rb"), None
        with fh:
            data = fh.read(cap + 1)
    finally:
        if fd is not None:
            os.close(fd)
    return None if len(data) > cap else data


def strict_budget_ok(paths):
    # Every path is a regular file, or a link to one, and the tree fits the budget.
    if len(paths) > STRICT_MAX_FILES:
        return False
    total = 0
    for x in paths:
        try:
            st = os.stat(x)
        except OSError:
            return False
        total += st.st_size
        if not stat.S_ISREG(st.st_mode) or total > STRICT_MAX_BYTES:
            return False
    return True


def barrel_names(paths):
    # Names a binary file could use to reach a barrel: each .mjs or .mts file naming a UI package, and its folder for an index.
    out = set()
    for x in paths:
        if not x.endswith((".mjs", ".mts")):
            continue
        try:
            data = read_reg(x)
        except OSError:
            continue
        if data is not None and any(u.encode() in data for u in JS_UI):
            base = os.path.basename(x)
            out |= {base.encode(), base.rsplit(".", 1)[0].encode()}
            if base.startswith("index."):
                out.add(os.path.basename(os.path.dirname(x)).encode())
    return out


def occ_file_bad(path, names=frozenset()):
    # A file that may rewrite the UI object. An unreadable file counts, and so does a binary one naming a trigger.
    try:
        data = read_reg(path)
        if data is None:
            return True
        if not any(t in data for t in OCC_QUICK) and not any(n and n in data for n in names):
            return False
        try:
            s = None if b"\0" in data else data.decode("utf-8")
        except UnicodeDecodeError:
            s = None
        if s is None:
            return any(t in data for t in BIN_TRIGGERS) or any(n and n in data for n in names)
        if s.isascii() and "\r" not in s.replace("\r\n", "") and path.endswith(JS_EXT):
            toks = toks_of(path)
            if toks is not None and allowlisted(toks):
                return False
        return raw_text_bad(s)
    except (OSError, RecursionError, MemoryError):
        return True


def all_js():
    # Every scanned file, NUL separated on fd 3. A missing list counts as a rewrite.
    try:
        with os.fdopen(3, "rb") as fh:
            return [x.decode("utf-8", "surrogateescape") for x in fh.read().split(b"\0") if x]
    except OSError:
        return None


# Issue #2510. Proof that a followed barrel hands out a fake paywall. Anything not understood is no proof.
MOCK_IDS = {"jest", "vi", "vitest", "sinon", "jasmine"}
# Packages that never hand out a RevenueCat object. Any other package may wrap it, so it ends the proof.
INERT_PKGS = {
    "react",
    "react-dom",
    "react-native",
    "vue",
    "svelte",
    "rxjs",
    "@capacitor/core",
    "@angular/core",
    "@ionic/react",
    "@ionic/vue",
    "@ionic/angular",
}
VALUE_KW = ("const", "let", "var", "function", "class", "enum")
PROOF_MAX_BYTES, PROOF_LEX_BYTES, PROOF_DEPTH = 60_000_000, 10_000_000, 60
# Names that can hand out the native module without its package. A file that uses one is never proven to be a fake.
DOUBT_IDS = {"registerPlugin", "Plugins", "NativeModules", "TurboModuleRegistry", "requireNativeModule", "requireNativeComponent", "globalThis", "window", "global", "self", "nativePromise", "nativeCallback", "eval"}
# No file has a write of this shape in almost every app, and then nothing is lexed.
WRITE_HINT = re.compile(rb"(?:Paywall|IfNeeded|ContainerView|[]])\s*=(?![=>])|[.]\s*assign\b")
NOSHIP = re.compile(os.environ.get("RC_NOSHIP") or "(?!)")
OTHER_PLATFORM = re.compile(r"[.](web|android|windows|macos)[.][cm]?[jt]sx?$")
TS_CACHE = {}


def text_of(t):
    return t[3][1] if len(t) > 3 else t[1]


def json_config(path):
    # A tsconfig allows comments and trailing commas. The JS lexer drops the first, this drops the second.
    src = read(path)
    toks = None if src is None else js_tokens(src.lstrip(chr(0xFEFF)))
    if (
        not toks
        or toks[-1] is BAD
        or any(t[0] not in ("p", "str", "id", "num") for t in toks)
    ):
        return {}
    out = []
    for k, t in enumerate(toks):
        if (
            is_(t, "p", ",")
            and at(toks, k + 1) is not None
            and at(toks, k + 1)[:2] in (("p", "}"), ("p", "]"))
        ):
            continue
        out.append(json.dumps(text_of(t)) if t[0] == "str" else t[1])
    try:
        data = json.loads("".join(out))
    except (ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def ts_paths(dirn):
    # (base folder, paths) of the nearest tsconfig.json or jsconfig.json, with the configs it extends or references.
    if dirn in TS_CACHE:
        return TS_CACHE[dirn]
    out, d = (None, {}), os.path.abspath(dirn)
    for _ in range(12):
        cfg = next(
            (
                c
                for c in (
                    os.path.join(d, "tsconfig.json"),
                    os.path.join(d, "jsconfig.json"),
                )
                if os.path.isfile(c)
            ),
            None,
        )
        if cfg:
            queue, seen = [cfg], set()
            while queue and len(seen) < 10:
                cfg = queue.pop(0)
                if cfg in seen:
                    continue
                seen.add(cfg)
                data = json_config(cfg)
                opts = data.get("compilerOptions")
                opts = opts if isinstance(opts, dict) else {}
                base, paths = opts.get("baseUrl"), opts.get("paths")
                if isinstance(paths, dict) or isinstance(base, str):
                    out = (
                        os.path.join(os.path.dirname(cfg), base if isinstance(base, str) else "."),
                        dict(paths) if isinstance(paths, dict) else {},
                    )
                    if isinstance(base, str):
                        out[1].setdefault("*", ["*"])
                    break
                ext, refs = data.get("extends"), data.get("references")
                more = ext[::-1] if isinstance(ext, list) else [ext]
                more += [r.get("path") for r in refs if isinstance(r, dict)] if isinstance(refs, list) else []
                for m in more:
                    if isinstance(m, str) and m.startswith("."):
                        m = os.path.join(os.path.dirname(cfg), m)
                        queue.append(os.path.join(m, "tsconfig.json") if os.path.isdir(m) else m if m.endswith(".json") else m + ".json")
            break
        up = os.path.dirname(d)
        if up == d:
            break
        d = up
    TS_CACHE[dirn] = out
    return out


def resolve_any(dirn, spec):
    # A relative path, or a path alias from the nearest tsconfig. Empty when neither names a file.
    if spec.startswith("."):
        return resolve_js(dirn, spec)
    base, paths = ts_paths(dirn)
    for pat, targets in paths.items():
        pre, star, post = pat.partition("*")
        if not (
            spec == pat
            or star
            and spec.startswith(pre)
            and spec.endswith(post)
            and len(spec) >= len(pre) + len(post)
        ):
            continue
        mid = spec[len(pre) : len(spec) - len(post)] if star else ""
        for t in targets if isinstance(targets, list) else []:
            hit = (
                resolve_js(base, "./" + t.replace("*", mid))
                if isinstance(t, str)
                else []
            )
            if hit:
                return hit
    return []


def specs_of(toks):
    # Every module a file loads. None stands for a load whose name is not a plain string.
    out = []
    for k, t in enumerate(toks):
        nx = at(toks, k + 1)
        if t[0] == "id" and t[1] in ("from", "import") and is_(nx, "str"):
            out.append(text_of(nx))
        elif (
            t[0] == "id"
            and t[1] in ("require", "import")
            and is_(nx, "p", "(")
            and not member_dot(toks, k)
        ):
            arg = at(toks, k + 2)
            out.append(text_of(arg) if is_(arg, "str") else None)
    return out


def shipped(path):
    # Tests, stories, mocks, scripts and files for another platform never run in the iOS app.
    rel = os.path.relpath(path, os.environ.get("RC_ROOT") or "/")
    return runtime_file(path) and not NOSHIP.search(rel) and not OTHER_PLATFORM.search(rel)


def runtime_file(path):
    return path.endswith(JS_EXT) and not re.search(r"[.]d[.][cm]?ts$", path)


def may_reach_ui(path, seen, skip=(), stateless=False):
    # skip holds imports that do not count, stateless makes kept state in any loaded file count as doubt.
    # True unless the file and everything it loads are known not to touch the RevenueCat UI package.
    real = os.path.realpath(path)
    if real in seen:
        return False
    seen.add(real)
    toks = toks_of(path) if len(seen) < 60 else None
    if toks is None or any(t[0] == "id" and (t[1] in DOUBT_IDS or t[1] == "require" and member_dot(toks, k)) for k, t in enumerate(toks)):
        return True
    if stateless and keeps_state(toks):
        return True
    if any(t[0] == "str" and "revenuecat" in (text_of(t) or "").lower() and text_of(t) not in skip for t in toks):
        return True
    for spec in specs_of(toks):
        if spec in skip:
            continue
        if spec is None or spec in JS_UI:
            return True
        hits = resolve_any(os.path.dirname(path), spec)
        if not hits and spec not in INERT_PKGS:
            return True
        if any(may_reach_ui(h, seen, (), stateless) for h in hits if runtime_file(h)):
            return True
    return False


def value_names(toks):
    # Names a const, let, var, function, class or enum of this file declares. A declare statement makes none.
    out = set()
    for k, t in enumerate(toks):
        if (
            t[0] == "id"
            and t[1] in VALUE_KW
            and not member_dot(toks, k)
            and is_(at(toks, k + 1), "id")
            and not is_(at(toks, k - 1), "id", "declare")
        ):
            out.add(at(toks, k + 1)[1])
    return out


def export_of(toks, name):
    # How a file exports name as a value: ("own",), ("from", spec, original) or None. Then its star specifiers.
    found, stars, values = None, [], value_names(toks)
    imports = {
        loc: (spec, imp if kind != "ns" else None)
        for spec, kind, imp, loc, _ in parse_imports(toks)
    }
    for k, t in enumerate(toks):
        if not is_(t, "id", "export") or not stmt_start(toks, k):
            continue
        a, b = at(toks, k + 1), at(toks, k + 2)
        if is_(a, "p", "*") and is_(b, "id", "from") and is_(at(toks, k + 3), "str"):
            stars.append(text_of(at(toks, k + 3)))
        elif is_(a, "p", "{"):
            items, e = name_list(toks, k + 2)
            src = at(toks, e + 1) if is_(at(toks, e), "id", "from") else None
            for orig, alias, typ in items or []:
                if typ or alias != name:
                    continue
                if src is not None:
                    found = ("from", text_of(src), orig) if is_(src, "str") else None
                elif orig in imports:
                    found = ("from",) + imports[orig] if imports[orig][1] else None
                elif orig in values:
                    found = ("own",)
        elif is_(a, "id", "default"):
            if name == "default" and not (
                is_(b, "id", "interface") or is_(b, "id", "type")
            ):
                imp = imports.get(b[1]) if is_(b, "id") else None
                found = (("from",) + imp if imp[1] else None) if imp else ("own",)
        elif is_(a, "id"):
            j = k + 1
            while (
                is_(at(toks, j), "id")
                and at(toks, j)[1] in ("async", "abstract") + VALUE_KW
            ):
                j += 1
            if j > k + 1 and is_(at(toks, j), "p", "*"):
                j += 1
            if j > k + 1 and is_(at(toks, j), "id", name):
                found = ("own",)
    return found, stars


def is_write(toks, k):
    # toks[k] is the = of an assignment, not part of ==, ===, => or a comparison.
    return is_(at(toks, k), "p", "=") and (at(toks, k + 1) or ("",))[:2] not in (("p", "="), ("p", ">"))


def keeps_state(toks):
    # let, var or a member write. The real object can be put in later by another file.
    return any(
        is_(t, "id", "let") or is_(t, "id", "var") or t[0] in ("id", "p") and is_write(toks, k + 1) and (is_(t, "p", "]") or member_dot(toks, k))
        for k, t in enumerate(toks)
    )


def exports_fake(path, name, seen):
    # The file hands out its own value under this name, and nothing it loads can be the real object.
    real = os.path.realpath(path)
    if real in seen or len(seen) > 20 or not shipped(path):
        return False
    seen.add(real)
    toks = toks_of(path)
    if toks is None:
        return False
    found, stars = export_of(toks, name)
    dirn = os.path.dirname(path)
    if found == ("own",):
        return not may_reach_ui(path, set(), (), True)
    if found:
        hits = resolve_any(dirn, found[1])
        return bool(hits) and all(exports_fake(h, found[2], seen) for h in hits)
    for spec in stars:
        hits = resolve_any(dirn, spec)
        if hits and all(exports_fake(h, name, seen) for h in hits):
            return True
    return False


def star_faked(path, name):
    # A star export beside the UI package's star export that brings its own value of the same name.
    found, stars = export_of(toks_of(path) or [], name)
    if found is not None or not any(JS_UI.get(s) == name for s in stars):
        return False
    for spec in stars:
        hits = [] if spec in JS_UI else resolve_any(os.path.dirname(path), spec)
        if hits and all(exports_fake(h, name, set()) for h in hits):
            return True
    return False


def pairs(toks):
    out, stack = {}, []
    for k, t in enumerate(toks):
        if t[0] == "p" and t[1] in "([{":
            stack.append(k)
        elif t[0] == "p" and t[1] in ")]}" and stack:
            out[stack.pop()] = k
    return out


def bound_elsewhere(toks, match):
    # Names bound by a declaration, a parameter list, a catch clause or a pattern. A name bound twice is not followed.
    out = {}

    def add(x):
        out[x] = out.get(x, 0) + 1

    for k, t in enumerate(toks):
        nx = at(toks, k + 1)
        if t[0] == "id" and t[1] in VALUE_KW and not member_dot(toks, k):
            if is_(nx, "id"):
                add(nx[1])
            elif nx is not None and k + 1 in match:
                for x in toks[k + 2 : match[k + 1]]:
                    if x[0] == "id":
                        add(x[1])
        elif t[0] == "id" and is_(nx, "p", "=") and is_(at(toks, k + 2), "p", ">"):
            add(t[1])
        elif is_(t, "p", "(") and k in match:
            after, before = at(toks, match[k] + 1), at(toks, k - 1)
            arrow = is_(after, "p", "=") and is_(at(toks, match[k] + 2), "p", ">")
            head = is_(before, "id") and before[1] in ("if", "while", "for", "switch")
            if (
                arrow
                or not head
                and after is not None
                and after[:2] in (("p", "{"), ("p", ":"))
            ):
                for x in range(k + 1, match[k]):
                    if toks[x][0] == "id" and not member_dot(toks, x):
                        add(toks[x][1])
    return out


def key_text(toks, a, b):
    # The text of a computed key made only of string literals joined by +.
    out = []
    for n, t in enumerate(toks[a:b]):
        if n % 2 == 0 and t[0] == "str":
            out.append(text_of(t))
        elif not (n % 2 and is_(t, "p", "+")):
            return None
    return "".join(out) if out and (b - a) % 2 else None


def object_keys(toks, a, b, match):
    # Top level keys of the object literal between a and b. None when a spread hides some.
    keys, k, head = set(), a, True
    while k < b:
        t = toks[k]
        if (
            head
            and t[0] in ("id", "str")
            and not (is_(t, "id", "async") and is_(at(toks, k + 1), "id"))
        ):
            keys.add((text_of(t), k))
            head = False
        elif head and is_(t, "p", "."):
            return None
        elif is_(t, "p", ","):
            head = True
        k = match[k] + 1 if k in match else k + 1
    return keys


def depths(toks):
    # How many brackets each token sits in.
    out, d = [], 0
    for t in toks:
        d -= t[0] == "p" and t[1] in ")]}"
        out.append(d)
        d += t[0] == "p" and t[1] in "([{"
    return out


def certain(toks, match, depth, k):
    # The statement at k runs whenever the file loads: top level, under no condition.
    p, t = at(toks, k - 1) if k else None, toks[k]
    if depth[k]:
        return False
    if p is None or is_(p, "p", ";") or is_(p, "p", "}"):
        return True
    if not t[2] or is_(t, "p", "(") or is_(p, "id", "else") or is_(p, "id", "do"):
        return False
    if is_(p, "p", ")"):
        q = next((a for a, b in match.items() if b == k - 1), 0)
        return not (is_(at(toks, q - 1), "id") and at(toks, q - 1)[1] in ("if", "while", "for", "with", "await"))
    return p[0] in ("id", "str", "num") or is_(p, "p", "]")


def ui_scan(path):
    # How a file uses the real object: (members it surely replaces, members it shows, True when it may keep the
    # original or is not understood).
    toks = toks_of(path)
    if not toks:
        return set(), set(), True
    dirn, binds, own, given, extra = os.path.dirname(path), {}, set(), set(), set()
    for spec, kind, imp, loc, rng in parse_imports(toks):
        if spec in JS_UI:
            prov = {JS_UI[spec]: "obj"}
        else:
            res = resolve_any(dirn, spec)
            prov = common([provides_of(r) for r in res]) if res else {}
        v = ("ns", prov) if kind == "ns" else prov.get(imp)
        if v == "obj" or v and any(x == "obj" for x in v[1].values()):
            binds[loc] = v
            given.add(spec)
            own.update(range(rng[0], rng[1]))
        elif spec not in JS_UI:
            extra.add(spec)
    if not binds:
        opaque = any(s in JS_UI for s in specs_of(toks)) and any(t[0] == "id" and t[1] in JS_MEMBERS for t in toks)
        return set(), set(), opaque
    # A barrel that also hands out another name may hand out the original with it.
    given -= extra
    match, depth = pairs(toks), depths(toks)
    if max(depth) > PROOF_DEPTH:
        return set(), set(), True
    again = bound_elsewhere(toks, match)
    if any(n in again for n in binds):
        return set(), set(), True
    # A list of names in export { ... }, or export default UI, reads nothing.
    for k, t in enumerate(toks):
        if is_(t, "id", "export") and stmt_start(toks, k):
            if k + 1 in match:
                own.update(range(k, match[k + 1] + 1))
            elif is_(at(toks, k + 1), "id", "default") and (at(toks, k + 3) is None or toks[k + 3][2] or is_(toks[k + 3], "p", ";")):
                own.add(k + 2)

    def after_cast(e, end):
        # e, or end when toks[e] starts "as Type" that runs up to end.
        return end if is_(at(toks, e), "id") and at(toks, e)[1] in ("as", "satisfies") else e

    def obj_end(k):
        # The index after a path to the object that starts at k: UI, ns.UI, (UI), (UI as any) or UI!.
        t = at(toks, k)
        if is_(t, "p", "(") and k in match:
            e = obj_end(k + 1)
            return match[k] + 1 if e is not None and after_cast(e, match[k]) == match[k] else None
        if t is None or t[0] != "id" or t[1] not in binds or member_dot(toks, k):
            return None
        v, m = binds[t[1]], k + 1
        while isinstance(v, tuple) and is_(at(toks, m), "p", ".") and is_(at(toks, m + 1), "id"):
            v = v[1].get(at(toks, m + 1)[1])
            m += 2
        if v != "obj":
            return None
        return m + 1 if is_(at(toks, m), "p", "!") and not is_(at(toks, m + 1), "p", "=") else m

    def value_end(e):
        # The value ends at e, or after an "as Type". An operator on the next line continues it.
        if is_(at(toks, e), "id", "as"):
            while at(toks, e) is not None and not toks[e][2] and not is_(toks[e], "p", ";"):
                e += 1
        t = at(toks, e)
        return t is None or is_(t, "p", ";") or is_(t, "p", ",") or t[2] and not (t[0] == "p" and t[1] in "&|?.+-*/%<>=([")

    def is_function(j, names=True):
        # A function literal, or the name of one this file declares or imports.
        if is_(at(toks, j), "id", "async") and not at(toks, j + 1)[2]:
            j += 1
        t, nx = at(toks, j), at(toks, j + 1)
        if is_(t, "id", "function"):
            q = j + 1
            while at(toks, q) is not None and not is_(toks[q], "p", "("):
                q += 1
            q = match.get(q, len(toks)) + 1
            e = match.get(q, q) + 1
            return not is_(at(toks, q), "p", "{") or value_end(e) or is_(at(toks, e), "p", "}")
        if is_(t, "id") and is_(nx, "p", "=") and is_(at(toks, j + 2), "p", ">"):
            return True
        if is_(t, "p", "(") and j in match:
            m = match[j] + 1
            return is_(at(toks, m), "p", ":") or is_(at(toks, m), "p", "=") and is_(at(toks, m + 1), "p", ">")
        if not names or t is None or t[0] != "id" or not (value_end(j + 1) or is_(nx, "p", "}")):
            return False
        if t[1] in imported:
            return True
        for k, w in enumerate(toks):
            if is_(at(toks, k + 1), "id", t[1]) and again.get(t[1]) == 1 and not depth[k]:
                if is_(w, "id", "function") or is_(w, "id", "const") and is_write(toks, k + 2) and is_function(k + 3, False):
                    return True
        return False

    imported = {loc for spec, _, _, loc, _ in parse_imports(toks) if loc not in binds}
    # const r = UI. The alias is followed like the object.
    for _ in range(3):
        for k, t in enumerate(toks):
            if t[0] == "id" and t[1] in ("const", "let", "var") and is_(at(toks, k + 1), "id"):
                j = k + 2
                if is_(at(toks, j), "p", ":"):
                    while at(toks, j) is not None and not is_(at(toks, j), "p", "=") and not toks[j][2]:
                        j += 1
                name = at(toks, k + 1)[1]
                e = obj_end(j + 1) if is_(at(toks, j), "p", "=") else None
                if e is not None and value_end(e) and again.get(name) == 1 and not is_(at(toks, k - 1) if k else None, "id", "export"):
                    binds[name] = "obj"
                    own.update(range(k, e))
    writes, shown, spent = set(), set(), set(own)
    k = 0
    while k < len(toks):
        prev, t = at(toks, k - 1) if k else None, toks[k]
        if is_(t, "id", "Object") and [x[1] for x in toks[k + 1 : k + 4]] == [".", "assign", "("] and k + 3 in match:
            e = obj_end(k + 4)
            if is_(at(toks, e or 0), "id", "as") and is_(at(toks, e + 1), "id"):
                e += 2
            if e is not None and is_(at(toks, e), "p", ",") and is_(at(toks, e + 1), "p", "{") and e + 1 in match:
                keys = object_keys(toks, e + 2, match[e + 1], match)
                if keys is None:
                    return set(), set(), True
                for n, i in keys:
                    colon = is_(at(toks, i + 1), "p", ":")
                    if n in JS_MEMBERS and certain(toks, match, depth, k) and (is_(at(toks, i + 1), "p", "(") or is_function(i + 2 if colon else i)):
                        writes.add(n)
                spent.update(range(k, e + 1))
                spent.update(i for _, i in keys)
                k = e + 1
                continue
        in_type = (
            prev is not None
            and not t[2]
            and (is_(prev, "p", ":") or is_(prev, "p", ".") or prev[0] == "id" and prev[1] not in ("else", "await", "return", "void"))
        )
        e = None if k in own or in_type else obj_end(k)
        if e is None:
            k += 1
            continue
        name, m = None, e
        if is_(at(toks, e), "p", ".") and is_(at(toks, e + 1), "id"):
            name, m = at(toks, e + 1)[1], e + 2
        elif is_(at(toks, e), "p", "[") and e in match:
            name, m = key_text(toks, e + 1, match[e]), match[e] + 1
        if name is not None and is_write(toks, m):
            if name in JS_MEMBERS and certain(toks, match, depth, k) and is_function(m + 1):
                writes.add(name)
            spent.update(range(k, m + 1))
            k = m + 1
            continue
        if name in JS_MEMBERS and (is_(at(toks, m), "p", "(") or jsx_lt(prev) or is_(prev, "p", "/") and jsx_lt(at(toks, k - 2))):
            shown.add(name)
            spent.update(range(k, m))
        elif name is not None and name not in JS_MEMBERS:
            # Another member of the object, such as a listener call, says nothing about the paywall.
            spent.update(range(k, m))
        k = max(m, k + 1)
    if writes and (any(t[0] == "id" and t[1] in MOCK_IDS for t in toks) or may_reach_ui(path, set(), given)):
        return set(), shown, True
    if writes & shown:
        # Shown and replaced in one file. Which one runs first is not known.
        return set(), shown, True
    # The object read anywhere else, or a replaced member named again, may be the original inside a wrapper.
    for k, t in enumerate(toks):
        if k not in spent and t[0] == "id" and t[1] in binds and not member_dot(toks, k):
            return set(), shown, True
        if writes and k not in spent and t[0] in ("id", "str") and text_of(t) in writes:
            return set(), shown, True
    return writes, shown, False


def builds_code(path):
    # x.constructor.constructor(...) is the Function constructor. It counts when the code it builds names the paywall.
    toks = toks_of(path) or []
    dirn, holds = os.path.dirname(path), False
    for spec, kind, imp, _, _ in parse_imports(toks):
        prov = (
            {JS_UI[spec]: "obj"}
            if spec in JS_UI
            else common([provides_of(r) for r in resolve_any(dirn, spec)])
        )
        holds = holds or bool(prov) and (kind == "ns" or imp in prov)
    if not holds:
        return False
    match, depth = pairs(toks), depths(toks)
    if max(depth) > PROOF_DEPTH:
        return False

    def step(k):
        # The index after ?. or . and the name constructor, or ["constructor"].
        if is_(at(toks, k), "p", "?") and is_(at(toks, k + 1), "p", "."):
            k += 1
            if is_(at(toks, k + 1), "p", "["):
                k += 1
        if is_(at(toks, k), "p", ".") and is_(at(toks, k + 1), "id", "constructor"):
            return k + 2
        if (
            is_(at(toks, k), "p", "[")
            and k in match
            and key_text(toks, k + 1, match[k]) == "constructor"
        ):
            return match[k] + 1
        return None

    for k in range(1, len(toks)):
        a = step(k)
        b = step(a) if a is not None else None
        if b is not None:
            if is_(at(toks, b), "p", "?") and is_(at(toks, b + 1), "p", "."):
                b += 2
            if is_(at(toks, b), "p", "(") and b in match:
                text = "".join(text_of(t) or "" for t in toks[b + 1 : match[b]] if t[0] == "str")
                j = k
                while j and not toks[j][2] and not (toks[j - 1][0] == "p" and toks[j - 1][1] in ";}"):
                    j -= 1
                if re.search("(?i)paywall|revenuecat", text) and not depth[k] and certain(toks, match, depth, j) and not any(
                    w[0] == "id" and w[1] in ("if", "for", "while", "switch", "with") or w[0] == "p" and (w[1] in "&|" or w[1] == "?" and not is_(toks[x], "p", "."))
                    for x, w in enumerate(toks[j:k], j + 1)
                ):
                    return True
    return False


def static_specs(toks):
    # Modules a file names in a top level import or export ... from. import(), require() and "import type" are left out.
    out, depth = [], depths(toks)
    for k, t in enumerate(toks):
        if (
            depth[k]
            or t[0] != "id"
            or t[1] not in ("import", "export")
            or not stmt_start(toks, k)
            or is_(at(toks, k + 1), "id", "type")
        ):
            continue
        j = k + 1
        while (
            at(toks, j) is not None
            and not is_(toks[j], "str")
            and not is_(toks[j], "p", ";")
            and not is_(toks[j], "p", "(")
        ):
            if (
                j > k + 1
                and toks[j][2]
                and toks[j][0] == "id"
                and toks[j][1] in STMT_START
                and not depth[j]
            ):
                break
            j += 1
        if is_(at(toks, j), "str") and (j == k + 1 or is_(toks[j - 1], "id", "from")):
            out.append(text_of(toks[j]))
    return out


def static_loads(f, toks):
    # Files that f surely loads at start. An import that only brings a type is dropped by the compiler.
    out, d = set(), os.path.dirname(f)
    names = {}
    for spec, kind, imp, _, _ in parse_imports(toks):
        names.setdefault(spec, []).append(imp if kind != "ns" else None)
    bare = {text_of(toks[k + 1]) for k, t in enumerate(toks) if is_(t, "id", "import") and is_(at(toks, k + 1), "str")}
    for spec in static_specs(toks):
        h = {os.path.realpath(x) for x in resolve_any(d, spec)} if spec else set()
        if len(h) != 1:
            continue
        g = h.pop()
        if spec in bare or any(n is None or n == "default" or export_of(toks_of(g) or [], n)[0] or export_of(toks_of(g) or [], n)[1] for n in names.get(spec, [])):
            out.add(g)
    return out


def loaded_together(files, writers, showers):
    # True when every entry that may load a shower surely loads every writer. An entry is a file no other file loads.
    listed = {os.path.realpath(f) for f in files if shipped(f)}
    sure, may, todo, total = {}, {}, list(listed), 0
    while todo:
        f = todo.pop()
        if f in sure:
            continue
        total += os.path.getsize(f)
        toks = toks_of(f)
        if total > PROOF_LEX_BYTES or toks is None:
            return False
        if f not in listed and any(t[0] in ("id", "str") and ("Paywall" in (text_of(t) or "") or "RevenueCatUI" in (text_of(t) or "") or text_of(t) in JS_UI) for t in toks):
            return False
        sure[f] = static_loads(f, toks)
        may[f] = {os.path.realpath(x) for spec in specs_of(toks) if spec for x in resolve_any(os.path.dirname(f), spec) if runtime_file(x)}
        todo += may[f]

    def closure(f, graph):
        seen, queue = {f}, [f]
        while queue:
            new = graph.get(queue.pop(), set()) - seen
            seen |= new
            queue += new
        return seen

    writers, showers = ({os.path.realpath(x) for x in g} for g in (writers, showers))
    loaded, found = set().union(*may.values()), False
    for f in set(may) - loaded:
        if closure(f, may) & showers:
            if not writers <= closure(f, sure):
                return False
            found = True
    return found


def unread_use():
    # The scan list leaves files with these endings out. One that names the paywall may keep the original.
    for base, dirs, names in os.walk(os.environ.get("RC_ROOT") or "/nonexistent"):
        dirs[:] = [d for d in dirs if d not in ("node_modules", "Pods", ".git")]
        for n in names:
            if n.endswith(
                (".vue", ".svelte", ".astro", ".mjs", ".cjs", ".mts", ".cts")
            ):
                data = read_reg(os.path.join(base, n), MAX)
                if data is None or re.search(
                    b"RevenueCatUI|Paywall|purchases-ui|purchases-capacitor-ui", data
                ):
                    return True
    return False


def paywall_replaced(files):
    # True when every paywall member the app shows is replaced by a file it loads, and no file read here keeps the original.
    # Code built at run time that names the paywall counts for all members.
    named, builders, total, lexed, hint = [], [], 0, 0, False
    try:
        for f in files:
            if not shipped(f):
                continue
            total += os.path.getsize(f)
            data = read_reg(f, MAX)
            if data is None:
                return False
            if total > PROOF_MAX_BYTES:
                return False
            uses = (
                b"Paywall" in data
                or b"RevenueCatUI" in data
                or any(p.encode() in data for p in JS_UI)
            )
            code = data.count(b"constructor") > 1
            hint = hint or code or WRITE_HINT.search(data) is not None
            if (uses or code) and (b"import" in data or b"require" in data):
                lexed += len(data)
                if uses:
                    named.append(f)
                if code:
                    builders.append(f)
        if not hint or lexed > PROOF_LEX_BYTES:
            return False
        written, shown, writers, showers, kept = set(), set(), set(), set(), False
        for f in named:
            w, s, k = ui_scan(f)
            written |= w
            shown |= s
            kept = kept or k
            if w:
                writers.add(f)
            if s:
                showers.add(f)
        built = {f for f in builders if builds_code(f)}
        if not shown or not built and (kept or not shown <= written):
            return False
        return loaded_together(files, built or writers, showers) and not unread_use()
    except Exception:
        return False


def gate(paths):
    for p in paths:
        toks = toks_of(p) or []
        for k, t in enumerate(toks):
            if (is_(t, "id", "from") or is_(t, "id", "import")) and is_ui(at(toks, k + 1)):
                return 1
    return 0


def main():
    if sys.argv[1:2] == ["--gate"]:
        print(gate([x for x in sys.stdin.read().split("\0") if x]))
        return 0
    replaced = sys.argv[1:2] == ["--replaced"]
    try:
        with open(sys.argv[2 if replaced else 1], encoding="utf-8", errors="replace") as fh:
            files = [x.rstrip("\n") for x in fh if x.strip()]
    except OSError:
        return 0
    if replaced:
        print(int(paywall_replaced(files)))
        return 0
    dart_files = [x for x in files if x.endswith(".dart")]
    strict = os.environ.get("RC_STRICT") == "1"
    # A newly followed barrel clears only when no scanned file names the UI object outside an import or a direct call.
    if strict:
        paths = all_js()
        if paths is None or not strict_budget_ok(paths):
            return 0
        names = barrel_names(paths)
        RAW_DEPS.update(raw_deps(paths))
        RAW_BARRELS.update(n.decode("utf-8", "replace") for n in names)
        if any(occ_file_bad(x, names) for x in paths):
            return 0
    for f in (x.rstrip("\n") for x in sys.stdin):
        if not f:
            continue
        try:
            hit = (
                js_covered(f)
                if f.endswith(JS_EXT)
                else dart_covered(f, dart_files)
                if f.endswith(".dart")
                else False
            )
        except Exception:
            hit = False
        if hit:
            if strict or not paywall_replaced(files):
                print("1")
            return 0
    return 0


sys.exit(main())
RCPY
# .mjs and .mts are outside the source list. One counts only when its code really imports or re-exports
# the UI package, read by the same lexer as the barrel, so a comment or a string never counts.
rc_find_js() {
  find "$DIR" -mindepth 1 \
    \( -type d \( -name node_modules -o -name Pods -o -name .git -o -name build -o \( -name dist -not -path '*/src/dist' \) \
      -o -name DerivedData -o -name vendor -o -name .dart_tool -o -name Carthage \
      -o -name '*Tests' -o -name androidTest -o -name __tests__ -o -name test -o -name tests \
      -o -name integration_test -o -name .venv -o -name venv -o -name site-packages -o -name .pub-cache \
      "${OUTPUT_PRUNE[@]}" \
      ${NESTED_PRUNE[@]+"${NESTED_PRUNE[@]}"} \) -prune \) \
    -o -type f \( "$@" \) -print0 2>/dev/null
}
rc_ui_import_seen() {
  impl_has "$RC_UI_IMPORT_RE" && return 0
  command -v python3 >/dev/null 2>&1 || return 1
  [ "$(rc_find_js -name '*.mjs' -o -name '*.mts' | python3 -I -c "$RC_INDIRECT_PY" --gate 2>/dev/null)" = 1 ]
}
# React Native picks a .ios file over the plain one, a Capacitor web bundle never does.
rc_js_platform() {
  if [ "${IS_RN:-0}" = 1 ] && [ "${IS_IONIC:-0}" != 1 ]; then echo rn; elif [ "${IS_IONIC:-0}" = 1 ] && [ "${IS_RN:-0}" != 1 ]; then echo web; fi
}
# True when a script file is proven to replace the paywall that the app shows (issue #2510).
# The two grep passes leave python out when no file that names a paywall has a write of that shape.
rc_replaced() {
  command -v python3 >/dev/null 2>&1 || return 1
  [ -n "$(grep -E '[.][cm]?[jt]sx?$' "$FILELIST" | tr '\n' '\0' | xargs -0 grep -lE 'Paywall|constructor' /dev/null 2>/dev/null | tr '\n' '\0' \
    | xargs -0 grep -lE '(Paywall|PaywallIfNeeded|ContainerView|[]])[[:space:]]*=([^=>]|$)|[.][[:space:]]*assign|constructor.{1,20}constructor' /dev/null 2>/dev/null)" ] || return 1
  [ "$(RC_JS_PLATFORM="$(rc_js_platform)" RC_ROOT="$DIR" RC_NOSHIP="$JS_NOSHIP_RE" python3 -I -c "$RC_INDIRECT_PY" --replaced "$FILELIST" 2>/dev/null)" = 1 ]
}
revenuecat_paywall_present() {
  { impl_has "$RC_PAYWALL_RE" || impl_has "$RC_INDIRECT_RE"; } && rc_ui_import_seen || return 1
  impl_has "$RC_PAYWALL_RE" && impl_has '@_exported[[:space:]]+import[[:space:]]+RevenueCatUI([^A-Za-z0-9_]|$)' && return 0
  local f s cands="" fake=""
  while IFS= read -r f; do
    s="$(LC_ALL=C awk -v tc=1 "$STRIP_AWK" "$f" 2>/dev/null)" || s="$(cat "$f" 2>/dev/null)"
    if grep -Eq -e "$RC_PAYWALL_RE" <<< "$s"; then
      if grep -Eq -e "$RC_UI_IMPORT_RE" <<< "$s"; then
        # A native or Dart file is never replaced by a script file.
        case "$f" in *.[jt]s|*.[jt]sx) ;; *) return 0 ;; esac
        if [ -z "$fake" ]; then if rc_replaced; then fake=1; else fake=0; fi; fi
        [ "$fake" = 1 ] || return 0
        continue
      fi
    else
      grep -Eq -e "$RC_INDIRECT_RE" <<< "$s" || continue
    fi
    cands="$cands$f
"
  # One grep pass first. Stripping comments never adds a match, so a file with no raw match is skipped as before.
  done < <(grep -E "$SRC_EXT_RE" "$FILELIST" | tr '\n' '\0' | xargs -0 grep -lE -e "$RC_PAYWALL_RE" -e "$RC_INDIRECT_RE" /dev/null 2>/dev/null)
  # Without python3 nothing one level away counts, so the finding reports as before.
  [ -n "$cands" ] && command -v python3 >/dev/null 2>&1 || return 1
  local plat; plat="$(rc_js_platform)"
  local strict=0
  impl_has "$RC_UI_IMPORT_RE" || strict=1
  # A newly followed barrel is checked against every file and link outside the root node_modules, Pods, .git and
  # the tool output folders, on fd 3. Trailing slashes come off the root first, or $DIR/ would miss node_modules.
  local root="$DIR" e
  while [ "${root%/}" != "$root" ] && [ -n "${root%/}" ]; do root="${root%/}"; done
  e="$(printf '%s' "$root" | sed 's/[][*?\\]/\\&/g')"; [ "$root" = / ] && e=""
  [ "$(printf '%s' "$cands" | RC_STRICT="$strict" RC_JS_PLATFORM="$plat" RC_ROOT="$DIR" RC_NOSHIP="$JS_NOSHIP_RE" python3 -I -c "$RC_INDIRECT_PY" "$FILELIST" 2>/dev/null \
    3< <(find "$root" -mindepth 1 \( -type d \( -path "$e/node_modules" -o -name Pods -o -name .git "${OUTPUT_PRUNE[@]}" \) -prune \) \
      -o \( -type f -o -type l \) -print0 2>/dev/null))" = 1 ]
}
terms_link_present() {
  # SubscriptionStoreView shows the policy links Apple configures, unless storeButton hides them.
  if impl_has 'SubscriptionStoreView' && ! impl_has 'storeButton\([[:space:]]*\.hidden[[:space:]]*,[[:space:]]*for:[^)]*\.policies'; then return 0; fi
  revenuecat_paywall_present && return 0
  command -v python3 >/dev/null 2>&1 || return 0
  terms_inputs 2>/dev/null | python3 -I -c "$TERMS_PY" terms 2>/dev/null
}

# ----- the scan of one tree (issue #612). Runs once per app root, or once on the project root -----
detect_frameworks() {  # sets the IS_<framework> flags for the tree under DIR
IS_FLUTTER=0; IS_RN=0; IS_IONIC=0
find_app 12 -name 'pubspec.yaml' | grep . >/dev/null && IS_FLUTTER=1
# Scan EVERY package.json within depth (not just the first), so a monorepo root's tooling
# package.json never shadows a real apps/mobile/package.json deeper in the tree.
while IFS= read -r pkg; do
  grep -qE '"react-native"|"expo"' "$pkg" 2>/dev/null && IS_RN=1
  grep -qE '"@capacitor/core"|"@capacitor/ios"|"@capacitor/android"|"@ionic/(angular|react|vue)"|"cordova-android"|"cordova-ios"' "$pkg" 2>/dev/null && IS_IONIC=1
done < <(find_app 12 -name 'package.json' | grep -vE '/(node_modules|ios/Pods)/')
find_app 12 -name 'capacitor.config.*' | grep . >/dev/null && IS_IONIC=1
# config.xml alone is ambiguous (Maven/NuGet/tooling also use that filename), so require the
# Cordova widget marker before it counts as a signal.
while IFS= read -r cfg; do
  grep -qE '<widget|xmlns:cdv' "$cfg" 2>/dev/null && IS_IONIC=1
done < <(find_app 12 -name 'config.xml')

# ----- Unity, .NET MAUI, Tauri mobile, Kotlin Multiplatform (issue #837) -----
IS_UNITY=0; IS_MAUI=0; IS_TAURI=0; IS_KMP=0
find_app 6 -name 'ProjectVersion.txt' -path '*/ProjectSettings/*' | grep . >/dev/null && IS_UNITY=1
while IFS= read -r cs; do
  grep -qE '<UseMaui>[[:space:]]*true|net[0-9.]+-(ios|android|maccatalyst)' "$cs" 2>/dev/null || continue
  IS_MAUI=1
  grep -qE 'net[0-9.]+-ios' "$cs" 2>/dev/null && IS_IOS=1
  grep -qE 'net[0-9.]+-android' "$cs" 2>/dev/null && IS_AND=1
done < <(find_app 6 -name '*.csproj')
find_app 6 -name 'tauri.conf.json' -o -name 'tauri.conf.json5' -o -name 'Tauri.toml' | grep . >/dev/null && IS_TAURI=1
while IFS= read -r g; do
  grep -qE 'kotlin\("multiplatform"\)|org\.jetbrains\.kotlin\.multiplatform|kotlinMultiplatform' "$g" 2>/dev/null && { IS_KMP=1; break; }
done < <(find_app 6 -name 'build.gradle.kts' -o -name 'build.gradle' -o -name 'libs.versions.toml')
}

# Writes the paths on stdin to the file list and proves that every one arrived. A full disk can keep an empty or cut
# list, which would end CLEAR with nothing read.
list_write() {
  local n
  n="$(ASCG_L="$FILELIST" LC_ALL=C awk 'BEGIN { f=ENVIRON["ASCG_L"]; printf "" > f } { print > f } END { if (close(f) != 0) exit 1; print NR }' 2>/dev/null)" || n=""
  [ -n "$n" ] && [ "$n" = "$(wc -l < "$FILELIST" 2>/dev/null | tr -d '[:space:]')" ]
}
# Folders never read as source and the file types that are, for the walk below.
SRC_PRUNE=(-name node_modules -o -name Pods -o -name .git -o -name build -o \( -name dist -not -path '*/src/dist' \)
  -o -name DerivedData -o -name vendor -o -name .dart_tool -o -name Carthage
  -o -name '*Tests' -o -name androidTest -o -name __tests__ -o -name test -o -name tests
  -o -name integration_test -o -name .venv -o -name venv -o -name site-packages -o -name .pub-cache)
SRC_NAMES=(-name '*.swift' -o -name '*.m' -o -name '*.h' -o -name '*.kt' -o -name '*.java'
  -o -name '*.xml' -o -name '*.plist' -o -name '*.gradle' -o -name '*.kts'
  -o -name '*.json' -o -name '*.js' -o -name '*.jsx' -o -name '*.ts' -o -name '*.tsx'
  -o -name '*.dart' -o -name '*.xcconfig' -o -name '*.yaml' -o -name '*.yml'
  -o -name '*.pbxproj' -o -name '*.entitlements' -o -name '*.html' -o -name '*.xcprivacy'
  -o -name '*.cs' -o -name '*.rs' -o -name '*.csproj' -o -name '*.xaml' -o -name '*.toml' -o -name 'tauri*.conf.json5')
# find never follows a link, so code an app compiles through a linked folder outside the project is not read. The report
# says so. Reading it was tried and mixed in other apps, their settings and their packages.
linked_note() {
  local l t n=0 names="" ROOT_REAL
  ROOT_REAL="$(cd "$DIR" 2>/dev/null && pwd -P)" || return 0
  while IFS= read -r l; do
    [ -n "$l" ] && [ -d "$l" ] || continue
    case "${l##*/}" in node_modules|Pods|build|dist|DerivedData|vendor|Carthage|*Tests|test|tests|.*) continue ;; esac
    output_path "$l" && continue
    t="$(cd "$l" 2>/dev/null && pwd -P)" || continue
    case "$t/" in "$ROOT_REAL"/*|*/node_modules/*|*/.pub-cache/*) continue ;; esac
    case "$ROOT_REAL/" in "${t%/}"/*) continue ;; esac
    linked_app_dir "$l" && continue
    [ -n "$(find -H "$l" -mindepth 1 -maxdepth 12 \( -type d \( "${SRC_PRUNE[@]}" \) -prune \) -o -type f \( -name '*.swift' -o -name '*.m' -o -name '*.kt' -o -name '*.java' -o -name '*.dart' \
      -o -name '*.[jt]s' -o -name '*.[jt]sx' -o -name '*.cs' \) -print 2>/dev/null | head -n 1)" ] || continue
    n=$((n+1)); names="$names${names:+, }${l#"${DIR%/}"/}"
    [ "$n" -lt 5 ] || { names="$names and maybe more"; break; }
  done <<LINKS
$(find "$DIR" -mindepth 1 -maxdepth 8 \( -type d \( -name node_modules -o -name Pods -o -name build -o -name DerivedData -o -name vendor -o -name Carthage \
  -o -name '*Tests' -o -name ephemeral -o -name '.?*' "${OUTPUT_PRUNE[@]}" ${NESTED_PRUNE[@]+"${NESTED_PRUNE[@]}"} \) -prune \) -o -type l -print 2>/dev/null)
LINKS
  [ -z "$names" ] || echo "Linked source. Not read, since it sits outside the project: $names. Check them by hand, or scan them inside a copy of the project."
}
# Files that do not say what the submitted app does. A .NET debug build leaves its own privacy manifest. A Unity export always holds CameraCapture.h,
# and with UNITY_USES_WEBCAM 0 Unity compiles that camera code out. The pdf.js worker names image stripes, not the Stripe SDK.
net_debug() {  # $1 a file. 0 when a .NET debug build wrote it
  local c
  case "$1" in */obj/Debug/net[0-9]*|*/bin/Debug/net[0-9]*) for c in "${1%/*/Debug/net[0-9]*}"/*.csproj; do [ -f "$c" ] && return 0; done ;; esac
  return 1
}
own_source() {
  local f
  while IFS= read -r f; do
    case "$f" in
      */PrivacyInfo.xcprivacy) net_debug "$f" && continue ;;
      */Classes/Unity/CameraCapture.h)
        grep -qE '^#define[[:space:]]+UNITY_USES_WEBCAM[[:space:]]+0[[:space:]]*$' "${f%/Unity/CameraCapture.h}/Preprocessor.h" 2>/dev/null && continue ;;
      */pdf.worker.js|*/pdf.worker.min.js|*/pdf.sandbox.js|*/pdf.sandbox.min.js)
        head -c 2000 "$f" 2>/dev/null | grep -a 'Mozilla Foundation' >/dev/null && continue ;;
    esac
    printf '%s\n' "$f"
  done
}
# Nearly every check reads a file with grep, which skips UTF-16 as binary. The list names a UTF-8 copy of each such file, and
# finding() turns the path back. The copy drops the encoding an XML declaration names, since it would be the old one.
U8_DIR=""; U8_N=0
U8_XML="1s/^(<[?]xml[^>]*) encoding=(\"[^\"]*\"|'[^']*')/\1/"
utf8_copies() {
  local f rel enc out bad=0 names=""
  U8_DIR=""
  [ -n "$ASCG_DIR" ] && [ -s "$FILELIST" ] || return 0
  tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIl -e '' /dev/null 2>/dev/null \
    | LC_ALL=C awk 'FILENAME == "-" { t[$0] = 1; next } !($0 in t)' - "$FILELIST" > "$FILELIST.bin" 2>/dev/null
  [ -s "$FILELIST.bin" ] || return 0
  U8_N=$((U8_N+1)); : > "$FILELIST.u8"
  while IFS= read -r f; do
    [ -s "$f" ] || continue
    case "$(head -c 4 "$f" 2>/dev/null | LC_ALL=C od -An -tx1 | tr -d ' \n')" in
      fffe0000|0000feff) continue ;;
      fffe*) enc=UTF-16LE ;;
      feff*) enc=UTF-16BE ;;
      0000*|??0000*) continue ;;
      00??00??) enc=UTF-16BE ;;
      ??00??00) enc=UTF-16LE ;;
      *) continue ;;
    esac
    rel="${f#"${DIR%/}"/}"
    U8_DIR="$ASCG_DIR/u8.$U8_N"; out="$U8_DIR/$rel"
    if { [ -d "${out%/*}" ] || mkdir -p "${out%/*}" 2>/dev/null; } && iconv -f "$enc" -t UTF-8 < "$f" > "$out.raw" 2>/dev/null; then :
    else bad=$((bad+1)); [ "$bad" -gt 5 ] || names="$names${names:+, }$rel"; fi
    if [[ -s "$out.raw" ]] && LC_ALL=C sed -E -e $'1s/^\357\273\277//' -e "$U8_XML" "$out.raw" > "$out" 2>/dev/null; then
      printf '%s\n' "$f" >> "$FILELIST.u8"
    fi
    rm -f "$out.raw"
  done < "$FILELIST.bin"
  if [ -s "$FILELIST.u8" ]; then
    { ASCG_D="${DIR%/}/" ASCG_U="$U8_DIR/" LC_ALL=C awk 'BEGIN { d = length(ENVIRON["ASCG_D"]) + 1; u = ENVIRON["ASCG_U"] }
      NR == FNR { c[$0] = 1; next } { print (($0 in c) ? u substr($0, d) : $0) }' "$FILELIST.u8" "$FILELIST" > "$FILELIST.bin" \
      && list_write < "$FILELIST.bin"; } || SCAN_ERROR="the file list could not be written to $FILELIST"
  fi
  [ "$bad" -eq 0 ] || echo "UTF-16 source. $bad file(s) could not be read in full: $names. Save them as UTF-8 and scan again."
}
scan_tree() {
  set_output_prune   # every pass, including the pooled one, prunes relative to its own root

# ----- build a source file list, excluding vendor dirs -----
# Directories are pruned by name, and only below the project root (-mindepth 1). The old full-path
# match also hit the folders ABOVE the root, so a project sitting under a folder named build was
# scanned as empty, and it still walked every excluded tree. Test code, Python virtualenvs, and
# bundled web output (dist) never ship in the binary, and a virtualenv's vendored JSON otherwise
# reads as app source. .xcprivacy is scanned because NSPrivacyCollectedDataTypes lives there.
{ find "$DIR" -mindepth 1 \
    \( -type d \( "${SRC_PRUNE[@]}" "${OUTPUT_PRUNE[@]}" ${NESTED_PRUNE[@]+"${NESTED_PRUNE[@]}"} \) -prune \) \
    -o -type f \( "${SRC_NAMES[@]}" \) -print 2>/dev/null || :; } | own_source | list_write || SCAN_ERROR="the file list could not be written to $FILELIST"
utf8_copies
[ "$POOL_PASS" -eq 1 ] || linked_note
# JS and TS test files (*.test.ts, *.spec.tsx) sit next to the code they test and never ship, unless
# app code or a web page names one (an import, a require, a <script src>). Then every test file stays.
JS_TEST_RE='[.](test|spec)[.][jt]sx?$'
# Vue, Svelte, Astro, .mjs and .cjs files are not in the source list, so they are found here, outside test folders.
# A glob or context import (import.meta.glob, require.context) can bundle a test file unnamed, so it keeps them too.
TEST_IMPORTERS="$({ grep -E '[.]([cm]?[jt]sx?|html?|vue|svelte|astro)$' "$FILELIST" 2>/dev/null | grep -vE "$JS_TEST_RE"
  find "$DIR" -mindepth 1 -maxdepth 8 \( -type d \( -name node_modules -o -name .git -o -name Pods -o -name build -o -name dist -o -name DerivedData -o -name vendor \
    -o -name '*Tests' -o -name androidTest -o -name __tests__ -o -name test -o -name tests -o -name integration_test -o -name e2e "${OUTPUT_PRUNE[@]}" \) -prune \) \
    -o -type f \( -name '*.vue' -o -name '*.svelte' -o -name '*.astro' -o -name '*.html' -o -name '*.htm' -o -name '*.mjs' -o -name '*.cjs' \) -print 2>/dev/null; } \
  | tr '\n' '\0' | xargs -0 grep -EIl -e "['\"\`][^'\"\`]*[.](test|spec)([.][cm]?[jt]sx?)?([?#][^'\"\`]*)?['\"\`]" -e "=[[:space:]]*[^[:space:]>='\"\`]*[.](test|spec)[.][cm]?[jt]sx?([?#][^[:space:]>]*)?([[:space:]>]|$)" -e 'import[.]meta[.]glob|require[.]context' 2>/dev/null || true)"
# Expo Router bundles every file under app/ as a route, test files included, so those stay.
ROUTE_KEEP='^$'
grep '/package[.]json$' "$FILELIST" 2>/dev/null | tr '\n' '\0' | xargs -0 grep -Il '"expo-router"' 2>/dev/null | grep . >/dev/null && ROUTE_KEEP='/app/'
# Test files stay in the source list, so they still count as evidence the way they always did.
# Only the release-string checks (staging host, placeholder text) read SHIPLIST, which leaves them out.
# Lockfiles never ship either. A registry or funding URL there is dependency metadata, not a release string (#2431).
# CI and editor config, end-to-end flows and npm scripts never ship either, imported or not (issue #2397).
# Matched below the project root, so a project that itself sits in a folder named e2e is still read.
NOSHIP_RE='^ci/|(^|/)([.]github|[.]circleci|[.]gitlab|[.]buildkite|[.]maestro|[.]vscode|[.]idea|[.]fleet|[.]zed|[.]devcontainer|__e2e__|e2e)/|(^|/)([.]gitlab-ci|bitrise|codemagic|[.]travis|azure-pipelines|(docker-)?compose([.-][^/]*)?)[.]ya?ml$'
# package.json ships only when code imports or requires it. Any path naming package.json counts, an
# extensionless one through a relative or alias path. Vue, Svelte, Astro and .mjs files are not in the source list, so they are found here too.
{ grep -v '/package[.]json$' "$FILELIST" 2>/dev/null | grep -Ev "$LOCK_RE"
  find "$DIR" -mindepth 1 -maxdepth 8 \( -type d \( -name node_modules -o -name .git -o -name Pods -o -name build -o -name dist -o -name DerivedData -o -name vendor "${OUTPUT_PRUNE[@]}" \) -prune \) \
    -o -type f \( -name '*.vue' -o -name '*.svelte' -o -name '*.astro' -o -name '*.mjs' -o -name '*.cjs' \) -print 2>/dev/null; } \
  | tr '\n' '\0' | xargs -0 grep -IlE "['\"\`]([^'\"\`]*package[.]json|[^'\"\`]*/package)([?][^'\"\`]*)?['\"\`]" 2>/dev/null | grep . >/dev/null \
  || NOSHIP_RE="$NOSHIP_RE|(^|/)package[.]json\$"
SHIP_TEST_RE='^$'
[ -z "$TEST_IMPORTERS" ] && SHIP_TEST_RE="$JS_TEST_RE"
SHIPLIST="$FILELIST"
if awk -v root="${DIR%/}/" -v u="${U8_DIR:+$U8_DIR/}" -v n="$NOSHIP_RE" -v t="$SHIP_TEST_RE" -v k="$ROUTE_KEEP" -v l="$LOCK_RE" \
     '{ p = (index($0, root) == 1) ? substr($0, length(root) + 1) : (u != "" && index($0, u) == 1) ? substr($0, length(u) + 1) : $0 } $0 !~ l && ((p !~ n && $0 !~ t) || $0 ~ k)' \
     "$FILELIST" > "$FILELIST.ship" 2>/dev/null && ! cmp -s "$FILELIST" "$FILELIST.ship"; then
  SHIPLIST="$FILELIST.ship"
fi
build_blob
# Later checks read here-documents, which need the same disk, so a buffer that was cut short leaves the result unknown.
[ "$BLOB_OK" -eq 1 ] || SCAN_ERROR="${SCAN_ERROR:-the scan buffer could not be written in full, so the disk may be full}"
CODE_STATE=""

# ----- platform detection -----
# Every find below pipes into `grep .`, never `grep -q .`, for the reason in release_string_has:
# grep -q exits on the first match, find dies of SIGPIPE, and pipefail turns "found" into "missing".
IS_IOS=0; IS_AND=0; IS_WEB=0  # depth 12, the reach of the manifest probe. depth 4 left packages/mobile/app/ios invisible (issue #612)
find_app 12 -name '*.xcodeproj' -o -name '*.xcworkspace' -o -name 'Package.swift' -o -name 'Podfile' | grep . >/dev/null && IS_IOS=1
find_app 12 -name 'Info.plist' | grep . >/dev/null && IS_IOS=1
find_app 12 -name 'AndroidManifest.xml' -o -name 'build.gradle' -o -name 'build.gradle.kts' | grep . >/dev/null && IS_AND=1
find_app 12 -name 'package.json' -o -name 'index.html' -o -name 'webpack.config.js' -o -name 'next.config.js' | grep . >/dev/null && IS_WEB=1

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
if [ "$IS_UNITY" -eq 1 ]; then
  if [ -n "${UNITY_OUT:-}" ]; then echo "Unity. The exported project is scanned on its own below."
  elif find_app 7 -type d \( -name Unity-iPhone.xcodeproj -o -name unityLibrary \) | grep -vE '/(Library|Temp)/' | grep . >/dev/null; then echo "Unity. The exported project was found and read."
  else echo "Unity. No Xcode or Gradle project exists before export, so Info.plist and the Gradle settings were not read. Scan the exported project too."; fi
fi
[ "$IS_TAURI" -eq 1 ] && [ "$IS_IOS" -eq 0 ] && [ "$IS_AND" -eq 0 ] && echo "Tauri. No src-tauri/gen/apple or gen/android folder. Run cargo tauri ios init or cargo tauri android init before a mobile submit, then scan again."
[ "$CMD_TARGET_ANDROID_ONLY" -eq 1 ] && echo "Command targets Android only. Apple-only checks suppressed for this run."
echo ""

# ===== shared checks =====
# App Store Connect API 4.3 and 4.4 removed the old age-rating declaration endpoints. a pipeline that still calls them stops the release.
if grep_has 'appStoreVersions/[^ "]*/ageRatingDeclaration|relationships/ageRatingDeclaration'; then
  finding critical "APPLE-ASCAPI-AGERATING-ENDPOINT-REMOVED" "Pipeline calls a removed App Store Connect API age-rating endpoint" "Switch to the current age-rating declaration read and update endpoints (ASC API 4.4 release notes)." src 'appStoreVersions/[^ "]*/ageRatingDeclaration|relationships/ageRatingDeclaration'
fi
# Apple HIG, Privacy. a custom pre-alert screen titles its one button Continue or Next, never Allow.
# A button and a permission request in one Apple source file is evidence, so it is reported as possible.
PERM_REQ_RE='requestWhenInUseAuthorization|requestAlwaysAuthorization|requestTrackingAuthorization|requestAuthorization[(:]|requestAuthorizationWithOptions|requestAccess[(:]|requestAccessForMediaType|requestRecordPermission|request[(][[:space:]]*PERMISSIONS[.]IOS|requestMultiple[(][[:space:]]*[[]?[[:space:]]*PERMISSIONS[.]IOS|request[A-Za-z]*PermissionsAsync|Permission[.][A-Za-z]+[.]request[(]'
ALLOW_BTN_RE='(Button[(][[:space:]]*(LocalizedStringKey[(]|String[(]localized:[[:space:]]*|NSLocalizedString[(])?|setTitle[(]|setTitle:[[:space:]]*@|<Button[^>]*title=[{]?)["'"'"'`]Allow([[:space:]][A-Za-z ]{0,30})?["'"'"'`]'
ANDROID_SRC_RE='(^|/)android/|[.]android[.][A-Za-z]+$|[.](kt|kts|java)$'
strip_comments() {  # $1 file. Blanks // and /* */ comments outside strings, keeping line numbers
  local nest=0
  case "$1" in *.swift) nest=1 ;; esac
  awk -v nest="$nest" 'BEGIN { inb = 0; ml = 0 }
  { o = ""; if (q != "`") q = ""; n = length($0); i = 1
    while (i <= n) {
      c = substr($0, i, 1); t = substr($0, i, 2)
      if (ml) { o = o c; if (substr($0, i, 3) == "\"\"\"") { o = o "\"\""; ml = 0; i += 3 } else i++; continue }
      if (inb) {
        if (t == "*/") { inb--; i += 2 } else if (nest && t == "/*") { inb++; i += 2 } else i++
        continue
      }
      if (q == "#") { o = o c; if (t == "\"#") { o = o "#"; q = ""; i += 2 } else i++; continue }
      if (q != "") { o = o c; if (c == "\\") { o = o substr($0, i + 1, 1); i += 2; continue }; if (c == q) q = ""; i++; continue }
      if (t == "#\"") { o = o t; q = "#"; i += 2; continue }
      if (substr($0, i, 3) == "\"\"\"") { o = o "\"\"\""; ml = 1; i += 3; continue }
      if (t == "/*") { inb = 1; i += 2; continue }
      if (t == "//") break
      if (c == "\"" || c == "`" || c == "'"'"'") q = c
      o = o c; i++
    }
    print o }' "$1" 2>/dev/null
}
pre_prompt_hit() {  # prints path:line of an Allow button in an Apple source file that also requests a permission
  local f src hit
  while IFS= read -r f <&4; do
    src="$(strip_comments "$f")"
    # grep without -q reads all its input, so a large file never loses the match to SIGPIPE under pipefail.
    printf '%s\n' "$src" | grep -E -e "$PERM_REQ_RE" >/dev/null || continue
    hit="$(printf '%s\n' "$src" | grep -En -e "$ALLOW_BTN_RE" | head -1 | cut -d: -f1)"
    if [ -n "$hit" ]; then printf '%s:%s\n' "$f" "$hit"; return 0; fi
  done 4< <(grep -E "$SRC_EXT_RE" "$FILELIST" | grep -Ev "$ANDROID_SRC_RE" | tr '\n' '\0' | xargs -0 grep -El -e "$PERM_REQ_RE" 2>/dev/null | tr '\n' '\0' | xargs -0 grep -l -e 'Allow' 2>/dev/null)
  return 1
}
if [ "$IOS_TARGET_ACTIVE" -eq 1 ] && [ -s "$FILELIST" ]; then
  PRE_PROMPT_HIT="$(pre_prompt_hit)"
  if [ -n "$PRE_PROMPT_HIT" ]; then
    PRE_PROMPT_AT="${PRE_PROMPT_HIT#"${DIR%/}"/}"
    finding medium "APPLE-5.1.1-PRE-PROMPT-ALLOW-BUTTON" "Possible pre-permission screen with a button titled Allow, at $PRE_PROMPT_AT" "If this screen comes before a system permission alert, title its one button Continue or Next and let the alert ask. Add another action only to collect legally required consent (Apple HIG Privacy, Guideline 5.1.1(iv)). A Settings toggle or a plain label is fine."
  fi
fi
# Genuine placeholder CONTENT only. the bare word "placeholder" matches every SwiftUI
# `placeholder:` parameter and a "TODO"/"FIXME" matches normal dev comments, neither of which is a
# rejection cause, so match real placeholder markers a reviewer would actually see.
if ship_has 'lorem ipsum|example\.(com|org)|YOUR_[A-Z_]+_(KEY|HERE)|INSERT_[A-Z_]+_HERE|dummy (text|content|data)|(john|jane)@example|"Acme( Inc| Corp)?"'; then
  finding high "BOTH-PLACEHOLDER" "Placeholder content (lorem ipsum, example.com, dummy text) found in sources" "Replace placeholder text and assets with real content." ship 'lorem ipsum|example\.(com|org)|YOUR_[A-Z_]+_(KEY|HERE)|INSERT_[A-Z_]+_HERE|dummy (text|content|data)|(john|jane)@example|"Acme( Inc| Corp)?"'
fi
# ROSCA and CA/NY/MA negative-option laws bind regardless of the vacated federal rule.
# "call" and "write" match as whole words only, or "renews automatically until cancelled" and
# "overwrite ... cancel" read as an instruction to call or write in.
if grep_has 'subscri(be|ption)|auto.renew|membership' && grep_has '(^|[^A-Za-z])[Cc]all[^A-Za-z].{0,24}[Cc]ancel|[Cc]ancel.{0,25}[^A-Za-z][Cc]all([^A-Za-z]|$)|[Mm]ail.{0,25}[Cc]ancel|(^|[^A-Za-z])[Ww]rite[^A-Za-z].{0,24}[Cc]ancel|[Cc]ancel.{0,15}(in.person|by.phone|by.mail)'; then
  finding high "BOTH-SUBSCRIPTION-HARD-CANCEL" "Subscription cancellation appears to require a phone call, mail, or an in-person visit" "Provide a self-service cancellation path at least as easy as sign-up (FTC Section 5, ROSCA, and CA/NY/MA negative-option laws)." src '(^|[^A-Za-z])[Cc]all[^A-Za-z].{0,24}[Cc]ancel|[Cc]ancel.{0,25}[^A-Za-z][Cc]all([^A-Za-z]|$)|[Mm]ail.{0,25}[Cc]ancel|(^|[^A-Za-z])[Ww]rite[^A-Za-z].{0,24}[Cc]ancel|[Cc]ancel.{0,15}(in.person|by.phone|by.mail)'
fi
# fastlane precheck derived metadata checks
if grep_has 'coming soon|coming-soon|will be available|in a future update|stay tuned'; then
  finding medium "APPLE-2.3-FUTURE-FUNCTIONALITY" "Future functionality language found (coming soon, beta)" "Describe only what the build does today (fastlane precheck future_functionality, Apple 2.3.1)." src 'coming soon|coming-soon|will be available|in a future update|stay tuned'
fi
if grep_has 'iOS bug|apple bug|broken on iOS'; then
  finding medium "APPLE-2.3-NEGATIVE-APPLE-SENTIMENT" "Negative Apple or iOS bug reference in copy" "Remove negative references to Apple and iOS bugs (fastlane precheck negative_apple_sentiment)." src 'iOS bug|apple bug|broken on iOS'
fi
# The odds rule covers rewards a user can pay for, so the word alone in an app that sells nothing is no finding.
if grep_has 'loot ?box|gacha|mystery box|random reward' \
  && grep_has "$XPLAT_IAP|StoreKit|SKPayment|SKProduct|BillingClient|billingclient|vending[.]BILLING|[Pp]urchas|[Cc]heckout|[Pp]ayment|[Ss]tripe|[Pp]ay[Pp]al|[Rr]evenue[Cc]at|[Cc]urrency|[Cc]oins|[Gg]ems|[Cc]redits|[Tt]okens|[Pp]rice|[Bb]uy|[Cc]oin|[Dd]iamond|[Ww]allet|[Pp]aywall|[Ss]ubscri|[Aa]dapty|[Ss]uperwall|[Qq]onversion"; then
  finding high "BOTH-LOOTBOX-ODDS" "Random reward mechanic present" "Disclose the odds for every random reward before purchase (Apple 3.1.1, Google gambling)." src 'loot ?box|gacha|mystery box|random reward'
fi

# ===== Flutter checks =====
# iOS-only Apple requirement, gated on IS_IOS so an Android-only build is never blocked for it.
if [ "$IS_FLUTTER" -eq 1 ]; then
  if [ "$IOS_TARGET_ACTIVE" -eq 1 ] && grep_has 'permission_handler|image_picker|geolocator|device_info_plus|package_info_plus|shared_preferences|sqflite|firebase_'; then
    if ! own_privacy_manifest; then
      finding critical "FLUTTER-PRIVACY-MANIFEST-MISSING" "Flutter plugins that touch required-reason APIs but no PrivacyInfo.xcprivacy anywhere in the project" "Add an app-level PrivacyInfo.xcprivacy AND confirm each Flutter plugin ships its own (permission_handler, image_picker, and most first-party plugins added theirs from Flutter 3.19+). A missing plugin-level manifest is invisible to Apple's aggregator unless the app manifest also declares that plugin's reason codes. This check only runs against an iOS target."
    fi
  fi
  if [ "$IS_IOS" -eq 0 ]; then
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
      if ex_dep '"(expo-camera|expo-image-picker|expo-barcode-scanner|react-native-vision-camera)"' && ! ex_cfg 'NSCameraUsageDescription|cameraPermission'; then
        finding high "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Camera module in the Expo app with no camera purpose string in the app config" "Set ios.infoPlist.NSCameraUsageDescription, or the plugin cameraPermission option, to a specific reason. The generic plugin default is a common 5.1.1 rejection."
      fi
      if ex_dep '"(expo-location|react-native-geolocation-service|@react-native-community/geolocation)"' && ! ex_cfg 'NSLocation[A-Za-z]*UsageDescription|location(WhenInUse|AlwaysAndWhenInUse|Always)Permission'; then
        finding high "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Location module in the Expo app with no location purpose string in the app config" "Set ios.infoPlist.NSLocationWhenInUseUsageDescription, or the plugin locationWhenInUsePermission option, to a specific reason."
      fi
      if ex_dep '"(@react-native-async-storage/async-storage|expo-file-system|expo-application|@react-native-firebase/[a-z-]+)"' && ! ex_cfg 'privacyManifests'; then
        finding medium "RN-PRIVACY-MANIFEST-MISSING" "Required-reason modules installed but the Expo app config sets no ios.privacyManifests" "Declare the accessed API categories and reasons under ios.privacyManifests, so the manifest EAS generates carries them."
      fi
    fi
    if [ "$CMD_TARGET_IOS_ONLY" -eq 0 ]; then
      # Only the permissions array counts. blockedPermissions removes a permission, it never adds one.
      EX_PERMS="$(cat "${EXPO_CFG[@]}" 2>/dev/null | tr -d '\n\r' | grep -oE "(^|[^A-Za-z])[\"']?permissions[\"']?[[:space:]]*:[[:space:]]*\\[[^]]*\\]")"
      # A JS or TS config may quote a key either way, or not at all.
      if printf '%s' "$EX_PERMS" | grep_q 'ACCESS_BACKGROUND_LOCATION' || ex_cfg "isAndroidBackgroundLocationEnabled[\"']?[[:space:]]*:[[:space:]]*true"; then
        finding critical "GOOGLE-PERM-BACKGROUND-LOCATION" "Background location requested in the Expo app config" "Justify with a core feature and prominent disclosure, or use foreground location."
      fi
      if printf '%s' "$EX_PERMS" | grep_q -E 'READ_SMS|SEND_SMS|RECEIVE_SMS|READ_CALL_LOG|WRITE_CALL_LOG'; then
        finding critical "GOOGLE-PERM-SMS-CALLLOG" "SMS or Call Log permission in the Expo app config" "Use the permissions declaration for an approved core use case, or drop it."
      fi
      if printf '%s' "$EX_PERMS" | grep_q 'MANAGE_EXTERNAL_STORAGE'; then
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

# ===== iOS checks =====
# Gated like the framework checks, so an Android-only command never meets an Apple finding.
if [ "$IOS_TARGET_ACTIVE" -eq 1 ]; then
  RELEASE_RX='localhost|127\.0\.0\.1|staging\.[a-z]|ngrok\.io'
  # A Tauri app often runs a local server of its own. So the shared pass blocks on a local address only in a Tauri settings file.
  if [ "$SHARED_PASS" -eq 1 ]; then
    release_string_has "$RELEASE_RX" && LOCAL_HIT="$RELEASE_HIT"
    if [ -z "$LOCAL_HIT" ]; then :
    elif release_string_has 'staging\.[a-z]|ngrok\.io'; then RELEASE_RX='staging\.[a-z]|ngrok\.io'
    else
      grep -E '/[Tt]auri[^/]*[.](json|json5|toml)$' "${SHIPLIST:-$FILELIST}" > "$FILELIST.conf" 2>/dev/null
      RELEASE_HIT="$( [ -s "$FILELIST.conf" ] && { SHIPLIST="$FILELIST.conf"; release_string_has "$RELEASE_RX" && printf '%s' "$RELEASE_HIT"; } )"
    fi
    [ "$RELEASE_HIT" != "$LOCAL_HIT" ] || LOCAL_HIT=""
  else
    release_string_has "$RELEASE_RX"
  fi
  if [ -n "$RELEASE_HIT" ]; then
    finding critical "APPLE-2.1-STAGING-BACKEND" "A release-build string points at localhost or a staging host" "Point the release build at the live production backend. A localhost/staging URL inside #if DEBUG, an if (__DEV__) block, or a comment is fine. this only flags strings the release build actually compiles." at "$RELEASE_HIT" "$RELEASE_RX" release
  fi
  # The trigger must end a camelCase piece (or read "into"), so logInterval or designInfo is no login (#2468).
  ACCOUNT_RE='(signIn|logIn|createAccount|signUp)($|[^a-z]|to)|LoginView|OAuth|FirebaseAuth'
  if grep_has "$ACCOUNT_RE"; then
    # Also the type and route spellings: DeleteAccountView, deleteMyAccount, AccountDeletionWebview, /account-deletion.
    if ! impl_has "$DEL_FLOW_RE"; then
      finding critical "APPLE-5.1.1-NO-ACCOUNT-DELETION" "Account creation found but no in app account deletion" "Add an in app account deletion flow (Apple 5.1.1(v))." src "$ACCOUNT_RE"
    fi
  fi
  if code_has 'AVCaptureDevice|UIImagePickerController'; then
    purpose_has 'NSCameraUsageDescription' || finding critical "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Camera used without NSCameraUsageDescription" "Add NSCameraUsageDescription with a specific reason." src 'AVCaptureDevice|UIImagePickerController'
  fi
  if code_has 'CLLocationManager'; then
    purpose_has 'NSLocation[A-Za-z]*UsageDescription' || finding critical "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Location used without a location usage description" "Add the matching NSLocation usage description with a specific reason." src 'CLLocationManager'
  fi
  if code_has 'PHPhotoLibrary'; then
    purpose_has 'NSPhotoLibrary[A-Za-z]*UsageDescription' || finding high "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Photos used without a photo library usage description" "Add NSPhotoLibraryUsageDescription with a specific reason." src 'PHPhotoLibrary'
  fi
  if code_has 'CNContactStore'; then
    purpose_has 'NSContactsUsageDescription' || finding high "APPLE-5.1.1-MISSING-USAGE-DESCRIPTION" "Contacts used without NSContactsUsageDescription" "Add NSContactsUsageDescription with a specific reason." src 'CNContactStore'
  fi
# GoogleSignin login calls, read by the trusted @babel/parser (#2378). Prints file and 1 or 0, or file and ?
# when it cannot parse. It only adds the Google trigger and never reads Sign in with Apple.
LOGIN_CALLS_JS='const fs = require("fs");
const { parse } = require(process.argv[1]);
const SKIP = new Set(["loc", "start", "end", "extra", "range", "comments", "leadingComments", "trailingComments", "innerComments", "tokens"]);
const GSI = new Set(["signIn", "signInSilently", "hasPlayServices"]);
const WRAP = new Set(["TSAsExpression", "TSSatisfiesExpression", "TSNonNullExpression", "TSTypeAssertion", "ParenthesizedExpression"]);
const bare = (n) => { while (n && WRAP.has(n.type)) n = n.expression; return n; };
const member = (c) => { c = bare(c); return c && (c.type === "MemberExpression" || c.type === "OptionalMemberExpression") ? c : null; };
const prop = (m) => !m.computed ? (m.property.type === "Identifier" ? m.property.name : null) : (m.property.type === "StringLiteral" ? m.property.value : null);
const out = [];
for (const f of fs.readFileSync(0, "utf8").split("\n")) {
  if (!f) continue;
  let code;
  try { if (fs.statSync(f).size > 4194304) { out.push(f + "\t?"); continue; } code = fs.readFileSync(f, "utf8"); } catch (e) { out.push(f + "\t?"); continue; }
  const ts = /\.(ts|tsx|mts|cts)$/.test(f);
  const plugins = ts ? (/\.tsx$/.test(f) ? ["typescript", "jsx"] : ["typescript"]) : ["jsx", "flow"];
  let ast;
  try { ast = parse(code, { sourceType: "unambiguous", errorRecovery: false, allowReturnOutsideFunction: true, allowImportExportEverywhere: true, allowAwaitOutsideFunction: true, allowUndeclaredExports: true, plugins: plugins.concat(["decorators-legacy"]) }); }
  catch (e) { out.push(f + "\t?"); continue; }
  let g = 0;
  const st = [ast];
  while (st.length && !g) {
    const n = st.pop();
    if (!n || typeof n !== "object") continue;
    if (Array.isArray(n)) { for (const x of n) st.push(x); continue; }
    if (n.type === "CallExpression" || n.type === "OptionalCallExpression") {
      const m = member(n.callee), o = m ? bare(m.object) : null;
      if (m && o && o.type === "Identifier" && o.name === "GoogleSignin" && GSI.has(prop(m))) g = 1;
    }
    for (const k of Object.keys(n)) if (!SKIP.has(k)) st.push(n[k]);
  }
  out.push(f + "\t" + g);
}
process.stdout.write(out.join("\n") + (out.length ? "\n" : ""));'
js_login_calls() {  # 0 when $FILELIST.login holds parser results for the current file list
  local key
  key="$FILELIST:$(cksum < "$FILELIST" 2>/dev/null)"
  if [ "${LOGIN_CALLS_KEY:-}" != "$key" ]; then
    LOGIN_CALLS_KEY="$key"; LOGIN_CALLS_OK=0
    local parser=""
    command -v node >/dev/null 2>&1 && parser="$(js_parser)"
    if [ -n "$parser" ] && : > "$FILELIST.login" 2>/dev/null; then
      grep -E '[.][cm]?[jt]sx?$' "$FILELIST" | node -e "$LOGIN_CALLS_JS" "$parser" > "$FILELIST.login" 2>/dev/null && LOGIN_CALLS_OK=1
    fi
  fi
  [ "$LOGIN_CALLS_OK" = 1 ]
}
login_ast_has() {  # 0 when the parser found a GoogleSignin login call
  js_login_calls && awk -F'\t' '$2 == "1" { f = 1 } END { exit !f }' "$FILELIST.login"
}
js_apple_login_started() {  # 0 if JS or TS code calls signInAsync( or performRequest({... Operation.LOGIN ...})
    [ -s "$FILELIST" ] || return 1
    grep -E '[.][cm]?[jt]sx?$' "$FILELIST" | tr '\n' '\0' | xargs -0 python3 -I -c "$(cat <<'SIWAPY'
import re
import sys

TOKEN = re.compile(r'"(?:\\.|[^"\\\n])*"|' + r"'(?:\\.|[^'\\\n])*'|" + r"\x60(?:\\.|[^\x60\\])*\x60|/[*].*?[*]/|//[^\n]*", re.S)
EXPO = re.compile(r"AppleAuthentication\s*[.]\s*signInAsync\s*[(]")
INVERTASE = re.compile(r"[.]performRequest\s*[(]\s*[{][^{}]*?requestedOperation\s*:\s*appleAuth\s*[.]\s*Operation\s*[.]\s*LOGIN\b", re.S)
for path in sys.argv[1:]:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            code = TOKEN.sub(" ", fh.read())
    except OSError:
        continue
    if EXPO.search(code) or INVERTASE.search(code):
        print(1)
        break
SIWAPY
  )" > "$FILELIST.siwa" 2>/dev/null
    [ -s "$FILELIST.siwa" ]   # test the output, not the exit code, since xargs may run several batches
  }
  # @react-native-google-signin exports GoogleSignin (lower-case i). Only a call found by the parser counts. A file it
  # cannot read, or a scan with no parser, adds no lower-case trigger and gives the main answer (#2378).
  js_google_signin_called() {
    [ -s "$FILELIST" ] || return 1
    login_ast_has
  }
  if grep_has 'FacebookLogin|GoogleSignIn|GIDSignIn|LoginWithFacebook' || js_google_signin_called; then
    # React Native and Expo sign in with Apple through a JS library. Only a started login counts, read
    # with comments and strings removed. Buttons, enums, options objects and logout do not.
    grep_has 'SignInWithApple|ASAuthorizationAppleIDProvider' || js_apple_login_started || finding high "APPLE-4.8-SOCIAL-LOGIN-ONLY" "Third party social login without Sign in with Apple" "Add Sign in with Apple or an equal privacy preserving login (Apple 4.8)." src 'FacebookLogin|GoogleSignIn|GoogleSignin[[:space:]]*[.][[:space:]]*(signIn|signInSilently|hasPlayServices)[[:space:]]*[(]|GIDSignIn|LoginWithFacebook'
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
  # ImageCreator is discontinued in iOS 27, iPadOS 27, macOS 27, and visionOS 27 (Apple news dz9wvq0r, 11 June 2026).
  # A call or member use counts outside #if chains that Release may drop. The sheet does not.
  if apple_imagecreator_hit; then
    finding high "APPLE-IMAGEPLAYGROUND-IMAGECREATOR-DISCONTINUED" "ImageCreator will not work on iOS 27 or later" "Present the Image Playground sheet (ImagePlaygroundViewController or imagePlaygroundSheet), or use another image generation service, before the public release of iOS 27, iPadOS 27, macOS 27, and visionOS 27." at "$IMAGECREATOR_HIT"
  fi
  # A Podfile has no extension, so it is outside the source list. Read it directly.
  podfile_below_ios13() {
    find "$DIR" -maxdepth 4 \( -type d \( -name Pods -o -name node_modules "${OUTPUT_PRUNE[@]}" \) -prune \) -o -name Podfile -type f -print 2>/dev/null \
      | awk 'NR <= 5' | while IFS= read -r pf; do if grep -Eq "^[[:space:]]*platform[[:space:]]+:ios,[[:space:]]*.(8|9|10|11|12)([.][0-9]+)*." "$pf"; then echo hit; fi; done | grep_q hit
  }
  # App Store Connect refuses uploads that target below iOS 13 (Upcoming Requirements page).
  pbx_below_ios13() {  # reads the app target's build settings, never a framework's or a test bundle's
    [ -s "$FILELIST" ] || return 1
    command -v python3 >/dev/null 2>&1 || return 1
    local pf
    pf="$(grep '[.]xcodeproj/project[.]pbxproj$' "$FILELIST")"
    [ -n "$pf" ] || return 1
    printf '%s\n' "$pf" | tr '\n' '\0' | xargs -0 python3 -I -c "$(cat <<'PBXPY'
import re
import sys

BLOCK_RE = re.compile(
    r"isa = XCBuildConfiguration;.*?buildSettings = \{(.*?)\n\s*\};", re.S
)
DT_RE = re.compile(
    r"IPHONEOS_DEPLOYMENT_TARGET(?:\[[^\]]*\])?\s*=\s*\"?([0-9]+)(?:\.[0-9]+)*\"?\s*;"
)
# Xcode writes an SDK-conditional key in quotes. Only the device SDK ships, and only a value
# below the minimum is read from it, so a quoted key can add a finding but never hide one.
QDT_RE = re.compile(r'"IPHONEOS_DEPLOYMENT_TARGET\[sdk=iphoneos[*]\]"\s*=\s*"?([0-9]+)')
CONDITIONAL_RE = re.compile(r'IPHONEOS_DEPLOYMENT_TARGET\[')
COMMENT_RE = re.compile(r"//[^\n]*|/[*].*?[*]/", re.S)
PROJECT_RE = re.compile(r"isa = PBXProject;.*?buildConfigurationList = (\w+)", re.S)
TARGET_RE = re.compile(r"isa = PBXNativeTarget;((?:(?!isa = ).)*?)productType = " + chr(34) + "?([^" + chr(34) + ";]+)", re.S)
LIST_REF_RE = re.compile(r"buildConfigurationList = (\w+)")
ID_RE = re.compile(r"\w+")
OWNER_RE = re.compile(r"(\w+)(?:\s*/[*][^*]*[*]/)?\s*=\s*" + re.escape(chr(123)) + r"\s*$")
NAME_RE = re.compile(r"\s*name = ([^;]+);")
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


for path in sys.argv[1:]:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        continue
    app, project = [], []
    # The PBXProject configurations are project defaults, never the settings of a target.
    project_ids = set()
    pbx = PROJECT_RE.search(text)
    if pbx:
        lst = re.search(re.escape(pbx.group(1)) + r"\b[^=]*=\s*" + re.escape(chr(123)) + r"\s*isa = XCConfigurationList;\s*buildConfigurations = \((.*?)\);", text, re.S)
        if lst:
            project_ids = set(ID_RE.findall(COMMENT_RE.sub(" ", lst.group(1))))
    # When the file names its targets, only an application target configuration is read.
    app_ids, has_targets = set(), False
    for target in TARGET_RE.finditer(text):
        has_targets = True
        ref = LIST_REF_RE.search(target.group(1))
        if ref and target.group(2) == "com.apple.product-type.application":
            lst = re.search(re.escape(ref.group(1)) + r"\b[^=]*=\s*" + re.escape(chr(123)) + r"\s*isa = XCConfigurationList;\s*buildConfigurations = \((.*?)\);", text, re.S)
            if lst:
                app_ids |= set(ID_RE.findall(COMMENT_RE.sub(" ", lst.group(1))))
    for block in BLOCK_RE.finditer(text):
        owner = OWNER_RE.search(text[max(0, block.start() - 300):block.start()])
        settings = block.group(1)
        flags = below(settings)
        name = NAME_RE.match(text, block.end())
        live = COMMENT_RE.sub(" ", settings)
        # Only the Release configuration of an app with its own bundle id, and only when no
        # other conditional deployment key could override the quoted one.
        certain = ("PRODUCT_BUNDLE_IDENTIFIER" in live
                   and not any(marker in live for marker in DEPENDENCY_MARKERS)
                   and len(CONDITIONAL_RE.findall(live)) == len(QDT_RE.findall(live)))
        certain = certain and not (owner and owner.group(1) in project_ids)
        if has_targets:
            certain = certain and bool(owner) and owner.group(1) in app_ids
        if certain and name and name.group(1).strip().strip('"').lower() == "release":
            flags += [True for value in QDT_RE.findall(live) if int(value) < 13]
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
    grep '[.]xcconfig$' "$FILELIST" | grep -viE '(test|framework|pods)' | tr '\n' '\0' | xargs -0 grep -EIls -e 'IPHONEOS_DEPLOYMENT_TARGET(\[[^]]*\])?[[:space:]]*=[[:space:]]*"?(8|9|10|11|12)(\.[0-9]+)*"?[[:space:]]*(;|//|$)|platform[[:space:]]+:ios,[[:space:]]*.(8|9|10|11|12)(\.[0-9]+)*.' 2>/dev/null | grep . >/dev/null
  }
  # A project or xcconfig hit is dropped only when the resolver fully parsed it and proved it never ships (#2401).
  # Anything it cannot read or attribute keeps the warning.
  ios13_hits_not_shipped() {
    [ -s "$FILELIST" ] || return 1
    command -v python3 >/dev/null 2>&1 || return 1
    python3 -I - "$FILELIST" "$DIR" 2>/dev/null <<'I13PY'
import fnmatch
import os
import re
import sys
import xml.etree.ElementTree as ET

FLOOR = 13
TARGET_KEY = "IPHONEOS_DEPLOYMENT_TARGET"
GREP_RE = re.compile(
    r'IPHONEOS_DEPLOYMENT_TARGET(\[[^]]*\])?\s*=\s*"?(8|9|10|11|12)(\.[0-9]+)*"?\s*(;|//|$)|platform\s+:ios,\s*.(8|9|10|11|12)(\.[0-9]+)*.'
)
HIT_RE = re.compile(r'"?IPHONEOS_DEPLOYMENT_TARGET((?:\[[^\]]*\])*)"?\s*=\s*"?([0-9]+)')
SKIP_PATH_RE = re.compile(r"(test|framework|pods)", re.I)
KEY_RE = re.compile(r"^([^\[\]]+?)\s*((?:\[[^\]]*\])*)$")
XC_LINE_RE = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*((?:\[[^\]]*\])*)\s*=\s*(.*?)\s*;?\s*$"
)
INCLUDE_RE = re.compile(r'^\s*#include(\?)?\s*"([^"]+)"\s*$')
VAR_RE = re.compile(r"^\$[({]([A-Za-z_][A-Za-z0-9_]*)[)}]$")
NUM_RE = re.compile(r"^([0-9]+)(\.[0-9]+)*$")
NON_IOS_SDK = ("macosx", "watchos", "appletvos", "xros", "driverkit")
TARGET_ISA = ("PBXNativeTarget", "PBXAggregateTarget", "PBXLegacyTarget")
ABSTAIN, BELOW, OK, NONE = "abstain", "below", "ok", "none"
PRUNE = {"Pods", "node_modules", ".git", "build", "DerivedData", "Carthage"}


class Unknown(Exception):
    pass


class PDict:
    def __init__(self, pairs):
        self.pairs = pairs

    def get(self, key, default=None):
        for k, v in reversed(self.pairs):
            if k == key:
                return v
        return default


def tokens(text):
    out, i, n = [], 0, len(text)
    word = re.compile(r'(?:[^\s{}()=;,"\[]|\[[^\]\n]*\])+')
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                raise Unknown
            i = j + 2
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
        elif ch in "{}()=;,":
            out.append(ch)
            i += 1
        elif ch == '"':
            j, buf = i + 1, []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    if text[j + 1] not in "\"\\":
                        raise Unknown
                    buf.append(text[j + 1])
                    j += 2
                    continue
                buf.append(text[j])
                j += 1
            if j >= n:
                raise Unknown
            out.append(("s", "".join(buf)))
            i = j + 1
        else:
            tok = word.match(text, i).group(0)
            if "/*" in tok or "//" in tok:
                raise Unknown
            out.append(("s", tok))
            i += len(tok)
    return out


def parse(text):
    toks, pos = tokens(text), [0]

    def take():
        t = toks[pos[0]]
        pos[0] += 1
        return t

    def value():
        t = take()
        if t == "{":
            pairs = []
            while toks[pos[0]] != "}":
                k = take()
                if not isinstance(k, tuple) or take() != "=":
                    raise Unknown
                v = value()
                if take() != ";":
                    raise Unknown
                pairs.append((k[1], v))
            take()
            return PDict(pairs)
        if t == "(":
            items = []
            while toks[pos[0]] != ")":
                items.append(value())
                if toks[pos[0]] == ",":
                    take()
                elif toks[pos[0]] != ")":
                    raise Unknown
            take()
            return items
        if isinstance(t, tuple):
            return t[1]
        raise Unknown

    root = value()
    if pos[0] != len(toks) or not isinstance(root, PDict):
        raise Unknown
    return root


def split_key(key):
    m = KEY_RE.match(key.strip())
    if not m:
        raise Unknown
    return m.group(1).strip(), m.group(2)


def conditions(conds):
    return [
        c.replace(" ", "").split("=", 1)
        for c in re.findall(r"\[([^\]]*)\]", conds)
    ]


def applies(conds, config):
    # False only when a condition provably keeps the value out of a store build of this configuration.
    for pair in conditions(conds):
        if len(pair) != 2:
            continue
        k, v = pair[0].lower(), pair[1]
        if k == "sdk" and v.lower().startswith("iphonesimulator"):
            return False
        if k == "arch" and v.lower() in ("x86_64", "i386"):
            return False
        if k == "config" and config is not None and not fnmatch.fnmatchcase(config.lower(), v.lower()):
            return False
    return True


def number(v):
    m = NUM_RE.match(v.strip().strip('"'))
    return int(m.group(1)) if m else None


def scheme_files(root):
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in PRUNE]
        out.extend(os.path.join(dirpath, f) for f in filenames if f.endswith(".xcscheme"))
    return out


def schemes(pbxproj, files):
    # Configurations archived by this project's own schemes. None when there are none or any scheme is unclear.
    bundle = os.path.dirname(pbxproj)
    name = os.path.basename(bundle)
    found, seen = set(), False
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            return None
        try:
            tree = ET.fromstring(text)
        except ET.ParseError:
            return None
        refs = [e.get("ReferencedContainer") or "" for e in tree.iter() if e.tag == "BuildableReference"]
        if not path.startswith(bundle + os.sep):
            if any(os.path.basename(r.split(":", 1)[-1].rstrip("/")).lower() == name.lower() for r in refs):
                return None
            continue
        if not refs or any(r != "container:" + name for r in refs):
            return None
        tags = [e for e in tree.iter() if e.tag == "ArchiveAction"]
        if not tags:
            return None
        for tag in tags:
            conf = tag.get("buildConfiguration")
            if not conf:
                return None
            found.add(conf)
        seen = True
    return found if seen else None


class Xc:
    def __init__(self):
        self.cache = {}

    def assigns(self, path, depth=0):
        # One level of #include, resolved relative to the including file. Anything not understood abstains.
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
        except OSError:
            raise Unknown
        out = []
        for raw in lines:
            line = raw.split("//", 1)[0].strip()
            if not line:
                continue
            inc = INCLUDE_RE.match(line)
            if inc:
                target = os.path.normpath(
                    os.path.join(os.path.dirname(path), inc.group(2))
                )
                if not os.path.isfile(target):
                    if inc.group(1):
                        continue
                    raise Unknown
                if depth >= 1:
                    raise Unknown
                out.extend(self.assigns(target, depth + 1))
                continue
            m = XC_LINE_RE.match(line)
            if not m:
                raise Unknown
            out.append((m.group(1), m.group(2), m.group(3).strip().strip('"')))
        return out

    def includes(self, path):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
        except OSError:
            raise Unknown
        out = []
        for raw in lines:
            inc = INCLUDE_RE.match(raw.split("//", 1)[0])
            if inc:
                out.append(
                    os.path.realpath(os.path.join(os.path.dirname(path), inc.group(2)))
                )
            elif raw.strip().startswith("#include"):
                raise Unknown
        return out


class Project:
    def __init__(self, path, xc, shipping):
        with open(path, encoding="utf-8", errors="replace") as fh:
            self.raw = fh.read()
        root = parse(self.raw)
        objects = root.get("objects")
        self.objs = (
            dict(objects.pairs) if isinstance(objects, PDict) else dict(root.pairs)
        )
        self.xc, self.shipping = xc, shipping
        self.srcroot = os.path.dirname(os.path.dirname(path))
        self.parent = {}
        for oid, o in self.objs.items():
            if isinstance(o, PDict) and o.get("isa") in ("PBXGroup", "PBXVariantGroup"):
                for child in o.get("children") or []:
                    self.parent[child] = oid
        self.configs, self.list_of, self.lists = {}, {}, {}
        self.targets, self.project_list = [], None
        for oid, o in self.objs.items():
            if not isinstance(o, PDict):
                continue
            isa = o.get("isa")
            if isa == "XCBuildConfiguration":
                settings = o.get("buildSettings")
                name = o.get("name")
                if not isinstance(settings, PDict) or not isinstance(name, str):
                    raise Unknown
                self.configs[oid] = {
                    "name": name,
                    "settings": settings,
                    "base": o.get("baseConfigurationReference"),
                }
            elif isa == "XCConfigurationList":
                ids = o.get("buildConfigurations") or []
                self.lists[oid] = ids
                for i in ids:
                    self.list_of[i] = oid
            elif isa in TARGET_ISA:
                self.targets.append(
                    (o.get("buildConfigurationList"), o.get("productType") or "")
                )
            elif isa == "PBXProject":
                self.project_list = o.get("buildConfigurationList")
                sub = o.get("projectDirPath") or ""
                if sub:
                    self.srcroot = os.path.join(self.srcroot, sub)
        self.kind_of = {lst: kind for lst, kind in self.targets}

    def ref_path(self, ref):
        parts, node = [], ref
        while True:
            o = self.objs.get(node)
            if not isinstance(o, PDict):
                raise Unknown
            tree, p = o.get("sourceTree"), o.get("path")
            if tree == "<absolute>":
                return os.path.realpath(os.path.join(p or "/", *reversed(parts)))
            if tree == "SOURCE_ROOT":
                return os.path.realpath(
                    os.path.join(self.srcroot, p or "", *reversed(parts))
                )
            if tree != "<group>":
                raise Unknown
            if p:
                parts.append(p)
            if node not in self.parent:
                return os.path.realpath(os.path.join(self.srcroot, *reversed(parts)))
            node = self.parent[node]

    def base_path(self, cfg):
        if cfg["base"] is None:
            return None
        path = self.ref_path(cfg["base"])
        if not os.path.isfile(path):
            raise Unknown
        return path

    def inline(self, cfg):
        out = []
        for k, v in cfg["settings"].pairs:
            key, conds = split_key(k)
            out.append((key, conds, v.strip() if isinstance(v, str) else None))
        return out

    def project_config(self, name):
        hits = [
            self.configs[i]
            for i in self.lists.get(self.project_list, [])
            if i in self.configs and self.configs[i]["name"] == name
        ]
        if len(hits) != 1:
            raise Unknown
        return hits[0]

    def levels(self, cfg):
        out = [self.inline(cfg)]
        base = self.base_path(cfg)
        if base:
            out.append(self.xc.assigns(base))
        pc = self.project_config(cfg["name"])
        if pc is not cfg:
            out.append(self.inline(pc))
            base = self.base_path(pc)
            if base:
                out.append(self.xc.assigns(base))
        return out

    def lookup(self, levels, key, config):
        # A value read through the chain. Any conditional variant must also resolve, or the lookup is unknown.
        plain = None
        variants = []
        for level in levels:
            for k, c, v in level:
                if k != key:
                    continue
                if v is None:
                    raise Unknown
                if c:
                    variants.append((c, v))
            vals = [v for k, c, v in level if k == key and not c]
            if vals and plain is None:
                plain = vals[-1]
        return plain, [v for c, v in variants if applies(c, config)]

    def value(self, v, levels, config):
        if v is None:
            raise Unknown
        ref = VAR_RE.match(v.strip().strip('"'))
        if not ref:
            n = number(v)
            if n is None:
                raise Unknown
            return n
        if ref.group(1) == "inherited":
            raise Unknown
        plain, variants = self.lookup(levels, ref.group(1), config)
        if plain is None:
            raise Unknown
        nums = [number(x) for x in [plain] + variants]
        if any(n is None for n in nums):
            raise Unknown
        return min(nums)

    def resolve(self, cfg):
        try:
            levels = self.levels(cfg)
            for level in levels:
                last = {}
                for k, c, v in level:
                    if k == TARGET_KEY:
                        last[c] = v
                mine = [
                    (c, v)
                    for c, v in last.items()
                    if applies(c, cfg["name"])
                ]
                if not mine:
                    continue
                for c, v in mine:
                    if self.value(v, levels, cfg["name"]) < FLOOR:
                        return BELOW
                if "" in last:
                    return OK
            return NONE
        except Unknown:
            return ABSTAIN

    def non_ios(self, cfg):
        try:
            levels = self.levels(cfg)
            sdk, sdk_var = self.lookup(levels, "SDKROOT", cfg["name"])
            plats, plat_var = self.lookup(levels, "SUPPORTED_PLATFORMS", cfg["name"])
        except Unknown:
            return False
        # Only literal strings prove a target is not iOS. Variables and unexpanded values keep the warning.
        if sdk is None or sdk_var or plat_var or "$" in sdk or "$" in (plats or ""):
            return False
        return (
            sdk.strip('"').lower() in NON_IOS_SDK
            and "iphoneos" not in (plats or "").lower()
        )

    def ships(self, name):
        # A case-only difference from an archived name counts as shipping.
        return self.shipping is None or name.lower() in {s.lower() for s in self.shipping}

    def target_ok(self, cfg):
        return self.non_ios(cfg) or self.resolve(cfg) in (OK, NONE)

    def config_ok(self, cid):
        # A configuration is harmless when no scheme archives it, it is not iOS, or it resolves to the floor or later.
        cfg = self.configs[cid]
        if not self.ships(cfg["name"]):
            return True
        lst = self.list_of.get(cid)
        if lst is None:
            return False
        if lst == self.project_list:
            if not self.targets:
                return False
            for tl, kind in self.targets:
                own = [
                    i
                    for i in self.lists.get(tl, [])
                    if i in self.configs and self.configs[i]["name"] == cfg["name"]
                ]
                if len(own) != 1 or not self.target_ok(self.configs[own[0]]):
                    return False
            return True
        if not self.kind_of.get(lst, "").startswith(
            "com.apple.product-type.application"
        ):
            return False
        return self.target_ok(cfg)


def main(paths, root):
    files = scheme_files(root)
    xc = Xc()
    try:
        projects = [
            Project(p, xc, schemes(p, files)) for p in paths if p.endswith("project.pbxproj")
        ]
    except (Unknown, OSError, IndexError, AttributeError, TypeError):
        return 1
    for pr in projects:
        parsed = 0
        for cid, cfg in pr.configs.items():
            for k, v in cfg["settings"].pairs:
                if not isinstance(v, str):
                    continue
                try:
                    key, conds = split_key(k)
                except Unknown:
                    return 1
                n = re.match(r'"?([0-9]+)', v.strip())
                if key != TARGET_KEY or not n or int(n.group(1)) >= FLOOR:
                    continue
                parsed += 1
                if applies(conds, cfg["name"]) and not pr.config_ok(cid):
                    return 1
        raw = sum(1 for c, v in HIT_RE.findall(pr.raw) if int(v) < FLOOR)
        if raw != parsed:
            return 1
    xcfiles = [p for p in paths if p.endswith(".xcconfig")]
    for p in xcfiles:
        if SKIP_PATH_RE.search(p):
            continue
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                hits = [line for line in fh.read().splitlines() if GREP_RE.search(line)]
        except OSError:
            return 1
        if not hits:
            continue
        real = os.path.realpath(p)
        try:
            inc = {x: xc.includes(x) for x in xcfiles}
        except Unknown:
            return 1
        includers = [x for x, targets in inc.items() if real in targets]
        if any(os.path.realpath(y) in inc[z] for y in includers for z in inc):
            return 1
        users = []
        for target in [real] + [os.path.realpath(x) for x in includers]:
            found = []
            for pr in projects:
                for cid, cfg in pr.configs.items():
                    try:
                        base = pr.base_path(cfg)
                    except Unknown:
                        return 1
                    if base == target:
                        found.append((pr, cid))
            if not found and target != real:
                return 1
            users.extend(found)
        if not users or not all(pr.config_ok(cid) for pr, cid in users):
            return 1
    return 0


try:
    with open(sys.argv[1], encoding="utf-8", errors="replace") as fh:
        listed = [
            l.rstrip("\n")
            for l in fh
            if l.rstrip("\n").endswith((".xcconfig", "project.pbxproj"))
        ]
    sys.exit(main(listed, sys.argv[2]))
except SystemExit:
    raise
except Exception:
    sys.exit(1)
I13PY
  }
  if podfile_below_ios13 || { { pbx_below_ios13 || xcconfig_below_ios13; } && ! ios13_hits_not_shipped; }; then
    finding high "APPLE-MIN-DEPLOYMENT-TARGET-IOS13" "iOS deployment target below iOS 13" "Raise the app target IPHONEOS_DEPLOYMENT_TARGET and the Podfile platform to 13.0 or later. A lower target on a dependency or test target alone is fine. App Store Connect refuses uploads that target an earlier iOS." src 'IPHONEOS_DEPLOYMENT_TARGET(\[[^]]*\])?[[:space:]]*=[[:space:]]*"?(8|9|10|11|12)(\.[0-9]+)*"?[[:space:]]*(;|//|$)|platform[[:space:]]+:ios,[[:space:]]*.(8|9|10|11|12)(\.[0-9]+)*.|"IPHONEOS_DEPLOYMENT_TARGET\[sdk=iphoneos[*]\]"[[:space:]]*=[[:space:]]*"?(8|9|10|11|12)(\.[0-9]+)*'
  fi
  # App Review runs on an IPv6-only NAT64 network (2.5.5). IPv4-only socket calls fail there.
  # C, C++ and Objective-C++ sit outside the shared source list, so read the app's own ones here.
  native_ipv4_only() {
    find "$DIR" -maxdepth 8 \( -type d \( -name Pods -o -name node_modules -o -name vendor -o -name Vendor -o -name ThirdParty -o -name third_party -o -name external -o -name External -o -name Carthage -o -name build -o -name .git "${OUTPUT_PRUNE[@]}" \) -prune \) \
      -o -type f \( -name '*.c' -o -name '*.cpp' -o -name '*.cc' -o -name '*.mm' \) -print 2>/dev/null | awk 'NR <= 2000' \
      | tr '\n' '\0' | xargs -0 grep -EIls -e '(^|[^A-Za-z0-9_])(inet_addr|inet_aton|gethostbyname)[[:space:]]*\(' 2>/dev/null | grep . >/dev/null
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
    purpose_has 'NSUserTrackingUsageDescription|userTrackingPermission' || ATT_MISS="NSUserTrackingUsageDescription in Info.plist or the build settings"
    impl_has 'requestTrackingAuthorization|requestTrackingPermission' || ATT_MISS="${ATT_MISS:+$ATT_MISS and }the ATTrackingManager.requestTrackingAuthorization call"
    [ -z "$ATT_MISS" ] || finding high "APPLE-5.1.2-MISSING-ATT" "Tracking SDK without App Tracking Transparency, missing $ATT_MISS" "Call the ATT prompt and add NSUserTrackingUsageDescription, both are required (Apple 5.1.2)." src 'AppsFlyerLib|import AppsFlyer|AdjustConfig|AdjustEvent|import Adjust[^A-Za-z]|BranchEvent|BranchUniversalObject|import Branch[^A-Za-z]|FBSDKCoreKit|FBSDKLogin|ASIdentifierManager|advertisingIdentifier'
  fi
  if grep_has "$STRIPE_SDK|PayPalCheckout|$BRAINTREE_SDK|razorpay"; then
    grep_has "StoreKit|SKProduct|Product\.purchase|$XPLAT_IAP" || finding critical "APPLE-3.1.1-EXTERNAL-PAYMENT" "External payment SDK without StoreKit" "Route digital goods through in app purchase unless the app is a documented exempt category (Apple 3.1.1)." src "$STRIPE_SDK|PayPalCheckout|$BRAINTREE_SDK|razorpay"
  fi
  # Schedule 2 section 3.8(b). Privacy Policy and Terms of Use links within the app.
  # A terms label counts as a whole literal, in UI text, as a terms URL or as a short strings value.
  if SUB_HIT="$(subscription_hit)"; then
    terms_link_present || finding medium "APPLE-3.1.2-SUBSCRIPTION-TERMS-LINKS" "Auto-renewable subscription without a Terms of Use link in the app" "Link the Terms of Use (your own, or Apple's standard EULA) and the Privacy Policy from inside the app, for example on the subscription screen (Apple 3.1.2, License Agreement Schedule 2 section 3.8(b))." at "$SUB_HIT"
  fi
  if grep_has 'api\.openai\.com|anthropic|generativelanguage|chat/completions'; then
    finding medium "APPLE-5.1.2-AI-NO-CONSENT-MODAL" "Third party AI integration detected" "If personal data is sent, show a consent modal naming the AI provider and data types (Apple 5.1.2)." src 'api\.openai\.com|anthropic|generativelanguage|chat/completions'
  fi
  if ! grep_has 'privacyPolicy|privacy-policy|PrivacyPolicy'; then
    finding high "APPLE-5.1.1-MISSING-PRIVACY-POLICY" "No privacy policy reference found in sources" "Publish a privacy policy, link it in App Store Connect, and reach it from inside the app."
  fi
  if grep_has 'UserDefaults\.standard'; then
    if grep_has 'token|password|credential|secret|jwt' && ! grep_has 'Keychain|SecItemAdd|SecItemUpdate'; then
      finding high "BOTH-SECURE-STORAGE" "Plain UserDefaults storage is used for sensitive credentials" "Store access tokens and sensitive credentials in iOS Keychain instead." src 'token|password|credential|secret|jwt'
    fi
  fi
  if grep_has 'CFBundleURLSchemes'; then
    # The app side of Universal Links is an applinks: entry in the associated domains entitlement. The file is on the website.
    # A scheme plist is cleared only by applinks in the Release entitlements of the iOS app target that owns it.
    universal_links_cover() {
      command -v python3 >/dev/null 2>&1 || return 1
      # A scheme is declared in a plist, in Expo app.json or app.config, or in build settings. Source code never declares one.
      local schemes in_settings=0
      schemes="$(grep -E '[.]plist$|/app[.]json$|/app[.]config[.][cm]?[jt]s$' "$FILELIST" | tr '\n' '\0' | xargs -0 grep -lIs -e 'CFBundleURLSchemes' 2>/dev/null)"
      [ -n "$(grep -E '[.](pbxproj|xcconfig)$' "$FILELIST" | tr '\n' '\0' | xargs -0 grep -lIs -e 'INFOPLIST_KEY_CFBundleURLTypes' 2>/dev/null)" ] && in_settings=1
      [ -n "$schemes" ] || [ "$in_settings" -eq 1 ] || return 1
      grep '[.]pbxproj$' "$FILELIST" | tr '\n' '\0' | DL_SCHEMES="$schemes" DL_IN_SETTINGS="$in_settings" xargs -0 python3 -I -c "$(cat <<'ENTPY'
import fnmatch
import os
import plistlib
import re
import sys

LB, RB, LP, RP, LS, RS = chr(123), chr(125), chr(40), chr(41), chr(91), chr(93)
DQ, NL, BS, DOL = chr(34), chr(10), chr(92), chr(36)
PUNCT = LB + RB + LP + RP + "=;,"
DOMAINS = "com.apple.developer.associated-domains"
UNSURE = object()


def tokens(text):
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif text.startswith("//", i):
            j = text.find(NL, i)
            i = n if j < 0 else j + 1
        elif c == DQ:
            j, buf = i + 1, []
            while j < n and text[j] != DQ:
                if text[j] == BS and j + 1 < n:
                    j += 1
                buf.append(text[j])
                j += 1
            out.append(("s", "".join(buf)))
            i = j + 1
        elif c in PUNCT:
            out.append(("p", c))
            i += 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in PUNCT and text[j] != DQ and not text.startswith("/*", j):
                j += 1
            out.append(("s", text[i:j]))
            i = j
    return out


def parse(toks, k):
    kind, val = toks[k]
    if kind == "p" and val == LB:
        obj, k = dict(), k + 1
        while toks[k] != ("p", RB):
            key = toks[k][1]
            value, k = parse(toks, k + 2)
            obj[key] = value
            if toks[k] == ("p", ";"):
                k += 1
        return obj, k + 1
    if kind == "p" and val == LP:
        arr, k = [], k + 1
        while toks[k] != ("p", RP):
            value, k = parse(toks, k)
            arr.append(value)
            if toks[k] == ("p", ","):
                k += 1
        return arr, k + 1
    return val, k + 1


def split_key(raw):
    raw = raw.replace(" ", "")
    i = 0
    while i < len(raw) and (raw[i].isalnum() or raw[i] == "_"):
        i += 1
    name, rest, conds = raw[:i], raw[i:], []
    while rest.startswith(LS):
        j = rest.find(RS)
        if j < 0:
            return None
        for part in rest[1:j].split(","):
            k, _, v = part.partition("=")
            conds.append((k, v))
        rest = rest[j + 1:]
    if rest or not name:
        return None
    return name, conds


def is_pods(path):
    return "Pods" in path.split(os.sep) or os.path.basename(path).startswith("Pods-")


def xcconfig(path, depth=0):
    if depth > 8:
        return UNSURE
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return UNSURE
    found = dict()
    for line in lines:
        s = line.split("//", 1)[0].strip()
        if s.startswith("#include"):
            rest = s[len("#include"):]
            optional = rest.startswith("?")
            name = rest.lstrip("?").strip().strip(DQ).strip()
            if DOL in name or not name:
                return UNSURE
            inc = name if os.path.isabs(name) else os.path.join(os.path.dirname(path), name)
            if not os.path.exists(inc):
                if optional or is_pods(inc):
                    continue
                return UNSURE
            sub = xcconfig(inc, depth + 1)
            if sub is UNSURE:
                return UNSURE
            found.update(sub)
            continue
        level, cut = 0, -1
        for idx, ch in enumerate(s):
            if ch == LS:
                level += 1
            elif ch == RS:
                level -= 1
            elif ch == "=" and level == 0:
                cut = idx
                break
        if cut < 0:
            continue
        key = s[:cut].replace(" ", "")
        if split_key(key) is None:
            continue
        found[key] = s[cut + 1:].strip().rstrip(";").strip().strip(DQ)
    return found


def cond_state(conds, cfg_name):
    known_false, unknown, spec = False, False, 0
    for k, v in conds:
        if k == "sdk":
            hit = fnmatch.fnmatchcase("iphoneos", v) or fnmatch.fnmatchcase("iphoneos26.0", v)
        elif k == "config":
            hit = fnmatch.fnmatchcase(cfg_name, v)
        else:
            unknown = True
            continue
        if not hit:
            known_false = True
        elif v.strip("*"):
            spec += 1
    if known_false:
        return False, 0
    if unknown:
        return None, 0
    return True, spec


def pick(settings, name, cfg_name):
    if settings is UNSURE:
        return UNSURE
    best, top, unsure = [], -1, False
    for raw, value in settings.items():
        if isinstance(value, list):
            value = " ".join(str(x) for x in value)
        if not isinstance(value, str):
            continue
        parsed = split_key(raw)
        if parsed is None or parsed[0] != name:
            continue
        ok, spec = cond_state(parsed[1], cfg_name)
        if ok is False:
            continue
        if ok is None:
            unsure = True
        elif spec > top:
            best, top = [value], spec
        elif spec == top:
            best.append(value)
    if unsure:
        return UNSURE
    if not best:
        return None
    return best[0] if len(set(best)) == 1 else UNSURE


def setting(levels, name, cfg_name):
    for settings in levels:
        value = pick(settings, name, cfg_name)
        if value is not None:
            return value
    return None


REF_RE = re.compile(re.escape(DOL) + LP + "?:" + re.escape(LP) + "([A-Za-z0-9_]+)((?::[A-Za-z0-9_]+)*)" + re.escape(RP)
                    + "|" + re.escape(LB) + "([A-Za-z0-9_]+)((?::[A-Za-z0-9_]+)*)" + re.escape(RB) + RP)


def modify(value, mods):
    for mod in mods.split(":")[1:]:
        if mod in ("identifier", "c99extidentifier"):
            value = re.sub("[^A-Za-z0-9_]", "_", value)
            if value[:1].isdigit():
                value = "_" + value
        elif mod == "rfc1034identifier":
            value = re.sub("[^A-Za-z0-9.-]", "-", value)
        elif mod == "lower":
            value = value.lower()
        elif mod == "upper":
            value = value.upper()
        else:
            return None
    return value


def expand(value, names):
    def sub(m):
        var, mods = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        if var not in names:
            return m.group(0)
        real = modify(names[var], mods)
        return m.group(0) if real is None else real
    for _ in range(6):
        before = value
        value = REF_RE.sub(sub, value)
        if value == before:
            break
    return UNSURE if DOL in value else value


def resolve(value, proj_dir, names):
    value = value.strip()
    if not value:
        return UNSURE
    value = expand(value, names)
    if value is UNSURE:
        return UNSURE
    if not os.path.isabs(value):
        value = os.path.join(proj_dir, value)
    return os.path.realpath(os.path.normpath(value))


def file_path(objects, parents, ref, proj_dir):
    parts, cur = [], ref
    for _ in range(64):
        node = objects.get(cur)
        if not isinstance(node, dict):
            return UNSURE
        if node.get("path"):
            parts.append(node["path"])
        tree = node.get("sourceTree", "<group>")
        if tree == "<group>" and cur in parents:
            cur = parents[cur]
            continue
        if tree == "<absolute>":
            return os.path.normpath(os.path.join(*reversed(parts)))
        if tree in ("<group>", "SOURCE_ROOT"):
            return os.path.normpath(os.path.join(proj_dir, *reversed(parts)))
        return UNSURE
    return UNSURE


def base_settings(objects, parents, cfg, proj_dir):
    ref = cfg.get("baseConfigurationReference")
    if not ref:
        return dict()
    path = file_path(objects, parents, ref, proj_dir)
    if path is UNSURE:
        return UNSURE
    if not os.path.exists(path):
        return dict() if is_pods(path) else UNSURE
    return xcconfig(path)


def configs(objects, list_id):
    lst = objects.get(list_id)
    if not isinstance(lst, dict):
        return []
    return [objects[c] for c in lst.get("buildConfigurations", []) if isinstance(objects.get(c), dict)]


def release_only(cfgs):
    words = ("release", "appstore", "app store", "production")
    named = [c for c in cfgs if any(w in str(c.get("name", "")).lower() for w in words)]
    return named or [c for c in cfgs if "debug" not in str(c.get("name", "")).lower()]


def is_ios(sdk, plats, dep):
    if isinstance(plats, str) and "iphoneos" in plats.split():
        return True
    if isinstance(sdk, str) and sdk.strip().lower() not in ("", "auto"):
        return sdk.strip().lower().startswith("iphoneos")
    if isinstance(plats, str) and plats.strip():
        return False
    return isinstance(dep, str) and bool(dep.strip())


def applinks(path):
    try:
        with open(path, "rb") as fh:
            data = plistlib.load(fh)
    except Exception:
        return False
    doms = data.get(DOMAINS) if isinstance(data, dict) else None
    if not isinstance(doms, list):
        return False
    for entry in doms:
        if isinstance(entry, str):
            entry = entry.strip()
            mode = entry.partition("?")[2].partition("mode=")[2]
            if entry.startswith("applinks:") and len(entry.partition("?")[0]) > 9 and "developer" not in mode and "managed" not in mode:
                return True
    return False


pairs, in_settings, unshipped, blind = [], [], set(), []
for pbx in sys.argv[1:]:
    try:
        with open(pbx, encoding="utf-8", errors="replace") as fh:
            root, _ = parse(tokens(fh.read()), 0)
    except (OSError, IndexError, TypeError):
        continue
    if not isinstance(root, dict):
        continue
    objects = root.get("objects", root)
    if not isinstance(objects, dict):
        continue
    proj_dir = os.path.dirname(os.path.dirname(os.path.abspath(pbx)))
    proj_name = os.path.splitext(os.path.basename(os.path.dirname(os.path.abspath(pbx))))[0]
    parents = dict()
    for oid, obj in objects.items():
        if isinstance(obj, dict) and isinstance(obj.get("children"), list):
            for child in obj["children"]:
                parents[child] = oid
    project = next((o for o in objects.values() if isinstance(o, dict) and o.get("isa") == "PBXProject"), None)
    project_cfgs = configs(objects, project.get("buildConfigurationList")) if project else []
    by_name = dict((str(c.get("name", "")), c) for c in project_cfgs)
    targets = [o for o in objects.values() if isinstance(o, dict) and o.get("isa") == "PBXNativeTarget"]
    work = []
    for t in targets:
        if t.get("productType") == "com.apple.product-type.application":
            work.append((str(t.get("name", "")), configs(objects, t.get("buildConfigurationList"))))
    if not targets:
        loose = [o for o in objects.values() if isinstance(o, dict) and o.get("isa") == "XCBuildConfiguration"
                 and o not in project_cfgs and "PRODUCT_BUNDLE_IDENTIFIER" in (o.get("buildSettings") or dict())]
        work.append(("", loose))
    for target_name, cfgs in work:
        shipped = release_only(cfgs)
        for cfg in cfgs:
            cname = str(cfg.get("name", ""))
            ships = any(cfg is c for c in shipped)
            levels = [cfg.get("buildSettings") or dict(), base_settings(objects, parents, cfg, proj_dir)]
            if cname in by_name:
                proj_cfg = by_name[cname]
                levels += [proj_cfg.get("buildSettings") or dict(), base_settings(objects, parents, proj_cfg, proj_dir)]
            sdk = setting(levels, "SDKROOT", cname)
            plats = setting(levels, "SUPPORTED_PLATFORMS", cname)
            dep = setting(levels, "IPHONEOS_DEPLOYMENT_TARGET", cname)
            if not is_ios(sdk, plats, dep):
                if UNSURE in (sdk, plats, dep):
                    blind.append(ships)
                continue
            names = dict(PROJECT_DIR=proj_dir, SRCROOT=proj_dir, SOURCE_ROOT=proj_dir, PROJECT_NAME=proj_name, CONFIGURATION=cname)
            if target_name:
                names["TARGET_NAME"] = target_name
            product = setting(levels, "PRODUCT_NAME", cname)
            if product is None and target_name:
                product = target_name
            if isinstance(product, str):
                product = expand(product, names)
                if isinstance(product, str) and product:
                    names["PRODUCT_NAME"] = product
            ent = setting(levels, "CODE_SIGN_ENTITLEMENTS", cname)
            if isinstance(ent, str):
                ent = resolve(ent, proj_dir, names)
            signed = isinstance(ent, str) and applinks(ent)
            if ships and setting(levels, "INFOPLIST_KEY_CFBundleURLTypes", cname) is not None:
                in_settings.append(signed)
            plist = setting(levels, "INFOPLIST_FILE", cname)
            if isinstance(plist, str):
                plist = resolve(plist, proj_dir, names)
            if not isinstance(plist, str):
                blind.append(ships)
                continue
            if ships:
                pairs.append((plist, signed))
            else:
                unshipped.add(plist)

schemes = [os.path.realpath(os.path.abspath(p)) for p in os.environ.get("DL_SCHEMES", "").split(NL) if p.strip()]
by_settings = os.environ.get("DL_IN_SETTINGS") == "1"
covered = bool(schemes) or by_settings
if by_settings and (not in_settings or not all(in_settings)):
    covered = False
for scheme in schemes:
    owners = [ok for plist, ok in pairs if plist == scheme]
    if not owners and scheme in unshipped and not any(blind):
        continue
    if not owners or not all(owners):
        covered = False
if covered:
    print("CLEAR")
ENTPY
)" 2>/dev/null | grep -qx CLEAR
    }
    if ! grep_has 'apple-app-site-association' && ! universal_links_cover; then
      finding high "BOTH-UNSAFE-DEEPLINK" "Custom URL deep link schemes declared without Universal Links configuration" "Configure Universal Links (iOS) using apple-app-site-association verification to prevent URL hijacking." src 'CFBundleURLSchemes'
    fi
  fi
  # Privacy manifest, the top modern Apple upload rejection since 2024
  if grep_has 'Firebase|Alamofire|UserDefaults|systemUptime|FileManager\.default|ProcessInfo'; then
    if ! own_privacy_manifest; then
      finding critical "APPLE-PRIVACY-MANIFEST-MISSING" "Required reason APIs or SDKs present but no PrivacyInfo.xcprivacy" "Add a privacy manifest with approved reason codes and tracking domains, and confirm each SDK ships its signed manifest." src 'Firebase|Alamofire|UserDefaults|systemUptime|FileManager\.default|ProcessInfo'
    fi
  fi

  # A manifest that exists can still be internally inconsistent. Apple validates
  # these keys at upload and rejects by email (ITMS-91xxx) after processing, so
  # the binary installs from TestFlight and is still barred from review.
  MANIFEST_VALIDATOR=""
  for candidate in \
    "$(dirname "$0")/../../scripts/validate-privacy-manifest.py" \
    "$(dirname "$0")/../skills/app-store-compliance/scripts/validate-privacy-manifest.py" \
    "${HOME:-}/.claude/skills/app-store-compliance/scripts/validate-privacy-manifest.py" \
    "${HOME:-}/.agents/skills/app-store-compliance/scripts/validate-privacy-manifest.py"; do
    [ -f "$candidate" ] && { MANIFEST_VALIDATOR="$candidate"; break; }
  done
  if [ -n "$MANIFEST_VALIDATOR" ] && command -v python3 >/dev/null 2>&1; then
    # Same exclusions as the source file list. A pod's manifest is the vendor's job, a Tests fixture never ships.
    : > "$FILELIST.manifest" 2>/dev/null || SCAN_ERROR="the privacy manifest results could not be written to $FILELIST.manifest"
    find "$DIR" -mindepth 1 \
      \( -type d \( -name node_modules -o -name Pods -o -name .git -o -name build -o \( -name dist -not -path '*/src/dist' \) \
        -o -name DerivedData -o -name vendor -o -name .dart_tool -o -name Carthage \
        -o -name '*Tests' -o -name androidTest -o -name __tests__ -o -name test -o -name tests \
        -o -name integration_test -o -name .venv -o -name venv -o -name site-packages -o -name .pub-cache \
      "${OUTPUT_PRUNE[@]}" ${NESTED_PRUNE[@]+"${NESTED_PRUNE[@]}"} \) -prune \) \
      -o -name 'PrivacyInfo.xcprivacy' -print 2>/dev/null | own_source \
      | while IFS= read -r manifest; do
          python3 -I "$MANIFEST_VALIDATOR" "$manifest" 2>/dev/null
        done > "$FILELIST.manifest" 2>/dev/null || true
    if [ -s "$FILELIST.manifest" ]; then
      while IFS="$(printf '\t')" read -r sev id msg; do
        [ -n "$id" ] || continue
        finding "$sev" "$id" "$msg" "Correct the privacy manifest so its keys agree, then rebuild. Reference. https://developer.apple.com/documentation/bundleresources/privacy_manifest_files"
      done < "$FILELIST.manifest"
    fi
    rm -f "$FILELIST.manifest" 2>/dev/null || true
  elif find_app 12 -name 'PrivacyInfo.xcprivacy' | own_source | grep . >/dev/null; then
    finding medium "APPLE-MANIFEST-VALIDATOR-UNAVAILABLE" "Privacy manifests present but python3 or scripts/validate-privacy-manifest.py is missing, so their internals were not validated" "Install python3 and keep scripts/validate-privacy-manifest.py next to the guard, or run plutil -lint on each manifest by hand."
  fi
  [ "$IS_UNITY" -eq 1 ] || grep_has 'ITSAppUsesNonExemptEncryption' || finding high "APPLE-EXPORT-COMPLIANCE-MISSING" "ITSAppUsesNonExemptEncryption not set" "Set it in Info.plist or the build stalls in Missing Compliance and never reaches review."
  # Native StoreKit keeps the original restore list. A plugin's own restore call only counts for a plugin app.
  RESTORE_RE='restorePurchases|restoreCompletedTransactions|AppStore\.sync|Restore Purchases'
  grep_has 'SKProduct|Product\.purchase|StoreKit' || RESTORE_RE="$RESTORE_RE|RestorePurchases|restoreTransactions|RestoreTransactions|getAvailablePurchases|queryPastPurchases"
  if grep_has "SKProduct|Product\\.purchase|StoreKit|$XPLAT_IAP"; then
    grep_has "$RESTORE_RE" || finding high "APPLE-RESTORE-PURCHASES-MISSING" "In-app purchases without a Restore Purchases control" "Add a visible Restore Purchases control. Required for non consumables." src "SKProduct|Product\\.purchase|StoreKit|$XPLAT_IAP"
  fi
  del_follow() {  # follows the deleting code into the functions and constants it uses. WEAK<tab>file<tab>line, CLEAN or UNSURE
    command -v python3 >/dev/null 2>&1 || { echo UNSURE; return; }
    # A trusted parser marks JS template text. Without one the follower reads JS as it always has.
    local djs=""
    command -v node >/dev/null 2>&1 && grep -qE '\.(js|jsx|ts|tsx|mjs|cjs)$' "$FILELIST" && djs="$(js_parser)"
    ASC_DEL_JS_PARSER="$djs" python3 -I -c "$(cat <<'DELPY'
import json
import os
import re
import subprocess
import sys

LP, RP, LB, RB, DQ, SQ, BS = (
    chr(40),
    chr(41),
    chr(123),
    chr(125),
    chr(34),
    chr(39),
    chr(92),
)
NL, TAB, LS, RS, BQ = chr(10), chr(9), chr(91), chr(93), chr(96)
MAX_HOPS, MAX_NAMES, MAX_BYTES, MAX_LINE = 6, 3000, 40000000, 20000


def rx(s):
    # Tilde stands for a backslash, the angle pair for a group.
    return re.compile(s.replace("~", BS).replace("<?", LP + "?:").replace(">>", RP))


TRIG = re.compile("deleteAccount|delete account")
WEAK = re.compile("mailto:|deactivate")
LAYOUT = rx("NSLayoutConstraint~s*~.~s*deactivate")
STR = rx(
    DQ + "<?~~.|[^" + DQ + "~~]>>*" + DQ + "|" + SQ + "<?~~.|[^" + SQ + "~~]>>*" + SQ
)
IDENT = re.compile("[A-Za-z_][A-Za-z0-9_]*")
STOP = set(
    """func fun function def fn let var val const static final private public protected internal
open override async await try catch throw throws return if else guard switch case default for while do in
self this super new nil null true false void Void String Int Bool Double Float URL some any is as
import class struct enum interface protocol extension object record data where get set willSet didSet
print println console log error Error Task DispatchQueue main shared""".split()
)
TYPEKW = set(
    "class struct enum interface protocol extension object record data typealias".split()
)
# Words that look like a call but are syntax, and words that open a definition.
CTRL = set(
    """if else elif while for switch when guard return throw try await catch do case match yield
not and or in is as typeof sizeof assert function init constructor selector available""".split()
)
DEFKW = set(
    "func fun function def fn sub class struct enum interface protocol extension object record typealias".split()
)
# Calls that are clearly the platform, never app code that could hide a mailto or a deactivate.
BUILTIN = set(
    """fetch print println require setTimeout setInterval clearTimeout parseInt parseFloat alert
encodeURIComponent decodeURIComponent precondition fatalError withAnimation len str int float list
dict range isinstance launch withContext runBlocking coroutineScope error async""".split()
)
FW_ROOTS = set(
    "firebase axios supabase window document navigator console process globalThis localStorage sessionStorage".split()
)
STD_MEMBERS = set(
    """map filter reduce forEach compactMap flatMap sorted sort first last contains append insert
removeAll push pop slice splice join joined split trim replace lowercased uppercased toLowerCase
toUpperCase toString includes indexOf startsWith endsWith hasPrefix hasSuffix then finally json
text resume cancel sink store encode decode navigate goBack dismiss""".split()
)
HTTP = set("get post put patch delete request".split())
ACCT_SDK = set([("user", "delete"), ("currentUser", "delete")])
JS_EXT = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte")
MODS = "<?[A-Za-z_@][A-Za-z0-9_<>?,.~[~]]*~s+>>*"
GEN = "<?<[^>]*>~s*>>?"
REC = "<?[A-Za-z_][A-Za-z0-9_<>?,.]*~.>>?"
CALL = re.compile(LP + "[A-Za-z_][A-Za-z0-9_]*" + RP)
TYPEDEF = rx(
    "~b<?class|struct|enum|interface|protocol|object|record|typealias|extension>>~s+" + LP + "[A-Za-z_][A-Za-z0-9_]*" + RP
)
LOCAL = rx("~b<?let|var|val|const>>~s+<?mut~s+>>?" + LP + "[A-Za-z_][A-Za-z0-9_]*" + RP)
HOOK = rx("^use[A-Z]")
# A real account deletion call. CLEAN needs one of these in the code the deletion reaches.
Q = LS + DQ + SQ + BQ + RS
SDK = [
    rx("~b<?user|currentUser>>~s*[!?]*~s*~.~s*delete~s*~" + LP + "~s*~" + RP),
    rx("~bauth~s*~.~s*admin~s*~.~s*deleteUser~s*~" + LP),
    rx("~b<?Admin>>?DeleteUserCommand~b|~badminDeleteUser~s*~" + LP),
    rx("~b<?auth0|cognito|cognitoUser|management~s*~.~s*users>>[A-Za-z]*~s*~.~s*<?deleteUser|delete>>~s*~" + LP),
]
# A call that sends a request. A method option alone on a request nobody sends deletes nothing.
SEND = rx("~.<?data|upload|download|bytes>>~s*~" + LP + "~s*<?for|with>>?|~b<?fetch|send|execute|enqueue|perform|request>>~s*~" + LP + "|~.resume~s*~" + LP + "|~bAF~.request|~baxios~s*~" + LP)
# A verb call that takes the path as an argument, and a method option that names the verb.
ARGCALL = rx(LP + "@DELETE|@POST|~.~s*delete|~.~s*post" + RP + "~s*~" + LP)
METHOD_DEL = rx("[Mm]ethod~s*[:=]~s*<?" + Q + "DELETE" + Q + "|<?HTTPMethod>>?~.delete~b>>")
METHOD_POST = rx("[Mm]ethod~s*[:=]~s*<?" + Q + "POST" + Q + "|<?HTTPMethod>>?~.post~b>>")
VERB = rx("~.~s*<?get|post|put|patch|delete|request>>~s*~" + LP + "|@<?GET|POST|PUT|PATCH|DELETE|HTTP>>~b|[Mm]ethod~s*[:=]")
LIT = rx(DQ + "[^" + DQ + "]*" + DQ + "|" + SQ + "[^" + SQ + "]*" + SQ + "|" + BQ + "[^" + BQ + "]*" + BQ)
JOIN = rx("~s*~+~s*")
JOIN_NAME = rx("~s*~+" + LS + "^,;" + RS + "*~+~s*")
TAIL = rx("~s*~+")
HEXID = rx(LS + "0-9a-fA-F-" + RS + LB + "8," + RB)
QCUT = rx(LS + "?#" + RS)
SEP = rx(LS + "-_" + RS)
NAMEREF = rx("~s*~+~s*" + LP + "[A-Za-z_][A-Za-z0-9_.?!]*" + RP)
NONAME = rx("[^A-Za-z0-9_.]")
PREFIX = rx("v~d+<?~.~d+>>?|api|rest")
# Ids that name the signed in user, and the bare id a path parameter usually carries.
SELF_IDS = set("me self current currentuser user.id auth.uid".split())
SELF_LAST = set("userid uid currentuserid".split())
GENERIC_IDS = set("id x".split())
SELFREF = rx("~b<?userId|uid|currentUser|currentUserId>>~b|~buser~s*[?!]?~s*~.~s*id~b|~bauth~s*~.~s*uid~b")
ACCT_LAST = set("me account user profile".split())
ACCT_COLL = set("users accounts user account".split())
ID_ALIAS = set("me current self".split())
DEL_WORDS = set("deleteaccount deleteuser deleteme deleteprofile accountdelete userdelete".split())
NEST_EXT = (".swift", ".kt", ".kts", ".rs", ".scala")
GETTER = rx("^~s*get~s*<?~" + LP + "~s*~" + RP + ">>?~s*" + LS + "=~" + LB + RS)
ENUMCASE = rx("~bcase~s+<?[A-Za-z_][A-Za-z0-9_]*~s*,~s*>>*$")
IMPORTISH = rx("^~s*<?import~b|export~s*~" + LB + "|from~b>>|~b<?const|let|var|val>>~s*" + LS + "~" + LB + "~" + LS + LP + RS)
OBJC_DEF = rx("^~s*[-+]~s*~" + LP)
WORDS_ONLY = rx("~s*<?[A-Za-z_@][A-Za-z0-9_]*~s+>>*")
SIG_TAIL = rx("<?:|->|throws~b|rethrows~b|async~b>>")
NOT_TYPE = set("await return try throw yield defer go new delete".split())
TESTPATH = rx("<?^|/>><?Tests?|tests?|__tests__|specs?|UITests|androidTest>>/|[._-]<?test|spec>>~.[A-Za-z]+$|Tests?~.<?swift|kt|java|m>>$")
# A use is reached in Release only through a type something references, back to an app entry point.
TYPEDECL2 = rx("~b<?class|struct|enum|actor|object|extension>>~s+" + LP + "[A-Za-z_][A-Za-z0-9_]*" + RP)
JSCOMP = rx(
    "^~s*<?export~s+>>?<?default~s+>>?<?<?async~s+>>?function~s+|<?const|let|var>>~s+>>" + LP + "[A-Z][A-Za-z0-9_]*" + RP
)
ENTRYBASE = rx(
    "<?:|extends>>~s*[^" + LB + "=]*~b<?App|UIApplicationDelegate|UIWindowSceneDelegate|NSApplicationDelegate"
    + "|Application|ComponentActivity|AppCompatActivity|FragmentActivity|Activity|Fragment|Service"
    + "|BroadcastReceiver|FlutterActivity>>~b"
)
ENTRYNAMES = set("AppDelegate SceneDelegate App MainActivity MainApplication".split())
# Every named function is a unit that needs a chain of references back to an entry point, like a type.
FUNCKW = rx("~b<?func|fun|function|def|fn|sub>>~s+~*?~s*" + GEN + REC + LP + "[A-Za-z_$][A-Za-z0-9_$]*" + RP)
GOFUNC = rx("~bfunc~s*~" + LP + "[^" + RP + "]*~" + RP + "~s*" + LP + "[A-Za-z_][A-Za-z0-9_]*" + RP)
JSFN = rx(
    "~b<?const|let|var>>~s+" + LP + "[A-Za-z_$][A-Za-z0-9_$]*" + RP + "~s*<?:[^=]*>>?=~s*<?async~s*>>?"
    + "<?function~b|~" + LP + "[^=;]*=>|[A-Za-z_$][A-Za-z0-9_$]*~s*=>|<?React~.>>?<?useCallback|useMemo>>~s*~" + LP + "|~" + LP + "~s*$>>"
)
METHODHEAD = rx("^~s*" + LP + MODS + RP + LP + "[A-Za-z_$][A-Za-z0-9_$]*" + RP + "~s*" + GEN + "~" + LP)
ARROWHEAD = rx("^~s*" + LP + MODS + RP + LP + "[A-Za-z_][A-Za-z0-9_]*" + RP + "~s*" + GEN + "~" + LP + "[^;]*~" + RP + "[^;=]*=>")
SWIFTVAR = rx("~bvar~s+" + LP + "[A-Za-z_][A-Za-z0-9_]*" + RP + "~s*:[^=" + LB + "]*~" + LB)
# Members the framework itself calls once their type is reached. Anything else must be referenced.
LIFE_SWIFT = set(
    """body viewDidLoad viewWillAppear viewDidAppear viewWillDisappear viewDidDisappear loadView
awakeFromNib application scene sceneDidBecomeActive sceneWillEnterForeground""".split()
)
LIFE_JS = set("render constructor componentDidMount componentDidUpdate componentWillUnmount".split())
OVERRIDE = rx("~boverride~b|@Override~b|@override~b")
EXPORTREF = rx("^~s*<?export~s+default~s+[A-Za-z_$][A-Za-z0-9_$]*~s*;?~s*$|module~.exports~b|exports~.[A-Za-z_$][A-Za-z0-9_$]*~s*=>>")
WORK_MAX = 20000
# Languages the follower does not parse. A call that may land in one is never vouched for.
UNPARSED_EXT = (".m", ".mm", ".h", ".hpp", ".c", ".cc", ".cpp", ".cxx")
BRIDGE = rx("~b<?NativeModules|TurboModuleRegistry|requireNativeComponent|MethodChannel|EventChannel|JNIEnv|external~s+fun>>~b")
JSIMPORT = rx("<?~bfrom|~bimport|~brequire~s*~" + LP + ">>~s*" + LS + DQ + SQ + RS + LP + "~.~.?/[^" + DQ + SQ + "]+" + RP + LS + DQ + SQ + RS)
JS_TRY = ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".dart", "/index.ts", "/index.tsx", "/index.js", "/index.jsx")
DEFHEAD_KW = "~b<?func|fun|function|def|fn>>~s+"
NSHEAD = rx("^~s*<?namespace|module>>~b")
FAR = 10 ** 9
OPAQUE = object()
VALUE_TAIL = ("=", ":", LP, ",", LS, "??", "||", "&&")
VALUE_WORD = rx("<?^|~W>><?default|return|exports|yield>>$")
DECLGAP = rx("[A-Za-z0-9_~s*" + LP + RP + "]*")


class Budget(Exception):
    pass


MAINATTR = rx("@<?main|UIApplicationMain|NSApplicationMain>>~b")
DEVIF = rx("~bif~s*~" + LP + "~s*<?__DEV__|kDebugMode>>~s*~" + RP)
DEVAND = rx("~b<?__DEV__|kDebugMode>>~s*&&")
SIM = "targetEnvironment" + LP + "simulator" + RP


def dbg_mentions(cond):
    # Any condition naming DEBUG or the simulator, in any combination, is a debug only branch.
    c = cond.replace(" ", "")
    return "DEBUG" in c or SIM in c


def dbg_exact(cond):
    # Only a bare DEBUG or simulator check has an else branch a Release build surely runs.
    return cond.replace(" ", "") in ("DEBUG", SIM)


# A JS, Dart or Android debug flag. Any statement or expression naming one never counts.
DEVFLAG = rx("~b<?__DEV__|kDebugMode|kReleaseMode|kProfileMode|NODE_ENV>>~b|~bBuildConfig~s*~.~s*DEBUG~b|~bimport~.meta~.env~.DEV~b")
BARE_IF = rx("^~s*<?~" + RB + "~s*>>?<?else~s+>>?if~s*~" + LP)
DEV_CONT = ("=", "+", ",", LP, "?", ":", "&&", "||", "=>")


def dev_extent(cl, j, lvl=0):
    # Line j and the lines its expression or block runs on to, plus the statement a braceless if guards.
    if lvl > 40:
        raise Budget()
    out, depth, q = [], 0, j
    while q < len(cl) and q < j + 600:
        out.append(q)
        for ch in cl[q]:
            if ch in LP + LS + LB:
                depth += 1
            elif ch in RP + RS + RB:
                depth -= 1
        s = cl[q].rstrip()
        if depth <= 0 and s.strip() and not s.endswith(DEV_CONT):
            break
        q += 1
    last = cl[out[-1]].rstrip()
    if len(out) == 1 and BARE_IF.match(cl[j]) and last.endswith(RP):
        nq = next_code(cl, j)
        if nq is not None:
            out.extend(dev_extent(cl, nq, lvl + 1))
    return out


LABEL = rx(LS + LP + "," + RS + "~s*" + LP + "[A-Za-z_][A-Za-z0-9_]*" + RP + ":" + LP + "?!:" + RP)


def code(line):
    # The line without a trailing slash comment, strings kept.
    q, k = None, 0
    while k < len(line):
        ch = line[k]
        if q:
            if ch == BS:
                k += 1
            elif ch == q:
                q = None
        elif ch in DQ + SQ + BQ:
            q = ch
        elif line.startswith("//", k):
            return line[:k]
        k += 1
    return line


def uncomment(text, nest):
    # The text with every comment blanked and every newline kept, so line numbers still match.
    out, k, q, depth, n = [], 0, None, 0, len(text)
    while k < n:
        ch = text[k]
        if depth:
            if text.startswith("*/", k):
                depth, k = depth - 1, k + 2
                out.append("  ")
            elif nest and text.startswith("/*", k):
                depth, k = depth + 1, k + 2
                out.append("  ")
            else:
                out.append(NL if ch == NL else " ")
                k += 1
            continue
        if q:
            out.append(ch)
            if ch == BS and k + 1 < n:
                out.append(text[k + 1])
                k += 2
                continue
            if ch == q or (ch == NL and q != BQ):
                q = None
            k += 1
            continue
        if text.startswith("//", k):
            e = text.find(NL, k)
            e = n if e < 0 else e
            out.append(" " * (e - k))
            k = e
        elif text.startswith("/*", k):
            depth, k = 1, k + 2
            out.append("  ")
        else:
            if ch in DQ + SQ + BQ:
                q = ch
            out.append(ch)
            k += 1
    return "".join(out)


def id_kind(s):
    # What an id segment names. self is the signed in account, generic an unnamed id, other someone else.
    t = s.strip()
    if not t:
        return ""
    if t.lower() in ID_ALIAS:
        return "self"
    if t.isdigit() or HEXID.fullmatch(t):
        return "other"
    if not (t[0] in LB + ":$<" or t.startswith(BS + LP)):
        return ""
    name = NONAME.sub("", t).lower()
    if name in SELF_IDS:
        return "self"
    return "generic" if name in GENERIC_IDS or name.split(".")[-1] in SELF_LAST else "other"


def prefix_like(s, k):
    # A scheme, host, version or api segment, or a base url placeholder in first place.
    if PREFIX.fullmatch(s.lower()) or "." in s or s.endswith(":"):
        return True
    return k == 0 and s[0] in LB + "$<"


def segs(path):
    return [s for s in QCUT.split(path, 1)[0].split("/") if s]


def acct_kind(ss):
    # The path is the account or user itself, under nothing but a host, version or api prefix.
    k = 0
    while k < len(ss) - 1 and prefix_like(ss[k], k):
        k += 1
    raw = ss[k:]
    rest = [s.lower() for s in raw]
    if len(rest) == 1 and rest[0] in ACCT_LAST:
        return "strong"
    if len(rest) != 2:
        return ""
    if rest[0] == "me" and rest[1] in ACCT_LAST:
        return "strong"
    if rest[0] in ACCT_COLL or rest[0] == "profile":
        if rest[1] == "me":
            return "strong"
        kind = id_kind(raw[1])
        if kind == "self":
            return "strong"
        if kind == "generic" and rest[0] in ACCT_COLL:
            return "generic"
    return ""


def del_kind(ss):
    # A delete path whose delete word applies to the account or user.
    low = [SEP.sub("", s.lower()) for s in ss]
    if not low:
        return ""
    if low[-1] in DEL_WORDS:
        k = 0
        while k < len(ss) - 1 and prefix_like(ss[k], k):
            k += 1
        head = ss[k:-1]
        if not head or (len(head) == 1 and head[0].lower() in ACCT_COLL | ACCT_LAST):
            return "strong"
        return acct_kind(head)
    if len(low) >= 2 and low[-2] in DEL_WORDS:
        kind = id_kind(ss[-1])
        if kind:
            return {"self": "strong", "generic": "generic"}.get(kind, "")
    if low[-1] == "delete":
        return acct_kind(ss[:-1])
    if "delete" in low[:-1]:
        k = len(low) - 1 - low[::-1].index("delete")
        p = 0
        while p < k and prefix_like(ss[p], p):
            p += 1
        head = ss[p:k]
        if head and not (len(head) == 1 and head[0].lower() in ACCT_COLL | ACCT_LAST) and acct_kind(head) != "strong":
            return ""
        return acct_kind(ss[k + 1 :]) if len(ss) - k - 1 <= 2 else ""
    return ""


def slot(gap):
    m = NAMEREF.match(gap)
    return LB + (m.group(1) if m else "x") + RB


def paths(text):
    # Each string literal joined to what it is concatenated with. A name in the join becomes a slot.
    ms, out, cur = list(LIT.finditer(text)), [], None
    for n, m in enumerate(ms):
        body = m.group(0)[1:-1]
        gap = text[ms[n - 1].end() : m.start()] if n else ""
        if cur is not None and JOIN.fullmatch(gap):
            cur += body
        elif cur is not None and JOIN_NAME.fullmatch(gap):
            cur += slot(gap) + body
        else:
            if cur is not None:
                out.append(cur)
            cur = body
        nxt = ms[n + 1].start() if n + 1 < len(ms) else len(text)
        rest = text[m.end() : nxt]
        if TAIL.match(rest) and not JOIN.fullmatch(rest) and not JOIN_NAME.fullmatch(rest):
            cur += slot(rest)
    if cur is not None:
        out.append(cur)
    return out


path_strings = paths


def args(t, k):
    # The argument text of the call whose open paren sits just before column k.
    depth = 1
    for j in range(k, len(t)):
        if t[j] == LP:
            depth += 1
        elif t[j] == RP:
            depth -= 1
            if depth == 0:
                return t[k:j]
    return t[k:]


def better(a, b):
    return "strong" if "strong" in (a, b) else (a or b)


def hit(text, post, slash):
    best = ""
    for p in paths(text):
        if slash and "/" not in p:
            continue
        ss = segs(p)
        best = better(best, del_kind(ss) if post else acct_kind(ss))
    return best


def blank(t):
    # The line with every string body turned to spaces, columns kept.
    out, q, k = [], None, 0
    while k < len(t):
        ch = t[k]
        if q:
            if ch == NL and q != BQ:
                # Only a template literal runs on past the end of a line.
                q = None
                out.append(ch)
                k += 1
                continue
            if ch == BS and k + 1 < len(t):
                out.append("  " if t[k + 1] != NL else " " + NL)
                k += 2
                continue
            out.append(ch if ch in (q, NL) else " ")
            if ch == q:
                q = None
        else:
            if ch in DQ + SQ + BQ:
                q = ch
            out.append(ch)
        k += 1
    return "".join(out)


def first_arg(text, k):
    # The first argument of the call whose open paren sits just before column k, label removed.
    a = top_args(args(text, k))[0].strip()
    m = LABELED.match(a)
    return a[m.end() :].strip() if m else a


def self_expr(a):
    # The whole expression is the id of the signed in user, at most with a fallback to an empty string or a bang.
    a = TAILFALL.sub("", a.strip()).rstrip("!").strip()
    m = SELFREF.match(a)
    return bool(m) and m.end() == len(a)


def blank_all(lines):
    # Every line with string bodies turned to spaces, quote state carried across lines for templates.
    out = blank(NL.join(lines)).split(NL)
    return out if len(out) == len(lines) else [blank(x) for x in lines]


# Reads file paths, one per line, and prints a map from each path the trusted parser reads to its text
# with template literal text turned to spaces. A file that does not parse is left out of the map.
TPL_JS = """
const fs = require("fs");
const parse = require(process.argv[1]).parse;
const files = fs.readFileSync(0, "utf8").split(String.fromCharCode(10)).filter(Boolean);
const skip = new Set(["loc", "leadingComments", "trailingComments", "innerComments"]);
const res = {};
for (const f of files) {
  let code, ast;
  try {
    code = fs.readFileSync(f, "utf8");
    const ts = /[.][cm]?tsx?$/.test(f);
    const plugins = ts ? (/[.]tsx$/.test(f) ? ["typescript", "jsx"] : ["typescript"]) : ["jsx", "flow"];
    ast = parse(code, { sourceType: "unambiguous", errorRecovery: false, allowReturnOutsideFunction: true,
      allowImportExportEverywhere: true, allowAwaitOutsideFunction: true, allowUndeclaredExports: true,
      plugins: plugins.concat(["decorators-legacy"]) });
  } catch (e) { continue; }
  const inside = new Uint8Array(code.length);
  const seen = new Set();
  const todo = [ast.program];
  while (todo.length) {
    const n = todo.pop();
    if (!n || typeof n !== "object" || seen.has(n)) continue;
    seen.add(n);
    if (n.type === "TemplateElement") inside.fill(1, n.start, n.end);
    for (const k of Object.keys(n)) {
      if (skip.has(k)) continue;
      const v = n[k];
      if (Array.isArray(v)) { for (const x of v) todo.push(x); } else if (v && typeof v === "object") todo.push(v);
    }
  }
  const out = [];
  for (let i = 0; i < code.length; i++) {
    const c = code.charCodeAt(i);
    if (!inside[i] || c === 10 || c === 13) { out.push(code[i]); continue; }
    out.push(" ");
    if (c >= 55296 && c <= 56319 && i + 1 < code.length && inside[i + 1]) i++;
  }
  res[f] = out.join("");
}
process.stdout.write(JSON.stringify(res));
"""


def tpl_masks(paths):
    # Template text of each JS and TS file read by the trusted parser, blanked. Empty when there is no parser.
    js, todo = os.environ.get("ASC_DEL_JS_PARSER", ""), []
    for p in paths:
        if not p.endswith(JS_EXT):
            continue
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                if BQ in fh.read():
                    todo.append(p)
        except OSError:
            continue
    if not js or not todo:
        return {}
    try:
        r = subprocess.run(["node", "-e", TPL_JS, js], input=NL.join(todo), capture_output=True, text=True, timeout=120, cwd="/")
        got = json.loads(r.stdout) if r.returncode == 0 else {}
    except Exception:
        return {}
    return got if isinstance(got, dict) else {}


def masked(text, m):
    # The blanked text, when it differs from the original only by spaces in place of other characters.
    if not isinstance(m, str) or len(m) != len(text) or m.count(NL) != text.count(NL):
        return text
    return m if all(a == b or b == " " for a, b in zip(text, m)) else text


def real_delete(t, b, before=(), send_lines=(), nxt="", lead="", j=-1, later=()):
    # strong is the account itself, generic a users id path that still needs the id to be the signed in user.
    # t is the line, b the same line with strings blanked, lead the lines just before it with strings blanked.
    whole = t + NL + nxt
    if SDK[0].search(b):
        return "strong", False
    for r in SDK[1:]:
        m = r.search(b)
        if not m:
            continue
        # An admin delete names the user it deletes first. A command built from an options object never qualifies.
        a = first_arg(whole, m.end()) if t[m.end() - 1 : m.end()] == LP else whole[m.end() :]
        if self_expr(a):
            return "strong", False
    best = ""
    for m in ARGCALL.finditer(b):
        verb = m.group(1)
        post = verb.lower().endswith("post")
        best = better(best, hit(args(t, m.end()), post, not verb.startswith("@")))
    if best:
        return best, False
    for pat, post in ((METHOD_DEL, False), (METHOD_POST, True)):
        m = next((x for x in pat.finditer(t) if b[x.start()] == t[x.start()]), None)
        if not m:
            continue
        # The request is sent by a send call already open at the method, or by a send naming its variable.
        # A Retrofit HTTP annotation sends itself. Anything else proves nothing.
        ctx = lead + NL + b[: m.start()]
        v = REQVAR.search(b[: m.end()]) or DECLVAR.search(ctx)
        if b.lstrip().startswith("@HTTP"):
            ok = True
        elif open_send(ctx):
            ok = True
        elif v:
            vr = rx("~b" + re.escape(v.group(1)) + "~b")
            redo = rx("~b" + re.escape(v.group(1)) + "~s*~.~s*[A-Za-z]*[Mm]ethod~s*=" + LP + "?!=" + RP)
            # Sent after the method is set, with no later method change in between.
            sent = [k for k, x in send_lines if k > j and vr.search(x)]
            fresh = rx("~b" + re.escape(v.group(1)) + "~s*=" + LP + "?!=" + RP)
            urlchg = rx("~b" + re.escape(v.group(1)) + "~s*~.~s*<?url|URL>>~s*=" + LP + "?!=" + RP)
            ok = bool(sent) and not any(j < k < sent[0] for k, x in later if redo.search(x) or fresh.search(x))
            ok = ok and not any(urlchg.search(x) for k, x in later)
        else:
            ok = False
        if ok:
            # Only the request construction counts, never another url literal nearby.
            if v:
                own = rx(LP + "?<![.~w]" + RP + re.escape(v.group(1)) + "~s*<?:[^=]*>>?=" + LP + "?!=" + RP)
                touch = rx("~b" + re.escape(v.group(1)) + "<?~s*~.~s*<?url|URL>>>>?~s*=" + LP + "?!=" + RP)
                mine = [x for x in before if own.search(x)]
                # One plain construction, nothing else assigning the request or its url.
                srcs = [t] + mine if len(mine) == 1 and len([x for x in before if touch.search(x)]) == 1 else [t]
            else:
                srcs = [t]
            for x in srcs:
                best = better(best, hit(x, post, True))
    return best, True


DEADIF = rx("~bif~s*~" + LP + "?~s*<?false|0|NO>>~s*~" + RP + "?~s*<?~" + LB + "|$>>")
DEADPP = rx("^#if~s+<?0|false>>~s*$")
DEADWORD = rx("~b<?false|0>>~b")
EXITLINE = rx("^~s*<?return|throw>>~b[^;]*;?~s*$")
# A library call that sends the request it is handed. An app helper may drop the method.
LIBSEND = rx("~bfetch~s*~" + LP + "|~baxios<?~.[a-z]+>>?~s*~" + LP + "|~bAF~.request~s*~" + LP + "|~bAlamofire~.request~s*~" + LP + "|~bky<?~.[a-z]+>>?~s*~" + LP + "|~bdio~.<?request|delete>>~s*~" + LP + "|~$~.ajax~s*~" + LP)


def open_send(text):
    # A send call whose argument list is still open at the end of text.
    for m in reversed(list(LIBSEND.finditer(text))):
        rest = text[m.end() :]
        if rest.count(LP) - rest.count(RP) + (1 if m.group(0).rstrip().endswith(LP) else 0) > 0:
            return True
    return False


def real_lines(lines, region, full=None, masked_lines=None):
    # Each line of the region with its kind and the lines its path came from. A call is read from
    # masked_lines when given, where template text is blank, while its path is still read from lines.
    bl = blank_all(masked_lines if masked_lines is not None else lines)
    sends = []
    for j in region:
        if SEND.search(bl[j]):
            # A send spans its argument list, which may run on to the next lines.
            sends.append((j, NL.join(bl[j : j + 4])))
    later = [(j, bl[j]) for j in (full if full is not None else region)]
    out = []
    for n, j in enumerate(region):
        before = []
        for k in reversed(region[max(0, n - 3) : n]):
            if VERB.search(code(lines[k])):
                break
            before.append(k)
        t = code(lines[j])
        nxt = NL.join(code(lines[q]) for q in range(j + 1, min(len(lines), j + 4)))
        lead = NL.join(bl[k] for k in reversed(before))
        kind, wide = real_delete(t, bl[j][: len(t)], [code(lines[k]) for k in before], sends, nxt, lead, j, later)
        if kind:
            out.append((j, kind, [j] + before if wide else [j]))
    return out


TAILFALL = rx("~s*~?~?~s*" + LP + DQ + DQ + "|" + SQ + SQ + RP + "~s*$")
DECLVAR = rx("~b<?const|let|var|val>>~s+" + LP + "[A-Za-z_][A-Za-z0-9_]*" + RP + "[^=" + NL + "]*=" + LP + "?!=" + RP + "[^" + NL + "]*$")


# A Swift label or a Kotlin named argument in front of an argument value, and the request a method is set on.
LABELED = rx("^[A-Za-z_][A-Za-z0-9_]*~s*<?:|=>>" + LP + "?!=" + RP)
REQVAR = rx(LP + "[A-Za-z_][A-Za-z0-9_]*" + RP + "~s*~.~s*[A-Za-z]*[Mm]ethod~s*=" + LP + "?!=" + RP + "[^=]*$")


def params_of(t, op):
    # The parameter names, in order, of the declaration whose open paren is at column op.
    out = []
    for a in top_args(args(t, op + 1)):
        a = ANNOT.sub(" ", a)
        head = a.split(":", 1)[0] if ":" in a else a.split("=", 1)[0]
        ids = [x for x in IDENT.findall(head) if x not in ("_", "val", "var", "let", "inout", "final")]
        out.append(ids[-1] if ":" in a and ids else (ids[0] if ids else ""))
    return out


def top_args(a):
    # The arguments of a call, split at its own commas.
    out, depth, cur = [], 0, ""
    for ch in a:
        if ch in LP + "[" + LB:
            depth += 1
        elif ch in RP + "]" + RB:
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return out + [cur]


ANNOT = rx("@[A-Za-z_][A-Za-z0-9_.]*<?~s*~" + LP + "[^" + RP + "]*~" + RP + ">>?")


def opener(text):
    # The bracket still open at the end of text and its column, or an empty string.
    stack = []
    for k, ch in enumerate(text):
        if ch in LP + LB + LS:
            stack.append((ch, k))
        elif ch in RP + RB + RS and stack:
            stack.pop()
    return stack[-1] if stack else ("", -1)


def handed(cc, m, ctx=""):
    # A name that is called, handed to a call, or rendered as a JSX tag. A bare stored reference runs nothing.
    tail, head = cc[m.end() :].lstrip(), cc[: m.start()].rstrip()
    if tail[:1] == LP or tail[:2] in ("?" + LP, "!" + LP) or head.endswith(("::", "<")):
        return True
    # Inside an argument list, or a JSX attribute brace, possibly opened on an earlier line.
    before = ctx + NL + cc[: m.start()]
    o, k = opener(before)
    lead = before[:k].rstrip()
    if o == LP:
        # A call or a constructor, not a grouping parenthesis.
        return bool(lead) and (lead[-1].isalnum() or lead[-1] in "_" + RP + RS + ">?!")
    if o == LB:
        return lead.endswith("=")
    return False


def pdepth(c, k):
    return c[:k].count(LP) - c[:k].count(RP)


def scrub(line):
    s = STR.sub(DQ + DQ, line)
    i = s.find("//")
    return s if i < 0 else s[:i]


def indent(line):
    return len(line) - len(line.lstrip())


def is_label(text):
    t = text.strip()
    return t.endswith(":") and (
        t.startswith("case ") or t.startswith("case.") or t.startswith("default")
    )


def block(lines, i, col):
    # Lines of the brace block opened from column col of line i, a switch arm, an indented block, or line i.
    depth, started, out = 0, False, []
    for j in range(i, min(len(lines), i + 600)):
        text = scrub(lines[j])[col if j == i else 0 :]
        out.append(j)
        for ch in text:
            if ch == LB:
                depth, started = depth + 1, True
            elif ch == RB:
                depth -= 1
                if depth < 0 and not started:
                    return [i], True
                if started and depth == 0:
                    return out, True
        if not started:
            nxt = lines[j + 1].strip() if j + 1 < len(lines) else ""
            if not nxt.startswith(LB):
                break
    if started:
        return out, False
    head = scrub(lines[i])
    if is_label(head):
        out, depth = [i], 0
        for j in range(i + 1, min(len(lines), i + 600)):
            text = scrub(lines[j])
            if depth == 0 and (is_label(text) or text.strip().startswith(RB)):
                return out, True
            depth += text.count(LB) - text.count(RB)
            out.append(j)
        return out, False
    if head.rstrip().endswith(":"):
        ind, out = indent(lines[i]), [i]
        for j in range(i + 1, min(len(lines), i + 600)):
            if lines[j].strip() and indent(lines[j]) <= ind:
                break
            out.append(j)
        return out, True
    return [i], True


def fn_pats(n):
    # The last pattern is the method head that body_def follows to its brace.
    return [
        rx("~b<?func|fun|function|def|fn|sub>>~s+" + GEN + REC + n + "~b"),
        rx("^~s*" + MODS + n + "~s*" + GEN + "~" + LP + "[^;]*~" + RP + "[^;=]*=>"),
        rx(
            "~b"
            + n
            + "~s*[:=]~s*<?async~s*>>?<?function~b|~"
            + LP
            + "[^=;]*=>|[A-Za-z_][A-Za-z0-9_]*~s*=>|~"
            + LB
            + ">>"
        ),
        rx("^~s*" + LP + MODS + RP + n + "~s*" + GEN + "~" + LP),
    ]


def body_def(lines, cl, i, head, js):
    # A method head whose brace body opens on the same line, the next line, or after a multi line parameter list.
    m = head.search(cl[i])
    if not m:
        return None
    words = m.group(1).split()
    if any(w in CTRL for w in words) or (not words and not js):
        return None
    depth, j, col = 0, i, m.end() - 1
    while j < len(lines) and j < i + 10:
        text = cl[j]
        k = col if j == i else 0
        while k < len(text):
            ch = text[k]
            if ch == LP:
                depth += 1
            elif ch == RP:
                depth -= 1
                if depth == 0:
                    rest = text[k + 1 :]
                    cut = rest.find(LB)
                    tail = rest if cut < 0 else rest[:cut]
                    if any(x in tail for x in ";=" + LP + RP + RB):
                        return None
                    if cut >= 0:
                        return j, k + 1 + cut
                    for q in range(j + 1, min(len(lines), j + 3)):
                        s = cl[q].strip()
                        if not s:
                            continue
                        return (q, cl[q].find(LB)) if s.startswith(LB) else None
                    return None
            elif ch in ";" + LB + RB:
                return None
            k += 1
        j += 1
    return None


def def_at(lines, cl, i, pats, js):
    m = pats[0].search(cl[i])
    if m:
        return i, m.start()
    d = body_def(lines, cl, i, pats[-1], js)
    if d:
        return d
    for pat in pats[1:-1]:
        m = pat.search(cl[i])
        if m and pdepth(cl[i], m.start()) <= 0:
            return i, m.start()
    return None


def val_defs(n):
    return [
        rx(
            "~b<?let|var|val|const|final|static|readonly|case>>~b[^=]*?~b"
            + n
            + "~b~s*<?:[^=]*>>?="
            + LP
            + "?!="
            + RP
        ),
        rx("~b<?let|var|val>>~s+" + n + "~s*:[^=]*~" + LB),
        rx("~b<?self|this>>~s*~.~s*" + n + "~s*=" + LP + "?!=" + RP),
        rx("^~s*" + n + "~s*[:=]" + LP + "?!=" + RP + "~s*~S"),
        rx("^~s*" + n + "~s*[:=]~s*$"),
    ]


def typed_decl(n):
    # A typed declaration with no value on its line, such as a Kotlin val read through a getter.
    return rx("~b<?let|var|val|const>>~s+" + n + "~s*:" + LS + "^=~" + LB + RS + "*$")


def skip_back(c, j):
    # From a closing paren or bracket at j, the index just before its opener.
    depth = 0
    while j >= 0:
        if c[j] in RP + RS:
            depth += 1
        elif c[j] in LP + LS:
            depth -= 1
            if depth == 0:
                return j - 1
        j -= 1
    return -1


def receiver(c, k):
    # Leftmost name of the dotted chain ending at column k. None means a bare call, ? an unnamed receiver.
    root = None
    while True:
        j = k
        if j < 0 or c[j] != ".":
            return root
        j -= 1
        if j >= 0 and c[j] in "?!":
            j -= 1
        while j >= 0 and c[j] in RP + RS:
            j = skip_back(c, j)
            if j >= 0 and c[j] in "?!":
                j -= 1
        e = j + 1
        while j >= 0 and (c[j].isalnum() or c[j] == "_"):
            j -= 1
        ident = c[j + 1 : e]
        if not ident:
            return "?"
        root, k = ident, j


def calls(c):
    out = []
    for m in CALL.finditer(c):
        name, q = m.group(1), m.end()
        if q < len(c) and c[q] in "?!":
            q += 1
        while q < len(c) and c[q] == " ":
            q += 1
        if q >= len(c) or c[q] != LP:
            continue
        s = m.start()
        if s > 0 and (c[s - 1] in chr(35) + chr(64) or c[s - 1].isalnum() or c[s - 1] == "_"):
            continue
        if name in CTRL or name.startswith("__"):
            continue
        w = re.search("([A-Za-z_]+)[ " + TAB + "]+$", c[max(0, s - 40) : s])
        if w and (w.start() > 0 or s <= 40) and w.group(1) in DEFKW:
            continue
        r = q + 1
        while r < len(c) and c[r] == " ":
            r += 1
        out.append((name, receiver(c, s - 1), r < len(c) and c[r] == DQ))
    return out


def allowed(name, root, lit, apptypes):
    # A call that needs no definition in the app because it is clearly the platform.
    if HOOK.search(name):
        return True
    if root is None or root in ("self", "this", "super"):
        return name in BUILTIN or (name[0].isupper() and name not in apptypes)
    if root == "?" or root in FW_ROOTS or (root, name) in ACCT_SDK:
        return True
    if root[0].isupper() and root not in apptypes:
        return True
    return (name in HTTP and lit) or name in STD_MEMBERS


def next_code(cl, j):
    for q in range(j + 1, min(len(cl), j + 6)):
        if cl[q].strip():
            return q
    return None


def cont(cl, j):
    # Line j and the lines it runs on to until its brackets close. None when it never ends.
    out, depth = [], 0
    for q in range(j, min(len(cl), j + 30)):
        t = cl[q]
        out.append(q)
        depth += sum(t.count(ch) for ch in LP + LS + LB) - sum(t.count(ch) for ch in RP + RS + RB)
        s = t.rstrip()
        if s.strip() and depth <= 0 and not s.endswith(("=", "+", ",", LP, "?", ":")):
            return out
    return None


def value_lines(cl, i, col):
    # The lines that hold the value a declaration names. None when no value can be found.
    if not cl[i][col:].rstrip().endswith("="):
        return []
    q = next_code(cl, i)
    if q is None:
        return None
    return cont(cl, q)


def getter_lines(cl, i):
    q = next_code(cl, i)
    if q is None or not GETTER.match(cl[q]):
        return []
    s = cl[q].rstrip()
    if s.endswith("="):
        r = next_code(cl, q)
        rest = cont(cl, r) if r is not None else None
        return None if rest is None else [q] + rest
    return cont(cl, q)


def decl_ref(c, m, before):
    # An occurrence that declares the entry point rather than using it.
    if ENUMCASE.search(before) or is_label(c) or IMPORTISH.search(c):
        return True
    if OBJC_DEF.match(before):
        return True
    rest = c[m.end() :].lstrip()
    if not rest.startswith(LP) or not WORDS_ONLY.fullmatch(before):
        return False
    after = c[m.end() :].lstrip()[len(args(rest, 1)) + 2 :].lstrip()
    if SIG_TAIL.match(after):
        return True
    words = set(before.split())
    return after.startswith(";") and bool(words) and not (words & NOT_TYPE)


def main():
    try:
        with open(sys.argv[1], encoding="utf-8", errors="replace") as fh:
            paths = [p for p in fh.read().split(NL) if p]
    except OSError:
        print("UNSURE")
        return
    src, clean, nocom, where, total, apptypes, typefiles = {}, {}, {}, {}, 0, set(), {}
    skipped, masks, mnocom = False, tpl_masks(paths), {}
    for p in paths:
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        total += len(text)
        if total > MAX_BYTES:
            print("UNSURE")
            return
        if max((len(x) for x in text.split(NL)), default=0) > MAX_LINE:
            # A minified file cannot be followed, so nothing reached through it is vouched for.
            skipped = True
            continue
        src[p] = text.split(NL)
        nocom[p] = uncomment(text, p.endswith(NEST_EXT)).split(NL)
        # Template text never runs, so a directive, a call or a use that starts in it proves nothing.
        mt = masked(text, masks.get(p))
        mnocom[p] = nocom[p] if mt is text else uncomment(mt, p.endswith(NEST_EXT)).split(NL)
        clean[p] = [scrub(x) for x in src[p]]
        for i, c in enumerate(clean[p]):
            for t in set(IDENT.findall(c)):
                where.setdefault(t, []).append((p, i))
            for m in TYPEDEF.finditer(c):
                apptypes.add(m.group(1))
                typefiles.setdefault(m.group(1), set()).add(p)
    state = {"unsure": skipped}
    frontier, called, defined, ev, called_at = set(), [], set(), [], []

    def evidence(p, region, who=None):
        # Weighed once everything is reached. who is the name and head of a definition found by name.
        ev.append((p, list(region), who))

    def harvest(p, region, scoped):
        # Names a region uses. A local declared before its first use, or an argument label, is never chased elsewhere.
        own = {}
        if scoped:
            for j in region[1:]:
                for m in LOCAL.finditer(clean[p][j]):
                    own.setdefault(m.group(1), j)
            first = {}
            for j in region[1:]:
                for t in IDENT.findall(clean[p][j]):
                    first.setdefault(t, j)
            for t, d in list(own.items()):
                if first.get(t, d) < d:
                    del own[t]
        for j in region:
            c = clean[p][j]
            labels = set(m.start(1) for m in LABEL.finditer(c))
            for m in IDENT.finditer(c):
                t = m.group(0)
                member = c[: m.start()].rstrip().endswith(".")
                if t not in STOP and (t not in own or member) and m.start() not in labels:
                    frontier.add(t)
            for name, root, lit in calls(c):
                if name in own:
                    continue
                called.append((name, root, lit))
                called_at.append((name, root, p, j))
                platform = root == "?" or root in FW_ROOTS or (
                    root is not None and root[0].isupper() and root not in apptypes
                )
                if name in STOP and not name[0].isupper() and not platform:
                    frontier.add(name)

    anchored, seen, entry, own, entry_defs = False, set(), set(), {}, {}
    for p, lines in src.items():
        js = p.endswith(JS_EXT)
        for i, line in enumerate(lines):
            if not TRIG.search(line):
                continue
            # A deleting function, or a switch arm labelled with the deletion, is where the path starts.
            fn = is_label(clean[p][i]) and "deleteAccount" in clean[p][i]
            if fn:
                entry.update(t for t in IDENT.findall(clean[p][i]) if "deleteAccount" in t)
            anchored = anchored or fn
            names = set(t for t in IDENT.findall(clean[p][i]) if "deleteAccount" in t) if fn else set()
            for t in IDENT.findall(clean[p][i]):
                if "deleteAccount" in t and def_at(lines, clean[p], i, fn_pats(re.escape(t)), js):
                    anchored = fn = True
                    entry.add(t)
                    names.add(t)
                    entry_defs[t] = entry_defs.get(t, 0) + 1
            region, ok = block(lines, i, 0)
            if fn:
                own.setdefault(p, set()).update(region)
            state["unsure"] = state["unsure"] or not ok
            evidence(p, region, (None, names))
            harvest(p, region, fn)
    if not anchored:
        print("UNSURE")
        return
    dbg_memo, reach_memo, enc_memo, units_memo, scl_memo, work = {}, {}, {}, {}, {}, [0]
    depth_memo = {}

    def spend():
        # A global work budget. Past it nothing is vouched for, so the verdict is UNSURE.
        work[0] += 1
        if work[0] > WORK_MAX:
            raise Budget()

    def scl(p):
        if p not in scl_memo:
            scl_memo[p] = [scrub(x) for x in mnocom[p]]
        return scl_memo[p]

    def debug_lines(p):
        # Lines a Release build may never run. Debug and simulator conditions, previews, dev only branches.
        if p in dbg_memo:
            return dbg_memo[p]
        out, stack, lines, cl = set(), [], nocom[p], scl(p)
        for j, raw in enumerate(lines):
            t = mnocom[p][j].strip()
            # Each frame holds whether the current branch is excluded, and whether an else would surely run in Release.
            if t.startswith("#if"):
                cond = t[3:]
                hit = dbg_mentions(cond)
                stack.append([hit, not hit or dbg_exact(cond)])
            elif t.startswith("#elseif") and stack:
                cond, f = t[7:], stack[-1]
                f[0] = dbg_mentions(cond) or not f[1]
                f[1] = f[1] and (not dbg_mentions(cond) or dbg_exact(cond))
            elif t.startswith("#else") and stack:
                stack[-1][0] = not stack[-1][1]
            elif t.startswith("#endif") and stack:
                stack.pop()
            elif any(f[0] for f in stack):
                out.add(j)
            if DEVFLAG.search(cl[j]):
                out.update(dev_extent(cl, j))
            heads = []
            if t.startswith("#Preview"):
                heads.append(raw.find("#Preview"))
            m = TYPEDECL2.search(cl[j])
            if m and "PreviewProvider" in raw:
                heads.append(m.start())
            m = DEVIF.search(cl[j])
            if m:
                heads.append(m.start())
            if DEVAND.search(cl[j]):
                out.add(j)
            if t.startswith("@Preview"):
                for q in range(j, min(len(lines), j + 4)):
                    if "fun " in lines[q]:
                        out.update(block(lines, q, lines[q].find("fun "))[0])
                        break
            for col in heads:
                out.update(block(lines, j, col)[0])
        dbg_memo[p] = out
        return out

    def span(p, j, col):
        # The lines a declaration opened at column col of line j covers, and whether its end was found.
        region, ok = block(nocom[p], j, col)
        if len(region) == 1 and scl(p)[j].rstrip().endswith(("=", "=>", LP)):
            more = cont(scl(p), j)
            region, ok = (more, ok) if more is not None else ([j], False)
        return set(region), ok

    def units_on(p, j):
        # Every type, component, function or computed property declared on line j.
        if (p, j) in units_memo:
            return units_memo[(p, j)]
        c, js, out = scl(p)[j], p.endswith(JS_EXT), []
        pats = [(TYPEDECL2, "type"), (FUNCKW, "func"), (GOFUNC, "func")]
        if js:
            pats += [(JSCOMP, "type"), (JSFN, "func")]
        if p.endswith(".swift"):
            pats.append((SWIFTVAR, "var"))
        for pat, kind in pats:
            for m in pat.finditer(c):
                region, ok = span(p, j, m.start())
                out.append((m.group(1), j, m.start(), kind, region, ok, brace_end(p, j, m.start(), region)))
        m = METHODHEAD.match(c)
        words = set(m.group(1).split()) if m else set()
        if m and m.group(2) not in CTRL and not words & (CTRL | NOT_TYPE):
            d = body_def(nocom[p], scl(p), j, METHODHEAD, js)
            if d:
                region, ok = block(nocom[p], d[0], d[1])
                region = set(range(j, d[0])) | set(region)
                out.append((m.group(2), j, m.start(2), "func", region, ok, brace_end(p, d[0], d[1], region)))
            elif words:
                a = ARROWHEAD.match(c)
                if a:
                    r = cont(scl(p), j)
                    region = set(r or [j])
                    out.append((a.group(2), j, a.start(2), "func", region, r is not None, (max(region), FAR)))
        # One unit per name, so a head two patterns both match is never its own parent.
        uniq = []
        for u in out:
            if all(x[0] != u[0] for x in uniq):
                uniq.append(u)
        units_memo[(p, j)] = uniq
        return uniq

    def brace_end(p, j, col, region):
        # Where the brace body opened after column col of line j closes, past any parameter list.
        # A unit with no brace body ends with its last line.
        cl, depth, par, last = scl(p), 0, 0, max(region) if region else j
        for q in range(j, min(len(cl), last + 1)):
            t = cl[q]
            for k in range(col if q == j else 0, len(t)):
                ch = t[k]
                if ch == LP and not depth:
                    par += 1
                elif ch == RP and not depth:
                    par = max(0, par - 1)
                elif ch == LB and not par:
                    depth += 1
                elif ch == RB and depth:
                    depth -= 1
                    if not depth:
                        return (q, k)
        return (last, FAR)

    def brace_rows(p):
        # Per line, the open braces at its start. Each is its opener text, the code just before the brace.
        if p in depth_memo:
            return depth_memo[p]
        cl, stack, rows, prev = scl(p), [], [], ""
        for t in cl:
            rows.append(tuple(stack))
            for k, ch in enumerate(t):
                if ch == LB:
                    stack.append(t[:k].strip() or prev)
                elif ch == RB and stack:
                    stack.pop()
            if t.strip():
                prev = t.strip()
        depth_memo[p] = rows
        return rows

    def held_by_value(p, i, col):
        # True when the innermost open brace is a value, an object literal or a stored closure, not code.
        stack, t, cl = list(brace_rows(p)[i]), scl(p)[i], scl(p)
        prev = next((cl[q].strip() for q in range(i - 1, -1, -1) if cl[q].strip()), "")
        for k, ch in enumerate(t[:col]):
            if ch == LB:
                stack.append(t[:k].strip() or prev)
            elif ch == RB and stack:
                stack.pop()
        stack = [h for h in stack if not NSHEAD.match(h)]
        if not stack:
            return False
        h = stack[-1]
        if h.count(LP) > h.count(RP):
            # A closure handed to a call as an argument is code, like a trailing closure.
            return False
        return h == "" or h.endswith(VALUE_TAIL) or bool(VALUE_WORD.search(h))

    def enclosing(p, i, col=FAR):
        # The innermost unit whose body holds column col of line i, by brace position, not by line.
        # None at the top level. OPAQUE when braces hold the position but no unit was understood.
        key = (p, i, col)
        if key in enc_memo:
            return enc_memo[key]
        spend()
        res, pos = None, (i, col)
        for j in range(i, max(-1, i - 4000), -1):
            for u in sorted(units_on(p, j), key=lambda x: -x[2]):
                if (u[1], u[2]) < pos <= u[6]:
                    res = u
                    break
            if res:
                break
        if res is None and held_by_value(p, i, min(col, len(scl(p)[i]))):
            res = OPAQUE
        enc_memo[key] = res
        return res

    def is_entry(p, u):
        name, j, col, kind = u[0], u[1], u[2], u[3]
        # A JS root component is a function. Elsewhere only a type with the entry name counts.
        if name in ENTRYNAMES and (kind == "type" or p.endswith(JS_EXT)):
            return True
        if kind == "type":
            head = " ".join(src[p][max(0, j - 3) : j + 1])
            return bool(MAINATTR.search(head) or ENTRYBASE.search(scrub(src[p][j])))
        return kind == "func" and name == "main" and enclosing(p, j, col) is None

    def overrides(p, j):
        if OVERRIDE.search(scl(p)[j]):
            return True
        k = j - 1
        while k >= 0 and k > j - 4 and nocom[p][k].strip().startswith("@"):
            if OVERRIDE.search(scl(p)[k]):
                return True
            k -= 1
        return False

    def preds(p, u):
        # What makes unit u run. Each reference outside it, and for a framework called member, its type.
        name, j, col, kind, region = u[:5]
        out = []
        if kind in ("func", "var"):
            par = enclosing(p, j, col)
            life = LIFE_SWIFT if p.endswith(".swift") else LIFE_JS if p.endswith(JS_EXT) else set()
            if isinstance(par, tuple) and par[3] == "type" and (name in life or overrides(p, j)):
                out.append((p, par))
        pat = rx("~b" + re.escape(name) + "~b")
        for q, k in where.get(name, []):
            spend()
            if TESTPATH.search(q) or k in debug_lines(q) or k in dead_file(q):
                continue
            c = scl(q)[k]
            if IMPORTISH.search(c) or EXPORTREF.search(c):
                continue
            for m in pat.finditer(c):
                if q == p and (j, col) < (k, m.start()) <= u[6]:
                    continue
                if any(x[0] == name and x[2] <= m.start() and DECLGAP.fullmatch(c[x[2] : m.start()]) for x in units_on(q, k)):
                    continue
                if kind == "func" and not handed(c, m, NL.join(scl(q)[max(0, k - 6) : k])):
                    continue
                out.append((q, enclosing(q, k, m.start())))
        return out

    def reach(p, u):
        # A unit counts when a chain of references leads to an app entry point or to top level code.
        # Searched once over the reference graph. A unit found unreachable stays unreachable for the run.
        k0 = (p, u[1], u[2])
        if k0 in reach_memo:
            return reach_memo[k0]
        todo, met, got = [(p, u)], {k0}, False
        while todo and not got:
            q, v = todo.pop()
            spend()
            if not v[5]:
                continue
            if is_entry(q, v):
                got = True
                break
            for r, w in preds(q, v):
                if w is OPAQUE:
                    state["unsure"] = True
                    continue
                if w is None:
                    got = True
                    break
                kw = (r, w[1], w[2])
                if reach_memo.get(kw) is True:
                    got = True
                    break
                if kw in met or kw in reach_memo:
                    continue
                met.add(kw)
                todo.append((r, w))
        if got:
            reach_memo[k0] = True
        else:
            for kw in met:
                reach_memo[kw] = False
        return got

    def nested(p, region):
        # Lines of a function declared inside the region after its own head. They run only when called.
        out, head, rs = set(), False, set(region)
        for j in region:
            m = None if j in out else (FUNCKW.search(clean[p][j]) or JSFN.search(clean[p][j]))
            if not m:
                continue
            if head:
                out.update(q for q in block(src[p], j, m.start())[0] if q in rs)
            head = True
        return out

    def owner_type(p, d):
        # The type a definition sits in, by the nearest enclosing type declaration.
        i, col = d
        m = TYPEDEF.search(clean[p][i][:col])
        if m:
            return m.group(1)
        ind = indent(src[p][i])
        for k in range(i - 1, -1, -1):
            m = TYPEDEF.search(clean[p][k])
            if m and indent(src[p][k]) < ind:
                return m.group(1)
        return None

    def typed_as(root):
        # Types a variable is declared or built as. Empty when unknown.
        pats = (rx("~b" + re.escape(root) + "~s*:~s*" + LP + "[A-Z][A-Za-z0-9_]*" + RP),
                rx("~b" + re.escape(root) + "~s*=~s*" + LP + "[A-Z][A-Za-z0-9_]*" + RP + "~s*~" + LP))
        out = set()
        for q, k in where.get(root, []):
            for pat in pats:
                out.update(m.group(1) for m in pat.finditer(clean[q][k]))
        return out

    def callee_ok(name, p, d, region):
        # A definition found by name gives proof only when a call outside it can land there.
        rs, owner = set(region), owner_type(p, d)
        for nm, rt, q, j in called_at:
            if nm != name or (q == p and j in rs):
                continue
            if not release_use(q, j, max(0, clean[q][j].find(nm))):
                continue
            if not rt or rt in ("?", "self", "this", "super"):
                return True
            types = {rt} if rt[0].isupper() else typed_as(rt)
            if not types or owner in types:
                return True
        # Nothing outside calls it, so it never runs. A helper declared and never called proves nothing.
        return False

    def enclosing_fn(q, k, col):
        # The function whose body holds column col of line k, with its parameter names in order.
        for kk in range(k, max(-1, k - 300), -1):
            for m in list(FUNCKW.finditer(clean[q][kk])) + list(JSFN.finditer(clean[q][kk])):
                if kk == k and m.start() >= col:
                    continue
                if k not in block(src[q], kk, m.start())[0]:
                    continue
                t = NL.join(clean[q][kk : kk + 8])
                op = t.find(LP, m.end(1))
                return m.group(1), params_of(t, op) if op >= 0 else [], kk
        return None

    def self_value(q, k, f, arg):
        # A local of function f, set before line k to the id of the signed in user and to nothing else.
        if not f:
            return False
        pat = rx("~b" + re.escape(arg) + "~s*<?:[^=]*>>?=" + LP + "?!=" + RP + "~s*" + LP + ".*" + RP + "$")
        dbg, seen_one = debug_lines(q), False
        for kk in range(f[2], k + 1):
            m = pat.search(scrub(nocom[q][kk]))
            if not m:
                continue
            # A declaration under a debug branch, or any value that is not the user id, means the id is unclear.
            if kk in dbg or not self_expr(m.group(1)):
                return False
            seen_one = True
        return seen_one

    def reassigned(q, k, f, arg):
        # The name is assigned in f before line k to a value that is not the user id.
        if not f:
            return False
        pat = rx("~b" + re.escape(arg) + "~s*<?:[^=]*>>?=" + LP + "?!=" + RP + "~s*" + LP + ".*" + RP + "$")
        for kk in range(f[2], k + 1):
            m = pat.search(scrub(nocom[q][kk]))
            if m and not self_expr(m.group(1)):
                return True
        return False

    def self_flow(name, idx, depth, seen):
        # Some Release call of name passes the id of the signed in user as argument idx,
        # directly, through a local set to it, or through a parameter of its caller.
        if depth > 4 or (name, idx) in seen:
            return False
        seen.add((name, idx))
        pat = rx("~b" + re.escape(name) + "~s*[?!]?~s*~" + LP)
        for q, k in where.get(name, []):
            if TESTPATH.search(q) or k in debug_lines(q):
                continue
            c = clean[q][k]
            if def_at(src[q], clean[q], k, fn_pats(re.escape(name)), q.endswith(JS_EXT)):
                continue
            for m in pat.finditer(c):
                al = top_args(args(c, m.end()))
                if idx >= len(al) or not release_use(q, k, m.start()):
                    continue
                a = al[idx].strip()
                lm = LABELED.match(a)
                a = a[lm.end() :].strip() if lm else a
                f = enclosing_fn(q, k, m.start())
                # A local named like the user id but set to something else is not the user id.
                if self_expr(a) and not (IDENT.fullmatch(a) and reassigned(q, k, f, a)):
                    return True
                if not IDENT.fullmatch(a):
                    continue
                if self_value(q, k, f, a):
                    return True
                if f and a in f[1] and self_flow(f[0], f[1].index(a), depth + 1, seen):
                    return True
        return False

    def slot_ok(p, j, near, head, fname):
        # The id slot of the users path on line j is the signed in user, by a local or by the caller.
        slots = []
        for k in near:
            for x in path_strings(code(nocom[p][k])):
                ss = segs(x)
                if acct_kind(ss) or del_kind(ss):
                    slots.extend(re.findall(LB + LP + "[A-Za-z_][A-Za-z0-9_]*" + RP + RB, x))
                    slots.extend(re.findall(re.escape(BS + LP) + LP + "[A-Za-z_][A-Za-z0-9_]*" + RP + re.escape(RP), x))
        if not slots:
            return False
        f = enclosing_fn(p, j, len(clean[p][j]))
        for sl in slots:
            if self_value(p, j, f, sl):
                return True
            if head is not None and sl in head and self_flow(fname, head.index(sl), 0, set()):
                return True
            if head is None and f and sl in f[1] and self_flow(f[0], f[1].index(sl), 0, set()):
                return True
        return False

    dead_memo = {}

    def dead_file(p):
        # Lines that may never run. Any #if naming false or 0, any if false block and its whole line,
        # and any text between triple quotes. Wider than exact on purpose, so doubt fires the finding.
        if p in dead_memo:
            return dead_memo[p]
        out, stack, inside = set(), [], False
        for j, raw in enumerate(nocom[p]):
            t = mnocom[p][j].strip()
            if raw.count(DQ * 3):
                out.add(j)
                if raw.count(DQ * 3) % 2:
                    inside = not inside
            elif inside:
                out.add(j)
            if t.startswith("#if"):
                bare = bool(DEADPP.match(t))
                stack.append("dead" if bare else ("all" if DEADWORD.search(t[3:]) else ""))
                if stack[-1]:
                    out.add(j)
            elif t.startswith("#el") and stack:
                stack[-1] = "" if stack[-1] == "dead" else stack[-1]
                out.add(j)
            elif t.startswith("#endif") and stack:
                stack.pop()
            elif any(stack):
                out.add(j)
            m = DEADIF.search(clean[p][j])
            if m:
                out.update(block(src[p], j, m.start())[0])
                out.add(j)
            c = clean[p][j]
            if EXITLINE.match(c) and pdepth(c, len(c)) == 0 and c.count(LB) <= c.count(RB) and c.count("[") <= c.count("]"):
                ind = indent(src[p][j])
                for q in range(j + 1, len(src[p])):
                    if not src[p][q].strip():
                        continue
                    if indent(src[p][q]) < ind or src[p][q].strip().startswith((RB, "case ", "default", "#endif", "#else")):
                        break
                    out.add(q)
        dead_memo[p] = out
        return out

    def dead_at(p, i, col):
        return i in dead_file(p)

    def dead_lines(p, region):
        return dead_file(p) & set(region)

    def proven():
        # A real deletion in Release code the deletion reaches. A users id path also needs the id of the user.
        for p, region, who in ev:
            # An anchor counts only for a deleting function some Release code uses. Any other anchor proves nothing.
            if who[0] is None and not (who[1] & live_entry):
                continue
            if who[0] is None and any(entry_defs.get(n, 0) > 1 for n in who[1]):
                continue
            if who[0] is not None and not callee_ok(who[0], p, who[1], region):
                continue
            head = None
            if who[0] is not None:
                t = NL.join(clean[p][who[1][0] : who[1][0] + 8])
                op = t.find(LP, who[1][1])
                head = params_of(t, op) if op >= 0 else []
            skip = debug_lines(p) | nested(p, region) | dead_lines(p, region)
            for j, kind, near in real_lines(nocom[p], [j for j in region if j not in skip], region, mnocom[p]):
                if kind == "strong":
                    return True
                if slot_ok(p, j, near, head, who[0]):
                    return True
        return False

    def release_use(p, i, col):
        # A use counts only when a Release build can reach it. Unclear reachability never counts.
        if i in debug_lines(p) or dead_at(p, i, col):
            return False
        enc = enclosing(p, i, col)
        if enc is OPAQUE:
            state["unsure"] = True
            return False
        if enc is None:
            return True
        return reach(p, enc)

    # The entry point must be used somewhere, as a call or an action handed to a control. A dead one proves nothing.
    # Every file holding a use, or the deletion itself, is read in full, so no branch around the use is skipped.
    used, full = False, set(own)
    live_entry = set()
    for name in sorted(entry):
        pat = rx("~b" + re.escape(name) + "~b")
        for p, i in where.get(name, []):
            if i in own.get(p, ()) or TESTPATH.search(p):
                continue
            cc = scrub(mnocom[p][i])
            for m in pat.finditer(cc):
                if decl_ref(cc, m, cc[: m.start()]):
                    continue
                if def_at(src[p], clean[p], i, fn_pats(re.escape(name)), p.endswith(JS_EXT)):
                    continue
                if not handed(cc, m, NL.join(scrub(mnocom[p][x]) for x in range(max(0, i - 6), i))):
                    continue
                # Any use site file is read in full for weak paths. Only a Release reachable use clears the deletion.
                full.add(p)
                try:
                    live = release_use(p, i, m.start())
                except Budget:
                    print("UNSURE")
                    return
                if not live:
                    continue
                used = True
                live_entry.add(name)
                full.add(p)
                break
    early = []
    for p in sorted(full):
        # Scoped, so a name declared in the file resolves to the file itself, which is read anyway.
        region = [0] + list(range(len(src[p])))
        early.extend((p, j) for j in region)
        harvest(p, region, True)
    # Nothing weak reached is still reported, but a deletion nothing uses is never called clean.
    state["unsure"] = state["unsure"] or not used
    held = set(full)
    ios = any(q.endswith((".swift",) + UNPARSED_EXT) for q in full)

    def settle(held, seen, called):
        # Every file the deletion reaches, the files holding the types it names, and the files those import.
        # A weak token anywhere in them is weak. A name that may land in code this does not parse is unsure.
        files = set(held)
        for t in seen:
            files.update(q for q in typefiles.get(t, ()) if not TESTPATH.search(q))
        for q in sorted(files):
            if q.endswith(JS_EXT + (".dart",)):
                for m in JSIMPORT.finditer(" ".join(nocom[q])):
                    base = os.path.normpath(os.path.join(os.path.dirname(q), m.group(1)))
                    hits = [base + e for e in JS_TRY if base + e in src]
                    if hits:
                        files.add(hits[0])
                    elif not os.path.exists(base) and not any(os.path.exists(base + e) for e in JS_TRY):
                        state["unsure"] = True
        names = set(seen)
        for nm, rt, lit in called:
            names.add(nm)
            if rt and rt not in ("?", "self", "this", "super"):
                names.add(rt)
        for t in names:
            for q, k in where.get(t, []):
                if q.endswith(UNPARSED_EXT) or (ios and q.endswith(".java")):
                    state["unsure"] = True
        for nm, rt, lit in called:
            if nm in defined:
                continue
            head = rx(DEFHEAD_KW + re.escape(nm) + "~b")
            if any(head.search(clean[q][k]) for q, k in where.get(nm, []) if not q.endswith(UNPARSED_EXT)):
                state["unsure"] = True
        for q in sorted(files):
            for j, line in enumerate(nocom[q]):
                if BRIDGE.search(line):
                    state["unsure"] = True
                if WEAK.search(LAYOUT.sub(" ", line)):
                    return q, j
        return None

    for hop in range(MAX_HOPS):
        names = sorted(t for t in frontier if t not in seen)
        seen.update(names)
        if len(seen) > MAX_NAMES:
            print("UNSURE")
            return
        frontier.clear()
        reached, early = early, []
        for name in names:
            n = re.escape(name)
            vpats, fpats = val_defs(n), fn_pats(n)
            closure = rx(
                "~b<?let|var|val|lateinit var>>~s+"
                + n
                + "~s*:[^=~"
                + LB
                + "]*" + LP + "?:->|=>" + RP + "[^=~"
                + LB
                + "]*$"
            )
            bound = rx("~b" + n + "~s*[:=]")
            for p, i in where.get(name, []):
                c = clean[p][i]
                lead = rx("~b" + n + "~b").split(c, 1)[0].split()
                if lead and lead[-1] in TYPEKW:
                    continue
                if closure.search(c):
                    state["unsure"] = True
                    continue
                if bound.search(c) and "mailto:" in src[p][i]:
                    reached.append((p, i))
                d = def_at(src[p], clean[p], i, fpats, p.endswith(JS_EXT))
                scoped = d is not None
                extra = []
                if not d:
                    for pat in vpats:
                        m = pat.search(c)
                        if m:
                            d = (i, m.start())
                            extra = value_lines(clean[p], i, m.start())
                            break
                if not d:
                    m = typed_decl(n).search(c)
                    if m:
                        extra = getter_lines(clean[p], i)
                        if extra != []:
                            d = (i, m.start())
                if extra is None:
                    # A value that cannot be found is never vouched for.
                    state["unsure"] = True
                    extra = []
                if not d:
                    continue
                defined.add(name)
                region, ok = block(src[p], d[0], d[1])
                region = region + [q for q in extra if q not in region]
                if d[0] != i:
                    region = list(range(i, d[0])) + region
                k = region[0]
                while k > 0 and k > region[0] - 5 and src[p][k - 1].strip().startswith("@"):
                    k -= 1
                region = list(range(k, region[0])) + region
                state["unsure"] = state["unsure"] or not ok
                reached.extend((p, j) for j in region)
                evidence(p, region, (name, d))
                harvest(p, region, scoped)
        held.update(p for p, j in reached)
        for p, j in reached:
            if WEAK.search(LAYOUT.sub(" ", src[p][j])):
                print("WEAK" + TAB + p + TAB + str(j + 1))
                return
        if not (frontier - seen):
            if any(
                nm not in defined and not allowed(nm, rt, lit, apptypes)
                for nm, rt, lit in called
            ):
                state["unsure"] = True
            weak = settle(held, seen, called)
            if weak:
                print("WEAK" + TAB + weak[0] + TAB + str(weak[1] + 1))
                return
            # CLEAN needs a real deletion call in what the deletion reaches, not just nothing weak found.
            # A users id path counts only when the deletion also names the signed in user.
            try:
                real = proven()
            except Budget:
                real = False
            print("CLEAN" if real and not state["unsure"] else "UNSURE")
            return
    print("UNSURE")


main()
DELPY
  )" "$FILELIST" 2>/dev/null || echo UNSURE
  }
  # An account, user or me path ending in deactivate, a bare /deactivate, or a deactivateAccount style call.
  DEL_ACCT_DEACT_RE='(accounts?|users?|me|profile|self|members?)/deactivate|["'"'"'`]/?(api/)?(v[0-9]+/)?deactivate["'"'"'`?/]|deactivate(Account|User|Me|Profile)'
  if grep_has 'deleteAccount|delete account'; then
    # The deleting file, then the code the deletion calls across files, then an account deactivation endpoint or a deletion mailto.
    # Where the calls cannot be followed, any mailto: or deactivate counts, as before.
    DEL_WEAK="$(tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIl -e 'deleteAccount|delete account' 2>/dev/null | tr '\n' '\0' | xargs -0 grep -EIl -e 'mailto:|deactivate' 2>/dev/null | head -1)"
    DEL_N=""; DEL_FOLLOW=""
    if [ -z "$DEL_WEAK" ]; then
      DEL_FOLLOW="$(del_follow | head -1)"
      case "$DEL_FOLLOW" in WEAK*) DEL_WEAK="$(printf '%s\n' "$DEL_FOLLOW" | cut -f2)"; DEL_N="$(printf '%s\n' "$DEL_FOLLOW" | cut -f3)" ;; esac
    fi
    [ -n "$DEL_WEAK" ] || DEL_WEAK="$(tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIl -e "$DEL_ACCT_DEACT_RE" 2>/dev/null | head -1)"
    [ -n "$DEL_WEAK" ] || DEL_WEAK="$(tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIl -e '([Dd]elet|[Rr]emov|[Aa]ccount).*mailto:|mailto:[^\"]*([Dd]elet|[Rr]emov|[Aa]ccount)' 2>/dev/null | head -1)"
    if [ -z "$DEL_WEAK" ] && [ "$DEL_FOLLOW" != CLEAN ]; then
      DEL_WEAK="$(tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIl -e 'mailto:|deactivate' 2>/dev/null | head -1)"
    fi
    if [ -n "$DEL_WEAK" ]; then
      [ -n "$DEL_N" ] || DEL_N="$(grep -En -m1 -e 'mailto:|deactivate' "$DEL_WEAK" 2>/dev/null | cut -d: -f1)"
      finding high "APPLE-ACCOUNT-DELETION-WEAK" "Account removal may be deactivate or mailto only" "Provide genuine in app deletion of the account and its data, not a deactivate or external form." at "${DEL_WEAK#"${DIR%/}"/}${DEL_N:+:$DEL_N}"
    fi
  # An app whose 5.1.1 finding is cleared only by a newer spelling (#2495). Its own deletion file decides, comments left out.
  elif [ "$IOS_TARGET_ACTIVE" -eq 1 ] && grep_has "$ACCOUNT_RE" && ! impl_has 'delete_account|account deletion|deleteUser' && impl_has "$DEL_FLOW_RE"; then
    while IFS= read -r DEL_WEAK; do
      DEL_N="$(LC_ALL=C awk -v tc=1 -v gate=1 "$STRIP_AWK" "$DEL_WEAK" 2>/dev/null | LC_ALL=C grep -aEn "$DEL_FLOW_RE|mailto:|deactivate" \
        | awk -v n="$DEL_FLOW_RE" '$0 ~ n { named = 1 } /mailto:|deactivate/ && !at { at = $0 } END { if (named && at) { sub(/:.*/, "", at); print at } }')"
      [ -n "$DEL_N" ] || continue
      finding high "APPLE-ACCOUNT-DELETION-WEAK" "Account removal may be deactivate or mailto only" "Provide genuine in app deletion of the account and its data, not a deactivate or external form." at "${DEL_WEAK#"${DIR%/}"/}:$DEL_N"
      break
    done < <(tr '\n' '\0' < "$FILELIST" | xargs -0 grep -EIl -e "$DEL_FLOW_RE" 2>/dev/null | grep -E "$SRC_EXT_RE")
  fi
  if grep_has 'fixed-odds|betting'; then
    finding critical "APPLE-GAMBLING-BRAZIL-LICENSE" "Fixed-odds or betting keyword detected in sources" "Provide a valid fixed-odds betting license from the Secretariat of Prizes and Bets (SPA) in App Review Info, set age rating to A18, and submit a new version to trigger verification (Apple policy May 8, 2026)." src 'fixed-odds|betting'
  fi
  if apple_has 'Image\('; then
    if ! grep_has 'accessibilityLabel|accessibilityIdentifier|accessibilityHidden|accessibilityElement'; then
      finding medium "APPLE-ACCESSIBILITY-VOICEOVER" "SwiftUI Image or UIKit component without VoiceOver accessibility attribute" "Provide an accessibilityLabel or use decorative initializers (Apple Design - Accessibility)." apple 'Image\('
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
  if apple_has 'onTapGesture|Button'; then
    if ! grep_has 'FeedbackGenerator|CoreHaptics'; then
      finding medium "APPLE-ACCESSIBILITY-HAPTICS" "Taps or button interactions without tactile feedback" "Integrate haptic feedback generators to improve interaction accessibility (Apple Design - Accessibility)." apple 'onTapGesture|Button'
    fi
  fi
  if grep_has 'focusable'; then
    if ! grep_has 'FocusState|focused'; then
      finding medium "APPLE-ACCESSIBILITY-KEYBOARD" "Focusable controls declared without focus state tracking" "Support physical keyboards with FocusState tracking (Apple Design - Accessibility)." src 'focusable'
    fi
  fi
  finding medium "APPLE-2.3-AGE-RATING-2026" "Verify the 2026 age rating questionnaire" "Answer the updated age rating questions (13 plus, 16 plus, 18 plus) in App Store Connect."
  if grep_has 'email|phoneNumber|userName|location|coordinates'; then
    if ! grep_has 'NSPrivacyCollectedDataTypes|privacyNutritionLabels|privacy-nutrition-labels'; then
      finding high "APPLE-PRIVACY-NUTRITION-LABELS" "Missing Privacy Nutrition Labels data type declarations" "Update the app privacy manifest (PrivacyInfo.xcprivacy) with NSPrivacyCollectedDataTypes and complete corresponding Nutrition Labels in App Store Connect." src 'email|phoneNumber|userName|location|coordinates'
    fi
  fi
fi

# ===== Android checks =====
if [ "$IS_AND" -eq 1 ]; then
  PERM_RX='ACCESS_BACKGROUND_LOCATION'; PERM_AT="$(permission_at "$PERM_RX")"
  if [ -n "$PERM_AT" ]; then
    finding critical "GOOGLE-PERM-BACKGROUND-LOCATION" "Background location permission declared" "Justify with a core feature and prominent disclosure, or use foreground location." at "$PERM_AT" "$PERM_RX" perm
  fi
  PERM_RX='MANAGE_EXTERNAL_STORAGE'; PERM_AT="$(permission_at "$PERM_RX")"
  if [ -n "$PERM_AT" ]; then
    finding critical "GOOGLE-PERM-ALL-FILES" "All files access declared" "Use scoped storage. Request all files access only for a qualifying use case." at "$PERM_AT" "$PERM_RX" perm
  fi
  PERM_RX='android\.permission\.(READ_SMS|SEND_SMS|RECEIVE_SMS|READ_CALL_LOG|WRITE_CALL_LOG)'; PERM_AT="$(permission_at "$PERM_RX")"
  if [ -n "$PERM_AT" ]; then
    finding critical "GOOGLE-PERM-SMS-CALLLOG" "SMS or Call Log permission declared" "Use the permissions declaration for an approved core use case, or drop it." at "$PERM_AT" "$PERM_RX" perm
  fi
  if grep_has 'BIND_ACCESSIBILITY_SERVICE|AccessibilityService'; then
    finding critical "GOOGLE-PERM-ACCESSIBILITY-MISUSE" "AccessibilityService present" "Use it only for genuine accessibility and declare the use, or remove it." src 'BIND_ACCESSIBILITY_SERVICE|AccessibilityService'
  fi
  if grep_has "$STRIPE_SDK|PayPal|$BRAINTREE_SDK|razorpay"; then
    grep_has "BillingClient|com\.android\.billingclient|$XPLAT_IAP" || finding critical "GOOGLE-PLAY-BILLING" "External payment without Play Billing" "Use Play Billing for in app digital goods." src "$STRIPE_SDK|PayPal|$BRAINTREE_SDK|razorpay"
  fi
  # Payments policy exception is literal. only a tax-exempt charity may take donations outside Play
  # billing (AnkiDroid, August 2026). A donate link to a funding platform is a Payments violation.
  if nolock_has 'opencollective\.com|ko-fi\.com|patreon\.com|buymeacoffee\.com|github\.com/sponsors|liberapay\.com|paypal\.com/donate'; then
    finding high "GOOGLE-PAYMENTS-DONATION-LINK" "In-app donation link to a payment page outside Play billing" "Remove the donation entry point from the Play build or sell it through Play billing. Only a tax-exempt charity (501(c)(3)-class) may bypass Play billing, Google rejects 501(c)(6) and unincorporated projects (Payments policy)." nolock 'opencollective\.com|ko-fi\.com|patreon\.com|buymeacoffee\.com|github\.com/sponsors|liberapay\.com|paypal\.com/donate'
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
  # Geofencing is no longer an approved foreground-service use case from 27 January 2027 (Play Console Help 16965181).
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
  # From 15 February 2027 release builds must be R8-optimized (25 percent minimum coverage, Play Console Help 18852573).
  R8_ON=0
  while IFS= read -r g; do
    grep -qE '(isMinifyEnabled|minifyEnabled)[[:space:]=]+true' "$g" 2>/dev/null && { R8_ON=1; break; }
  done < <(find_tree -type f \( -name '*.gradle' -o -name '*.kts' \) -print)
  if [ "$R8_ON" -eq 0 ] && [ "$IS_UNITY" -eq 0 ] && [ "$IS_MAUI" -eq 0 ]; then
    finding high "ANDROID-R8-OPTIMIZATION-MISSING" "No release build type with minifyEnabled true" "Enable R8 (isMinifyEnabled = true, isShrinkResources = true) in the release build type before 15 February 2027."
  fi
  # From April 2027 sign-in apps must restore sign-in state on a new device (Restore Credentials API).
  if grep_has 'signInWith|CredentialManager|FirebaseAuth|LoginActivity' && ! grep_has 'RestoreCredential'; then
    finding medium "ANDROID-RESTORE-CREDENTIALS-REQUIRED" "Sign-in present without Restore Credentials integration" "Create a restore credential on sign-in and restore it after device transfer (Play technical quality requirement, April 2027)." src 'signInWith|CredentialManager|FirebaseAuth|LoginActivity'
  fi
  if grep_has 'firebase-analytics|com\.google\.android\.gms\.ads|appsflyer|com\.adjust|com\.facebook'; then
    finding high "GOOGLE-DATASAFETY-MISMATCH" "Analytics or ad SDK present. Verify the Data Safety form" "Declare every collection and sharing accurately. Data Safety mismatch is the top Google rejection." src 'firebase-analytics|com\.google\.android\.gms\.ads|appsflyer|com\.adjust|com\.facebook'
  fi
  if ! grep_has 'privacyPolicy|privacy-policy'; then
    finding high "GOOGLE-MISSING-PRIVACY-POLICY" "No privacy policy reference found" "Publish a privacy policy and set its URL in the Play Console store listing."
  fi
  # Every build.gradle in the source list. A bare ** glob without globstar only saw one directory level, so
  # android/app/build.gradle was never read. Play rejects new apps and updates below API 36 since 31 August 2026.
  # The method call targetSdkVersion(35) is the same setting as targetSdk 35 and targetSdk = 35. A form that is
  # not read leaves TSDK empty, and an empty TSDK reports nothing, so a target below the floor would pass.
  # targetSdkVersion(35) is read only when no targetSdk = 35 form exists, so it can never hide one, and only inside
  # android { }, as a whole call at a line start or after { or ;, outside comments, strings and templates (needs python3).
  # python3 -I keeps a module in the scanned project from loading in place of the standard library.
  TSDK="$(grep -E '/build\.gradle(\.kts)?$' "$FILELIST" | tr '\n' '\0' | xargs -0 grep -hoE 'targetSdk(Version)?[[:space:]=]+[0-9]+' 2>/dev/null \
    | grep -oE '[0-9]+' | sort -n | tail -1)"
  if [ -z "$TSDK" ] && command -v python3 >/dev/null 2>&1; then
    IFS= read -r -d '' TSDK_PY <<'TSDKPY' || :
import functools
import re
import sys
import unicodedata

# Prints the highest targetSdkVersion(N) written as code inside android { } of the given Gradle files.
# Strings, templates and comments are blanked by a stack lexer, Kotlin rules in .kts, Groovy in .gradle.
CALL = re.compile(
    r"(?:^|[{;])[ \t]*targetSdkVersion[ \t]*\(\s*([0-9]+)\s*\)", re.M
)
SLASHY_AFTER = set("=([,:~?&|!+-*/{;^%<>.@")
# Groovy keywords. A slashy string may follow any of them, as GroovyLexer.isRegexAllowed reads it.
SLASHY_KW = set(
    "as def in trait threadsafe var abstract assert break case catch class const continue default do"
    " else enum extends final finally for goto if implements import instanceof interface native new"
    " non-sealed package permits private protected public record return sealed static strictfp super"
    " switch synchronized throw throws transient try void volatile while yield boolean byte char short"
    " int long float double".split()
)
# A Java identifier part, the way Groovy and Kotlin read a name.
PART = {"Mn", "Mc", "Pc", "Sc", "Nd", "Nl", "Cf"}


def name_start(c):
    return c.isalpha() or unicodedata.category(c) in ("Pc", "Sc", "Nl")


def name_part(c):
    return c.isalnum() or unicodedata.category(c) in PART


def name_end(s, i):
    j, n = i + 1, len(s)
    while j < n and name_part(s[j]):
        j += 1
    return j


def blank(s, kts):
    out = []
    n = len(s)
    i = 0
    # Code frames carry template brace depth and open brackets, string frames carry their kind.
    stack = [["code", 0, []]]
    last = ""  # last significant code character, across lines
    word = ""  # the code word that ended at last, so a slashy opener never rescans the text
    nl = False  # a newline since last, which ends a Groovy statement unless ( or [ is innermost
    last_slash = s.rfind("/")  # Groovy lexes a slashy string only when a closing slash follows
    last_dslash = s.rfind("/$")

    def put(ch, keep):
        out.append(ch if keep or ch == "\n" else " ")

    dend = qend = -1
    while i < n:
        top = stack[-1]
        if s[i] == "$" and i >= dend:
            dend = i
            while dend < n and s[dend] == "$":
                dend += 1
        c = s[i]
        if top[0] == "code":
            if s.startswith("//", i):
                j = s.find("\n", i)
                j = n if j < 0 else j
                out.append(" " * (j - i))
                i = j
                continue
            if s.startswith("/*", i):
                depth, j = 1, i + 2
                while j < n and depth:
                    if kts and s.startswith("/*", j):
                        depth += 1
                        j += 2
                    elif s.startswith("*/", j):
                        depth -= 1
                        j += 2
                    else:
                        j += 1
                for ch in s[i:j]:
                    put(ch, False)
                i = j
                continue
            if s.startswith("++", i) or s.startswith("--", i):
                put(c, len(stack) == 1)
                put(c, len(stack) == 1)
                last, word = "i", ""
                i += 2
                continue
            if c == "\\" and s.startswith("\n", i + 1):
                put(c, False)
                put("\n", True)
                i += 2
                continue
            k = dend - i if kts and c == "$" else 0
            if k >= 2 and s.startswith('"', i + k):
                w = 3 if s.startswith('"""', i + k) else 1
                stack.append(['"' * w, k, "$" * k + "{", "$" * k + "`"])
                out.append(" " * (k + w))
                i += k + w
                continue
            if kts and c == "`":
                j = s.find("`", i + 1)
                e = s.find("\n", i + 1, j if j >= 0 else n)
                j = n if j < 0 else j
                j = e if 0 <= e < j else j
                out.append("".join(ch if ch == "\n" else "x" for ch in s[i : j + 1]))
                i = j + 1
                continue
            kind = None
            if s.startswith('"""', i):
                kind, w = '"""', 3
            elif not kts and s.startswith("'''", i):
                kind, w = "'''", 3
            elif c == '"' or c == "'":
                kind, w = c, 1
            elif not kts and s.startswith("$/", i) and i + 2 <= last_dslash:
                kind, w = "$/", 2
            elif (
                not kts
                and c == "/"
                and i < last_slash
                and (
                    not last
                    or (nl and top[2][-1:] in ([], ["{"]))
                    or last in SLASHY_AFTER
                    or word in SLASHY_KW
                )
            ):
                kind, w = "/", 1
            if kind:
                stack.append([kind])
                out.append(" " * w)
                i += w
                continue
            if c in "([{":
                top[2].append(c)
            elif c in ")]}" and top[2]:
                top[2].pop()
            if c == "{":
                top[1] += 1
            elif c == "}":
                if len(stack) > 1 and top[1] == 0:
                    stack.pop()
                    out.append(" ")
                    i += 1
                    continue
                top[1] -= 1
            inside = len(stack) > 1
            if name_start(c):
                j = name_end(s, i)
                for ch in s[i:j]:
                    put(ch, not inside)
                last, word = s[j - 1], s[i:j]
                nl = False
                i = j
                continue
            put(c, not inside)
            if c == "\n":
                nl = True
            elif not c.isspace():
                last, word, nl = c, "", False
            i += 1
            continue
        kind = top[0]
        interp = kts or kind in ('"', '"""', "/", "$/")
        esc = (
            (not kts and kind not in ("/", "$/"))
            or (kts and kind == '"')
            or (kts and kind == "'")
        )
        if kind == "/" and s.startswith("\\/", i):
            out.append("  ")
            i += 2
            continue
        if kind == "$/" and s.startswith("$/$", i) and s[i - 1] != "$":
            out.append("   ")
            i += 3
            continue
        if kind == "$/" and (s.startswith("$$", i) or (s.startswith("$/", i) and s[i + 2 : i + 3] != "$")):
            out.append("  ")
            i += 2
            continue
        if esc and c == "\\":
            put(c, False)
            if i + 1 < n:
                put(s[i + 1], False)
            i += 2
            continue
        if not kts and c == "$" and kind == '"""' and len(top) == 1:
            top.append("gstring")  # a Groovy GString ends at its first three quotes
        dollars, opener, tick = (top[1], top[2], top[3]) if len(top) > 2 else (1, "${", "$`")
        if kts and kind != "'" and dend - i == dollars and s[dend : dend + 1] == "`":
            j = s.find("`", i + dollars + 1)
            j = n - 1 if j < 0 else j
            for ch in s[i:j + 1]:
                put(ch, False)
            i = j + 1
            continue
        if interp and kind != "'" and dend - i == dollars and s[dend : dend + 1] == "{":
            stack.append(["code", 0, []])
            out.append(" " * (dollars + 1))
            i += dollars + 1
            last, word, nl = "{", "", False
            continue
        close = "/$" if kind == "$/" else kind
        if s.startswith(close, i):
            j = i + len(close)
            if len(close) == 3:
                if not i < qend:
                    qend = i
                    while qend < n and s[qend] == close[0]:
                        qend += 1
                j = qend
            # Kotlin ends a raw string at the last quote of a run, Groovy too for a run of four or five.
            if not kts and len(close) == 3 and (len(top) == 2 or j - i not in (4, 5)):
                j = i + 3
            stack.pop()
            # The closing quote reads as a name, so a member dot before a quoted name never reaches past it.
            out.append(" " * (j - i - 1) + "x")
            i = j
            last, word, nl = "s", "", False
            continue
        if kind in ('"', "'") and c == "\n":
            stack.pop()
        put(c, False)
        i += 1
    return "".join(out)


def back(s, j):
    """The index of the last non-space character at or before j."""
    while j >= 0 and s[j].isspace():
        j -= 1
    return j


@functools.lru_cache(maxsize=2)
def angle_pairs(s):
    """Each > mapped to the < that balances it, found in one pass so any length of type arguments is read."""
    pairs, open_at = {}, []
    for k, ch in enumerate(s):
        if ch == "<":
            open_at.append(k)
        elif ch == ">" and open_at:
            pairs[k] = open_at.pop()
    return pairs


def member(s, i):
    """True after a member dot, a Groovy .& or :: method pointer, or a dot then @ or <type arguments>."""
    j = back(s, i - 1)
    if j > 0 and s[j] == "&" and s[j - 1] == "." or s[j - 1 : j + 1] == "::":
        return True
    if j >= 0 and s[j] == ">":
        k = angle_pairs(s).get(j)
        j = -1 if k is None else back(s, k - 1)
    elif j >= 0 and s[j] == "@":
        j = back(s, j - 1)
    return j >= 0 and s[j] == "."


def android_only(s):
    out = []
    depth, start, pending = 0, 0, False
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if (
            s.startswith("android", i)
            and (i == 0 or not (name_part(s[i - 1]) or member(s, i)))
            and not (i + 7 < n and name_part(s[i + 7]))
        ):
            pending = True
            out.append(" " * 7)
            i += 7
            continue
        if c == "{":
            depth += 1
            if pending and not start:
                start = depth
            pending = False
            out.append(c)
        elif c == "}":
            out.append(c)
            if start and depth == start:
                start = 0
            depth = max(0, depth - 1)
        else:
            if not c.isspace():
                pending = False
            out.append(c if start or c == "\n" else " ")
        i += 1
    return "".join(out)


best = None
for path in sys.argv[1:]:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read(4_000_000)
        kts = path.endswith(".kts")
        found = []
        code = android_only(blank(text, kts))
        for m in CALL.finditer(code):
            v = m.group(1)
            # A call after a member dot on the line before is a call on that object, and more than
            # six significant digits is no API level.
            if member(code, m.start()) or len(v.lstrip("0")) > 6:
                continue
            # Groovy reads a leading zero as octal, and Kotlin rejects it, so it is skipped there.
            if len(v) > 1 and v[0] == "0":
                if kts or not set(v) <= set("01234567"):
                    continue
                found.append(int(v, 8))
            else:
                found.append(int(v))
    except Exception:
        continue
    if found:
        best = max(found + ([best] if best is not None else []))
if best is not None:
    print(best)
TSDKPY
    TSDK="$(grep -E '/build\.gradle(\.kts)?$' "$FILELIST" | tr '\n' '\0' | xargs -0 python3 -I -c "$TSDK_PY" 2>/dev/null | sort -n | tail -1)"
  fi
  if [ -n "$TSDK" ] && [ "$TSDK" -lt 36 ]; then
    finding critical "GOOGLE-TARGET-API" "targetSdk is $TSDK, below the API 36 floor Play enforces for new apps and updates since 31 August 2026" "Target API 36 or higher (Wear OS and Automotive 35, TV and XR 34), or request the Play Console extension available until 1 November 2026." src 'targetSdk'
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
  # A scheme inside <queries> names apps this app wants to see (package visibility), not a link it handles.
  # Each manifest is read element by element, so the first android:scheme outside <queries> and comments is named.
  DL_AT="$(tr '\n' '\0' < "$FILELIST" | xargs -0 grep -l 'android:scheme' 2>/dev/null | tr '\n' '\0' | xargs -0 awk 'BEGIN { RS = "<" } FNR == 1 { q = 0; c = 0; ln = 1 }
    { s = $0
      if (c) { if (s ~ /-->/) c = 0 }
      else if (s ~ /^!--/) { if (s !~ /-->/) c = 1 }
      else if (s ~ /^queries[^>]*\/>/) { }
      else if (s ~ /^queries[ \t\r\n>]/) q = 1
      else if (s ~ /^\/queries[ \t\r\n>]/) q = 0
      else if (!q && s !~ /^!--/ && (p = index(s, "android:scheme")) > 0) { pre = substr(s, 1, p); print FILENAME ":" ln + gsub(/\n/, "", pre); exit }
      ln += gsub(/\n/, "", s) }' 2>/dev/null | head -1)"
  if [ -n "$DL_AT" ]; then
    if ! grep_has 'assetlinks.json'; then
      finding high "BOTH-UNSAFE-DEEPLINK" "Custom URL deep link schemes declared without App Links configuration" "Configure App Links (Android) using assetlinks.json verification to prevent URL hijacking." at "${DL_AT#"${DIR%/}"/}"
    fi
  fi
  # Play Console refuses a debuggable APK or app bundle.
  release_manifest_debuggable() {
    [ -s "$FILELIST" ] || return 1
    grep '/AndroidManifest[.]xml$' "$FILELIST" | grep -vE '/src/(debug|androidTest|test)[^/]*/' | while IFS= read -r m; do net_debug "$m" || printf '%s\n' "$m"; done | tr '\n' '\0' \
      | xargs -0 grep -EIls -e "android:debuggable[[:space:]]*=[[:space:]]*[\"']true[\"']" 2>/dev/null | grep . >/dev/null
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
    printf '%s\n' "$mf" | tr '\n' '\0' | xargs -0 python3 -I -c "$(cat <<'FGSPY'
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
    printf '%s\n' "$gf" | tr '\n' '\0' | xargs -0 python3 -I -c "$(cat <<'ABIPY'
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
  if grep_has 'com\.google\.android\.play:age-signals|AgeSignalsManager|AgeSignalsRequest'; then
    finding critical "GOOGLE-PLAY-AGE-SIGNALS-MISUSE" "Play Age Signals API dependency found" "Ensure age signals are ONLY used to provide age-appropriate experiences. Using them for advertising, marketing, user profiling, or analytics is a direct ToS violation that can result in immediate app suspension or takedown." src 'com\.google\.android\.play:age-signals|AgeSignalsManager|AgeSignalsRequest'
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
  # and bare API symbols match imports, comments and vendored SDKs. READ_MEDIA_* has its own check below.
  PERM_RX='android\.permission\.(READ_CONTACTS|WRITE_CONTACTS|READ_SMS|SEND_SMS|RECEIVE_SMS|READ_CALL_LOG|WRITE_CALL_LOG|GET_ACCOUNTS|MANAGE_EXTERNAL_STORAGE)'; PERM_AT="$(permission_at "$PERM_RX" manifest)"
  if [ -n "$PERM_AT" ]; then
    if ! grep_has 'prominent disclosure|user consent|privacy consent|accept policy|[Pp]rominentDisclosure|[Dd]isclosureDialog|[Cc]onsentDialog|showDisclosure|requestConsent'; then
      finding critical "ANDROID-USER-DATA-DISCLOSURE" "Missing prominent disclosure for sensitive user data" "Provide a prominent in-app disclosure before collecting sensitive personal data, and obtain explicit user consent." at "$PERM_AT" "$PERM_RX" perm-manifest
    fi
  fi
  # Prints the first file:line that uses the advertising ID, or nothing. A removed AD_ID permission (firebase-analytics
  # merges one in) does not count. AD_ID after a letter or digit is the end of a longer word (THREAD_ID, UPLOAD_ID).
  advertising_id_at() {
    permission_at 'com\.google\.android\.gms\.permission\.AD_ID|(^|[^A-Za-z0-9])AD_ID|getAdvertisingIdInfo'
  }
  ADID_AT="$(advertising_id_at)"
  if [ -n "$ADID_AT" ]; then
    if ! grep_has 'opt-out|reset AD_ID|advertisingIdConsent|delete AD_ID'; then
      finding high "ANDROID-ADVERTISING-ID" "Google Play Advertising ID usage without disclosure or opt-out" "Declare the AD_ID permission in AndroidManifest.xml and handle user opt-out or deletion requests in full compliance with Google Play policy." at "$ADID_AT"
    fi
  fi
  # checkSelfPermission alone reads a state and asks the user nothing. It counts beside any call that does ask.
  if grep_has 'requestPermissions|shouldShowRequestPermissionRationale' \
    || { grep_has 'checkSelfPermission' && grep_has 'RequestPermission|RequestMultiplePermissions|[Pp]ermissionState|launchPermissionRequest|PermissionsAndroid|EasyPermissions|PermissionX|Dexter|RxPermissions|rxpermissions|TedPermission|tedpermission|permission_handler|[Rr]equest[A-Za-z]*Permission'; }; then
    if ! grep_has 'permission explanation|showPermissionRationale|explainPermission'; then
      finding high "ANDROID-RUNTIME-PERMISSIONS" "Sensitive runtime permissions requested without validation" "Check permissions dynamically at runtime, show a clear rationale if denied, and handle denials gracefully." src 'requestPermissions|checkSelfPermission|shouldShowRequestPermissionRationale'
    fi
  fi
  if grep_has 'HealthConnectClient|com\.google\.android\.gms\.permission\.HealthConnect|READ_STEPS|READ_HEART_RATE'; then
    if ! grep_has 'healthConnectConsent|healthPrivacyPolicy|Health Connect'; then
      finding critical "ANDROID-HEALTH-PERMISSIONS" "Health or fitness data access without Health Connect declaration" "Declare Health Connect permissions, complete the console Health Connect form, and maintain a dedicated health privacy policy." src 'HealthConnectClient|com\.google\.android\.gms\.permission\.HealthConnect|READ_STEPS|READ_HEART_RATE'
    fi
  fi
  # Only a merged release manifest shows the value an app ships, so a sources-only tree reports nothing (#2415).
  TIER3_AT=""
  if command -v python3 >/dev/null 2>&1; then
    IFS= read -r -d '' TIER3_PY <<'TIER3PY' || :
import os
import re
import sys
import xml.etree.ElementTree as ET

A = "{http://schemas.android.com/apk/res/android}"
LOCKS = {"portrait", "landscape", "sensorPortrait", "sensorLandscape", "reversePortrait",
         "reverseLandscape", "userPortrait", "userLandscape", "nosensor", "locked"}
OPT_OUT = "android.window.PROPERTY_COMPAT_ALLOW_RESTRICTED_RESIZABILITY"
Q = chr(34) + chr(39)
PLUGIN_ID = re.compile(r"[A-Za-z0-9_.-]+")
PLUGINS_OPEN = re.compile(r"plugins\s*\{")
ID_STMT = re.compile(r"id\s*\(?\s*\x00(\d+)\x00\s*\)?(?:\s+version\s*\(?\s*\x00\d+\x00\s*\)?)?")
KOTLIN_STMT = re.compile(r"kotlin\s*\(\s*\x00\d+\x00\s*\)(?:\s+version\s*\(?\s*\x00\d+\x00\s*\)?)?")
ALIAS_STMT = re.compile(r"alias\s*\(\s*libs\.plugins\.([\w.]+)\s*\)")
APPLY_LINE = re.compile(r"apply\s+plugin:\s*\x00(\d+)\x00|apply\(plugin\s*=\s*\x00(\d+)\x00\s*\)")
ANY_APPLY = re.compile(r"\bapply\b|\bpluginManager\b|\bplugins?\b")
CONTROL = re.compile(r"\b(?:if|else|when|for|while|do|try|catch|switch|return|throw|assert|break|continue)\b|\?|&&|\|\|")
VARIANT = re.compile(r"/build/intermediates/merged_manifests?/([^/]+)/(?:[^/]+/)?AndroidManifest\.xml$")


class Unknown(Exception):
    pass


def lit(v):
    # A resource, theme reference, or placeholder is not the shipped value yet. AAPT2 trims whitespace.
    if v is None:
        return None
    v = v.strip()
    if v.startswith("@") or v.startswith("?") or "${" in v:
        raise Unknown()
    return v


def low(v):
    # AAPT2 reads booleans case-insensitively, so True and FALSE count.
    v = lit(v)
    return None if v is None else v.lower()


def opted_out(node):
    for p in node.findall("property"):
        if p.get(A + "name") == OPT_OUT:
            return low(p.get(A + "value")) == "true"
    return None


def launcher(act):
    for f in act.findall("intent-filter"):
        acts = {lit(x.get(A + "name")) for x in f.findall("action")}
        cats = {lit(x.get(A + "name")) for x in f.findall("category")}
        if "android.intent.action.MAIN" in acts and "android.intent.category.LAUNCHER" in cats:
            return True
    return False


def mask_build(text):
    # Drops comments (nested block comments too) and swaps each string literal for a NUL-delimited token.
    # Triple-quoted strings can nest and close early, so any triple quote is uncertain.
    if chr(0) in text or '"""' in text or "'''" in text:
        return None
    out, lits, i, n, depth = [], [], 0, len(text), 0
    while i < n:
        c = text[i]
        if text.startswith("/*", i):
            nest, i = 1, i + 2
            while i < n and nest:
                if text.startswith("/*", i):
                    nest, i = nest + 1, i + 2
                elif text.startswith("*/", i):
                    nest, i = nest - 1, i + 2
                else:
                    i += 1
            if nest:
                return None
            out.append(" ")
            continue
        if text.startswith("//", i):
            j = text.find(chr(10), i)
            i = n if j < 0 else j
            continue
        if c in Q:
            j, val = i + 1, []
            while j < n and text[j] != c:
                if text[j] == chr(92):
                    if j + 1 >= n:
                        return None
                    val.append(text[j + 1])
                    j += 2
                    continue
                if text[j] == chr(10):
                    return None
                val.append(text[j])
                j += 1
            if j >= n:
                return None
            lits.append("".join(val))
            out.append(" " + chr(0) + str(len(lits) - 1) + chr(0) + " ")
            i = j + 1
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth < 0:
                return None
        out.append(c)
        i += 1
    return ("".join(out), lits) if depth == 0 else None


def plugin_ids(text, mod, ceiling, groovy):
    # Plugin ids from the top-level plugins block and apply plugin lines, or None when uncertain.
    masked = mask_build(text)
    if masked is None:
        return None
    code, lits = masked
    # A backslash may be a unicode escape, and in Groovy a slash or dollar may open an unmasked string.
    if chr(92) in code or (groovy and ("/" in code or "$" in code)):
        return None
    # Control flow can guard an apply line without braces, so any branch or loop is uncertain.
    if CONTROL.search(code):
        return None
    ids, catalog, depth, nest, lines = set(), False, 0, 0, []
    for line in code.split(chr(10)):
        lines.append((depth, nest, line))
        depth += line.count("{") - line.count("}")
        nest += line.count("(") + line.count("[") - line.count(")") - line.count("]")
    if nest:
        return None
    blocks = 0
    k = 0
    while k < len(lines):
        depth, nest, line = lines[k]
        stmt = line.strip()
        if depth == 0 and PLUGINS_OPEN.match(stmt):
            blocks += 1
            body = [stmt[stmt.index("{") + 1 :]]
            level = 1 + body[0].count("{") - body[0].count("}")
            while level > 0:
                k += 1
                if k >= len(lines):
                    return None
                body.append(lines[k][2])
                level += lines[k][2].count("{") - lines[k][2].count("}")
            cut = body[-1].rindex("}")
            if body[-1][cut + 1 :].strip():
                return None
            body[-1] = body[-1][:cut]
            for part in ";".join(body).replace(chr(10), ";").split(";"):
                part = part.strip()
                if not part:
                    continue
                m = ID_STMT.fullmatch(part)
                a = ALIAS_STMT.fullmatch(part)
                if m:
                    pid = lits[int(m.group(1))]
                    if not PLUGIN_ID.fullmatch(pid):
                        return None
                    ids.add(pid)
                elif a:
                    if catalog is False:
                        catalog = catalog_plugins(mod, ceiling)
                    pid = (catalog or {}).get(a.group(1))
                    if pid is None:
                        return None
                    ids.add(pid)
                elif not KOTLIN_STMT.fullmatch(part):
                    return None
        elif depth == 0 and APPLY_LINE.fullmatch(stmt):
            # The line must stand alone, outside any bracket and not continuing an expression.
            prev = next((p[2].strip() for p in reversed(lines[:k]) if p[2].strip()), "")
            if nest or (prev and prev[-1] in "=+-*%<>!&|,.([:"):
                return None
            m = APPLY_LINE.fullmatch(stmt)
            pid = lits[int(m.group(1) or m.group(2))]
            if not PLUGIN_ID.fullmatch(pid):
                return None
            ids.add(pid)
        elif ANY_APPLY.search(line):
            return None
        k += 1
    return ids if blocks <= 1 else None


def catalog_plugins(mod, ceiling):
    # Maps each alias in the default libs catalog at the settings root to its plugin id, or None.
    try:
        import tomllib
    except ImportError:
        return None
    d = os.path.abspath(mod)
    ceiling = os.path.abspath(ceiling)
    while True:
        settings = [os.path.join(d, f) for f in ("settings.gradle", "settings.gradle.kts") if os.path.isfile(os.path.join(d, f))]
        if settings:
            break
        if d == ceiling or os.path.dirname(d) == d:
            return None
        d = os.path.dirname(d)
    if len(settings) != 1:
        return None
    try:
        with open(settings[0], encoding="utf-8", errors="replace") as fh:
            if "versionCatalogs" in fh.read(2_000_000):
                return None
        with open(os.path.join(d, "gradle", "libs.versions.toml"), "rb") as fh:
            plugins = tomllib.load(fh).get("plugins", {})
    except (OSError, ValueError):
        return None
    ids = {}
    for key, val in plugins.items():
        pid = val.get("id") if isinstance(val, dict) else str(val).split(":")[0]
        if not isinstance(pid, str):
            return None
        name = re.sub(r"[-_]", ".", key)
        if name in ids and ids[name] != pid:
            return None
        ids[name] = pid
    return ids


def app_module(path, ceiling):
    # A module counts only when its own build file certainly applies the application plugin.
    # A manifest under two build folders may belong to a nested module, so the owner is uncertain.
    path, root = path.replace(os.sep, "/"), ceiling.replace(os.sep, "/").rstrip("/")
    rel = path[len(root):] if path.startswith(root + "/") else path
    if rel.count("/build/") != 1:
        return False
    mod = path[: len(path) - len(rel)] + rel.split("/build/")[0]
    builds = [
        os.path.join(mod, f)
        for f in ("build.gradle", "build.gradle.kts")
        if os.path.isfile(os.path.join(mod, f))
    ]
    if len(builds) != 1:
        return False
    with open(builds[0], encoding="utf-8", errors="replace") as fh:
        ids = plugin_ids(fh.read(2_000_000), mod, ceiling, not builds[0].endswith(".kts"))
    # Any other Android plugin beside the application plugin makes the module type uncertain.
    return ids is not None and {i for i in ids if i.startswith("com.android.")} == {"com.android.application"}


def judge(path):
    root = ET.parse(path).getroot()
    sdk = root.find("uses-sdk")
    tsdk = lit(sdk.get(A + "targetSdkVersion")) if sdk is not None else None
    if not tsdk or not tsdk.isdigit():
        return None
    tsdk = int(tsdk)
    app = root.find("application")
    if tsdk >= 37 or app is None or low(app.get(A + "enabled")) == "false":
        return None
    if low(app.get(A + "appCategory")) == "game" or low(app.get(A + "isGame")) == "true":
        return None
    for act in app.findall("activity"):
        try:
            if low(act.get(A + "enabled")) == "false" or not launcher(act):
                continue
            locked = lit(act.get(A + "screenOrientation")) in LOCKS
            res = act.get(A + "resizeableActivity")
            res = low(res if res is not None else app.get(A + "resizeableActivity"))
            pip = low(act.get(A + "supportsPictureInPicture")) == "true"
            locked = locked or (res == "false" and not pip)
            if not locked:
                continue
            if tsdk == 36:
                # Android reads the application property first, so an activity false cannot cancel it.
                if not (opted_out(app) or opted_out(act)):
                    continue
            return act.get(A + "name") or ""
        except Unknown:
            continue
    return None


for line in sys.stdin:
    path = line.rstrip("\n")
    m = VARIANT.search(path.replace(os.sep, "/"))
    if not m:
        continue
    variant = m.group(1).lower()
    if not variant.endswith("release") or "debug" in variant or "test" in variant:
        continue
    try:
        if not app_module(path, sys.argv[1] if len(sys.argv) > 1 else os.sep):
            continue
        name = judge(path)
    except Exception:
        continue
    if name is None:
        continue
    n = ""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for i, text in enumerate(fh, 1):
                if name and ("\"" + name + "\"") in text:
                    n = ":" + str(i)
                    break
    except OSError:
        pass
    print(path + n)
    break
TIER3PY
    TIER3_AT="$(find "$DIR" \( -type d \( -name node_modules -o -name .git -o -name Pods -o -name .gradle \) -prune \) \
      -o -type f -name AndroidManifest.xml -path '*/build/intermediates/merged_manifest*' -print 2>/dev/null \
      | LC_ALL=C sort | python3 -I -c "$TIER3_PY" "$DIR" 2>/dev/null | head -1)"
  fi
  if [ -n "$TIER3_AT" ]; then
    # Advisory only. It stays a manual check and never raises a finding or changes the exit code.
    TIER3_NOTE="${TIER3_AT#"${DIR%/}"/}"
  fi
fi

# ===== Web checks =====
if [ "$IS_WEB" -eq 1 ]; then
  if grep_has 'processData|personalData|submitForm|registerWeb|webForm'; then
    if ! grep_has 'GDPR|opt-in|privacyConsent|deletePersonalData|exportData'; then
      finding critical "WEB-GDPR-COMPLIANCE" "Processing web personal data without GDPR compliance controls" "Integrate standard GDPR compliance gates including explicit opt-in for data processing and a mechanism for data deletion." src 'processData|personalData|submitForm|registerWeb|webForm'
    fi
  fi
  COOKIE_RX='document\.cookie|setCookie|cookieStore|js-cookie|cookieConsent'; COOKIE_AT="$(web_cookie_at "$COOKIE_RX")"
  if [ -n "$COOKIE_AT" ]; then
    if ! nolock_has 'cookieBanner|cookieConsentBanner|acceptCookies|cookiePreferences'; then
      finding critical "WEB-COOKIE-CONSENT" "Setting non-essential cookies without prior cookie consent" "Implement a compliant Cookie Consent banner that blocks non-essential cookies until the user gives explicit consent." at "$COOKIE_AT" "$COOKIE_RX" cookie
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
  if nolock_has 'gtag|fbq|google-analytics|trackingPixel|analytics\.js|hotjar'; then
    if ! nolock_has 'consentTracking|disableTracking|optOutTracking|trackingPreferences'; then
      finding high "WEB-TRACKING-TECHNOLOGIES" "Third-party tracking technologies loaded without consent" "Load third-party tracking scripts and pixels conditionally only after receiving explicit user cookie consent." nolock 'gtag|fbq|google-analytics|trackingPixel|analytics\.js|hotjar'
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
web_app_config() {  # $1 an app.config.* file. 0 when it configures a Nuxt or Angular web app, which use the same file name as Expo
  grep -qE 'defineAppConfig[[:space:]]*[(<]|[^A-Za-z]ApplicationConfig[^A-Za-z]|@angular/' "$1" 2>/dev/null && ! grep -qiE '(^|[^a-z])expo([^a-z]|$)' "$1" 2>/dev/null
}
web_only_root() {  # $1 an app root. 0 when a Nuxt or Angular config is its only app marker, so no store build comes from it
  local f hit=1
  for f in app.config.js app.config.ts app.config.mjs app.config.cjs; do [ -f "$1/$f" ] || continue; web_app_config "$1/$f" || return 1; hit=0; done
  [ "$hit" -eq 0 ] && [ ! -f "$1/pubspec.yaml" ] || return 1
  for f in "$1"/capacitor.config.* "$1"/ios "$1"/android; do [ -e "$f" ] && return 1; done
  for f in "$1/app.json" "$1/package.json"; do grep -qE '"(expo|displayName|react-native|@capacitor/core)"' "$f" 2>/dev/null && return 1; done
  return 0
}
web_part_of_app() {  # $1 a folder below $DIR. 0 when it has no package.json and the nearest one above it belongs to a phone app
  local d="${1%/}"
  web_only_root "$d" || return 1
  while [ ! -f "$d/package.json" ]; do
    [ ! -f "$d/project.json" ] || { dir_has_app_marker "$d"; return; }  # an Nx project, which has no package.json of its own
    case "$d" in "${DIR%/}"/*) d="${d%/*}" ;; *) return 1 ;; esac
  done
  [ "$d" != "${1%/}" ] && dir_has_app_marker "$d" || return 1
  [ -f "$d/angular.json" ] || return 0
  # An Angular workspace builds several projects, and webDir is the output of the one in the app. Unsure means it is part of the app.
  ! python3 -I -c '
import json, os, sys
top, here, web = sys.argv[1:]
def parts(p):
    return [x for x in p.replace(chr(92), "/").split("/") if x not in ("", ".")]
with open(os.path.join(top, "angular.json"), encoding="utf-8-sig") as f:
    projects = json.load(f)["projects"]
here, web, own, app = parts(here), parts(web), (-1, None), set()
for name, v in projects.items():
    root = parts(v.get("root") or "")
    if here[:len(root)] == root:
        own = max(own, (len(root), name))
    build = (v.get("architect") or v.get("targets") or {}).get("build") or {}
    out = (build.get("options") or {}).get("outputPath") or "dist/" + name
    out = parts(out["base"] if isinstance(out, dict) else out)
    if out and web[:len(out)] == out:
        app.add(name)
sys.exit(0 if len(app) == 1 and own[1] and own[1] not in app else 1)' "$d" "${1#"$d"/}" \
    "$(cat "$d"/capacitor.config.* 2>/dev/null | grep -vE '^[[:space:]]*(//|[*])' | tr -d '\n\r' | grep -oE "webDir[\"']?[[:space:]]*:[[:space:]]*[\"'][^\"']+" | sed "s/.*[\"']//;q")" 2>/dev/null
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
cap_synced_dir() {  # $1 dir. True for the native folder where cap sync writes a copy of the config of the app above it (#2505)
  local o f
  case "$1" in
    */ios/App/App) o="${1%/ios/App/App}" ;;
    */android/app/src/main/assets) o="${1%/android/app/src/main/assets}" ;;
    *) return 1 ;;
  esac
  for f in "$o"/capacitor.config.*; do [ -e "$f" ] && return 0; done
  return 1
}
rn_dependency() {  # $1 package.json. react-native or expo under "dependencies", never a dev or peer dependency (issue #655)
  tr -d '\n\r' < "$1" 2>/dev/null | grep -oE '"dependencies"[[:space:]]*:[[:space:]]*\{[^}]*\}' | grep -E '"(react-native|expo)"[[:space:]]*:' >/dev/null
}
native_dir_has_project() {  # $1 an ios or android folder. 0 when a project marker sits within four levels
  find "$1" -maxdepth 4 \( -type d \( -name Pods -o -name node_modules -o -name build "${OUTPUT_PRUNE[@]}" \) -prune \) \
    -o \( -name 'Info.plist' -o -name '*.xcodeproj' -o -name 'AndroidManifest.xml' -o -name 'build.gradle' -o -name 'build.gradle.kts' \) -print 2>/dev/null \
    | grep . >/dev/null
}
linked_app_dir() {  # $1 a symlink below the root (issue #657). 0 when it points at an app directory outside the tree.
  # One level only. the target is read with plain find, which never follows a further link, so a cycle cannot loop.
  local t f
  case "${1##*/}" in ios|android) return 1 ;; esac   # a linked platform folder is not followed, see the documented limits
  case "${1##*/}" in node_modules|Pods|.git|build|dist|DerivedData|vendor|.dart_tool|Carthage|.pub-cache) return 1 ;; esac   # find_app's fixed names. app_roots runs output_path first for the rest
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
  local rel="${1#"${DIR%/}"/}" f
  case "$rel" in ios|ios/*|android|android/*) return 1 ;; esac
  # A folder named exactly demo, example, sample, or playground (or plural) holds a repo demo, so it stays in the root scan.
  printf '%s' "$rel" | tr '[:upper:]' '[:lower:]' | tr '/' '\n' | grep -xE 'demos?|examples?|samples?|playgrounds?' >/dev/null && return 1
  find "$1" -maxdepth 4 \( -type d \( -name Pods -o -name node_modules -o -name build "${OUTPUT_PRUNE[@]}" \) -prune \) \
    -o \( -name 'Info.plist' -o -name 'AndroidManifest.xml' \) -print 2>/dev/null | grep . >/dev/null || return 1
  # Only a shippable app splits off. a library module or a local native module stays with the app that uses it.
  # Each loop ends in : so a later library file cannot turn an earlier app match into a miss under pipefail.
  find "$1" -maxdepth 5 \( -type d \( -name Pods -o -name node_modules -o -name build "${OUTPUT_PRUNE[@]}" \) -prune \) -o -path '*.xcodeproj/project.pbxproj' -print 2>/dev/null \
    | while IFS= read -r f; do grep -q 'com\.apple\.product-type\.application' "$f" 2>/dev/null || ! grep -q 'com\.apple\.product-type\.' "$f" 2>/dev/null && echo "$f"; :; done | grep . >/dev/null \
    || find "$1" -maxdepth 4 \( -type d \( -name node_modules -o -name build "${OUTPUT_PRUNE[@]}" \) -prune \) -o \( -name 'build.gradle' -o -name 'build.gradle.kts' \) -print 2>/dev/null \
      | while IFS= read -r f; do grep -lE 'com\.android\.application|android\.application' "$f" 2>/dev/null; :; done | grep . >/dev/null || return 1
  # A native host that embeds the root framework (brownfield) shares its dependencies, so it stays in the root scan.
  # xargs exits 123 when any grep batch finds nothing, so under pipefail only the last grep may decide.
  find "$1" \( -type d \( -name Pods -o -name node_modules -o -name build "${OUTPUT_PRUNE[@]}" \) -prune \) -o -type f \( -name '*.swift' -o -name '*.m' -o -name '*.mm' \
    -o -name '*.h' -o -name '*.kt' -o -name '*.java' -o -name '*.gradle' -o -name '*.kts' -o -name Podfile -o -name '*.pbxproj' \) -print0 2>/dev/null \
    | { xargs -0 grep -lsE 'RCTBridge|RCTRootView|RCTSurfaceHostingProxyRootView|RCTSurfaceHostingView|RCTReactNativeFactory|RCTAppDelegate|import React$|import React_|ReactActivity|ReactNativeHost|ReactApplication|ReactInstanceManager|DefaultReactNativeHost|RCTDefaultReactNativeFactoryDelegate|ReactNativeDelegate|ExpoAppDelegate|ExpoReactNativeFactory|React-Core|react-native|CodePush|ExpoModulesCore|EXAppDelegate|FlutterEngine|FlutterViewController|Flutter/Flutter\.h|<React/|import Capacitor|Capacitor/Capacitor\.h|CAPBridgeViewController|Cordova/|import Cordova|CDVViewController|CDVPlugin|CDVAppDelegate|import Flutter' 2>/dev/null || :; } | grep . >/dev/null && return 1
  # The root keeps the scan for a platform it has no folder of, or its checks for that platform would vanish.
  native_dir_has_project "$DIR/ios" || ! find "$1" -maxdepth 4 \( -type d \( -name Pods "${OUTPUT_PRUNE[@]}" \) -prune \) -o -name 'Info.plist' -print 2>/dev/null | grep . >/dev/null || return 1
  native_dir_has_project "$DIR/android" || ! find "$1" -maxdepth 4 \( -type d \( -name build "${OUTPUT_PRUNE[@]}" \) -prune \) -o -name 'AndroidManifest.xml' -print 2>/dev/null | grep . >/dev/null || return 1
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
          */capacitor.config.json) cap_synced_dir "$d" && continue ;;
          */app.config.*) web_part_of_app "$d" && continue ;;
          */package.json) { [ -d "$d/ios" ] || [ -d "$d/android" ]; } && rn_dependency "$m" && ! is_library "$d" || continue ;;  # issue #655
        esac
        printf '%s\n' "$d"
      done
    find_app 12 \( -type d \( -name ios -o -name android \) \) -o -type l | while IFS= read -r d; do
      case "/$d/" in *Tests/*|*/androidTest/*|*/__tests__/*|*/test/*|*/tests/*|*/integration_test/*) continue ;; esac
      output_path "$d" && continue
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

# Unity and Tauri write an Xcode project and a Gradle project. Each is its own app root, so the shared C#, Rust and web
# source that made them is read in one more pass.
# A hook that already found a critical blocks at once, so these passes never run it into its time limit.
extra_pass() { [ -z "$STDIN_JSON" ] || [ "$CRIT" -eq 0 ]; }
export_owner() {  # $1 an app root. prints the Unity or Tauri project that wrote it, nothing when it is hand-made
  local o="${1%/}" f
  case "$1/" in "$PROJECT_ROOT"/gen/*) for f in tauri.conf.json tauri.conf.json5 Tauri.toml; do
    [ -f "$PROJECT_ROOT/$f" ] && { printf '%s\n' "$PROJECT_ROOT"; return 0; }; done ;; esac
  while :; do
    case "$o" in "$PROJECT_ROOT"/*) o="${o%/*}" ;; *) return 0 ;; esac
    [ -f "$o/ProjectSettings/ProjectVersion.txt" ] && { printf '%s\n' "$o"; return 0; }
    case "$1/" in "$o"/src-tauri/gen/*) for f in tauri.conf.json tauri.conf.json5 Tauri.toml; do
      [ -f "$o/src-tauri/$f" ] && { printf '%s\n' "$o"; return 0; }; done ;; esac
  done
}
# A folder named build or dist is skipped as output, and Unity exports often sit in one. Library and Temp hold its caches.
unity_exports() {  # $1 dir. prints each exported Xcode or Gradle project that the normal scan skips
  local p
  find "$1" -mindepth 1 -maxdepth 6 \( -type d \( -name node_modules -o -name .git -o -name Pods -o -name build -o -name dist -o -name Library -o -name Temp \) -prune \) \
    -o -type f -path '*/ProjectSettings/ProjectVersion.txt' -print 2>/dev/null | while IFS= read -r p; do
    p="${p%/ProjectSettings/ProjectVersion.txt}"
    find "$p" -mindepth 1 -maxdepth 7 \( -type d \( -name node_modules -o -name .git -o -name Pods -o -name Library -o -name Temp -o -name Assets \) -prune \) \
      -o -type d \( -name Unity-iPhone.xcodeproj -o -name unityLibrary \) -print -prune 2>/dev/null | while IFS= read -r e; do
      case "/${e#"$p"/}" in */build/*|*/dist/*) printf '%s\n' "${e%/*}" ;; esac
    done
  done | sort -u
}

# ----- report routing (issue #610). Hook mode buffers the report. A block goes to stderr, the only
# stream Claude Code shows on exit 2. A pass stays on stdout. Standalone mode prints straight to stdout.
emit_report() {  # $1 is the exit code about to be returned
  if [ -n "$REPORT" ]; then
    exec 1>&3 3>&-
    # Only a finding line carries an ID. A deadline line or the closing advice also says [CRITICAL].
    CURSOR_IDS="$(LC_ALL=C grep -oE '^  \[CRITICAL\] [A-Z0-9][A-Z0-9.-]*  ' "$REPORT" 2>/dev/null | sed -E 's/^  \[CRITICAL\] //; s/ +$//' | sort -u | tr '\n' ' ')"
    if [ "$1" -eq 2 ] || [ "$IS_CURSOR" -eq 1 ] || [ "$IS_ANTIGRAVITY" -eq 1 ]; then cat "$REPORT" >&2; else cat "$REPORT"; fi
    rm -f "$REPORT" 2>/dev/null; REPORT=""
  elif [ "$CURSOR_FD" -eq 1 ]; then
    exec 1>&3 3>&-; CURSOR_FD=0
  fi
  # A hook that lets a waived critical through says so on stderr too. The report went there already for exit 2, Cursor and Antigravity.
  [ -z "$STDIN_JSON" ] || [ -z "${WAIVED_TEXT:-}" ] || [ "$1" -eq 2 ] || [ "$IS_CURSOR" -eq 1 ] || [ "$IS_ANTIGRAVITY" -eq 1 ] || printf '%s' "$WAIVED_TEXT" >&2
  cursor_reply "$1"
}
# A hook timeout sends TERM. Flush what was buffered to stderr so the partial report is not lost.
# A signal to the whole process group can also run this trap in a child that was just forked, and a second reply would make
# the JSON invalid. Only the main process replies. An empty answer counts as the main process, so a block is never lost.
in_child() { local p; p="$(exec /bin/sh -c 'echo $PPID' 2>/dev/null)"; [ -n "$p" ] && [ "$p" != "$$" ]; }
trap 'in_child && { trap - EXIT; exit 143; }; emit_report 2; deny_exit 143' INT TERM HUP
if [ -n "$STDIN_JSON" ]; then
  # The report sits in the private folder too. With no buffer it goes straight to stdout.
  REPORT=""; [ -n "$ASCG_DIR" ] && REPORT="$ASCG_DIR/ascg-report.out"
  if [ "$ASCG_LEGACY" = 1 ]; then
    REPORT="$(mktemp 2>/dev/null)" || REPORT=""
    { [ -n "$REPORT" ] && : >"$REPORT" 2>/dev/null; } || REPORT="/tmp/ascg-report.$$"
  fi
  if [ -n "$REPORT" ] && : >"$REPORT" 2>/dev/null; then exec 3>&1; exec >"$REPORT"; else REPORT=""; REPORT_DEGRADED=1; fi
  # Unbuffered, Cursor and Antigravity still need a clean stdout, so the live report goes to stderr instead.
  if [ -z "$REPORT" ] && { [ "$IS_CURSOR" -eq 1 ] || [ "$IS_ANTIGRAVITY" -eq 1 ]; }; then exec 3>&1; exec 1>&2; CURSOR_FD=1; fi
fi

# A stale checklist gives false confidence. Every report names its rule pack version and the newest
# verified_on date, and warns when that is older than APP_STORE_GUARD_STALE_DAYS (default 60).
rule_pack_line() {
  local hd root="" c ver="unknown" dates="" newest="" oldest="" total=0 old=0 cutoff age="" then_s now_s stale="${APP_STORE_GUARD_STALE_DAYS:-60}"
  case "$stale" in ''|*[!0-9]*) stale=60 ;; esac
  hd="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  for c in "$hd/../.." "$hd/../skills/app-store-compliance" "${HOME:-}/.agents/skills/app-store-compliance"; do
    if [ -f "$c/data/regulatory-deadlines.json" ]; then root="$(cd "$c" && pwd)"; break; fi
  done
  if [ -z "$root" ]; then
    echo "Rule pack. unknown. The guard runs without its data folder, so its rule dates cannot be shown. Reinstall with scripts/install.sh."
    return 0
  fi
  [ -f "$root/VERSION" ] && ver="$(tr -d '[:space:]' < "$root/VERSION")"
  dates="$(grep -oE '"verified_on":[[:space:]]*"[0-9]{4}-[0-9]{2}-[0-9]{2}"' "$root/data/regulatory-deadlines.json" 2>/dev/null | grep -oE '[0-9]{4}-[0-9]{2}-[0-9]{2}' | sort)"
  if [ -n "$dates" ]; then
    newest="$(printf '%s\n' "$dates" | tail -1)"; oldest="$(printf '%s\n' "$dates" | head -1)"
    total="$(printf '%s\n' "$dates" | wc -l | tr -d ' ')"
    now_s="$(date +%s 2>/dev/null)"
    then_s="$(date -j -f '%Y-%m-%d %H:%M:%S' "$newest 00:00:00" +%s 2>/dev/null || date -d "$newest 00:00:00" +%s 2>/dev/null)"
    cutoff="$(date -v-"${stale}"d +%Y-%m-%d 2>/dev/null || date -d "-$stale days" +%Y-%m-%d 2>/dev/null)"
    case "$now_s" in ''|*[!0-9]*) now_s="" ;; esac
    case "$then_s" in ''|*[!0-9]*) then_s="" ;; esac
    case "$cutoff" in [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]) ;; *) cutoff="" ;; esac
    if [ -n "$now_s" ] && [ -n "$then_s" ] && [ -n "$cutoff" ] && [ "$now_s" -ge "$then_s" ]; then
      age=$(( (now_s - then_s) / 86400 ))
      old="$(printf '%s\n' "$dates" | awk -v c="$cutoff" '$0 < c' | wc -l | tr -d ' ')"
    fi
  fi
  if [ -n "$newest" ]; then
    echo "Rule pack. v$ver. Its $total dated sources were verified between $oldest and $newest${age:+ (newest $age days ago)}. The checks run against this dated snapshot, not the live guideline pages."
  else
    echo "Rule pack. v$ver, sources last verified unknown. The checks run against this dated snapshot, not the live guideline pages."
  fi
  if [ -n "$age" ] && [ "$age" -le "$stale" ] && [ "${old:-0}" -gt 0 ]; then
    echo "Rule pack. $old of $total dated sources were last verified more than $stale days ago, so their rules may have changed since. Each one carries its date as verified_on in data/regulatory-deadlines.json."
  fi
  if [ -z "$age" ]; then
    echo "Rule pack freshness not checked. The verified date could not be read or compared, so treat these rules as possibly stale."
  elif [ "$age" -gt "$stale" ]; then
    echo "Rule pack STALE. Older than $stale days, so a rule Apple or Google changed since then is not checked. Update with git -C \"$root\" pull, or reinstall."
  fi
}

# What a code scan cannot prove, recorded per app in .app-review-readiness.json (else the workspace's).
# A recorded fail blocks. "enforce": true or APP_STORE_GUARD_REQUIRE_READINESS=1 makes an open check block too.
readiness_check() {  # $1 app root, $2 workspace root
  local app="${1%/}" ws="${2%/}" d f="" from="" label req="${APP_STORE_GUARD_REQUIRE_READINESS:-0}" out rc sev id title fix
  label="${app#"$ws"/}"; [ "$app" = "$ws" ] && label="this project"
  d="$app"
  while :; do
    if [ -e "$d/.app-review-readiness.json" ] || [ -L "$d/.app-review-readiness.json" ]; then f="$d/.app-review-readiness.json"; break; fi
    case "$d/" in "$ws"/*) ;; *) break ;; esac
    { [ "$d" = "$ws" ] || [ "$d" = "/" ] || [ -z "$d" ]; } && break
    d="$(dirname "$d")"
  done
  [ -z "$f" ] && { [ -e "$ws/.app-review-readiness.json" ] || [ -L "$ws/.app-review-readiness.json" ]; } && f="$ws/.app-review-readiness.json"
  if [ -n "$f" ] && [ "$f" != "$app/.app-review-readiness.json" ]; then
    from=", from ${f#"$ws"/}"; [ "$f" = "$ws/.app-review-readiness.json" ] && from=", from the workspace file"
  fi
  echo ""
  if [ -z "$f" ]; then
    echo "Manual checks for $label. Not attested. The scan proves code, config and manifests only. It cannot prove a working demo account, a live backend, review notes, screenshots of this build, account deletion on a real device, privacy labels that match runtime, or an in-app purchase the reviewer can reach. Copy templates/app-review-readiness.json to the app folder and record each one."
    [ "$req" = "1" ] && finding critical "MANUAL-READINESS-MISSING" "No .app-review-readiness.json for $label, and readiness is required" "Copy templates/app-review-readiness.json to the app folder, test each item on the release build, and record pass, fail, or n/a with a reason."
    flush_findings; return 0
  fi
  if [ ! -f "$f" ] || [ ! -r "$f" ]; then
    finding critical "MANUAL-READINESS-UNREADABLE" ".app-review-readiness.json for $label${from} exists but is not a readable file, so a fail inside it cannot be seen" "Replace it with a regular file shaped like templates/app-review-readiness.json, or remove it."
    flush_findings; return 0
  fi
  if ! tool_ok python3 -I -c pass; then
    finding critical "MANUAL-READINESS-UNREAD" ".app-review-readiness.json exists for $label, but python3 is not available to read it" "Install python3, then run the guard again."
    flush_findings; return 0
  fi
  # Isolated, unless PYTHONPATH is set and every folder in it lies apart from the project. The tests load a sitecustomize that way.
  local iso=-I
  if [ -n "${PYTHONPATH:-}" ] && python3 -I -c '
import os, sys
here = [os.path.realpath(p) for p in [os.getcwd()] + sys.argv[1:]]
for p in os.environ["PYTHONPATH"].split(os.pathsep):
    q = os.path.realpath(p)
    for h in here:
        try:
            near = os.path.commonpath([q, h]) in (q, h)
        except ValueError:  # two Windows drives
            near = False
        if near or not p:
            sys.exit(1)' "${f%/*}" "${DIR:-.}" "${PROJECT_ROOT:-.}" 2>/dev/null; then iso=""; fi
  out="$(python3 ${iso:+"$iso"} - "$f" "$req" "$from" <<'PYR'
import sys
sys.path[:] = [p for p in sys.path if p]
import datetime, json, os, re, signal, stat, sys, threading

CHECKS = [
    ("demo_account", True, "A reviewer can sign in with the demo account in the review notes", "Create a demo account that works against production, put it in App Review Information, and sign in with it on the release build (Apple 2.1, Google Play app access)."),
    ("live_backend", True, "The backend the reviewer reaches is live and holds test data", "Point the release build at production, load the data a reviewer needs, and keep it up for the whole review (Apple 2.1)."),
    ("review_notes", True, "Review notes say where every feature is and how to reach it", "Write the tap path to each feature, the IAP, and anything behind login or region in App Review Information (Apple 2.1, 2.3.1)."),
    ("screenshots_match_build", True, "Screenshots show this build, in use, for each device family you support", "Capture screenshots from the release build with the app in use, and upload the required sizes for each device family you support, iPad included if the app runs there. App Store Connect scales the smaller sizes, so check those layouts on a device (Apple 2.3.3, 2.3.14)."),
    ("account_deletion_device_test", True, "Account deletion works end to end on a real device", "Delete an account on a real device. After the completion time you tell users, check that the account and its sessions are gone, that its data is deleted except what you disclose keeping (Apple allows records the law requires, Google Play also allows security, fraud-prevention, and regulatory records), and that signing in again does not bring the old account back (Apple 5.1.1(v), Google Play account deletion)."),
    ("privacy_labels_match_runtime", False, "Privacy labels and Data Safety match what the build and its SDKs collect", "Compare App Privacy answers and the Data Safety form with traffic from the release build, SDKs included (Apple 5.1.2, Google Play User Data). Every app has this check, so n/a is not accepted."),
    ("iap_reachable_by_reviewer", True, "A reviewer can find and complete every in-app purchase", "Make every product reachable in the review build, submit the IAPs with the version, and name where they are in the review notes (Apple 2.1(b), 3.1.1)."),
]


class Dup(list):
    pass


def keep_dups(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            prev = out[key]
            if isinstance(prev, Dup):
                prev.append(value)
            else:
                out[key] = Dup([prev, value])
        else:
            out[key] = value
    return out


def flat(value):
    if isinstance(value, Dup):
        for item in value:
            yield from flat(item)
    else:
        yield value


def merge_checks(value):
    """Every checks object is read, and every value kept, so a fail is never lost."""
    parts = list(flat(value))
    good = [p for p in parts if isinstance(p, dict)]
    merged = {}
    for part in good:
        for key, item in part.items():
            merged.setdefault(key, []).extend(flat(item))
    checks = {k: (Dup(v) if len(v) > 1 else v[0]) for k, v in merged.items()} if good else None
    return checks, len(good) < len(parts)


def clean(value, limit=300):
    text = str(value).encode("ascii", "replace").decode("ascii")
    return "".join(c if c.isprintable() and c not in "\t" else " " for c in text)[:limit]


def emit(*fields):
    sys.stdout.write("\t".join(clean(f) for f in fields) + "\n")


READ_LIMIT = 8 * 1024 * 1024
READ_DEADLINE = 10


class Late(Exception):
    pass


def late(signum, frame):
    raise Late()


FINISH = threading.Lock()
WATCHDOGS = []


def give_up():
    # Without SIGALRM a blocked read cannot be interrupted. Whichever side takes FINISH first owns END.
    if not FINISH.acquire(False):
        return
    try:
        emit("critical", "MANUAL-READINESS-UNREADABLE", ".app-review-readiness.json could not be read within %d seconds, so a fail inside it cannot be seen" % READ_DEADLINE, "Move it to a local disk as a regular file shaped like templates/app-review-readiness.json.")
        sys.stdout.write("END\n")
        sys.stdout.flush()
    finally:
        os._exit(0)


def run():
    path, required, src = sys.argv[1], sys.argv[2] == "1", sys.argv[3]
    raw = b""
    # A stalled read or a FIFO where O_NONBLOCK is missing must end in a finding, never a hang.
    if hasattr(signal, "SIGALRM"):
        signal.signal(signal.SIGALRM, late)
        signal.alarm(READ_DEADLINE)
    else:
        watchdog = threading.Timer(READ_DEADLINE, give_up)
        watchdog.daemon = True
        WATCHDOGS.append(watchdog)
        watchdog.start()
    try:
        # Non-blocking open and fstat on the same descriptor, so a file swapped for a FIFO cannot hang the read.
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                emit("critical", "MANUAL-READINESS-UNREADABLE", ".app-review-readiness.json is not a regular file, so a fail inside it cannot be seen", "Replace it with a regular file shaped like templates/app-review-readiness.json, or remove it.")
                return
            fh = os.fdopen(fd, "rb")
            fd = -1
            with fh:
                raw = fh.read(READ_LIMIT + 1)
            if len(raw) > READ_LIMIT:
                emit("critical", "MANUAL-READINESS-UNREADABLE", ".app-review-readiness.json is larger than 8 MiB, so it was not read and a fail inside it cannot be seen", "Keep it to the shape of templates/app-review-readiness.json, which is under 1 KB.")
                return
        finally:
            if fd >= 0:
                os.close(fd)
        data = json.loads(raw, object_pairs_hook=keep_dups)
    except Late:
        emit("critical", "MANUAL-READINESS-UNREADABLE", ".app-review-readiness.json could not be read within %d seconds, so a fail inside it cannot be seen" % READ_DEADLINE, "Move it to a local disk as a regular file shaped like templates/app-review-readiness.json.")
        return
    except (OSError, ValueError, RecursionError):
        data = None
    dups = isinstance(data, dict) and any(isinstance(v, Dup) for v in data.values())
    if isinstance(data, dict):
        if isinstance(data.get("checks"), Dup):
            data["checks"], bad_part = merge_checks(data["checks"])
            if bad_part and data["checks"] is not None:
                emit("critical", "MANUAL-READINESS-UNREADABLE", ".app-review-readiness.json repeats checks and one of them is not an object, so a fail inside it cannot be ruled out", "Keep one checks object, as in templates/app-review-readiness.json.")
        strict = required or (data.get("enforce") is True if not isinstance(data.get("enforce"), Dup) else any(v is True for v in data["enforce"]))
    else:
        # Only an unparsed file falls back to the raw text, to stay on the safe side.
        strict = required or (data is None and re.search(rb'"enforce"\s*:\s*true', raw) is not None)
    if not isinstance(data, dict) or not isinstance(data.get("checks"), dict):
        emit("critical", "MANUAL-READINESS-UNREADABLE", ".app-review-readiness.json is not valid JSON with a checks object, so a fail inside it cannot be seen", "Fix the file using templates/app-review-readiness.json as the shape. Until then no manual check counts as done.")
        return
    checks = data["checks"]
    notes = data.get("notes")
    if notes is None:
        notes = {}
    elif not isinstance(notes, dict):
        emit("high", "MANUAL-READINESS-NOTES-INVALID", "notes in .app-review-readiness.json is not an object, so no n/a reason counts", "Make notes an object keyed by check name, as in templates/app-review-readiness.json.")
        notes = {}
    passed, still_open = 0, []
    for key, na_ok, title, fix in CHECKS:
        tag = "MANUAL-" + key.upper().replace("_", "-")
        value = checks.get(key, "missing")
        if isinstance(value, Dup):
            dups = True
        values = list(flat(value))
        if any(not isinstance(v, str) for v in values):
            emit("critical", tag + "-INVALID", "%s, recorded as something other than text, so a fail inside it cannot be ruled out" % title, "Write pass, fail, n/a, or todo as plain text, as in templates/app-review-readiness.json.")
            still_open.append(key)
            continue
        seen = {v.strip().lower() for v in values}
        value = "fail" if "fail" in seen else (seen.pop() if len(seen) == 1 else "conflicting")
        reason = notes.get(key)
        has_reason = isinstance(reason, str) and reason.strip() != ""
        if value == "pass" or (value in ("n/a", "na") and na_ok and has_reason):
            passed += 1
            continue
        if value == "fail":
            emit("critical", tag + "-FAILED", title + ", recorded as failed", fix)
            continue
        if value in ("n/a", "na"):
            value = "n/a not accepted" if not na_ok else "n/a with no reason in notes"
        still_open.append(key)
        if strict:
            emit("critical", tag + "-UNVERIFIED", "%s, not verified (%s)" % (title, value), fix)
    if dups:
        emit("high", "MANUAL-READINESS-DUPLICATE-KEY", ".app-review-readiness.json repeats a key, so the guard kept every value and a recorded fail still counts", "Keep each key once, as in templates/app-review-readiness.json.")
    when = data.get("checked_on")
    when = when if isinstance(when, str) else None
    try:
        age = (datetime.date.today() - datetime.date.fromisoformat(str(when))).days
    except (TypeError, ValueError):
        age = None
    build = data.get("build")
    build = build if isinstance(build, str) and build.strip() else "an unnamed build"
    emit("info", "Manual checks. %d of %d attested for %s%s%s.%s" % (
        passed, len(CHECKS), build, (", checked %s" % when) if age is not None else ", no valid checked_on date", src,
        (" Still open. " + ", ".join(still_open) + ".") if still_open else ""))
    if age is None:
        emit("high", "MANUAL-READINESS-STALE", ".app-review-readiness.json has no valid checked_on date", "Re-run the manual checks on the build you are submitting and set checked_on to that day, as YYYY-MM-DD.")
    elif age < 0:
        emit("high", "MANUAL-READINESS-STALE", ".app-review-readiness.json has a checked_on date in the future", "Set checked_on to the day the manual checks were actually run.")
    elif age > 30:
        emit("high", "MANUAL-READINESS-STALE", ".app-review-readiness.json is older than 30 days", "Re-run the manual checks on the build you are submitting and update checked_on.")


try:
    run()
except Exception:
    sys.stdout.write("CRASH\n")
finally:
    if hasattr(signal, "SIGALRM"):
        signal.alarm(0)
    for watchdog in WATCHDOGS:
        watchdog.cancel()
    if not FINISH.acquire(False):
        threading.Event().wait(5)
        os._exit(0)
sys.stdout.write("END\n")
PYR
)"; rc=$?
  if [ "$rc" -ne 0 ] || [ "$(printf '%s\n' "$out" | tail -n 1)" != "END" ] || printf '%s\n' "$out" | grep_q -x 'CRASH'; then
    finding critical "MANUAL-READINESS-UNREADABLE" ".app-review-readiness.json for $label could not be read" "Fix the file using templates/app-review-readiness.json as the shape. Until then no manual check counts as done."
    flush_findings; return 0
  fi
  while IFS="$(printf '\t')" read -r sev id title fix; do
    case "$sev" in
      info) echo "${id/Manual checks./Manual checks for $label.}" ;;
      critical|high|medium) case "$id" in MANUAL-[A-Z-]*) finding "$sev" "$id" "$title ($label)" "$fix" ;; esac ;;
    esac
  done <<READINESS_EOF
$out
READINESS_EOF
  flush_findings
}

# The deadline list prints after the findings, and only for the stores this project ships to (issue #842).
helper_script() {  # $1 a script name. prints where this install keeps it
  local hd c
  hd="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  for c in "$hd/../../scripts/$1" "$hd/../skills/app-store-compliance/scripts/$1" "${HOME:-}/.agents/skills/app-store-compliance/scripts/$1"; do
    [ -f "$c" ] && { printf '%s/%s\n' "$(cd "${c%/*}" && pwd)" "$1"; return 0; }
  done
  return 1
}
# The store listing beside the app. Advice only, it never changes the verdict. APP_STORE_GUARD_LISTING=0 turns it off.
# Each line starts with its own word, so no reader of this report takes a listing line for a code finding.
listing_check() {
  local py d out n
  [ "${APP_STORE_GUARD_LISTING:-1}" != 0 ] || return 0
  extra_pass && tool_ok python3 -I -c pass && py="$(helper_script metadata-audit.py)" || return 0
  { find "$PROJECT_ROOT" -mindepth 1 -maxdepth 5 \( -type d \( -name node_modules -o -name Pods -o -name .git -o -name build -o -name dist -o -name vendor -o -name DerivedData \) -prune \) \
      -o -type d -path '*/fastlane/metadata' -print -prune 2>/dev/null | sort
    for d in "$PROJECT_ROOT"/metadata; do
      [ -n "$(find "$d" -maxdepth 3 -type f \( -name name.txt -o -name title.txt -o -name description.txt -o -name full_description.txt \) -print 2>/dev/null | head -n 1)" ] && printf '%s\n' "$d"
    done; } | head -n 5 | while IFS= read -r d; do
    if [ "$CMD_TARGET_ANDROID_ONLY" -eq 1 ]; then [ -d "$d/android" ] || continue; d="$d/android"; fi
    out="$(python3 -I "$py" "$d" 2>/dev/null)"
    n="$(printf '%s\n' "$out" | sed -n 's/^Summary[.] //p')"
    [ -n "$n" ] || continue
    echo ""
    echo "Listing. ${d#"$PROJECT_ROOT"/} $n. Advice only, the verdict below is about the code."
    printf '%s\n' "$out" | awk '/^  \[(CRITICAL|HIGH)\] / { sev = $1; gsub(/[][]/, "", sev); id = $2; at = $0; sub(/^[^(]*\(/, "", at); sub(/\)$/, "", at); getline m; sub(/^ +/, "", m)
      if (++n <= 8) print "  listing. " sev " " id " " m " (" at ")" } END { if (n > 8) print "  listing. and " n - 8 " more high or critical lines" }'
    echo "Listing. Every line and its fix. python3 \"$py\" \"$d\""
  done
}
# The built file the command uploads. The source scan cannot see what a library or the build added to it.
# Advice by default, so a submit that passed before still passes. APP_STORE_GUARD_ARTIFACT=block makes a critical one block, 0 turns it off.
artifact_check() {
  local py f s out n mode="${APP_STORE_GUARD_ARTIFACT:-1}" g
  [ "$mode" != 0 ] || return 0
  if ! tool_ok python3 -I -c pass || ! py="$(helper_script artifact-audit.py)"; then
    if [ "$mode" = block ] && grep -iE '[.](ipa|apk|aab)|(ipa|apk|aab|file|path)(_paths?)?["'\'']?[=:[:space:]]|upload-package|[[:space:]]-f[[:space:]]' <<<"$CMD" >/dev/null; then
      echo ""; echo "Built file. Python 3 or scripts/artifact-audit.py was not found, so the built file was not read and this blocks."; CRIT=$((CRIT+1))
    fi
    return 0
  fi
  if [ -n "$CMD" ]; then
    ARTIFACTS="$(ASCG_C="$CMD" ASCG_D="$PROJECT_ROOT" python3 -I -c '
import os, re, shlex
cmd, root, seen, lost = os.environ["ASCG_C"], os.environ["ASCG_D"], [], []
named = re.compile(r"[.](ipa|apk|aab)(?![A-Za-z0-9_])", re.I)
uploads = re.compile(r"fastlane|supply|pilot|deliver|upload|submit|publish|altool|transporter", re.I)
takes = re.compile(r"(--?)?(ipa|apk|aab|path|file|upload-package|assetfile)(_paths?)?[:=]?\Z|(SUPPLY|PILOT|DELIVER)_(IPA|APK|AAB)(_PATHS?)?\Z", re.I)
short = {"altool": ("-f",), "fastlane": ("-b", "-f", "-i"), "supply": ("-b", "-f"), "pilot": ("-i",), "deliver": ("-i",)}
quiet = {"rm", "cp", "mv", "ls", "cd", "cat", "echo", "printf", "mkdir", "touch", "chmod", "test", "[", "[["}
only = re.compile(r"(--?)?(ipa|apk|aab)(_paths?)?[:=]?\Z", re.I)  # takes a built file and nothing else
raw = [x.strip("\"\x27") for x in re.split(r"\s+", cmd)]
def look(w):  # a path, or one after = or : or @, or a list with commas
    if "," in w and all([look(x) for x in w.split(",") if x]):
        return True
    found = False
    for v in [w] + [w.split(c, 1)[1] for c in "=:@" if c in w]:
        if not named.search(v[-5:]):
            continue
        if os.environ.get("ASC_W_ROOT"):  # Git Bash, where a drive is a folder
            v = re.sub(r"^([A-Za-z]):[\\/]+", lambda m: "/" + m[1].lower() + "/", v).replace("\\", "/")
        v = os.path.expanduser(v)
        for p in (v, os.path.join(root, v)):
            p = os.path.abspath(p)
            if os.path.isfile(p) and "\n" not in p:
                found = True
                if not any(os.path.samefile(p, q) for q in seen):
                    seen.append(p)
    return found
def walk(text, deep):
    lex = shlex.shlex(text.replace(chr(92) + "\n", " ").replace("\n", " ; "), posix=True, punctuation_chars=True)
    lex.whitespace_split, lex.commenters, parts = True, "", [[]]
    for w in lex:
        if w and not w.strip("();|&"):
            parts.append([])
        else:
            parts[-1].append(w)
    for part in parts:
        first = next((os.path.basename(w) for w in part if not re.match(r"\w+=", w)), "")
        sends = uploads.search(" ".join(part)) and first not in quiet
        flags = {f for w in part for f in short.get(os.path.basename(w), ())}
        for n, w in enumerate(part):
            before = part[n - 1] if n else ""
            key, _, value = re.sub("[:=]", "=", w, count=1).partition("=")
            for k, v in ((before if before[:1] == "-" or before[-1:] in (":", "=") else "", w), (key, value)):
                if sends and v and v[0] != "-" and "://" not in v and (takes.match(k) or k in flags) and (re.search("[$`*?]", v) or only.match(k) and not named.search(v)):
                    lost.append(v)  # a variable, a wildcard, or a name without the extension of a built file
            if not named.search(w) or look(w) or w in plain:
                continue
            if deep < 3 and re.search(r"\s", w) and "$(" not in w and "`" not in w and uploads.search(w):
                walk(w, deep + 1)
            elif sends and not re.search("output|dest", before + " " + key, re.I) and before != "-o" and before.strip("<>"):
                lost.append(w)
for x in raw:
    look(x.rstrip(";&|)"))
# PowerShell writes a path with single backslashes, which the shell rules above take out.
plain = {x.replace(chr(92), "") for x in raw if named.search(x) and look(x)}
try:
    walk(cmd, 0)
except ValueError:
    if named.search(cmd) and uploads.search(cmd):
        lost.append(cmd)
print("\n".join(seen[:3]))
if lost or len(seen) > 3:
    print("?")' 2>/dev/null)" || ARTIFACTS="?"
    while IFS= read -r f; do
      [ -n "$f" ] || continue
      if [ "$f" = "?" ]; then  # a fourth file, a variable, a wildcard, a file that is not there yet, or a failed search
        [ "$mode" = block ] || continue
        echo ""; echo "Built file. This command names one that could not be checked here, so it blocks. Name up to three files that exist, by their full path."
        CRIT=$((CRIT+1)); continue
      fi
      s="${f//[[:cntrl:]]/?}"
      # A hook has little time left here, and one that runs out lets the submit through.
      out="$(APP_STORE_ARTIFACT_SECONDS="${APP_STORE_ARTIFACT_SECONDS:-20}" python3 -I "$py" "$f" 2>/dev/null)"
      n="$(printf '%s\n' "$out" | sed -n 's/^Summary[.] critical=\([0-9][0-9]*\).*/\1/p')"
      [ -n "$n" ] || { echo ""; echo "Built file. $s could not be read."; [ "$mode" != block ] || CRIT=$((CRIT+1)); continue; }
      # In block mode a file that was not read in full is no pass.
      if [ "$mode" = block ] && [ "$n" -eq 0 ] && printf '%s\n' "$out" | grep '^Not read[.] ' >/dev/null; then
        echo ""; echo "Built file. $s could not be read in full, so it blocks."; CRIT=$((CRIT+1))
        printf '%s\n' "$out" | grep -E '^Not read[.] ' | head -n 3
        continue
      fi
      echo ""
      if [ "$mode" = block ] && [ "$n" -gt 0 ]; then
        echo "Built file. $s"
        printf '%s\n' "$out" | grep -E '^  \[|^        (file|fix)[.] ' | sed 's/^        /      /'
        CRIT=$((CRIT+n))
      else
        g=" Advice only, set APP_STORE_GUARD_ARTIFACT=block to stop on a critical one."; [ "$mode" != block ] || g=""
        echo "Built file. $s $(printf '%s\n' "$out" | sed -n 's/^Summary[.] //p').$g"
        printf '%s\n' "$out" | sed -nE 's/^  \[(CRITICAL|HIGH)\] +([A-Z0-9][A-Z0-9.-]*)  (.*)$/  built. \1 \2 \3/p'
      fi
      printf '%s\n' "$out" | grep -E '^Not read[.] ' | head -n 3
      echo "Built file. Every line and its fix. python3 \"$py\" \"$s\""
    done <<EOF7
$ARTIFACTS
EOF7
    return 0
  fi
  for g in build/app/outputs/bundle/release build/app/outputs/flutter-apk build/ios/ipa app/build/outputs/bundle/release app/build/outputs/apk/release android/app/build/outputs/bundle/release android/app/build/outputs/apk/release; do
    f="$(find "$PROJECT_ROOT/$g" -maxdepth 1 -type f \( -name '*-release.aab' -o -name '*-release.apk' -o -name '*.ipa' \) -print 2>/dev/null | head -n 1)"
    [ -n "$f" ] || continue
    echo ""
    echo "Built file. ${f#"$PROJECT_ROOT"/} was not read. Check it before the upload. python3 \"$py\" \"$f\""
  done
}
print_deadlines() {
  local hd py="" c plats=""
  hd="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  for c in "$hd/../../scripts/deadline-checker.py" "$hd/../skills/app-store-compliance/scripts/deadline-checker.py" "${HOME:-}/.agents/skills/app-store-compliance/scripts/deadline-checker.py"; do
    if [ -f "$c" ]; then py="$c"; break; fi
  done
  [ -n "$py" ] || return 0
  echo ""
  if ! tool_ok python3 -I -c pass; then echo "Regulatory deadline list skipped. python3 not found."; return 0; fi
  [ "$ANY_IOS" -eq 1 ] && plats="ios"
  [ "$ANY_AND" -eq 1 ] && plats="${plats:+$plats,}android"
  if [ -n "$plats" ]; then python3 -I "$py" --brief --platforms "$plats"; else python3 -I "$py" --brief; fi
}

echo "== App Store Compliance Guard =="
echo "Project. $DIR"
rule_pack_line
ROOTS="$(app_roots)"
UNITY_OUT="$(unity_exports "${DIR%/}")"
ALL_APP_ROOTS="$(printf '%s\n' "$ROOTS" | while IFS= read -r r; do [ -n "$r" ] && (cd "$r" 2>/dev/null && pwd -P); done)"
if [ -n "$ROOTS" ]; then
  PROJECT_ROOT="${DIR%/}"
  echo "Apps. $(printf '%s\n' "$ROOTS" | grep -c .) app roots, each scanned on its own"
  echo ""
  POOL_FW=""; SPLIT_NATIVE=""
  if printf '%s\n' "$ROOTS" | sed 's:/$::' | grep -xF "$PROJECT_ROOT" >/dev/null; then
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
    POOL_PRUNE=(${NESTED_PRUNE[@]+"${NESTED_PRUNE[@]}"})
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
    if [ -n "$POOL_FW" ] && { [ "${ROOT%/}" = "$PROJECT_ROOT" ] || printf '%s' "$SPLIT_NATIVE" | grep_q -xF "${ROOT%/}"; }; then
      INHERIT_FW="$POOL_FW"
    fi
    NESTED_PRUNE=()
    if [ "${ROOT%/}" = "$PROJECT_ROOT" ]; then
      while IFS= read -r OTHER; do [ "${OTHER%/}" != "$PROJECT_ROOT" ] && NESTED_PRUNE+=(-o -path "$(printf '%s' "$OTHER" | sed 's/[][*?\\]/\\&/g')"); done <<EOF2
$ROOTS
EOF2
    fi
    DIR="$ROOT"; WAIVE_APP=""   # the app folder as a waiver writes it, also for a linked app
    [ "${ROOT%/}" = "$PROJECT_ROOT" ] || WAIVE_APP="${ROOT#"$PROJECT_ROOT"/}"; WAIVE_APP="${WAIVE_APP%/}${WAIVE_APP:+/}"
    [ -L "${DIR%/}" ] && DIR="$(cd "$DIR" 2>/dev/null && pwd -P)"   # a linked app (issue #657) is walked through its target
    echo "App. $ROOT"
    scan_tree
    flush_findings
    # One scannable sibling must not speak for a root the store checks never ran on.
    # The project root scanned only beside a linked app, with no marker and nothing found, is not an app (#657).
    if [ "${ROOT%/}" = "$PROJECT_ROOT" ] && [ "$IS_IOS" -eq 0 ] && [ "$IS_AND" -eq 0 ] && [ "$IS_WEB" -eq 0 ] && [ "$NEEDS_NATIVE" -eq 0 ] && ! dir_has_app_marker "$PROJECT_ROOT"; then
      :
    else
      readiness_check "$ROOT" "$PROJECT_ROOT"
    fi
    if [ "${ROOT%/}" = "$PROJECT_ROOT" ] && [ "$IS_IOS" -eq 0 ] && [ "$IS_AND" -eq 0 ] && [ "$IS_WEB" -eq 0 ] && [ "$NEEDS_NATIVE" -eq 0 ] && ! dir_has_app_marker "$PROJECT_ROOT"; then
      :
    elif [ "$IS_IOS" -eq 0 ] && [ "$IS_AND" -eq 0 ] && { [ "$IS_WEB" -eq 0 ] || [ "$NEEDS_NATIVE" -eq 1 ]; }; then
      if web_only_root "$ROOT"; then echo "Website. ${ROOT#"$PROJECT_ROOT"/} is a Nuxt or Angular site and no store app, so no store check ran there."
      else UNCHECKED="${UNCHECKED:+$UNCHECKED, }${ROOT#"$PROJECT_ROOT"/}"; fi
    fi
  done <<EOF
$ROOTS
EOF
  # A split native app and the root it left are also scanned as one, as in 1.0.0, so evidence that spans
  # both (a shared source file and the split app) still counts. Only findings not listed above are added.
  if [ -n "$SPLIT_NATIVE" ]; then
    NESTED_PRUNE=(${POOL_PRUNE[@]+"${POOL_PRUNE[@]}"}); INHERIT_FW=""; DIR="$PROJECT_ROOT"; WAIVE_APP=""; POOL_PASS=1
    scan_tree >/dev/null
    POOL_PASS=0
    if [ "$(( ${#F_CRIT[@]} + ${#F_HIGH[@]} + ${#F_MED[@]} + ${#F_WAIVED[@]} ))" -gt 0 ]; then
      echo "App. $PROJECT_ROOT with its split native apps, scanned as one as in 1.0.0"
      flush_findings
    fi
  fi
  # The source an exported project was made from. Only findings not listed above are added.
  OWNERS="$(printf '%s\n' "$ROOTS" | while IFS= read -r r; do [ -z "$r" ] || export_owner "$r"; done | sort -u)"
  while IFS= read -r OWNER; do
    [ -n "$OWNER" ] && extra_pass || continue
    ! web_only_root "$OWNER" && printf '%s\n' "$ROOTS" | sed 's:/$::' | grep -xF "$OWNER" >/dev/null && continue
    NESTED_PRUNE=()
    while IFS= read -r OTHER; do
      case "$OTHER" in "$OWNER"/*) ;; *) continue ;; esac
      [ "$(export_owner "$OTHER")" = "$OWNER" ] || web_only_root "$OTHER" || NESTED_PRUNE+=(-o -path "$(printf '%s' "${OTHER%/}" | sed 's/[][*?\\]/\\&/g')")
    done <<EOF4
$ROOTS
EOF4
    INHERIT_FW=""; DIR="$OWNER"; WAIVE_APP="${OWNER#"$PROJECT_ROOT"}"; WAIVE_APP="${WAIVE_APP#/}"; WAIVE_APP="$WAIVE_APP${WAIVE_APP:+/}"; POOL_PASS=1; SHARED_PASS=1; F_NOTE=(); LOCAL_HIT=""
    scan_tree >/dev/null
    POOL_PASS=0; SHARED_PASS=0
    [ -z "$LOCAL_HIT" ] || F_NOTE+=("  shared. APPLE-2.1-STAGING-BACKEND  A local address in the code. Check that the app starts that server itself. $LOCAL_HIT")
    if [ "${#F_NOTE[@]}" -gt 0 ]; then
      echo "Shared code. $OWNER holds the source of its exported apps. These lines are advice and do not change the verdict, so check each one by hand."
      printf '%s\n' "${F_NOTE[@]}"
    fi
    if [ "$(( ${#F_CRIT[@]} + ${#F_HIGH[@]} + ${#F_MED[@]} + ${#F_WAIVED[@]} ))" -gt 0 ]; then
      echo "App. $OWNER with the projects it exported, scanned as one"
      flush_findings
    fi
  done <<EOF5
$OWNERS
EOF5
else
  PROJECT_ROOT="${DIR%/}"
  scan_tree
  flush_findings
  readiness_check "$DIR" "$DIR"
  RD_OTHER="$(find "$DIR" -mindepth 2 -maxdepth 8 -name .app-review-readiness.json -type f -print 2>/dev/null | grep -v -e '/node_modules/' -e '/Pods/' -e '/[.]pub-cache/' -e '/[.]git/' | head -1)"
  if [ -n "$RD_OTHER" ]; then
    echo "Manual checks. Another readiness file below this folder was not read, for example ${RD_OTHER#"${DIR%/}"/}. The guard reads the file in the folder you scan, so scan that app folder to use it."
  fi
fi
if [ -n "$UNITY_OUT" ] && printf '%s' "$CMD" | grep_q -iE -e '-buildtarget[[:space:]]+(ios|android)'; then
  echo "Exported. This command writes the Unity export again, so the older one in build or dist was not read."
elif [ -n "$UNITY_OUT" ] && extra_pass; then
  while IFS= read -r ROOT; do
    NESTED_PRUNE=(); INHERIT_FW=""; DIR="$ROOT"; WAIVE_APP="${ROOT#"$PROJECT_ROOT"/}/"
    echo "App. $ROOT"
    echo "Exported. Unity wrote this project, so it is scanned as well. Export it again or delete it if it is older than the build you submit."
    scan_tree
    flush_findings
  done <<EOF6
$UNITY_OUT
EOF6
  DIR="$PROJECT_ROOT"
fi
listing_check
artifact_check
print_deadlines


# ===== summary and exit =====
echo ""
if [ "${JS_STR_NOPARSER:-0}" = 1 ]; then
  echo "Note. Single-quoted and template strings in JS and TS files were not checked for localhost or staging hosts, because node or @babel/parser was not found. Set BABEL_PARSER_DIR or run npm i -g @babel/parser to check them."
fi
if [ -n "${TIER3_NOTE:-}" ]; then
  echo "Note. GOOGLE-ADAPTIVE-TIER3-ORIENTATION-LOCK is a manual check. A launcher activity may lock orientation or resizing in the merged release manifest at $TIER3_NOTE. Confirm it by hand (references/rules/android.md)."
fi
printf '%s\n' "$WAIVE_NOTES" | while IFS= read -r w; do [ -z "$w" ] || echo "Note. compliance-waivers.txt $w."; done
printf '%s\n' "$WAIVERS" | while IFS='|' read -r id w _ n _; do
  [ -n "$id" ] || continue
  case "$WAIVE_USED" in *" $n "*) continue ;; esac
  case "$FOUND_IDS" in
    *"|critical:$id|"*) echo "Note. compliance-waivers.txt line $n was not used. $id fires in a file that no line covers." ;;
    *) echo "Note. compliance-waivers.txt line $n was not used. This scan found no critical $id in $w. Remove that line." ;;
  esac
done
if [ "$WAIVED" -gt 0 ]; then
  echo "Waived. $WAIVED finding(s) stepped aside through compliance-waivers.txt. Each is listed above with its lines, reason and expiry."
  log_err "compliance-waivers.txt waived $WAIVED critical finding(s)"
fi
echo "Summary. critical=$CRIT high=$HIGH medium=$MED"
# Printed before every exit, so a blocked run still says whether every app root was scanned (Fleet Sweep reads it).
COV_WHY=""
[ -n "$SCAN_ERROR" ] && COV_WHY="scan error"
[ -n "$UNCHECKED" ] && COV_WHY="${COV_WHY:+$COV_WHY; }no native project in $UNCHECKED"
{ [ "$ANY_NATIVE" -eq 0 ] && { [ "$ANY_WEB" -eq 0 ] || [ "$ANY_NEEDS_NATIVE" -eq 1 ]; }; } && COV_WHY="${COV_WHY:+$COV_WHY; }no iOS or Android project found"
echo "Coverage. $([ -n "$COV_WHY" ] && echo incomplete || echo complete) ios=$ANY_IOS android=$ANY_AND web=$ANY_WEB${COV_WHY:+ reason=$COV_WHY}"
tool_ok python3 -I -c pass || echo "Note. Python 3 was not found, so some checks did not run and others read less of the code. Install Python 3 and run the guard again for the full scan."
# Issue #658. A run killed by the hook timeout looks like a silent pass, so say how long this one took.
SLOW_SECS="${APP_STORE_GUARD_SLOW_SECS:-45}"
case "$SLOW_SECS" in ''|*[!0-9]*) SLOW_SECS=45 ;; esac
echo "Scan time. ${SECONDS}s"
[ "$SECONDS" -ge "$SLOW_SECS" ] && echo "Slow scan. This run is close to the Claude Code hook timeout of 60 seconds. Raise \"timeout\" on the hook entry in settings.json to at least 120."
echo "Reference. docs/ in the app-store-compliance repo, and data/rejection-patterns.json"

if [ "$CRIT" -gt 0 ]; then
  if [ "${APP_STORE_GUARD_OK:-0}" = "1" ]; then
    echo "APP_STORE_GUARD_OK set. Critical findings present but the submission is allowed."
    log_err "override used with $CRIT critical findings"
    emit_report 0; exit 0
  fi
  echo ""
  echo "BLOCKED. $CRIT critical rejection risk(s) above. Fix them, or set APP_STORE_GUARD_OK=1 to override."
  echo "Next. Fix each [CRITICAL] line using its fix. line, then run the same command again."
  [ "$WAIVE_HOOK" -eq 0 ] || echo "Note. compliance-waivers.txt was not read. A hook reads it only when its owner allows it, see docs/WHAT-THE-SCAN-PROVES.md."
  [ "${REPORT_DEGRADED:-0}" = "1" ] && echo "BLOCKED. $CRIT critical rejection risk(s). Full report on stdout (no temp file available for buffering)." >&2
  emit_report 2; deny_exit 2
fi
# A scan buffer that failed mid-run leaves the result unknown, never CLEAR.
if [ -n "$SCAN_ERROR" ]; then
  NOTE="NOT CHECKED. The scan could not run because $SCAN_ERROR."
  echo ""; echo "$NOTE"
  if [ -n "$STDIN_JSON" ]; then block_unchecked "$NOTE"; emit_report 0; echo "$NOTE" >&2; exit 0; fi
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
  if [ -n "$STDIN_JSON" ]; then block_unchecked "$NOTE $NEXT"; emit_report 0; echo "$NOTE $NEXT" >&2; exit 0; fi
  exit 1
fi
echo ""
[ "$ANY_NATIVE" -eq 0 ] && echo "Web project only. No iOS or Android project was found here, so only the web checks ran."
echo "CLEAR. 0 critical risks in the code scan. Read any [HIGH] and [MEDIUM] lines above, then walk docs/PRE-SUBMISSION-CHECKLIST.md for the account and listing checks a scan cannot see."
emit_report 0; exit 0
