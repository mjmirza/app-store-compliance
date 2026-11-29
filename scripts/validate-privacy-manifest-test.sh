#!/usr/bin/env bash
# Test suite for validate-privacy-manifest.py
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
V="python3 $HERE/validate-privacy-manifest.py"
PASS=0; FAIL=0
ok(){ PASS=$((PASS+1)); printf 'PASS  %s\n' "$1"; }
bad(){ FAIL=$((FAIL+1)); printf 'FAIL  %s\n' "$1"; }
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT

write_manifest() {  # file tracking domains_xml types_xml
  cat > "$1" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>NSPrivacyTracking</key><$2/>
<key>NSPrivacyTrackingDomains</key>$3
<key>NSPrivacyCollectedDataTypes</key>$4
</dict></plist>
PLIST
}

TYPE_OK='<array><dict>
<key>NSPrivacyCollectedDataType</key><string>NSPrivacyCollectedDataTypeDeviceID</string>
<key>NSPrivacyCollectedDataTypeLinked</key><false/>
<key>NSPrivacyCollectedDataTypeTracking</key><true/>
<key>NSPrivacyCollectedDataTypePurposes</key><array><string>NSPrivacyCollectedDataTypePurposeDeveloperAdvertising</string></array>
</dict></array>'
DOMAINS='<array><string>att.attr.appsflyersdk.com</string></array>'

# 1 tracking true with no domains is the ITMS-91064 rejection
write_manifest "$T/a.xcprivacy" true '<array/>' "$TYPE_OK"
OUT="$($V "$T/a.xcprivacy" 2>&1)"
grep -q 'APPLE-ITMS-91064-TRACKING-NO-DOMAINS' <<<"$OUT" && ok "flags tracking true with empty domains" || bad "tracking/no-domains"

# 2 domains without tracking true is the converse
write_manifest "$T/b.xcprivacy" false "$DOMAINS" '<array/>'
OUT="$($V "$T/b.xcprivacy" 2>&1)"
grep -q 'APPLE-ITMS-91064-DOMAINS-NO-TRACKING' <<<"$OUT" && ok "flags domains with tracking false" || bad "domains/no-tracking"

# 3 a consistent manifest passes
write_manifest "$T/c.xcprivacy" true "$DOMAINS" "$TYPE_OK"
$V "$T/c.xcprivacy" >/dev/null 2>&1
[ $? -eq 0 ] && ok "consistent manifest passes" || bad "consistent manifest"

# 4 tracking false with no domains is valid, not a finding
write_manifest "$T/d.xcprivacy" false '<array/>' '<array/>'
$V "$T/d.xcprivacy" >/dev/null 2>&1
[ $? -eq 0 ] && ok "no tracking, no domains passes" || bad "no-tracking baseline"

# 5 a type used for tracking while the manifest says otherwise
write_manifest "$T/e.xcprivacy" false '<array/>' "$TYPE_OK"
OUT="$($V "$T/e.xcprivacy" 2>&1)"
grep -q 'APPLE-MANIFEST-TRACKING-CONTRADICTION' <<<"$OUT" && ok "flags per-type tracking contradiction" || bad "type contradiction"

# 6 unknown purpose constant
write_manifest "$T/f.xcprivacy" true "$DOMAINS" "${TYPE_OK/NSPrivacyCollectedDataTypePurposeDeveloperAdvertising/NSPrivacyCollectedDataTypePurposeMarketing}"
OUT="$($V "$T/f.xcprivacy" 2>&1)"
grep -q 'APPLE-MANIFEST-BAD-PURPOSE' <<<"$OUT" && ok "flags unknown purpose" || bad "bad purpose"

# 7 unreadable manifest exits 2 rather than passing silently
printf 'not a plist' > "$T/g.xcprivacy"
$V "$T/g.xcprivacy" >/dev/null 2>&1
[ $? -eq 2 ] && ok "unreadable manifest exits 2" || bad "unreadable exit code"

# 8 a plist whose root is an array is not a manifest, and must be a finding rather than a crash into a silent pass
printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><array><string>x</string></array></plist>' > "$T/h.xcprivacy"
OUT="$($V "$T/h.xcprivacy" 2>&1)"; RC=$?
grep -q 'APPLE-MANIFEST-UNREADABLE' <<<"$OUT" && [ $RC -eq 2 ] && ok "root array is unreadable, exit 2" || bad "root array (rc=$RC)"

