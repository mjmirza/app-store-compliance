#!/usr/bin/env bash
# Test suite for metadata-audit.py
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
AUDIT="python3 $HERE/metadata-audit.py"
PASS=0; FAIL=0
ok(){ PASS=$((PASS+1)); printf 'PASS  %s\n' "$1"; }
bad(){ FAIL=$((FAIL+1)); printf 'FAIL  %s\n' "$1"; }

# 1 cross-platform mention flagged
OUT="$($AUDIT --name "My App also on Android" 2>&1)"
echo "$OUT" | grep -q 'CROSS-PLATFORM-REFERENCE' && ok "flags other-platform mention" || bad "other-platform"

# 2 over-limit name flagged
OUT="$($AUDIT --name "This App Name Is Definitely Way Too Long For The Store" 2>&1)"
echo "$OUT" | grep -q 'over the 30 limit' && ok "flags name over 30 chars" || bad "name limit"

# 3 future functionality flagged
OUT="$($AUDIT --description "Coming soon, dark mode" 2>&1)"
echo "$OUT" | grep -q 'FUTURE-FUNCTIONALITY' && ok "flags future functionality" || bad "future func"

# 4 clean dir has no high or medium
T=$(mktemp -d); mkdir -p "$T/en-US"
printf 'Lumina Studio' > "$T/en-US/name.txt"
printf 'photo,editor,filters' > "$T/en-US/keywords.txt"
printf 'A focused editor with layers and presets.' > "$T/en-US/description.txt"
printf '{"privacy_policy_url":"https://lumina.app/privacy","support_url":"https://lumina.app/support"}' > "$T/m.json"
OUT="$($AUDIT "$T" 2>&1)"; RC=$?
if echo "$OUT" | grep -qE '\[(HIGH|MEDIUM)\]'; then bad "clean dir flagged high/medium"; else ok "clean dir passes"; fi
# 5 propose writes the fixes file
$AUDIT "$T" --propose >/dev/null 2>&1
[ -f "$T/.metadata-fixes.md" ] && ok "propose writes fixes file" || bad "propose file"
rm -rf "$T"

# 6 missing privacy policy flagged
OUT="$($AUDIT --name "App" 2>&1)"
echo "$OUT" | grep -q 'MISSING-PRIVACY-POLICY' && ok "flags missing privacy policy" || bad "missing pp"

# 7 empty input does not crash
OUT="$($AUDIT 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && ok "empty input exits 0" || bad "empty input rc=$RC"

# 8 subscription without terms flagged
OUT="$($AUDIT --description "Subscribe for premium, auto-renew monthly" 2>&1)"
echo "$OUT" | grep -q 'MISLEADING-PRICING\|Terms' && ok "flags subscription without terms" || bad "subscription terms"

# Google Play has its own limits and rules. Short description is 80 chars, not Apple's 170 promotional text.
LONG80="$(python3 -c 'print("x"*100)')"
OUT="$($AUDIT --platform google --title "Lumina" --short_description "$LONG80" --privacy_url https://lumina.app/p --contact_email hi@lumina.app 2>&1)"
echo "$OUT" | grep -q 'over the 80 limit' && ok "google short description is held to 80 chars" || bad "google short description is held to 80 chars"
OK70="$(python3 -c 'print("x"*70)')"
OUT="$($AUDIT --platform google --title "Lumina" --short_description "$OK70" --privacy_url https://lumina.app/p --contact_email hi@lumina.app 2>&1)"
echo "$OUT" | grep -q 'over the' && bad "a 70 char google short description passes" || ok "a 70 char google short description passes"
OUT="$($AUDIT --platform google --title "Lumina" --full_description "Get the Android app today" --privacy_url https://lumina.app/p --contact_email hi@lumina.app 2>&1)"
echo "$OUT" | grep -q 'CROSS-PLATFORM-REFERENCE' && bad "an Android listing saying Android is not an Apple violation" || ok "an Android listing saying Android is not an Apple violation"
OUT="$($AUDIT --platform google --title "Lumina" --privacy_url https://lumina.app/p 2>&1)"
echo "$OUT" | grep -q 'MISSING-CONTACT-EMAIL' && ok "google listing without a contact email is flagged" || bad "google listing without a contact email is flagged"
OUT="$($AUDIT --platform windows --name "Lumina" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && echo "$OUT" | grep -q 'apple or google' && ok "an unknown platform exits 1" || bad "an unknown platform exits 1 (rc=$RC)"

# URLs must be real http or https URLs before any network check.
OUT="$($AUDIT --name 'Real App' --privacy_url nonsense --support_url https://real.app/help --check-urls 2>&1)"
echo "$OUT" | grep -q 'INVALID-METADATA-URL' && ! echo "$OUT" | grep -q '^Clean' && ok "a privacy url that is not a url is flagged" || bad "a privacy url that is not a url is flagged"
OUT="$($AUDIT --name 'Real App' --privacy_url ftp://real.app/p --support_url https://real.app/help 2>&1)"
echo "$OUT" | grep -q 'INVALID-METADATA-URL' && ok "a non http privacy url is flagged" || bad "a non http privacy url is flagged"
OUT="$($AUDIT --name 'Real App' --privacy_url https://real.app/p 2>&1)"
echo "$OUT" | grep -q 'MISSING-SUPPORT-URL' && ok "apple listing without a support url is flagged" || bad "apple listing without a support url is flagged"

