#!/usr/bin/env bash
# Fails if any commit in base..head has an AI author, committer or attribution line.
set -uo pipefail
base="${1:-}"; head="${2:-HEAD}"
if [ -z "$base" ] || [ "$base" = "0000000000000000000000000000000000000000" ]; then range="$head"; else range="$base..$head"; fi
pattern='claude|anthropic|openai|chatgpt|copilot|cursor|codex|gemini|devin'
# A range git cannot resolve (a base that was never fetched, a typo) checked nothing, so it fails instead of passing.
if ! shas="$(git rev-list "$range")"; then
  echo "::error::could not resolve the commit range $range, so no commit was checked"
  exit 1
fi
# Reads its input to the end. With pipefail, grep -q stops at the first match, the writer dies of SIGPIPE, and a long
# message with an attribution line near its top passed.
sees() { local n; n="$(grep -c "$@")"; }
bad=0
# A plain word list, not a here-document: bash 3.2 needs a temp file for one, and without it no commit was checked.
for sha in $shas; do
  who="$(git log -1 --format='%an <%ae>%n%cn <%ce>' "$sha")"
  msg="$(git log -1 --format='%B' "$sha")"
  if printf '%s\n' "$who" | sees -iE "$pattern"; then echo "::error::$sha has an AI author or committer"; bad=1; fi
  if printf '%s\n' "$msg" | sees -iE "^(co-authored-by|claude-session|generated-with).*($pattern)|claude\.ai/code|noreply@anthropic\.com"; then echo "::error::$sha has an AI attribution line"; bad=1; fi
done
[ "$bad" -eq 0 ] && echo "No AI attribution found."
exit "$bad"