# 9 an empty NSPrivacyAccessedAPITypes array is invalid per TN3181
printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>NSPrivacyAccessedAPITypes</key><array/></dict></plist>' > "$T/i.xcprivacy"
OUT="$($V "$T/i.xcprivacy" 2>&1)"
grep -q 'critical.APPLE-MANIFEST-API-TYPES-EMPTY' <<<"$OUT" && ok "empty accessed API array is critical" || bad "empty accessed API array"

# 10 an accessed API with an empty reasons array is invalid per TN3181, and blocks
printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>NSPrivacyAccessedAPITypes</key><array><dict><key>NSPrivacyAccessedAPIType</key><string>NSPrivacyAccessedAPICategoryUserDefaults</string><key>NSPrivacyAccessedAPITypeReasons</key><array/></dict></array></dict></plist>' > "$T/j.xcprivacy"
OUT="$($V "$T/j.xcprivacy" 2>&1)"
grep -q 'critical.APPLE-MANIFEST-API-NO-REASON' <<<"$OUT" && ok "empty reason array is critical" || bad "empty reason array"

# 11 a collected type with the wrong value type is reported, never a crash
printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>NSPrivacyCollectedDataTypes</key><string>oops</string></dict></plist>' > "$T/k.xcprivacy"
OUT="$($V "$T/k.xcprivacy" 2>&1)"; RC=$?
grep -q 'APPLE-MANIFEST-BAD-VALUE' <<<"$OUT" && [ $RC -eq 1 ] && ok "wrong value type is a finding" || bad "wrong value type (rc=$RC)"

# 12 a NSPrivacyTracking that is not a Boolean is invalid per TN3181
printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>NSPrivacyTracking</key><string>yes</string></dict></plist>' > "$T/l.xcprivacy"
OUT="$($V "$T/l.xcprivacy" 2>&1)"
grep -q 'critical.APPLE-MANIFEST-BAD-VALUE' <<<"$OUT" && ok "non-boolean tracking is critical" || bad "non-boolean tracking"

# A non-string purpose is a shape finding, not an unreadable manifest; other findings survive.
TYPES_BAD=${TYPE_OK/<string>NSPrivacyCollectedDataTypePurposeDeveloperAdvertising<\/string>/<dict\/><array\/><string>UnknownPurpose<\/string>}
write_manifest "$T/m.xcprivacy" true '<array/>' "$TYPES_BAD"
OUT="$($V "$T/m.xcprivacy" 2>&1)"; RC=$?
if [ "$RC" -eq 1 ] && [ "$(echo "$OUT" | grep -c 'APPLE-MANIFEST-BAD-VALUE.*contains a non-string value')" -eq 2 ] \
    && grep -q 'APPLE-MANIFEST-BAD-PURPOSE.*UnknownPurpose' <<<"$OUT" \
    && grep -q 'APPLE-ITMS-91064-TRACKING-NO-DOMAINS' <<<"$OUT" \
    && ! grep -q 'APPLE-MANIFEST-UNREADABLE' <<<"$OUT"; then
  ok "reports non-string purposes without dropping other findings"
else
  bad "reports non-string purposes without dropping other findings (rc=$RC)"
  echo "$OUT"
fi

# 14 blank domain string with tracking true must fail both value check and ITMS-91064
write_manifest "$T/n.xcprivacy" true '<array><string>   </string></array>' '<array/>'
OUT="$($V "$T/n.xcprivacy" 2>&1)"; RC=$?
if [ "$RC" -eq 1 ] && grep -q $'^critical\tAPPLE-MANIFEST-BAD-VALUE' <<<"$OUT" \
    && grep -q 'APPLE-ITMS-91064-TRACKING-NO-DOMAINS' <<<"$OUT"; then
  ok "blank tracking domain flags bad value and tracking/no-domains"
else
  bad "blank tracking domain"
fi

# 15 accessed API with blank or non-string reason must fail both value check and no-reason
printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>NSPrivacyAccessedAPITypes</key><array><dict><key>NSPrivacyAccessedAPIType</key><string>NSPrivacyAccessedAPICategoryUserDefaults</string><key>NSPrivacyAccessedAPITypeReasons</key><array><string>   </string><integer>1</integer></array></dict></array></dict></plist>' > "$T/o.xcprivacy"
OUT="$($V "$T/o.xcprivacy" 2>&1)"; RC=$?
if [ "$RC" -eq 1 ] && grep -q $'^critical\tAPPLE-MANIFEST-BAD-VALUE' <<<"$OUT" \
    && grep -q 'APPLE-MANIFEST-API-NO-REASON' <<<"$OUT"; then
  ok "blank or non-string accessed API reason flags bad value and no-reason"