# A subscription needs a real Terms or EULA link, not the word terms.
OUT="$($AUDIT --description "Subscription. Terms apply." --privacy_url https://real.app/p --support_url https://real.app/help 2>&1)"
echo "$OUT" | grep -q 'MISLEADING-PRICING' && ok "the word terms without a link is flagged" || bad "the word terms without a link is flagged"
OUT="$($AUDIT --description "Subscription renews monthly. Terms of Use https://www.apple.com/legal/internet-services/itunes/dev/stdeula/" --privacy_url https://real.app/p --support_url https://real.app/help 2>&1)"
echo "$OUT" | grep -q 'MISLEADING-PRICING' && bad "the Apple standard EULA link satisfies the terms check" || ok "the Apple standard EULA link satisfies the terms check"
OUT="$($AUDIT --description "Subscription renews monthly. Terms https://real.app/terms" --privacy_url https://real.app/p --support_url https://real.app/help 2>&1)"
echo "$OUT" | grep -q 'MISLEADING-PRICING' && bad "an own terms link satisfies the terms check" || ok "an own terms link satisfies the terms check"
OUT="$($AUDIT --description "Monthly subscription for journaling." --terms_url https://journal.test/terms --privacy_url https://journal.test/p --support_url https://journal.test/help 2>&1)"
echo "$OUT" | grep -q 'MISLEADING-PRICING' && ok "a separate terms_url field does not replace the link in the description" || bad "a separate terms_url field does not replace the link in the description"
OUT="$($AUDIT --name Photos --description "Monthly subscription. Privacy policy https://photos.app/privacy" --privacy_url https://photos.app/privacy --support_url https://photos.app/help 2>&1)"
echo "$OUT" | grep -q 'MISLEADING-PRICING' && ok "a privacy link on a host named photos is not a Terms link" || bad "a privacy link on a host named photos is not a Terms link"
OUT="$($AUDIT --description "Monthly subscription. More at https://legal.example.app/x" --privacy_url https://real.app/p --support_url https://real.app/help 2>&1)"
echo "$OUT" | grep -q 'MISLEADING-PRICING' && ok "a legal-looking link without the word terms or EULA is still flagged" || bad "a legal-looking link without the word terms or EULA is still flagged"
OUT="$($AUDIT --description "Read our policy at https:///privacy" --privacy_url https://real.app/p --support_url https://real.app/help --check-urls 2>&1)"
echo "$OUT" | grep -q 'BOTH-UNREACHABLE-METADATA-URL' && ok "a malformed URL in the description is reported with --check-urls" || bad "a malformed URL in the description is reported with --check-urls"
OUT="$($AUDIT --description "Monthly subscription." --promotional_text "Terms of Use https://journal.test/terms" --privacy_url https://journal.test/p --support_url https://journal.test/help 2>&1)"
echo "$OUT" | grep -q 'MISLEADING-PRICING' && ok "a Terms link only in the promotional text is flagged" || bad "a Terms link only in the promotional text is flagged"
OUT="$($AUDIT --description "Monthly subscription. Terms apply. Privacy https://tos.example/privacy" --privacy_url https://real.app/p --support_url https://real.app/help 2>&1)"
echo "$OUT" | grep -q 'MISLEADING-PRICING' && ok "a privacy link on a tos host is not a Terms link" || bad "a privacy link on a tos host is not a Terms link"
for u in https://journal.test/legal/privacy https://journal.test/tostadas; do
  OUT="$($AUDIT --description "Monthly subscription. Terms apply. Privacy $u" --privacy_url https://real.app/p --support_url https://real.app/help 2>&1)"
  echo "$OUT" | grep -q 'MISLEADING-PRICING' && ok "$u is not a Terms link" || bad "$u is not a Terms link"
done
OUT="$($AUDIT --description "Monthly subscription. Terms apply. Privacy https://journal.test/privacy?next=apple.com/legal/internet-services/itunes/dev/stdeula" --privacy_url https://real.app/p --support_url https://real.app/help 2>&1)"
echo "$OUT" | grep -q 'MISLEADING-PRICING' && ok "the Apple EULA path in a query string is not a Terms link" || bad "the Apple EULA path in a query string is not a Terms link"
OUT="$($AUDIT --description "Monthly subscription. Terms of Use https://journal.test/termsofuse" --privacy_url https://real.app/p --support_url https://real.app/help 2>&1)"
! echo "$OUT" | grep -q 'MISLEADING-PRICING' && ok "a termsofuse path is a Terms link" || bad "a termsofuse path is a Terms link"

# Every locale is audited on its own, and each finding says which locale.
L="$(mktemp -d)"; mkdir -p "$L/en-US" "$L/de-DE"
printf 'Lumina Studio Photo Editor' > "$L/en-US/name.txt"
printf 'App fuer Android' > "$L/de-DE/name.txt"
printf '{"privacy_policy_url":"https://lumina.app/privacy","support_url":"https://lumina.app/support"}' > "$L/m.json"
OUT="$($AUDIT "$L" 2>&1)"
echo "$OUT" | grep 'CROSS-PLATFORM-REFERENCE' | grep -q 'de-DE' && ok "a short German name with a violation is audited and named" || bad "a short German name with a violation is audited and named"
echo "$OUT" | grep 'CROSS-PLATFORM-REFERENCE' | grep -q 'en-US' && bad "the clean English name is not blamed" || ok "the clean English name is not blamed"
rm -rf "$L"

