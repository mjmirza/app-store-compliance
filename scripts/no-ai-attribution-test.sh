#!/usr/bin/env bash
# Tests .github/scripts/no-ai-attribution.sh in a throwaway repository. It never reads this repository's commits.
set -uo pipefail
CHECK="$(cd "$(dirname "$0")/.." && pwd)/.github/scripts/no-ai-attribution.sh"
PASS=0; FAIL=0
ok(){ PASS=$((PASS+1)); printf 'PASS  %s\n' "$1"; }
bad(){ FAIL=$((FAIL+1)); printf 'FAIL  %s\n' "$1"; }

R="$(mktemp -d)"; trap 'rm -rf "$R"' EXIT
export GIT_AUTHOR_NAME="Dev" GIT_AUTHOR_EMAIL="dev@example.com" GIT_COMMITTER_NAME="Dev" GIT_COMMITTER_EMAIL="dev@example.com"
git -C "$R" init -q
git -C "$R" commit -q --allow-empty -m "first"
BASE="$(git -C "$R" rev-parse HEAD)"
git -C "$R" commit -q --allow-empty -m "second"
CLEAN="$(git -C "$R" rev-parse HEAD)"

OUT="$(cd "$R" && bash "$CHECK" "$BASE" "$CLEAN" 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && grep -q "No AI attribution found" <<<"$OUT" && ok "a clean range passes" || bad "a clean range passes (rc=$RC)"

OUT="$(cd "$R" && bash "$CHECK" 1111111111111111111111111111111111111111 "$CLEAN" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q "could not resolve" <<<"$OUT" && ! grep -q "No AI attribution found" <<<"$OUT" && ok "a base that cannot be resolved fails instead of passing" || bad "a base that cannot be resolved fails instead of passing (rc=$RC)"

OUT="$(cd "$R" && bash "$CHECK" "$BASE" no-such-branch 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q "could not resolve" <<<"$OUT" && ok "a head that cannot be resolved fails" || bad "a head that cannot be resolved fails (rc=$RC)"

git -C "$R" commit -q --allow-empty -m "third" -m "Co-Authored-By: Claude <noreply@anthropic.com>"
OUT="$(cd "$R" && bash "$CHECK" "$CLEAN" HEAD 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q "AI attribution line" <<<"$OUT" && ok "an attribution line in the range fails" || bad "an attribution line in the range fails (rc=$RC)"

THIRD="$(git -C "$R" rev-parse HEAD)"
{ printf 'fourth\n\nCo-Authored-By: Claude <noreply@anthropic.com>\n'; seq 1 20000; } | git -C "$R" commit -q --allow-empty -F -
OUT="$(cd "$R" && bash "$CHECK" "$THIRD" HEAD 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q "AI attribution line" <<<"$OUT" && ok "an attribution line above a very long message fails" || bad "an attribution line above a very long message fails (rc=$RC)"

# A file size limit of 0 leaves the shell no temp file, as a full or read-only disk does.
OUT="$(cd "$R" && trap '' XFSZ && ulimit -f 0 && bash "$CHECK" "$CLEAN" "$THIRD" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && ok "an attribution line fails where no temp file can be written" || bad "an attribution line fails where no temp file can be written (rc=$RC)"

OUT="$(cd "$R" && bash "$CHECK" HEAD HEAD 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && ok "an empty range has nothing to flag" || bad "an empty range has nothing to flag (rc=$RC)"

echo "no-ai-attribution-test: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