else
  bad "blank or non-string accessed API reason"
fi

# 16 string "false" for NSPrivacyCollectedDataTypeTracking flags bad value without false tracking contradiction
TYPES_STR_BOOL='<array><dict>
<key>NSPrivacyCollectedDataType</key><string>NSPrivacyCollectedDataTypeDeviceID</string>
<key>NSPrivacyCollectedDataTypeLinked</key><false/>
<key>NSPrivacyCollectedDataTypeTracking</key><string>false</string>
<key>NSPrivacyCollectedDataTypePurposes</key><array><string>NSPrivacyCollectedDataTypePurposeAppFunctionality</string></array>
</dict></array>'
write_manifest "$T/p.xcprivacy" false '<array/>' "$TYPES_STR_BOOL"
OUT="$($V "$T/p.xcprivacy" 2>&1)"; RC=$?
if [ "$RC" -eq 1 ] && grep -q $'^critical\tAPPLE-MANIFEST-BAD-VALUE' <<<"$OUT" \
    && ! grep -q 'APPLE-MANIFEST-TRACKING-CONTRADICTION' <<<"$OUT"; then
  ok "non-boolean collected-type tracking flags bad value without false contradiction"
else
  bad "non-boolean collected-type tracking"
fi

# 17 empty NSPrivacyCollectedDataType string flags bad value
TYPES_EMPTY_DTYPE='<array><dict>
<key>NSPrivacyCollectedDataType</key><string>  </string>
<key>NSPrivacyCollectedDataTypeLinked</key><false/>
<key>NSPrivacyCollectedDataTypeTracking</key><false/>
<key>NSPrivacyCollectedDataTypePurposes</key><array><string>NSPrivacyCollectedDataTypePurposeAppFunctionality</string></array>
</dict></array>'
write_manifest "$T/q.xcprivacy" false '<array/>' "$TYPES_EMPTY_DTYPE"
OUT="$($V "$T/q.xcprivacy" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q $'^critical\tAPPLE-MANIFEST-BAD-VALUE\t.*NSPrivacyCollectedDataType must be a non-empty string' <<<"$OUT" \
  && ok "blank collected data type flags bad value" || bad "blank collected data type"

# 18 a string "false" for NSPrivacyCollectedDataTypeLinked is a critical bad value
TYPES_STR_LINKED='<array><dict>
<key>NSPrivacyCollectedDataType</key><string>NSPrivacyCollectedDataTypeDeviceID</string>
<key>NSPrivacyCollectedDataTypeLinked</key><string>false</string>
<key>NSPrivacyCollectedDataTypeTracking</key><false/>
<key>NSPrivacyCollectedDataTypePurposes</key><array><string>NSPrivacyCollectedDataTypePurposeAppFunctionality</string></array>
</dict></array>'
write_manifest "$T/r.xcprivacy" false '<array/>' "$TYPES_STR_LINKED"
OUT="$($V "$T/r.xcprivacy" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q $'^critical\tAPPLE-MANIFEST-BAD-VALUE\t.*NSPrivacyCollectedDataTypeLinked must be a Boolean' <<<"$OUT" \
  && ok "non-boolean collected-type linked flags a critical bad value" || bad "non-boolean collected-type linked"

# 19 a blank domain beside a valid one is a critical bad value, and the valid domain still counts
write_manifest "$T/s.xcprivacy" true '<array><string>att.attr.appsflyersdk.com</string><string>   </string></array>' '<array/>'
OUT="$($V "$T/s.xcprivacy" 2>&1)"; RC=$?
if [ "$RC" -eq 1 ] && grep -q $'^critical\tAPPLE-MANIFEST-BAD-VALUE\t.*NSPrivacyTrackingDomains' <<<"$OUT" \
    && ! grep -q 'APPLE-ITMS-91064-TRACKING-NO-DOMAINS' <<<"$OUT"; then
  ok "a blank domain beside a valid one flags a critical bad value only"
else
  bad "a blank domain beside a valid one"
fi

# 20 a blank reason beside a valid one is a critical bad value, and the valid reason still counts
printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>NSPrivacyAccessedAPITypes</key><array><dict><key>NSPrivacyAccessedAPIType</key><string>NSPrivacyAccessedAPICategoryUserDefaults</string><key>NSPrivacyAccessedAPITypeReasons</key><array><string>CA92.1</string><string>   </string></array></dict></array></dict></plist>' > "$T/t.xcprivacy"
OUT="$($V "$T/t.xcprivacy" 2>&1)"; RC=$?
if [ "$RC" -eq 1 ] && grep -q $'^critical\tAPPLE-MANIFEST-BAD-VALUE\t.*NSPrivacyAccessedAPITypeReasons' <<<"$OUT" \
    && ! grep -q 'APPLE-MANIFEST-API-NO-REASON' <<<"$OUT"; then
  ok "a blank reason beside a valid one flags a critical bad value only"