# A fastlane android folder is audited with the Google rules even without --platform.
A="$(mktemp -d)"; mkdir -p "$A/android/en-US"
printf 'Lumina' > "$A/android/en-US/title.txt"
printf '%s' "$LONG80" > "$A/android/en-US/short_description.txt"
printf 'Get the Android app today' > "$A/android/en-US/full_description.txt"
printf '{"privacy_policy_url":"https://lumina.app/privacy","contact_email":"hi@lumina.app"}' > "$A/android/m.json"
OUT="$($AUDIT "$A" 2>&1)"
echo "$OUT" | grep -q 'over the 80 limit' && ! echo "$OUT" | grep -q 'CROSS-PLATFORM-REFERENCE' && ok "a fastlane android folder uses the Google rules" || bad "a fastlane android folder uses the Google rules"
# Pointing at metadata/android itself, or at one of its locale folders, keeps the Google rules.
OUT="$($AUDIT "$A/android" 2>&1)"
echo "$OUT" | grep -q 'over the 80 limit' && ! echo "$OUT" | grep -q 'CROSS-PLATFORM-REFERENCE' && ok "the android folder given directly uses the Google rules" || bad "the android folder given directly uses the Google rules"
OUT="$($AUDIT "$A/android/en-US" 2>&1)"
echo "$OUT" | grep -q 'over the 80 limit' && ok "an android locale folder given directly uses the Google rules" || bad "an android locale folder given directly uses the Google rules"
rm -rf "$A"

# Two files that both supply one field never hide the overlong one, and the conflict is named (origin/main kept the longest).
for pair in "name.txt title.txt" "Name.txt title.txt" "name.txt m.json"; do
  C="$(mktemp -d)"; mkdir -p "$C/en-US"; set -- $pair
  printf 'This App Name Is Definitely Way Too Long For The Store' > "$C/en-US/$1"
  if [ "$2" = "m.json" ]; then printf '{"title":"Short"}' > "$C/en-US/m.json"; else printf 'Short' > "$C/en-US/$2"; fi
  printf '{"privacy_url":"https://a.io/p","support_url":"https://a.io/s"}' > "$C/u.json"
  OUT="$($AUDIT "$C" 2>&1)"
  echo "$OUT" | grep -q 'over the 30 limit' && echo "$OUT" | grep -q 'conflicting values' && ok "conflicting name files keep the overlong value and flag the conflict. $pair" || bad "conflicting name files keep the overlong value and flag the conflict. $pair"
  rm -rf "$C"
done

echo ""
# A folder with no listing files was not audited. That is exit 1 with the file names to add, never a pass.
E="$(mktemp -d)"
OUT="$($AUDIT "$E" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && echo "$OUT" | grep -q "name.txt" && echo "$OUT" | grep -q "Nothing was audited" && ok "an empty metadata folder exits 1 and names the files to add" || bad "an empty metadata folder exits 1 and names the files to add (rc=$RC)"
OUT="$($AUDIT "$E/missing" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && echo "$OUT" | grep -q "not a directory" && ok "a missing metadata folder exits 1" || bad "a missing metadata folder exits 1 (rc=$RC)"
rm -rf "$E"

# two equal-length names, the risky one still audited
EQ="$(mktemp -d)"; mkdir -p "$EQ/en-US"
printf 'Android' > "$EQ/en-US/title.txt"; printf 'Journal' > "$EQ/en-US/name.txt"
printf 'https://journal.test/privacy' > "$EQ/en-US/privacy_url.txt"; printf 'https://journal.test/help' > "$EQ/en-US/support_url.txt"
OUT="$($AUDIT "$EQ" 2>&1)"
echo "$OUT" | grep -q 'CROSS-PLATFORM' && ok "an equal-length conflicting name is audited too" || bad "an equal-length conflicting name is audited too"
rm -rf "$EQ"

# two fields in conflict at once, the risky pairing across them is still audited
XC="$(mktemp -d)"; mkdir -p "$XC/en-US"
printf 'Notes xxxxxxxxxxxxxxxxxxxx' > "$XC/en-US/full_description.txt"
printf 'Subscribe' > "$XC/en-US/short_description.txt"
printf 'Terms https://j.test/terms' > "$XC/en-US/description.txt"
printf 'Notebooks' > "$XC/en-US/promo_text.txt"
printf 'Journal' > "$XC/en-US/name.txt"
printf 'https://j.test/privacy' > "$XC/en-US/privacy_url.txt"; printf 'https://j.test/help' > "$XC/en-US/support_url.txt"
OUT="$($AUDIT "$XC" 2>&1)"
echo "$OUT" | grep -q 'APPLE-3.1.2-MISLEADING-PRICING' && ok "a risky pairing across two conflicting fields is audited" || bad "a risky pairing across two conflicting fields is audited"
rm -rf "$XC"
# a repeated command line field wins over an older alias for the same field, as on origin/main
OUT="$($AUDIT --name Android --title Journal --name Android --privacy_url https://j.test/p --support_url https://j.test/help 2>&1)"
echo "$OUT" | grep -q 'CROSS-PLATFORM' && ok "the last --name wins over an older --title alias" || bad "the last --name wins over an older --title alias"

