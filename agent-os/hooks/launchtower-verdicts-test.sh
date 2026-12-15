#!/usr/bin/env bash
# Verdict and hook regressions found by the persona trial. Fast enough to run on its own.
set -u
GUARD="$(cd "$(dirname "$0")" && pwd)/launchtower-guard.sh"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
PASS=0; FAIL=0
ok()  { PASS=$((PASS+1)); echo "PASS  $1"; }
bad() { FAIL=$((FAIL+1)); echo "FAIL  $1"; printf '%s\n' "$OUT" | tail -8; }
run() { OUT="$(bash "$GUARD" "$@" 2>&1)"; RC=$?; }
has() { printf '%s' "$OUT" | grep -q -- "$1"; }
hook() { OUT="$(cd "$1" && printf '{"tool_input":{"command":"%s"}}' "$2" | CLAUDE_PROJECT_DIR="$1" bash "$GUARD" 2>&1)"; RC=$?; }
ios() { mkdir -p "$T/$1/A.xcodeproj"; printf '<plist version="1.0"><dict>%s</dict></plist>\n' "${2:-}" > "$T/$1/Info.plist"; printf '%s\n' "${3:-import SwiftUI}" > "$T/$1/A.swift"; }

ios high
run "$T/high"; [ "$RC" -eq 0 ] && has '^REVIEW\.' && ! has '^CLEAR' && ok "high findings end REVIEW, not CLEAR" || bad "high findings end REVIEW"

mkdir -p "$T/web/app"; echo '{"dependencies":{"next":"1"}}' > "$T/web/package.json"; echo 'export default()=>null' > "$T/web/app/page.tsx"
run "$T/web"; has '^WEB ONLY\.' && ! has '^CLEAR' && ok "a web project is never CLEAR" || bad "a web project is never CLEAR"

ios comment "" '// never use AVCaptureDevice or CLLocationManager here'
run "$T/comment"; ! has 'MISSING-USAGE-DESCRIPTION' && ok "a whole-line comment is not a use" || bad "a whole-line comment is not a use"
ios call "" '/* x
// */ let d = AVCaptureDevice.default(for: .video)'
run "$T/call"; has 'MISSING-USAGE-DESCRIPTION' && ok "code after a closing block comment is still read" || bad "code after */ is read"

ios empty '<key>NSCameraUsageDescription</key>
<string></string>'
run "$T/empty"; has 'VAGUE-PURPOSE-STRING' && ok "an empty usage description is reported" || bad "empty usage description"
ios filled '<key>NSCameraUsageDescription</key><string>Scans the receipt you choose to add.</string>'
run "$T/filled"; ! has 'VAGUE-PURPOSE-STRING' && ok "a written usage description is not reported" || bad "written usage description"
ios storage "" '@AppStorage("seen") var seen = false'
run "$T/storage"; has 'APPLE-PRIVACY-MANIFEST-MISSING' && ok "@AppStorage needs a privacy manifest" || bad "@AppStorage"

run ""; [ "$RC" -eq 1 ] && ok "an empty path fails" || bad "an empty path fails"
mkdir -p "$T/home"; OUT="$(HOME="$T/home" bash "$GUARD" "$T/home" 2>&1)"; RC=$?
[ "$RC" -eq 1 ] && has '^NOT CHECKED' && ok "the home folder is not scanned" || bad "home folder"

mkdir -p "$T/expo"; echo '{"expo":{"name":"x"}}' > "$T/expo/app.json"; echo '{"dependencies":{"expo":"1"}}' > "$T/expo/package.json"
hook "$T/expo" 'npx expo prebuild'; [ "$RC" -eq 0 ] && ok "expo prebuild is not stopped" || bad "expo prebuild"
hook "$T/expo" 'flutter build apk --debug'; [ "$RC" -eq 0 ] && ok "a Flutter debug build is not stopped" || bad "flutter debug"
for c in 'npx eas-cli submit -p ios' 'npx eas-cli@latest submit' 'asc publish appstore' './gradlew bundle' './gradlew :app:bundleProdRelease' './gradlew publishToPlay' 'fastlane android internal' 'fastlane ios ship' 'flutter build apk'; do
  hook "$T/expo" "$c"; [ "$RC" -eq 2 ] && ok "hook sees: $c" || bad "hook sees: $c"
done

mkdir -p "$T/vc/app/src/main" "$T/vc/gradle"
printf '[versions]\ntarget = "36"\n[plugins]\nandroid-application = { id = "com.android.application", version = "8.0" }\n' > "$T/vc/gradle/libs.versions.toml"
printf 'plugins { alias(libs.plugins.android.application) }\nandroid { defaultConfig { targetSdk = libs.versions.target.get().toInt() } }\n' > "$T/vc/app/build.gradle.kts"
echo '<manifest><application/></manifest>' > "$T/vc/app/src/main/AndroidManifest.xml"
run "$T/vc" --platform android; ! has '^NOT CHECKED' && has 'Coverage. complete' && ok "a version catalog app is checked" || bad "version catalog"
rm "$T/vc/gradle/libs.versions.toml"
run "$T/vc" --platform android; has '^NOT CHECKED' && ok "an unreadable alias stays unknown" || bad "unreadable alias"

echo "Passed $PASS, failed $FAIL"
[ "$FAIL" -eq 0 ]