else
  bad "a blank reason beside a valid one"
fi

# 21 an integer for NSPrivacyCollectedDataTypeLinked is a critical bad value, a Boolean is required
write_manifest "$T/i21.xcprivacy" false '<array/>' '<array><dict>
<key>NSPrivacyCollectedDataType</key><string>NSPrivacyCollectedDataTypeDeviceID</string>
<key>NSPrivacyCollectedDataTypeLinked</key><integer>0</integer>
<key>NSPrivacyCollectedDataTypeTracking</key><false/>
<key>NSPrivacyCollectedDataTypePurposes</key><array><string>NSPrivacyCollectedDataTypePurposeAppFunctionality</string></array>
</dict></array>'
OUT="$($V "$T/i21.xcprivacy" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q $'^critical\tAPPLE-MANIFEST-BAD-VALUE\t.*NSPrivacyCollectedDataTypeLinked must be a Boolean' <<<"$OUT" \
  && ok "an integer collected-type linked flag is a critical bad value" || bad "an integer collected-type linked flag"

# 22 an integer for NSPrivacyCollectedDataTypeTracking is a critical bad value, a Boolean is required
write_manifest "$T/i22.xcprivacy" false '<array/>' '<array><dict>
<key>NSPrivacyCollectedDataType</key><string>NSPrivacyCollectedDataTypeDeviceID</string>
<key>NSPrivacyCollectedDataTypeLinked</key><false/>
<key>NSPrivacyCollectedDataTypeTracking</key><integer>1</integer>
<key>NSPrivacyCollectedDataTypePurposes</key><array><string>NSPrivacyCollectedDataTypePurposeAppFunctionality</string></array>
</dict></array>'
OUT="$($V "$T/i22.xcprivacy" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q $'^critical\tAPPLE-MANIFEST-BAD-VALUE\t.*NSPrivacyCollectedDataTypeTracking must be a Boolean' <<<"$OUT" \
  && ok "an integer collected-type tracking flag is a critical bad value" || bad "an integer collected-type tracking flag"

# 23 a number for NSPrivacyCollectedDataType is a critical bad value
write_manifest "$T/i23.xcprivacy" false '<array/>' '<array><dict>
<key>NSPrivacyCollectedDataType</key><integer>42</integer>
<key>NSPrivacyCollectedDataTypeLinked</key><false/>
<key>NSPrivacyCollectedDataTypeTracking</key><false/>
<key>NSPrivacyCollectedDataTypePurposes</key><array><string>NSPrivacyCollectedDataTypePurposeAppFunctionality</string></array>
</dict></array>'
OUT="$($V "$T/i23.xcprivacy" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q $'^critical\tAPPLE-MANIFEST-BAD-VALUE\t.*NSPrivacyCollectedDataType must be a non-empty string' <<<"$OUT" \
  && ok "a numeric collected data type is a critical bad value" || bad "a numeric collected data type"

# 24 a non-string tracking domain beside a valid one is a critical bad value, even with tracking off
write_manifest "$T/i24.xcprivacy" false '<array><string>att.attr.appsflyersdk.com</string><false/></array>' '<array/>'
OUT="$($V "$T/i24.xcprivacy" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q $'^critical\tAPPLE-MANIFEST-BAD-VALUE\t.*NSPrivacyTrackingDomains' <<<"$OUT" \
  && ok "a non-string tracking domain beside a valid one is a critical bad value" || bad "a non-string tracking domain beside a valid one"

# 25 a non-string reason beside a valid one is a critical bad value, and the valid reason still counts
printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>NSPrivacyAccessedAPITypes</key><array><dict><key>NSPrivacyAccessedAPIType</key><string>NSPrivacyAccessedAPICategoryUserDefaults</string><key>NSPrivacyAccessedAPITypeReasons</key><array><string>CA92.1</string><integer>1</integer></array></dict></array></dict></plist>' > "$T/i25.xcprivacy"
OUT="$($V "$T/i25.xcprivacy" 2>&1)"; RC=$?
if [ "$RC" -eq 1 ] && grep -q $'^critical\tAPPLE-MANIFEST-BAD-VALUE\t.*NSPrivacyAccessedAPITypeReasons' <<<"$OUT" \
    && ! grep -q 'APPLE-MANIFEST-API-NO-REASON' <<<"$OUT"; then
  ok "a non-string reason beside a valid one is a critical bad value only"