# a locale value overrides a conflict between two parent files, so the overridden values raise nothing
OV="$(mktemp -d)"; mkdir -p "$OV/en-US"
printf '{"privacy_url":"broken"}' > "$OV/a.json"
printf '{"privacy_url":"https://common.test/privacy"}' > "$OV/b.json"
printf '{"name":"Journal","privacy_url":"https://j.test/privacy","support_url":"https://j.test/help"}' > "$OV/en-US/metadata.json"
OUT="$($AUDIT "$OV" 2>&1)"
! echo "$OUT" | grep -q 'INVALID-METADATA-URL' && ok "a locale value overrides a parent conflict" || bad "a locale value overrides a parent conflict"
rm -rf "$OV"

# fastlane's default folder fills every locale that lacks a field, so the name and keywords are audited together
DF="$(mktemp -d)"; mkdir -p "$DF/default" "$DF/en-US"
printf 'Journal' > "$DF/default/name.txt"
printf 'https://j.test/privacy' > "$DF/default/privacy_url.txt"; printf 'https://j.test/help' > "$DF/default/support_url.txt"
printf 'journal' > "$DF/en-US/keywords.txt"
OUT="$($AUDIT "$DF" 2>&1)"
echo "$OUT" | grep -q 'KEYWORD-FORMAT' && ! echo "$OUT" | grep -q 'MISSING-PRIVACY' && ok "a locale inherits the default folder" || bad "a locale inherits the default folder"
rm -rf "$DF"
# A URL scheme is case-insensitive, so an upper case HTTPS terms link counts
UC="$(mktemp -d)"; mkdir -p "$UC/en-US"
printf 'Journal' > "$UC/en-US/name.txt"
printf 'https://j.test/privacy' > "$UC/en-US/privacy_url.txt"; printf 'https://j.test/help' > "$UC/en-US/support_url.txt"
printf 'Monthly subscription. Terms of Use. HTTPS://journal.test/terms' > "$UC/en-US/description.txt"
OUT="$($AUDIT "$UC" 2>&1)"
! echo "$OUT" | grep -q 'MISLEADING-PRICING' && ok "an upper case HTTPS terms link counts" || bad "an upper case HTTPS terms link counts"
rm -rf "$UC"
# fastlane review_information holds app review notes, it is not a locale needing its own URLs
RV="$(mktemp -d)"; mkdir -p "$RV/en-US" "$RV/review_information"
printf 'Journal' > "$RV/en-US/name.txt"
printf 'https://j.test/privacy' > "$RV/en-US/privacy_url.txt"; printf 'https://j.test/help' > "$RV/en-US/support_url.txt"
printf 'Use demo account to sign in.' > "$RV/review_information/notes.txt"
OUT="$($AUDIT "$RV" 2>&1)"
! echo "$OUT" | grep -q 'review_information' && ok "review_information is not audited as a locale" || bad "review_information is not audited as a locale"
rm -rf "$RV"
# review notes are still audited for their content, once, with the first listing
RN="$(mktemp -d)"; mkdir -p "$RN/en-US" "$RN/review_information"
printf 'Journal' > "$RN/en-US/name.txt"
printf 'https://j.test/privacy' > "$RN/en-US/privacy_url.txt"; printf 'https://j.test/help' > "$RN/en-US/support_url.txt"
printf 'TODO add a working review account.' > "$RN/review_information/notes.txt"
OUT="$($AUDIT "$RN" 2>&1)"
echo "$OUT" | grep -q 'BOTH-PLACEHOLDER' && ok "a placeholder in the review notes is still found" || bad "a placeholder in the review notes is still found"
rm -rf "$RN"
# each app's review notes are audited with that app, never overwritten by another app's notes
TA="$(mktemp -d)"
for a in app-a app-b; do mkdir -p "$TA/$a/metadata/en-US" "$TA/$a/metadata/review_information"
  printf 'Journal' > "$TA/$a/metadata/en-US/name.txt"
  printf 'https://j.test/privacy' > "$TA/$a/metadata/en-US/privacy_url.txt"; printf 'https://j.test/help' > "$TA/$a/metadata/en-US/support_url.txt"; done
printf 'TODO add a working review account.' > "$TA/app-a/metadata/review_information/notes.txt"
printf 'Sign in with the supplied account.' > "$TA/app-b/metadata/review_information/notes.txt"
OUT="$($AUDIT "$TA" 2>&1)"
echo "$OUT" | grep -q 'BOTH-PLACEHOLDER' && ok "one app's review notes never hide another app's placeholder" || bad "one app's review notes never hide another app's placeholder"
rm -rf "$TA"
# fastlane's default folder is not a listing of its own when real locales sit beside it
DF2="$(mktemp -d)"; mkdir -p "$DF2/default" "$DF2/en-US"
printf 'writing' > "$DF2/default/keywords.txt"
printf 'Journal' > "$DF2/en-US/name.txt"
printf 'https://j.test/privacy' > "$DF2/en-US/privacy_url.txt"; printf 'https://j.test/help' > "$DF2/en-US/support_url.txt"
OUT="$($AUDIT "$DF2" 2>&1)"
! echo "$OUT" | grep -q 'MISSING-PRIVACY' && ! echo "$OUT" | grep -q 'MISSING-SUPPORT' && ok "default/ is not audited as a listing beside real locales" || bad "default/ is not audited as a listing beside real locales"
rm -rf "$DF2"
# fastlane's default folder wins over a file further up, and the global review notes win over a locale's
DP="$(mktemp -d)"; mkdir -p "$DP/default" "$DP/en-US"
printf 'Journal' > "$DP/name.txt"; printf 'https://j.test/privacy' > "$DP/privacy_url.txt"; printf 'https://j.test/help' > "$DP/support_url.txt"
printf 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA' > "$DP/default/name.txt"; printf 'writing' > "$DP/en-US/keywords.txt"
OUT="$($AUDIT "$DP" 2>&1)"
echo "$OUT" | grep -q 'BOTH-METADATA-DECORATION' && ok "the default folder's overlong name is audited over a root name" || bad "the default folder's overlong name is audited over a root name"
rm -rf "$DP"
GN="$(mktemp -d)"; mkdir -p "$GN/review_information" "$GN/en-US"
printf 'TODO add a working review account.' > "$GN/review_information/notes.txt"; printf 'Sign in.' > "$GN/en-US/review_notes.txt"
printf 'Journal' > "$GN/en-US/name.txt"; printf 'https://j.test/privacy' > "$GN/en-US/privacy_url.txt"; printf 'https://j.test/help' > "$GN/en-US/support_url.txt"
OUT="$($AUDIT "$GN" 2>&1)"
echo "$OUT" | grep -q 'BOTH-PLACEHOLDER' && ok "the global review notes are audited over a locale's notes" || bad "the global review notes are audited over a locale's notes"
rm -rf "$GN"

