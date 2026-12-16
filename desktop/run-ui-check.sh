#!/usr/bin/env bash
set -euo pipefail

if (( $# < 2 )); then
  printf 'Usage: bash %s "/absolute/path/to/test/Launch Tower.app" /path/to/isolated-workspace [test-command ...]\n' "$0" >&2
  exit 2
fi
bundle="$(cd "$1" && pwd -P)"
workspace="$(cd "$2" && pwd -P)"
shift 2
executable="$bundle/Contents/MacOS/LaunchTower"
state_root="$(cd "${LAUNCHTOWER_UI_STATE_ROOT:-${TMPDIR:-/private/tmp}}" && pwd -P)"
if [[ ! -x "$executable" || "$state_root" == / || "$workspace" != "$state_root/"* ]]; then
  printf 'Use a Launch Tower test build and an isolated data directory under %s.\n' "$state_root" >&2
  exit 2
fi
if [[ "$bundle" != "$state_root/"* ]]; then
  identifier="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$bundle/Contents/Info.plist")"
  if [[ "$identifier" != io.github.taigashinohara.launchtower.delivery-ui-check ]]; then
    printf 'A separate build volume requires the dedicated delivery UI test bundle.\n' >&2
    exit 2
  fi
fi

storegate_pids() {
  ps -axo pid=,comm= | awk '/\/LaunchTower$/ {print $1}' | sort -n
}

before="$(storegate_pids)"
LAUNCHTOWER_WORKSPACE_DIR="$workspace" PYTHONDONTWRITEBYTECODE=1 "$executable" &
test_pid=$!

test_running() {
  ps -p "$test_pid" -o ppid= -o comm= | awk -v parent="$$" -v executable="$executable" '
    $1 == parent { sub(/^[[:space:]]*[0-9]+[[:space:]]+/, ""); if ($0 == executable) running = 1 }
    END { exit !running }
  '
}

cleanup() {
  status=$?
  trap - EXIT
  if test_running; then
    kill -TERM "$test_pid" 2>/dev/null || true
    for delay in 1 2 3 4 5; do
      test_running || break
      sleep 1
    done
    if test_running; then
      kill -KILL "$test_pid" 2>/dev/null || true
    fi
  fi
  wait "$test_pid" 2>/dev/null || true
  after="$(storegate_pids)"
  if [[ "$before" == "$after" ]]; then
    printf 'Test Launch Tower exited. Existing Launch Tower PIDs are unchanged.\n'
  else
    printf 'Test PID %s exited. Launch Tower PIDs before: [%s], after: [%s]\n' "$test_pid" "$before" "$after" >&2
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
printf 'Test Launch Tower PID: %s\n' "$test_pid"
if (( $# )); then
  "$@" "$test_pid"
else
  read -r -p 'Press Return after checking the test window. ' _
fi