else
  bad "a non-string reason beside a valid one"
fi

# 26 a whitespace-only accessed API category is missing, even with a valid reason
printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>NSPrivacyAccessedAPITypes</key><array><dict><key>NSPrivacyAccessedAPIType</key><string>   </string><key>NSPrivacyAccessedAPITypeReasons</key><array><string>CA92.1</string></array></dict></array></dict></plist>' > "$T/i26.xcprivacy"
OUT="$($V "$T/i26.xcprivacy" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && grep -q $'^critical\tAPPLE-MANIFEST-API-TYPE-MISSING' <<<"$OUT" \
  && ok "a whitespace-only accessed API category is a critical missing type" || bad "a whitespace-only accessed API category"

# 27 a table of blank values in every string field, each one a critical blocker. The blanks are
# the empty string, spaces, and tab plus newline, placed before and after a valid entry.
blank_case() {  # name file expected_id field_regex
  OUT="$($V "$2" 2>&1)"; RC=$?
  if [ "$RC" -eq 1 ] && grep -q "^critical${TAB}$3${TAB}.*$4" <<<"$OUT"; then ok "$1"; else bad "$1 (rc=$RC)"; fi
}
TAB=$'\t'
api_manifest() {  # file type_xml reasons_xml
  printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>NSPrivacyAccessedAPITypes</key><array><dict><key>NSPrivacyAccessedAPIType</key>%s<key>NSPrivacyAccessedAPITypeReasons</key><array>%s</array></dict></array></dict></plist>' "$2" "$3" > "$1"
}
i=0
for blank in '' '   ' $'\t\n'; do
  i=$((i+1)); X="<string>$blank</string>"
  write_manifest "$T/b$i-d1.xcprivacy" true "<array>$X<string>att.attr.appsflyersdk.com</string></array>" '<array/>'
  blank_case "blank $i tracking domain before a valid one" "$T/b$i-d1.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyTrackingDomains
  write_manifest "$T/b$i-d2.xcprivacy" true "<array><string>att.attr.appsflyersdk.com</string>$X$X</array>" '<array/>'
  blank_case "blank $i twice after a valid tracking domain" "$T/b$i-d2.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyTrackingDomains
  write_manifest "$T/b$i-t.xcprivacy" false '<array/>' "<array><dict><key>NSPrivacyCollectedDataType</key>$X<key>NSPrivacyCollectedDataTypeLinked</key><false/><key>NSPrivacyCollectedDataTypeTracking</key><false/><key>NSPrivacyCollectedDataTypePurposes</key><array><string>NSPrivacyCollectedDataTypePurposeAppFunctionality</string></array></dict></array>"
  blank_case "blank $i collected data type" "$T/b$i-t.xcprivacy" APPLE-MANIFEST-BAD-VALUE 'NSPrivacyCollectedDataType must be a non-empty string'
  api_manifest "$T/b$i-a.xcprivacy" "$X" '<string>CA92.1</string>'
  blank_case "blank $i accessed API category" "$T/b$i-a.xcprivacy" APPLE-MANIFEST-API-TYPE-MISSING ''
  api_manifest "$T/b$i-r.xcprivacy" '<string>NSPrivacyAccessedAPICategoryUserDefaults</string>' "$X<string>CA92.1</string>"
  blank_case "blank $i reason before a valid one" "$T/b$i-r.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyAccessedAPITypeReasons
done

# 28 a single string where Apple requires an array of domains is a critical bad value
write_manifest "$T/sd.xcprivacy" true '<string>att.attr.appsflyersdk.com</string>' '<array/>'
blank_case "a tracking domains string instead of an array" "$T/sd.xcprivacy" APPLE-MANIFEST-BAD-VALUE 'NSPrivacyTrackingDomains must be an array'

# 29 an integer or a dictionary where a domain string belongs is a critical bad value
write_manifest "$T/id.xcprivacy" true '<array><integer>5</integer></array>' '<array/>'
blank_case "an integer tracking domain" "$T/id.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyTrackingDomains
write_manifest "$T/dd.xcprivacy" true '<dict><key>att.attr.appsflyersdk.com</key><string>x</string></dict>' '<array/>'
blank_case "a tracking domains dictionary instead of an array" "$T/dd.xcprivacy" APPLE-MANIFEST-BAD-VALUE 'NSPrivacyTrackingDomains must be an array'