# Full directory audits require listing content; field-only audits remain partial.
REQ="$(mktemp -d)"; mkdir -p "$REQ/en-US"
printf '{"privacy_url":"https://j.test/privacy","support_url":"https://j.test/help"}' > "$REQ/en-US/listing.json"
OUT="$($AUDIT "$REQ" 2>&1)"
echo "$OUT" | grep -q 'BOTH-MISSING-REQUIRED-METADATA  (name, en-US)' && echo "$OUT" | grep -q 'BOTH-MISSING-REQUIRED-METADATA  (description, en-US)' && ! echo "$OUT" | grep -q '^Clean' && ok "URL-only directory reports missing name and description" || bad "URL-only directory reports missing name and description"
# An empty locale must not vanish into parent URLs; every submitted locale is checked.
mkdir -p "$REQ/fr-FR"
printf '   \n' > "$REQ/fr-FR/name.txt"; printf '\n' > "$REQ/fr-FR/description.txt"
printf '{"privacy_url":"https://j.test/privacy","support_url":"https://j.test/help"}' > "$REQ/shared.json"
OUT="$($AUDIT "$REQ" 2>&1)"
echo "$OUT" | grep -q 'BOTH-MISSING-REQUIRED-METADATA  (name, fr-FR)' && echo "$OUT" | grep -q 'BOTH-MISSING-REQUIRED-METADATA  (description, fr-FR)' && ok "empty locale fields remain a named incomplete listing" || bad "empty locale fields remain a named incomplete listing"
printf 'Journal' > "$REQ/en-US/name.txt"
printf 'Capture daily thoughts and organize them by date.' > "$REQ/en-US/description.txt"
OUT="$($AUDIT "$REQ" 2>&1)"
echo "$OUT" | grep 'BOTH-MISSING-REQUIRED-METADATA' | grep -q 'en-US' && bad "a complete locale is not blamed for another locale's missing fields" || ok "a complete locale is not blamed for another locale's missing fields"
rm -rf "$REQ"

GREQ="$(mktemp -d)"; mkdir -p "$GREQ/en-US"
printf '{"privacy_url":"https://j.test/privacy","contact_email":"hi@j.test"}' > "$GREQ/en-US/listing.json"
OUT="$($AUDIT "$GREQ" --platform google 2>&1)"
if echo "$OUT" | grep -q 'BOTH-MISSING-REQUIRED-METADATA  (name, en-US)' && echo "$OUT" | grep -q 'BOTH-MISSING-REQUIRED-METADATA  (short_description, en-US)' && echo "$OUT" | grep -q 'BOTH-MISSING-REQUIRED-METADATA  (description, en-US)'; then ok "Google directory requires name, short description and full description"; else bad "Google directory requires name, short description and full description"; fi
printf 'Journal' > "$GREQ/en-US/title.txt"
printf 'Capture your day.' > "$GREQ/en-US/short_description.txt"
printf 'Capture daily thoughts and organize them by date.' > "$GREQ/en-US/full_description.txt"
OUT="$($AUDIT "$GREQ" --platform google 2>&1)"
echo "$OUT" | grep -q '^Clean' && ! echo "$OUT" | grep -q 'MISSING-REQUIRED-METADATA' && ok "complete Google directory uses field aliases and passes static checks" || bad "complete Google directory uses field aliases and passes static checks"
rm -rf "$GREQ"

OUT="$($AUDIT --name Journal --privacy_url https://j.test/privacy --support_url https://j.test/help 2>&1)"
echo "$OUT" | grep -q 'Partial field audit' && ! echo "$OUT" | grep -q 'MISSING-REQUIRED-METADATA\|^Clean' && ok "explicit fields remain a partial audit without new listing requirements" || bad "explicit fields remain a partial audit without new listing requirements"

# Guideline 2.1 review notes. Six sections are expected for a first submission.
RN="$(mktemp -d)"; mkdir -p "$RN/ja" "$RN/review_information"
printf 'Journal' > "$RN/ja/name.txt"
printf 'Capture daily thoughts and organize them by date.' > "$RN/ja/description.txt"
FULL_NOTES='1. SCREEN RECORDING
Demo video URL: https://example.test/demo
2. APP PURPOSE
Problem it solves: keeping notes offline.
3. ACCESS INSTRUCTIONS AND TEST CREDENTIALS
No sign-in is required. Open the app and tap Samples.
4. EXTERNAL SERVICES
None. All processing stays on the device.
5. REGIONAL DIFFERENCES
This app works the same in every region.
6. REGULATED INDUSTRY DOCUMENTATION
Not applicable.'
printf '%s' "$FULL_NOTES" > "$RN/review_information/notes.txt"
OUT="$($AUDIT "$RN" 2>&1)"
echo "$OUT" | grep -q 'REVIEW-NOTES-INCOMPLETE' && bad "complete review notes pass" || ok "complete review notes pass"
printf 'No sign-in is needed.' > "$RN/review_information/notes.txt"
OUT="$($AUDIT "$RN" 2>&1)"
echo "$OUT" | grep -q 'REVIEW-NOTES-INCOMPLETE' && echo "$OUT" | grep -q 'screen recording' && echo "$OUT" | grep -q 'regional differences' && ok "incomplete review notes name the missing sections" || bad "incomplete review notes name the missing sections"
printf '%s' '1. 画面録画: https://example.test/demo
2. アプリの目的: 端末内でPDFを読む
3. ログイン手順: ログイン不要。サンプルを開く
4. 外部サービス: なし
5. 地域差: すべての地域で同じ
6. 規制分野: 該当なし' > "$RN/review_information/notes.txt"
OUT="$($AUDIT "$RN" 2>&1)"
echo "$OUT" | grep -q 'REVIEW-NOTES-INCOMPLETE' && bad "Japanese review notes covering all six sections pass" || ok "Japanese review notes covering all six sections pass"
rm "$RN/review_information/notes.txt"
OUT="$($AUDIT "$RN" 2>&1)"
echo "$OUT" | grep -q 'REVIEW-NOTES-INCOMPLETE' && bad "missing review notes are not flagged unless required" || ok "missing review notes are not flagged unless required"
OUT="$($AUDIT "$RN" --require-review-notes 2>&1)"
[ "$(echo "$OUT" | grep -c 'REVIEW-NOTES-INCOMPLETE')" -eq 1 ] && ok "missing review notes are flagged once when required" || bad "missing review notes are flagged once when required"
printf '%s' "$FULL_NOTES" > "$RN/review_information/notes.txt"
OUT="$($AUDIT "$RN" --require-review-notes 2>&1)"
echo "$OUT" | grep -q 'REVIEW-NOTES-INCOMPLETE' && bad "required review notes that are complete pass" || ok "required review notes that are complete pass"
OUT="$($AUDIT "$RN" --platform google --require-review-notes 2>&1)"
echo "$OUT" | grep -q 'REVIEW-NOTES-INCOMPLETE' && bad "review notes are an Apple only rule" || ok "review notes are an Apple only rule"
rm -rf "$RN"

# Counts in a listing or a screenshot manuscript are listed as claims to check against the source (never a verdict)
CL="$(mktemp -d)"; mkdir -p "$CL/en-US"
printf 'Lumina Studio' > "$CL/en-US/name.txt"
printf 'photo,editor' > "$CL/en-US/keywords.txt"
printf 'Over 100+ templates, 5 languages, 100%% on device. Year 2026.' > "$CL/en-US/description.txt"
printf '{"privacy_policy_url":"https://lumina.app/privacy","support_url":"https://lumina.app/support"}' > "$CL/m.json"
printf 'サンプル１０２本入り\n全角の数字も読む\n' > "$CL/screens.txt"
OUT="$($AUDIT "$CL" --claims-from "$CL/screens.txt" 2>&1)"; RC=$?
echo "$OUT" | grep -q 'LISTING-COUNT-CLAIM  (description' && echo "$OUT" | grep -q '100+ templates' && echo "$OUT" | grep -q '5 languages' && ok "listing counts are listed as claims to check" || bad "listing counts are listed as claims to check"
echo "$OUT" | grep -q '102本' && echo "$OUT" | grep -q 'LISTING-COUNT-CLAIM  (screens.txt' && ok "a screenshot manuscript's counts are listed, full-width digits included" || bad "a screenshot manuscript's counts are listed, full-width digits included"
echo "$OUT" | grep -qE '(100%|2026)[^0-9]*(;|$)' && bad "percentages and years are not counted as claims" || ok "percentages and years are not counted as claims"
[ "$RC" -eq 0 ] && echo "$OUT" | grep -q 'low=' && ok "count claims never change the exit code" || bad "count claims never change the exit code (rc=$RC)"
OUT="$($AUDIT "$CL" 2>&1)"
echo "$OUT" | grep -q 'screens.txt' && bad "a manuscript is read only when named" || ok "a manuscript is read only when named"
rm -rf "$CL"