# 30 every value check holds with tracking on and off, for every wrong plist type
full_manifest() {  # file tracking dtype_xml linked_xml tracked_xml apitype_xml reasons_xml
  local dom='<array/>'
  [ "$2" = true ] && dom='<array><string>att.attr.appsflyersdk.com</string></array>'
  printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>NSPrivacyTracking</key><%s/><key>NSPrivacyTrackingDomains</key>%s<key>NSPrivacyCollectedDataTypes</key><array><dict><key>NSPrivacyCollectedDataType</key>%s<key>NSPrivacyCollectedDataTypeLinked</key>%s<key>NSPrivacyCollectedDataTypeTracking</key>%s<key>NSPrivacyCollectedDataTypePurposes</key><array><string>NSPrivacyCollectedDataTypePurposeAppFunctionality</string></array></dict></array><key>NSPrivacyAccessedAPITypes</key><array><dict><key>NSPrivacyAccessedAPIType</key>%s<key>NSPrivacyAccessedAPITypeReasons</key><array>%s</array></dict></array></dict></plist>' \
    "$2" "$dom" "$3" "$4" "$5" "$6" "$7" > "$1"
}
G_DT='<string>NSPrivacyCollectedDataTypeEmailAddress</string>'
G_API='<string>NSPrivacyAccessedAPICategoryUserDefaults</string>'
G_R='<string>CA92.1</string>'
for trk in true false; do
  full_manifest "$T/f-$trk.xcprivacy" "$trk" "$G_DT" '<false/>' '<false/>' "$G_API" "$G_R"
  OUT="$($V "$T/f-$trk.xcprivacy" 2>&1)"; RC=$?
  [ "$RC" -eq 0 ] && ok "a valid full manifest with tracking $trk passes" || bad "a valid full manifest with tracking $trk (rc=$RC) $OUT"
  n=0
  for w in '<real>0.5</real>' '<integer>1</integer>' '<array/>' '<dict/>' '<data>AA==</data>' '<date>2026-01-01T00:00:00Z</date>' '<string>true</string>'; do
    n=$((n+1))
    full_manifest "$T/f-$trk-l$n.xcprivacy" "$trk" "$G_DT" "$w" '<false/>' "$G_API" "$G_R"
    blank_case "tracking $trk, Linked as $w" "$T/f-$trk-l$n.xcprivacy" APPLE-MANIFEST-BAD-VALUE 'NSPrivacyCollectedDataTypeLinked must be a Boolean'
    full_manifest "$T/f-$trk-t$n.xcprivacy" "$trk" "$G_DT" '<false/>' "$w" "$G_API" "$G_R"
    blank_case "tracking $trk, Tracking as $w" "$T/f-$trk-t$n.xcprivacy" APPLE-MANIFEST-BAD-VALUE 'NSPrivacyCollectedDataTypeTracking must be a Boolean'
  done
  n=0
  for w in '<true/>' '<real>42.5</real>' '<integer>42</integer>' '<array/>' '<dict/>' '<data>AA==</data>' '<date>2026-01-01T00:00:00Z</date>'; do
    n=$((n+1))
    full_manifest "$T/f-$trk-d$n.xcprivacy" "$trk" "$w" '<false/>' '<false/>' "$G_API" "$G_R"
    blank_case "tracking $trk, data type as $w" "$T/f-$trk-d$n.xcprivacy" APPLE-MANIFEST-BAD-VALUE 'NSPrivacyCollectedDataType must be a non-empty string'
    full_manifest "$T/f-$trk-a$n.xcprivacy" "$trk" "$G_DT" '<false/>' '<false/>' "$w" "$G_R"
    blank_case "tracking $trk, API category as $w" "$T/f-$trk-a$n.xcprivacy" APPLE-MANIFEST-API-TYPE-MISSING 'NSPrivacyAccessedAPIType'
    full_manifest "$T/f-$trk-r$n.xcprivacy" "$trk" "$G_DT" '<false/>' '<false/>' "$G_API" "$G_R$w"
    blank_case "tracking $trk, a reason as $w beside a valid one" "$T/f-$trk-r$n.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyAccessedAPITypeReasons
  done
  for w in '<string></string>' '<string>   </string>'; do
    n=$((n+1))
    full_manifest "$T/f-$trk-d$n.xcprivacy" "$trk" "$w" '<false/>' '<false/>' "$G_API" "$G_R"
    blank_case "tracking $trk, data type as $w" "$T/f-$trk-d$n.xcprivacy" APPLE-MANIFEST-BAD-VALUE 'NSPrivacyCollectedDataType must be a non-empty string'
    full_manifest "$T/f-$trk-a$n.xcprivacy" "$trk" "$G_DT" '<false/>' '<false/>' "$w" "$G_R"
    blank_case "tracking $trk, API category as $w" "$T/f-$trk-a$n.xcprivacy" APPLE-MANIFEST-API-TYPE-MISSING 'NSPrivacyAccessedAPIType'
  done
  full_manifest "$T/f-$trk-rb.xcprivacy" "$trk" "$G_DT" '<false/>' '<false/>' "$G_API" "$G_R<string></string>"
  blank_case "tracking $trk, a blank reason beside a valid one" "$T/f-$trk-rb.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyAccessedAPITypeReasons
done

# 31 a data value where a tracking domain string belongs
write_manifest "$T/dd31.xcprivacy" true '<array><data>ZXhhbXBsZS5jb20=</data></array>' '<array/>'
blank_case "a data value as a tracking domain" "$T/dd31.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyTrackingDomains
write_manifest "$T/dd31b.xcprivacy" true '<array><string>att.attr.appsflyersdk.com</string><data>ZXhhbXBsZS5jb20=</data></array>' '<array/>'
blank_case "a data value beside a valid tracking domain" "$T/dd31b.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyTrackingDomains

# 32 an empty value of the wrong type is still not an array, with tracking on or off
for trk in true false; do
  n=0
  for w in '<string></string>' '<dict/>' '<integer>0</integer>' '<false/>' '<data></data>'; do
    n=$((n+1))
    write_manifest "$T/ed-$trk-$n.xcprivacy" "$trk" "$w" '<array/>'
    blank_case "tracking $trk, empty domains value $w" "$T/ed-$trk-$n.xcprivacy" APPLE-MANIFEST-BAD-VALUE 'NSPrivacyTrackingDomains must be an array'
  done
done

# 33 an array of only invalid domains is a bad value, with tracking on or off
for trk in true false; do
  n=0
  for w in '<array><false/></array>' '<array><string></string></array>' '<array><integer>1</integer><string>   </string></array>'; do
    n=$((n+1))
    write_manifest "$T/oi-$trk-$n.xcprivacy" "$trk" "$w" '<array/>'
    blank_case "tracking $trk, only invalid domains $w" "$T/oi-$trk-$n.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyTrackingDomains
  done
done

# 34 required reasons given as one value instead of an array
n=0
for w in '<string>CA92.1</string>' '<dict/>' '<integer>1</integer>' '<true/>'; do
  n=$((n+1))
  printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>NSPrivacyAccessedAPITypes</key><array><dict><key>NSPrivacyAccessedAPIType</key><string>NSPrivacyAccessedAPICategoryUserDefaults</string><key>NSPrivacyAccessedAPITypeReasons</key>%s</dict></array></dict></plist>' "$w" > "$T/sr-$n.xcprivacy"
  blank_case "reasons as a single $w" "$T/sr-$n.xcprivacy" APPLE-MANIFEST-API-NO-REASON "declares no reason codes"
done