# Japanese listing words are read after NFKC, so full-width letters and digits count (data/listing-vocabulary.json)
URLS="--privacy_url https://lumina.app/privacy --support_url https://lumina.app/support"
OUT="$($AUDIT --name "ＮＯ．１家計簿　完全無料" $URLS 2>&1)"
echo "$OUT" | grep -q 'ranking or price claim (no.1)' && echo "$OUT" | grep -q 'ranking or price claim (無料)' && ok "a full-width No.1 and 無料 in the name are ranking and price claims" || bad "a full-width No.1 and 無料 in the name are ranking and price claims"
OUT="$($AUDIT --subtitle "ランキング1位の家計簿" $URLS 2>&1)"
echo "$OUT" | grep -q 'ranking or price claim (1位)' && ok "ランキング1位 in the subtitle is a ranking claim" || bad "ランキング1位 in the subtitle is a ranking claim"
OUT="$($AUDIT --description "月額500円の自動更新で使えます。家計グラフは近日公開予定です。" $URLS 2>&1)"
echo "$OUT" | grep -q 'MISLEADING-PRICING' && echo "$OUT" | grep -q 'future functionality (近日公開)' && ok "月額の自動更新 needs a terms link and 近日公開予定 is a future promise" || bad "月額の自動更新 needs a terms link and 近日公開予定 is a future promise"
OUT="$($AUDIT --description "月額500円の自動更新です。利用規約 https://lumina.app/terms" $URLS 2>&1)"
echo "$OUT" | grep -q 'MISLEADING-PRICING' && bad "a Japanese subscription with 利用規約 and a terms link passes" || ok "a Japanese subscription with 利用規約 and a terms link passes"
OUT="$($AUDIT --name "ＬＵＭＩＮＡ ＰＨＯＴＯ" $URLS 2>&1)"
echo "$OUT" | grep -q 'ALL CAPS' && ok "full-width ALL CAPS words are flagged" || bad "full-width ALL CAPS words are flagged"
# ordinary Japanese that only looks like the words stays clean
JA="$(mktemp -d)"; mkdir -p "$JA/ja"
printf '家計の予定帳' > "$JA/ja/name.txt"
printf '予定を管理するカレンダー' > "$JA/ja/subtitle.txt"
printf '家計簿,予定,支出' > "$JA/ja/keywords.txt"
printf '今後の予定を一覧で表示します。毎月の支出を記録し、配信予定の番組もメモできます。Display store hours.' > "$JA/ja/description.txt"
printf '{"privacy_url":"https://lumina.app/privacy","support_url":"https://lumina.app/support"}' > "$JA/m.json"
OUT="$($AUDIT "$JA" 2>&1)"; RC=$?
echo "$OUT" | grep -qE '\[(HIGH|MEDIUM)\]' && { bad "予定, 今後の予定, 毎月 and display store hours are not flagged"; echo "$OUT" | grep -E '\[(HIGH|MEDIUM)\]' -A1 | head -6; } || ok "予定, 今後の予定, 毎月 and display store hours are not flagged"
[ "$RC" -eq 0 ] && ok "a clean Japanese listing exits 0" || bad "a clean Japanese listing exits 0 (rc=$RC)"
# other platforms: a word boundary, and review notes may name Android for the reviewer
OUT="$($AUDIT --description "Display store hours" --review_notes "The Android version is separate" $URLS 2>&1)"
echo "$OUT" | grep -q 'CROSS-PLATFORM-REFERENCE' && bad "display store hours and review notes are not other-platform mentions" || ok "display store hours and review notes are not other-platform mentions"
OUT="$($AUDIT --description "Google Playでも配信中" $URLS 2>&1)"
echo "$OUT" | grep -q 'another platform (google play)' && ok "Google Play in a Japanese sentence is still flagged" || bad "Google Play in a Japanese sentence is still flagged"
rm -rf "$JA"

# A BOM and decomposed (NFD) text are not counted as extra characters
BN="$(mktemp -d)"; mkdir -p "$BN/ja"
python3 - "$BN/ja" <<'PY'
import sys, unicodedata
d = sys.argv[1]
open(f"{d}/name.txt", "w", encoding="utf-8-sig").write("ガ" * 30)
open(f"{d}/subtitle.txt", "w", encoding="utf-8").write(unicodedata.normalize("NFD", "パ" * 30))
open(f"{d}/description.txt", "w", encoding="utf-8").write("家計簿")
open(f"{d}/m.json", "w", encoding="utf-8-sig").write('{"privacy_url":"https://lumina.app/privacy","support_url":"https://lumina.app/support"}')
PY
OUT="$($AUDIT "$BN" 2>&1)"
echo "$OUT" | grep -q 'over the 30 limit' && bad "a BOM and NFD text keep a 30 character name and subtitle under the limit" || ok "a BOM and NFD text keep a 30 character name and subtitle under the limit"
echo "$OUT" | grep -q 'MISSING-PRIVACY-POLICY' && bad "a JSON file with a BOM is still read" || ok "a JSON file with a BOM is still read"
rm -rf "$BN"

# Apple counts keywords in bytes: 40 Japanese characters are 120 bytes in UTF-8
OUT="$($AUDIT --keywords "$(python3 -c 'print("家"*40)')" $URLS 2>&1)"
echo "$OUT" | grep -q 'keywords is 120 bytes in UTF-8, over the 100 byte limit' && ok "Japanese keywords are counted in bytes" || bad "Japanese keywords are counted in bytes"
OUT="$($AUDIT --keywords "$(python3 -c 'print("a"*100)')" $URLS 2>&1)"
echo "$OUT" | grep -q 'over the 100' && bad "100 ASCII keyword bytes pass" || ok "100 ASCII keyword bytes pass"

# An app folder is not a listing: package.json and node_modules are never read
RN="$(mktemp -d)"; mkdir -p "$RN/node_modules/pkg" "$RN/src"
printf '{"name":"lumina-app","version":"1.0.0","description":"The #1 app, coming soon on Android","main":"index.js","dependencies":{}}' > "$RN/package.json"
printf '{"name":"pkg","description":"x"}' > "$RN/node_modules/pkg/listing.json"
printf 'Coming soon' > "$RN/node_modules/pkg/description.txt"
printf '{"expo":{"name":"Lumina","slug":"lumina"}}' > "$RN/app.json"
printf 'export default 1\n' > "$RN/src/App.tsx"
OUT="$($AUDIT "$RN" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && echo "$OUT" | grep -q "Nothing was audited" && ok "an RN app folder with package.json and node_modules is not audited as a listing" || bad "an RN app folder with package.json and node_modules is not audited as a listing (rc=$RC)"
# asc metadata pull writes camelCase JSON, which is still a listing
mkdir -p "$RN/metadata/version/1.0" "$RN/metadata/app-info"
printf '{"name":"Lumina","subtitle":"Photo editor","privacyPolicyUrl":"https://lumina.app/privacy","privacyChoicesUrl":""}' > "$RN/metadata/app-info/en-US.json"
printf '{"description":"Edit photos.","keywords":"photo","marketingUrl":"","promotionalText":"Coming soon: video","supportUrl":"https://lumina.app/support","whatsNew":"Fixes"}' > "$RN/metadata/version/1.0/en-US.json"
OUT="$($AUDIT "$RN/metadata" 2>&1)"
echo "$OUT" | grep -q 'promotional_text promises future functionality' && echo "$OUT" | grep -q 'Fields audited. description, keywords, marketing_url, promotional_text, release_notes, support_url' && ok "asc's camelCase JSON keys are read as listing fields" || bad "asc's camelCase JSON keys are read as listing fields"
rm -rf "$RN"

# A high finding is a non-zero exit without --release-check; a clean listing is 0
OUT="$($AUDIT --name "Lumina" $URLS 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && ok "a listing with no high finding exits 0" || bad "a listing with no high finding exits 0 (rc=$RC)"
OUT="$($AUDIT --name "My App also on Android" $URLS 2>&1)"; RC=$?
[ "$RC" -eq 2 ] && ok "a high finding exits 2 without --release-check" || bad "a high finding exits 2 without --release-check (rc=$RC)"
OUT="$($AUDIT --description "Coming soon, dark mode" $URLS 2>&1)"; RC=$?
[ "$RC" -eq 0 ] && ok "a medium finding alone exits 0" || bad "a medium finding alone exits 0 (rc=$RC)"

# Text copied between languages is listed on the later locale, never between locales of one language
T=$(mktemp -d); mkdir -p "$T/en-US" "$T/en-GB" "$T/ja" "$T/de-DE"
for L in en-US en-GB ja de-DE; do printf 'Lumina' > "$T/$L/name.txt"; done
printf 'A focused editor with layers.' > "$T/en-US/description.txt"
printf 'A focused editor with layers.' > "$T/en-GB/description.txt"
printf 'A focused editor with layers.' > "$T/ja/description.txt"
printf 'Ein Editor mit Ebenen.' > "$T/de-DE/description.txt"
printf '2.0' > "$T/en-US/release_notes.txt"; printf '2.0' > "$T/ja/release_notes.txt"
printf '{"privacy_policy_url":"https://lumina.app/privacy","support_url":"https://lumina.app/support"}' > "$T/m.json"
OUT="$($AUDIT "$T" 2>&1)"; RC=$?
N="$(echo "$OUT" | grep -c 'BOTH-LISTING-UNTRANSLATED')"
[ "$N" -eq 1 ] && echo "$OUT" | grep -q 'BOTH-LISTING-UNTRANSLATED  (description, ja)' \
  && ok "an untranslated description is listed once, on ja" || bad "an untranslated description is listed once, on ja (n=$N)"
echo "$OUT" | grep -q 'same text as in en-GB, en-US' && ok "the untranslated finding names the other locales" \
  || bad "the untranslated finding names the other locales"
[ "$RC" -eq 0 ] && ok "an untranslated field does not change the exit code" || bad "an untranslated field does not change the exit code (rc=$RC)"
OUT="$($AUDIT --description "A focused editor with layers." $URLS 2>&1)"
echo "$OUT" | grep -q 'UNTRANSLATED' && bad "a command line audit compares no languages" || ok "a command line audit compares no languages"
rm -rf "$T"

# Without the word list the audit stops, never a silent pass
VB="$(mktemp -d)"; mkdir -p "$VB/scripts" "$VB/data"; cp "$HERE/metadata-audit.py" "$VB/scripts/"
OUT="$(python3 "$VB/scripts/metadata-audit.py" --name "Lumina" $URLS 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && echo "$OUT" | grep -q "NOT CHECKED" && ok "a missing word list stops the audit with NOT CHECKED" || bad "a missing word list stops the audit with NOT CHECKED (rc=$RC)"
printf '{"groups":{}}' > "$VB/data/listing-vocabulary.json"
OUT="$(python3 "$VB/scripts/metadata-audit.py" --name "Lumina" $URLS 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && echo "$OUT" | grep -q "no word list for 'ranking'" && ok "an empty word list stops the audit" || bad "an empty word list stops the audit (rc=$RC)"
rm -rf "$VB"

echo "metadata-audit-test: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