# 35 a carriage return as the only blank, a bad value third in a list, a bad second entry, and each flag beside the other set true
CR='<string>&#13;</string>'
write_manifest "$T/cr-d.xcprivacy" true "<array>$CR</array>" '<array/>'
blank_case "a carriage-return tracking domain" "$T/cr-d.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyTrackingDomains
full_manifest "$T/cr-t.xcprivacy" false "$CR" '<false/>' '<false/>' "$G_API" "$G_R"
blank_case "a carriage-return collected data type" "$T/cr-t.xcprivacy" APPLE-MANIFEST-BAD-VALUE 'NSPrivacyCollectedDataType must be a non-empty string'
full_manifest "$T/cr-a.xcprivacy" false "$G_DT" '<false/>' '<false/>' "$CR" "$G_R"
blank_case "a carriage-return API category" "$T/cr-a.xcprivacy" APPLE-MANIFEST-API-TYPE-MISSING NSPrivacyAccessedAPIType
full_manifest "$T/cr-r.xcprivacy" false "$G_DT" '<false/>' '<false/>' "$G_API" "$G_R$CR"
blank_case "a carriage-return reason beside a valid one" "$T/cr-r.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyAccessedAPITypeReasons
write_manifest "$T/tail-d.xcprivacy" true '<array><string>a.example.com</string><string>b.example.com</string><false/></array>' '<array/>'
blank_case "a bad third tracking domain" "$T/tail-d.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyTrackingDomains
full_manifest "$T/tail-r.xcprivacy" false "$G_DT" '<false/>' '<false/>' "$G_API" "$G_R<string>1C8F.1</string><false/>"
blank_case "a bad third reason" "$T/tail-r.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyAccessedAPITypeReasons
TYPE1="<dict><key>NSPrivacyCollectedDataType</key>$G_DT<key>NSPrivacyCollectedDataTypeLinked</key><false/><key>NSPrivacyCollectedDataTypeTracking</key><false/><key>NSPrivacyCollectedDataTypePurposes</key><array><string>NSPrivacyCollectedDataTypePurposeAppFunctionality</string></array></dict>"
write_manifest "$T/two-t.xcprivacy" false '<array/>' "<array>$TYPE1<dict><key>NSPrivacyCollectedDataType</key><string></string><key>NSPrivacyCollectedDataTypeLinked</key><false/><key>NSPrivacyCollectedDataTypeTracking</key><false/><key>NSPrivacyCollectedDataTypePurposes</key><array><string>NSPrivacyCollectedDataTypePurposeAppFunctionality</string></array></dict></array>"
blank_case "a blank data type in the second entry" "$T/two-t.xcprivacy" APPLE-MANIFEST-BAD-VALUE 'NSPrivacyCollectedDataType must be a non-empty string'
write_manifest "$T/two-b.xcprivacy" false '<array/>' "<array>$TYPE1<dict><key>NSPrivacyCollectedDataType</key>$G_DT<key>NSPrivacyCollectedDataTypeLinked</key><string>false</string><key>NSPrivacyCollectedDataTypeTracking</key><false/><key>NSPrivacyCollectedDataTypePurposes</key><array><string>NSPrivacyCollectedDataTypePurposeAppFunctionality</string></array></dict></array>"
blank_case "a string Linked flag in the second entry" "$T/two-b.xcprivacy" APPLE-MANIFEST-BAD-VALUE 'NSPrivacyCollectedDataTypeLinked must be a Boolean'
printf '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>NSPrivacyAccessedAPITypes</key><array><dict><key>NSPrivacyAccessedAPIType</key>%s<key>NSPrivacyAccessedAPITypeReasons</key><array>%s</array></dict><dict><key>NSPrivacyAccessedAPIType</key><string>NSPrivacyAccessedAPICategoryFileTimestamp</string><key>NSPrivacyAccessedAPITypeReasons</key><array><string>C617.1</string><false/></array></dict></array></dict></plist>' "$G_API" "$G_R" > "$T/two-r.xcprivacy"
blank_case "a bad reason in the second API entry" "$T/two-r.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyAccessedAPITypeReasons
full_manifest "$T/lt.xcprivacy" true "$G_DT" '<true/>' '<string>true</string>' "$G_API" "$G_R"
blank_case "a string Tracking flag beside Linked true" "$T/lt.xcprivacy" APPLE-MANIFEST-BAD-VALUE 'NSPrivacyCollectedDataTypeTracking must be a Boolean'
full_manifest "$T/tl.xcprivacy" true "$G_DT" '<string>true</string>' '<true/>' "$G_API" "$G_R"
blank_case "a string Linked flag beside Tracking true" "$T/tl.xcprivacy" APPLE-MANIFEST-BAD-VALUE 'NSPrivacyCollectedDataTypeLinked must be a Boolean'

# 36 a Unicode space (no-break, ideographic) as the only blank
for U in '&#160;' '&#12288;'; do
  US="<string>$U</string>"
  write_manifest "$T/u-d.xcprivacy" true "<array><string>a.example.com</string>$US</array>" '<array/>'
  blank_case "a $U tracking domain" "$T/u-d.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyTrackingDomains
  full_manifest "$T/u-t.xcprivacy" false "$US" '<false/>' '<false/>' "$G_API" "$G_R"
  blank_case "a $U collected data type" "$T/u-t.xcprivacy" APPLE-MANIFEST-BAD-VALUE 'NSPrivacyCollectedDataType must be a non-empty string'
  full_manifest "$T/u-a.xcprivacy" false "$G_DT" '<false/>' '<false/>' "$US" "$G_R"
  blank_case "a $U API category" "$T/u-a.xcprivacy" APPLE-MANIFEST-API-TYPE-MISSING NSPrivacyAccessedAPIType
  full_manifest "$T/u-r.xcprivacy" false "$G_DT" '<false/>' '<false/>' "$G_API" "$G_R$US"
  blank_case "a $U reason beside a valid one" "$T/u-r.xcprivacy" APPLE-MANIFEST-BAD-VALUE NSPrivacyAccessedAPITypeReasons
done

echo ""
echo "validate-privacy-manifest-test: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
